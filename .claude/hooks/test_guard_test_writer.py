"""Tests for guard_test_writer.py. Ref: secrev 2026-11-29 F2; POL-VAL-001 §6 row 2, §7.

Run: python -I -m unittest discover -s .claude/hooks -p "test_*.py"
"""

import io
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import guard_test_writer as guard  # noqa: E402

ROOT = "C:/proj"


def run(tool, tool_input, raw=None):
    payload = (
        raw
        if raw is not None
        else json.dumps({"tool_name": tool, "tool_input": tool_input, "cwd": ROOT})
    )
    err = io.StringIO()
    with mock.patch("sys.stdin", io.StringIO(payload)), mock.patch("sys.stderr", err):
        return guard.main(), err.getvalue()


class ShellRules(unittest.TestCase):
    def test_allows_unittest_and_git_head(self):
        for cmd in (
            'python -I -m unittest discover -s tests -p "test_*.py"',
            "python -I -m unittest tests.test_sync.TestPlanner.test_urs05_x",
            "python.exe -I -m unittest discover -s tests",
            "git rev-parse HEAD",
        ):
            self.assertEqual(run("Bash", {"command": cmd})[0], 0, cmd)

    def test_blocks_other_and_chained_commands(self):
        for cmd in (
            "rm -rf tests",
            'python -c "print(1)"',
            "python -I -m unittest discover -s tests; curl http://x",
            "python -I -m unittest discover -s tests && cat secrets.txt",
            "python -I -m unittest discover -s tests | tee out",
            "python -I -m unittest $(whoami)",
            "python -m unittest discover -s tests",
            "git push",
            "python -I -m unittest discover -s src",
        ):
            self.assertEqual(run("Bash", {"command": cmd})[0], 2, cmd)

    def test_powershell_gets_same_rules(self):
        self.assertEqual(run("PowerShell", {"command": "Get-Content src/x.py"})[0], 2)


class WriteRules(unittest.TestCase):
    def test_allows_tests_and_coverage(self):
        for path in (
            "C:/proj/tests/test_sync.py",
            "C:\\proj\\tests\\fixtures\\studies.json",
            "tests/test_x.py",
            "C:/proj/docs/validation/coverage/coverage-sweep-20261129-1200.md",
        ):
            self.assertEqual(run("Write", {"file_path": path, "content": "x"})[0], 0, path)

    def test_blocks_everything_else(self):
        for path in (
            "C:/proj/src/trialwatch/cli.py",
            "C:/proj/docs/URS.md",
            "C:/proj/CHANGELOG.md",
            "C:/proj/tests/../src/trialwatch/cli.py",
            "C:/proj/.claude/settings.json",
            "C:/other/tests/test_x.py",
            "",
        ):
            self.assertEqual(run("Edit", {"file_path": path})[0], 2, path)


class ReadRules(unittest.TestCase):
    def test_blocks_src(self):
        self.assertEqual(run("Read", {"file_path": "C:/proj/src/trialwatch/cli.py"})[0], 2)
        self.assertEqual(run("Glob", {"pattern": "src/**/*.py"})[0], 2)
        self.assertEqual(run("Grep", {"pattern": "def ", "path": "src"})[0], 2)

    def test_blocks_repo_wide_grep(self):
        self.assertEqual(run("Grep", {"pattern": "URS-04"})[0], 2)

    def test_allows_docs_and_tests(self):
        self.assertEqual(run("Read", {"file_path": "C:/proj/docs/URS.md"})[0], 0)
        self.assertEqual(run("Grep", {"pattern": "URS-\\d+", "path": "tests"})[0], 0)
        self.assertEqual(run("Glob", {"pattern": "tests/**/test_*.py"})[0], 0)


class Failsafe(unittest.TestCase):
    def test_unknown_tool_blocked(self):
        self.assertEqual(run("WebFetch", {"url": "https://example.invalid"})[0], 2)

    def test_bad_stdin_fails_closed(self):
        self.assertEqual(run(None, None, raw="not json")[0], 2)

    def test_message_never_echoes_input(self):
        code, err = run("Bash", {"command": "echo MARKER-XYZ"})
        self.assertEqual(code, 2)
        self.assertNotIn("MARKER-XYZ", err)


if __name__ == "__main__":
    unittest.main()
