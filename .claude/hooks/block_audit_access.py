"""PreToolUse hook: block agent access to the project's top-level audit/ directory.

Complements the Read(./audit/**) deny rule, which does not cover shell commands [VERIFY].
Ref: POL-VAL-001 §8.5 (pack tools must not read raw audit logs).

Defence in depth, NOT a security boundary: a determined shell obfuscation
(e.g. string concatenation) can evade a text match. Tamper-evidence comes from the
hash chain + externally recorded chain head, not from this hook.

Protocol: JSON on stdin; exit 2 blocks the call and stderr is shown to the agent.
"""

import json
import re
import sys

# "audit" as a path segment at the start of a path token, or right after the project dir.
TOKEN = re.compile(r"""(?:^|[\s"'=:;|&(<>`])(?:\./|\.\\)?audit(?:[/\\]|$|[\s"'])""")


def references_audit(text, project_dir):
    if not text:
        return False
    norm = text.replace("\\", "/")
    if project_dir:
        root = project_dir.replace("\\", "/").rstrip("/").lower()
        if f"{root}/audit/" in norm.lower() or norm.lower().rstrip("/") == f"{root}/audit":
            return True
    return bool(TOKEN.search(text))


def main():
    try:
        event = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        return 0  # not our concern; other controls still apply
    tool_input = event.get("tool_input") if isinstance(event, dict) else None
    if not isinstance(tool_input, dict):
        # Valid JSON that isn't an object: fail closed (re-review 2026-11-29, F3).
        print("Blocked: unreadable tool call. Failing closed.", file=sys.stderr)
        return 2
    project_dir = event.get("cwd") or ""
    fields = [
        tool_input.get(k)
        for k in ("command", "path", "file_path", "notebook_path", "pattern", "glob")
    ]
    if any(isinstance(f, str) and references_audit(f, project_dir) for f in fields):
        print(
            "Blocked: raw audit/ access is not allowed (POL-VAL-001 s8.5). "
            "Use the validated evidence/audit-summary.json instead.",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
