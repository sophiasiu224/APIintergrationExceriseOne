"""PreToolUse hook: refuse `gh pr create` until a fresh, non-blocked security review exists.

Vendored into the repo from the user-level security-reviewer install so the gate is
version-controlled and present on every clone (security review 2026-11-29, finding F5).
Registered in .claude/settings.json (matcher "Bash|PowerShell") via $CLAUDE_PROJECT_DIR.

A review counts when a report in docs/security-reviews/*.md has front matter with
schema secrev-report/1, branch == current branch, and a `head` commit whose code
(everything outside docs/security-reviews/) is identical to the current HEAD.
Among the reports that match the current code, any verdict other than
`ready-for-human-review` blocks; otherwise the gate passes. File names are never used for
ordering, so `-2` / `-10` suffixes can't let an older verdict win (re-review 2026-11-29, F2).
`git` is resolved to an absolute path and refused if it sits in the working directory (F7).
A tool event that isn't a JSON object fails closed (F3).

Limits (defence in depth, NOT a security boundary):
- It only stops the agent. A human can still open the PR themselves; that is the override.
- An agent could write a false report. The report is a reviewable artefact in the PR,
  and a human still reviews it.
- It does not catch PRs opened by other routes (gh api, the web UI) [ASSUMPTION: acceptable].

Protocol: JSON on stdin; exit 2 blocks and stderr is shown to the agent. Messages
are fixed reason codes. Nothing read from report files is ever echoed.
Ref: URS-22; POL-VAL-001 §11.
"""

import json
import os
import re
import shutil
import subprocess
import sys

PR_CREATE = re.compile(r"(?i)(?:^|[\s;&|(`])gh(?:\.exe)?\s+pr\s+(?:create|new)\b")
REPORT_DIR = "docs/security-reviews"
SCHEMA = "secrev-report/1"
ALLOW_VERDICT = "ready-for-human-review"
SHA = re.compile(r"^[0-9a-f]{40}$")

MESSAGES = {
    "SECREV-GATE-NO-REPORT": "no security review report for this branch in "
    f"{REPORT_DIR}/. Run the security-reviewer agent first.",
    "SECREV-GATE-STALE": "code changed since the last security review. Re-run the "
    "security-reviewer agent.",
    "SECREV-GATE-BLOCKED": "the latest security review verdict is not "
    f"'{ALLOW_VERDICT}'. Resolve the blockers and re-review.",
    "SECREV-GATE-ERROR": "could not verify the security review (git or file error). "
    "Failing closed.",
}


def is_pr_create(command):
    return bool(command) and bool(PR_CREATE.search(command))


def _git_exe():
    """Absolute path to git, never one found in the current directory."""
    exe = shutil.which("git")
    if not exe or not os.path.isabs(exe):
        raise RuntimeError("git")
    if os.path.dirname(os.path.realpath(exe)) == os.path.realpath(os.getcwd()):
        raise RuntimeError("git")
    return exe


def _git(repo, *args):
    # Fixed git argv, no shell; values come from git itself or validated SHAs.
    r = subprocess.run(  # noqa: S603
        [_git_exe(), "-C", repo, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if r.returncode not in (0, 1):
        raise RuntimeError("git")
    return r


def _front_matter(path):
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read(4096)
    except OSError:
        return None
    m = re.match(r"---\r?\n(.*?)\r?\n---", text, re.S)
    if not m:
        return None
    fields = {}
    for line in m.group(1).splitlines():
        k, sep, v = line.partition(":")
        if sep:
            fields[k.strip()] = v.strip()
    return fields


def decide(repo):
    """Return None to allow, or a reason code to block."""
    top = _git(repo, "rev-parse", "--show-toplevel")
    branch = _git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    if top.returncode or branch.returncode:
        return "SECREV-GATE-ERROR"
    root, branch = top.stdout.strip(), branch.stdout.strip()
    rdir = os.path.join(root, REPORT_DIR)
    names = os.listdir(rdir) if os.path.isdir(rdir) else []
    found_for_branch = False
    fresh_verdicts = []
    for name in names:
        if not name.endswith(".md"):
            continue
        fm = _front_matter(os.path.join(rdir, name))
        if not fm or fm.get("schema") != SCHEMA or fm.get("branch") != branch:
            continue
        found_for_branch = True
        head = fm.get("head", "")
        if not SHA.match(head):
            continue
        same = _git(root, "diff", "--quiet", head, "HEAD", "--", ".", f":(exclude){REPORT_DIR}")
        if same.returncode == 0:
            fresh_verdicts.append(fm.get("verdict"))
    if fresh_verdicts:
        ok = all(v == ALLOW_VERDICT for v in fresh_verdicts)
        return None if ok else "SECREV-GATE-BLOCKED"
    return "SECREV-GATE-STALE" if found_for_branch else "SECREV-GATE-NO-REPORT"


def main():
    try:
        event = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        return 0
    tool_input = event.get("tool_input") if isinstance(event, dict) else None
    if not isinstance(tool_input, dict):
        print("Blocked [SECREV-GATE-ERROR]: " + MESSAGES["SECREV-GATE-ERROR"], file=sys.stderr)
        return 2
    command = tool_input.get("command")
    if not isinstance(command, str) or not is_pr_create(command):
        return 0
    try:
        reason = decide(event.get("cwd") or os.getcwd())
    except (RuntimeError, OSError):
        reason = "SECREV-GATE-ERROR"
    if reason is None:
        return 0
    print(f"Blocked [{reason}]: {MESSAGES[reason]}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
