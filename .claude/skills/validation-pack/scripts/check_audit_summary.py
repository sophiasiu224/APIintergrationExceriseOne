"""Validate a TrialWatch audit-summary JSON file against schema v1 (stdlib only).

Usage:  python -I check_audit_summary.py <path-to-audit-summary.json>

Exit 0 + "PASS" when valid. Exit 1 + "FAIL <path> <reason-code>" lines otherwise.
Security: never prints field VALUES — only JSON paths and fixed reason codes — so text
planted in the file cannot reach the caller's context (prompt-injection control,
POL-VAL-001 §8). Unknown keys are reported by position, not by name.
"""

import json
import re
import sys

TS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?(\.\d+)?Z$")
SHA = re.compile(r"^[0-9a-f]{7,40}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
RUN_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
NCT = re.compile(r"^NCT\d{8}$")
OUTCOMES = {"success", "partial", "failed", "aborted"}
ACTIONS = ("create", "comment", "unchanged", "quarantined", "error")
TOP = (
    "schema_version",
    "generated_at",
    "code_version",
    "chain_verified",
    "chain_head_sha256",
    "entries",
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

    if "schema_version" in doc and doc["schema_version"] != "1":
        errors.append("$.schema_version bad_value")
    for key in ("generated_at", "first_ts", "last_ts"):
        if key in doc and not is_str(doc[key], TS):
            errors.append(f"$.{key} bad_timestamp")
    if "code_version" in doc and not is_str(doc["code_version"], SHA):
        errors.append("$.code_version bad_sha")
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
