"""Verify the hash-chained trail and write the fixed-schema v2 evidence summary.

Reads the trail file read-only, plus (optionally) the anchor comments from GitHub, and produces
`evidence/audit-summary.json`. The validation pack reads only that summary, after
`check_audit_summary.py` prints PASS (POL-VAL-001 §8.3–8.5). Nothing read from the trail or
from GitHub is copied into the summary except IDs, enums, hashes, counts and timestamps that
match their patterns. Problems are listed as fixed codes with a line number.

Checks:
1. Parse: each line is a JSON object with only allow-listed fields and valid values
   → else LINE_INVALID.
2. Chain: prev_hash links from the genesis hash, and each entry_hash = sha256(canonical entry
   without entry_hash) → else CHAIN_BROKEN. Nothing after a break is trusted or counted.
   The file is streamed line by line with caps (LOG_TOO_LARGE, and LINE_INVALID for an
   oversized line or a value Python can't parse), so a hostile log can't crash the verifier.
3. Pairing (AUD-01): each `started` attempt has exactly one outcome later in the **same run**
   → else OPEN_ATTEMPT, ORPHAN_OUTCOME or DUPLICATE_OUTCOME. Entries after a run's end, or a
   run ID reused in another mode → RUN_ID_REUSED; a second start/end → DUPLICATE_RUN_MARKER.
4. Runs: each run has a start and an end entry → else RUN_UNFINISHED (outcome `failed`). The
   outcome comes from `run_outcome`. Older end entries without it are derived (info → success,
   error → aborted) and counted in `derived_run_outcomes` [ASSUMPTION].
5. Anchors (ADR-0001 D7): each anchor comment's head equals the entry_hash of its run's
   `anchor-comment` started entry, and its count equals that entry's position in the run
   → else ANCHOR_MISMATCH. An anchor for an unknown run → ANCHOR_UNKNOWN_RUN. An apply run whose
   anchor write succeeded but has no comment → ANCHOR_MISSING. With anchors=None (offline)
   `anchors_verified` is null, never true. Entries after the newest matching anchor are counted
   in `unanchored_entries`; an apply write among them → UNANCHORED_WRITES, because nothing
   outside the runtime protects it yet. The anchor author and edit checks are done by the
   caller (commands._verify), which drops untrusted anchor comments before they get here.
6. Duplicates (URS-04): an NCT with more than one successful create (apply) → duplicate_creates.
7. Counts: apply runs only (dry-run excluded).

Ref: ADR-0001 D7; URS-04, URS-12, URS-13; RSK-04; POL-VAL-001 §8; api-client-standards AUD-01,
AUD-05, AUD-06.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections import Counter
from datetime import UTC, datetime
from typing import Any

from trialwatch.audittrail.writer import ACTIONS, FIELD_PATTERNS, GENESIS, OUTCOMES

SCHEMA_VERSION = "2"
MAX_LOG_BYTES = 200 * 1024 * 1024
MAX_LINE_BYTES = 64 * 1024  # one entry is well under 2 KiB
MAX_LIST = 1000
_BASE = {
    "ts": re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{6}Z$"),
    "run_id": re.compile(r"^[A-Za-z0-9_-]{1,64}$"),
    "actor": re.compile(r"^[A-Za-z0-9_.-]{1,64}$"),
    "code_version": re.compile(r"^([0-9a-f]{7,40}|unknown)$"),
    "prev_hash": re.compile(r"^[0-9a-f]{64}$"),
    "entry_hash": re.compile(r"^[0-9a-f]{64}$"),
}
_FIELDS = {k: re.compile(f"^{v}$") for k, v in FIELD_PATTERNS.items()}
_INT_FIELDS = {"issue_number", "http_status", "count"}
_SHA = re.compile(r"^[0-9a-f]{7,40}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_RUN_ID = _BASE["run_id"]
_NCT = re.compile(r"^NCT[0-9]{8}$")
DONE = {"ok", "reconciled"}
WRITE_FAIL = {"rejected", "unknown"}


def _canonical(entry: dict[str, Any]) -> bytes:
    return json.dumps(entry, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
        "ascii"
    )


def _valid_entry(e: Any) -> bool:
    if not isinstance(e, dict):
        return False
    for key in ("ts", "run_id", "actor", "code_version", "prev_hash", "entry_hash"):
        if not isinstance(e.get(key), str) or not _BASE[key].fullmatch(e[key]):
            return False
    if e.get("mode") not in ("apply", "dry-run") or not isinstance(e.get("dry_run"), bool):
        return False
    if e["dry_run"] != (e["mode"] == "dry-run"):
        return False
    if e.get("action") not in ACTIONS or e.get("outcome") not in OUTCOMES:
        return False
    for key, value in e.items():
        if key in _BASE or key in ("mode", "dry_run", "action", "outcome"):
            continue
        pattern = _FIELDS.get(key)
        if pattern is None:
            return False  # not on the allow-list
        if key in _INT_FIELDS:
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                return False
            value = str(value)
        if not isinstance(value, str) or not pattern.fullmatch(value):
            return False
    return True


def anchors_from_comments(bodies: list[str]) -> list[dict[str, Any]]:
    """Parse anchor markers from comment bodies. Non-anchor comments are ignored."""
    from trialwatch.sink.render import parse_marker

    out = []
    for body in bodies:
        m = parse_marker(body)
        if m and m["kind"] == "anchor":
            out.append({"run": m["run"], "entries": int(m["entries"]), "head": m["head"][7:]})
    return out


def verify_log(path: str, anchors: list[dict[str, Any]] | None) -> dict[str, Any]:
    issues: list[dict[str, Any]] = []

    def issue(code: str, line: int | None = None) -> None:
        if len(issues) < MAX_LIST:
            issues.append({"code": code, "line": line})

    # ---- read line by line (F4), with size caps (F3) ---------------------------------------
    entries: list[tuple[int, dict]] = []
    total_lines = 0
    head = GENESIS
    chain_ok = True
    read_bytes = 0
    try:
        fh = open(path, "rb")  # noqa: SIM115 - closed in finally
    except FileNotFoundError:
        fh = None
    try:
        for number, raw in enumerate(fh or [], start=1):
            read_bytes += len(raw)
            if read_bytes > MAX_LOG_BYTES:
                issue("LOG_TOO_LARGE", number)
                chain_ok = False
                break
            if not raw.strip():
                continue
            total_lines += 1
            if not chain_ok:
                continue  # after a break nothing is trusted
            e = None
            if len(raw) <= MAX_LINE_BYTES:
                try:
                    e = json.loads(raw.decode("ascii"))
                except (UnicodeDecodeError, ValueError, RecursionError):
                    e = None  # ValueError also covers integers over Python's digit limit (F3)
            if not _valid_entry(e):
                issue("LINE_INVALID", number)
                chain_ok = False
                continue
            body = {k: v for k, v in e.items() if k != "entry_hash"}
            if (
                e["prev_hash"] != head
                or hashlib.sha256(_canonical(body)).hexdigest() != e["entry_hash"]
            ):
                issue("CHAIN_BROKEN", number)
                chain_ok = False
                continue
            head = e["entry_hash"]
            entries.append((number, e))
    finally:
        if fh is not None:
            fh.close()
    if total_lines == 0:
        issue("EMPTY_LOG")

    # ---- pairing within each run (F5) and run structure -------------------------------------
    open_attempts: dict[tuple[str, str], int] = {}
    closed: set[tuple[str, str]] = set()
    runs: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    anchor_points: dict[str, tuple[str, int, int]] = {}  # run → (entry_hash, position, index)
    anchor_written: set[str] = set()
    position: Counter[str] = Counter()
    for index, (number, e) in enumerate(entries):
        rid = e["run_id"]
        run = runs.get(rid)
        if run is None:
            run = runs[rid] = {
                "dry_run": e["dry_run"],
                "end": None,
                "start": False,
                "code": None,
                "writes": [],
            }
            order.append(rid)
        elif run["end"] is not None:
            issue("RUN_ID_REUSED", number)  # entries after the run's end (F5)
        elif e["dry_run"] != run["dry_run"]:
            issue("RUN_ID_REUSED", number)
        position[rid] += 1
        run["code"] = e["code_version"]
        op = e.get("op", "")
        if e["action"] == "run" and op.endswith("-start"):
            if run["start"]:
                issue("DUPLICATE_RUN_MARKER", number)
            run["start"] = True
        if e["action"] == "run" and op.endswith("-end"):
            if run["end"] is not None:
                issue("DUPLICATE_RUN_MARKER", number)
            run["end"] = e
        attempt = e.get("attempt_id")
        if attempt:
            key = (rid, attempt)
            if e["outcome"] == "started":
                if key in open_attempts or key in closed:
                    issue("DUPLICATE_OUTCOME", number)
                open_attempts[key] = number
                if op == "anchor-comment":
                    anchor_points[rid] = (e["entry_hash"], position[rid], index)
                elif not e["dry_run"]:
                    run["writes"].append(index)
            elif key in open_attempts:
                del open_attempts[key]
                closed.add(key)
                if op == "anchor-comment" and e["outcome"] == "ok":
                    anchor_written.add(rid)
            elif key in closed:
                issue("DUPLICATE_OUTCOME", number)
            else:
                issue("ORPHAN_OUTCOME", number)  # includes an outcome in a different run
    for _key, number in sorted(open_attempts.items(), key=lambda x: x[1]):
        issue("OPEN_ATTEMPT", number)

    run_list = []
    derived = 0
    for rid in order:
        run = runs[rid]
        end = run["end"]
        if end is None or not run["start"]:
            outcome = "failed"
            issue("RUN_UNFINISHED", _first_line(entries, rid))
        elif "run_outcome" in end:
            outcome = end["run_outcome"]
        else:
            derived += 1
            outcome = "success" if end["outcome"] == "info" else "aborted"
        run_list.append({"run_id": rid, "dry_run": run["dry_run"], "outcome": outcome})

    # ---- anchors and the unanchored tail (F1) ---------------------------------------------------
    anchors_verified: bool | None = None
    anchors_checked = 0
    unanchored_entries: int | None = None
    if anchors is not None:
        anchors_verified = True
        seen_runs = set()
        last_index = -1  # index of the newest entry covered by a matching anchor
        for a in anchors:
            point = anchor_points.get(a["run"])
            if point is None:
                if a["run"] in runs or chain_ok:
                    issue("ANCHOR_UNKNOWN_RUN")
                    anchors_verified = False
                continue
            seen_runs.add(a["run"])
            if (point[0], point[1]) != (a["head"], a["entries"]):
                issue("ANCHOR_MISMATCH")
                anchors_verified = False
            else:
                anchors_checked += 1
                last_index = max(last_index, point[2])
        for _rid in sorted(anchor_written - seen_runs):
            issue("ANCHOR_MISSING")
            anchors_verified = False
        unanchored_entries = len(entries) - (last_index + 1)
        # Writes after the newest anchor aren't protected by it: someone with access to the
        # trail could cut or rewrite them undetected. Normal runs end with only the anchor's
        # own outcome and the end entry after their anchor, which aren't writes.
        for rid in order:
            writes = [i for i in runs[rid]["writes"] if i > last_index]
            if writes:
                issue("UNANCHORED_WRITES", entries[writes[0]][0])
                anchors_verified = False

    # ---- counts (apply only) and duplicates -----------------------------------------------------
    actions = dict.fromkeys(("create", "comment", "unchanged", "quarantined", "error"), 0)
    creates: Counter[str] = Counter()
    for _number, e in entries:
        if e["dry_run"]:
            continue
        a, o, op = e["action"], e["outcome"], e.get("op", "")
        if a == "create" and o in DONE:
            actions["create"] += 1
            if e.get("nct_id"):
                creates[e["nct_id"]] += 1
        elif a == "comment" and op == "change-comment" and o in DONE:
            actions["comment"] += 1
        elif a == "unchanged":
            actions["unchanged"] += 1
        elif a == "quarantined":
            actions["quarantined"] += 1
        elif a == "error" or (a in ("create", "comment") and o in WRITE_FAIL):
            actions["error"] += 1
    duplicates = sorted(n for n, c in creates.items() if c > 1)[:MAX_LIST]

    apply_runs = [rid for rid in order if not runs[rid]["dry_run"]]
    latest = (
        runs[apply_runs[-1]]["code"] if apply_runs else (runs[order[-1]]["code"] if order else None)
    )
    versions = sorted({r["code"] for r in runs.values() if r["code"] and _SHA.fullmatch(r["code"])})
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "code_version": latest if latest and _SHA.fullmatch(latest) else None,
        "code_versions": versions[:MAX_LIST],
        "chain_verified": chain_ok and total_lines > 0,
        "chain_head_sha256": head,
        "entries": total_lines,
        "anchors_verified": anchors_verified,
        "anchors_checked": anchors_checked,
        "unanchored_entries": unanchored_entries,
        "open_attempts": len(open_attempts),
        "derived_run_outcomes": derived,
        "issues": issues,
        "runs": run_list[:MAX_LIST],
        "actions": actions,
        "duplicate_creates": duplicates,
        "first_ts": _ts(entries[0][1]["ts"]) if entries else None,
        "last_ts": _ts(entries[-1][1]["ts"]) if entries else None,
    }


def _first_line(entries: list[tuple[int, dict]], rid: str) -> int | None:
    for number, e in entries:
        if e["run_id"] == rid:
            return number
    return None


def _ts(value: str) -> str:
    return value  # already pattern-checked: YYYY-MM-DDTHH:MM:SS.ffffffZ


def problems(summary: dict[str, Any]) -> bool:
    """True if the summary shows anything a person or QA must look at."""
    return bool(
        summary["issues"]
        or summary["duplicate_creates"]
        or not summary["chain_verified"]
        or summary["anchors_verified"] is False
    )


def write_summary(summary: dict[str, Any], path: str) -> None:
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="ascii") as fh:
        json.dump(summary, fh, indent=2, sort_keys=False)
        fh.write("\n")
    os.replace(tmp, path)
