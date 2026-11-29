"""Tests for block_env_access.py. Ref: URS-15, RSK-03.

Run: python -I -m unittest discover -s .claude/hooks -p "test_*.py"
"""

import io
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import block_env_access as hook  # noqa: E402


def run(tool_input):
    stdin = io.StringIO(json.dumps({"tool_name": "Bash", "tool_input": tool_input, "cwd": "C:/p"}))
    err = io.StringIO()
    with mock.patch("sys.stdin", stdin), mock.patch("sys.stderr", err):
        return hook.main(), err.getvalue()


class BlockEnvAccessTests(unittest.TestCase):
    def test_blocks_shell_reads_of_env_files(self):
        for cmd in (
            "cat .env",
            "cat ./.env",
            "type .env",
            "Get-Content .\\.env",
            'cat "C:/p/.env"',
            "cat C:\\p\\.env",
            "cat .env.example",
            "head -1 .env.local",
            "cp .env /tmp/x",
            "grep TOKEN .env",
            "findstr TOKEN .env",
            "python -c \"print(open('.env').read())\"",
            "ls .env-backup",
        ):
            self.assertEqual(run({"command": cmd})[0], 2, cmd)

    def test_blocks_grep_and_glob_fields(self):
        self.assertEqual(run({"pattern": "TOKEN", "path": ".env"})[0], 2)
        self.assertEqual(run({"pattern": "**/.env*"})[0], 2)
        self.assertEqual(run({"file_path": "C:/p/.env.example"})[0], 2)

    def test_blocks_edit_and_write_file_paths(self):
        """F1 (secrev 2026-11-29): Edit/Write of .env files is blocked, not only reads."""
        for path in ("C:/p/.env", "C:\\p\\.env", ".env", "C:/p/.env.local", "./.env.example"):
            self.assertEqual(run({"file_path": path, "content": "X=1"})[0], 2, path)

    def test_allows_edit_of_lookalike_paths(self):
        for path in ("C:/p/.venv/pyvenv.cfg", "C:/p/docs/env-notes.md", "C:/p/src/config.py"):
            self.assertEqual(run({"file_path": path, "content": "x"})[0], 0, path)

    def test_allows_lookalikes(self):
        for cmd in (
            ".venv/Scripts/ruff check .",
            "python -c \"import os; os.environ.get('X')\"",
            "$env:SKIP='no-commit-to-branch'",
            "ls .envrc",
            "cat config/dev.env.txt",
            "pip install python-dotenv",
            "git status --short",
        ):
            self.assertEqual(run({"command": cmd})[0], 0, cmd)

    def test_message_never_echoes_input(self):
        code, err = run({"command": "cat .env # MARKER-XYZ"})
        self.assertEqual(code, 2)
        self.assertNotIn("MARKER-XYZ", err)
        self.assertNotIn("cat", err)

    def test_blocks_notebook_path(self):
        """Re-review F3: NotebookEdit's notebook_path is checked too."""
        self.assertEqual(run({"notebook_path": "C:/p/.env"})[0], 2)
        self.assertEqual(run({"notebook_path": "C:/p/notebooks/x.ipynb"})[0], 0)

    def test_non_object_event_fails_closed(self):
        """Re-review F3: valid JSON that isn't an object is refused."""
        for raw in ("[]", "42", '{"tool_input": "cat .env"}'):
            with mock.patch("sys.stdin", io.StringIO(raw)), mock.patch("sys.stderr", io.StringIO()):
                self.assertEqual(hook.main(), 2, raw)

    def test_bad_stdin_does_not_block(self):
        with mock.patch("sys.stdin", io.StringIO("not json")):
            self.assertEqual(hook.main(), 0)


if __name__ == "__main__":
    unittest.main()
