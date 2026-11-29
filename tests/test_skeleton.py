"""Skeleton tests: the package imports, every planned module exists, and the CLI is safe.

Ref: URS-09 (dry-run by default), URS-22 (controlled change); RSK-02; ADR-0001 D3.
"""

import contextlib
import importlib
import io
import unittest
from unittest import mock

from trialwatch import cli

PLANNED_MODULES = [
    "trialwatch.config",
    "trialwatch.models",
    "trialwatch.quarantine",
    "trialwatch.lock",
    "trialwatch.source.ctgov",
    "trialwatch.sink.github",
    "trialwatch.sync.index",
    "trialwatch.sync.planner",
    "trialwatch.sync.executor",
    "trialwatch.ai.drafter",
    "trialwatch.audittrail.writer",
    "trialwatch.audittrail.verify",
]


def run_cli(*argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = cli.main(list(argv))
    return code, out.getvalue()


class TestPackageLayout(unittest.TestCase):
    def test_every_planned_module_imports(self):
        for name in PLANNED_MODULES:
            with self.subTest(module=name):
                importlib.import_module(name)


class TestCliSafety(unittest.TestCase):
    def test_default_mode_is_dry_run(self):
        """URS-09: without --apply the run is a dry-run."""
        code, out = run_cli()
        self.assertEqual(code, 0)
        self.assertIn("mode=dry-run", out)

    def test_apply_flag_is_parsed(self):
        code, out = run_cli("--apply")
        self.assertEqual(code, 0)
        self.assertIn("mode=apply", out)

    def test_ai_is_off_by_default(self):
        """URS-20: the tool runs with AI switched off."""
        _, out = run_cli()
        self.assertIn("ai=off", out)

    def test_skeleton_makes_no_network_calls(self):
        """RSK-02: the skeleton never opens a connection, even with --apply."""
        with mock.patch("socket.socket", side_effect=AssertionError("network call")):
            code, _ = run_cli("--apply", "--ai")
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
