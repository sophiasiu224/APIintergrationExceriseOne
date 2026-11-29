"""Validate a TrialWatch audit-summary JSON file against schema v2 (stdlib only).

v2 (2026-11-29) adds anchors_verified (bool or null), anchors_checked, open_attempts,
derived_run_outcomes, issues[{code, line}] and code_versions. code_version, first_ts and
last_ts may be null (empty log). This checks the shape only: whether the content is clean
is judged by the validation pack and QA.

Usage:  python -I check_audit_summary.py <path-to-audit-summary.json>

Exit 0 + "PASS" when valid. Exit 1 + "FAIL <path> <reason-code>" lines otherwise.
Security: never prints field VALUES — only JSON paths and fixed reason codes — so text
planted in the file cannot reach the caller's context (prompt-injection control,
POL-VAL-001 §8). Unknown keys are reported by position, not by name.
"""

import json
import re
import sys

TS = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(:[0-9]{2})?(\.[0-9]+)?Z$")
SHA = re.compile(r"^[0-9a-f]{7,40}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
RUN_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
NCT = re.compile(r"^NCT[0-9]{8}$")
OUTCOMES = {"success", "partial", "failed", "aborted"}
ACTIONS = ("create", "comment", "unchanged", "quarantined", "error")
ISSUE_CODES = {
    "LINE_INVALID",
    "CHAIN_BROKEN",
    "EMPTY_LOG",
    "OPEN_ATTEMPT",
    "ORPHAN_OUTCOME",
    "DUPLICATE_OUTCOME",
    "RUN_UNFINISHED",
    "ANCHOR_MISMATCH",
    "ANCHOR_MISSING",
    "ANCHOR_UNKNOWN_RUN",
    "ANCHOR_ISSUE_MISSING",
    "ANCHORS_UNREADABLE",
    "LOG_TOO_LARGE",
    "RUN_ID_REUSED",
    "DUPLICATE_RUN_MARKER",
    "UNANCHORED_WRITES",
    "ANCHOR_FOREIGN_AUTHOR",
    "ANCHOR_EDITED",
}
TOP = (
    "schema_version",
    "generated_at",
    "code_version",
    "code_versions",
    "chain_verified",
    "chain_head_sha256",
    "entries",
    "anchors_verified",
    "anchors_checked",
    "unanchored_entries",
    "open_attempts",
    "derived_run_outcomes",
    "issues",
    "runs",
    "actions",
    "duplicate_creates",
    "first_ts",
    "last_ts",
)
MAX_BYTES = 1_000_000
MAX_ITEMS = 1000


def is_int(v):
    return isinstance(v, int) and not isinstance(v, bool) and v >= 0


def is_str(v, pattern):
    return isinstance(v, str) and bool(pattern.match(v))


def check_keys(obj, allowed, path, errors):
    # The unknown key name is deliberately never printed: it comes from outside data and
    # could carry a prompt injection. Report only a fixed label (POL-VAL-001 §8.4).
    for i, _ in enumerate(k for k in obj if k not in allowed):
        errors.append(f"{path}<unknown-key-{i}> unexpected_field")
    for key in allowed:
        if key not in obj:
            errors.append(f"{path}{key} missing")


def validate(doc):
    errors = []
    if not isinstance(doc, dict):
        return ["$ not_object"]
    check_keys(doc, TOP, "$.", errors)

    if "schema_version" in doc and doc["schema_version"] != "2":
        errors.append("$.schema_version bad_value")
    if "generated_at" in doc and not is_str(doc["generated_at"], TS):
        errors.append("$.generated_at bad_timestamp")
    for key in ("first_ts", "last_ts"):
        if key in doc and doc[key] is not None and not is_str(doc[key], TS):
            errors.append(f"$.{key} bad_timestamp")
    if "code_version" in doc and doc["code_version"] is not None:
        if not is_str(doc["code_version"], SHA):
            errors.append("$.code_version bad_sha")
    versions = doc.get("code_versions")
    if "code_versions" in doc:
        if not isinstance(versions, list) or len(versions) > MAX_ITEMS:
            errors.append("$.code_versions not_array_or_too_long")
        else:
            for i, v in enumerate(versions):
                if not is_str(v, SHA):
                    errors.append(f"$.code_versions[{i}] bad_sha")
    if "anchors_verified" in doc and doc["anchors_verified"] is not None:
        if not isinstance(doc["anchors_verified"], bool):
            errors.append("$.anchors_verified not_boolean_or_null")
    if "unanchored_entries" in doc and doc["unanchored_entries"] is not None:
        if not is_int(doc["unanchored_entries"]):
            errors.append("$.unanchored_entries not_non_negative_int_or_null")
    for key in ("anchors_checked", "open_attempts", "derived_run_outcomes"):
        if key in doc and not is_int(doc[key]):
            errors.append(f"$.{key} not_non_negative_int")
    found = doc.get("issues")
    if "issues" in doc:
        if not isinstance(found, list) or len(found) > MAX_ITEMS:
            errors.append("$.issues not_array_or_too_long")
        else:
            for i, item in enumerate(found):
                p = f"$.issues[{i}]."
                if not isinstance(item, dict):
                    errors.append(f"$.issues[{i}] not_object")
                    continue
                check_keys(item, ("code", "line"), p, errors)
                if "code" in item and item["code"] not in ISSUE_CODES:
                    errors.append(f"{p}code bad_enum")
                line = item.get("line")
                if "line" in item and line is not None and not (is_int(line) and line >= 1):
                    errors.append(f"{p}line bad_line")
    if "chain_head_sha256" in doc and not is_str(doc["chain_head_sha256"], SHA256):
        errors.append("$.chain_head_sha256 bad_sha256")
    if "chain_verified" in doc and not isinstance(doc["chain_verified"], bool):
        errors.append("$.chain_verified not_boolean")
    if "entries" in doc and not is_int(doc["entries"]):
        errors.append("$.entries not_non_negative_int")

    runs = doc.get("runs")
    if "runs" in doc:
        if not isinstance(runs, list) or len(runs) > MAX_ITEMS:
            errors.append("$.runs not_array_or_too_long")
        else:
            for i, run in enumerate(runs):
                p = f"$.runs[{i}]."
                if not isinstance(run, dict):
                    errors.append(f"$.runs[{i}] not_object")
                    continue
                check_keys(run, ("run_id", "dry_run", "outcome"), p, errors)
                if "run_id" in run and not is_str(run["run_id"], RUN_ID):
                    errors.append(f"{p}run_id bad_run_id")
                if "dry_run" in run and not isinstance(run["dry_run"], bool):
                    errors.append(f"{p}dry_run not_boolean")
                if "outcome" in run and run["outcome"] not in OUTCOMES:
                    errors.append(f"{p}outcome bad_enum")

    actions = doc.get("actions")
    if "actions" in doc:
        if not isinstance(actions, dict):
            errors.append("$.actions not_object")
        else:
            check_keys(actions, ACTIONS, "$.actions.", errors)
            for key in ACTIONS:
                if key in actions and not is_int(actions[key]):
                    errors.append(f"$.actions.{key} not_non_negative_int")

    dups = doc.get("duplicate_creates")
    if "duplicate_creates" in doc:
        if not isinstance(dups, list) or len(dups) > MAX_ITEMS:
            errors.append("$.duplicate_creates not_array_or_too_long")
        else:
            for i, item in enumerate(dups):
                if not is_str(item, NCT):
                    errors.append(f"$.duplicate_creates[{i}] bad_nct_id")
    return errors


def main(argv):
    if len(argv) != 2:
        print("FAIL $ usage: check_audit_summary.py <file>")
        return 2
    try:
        with open(argv[1], "rb") as fh:
            raw = fh.read(MAX_BYTES + 1)
    except OSError:
        print("FAIL $ unreadable")
        return 1
    if len(raw) > MAX_BYTES:
        print("FAIL $ too_large")
        return 1
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        print("FAIL $ not_valid_json")
        return 1
    errors = validate(doc)
    if errors:
        for err in errors:
            print(f"FAIL {err}")
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
