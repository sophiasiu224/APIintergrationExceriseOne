"""Tests for scripts/run_pip_audit.py. Ref: URS-22; RSK-03; security review 3, F1.

Run: python -I -m unittest discover -s tests
"""

import importlib.util
import pathlib
import sys
import unittest
from unittest import mock

SCRIPT = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "run_pip_audit.py"


def load():
    spec = importlib.util.spec_from_file_location("run_pip_audit", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestRunPipAudit(unittest.TestCase):
    def setUp(self):
        self.mod = load()

    def test_child_runs_isolated_from_this_python(self):
        """The child is `<this python> -I -m pip_audit`, so a planted module can't shadow it."""
        argv = self.mod.build_argv()
        self.assertEqual(argv[0], sys.executable)
        self.assertEqual(argv[1:4], ["-I", "-m", "pip_audit"])

    def test_audits_every_requirements_file_strictly(self):
        argv = self.mod.build_argv()
        self.assertIn("--strict", argv)
        files = [argv[i + 1] for i, a in enumerate(argv) if a == "-r"]
        self.assertEqual(files, ["requirements.txt", "requirements-dev.txt", "requirements-ci.txt"])

    def test_returns_child_exit_code_without_a_shell(self):
        fake = mock.Mock(returncode=1)
        with mock.patch.object(self.mod.subprocess, "run", return_value=fake) as run:
            self.assertEqual(self.mod.main(), 1)
        args, kwargs = run.call_args
        self.assertEqual(args[0], self.mod.build_argv())
        self.assertNotIn("shell", kwargs)


if __name__ == "__main__":
    unittest.main()
