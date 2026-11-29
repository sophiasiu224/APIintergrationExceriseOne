"""PreToolUse guard for the test-writer subagent (registered in its frontmatter only).

Turns the agent's instruction-only rules into enforced ones (security review 2026-11-29, F2):
- Bash/PowerShell: only `python -I -m unittest ...` (no shell metacharacters) and
  `git rev-parse HEAD`.
- Write/Edit: only files under tests/ or docs/validation/coverage/.
- Read/Grep/Glob: never under src/ (black-box rule: tests come from the requirement, not the code).
- Any other tool, or an unreadable event: blocked (fails closed).

Never echoes the input: prints only fixed reason codes (prompt-injection control).
Defence in depth, NOT a security boundary. Ref: POL-VAL-001 §6 row 2, §7; URS-22.
Protocol: JSON on stdin; exit 2 blocks the call and stderr is shown to the agent.
"""

import json
import os
import re
import sys

SHELL_TOOLS = {"Bash", "PowerShell"}
WRITE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
READ_TOOLS = {"Read", "Grep", "Glob"}

UNITTEST = re.compile(r"^python(?:3)?(?:\.exe)? -I -m unittest(?: [\w./\\:*=\"-]+)*$")
GIT_HEAD = re.compile(r"^git rev-parse HEAD$")
META = re.compile(r"[;&|`$<>(){}\n\r]")
WRITE_ROOTS = ("tests/", "docs/validation/coverage/")

MESSAGES = {
    "TW-GUARD-SHELL": "test-writer may only run `python -I -m unittest ...` "
    "or `git rev-parse HEAD`.",
    "TW-GUARD-WRITE": "test-writer may only write under tests/ or docs/validation/coverage/.",
    "TW-GUARD-SRC": "test-writer must not read implementation code under src/ (black-box rule).",
    "TW-GUARD-TOOL": "tool not allowed for test-writer.",
    "TW-GUARD-INPUT": "could not read the tool call. Failing closed.",
}


def _rel(path, root):
    """Project-relative POSIX path, or None if it escapes the project."""
    p = path.replace("\\", "/")
    r = root.replace("\\", "/").rstrip("/")
    if r and p.lower().startswith(r.lower() + "/"):
        p = p[len(r) + 1 :]
    elif re.match(r"^([A-Za-z]:)?/", p):
        return None  # absolute path outside the project
    parts = []
    for seg in p.split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            if not parts:
                return None
            parts.pop()
        else:
            parts.append(seg)
    return "/".join(parts)


def _under_src(text, root):
    if not isinstance(text, str) or not text:
        return False
    rel = _rel(text, root)
    if rel is None:
        return False
    return rel == "src" or rel.startswith("src/") or "/src/" in "/" + rel


def decide(event):
    tool = event.get("tool_name")
    ti = event.get("tool_input") or {}
    root = event.get("cwd") or os.getcwd()
    if tool in SHELL_TOOLS:
        cmd = (ti.get("command") or "").strip()
        if META.search(cmd) or not (UNITTEST.match(cmd) or GIT_HEAD.match(cmd)):
            return "TW-GUARD-SHELL"
        return "TW-GUARD-SRC" if re.search(r"(^|[\s\"/\\])src([/\\\s\"]|$)", cmd) else None
    if tool in WRITE_TOOLS:
        path = ti.get("file_path") or ti.get("notebook_path") or ""
        rel = _rel(path, root) if path else None
        if not rel or not rel.startswith(WRITE_ROOTS):
            return "TW-GUARD-WRITE"
        return None
    if tool in READ_TOOLS:
        for key in ("file_path", "path", "pattern", "glob"):
            if _under_src(ti.get(key), root):
                return "TW-GUARD-SRC"
        if tool == "Grep" and not ti.get("path"):
            return "TW-GUARD-SRC"  # a repo-wide content search would read src/
        return None
    return "TW-GUARD-TOOL"


def main():
    try:
        event = json.load(sys.stdin)
        reason = decide(event) if isinstance(event, dict) else "TW-GUARD-INPUT"
    except (json.JSONDecodeError, ValueError, AttributeError, TypeError):
        reason = "TW-GUARD-INPUT"
    if reason is None:
        return 0
    print(f"Blocked [{reason}]: {MESSAGES[reason]}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
