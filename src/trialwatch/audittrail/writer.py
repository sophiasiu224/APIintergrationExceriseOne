"""Append-only, hash-chained JSON Lines audit trail with allow-listed fields.

- One file, `audit/audit.jsonl`, opened in append mode only and fsync'd per entry [AUD-05].
- Every external write gets an entry with outcome `started` before the call and one with the
  result after it, linked by `attempt_id` [AUD-01]. Dry-run writes the same pair with
  `mode=dry-run` and outcome `would-<op>` [AUD-04].
- Fields are allow-listed and every value is an ID, enum, count, hash or timestamp. No payloads,
  source text or secrets [AUD-02/03, POL-VAL-001 §8.1].
- `entry_hash = sha256(canonical JSON of the entry, including prev_hash)`. The chain continues
  from the last entry already in the file [AUD-06]. The run's final head is anchored on GitHub
  by the CLI (ADR-0001 D7).
- If an append fails, AuditFailure is raised and the caller stops all writes [AUD-06].

Actions: create | comment | unchanged | quarantined | error (the schema v1 summary counts these)
plus `run` (start/end markers) and `setup` (labels, anchor) [ASSUMPTION: the verifier counts only
the five schema actions].

Ref: ADR-0001 D7; URS-12, URS-13; RSK-04; POL-VAL-001 §8.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import UTC, datetime
from typing import Any

ACTIONS = frozenset({"create", "comment", "unchanged", "quarantined", "error", "run", "setup"})
OUTCOMES = frozenset(
    {
        "started",
        "ok",
        "reconciled",
        "rejected",
        "deferred",
        "ambiguous",
        "unknown",
        "skipped-existing",
        "skipped-blocked",
        "would-create",
        "would-comment",
        "would-patch",
        "would-setup",
        "error",
        "info",
    }
)
FIELD_PATTERNS: dict[str, str] = {
    "attempt_id": r"[0-9a-f]{32}",
    "op": r"[a-z-]{1,20}",
    "target": r"[a-z0-9:/{}._-]{1,80}",
    "nct_id": r"NCT[0-9]{8}",
    "issue_number": r"[0-9]{1,9}",
    "fingerprint": r"[0-9a-f]{64}",
    "request_id": r"[0-9a-f]{32}",
    "payload_sha256": r"[0-9a-f]{64}",
    "http_status": r"[0-9]{3}",
    "reason": r"[A-Za-z0-9_]{1,64}",
    "count": r"[0-9]{1,9}",
    "run_outcome": r"(success|partial|failed|aborted)",  # on run end entries
}
_PATTERNS = {k: re.compile(v) for k, v in FIELD_PATTERNS.items()}
GENESIS = "0" * 64


class AuditFailure(Exception):
    """The audit trail could not be written. All writes must stop."""


def payload_sha256(payload: Any) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("ascii")).hexdigest()


def _canonical(entry: dict[str, Any]) -> bytes:
    return json.dumps(entry, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
        "ascii"
    )


class AuditTrail:
    def __init__(self, directory: str, run_id: str, actor: str, code_version: str, apply: bool):
        os.makedirs(directory, exist_ok=True)
        self.path = os.path.join(directory, "audit.jsonl")
        self.run_id, self.actor, self.code_version = run_id, actor, code_version
        self.mode = "apply" if apply else "dry-run"
        self.count = 0
        self.head = self._last_hash()

    def _last_hash(self) -> str:
        """The previous entry's hash, so the chain continues across runs."""
        try:
            with open(self.path, "rb") as fh:
                fh.seek(0, os.SEEK_END)
                size = fh.tell()
                fh.seek(max(0, size - 4096))
                lines = fh.read().splitlines()
        except FileNotFoundError:
            return GENESIS
        except OSError:
            raise AuditFailure("AUDIT_UNREADABLE") from None
        for line in reversed(lines):
            if line.strip():
                try:
                    value = json.loads(line).get("entry_hash")
                except (json.JSONDecodeError, UnicodeDecodeError, AttributeError):
                    raise AuditFailure("AUDIT_TAIL_CORRUPT") from None
                if isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value):
                    return value
                raise AuditFailure("AUDIT_TAIL_CORRUPT")
        return GENESIS

    def append(self, action: str, outcome: str, **fields: Any) -> str:
        if action not in ACTIONS or outcome not in OUTCOMES:
            raise AuditFailure("AUDIT_BAD_ENUM")
        entry: dict[str, Any] = {
            "ts": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
            "run_id": self.run_id,
            "actor": self.actor,
            "code_version": self.code_version,
            "mode": self.mode,
            "dry_run": self.mode == "dry-run",
            "action": action,
            "outcome": outcome,
        }
        for key, value in fields.items():
            if value is None:
                continue
            text = str(value)
            pattern = _PATTERNS.get(key)
            if pattern is None or not pattern.fullmatch(text):
                raise AuditFailure("AUDIT_FIELD_REJECTED")  # allow-list: never write it
            entry[key] = int(text) if key in ("issue_number", "http_status", "count") else text
        entry["prev_hash"] = self.head
        entry["entry_hash"] = hashlib.sha256(_canonical(entry)).hexdigest()
        try:
            with open(self.path, "a", encoding="ascii") as fh:
                fh.write(_canonical(entry).decode("ascii") + "\n")
                fh.flush()
                os.fsync(fh.fileno())
        except OSError:
            raise AuditFailure("AUDIT_APPEND_FAILED") from None
        self.head = entry["entry_hash"]
        self.count += 1
        return self.head
