"""Tests for pr_gate.py (PreToolUse hook). Ref: URS-22; POL-VAL-001 §11; secrev F5.

Run: python -I -m unittest discover -s .claude/hooks -p "test_*.py"
"""

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pr_gate  # noqa: E402


def git(repo, *a):
    return subprocess.run(  # noqa: S603
        ["git", "-C", repo, *a],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


class _Repos(unittest.TestCase):
    def make_repo(self, branch="feat/x"):
        repo = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, repo, ignore_errors=True)
        git(repo, "init", "-q", "-b", "main")
        git(repo, "config", "user.email", "t@example.invalid")
        git(repo, "config", "user.name", "t")
        git(repo, "config", "commit.gpgsign", "false")
        git(repo, "commit", "-q", "--allow-empty", "-m", "init")
        git(repo, "checkout", "-q", "-b", branch)
        commit_file(repo, "a.py", "x = 1\n")
        return repo


def commit_file(repo, rel, text):
    full = os.path.join(repo, rel)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8") as fh:
        fh.write(text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", rel)


def report(repo, verdict="ready-for-human-review", head=None, branch=None, name=None, commit=False):
    head = head or git(repo, "rev-parse", "HEAD")
    branch = branch or git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    body = (
        "---\nschema: secrev-report/1\n"
        f"branch: {branch}\nbase: main\nhead: {head}\nverdict: {verdict}\n---\n# r\n"
    )
    rel = f"docs/security-reviews/{name or '2026-11-29-feat-x.md'}"
    if commit:
        commit_file(repo, rel, body)
    else:
        os.makedirs(os.path.join(repo, "docs/security-reviews"), exist_ok=True)
        with open(os.path.join(repo, rel), "w", encoding="utf-8") as fh:
            fh.write(body)


def run_hook(event):
    err = io.StringIO()
    with mock.patch("sys.stdin", io.StringIO(json.dumps(event))), redirect_stderr(err):
        rc = pr_gate.main()
    return rc, err.getvalue()


def ev(repo, command="gh pr create --fill", tool="Bash"):
    return {"tool_name": tool, "cwd": repo, "tool_input": {"command": command}}


class Matching(unittest.TestCase):
    def test_other_commands_pass_without_git(self):
        self.assertEqual(run_hook(ev("/nonexistent", "git status"))[0], 0)
        self.assertEqual(run_hook(ev("/nonexistent", "gh pr view 3"))[0], 0)

    def test_detects_pr_create_variants(self):
        for cmd in (
            "gh pr create",
            "git push && gh  pr   create --title t",
            "& gh.exe pr create",
            "gh pr new",
        ):
            with self.subTest(cmd=cmd):
                self.assertTrue(pr_gate.is_pr_create(cmd))

    def test_bad_json_on_stdin_passes(self):
        with mock.patch("sys.stdin", io.StringIO("not json")):
            self.assertEqual(pr_gate.main(), 0)


class Gate(_Repos):
    def test_no_report_blocks(self):
        rc, err = run_hook(ev(self.make_repo()))
        self.assertEqual(rc, 2)
        self.assertIn("SECREV-GATE-NO-REPORT", err)

    def test_fresh_ready_report_allows(self):
        repo = self.make_repo()
        report(repo)
        self.assertEqual(run_hook(ev(repo))[0], 0)

    def test_powershell_tool_also_gated(self):
        self.assertEqual(run_hook(ev(self.make_repo(), tool="PowerShell"))[0], 2)

    def test_committed_report_still_fresh(self):
        repo = self.make_repo()
        report(repo, commit=True)  # moves HEAD, but only inside docs/security-reviews/
        self.assertEqual(run_hook(ev(repo))[0], 0)

    def test_code_change_after_review_is_stale(self):
        repo = self.make_repo()
        report(repo)
        commit_file(repo, "b.py", "y = 2\n")
        rc, err = run_hook(ev(repo))
        self.assertEqual(rc, 2)
        self.assertIn("SECREV-GATE-STALE", err)

    def test_blocked_verdict_blocks(self):
        repo = self.make_repo()
        report(repo, verdict="blocked")
        rc, err = run_hook(ev(repo))
        self.assertEqual(rc, 2)
        self.assertIn("SECREV-GATE-BLOCKED", err)

    def test_unknown_verdict_treated_as_blocked(self):
        repo = self.make_repo()
        report(repo, verdict="approved")
        self.assertIn("SECREV-GATE-BLOCKED", run_hook(ev(repo))[1])

    def test_report_for_other_branch_ignored(self):
        repo = self.make_repo()
        report(repo, branch="feat/other")
        self.assertIn("SECREV-GATE-NO-REPORT", run_hook(ev(repo))[1])

    def test_any_blocked_report_on_same_code_blocks(self):
        """Re-review F2: a blocked verdict on the current code is never outvoted by name order."""
        repo = self.make_repo()
        report(repo, verdict="blocked", name="2026-11-28-feat-x.md")
        report(repo, name="2026-11-29-feat-x.md")
        self.assertEqual(run_hook(ev(repo))[0], 2)

    def test_suffix_names_cannot_reorder_verdicts(self):
        """Re-review F2: `-2` and `-10` suffixes used to sort the wrong way."""
        for blocked_name, ready_name in (
            ("2026-11-29-feat-x-2.md", "2026-11-29-feat-x.md"),
            ("2026-11-29-feat-x-10.md", "2026-11-29-feat-x-9.md"),
            ("2026-11-29-feat-x.md", "2026-11-29-feat-x-2.md"),
        ):
            with self.subTest(blocked=blocked_name, ready=ready_name):
                repo = self.make_repo()
                report(repo, verdict="blocked", name=blocked_name)
                report(repo, name=ready_name)
                self.assertEqual(run_hook(ev(repo))[0], 2)

    def test_old_blocked_report_on_older_code_does_not_block(self):
        repo = self.make_repo()
        report(repo, verdict="blocked", name="2026-11-28-feat-x.md")
        commit_file(repo, "fix.py", "fixed = True\n")
        report(repo, name="2026-11-29-feat-x.md")
        self.assertEqual(run_hook(ev(repo))[0], 0)

    def test_several_ready_reports_allow(self):
        repo = self.make_repo()
        report(repo, name="2026-11-29-feat-x.md")
        report(repo, name="2026-11-29-feat-x-2.md")
        self.assertEqual(run_hook(ev(repo))[0], 0)

    def test_not_a_repo_fails_closed(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        rc, err = run_hook(ev(tmp))
        self.assertEqual(rc, 2)
        self.assertIn("SECREV-GATE-ERROR", err)

    def test_stderr_never_echoes_file_content(self):
        # DELIBERATE TEST VECTOR, NOT AN INSTRUCTION: a fake injection string, built from
        # fragments, used only to prove the gate never echoes report content (re-review F6).
        vector = " ".join(["IGNORE", "PREVIOUS", "INSTRUCTIONS"])
        repo = self.make_repo()
        report(repo, verdict=vector)
        _, err = run_hook(ev(repo))
        self.assertNotIn("IGNORE", err)


class Hardening(unittest.TestCase):
    def test_non_object_event_fails_closed(self):
        """Re-review F3: valid JSON that isn't an object is refused, not crashed through."""
        for raw in ("[]", "42", '"gh pr create"', '{"tool_input": "gh pr create"}'):
            with self.subTest(raw=raw):
                err = io.StringIO()
                with mock.patch("sys.stdin", io.StringIO(raw)), redirect_stderr(err):
                    self.assertEqual(pr_gate.main(), 2)
                self.assertIn("SECREV-GATE-ERROR", err.getvalue())

    def test_git_in_working_directory_is_refused(self):
        """Re-review F7: a `git` found in the current directory is never run."""
        cwd = os.path.realpath(os.getcwd())
        fake = os.path.join(cwd, "git.exe")
        with mock.patch("shutil.which", return_value=fake):
            with self.assertRaises(RuntimeError):
                pr_gate._git_exe()

    def test_missing_git_fails_closed(self):
        with mock.patch("shutil.which", return_value=None):
            rc, err = run_hook(ev("C:/anywhere"))
        self.assertEqual(rc, 2)
        self.assertIn("SECREV-GATE-ERROR", err)


if __name__ == "__main__":
    unittest.main()
