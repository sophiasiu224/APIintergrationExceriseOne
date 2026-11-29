"""Rendering, neutralisation and markers. Ref: docs/issue-format.md; ADR-0001 D4; RSK-06;
api-client-standards SEC-07."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fakes import study  # noqa: E402

from trialwatch.models import parse_study  # noqa: E402
from trialwatch.sink import render  # noqa: E402

REQ = "a" * 32


class TestNeutralise(unittest.TestCase):
    def test_mentions_refs_urls_and_markup_are_broken(self):
        out = render.cell("Ping @team see #12 at https://x.io <b>[x](y)</b> | pipe")
        self.assertNotIn("@team", out)
        self.assertNotIn("#12", out)
        self.assertNotIn("https://", out)
        self.assertNotIn("<b>", out)
        self.assertIn("\\|", out)

    def test_controls_stripped_whitespace_collapsed_and_capped(self):
        out = render.cell("a\x00b\n\nc‮d" + "x" * 500)
        self.assertNotIn("\x00", out)
        self.assertNotIn("\n", out)
        self.assertNotIn("‮", out)
        self.assertLessEqual(len(out), render.CELL_MAX)
        self.assertTrue(out.endswith("…"))

    def test_title_keeps_nct_prefix_and_limit(self):
        s = parse_study(study(title="@all " + "y" * 400))
        t = render.title(s)
        self.assertTrue(t.startswith("[NCT06323876] "))
        self.assertLessEqual(len(t), render.TITLE_MAX)
        self.assertNotIn("@all", t)


class TestMarkers(unittest.TestCase):
    def test_body_marker_round_trips(self):
        s = parse_study(study())
        body = render.issue_body(s, "run-1", "abc1234", "svc-trialwatch", REQ)
        m = render.parse_marker(body)
        self.assertEqual(m["kind"], "study")
        self.assertEqual(m["nct"], "NCT06323876")
        self.assertEqual(m["fp"], "sha256:" + s.fingerprint)
        self.assertEqual(m["req"], REQ)

    def test_tampered_or_partial_markers_are_rejected(self):
        good = render.issue_body(parse_study(study()), "r", "abc1234", "svc", REQ)
        first = good.split("\n", 1)[0]
        bad = [
            first.replace("NCT06323876", "NCT0632387"),
            first.replace(" -->", " extra=1 -->"),
            first.replace("kind=study", "kind=other"),
            first.replace(f"req={REQ}", ""),
            "text before\n" + good,
            first.replace("status=RECRUITING", "status=RECRUITING;rm"),
            None,
        ]
        for text in bad:
            with self.subTest(text=str(text)[:60]):
                self.assertIsNone(render.parse_marker(text))

    def test_free_text_never_reaches_the_body(self):
        s = parse_study(
            study(
                descriptionModule__briefSummary="SUMMARY-MARKER",
                eligibilityModule__eligibilityCriteria="ELIG-MARKER",
            )
        )
        body = render.issue_body(s, "r", "abc1234", "svc", REQ)
        self.assertNotIn("SUMMARY-MARKER", body)
        self.assertNotIn("ELIG-MARKER", body)
        self.assertIn("https://clinicaltrials.gov/study/NCT06323876", body)


class TestChangeAndLabels(unittest.TestCase):
    def test_change_comment_lists_only_changed_fields(self):
        old = parse_study(study())
        prev = render.parse_marker(render.issue_body(old, "r", "abc1234", "svc", REQ))
        new = parse_study(study(last_update="2027-01-15"))
        text = render.change_comment(prev, new, "r2", "abc1234", "b" * 32)
        self.assertIn("Last update posted:** 2024-08-16 → 2027-01-15", text)
        self.assertNotIn("Status changed", text)
        m = render.parse_marker(text)
        self.assertEqual((m["kind"], m["prev_fp"]), ("change", prev["fp"]))

    def test_labels_swap_status_and_keep_others(self):
        s = parse_study(study(status="COMPLETED"))
        labels = render.issue_labels(["trialwatch", "status:recruiting", "ai-draft", "mine"], s)
        self.assertEqual(labels, ["trialwatch", "ai-draft", "mine", "status:completed"])

    def test_status_label_catalogue_has_all_14(self):
        self.assertEqual(len(render.STATUS_LABELS), 14)
        self.assertIn("status:active-not-recruiting", render.STATUS_LABELS)


if __name__ == "__main__":
    unittest.main()
