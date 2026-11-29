"""`trialwatch fetch`: summary content and exit codes. Read-only, no network.

Ref: URS-02, URS-10; ADR-0001 D10; api-client-standards REL-08, SEC-05.
"""

import argparse
import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fakes import FakeResponse, FakeSession, page, study, version  # noqa: E402

from trialwatch import cli  # noqa: E402
from trialwatch.source.ctgov import CtGovClient  # noqa: E402


class TestFetchCommand(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def run_fetch(self, script):
        client = CtGovClient(session=FakeSession(script), sleep=lambda s: None, rand=lambda: 0)
        args = argparse.Namespace(dead_letter_dir=self.dir)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.run_fetch(args, client=client)
        return code, json.loads(out.getvalue())

    def test_clean_fetch_exits_0_with_summary(self):
        code, summary = self.run_fetch(
            [version(), page([study("NCT00000001"), study("NCT00000002")], total=2), version()]
        )
        self.assertEqual(code, cli.EXIT_OK)
        self.assertEqual(summary["outcome"], "success")
        self.assertEqual((summary["valid"], summary["quarantined"]), (2, 0))
        self.assertEqual(summary["statuses"], {"RECRUITING": 2})

    def test_quarantined_record_exits_1(self):
        """URS-10: no silent failures."""
        code, summary = self.run_fetch(
            [version(), page([study("NCT00000001"), study(nct="bad")], total=2), version()]
        )
        self.assertEqual(code, cli.EXIT_RECORD_FAILURES)
        self.assertEqual(summary["outcome"], "partial")
        self.assertEqual(summary["reasons"], {"NCT_ID_INVALID": 1})
        self.assertIn("dead_letter_file", summary)

    def test_incomplete_fetch_exits_2(self):
        code, summary = self.run_fetch([version(), page([study()], total=3), version()])
        self.assertEqual(code, cli.EXIT_ABORTED)
        self.assertFalse(summary["complete"])

    def test_bad_request_exits_4(self):
        code, summary = self.run_fetch([version(), FakeResponse(400)])
        self.assertEqual(code, cli.EXIT_CONFIG)
        self.assertEqual(summary["error"], "SOURCE_HTTP_4XX")

    def test_source_down_exits_2(self):
        code, summary = self.run_fetch([FakeResponse(503)] * 3)
        self.assertEqual(code, cli.EXIT_ABORTED)
        self.assertEqual(summary["error"], "SOURCE_RETRIES_EXHAUSTED")

    def test_summary_holds_no_study_text(self):
        """SEC-05: counts, IDs, enums and hashes only. Covers every source value the summary
        prints, including phases (review F1)."""
        raw = study(
            title="TITLE-MARKER",
            descriptionModule__briefSummary="SUMMARY-MARKER",
            designModule__phases=["PHASE-MARKER"],
            designModule__studyType="TYPE-MARKER",
        )
        _, summary = self.run_fetch([version(), page([raw], total=1), version()])
        text = json.dumps(summary)
        for marker in ("TITLE-MARKER", "SUMMARY-MARKER", "PHASE-MARKER", "TYPE-MARKER"):
            self.assertNotIn(marker, text)
        self.assertEqual(summary["sample"][0]["phases"], ["UNRECOGNISED"])

    def test_injected_api_version_never_reaches_the_summary(self):
        """Review F1: a bad apiVersion aborts the fetch; it is never printed."""
        bad = FakeResponse(body={"apiVersion": "VERSION-MARKER", "dataTimestamp": "x"})
        code, summary = self.run_fetch([bad])
        self.assertEqual(code, cli.EXIT_ABORTED)
        self.assertNotIn("VERSION-MARKER", json.dumps(summary))


if __name__ == "__main__":
    unittest.main()
