"""Tests for block_audit_access.py. Ref: POL-VAL-001 §8.5.

Run: python -I -m unittest discover -s .claude/hooks -p "test_*.py"
"""

import io
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import block_audit_access as hook  # noqa: E402

ROOT = "C:/proj"


def run(tool_input, cwd=ROOT):
    stdin = io.StringIO(json.dumps({"tool_name": "Bash", "tool_input": tool_input, "cwd": cwd}))
    with mock.patch("sys.stdin", stdin), mock.patch("sys.stderr", io.StringIO()):
        return hook.main()


class BlockAuditAccessTests(unittest.TestCase):
    def test_blocks_relative_shell_reads(self):
        for cmd in (
            "cat audit/audit.jsonl",
            "head ./audit/x",
            "type audit\\a.jsonl",
            "ls audit",
            "grep -r NCT audit/",
            "cat 'audit/a.jsonl'",
        ):
            self.assertEqual(run({"command": cmd}), 2, cmd)

    def test_blocks_absolute_project_path(self):
        self.assertEqual(run({"command": "cat C:\\proj\\audit\\a.jsonl"}), 2)
        self.assertEqual(run({"path": "C:/proj/audit"}), 2)

    def test_blocks_grep_and_glob_fields(self):
        self.assertEqual(run({"pattern": "x", "path": "audit/"}), 2)
        self.assertEqual(run({"pattern": "audit/**/*.jsonl"}), 2)

    def test_blocks_edit_and_write_file_paths(self):
        """F1 (secrev 2026-11-29): Edit/Write into audit/ is blocked, not only reads."""
        for path in (
            "C:/proj/audit/audit.jsonl",
            "C:\\proj\\audit\\audit.jsonl",
            "audit/audit.jsonl",
            "./audit/new.jsonl",
        ):
            self.assertEqual(run({"file_path": path, "content": "x"}), 2, path)

    def test_allows_edit_of_audittrail_package(self):
        for path in (
            "C:/proj/src/trialwatch/audittrail/writer.py",
            "C:/proj/evidence/audit-summary.json",
        ):
            self.assertEqual(run({"file_path": path, "content": "x"}), 0, path)

    def test_allows_unrelated_and_lookalike_paths(self):
        for cmd in (
            "cat evidence/audit-summary.json",
            "ls docs/validation",
            "cat src/trialwatch/audit/writer.py",
            "pytest -q tests/test_audit_log.py",
            "python -I .claude/skills/validation-pack/scripts/check_audit_summary.py "
            "evidence/audit-summary.json",
        ):
            self.assertEqual(run({"command": cmd}), 0, cmd)

    def test_blocks_notebook_path(self):
        """Re-review F3: NotebookEdit's notebook_path is checked too."""
        self.assertEqual(run({"notebook_path": "C:/proj/audit/x.ipynb"}), 2)
        self.assertEqual(run({"notebook_path": "C:/proj/notebooks/x.ipynb"}), 0)

    def test_non_object_event_fails_closed(self):
        """Re-review F3: valid JSON that isn't an object is refused."""
        for raw in ("[]", "42", '{"tool_input": "cat audit/x"}'):
            with mock.patch("sys.stdin", io.StringIO(raw)), mock.patch("sys.stderr", io.StringIO()):
                self.assertEqual(hook.main(), 2, raw)

    def test_bad_stdin_does_not_block(self):
        with mock.patch("sys.stdin", io.StringIO("not json")):
            self.assertEqual(hook.main(), 0)


if __name__ == "__main__":
    unittest.main()
