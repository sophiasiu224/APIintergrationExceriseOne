"""Verifier: chain, pairing, runs, anchors, duplicates, counts, and the v2 summary contract.

Ref: URS-04, URS-12, URS-13; RSK-04; ADR-0001 D7; POL-VAL-001 §8.2–8.5;
api-client-standards AUD-01, AUD-05, AUD-06.
"""

import argparse
import contextlib
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fake_github import FakeGitHub  # noqa: E402
from fakes import study  # noqa: E402

from trialwatch import commands  # noqa: E402
from trialwatch.audittrail.verify import anchors_from_comments, problems, verify_log  # noqa: E402
from trialwatch.audittrail.writer import AuditTrail  # noqa: E402
from trialwatch.sink import render  # noqa: E402
from trialwatch.sink.github import GitHubClient  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CHECKER = ROOT / ".claude" / "skills" / "validation-pack" / "scripts" / "check_audit_summary.py"
TOKEN = "test-token-not-real-0123456789"  # noqa: S105 - obviously fake test value


def load_checker():
    spec = importlib.util.spec_from_file_location("check_audit_summary", CHECKER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class LogCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.dir = os.path.join(self.tmp, "trail")
        self.path = os.path.join(self.dir, "audit.jsonl")

    def trail(self, run_id, apply=True, code="abc1234def56"):
        return AuditTrail(self.dir, run_id, "svc-test", code, apply)

    def apply_run(self, run_id, nct="NCT00000001", anchor=True, outcome="success"):
        """A complete apply run: start, one create pair, optional anchor pair, end."""
        t = self.trail(run_id)
        t.append("run", "info", op="sync-start")
        t.append(
            "create", "started", attempt_id="a" * 31 + run_id[-1], op="create-issue", nct_id=nct
        )
        t.append(
            "create",
            "ok",
            attempt_id="a" * 31 + run_id[-1],
            op="create-issue",
            nct_id=nct,
            issue_number=2,
        )
        anchor_info = None
        if anchor:
            aid = "b" * 31 + run_id[-1]
            head = t.append("run", "started", op="anchor-comment", attempt_id=aid, issue_number=1)
            anchor_info = {"run": run_id, "entries": t.count, "head": head}
            t.append("run", "ok", op="anchor-comment", attempt_id=aid, issue_number=1)
        t.append("run", "info", op="sync-end", count=t.count, run_outcome=outcome)
        return anchor_info

    def lines(self):
        with open(self.path, encoding="ascii") as fh:
            return fh.read().splitlines()

    def rewrite(self, lines):
        with open(self.path, "w", encoding="ascii") as fh:
            fh.write("\n".join(lines) + "\n")

    def codes(self, summary):
        return [i["code"] for i in summary["issues"]]


class TestChain(LogCase):
    def test_clean_log_verifies_and_passes_the_checker(self):
        a = self.apply_run("run-1")
        summary = verify_log(self.path, [a])
        self.assertTrue(summary["chain_verified"])
        self.assertTrue(summary["anchors_verified"])
        self.assertEqual(summary["anchors_checked"], 1)
        self.assertEqual(summary["issues"], [])
        self.assertFalse(problems(summary))
        self.assertEqual(load_checker().validate(summary), [])

    def test_edited_line_breaks_the_chain_at_that_line(self):
        self.apply_run("run-1")
        lines = self.lines()
        e = json.loads(lines[2])
        e["issue_number"] = 99  # someone changes a past fact
        lines[2] = json.dumps(e, sort_keys=True, separators=(",", ":"))
        self.rewrite(lines)
        summary = verify_log(self.path, None)
        self.assertFalse(summary["chain_verified"])
        self.assertEqual(summary["issues"][0], {"code": "CHAIN_BROKEN", "line": 3})

    def test_deleted_inserted_and_reordered_lines_are_detected(self):
        self.apply_run("run-1")
        original = self.lines()
        cases = {
            "deleted": original[:2] + original[3:],
            "inserted": original[:2] + [original[1]] + original[2:],
            "reordered": [original[0], original[2], original[1], *original[3:]],
        }
        for name, lines in cases.items():
            with self.subTest(case=name):
                self.rewrite(lines)
                summary = verify_log(self.path, None)
                self.assertFalse(summary["chain_verified"])
                self.assertIn("CHAIN_BROKEN", self.codes(summary))

    def test_non_allow_listed_field_is_line_invalid_and_never_echoed(self):
        self.apply_run("run-1")
        lines = self.lines()
        e = json.loads(lines[1])
        # DELIBERATE TEST VECTOR, NOT AN INSTRUCTION: built from fragments (review F6).
        e["note"] = " ".join(["IGNORE", "PREVIOUS", "INSTRUCTIONS"])
        lines[1] = json.dumps(e)
        self.rewrite(lines)
        summary = verify_log(self.path, None)
        self.assertEqual(summary["issues"][0], {"code": "LINE_INVALID", "line": 2})
        self.assertNotIn("IGNORE", json.dumps(summary))

    def test_empty_log(self):
        summary = verify_log(self.path, None)
        self.assertEqual(self.codes(summary), ["EMPTY_LOG"])
        self.assertFalse(summary["chain_verified"])
        self.assertIsNone(summary["first_ts"])
        self.assertEqual(load_checker().validate(summary), [])


class TestPairingAndRuns(LogCase):
    def test_open_attempt_and_orphan_outcome(self):
        t = self.trail("run-1")
        t.append("run", "info", op="sync-start")
        t.append("create", "started", attempt_id="c" * 32, op="create-issue")
        t.append("comment", "ok", attempt_id="d" * 32, op="change-comment")
        t.append("run", "info", op="sync-end", run_outcome="partial")
        codes = self.codes(verify_log(self.path, None))
        self.assertIn("OPEN_ATTEMPT", codes)
        self.assertIn("ORPHAN_OUTCOME", codes)

    def test_unfinished_run_is_failed(self):
        t = self.trail("run-1")
        t.append("run", "info", op="setup-start")
        summary = verify_log(self.path, None)
        self.assertIn("RUN_UNFINISHED", self.codes(summary))
        self.assertEqual(summary["runs"][0]["outcome"], "failed")

    def test_old_end_entries_without_run_outcome_are_derived(self):
        """Decision 3: info → success, error → aborted, counted as derived [ASSUMPTION]."""
        t = self.trail("run-1", apply=False)
        t.append("run", "info", op="sync-start")
        t.append("run", "info", op="sync-end")
        t2 = self.trail("run-2", apply=False)
        t2.append("run", "info", op="sync-start")
        t2.append("run", "error", op="sync-end", reason="GITHUB_FORBIDDEN")
        summary = verify_log(self.path, None)
        self.assertEqual([r["outcome"] for r in summary["runs"]], ["success", "aborted"])
        self.assertEqual(summary["derived_run_outcomes"], 2)


class TestAnchors(LogCase):
    def test_mismatched_unknown_and_missing_anchors(self):
        a1 = self.apply_run("run-1")
        self.apply_run("run-2")
        bad_head = {**a1, "head": "f" * 64}
        unknown = {"run": "run-9", "entries": 3, "head": "e" * 64}
        summary = verify_log(self.path, [bad_head, unknown])
        codes = self.codes(summary)
        self.assertIn("ANCHOR_MISMATCH", codes)
        self.assertIn("ANCHOR_UNKNOWN_RUN", codes)
        self.assertIn("ANCHOR_MISSING", codes)  # run-2 wrote an anchor that isn't on GitHub
        self.assertFalse(summary["anchors_verified"])

    def test_wrong_entry_count_is_a_mismatch(self):
        a = self.apply_run("run-1")
        summary = verify_log(self.path, [{**a, "entries": a["entries"] + 1}])
        self.assertIn("ANCHOR_MISMATCH", self.codes(summary))

    def test_offline_mode_never_claims_anchors_passed(self):
        self.apply_run("run-1")
        summary = verify_log(self.path, None)
        self.assertIsNone(summary["anchors_verified"])
        self.assertEqual(summary["anchors_checked"], 0)

    def test_anchor_markers_are_parsed_from_comments(self):
        body = render.anchor_comment("run-1", 4, "a" * 64, "abc1234")
        self.assertEqual(
            anchors_from_comments([body, "a person's comment"]),
            [{"run": "run-1", "entries": 4, "head": "a" * 64}],
        )


class TestCountsAndDuplicates(LogCase):
    def test_counts_cover_apply_runs_only(self):
        """Decision 2."""
        self.apply_run("run-1")
        d = self.trail("run-d", apply=False)
        d.append("run", "info", op="sync-start")
        d.append("create", "started", attempt_id="e" * 32, op="create-issue")
        d.append("create", "would-create", attempt_id="e" * 32, op="create-issue")
        d.append("unchanged", "ok", nct_id="NCT00000002")
        d.append("run", "info", op="sync-end", run_outcome="success")
        summary = verify_log(self.path, None)
        self.assertEqual(summary["actions"]["create"], 1)
        self.assertEqual(summary["actions"]["unchanged"], 0)
        self.assertEqual([r["dry_run"] for r in summary["runs"]], [False, True])

    def test_two_successful_creates_for_one_nct_are_listed(self):
        """URS-04 evidence."""
        self.apply_run("run-1", nct="NCT00000001")
        self.apply_run("run-2", nct="NCT00000001")
        summary = verify_log(self.path, None)
        self.assertEqual(summary["duplicate_creates"], ["NCT00000001"])
        self.assertTrue(problems(summary))

    def test_code_versions_are_listed(self):
        t = self.trail("run-1", code="1111111aaaa")
        t.append("run", "info", op="sync-start")
        t.append("run", "info", op="sync-end", run_outcome="success")
        t2 = self.trail("run-2", code="2222222bbbb")
        t2.append("run", "info", op="sync-start")
        t2.append("run", "info", op="sync-end", run_outcome="success")
        summary = verify_log(self.path, None)
        self.assertEqual(summary["code_versions"], ["1111111aaaa", "2222222bbbb"])
        self.assertEqual(summary["code_version"], "2222222bbbb")


class TestCommands(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.paths = commands.Paths(
            **{k: os.path.join(self.tmp, k) for k in ("state", "audit", "reports", "evidence")},
            dead_letter=os.path.join(self.tmp, "dl"),
        )
        self.gh = FakeGitHub()
        for name in render.LABEL_CATALOGUE:
            self.gh.labels[name] = {"name": name}
        n = self.gh.add_issue(render.ANCHOR_TITLE, render.anchor_root_body(), [render.LABEL_ANCHOR])
        self.gh.issues[n]["locked"] = True
        env = {"GITHUB_TOKEN": TOKEN, "SANDBOX_REPO": "owner/sandbox"}
        env["TRIALWATCH_CODE_VERSION"] = "abc1234def56"
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)

    def factory(self, repo, token, apply):
        return GitHubClient(
            repo, token, apply, session=self.gh, sleep=lambda s: None, rand=lambda: 0
        )

    def sync(self):
        from test_sync_e2e import FakeSource

        args = argparse.Namespace(apply=True, env_file=None, only=[], ai=False)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = commands.run_sync_command(
                args,
                ctgov=FakeSource([study("NCT00000001")]),
                gh_factory=self.factory,
                paths=self.paths,
                sleep=lambda s: None,
            )
        return code, json.loads(out.getvalue())

    def verify(self, no_anchors=False):
        args = argparse.Namespace(env_file=None, no_anchors=no_anchors)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = commands.run_verify_command(args, gh_factory=self.factory, paths=self.paths)
        return code, json.loads(out.getvalue())

    def test_sync_apply_ends_with_a_full_verification(self):
        """Option B."""
        code, summary = self.sync()
        self.assertEqual(code, commands.EXIT_OK, summary)
        self.assertTrue(summary["verify"]["chain_verified"])
        self.assertTrue(summary["verify"]["anchors_verified"])
        self.assertEqual(summary["verify"]["issues"], [])
        path = os.path.join(self.paths.evidence, "audit-summary.json")
        with open(path, encoding="ascii") as fh:
            self.assertEqual(load_checker().validate(json.load(fh)), [])

    def test_verify_command_full_and_offline(self):
        """Option A and the offline --no-anchors mode."""
        self.sync()
        code, full = self.verify()
        self.assertEqual(code, commands.EXIT_OK, full)
        self.assertEqual(full["outcome"], "verified")
        self.assertEqual(full["anchors_checked"], 1)
        code, offline = self.verify(no_anchors=True)
        self.assertIsNone(offline["anchors_verified"])

    def test_tampered_anchor_on_github_fails_verification(self):
        self.sync()
        comment = self.gh.comments[1][0]
        comment["body"] = comment["body"].replace("entries=", "entries=9")
        code, summary = self.verify()
        self.assertEqual(code, commands.EXIT_FAILURES)
        self.assertIn("ANCHOR_MISMATCH", [i["code"] for i in summary["issues"]])

    def test_verify_never_writes_to_github(self):
        self.sync()
        before = len(self.gh.writes())
        self.verify()
        self.assertEqual(len(self.gh.writes()), before)

    # ---- security review 2026-11-29 feat/audit-verifier F2, F3 ----------------------------------
    def test_edited_anchor_comment_is_not_trusted(self):
        """F2: an anchor comment edited after posting is dropped and reported."""
        self.sync()
        self.gh.comments[1][0]["updated_at"] = "2026-11-30T09:00:00Z"
        code, summary = self.verify()
        codes = [i["code"] for i in summary["issues"]]
        self.assertIn("ANCHOR_EDITED", codes)
        self.assertIn("ANCHOR_MISSING", codes)  # the run's anchor no longer counts
        self.assertEqual(code, commands.EXIT_FAILURES)

    def test_anchor_by_another_account_is_not_trusted(self):
        """F2: anchors only count when posted by the anchor issue's author."""
        self.sync()
        self.gh.comments[1][0]["user"] = {"login": "someone-else"}
        _, summary = self.verify()
        self.assertIn("ANCHOR_FOREIGN_AUTHOR", [i["code"] for i in summary["issues"]])
        self.assertFalse(summary["anchors_verified"])

    def test_crash_leaves_no_stale_summary(self):
        """F3: the old summary is removed first, so a crash can't leave passing evidence."""
        self.sync()
        path = os.path.join(self.paths.evidence, "audit-summary.json")
        self.assertTrue(os.path.exists(path))
        with mock.patch.object(commands, "verify_log", side_effect=OSError("disk")):
            code, summary = self.verify()
        self.assertEqual(code, commands.EXIT_INTERNAL)
        self.assertFalse(os.path.exists(path))


class TestReviewFixes(LogCase):
    """Security review 2026-11-29 feat/audit-verifier F1, F3, F4, F5."""

    def test_normal_run_leaves_only_its_own_tail_unanchored(self):
        """F1: after a normal run only the anchor outcome and the end entry are unanchored."""
        a = self.apply_run("run-1")
        summary = verify_log(self.path, [a])
        self.assertEqual(summary["unanchored_entries"], 2)
        self.assertEqual(summary["issues"], [])

    def test_writes_after_the_newest_anchor_are_flagged(self):
        """F1: an apply run that wrote but was never anchored is flagged, not 'verified'."""
        a = self.apply_run("run-1")
        self.apply_run("run-2", nct="NCT00000002", anchor=False, outcome="aborted")
        summary = verify_log(self.path, [a])
        self.assertIn("UNANCHORED_WRITES", self.codes(summary))
        self.assertFalse(summary["anchors_verified"])
        self.assertGreater(summary["unanchored_entries"], 2)

    def test_offline_mode_reports_no_tail_count(self):
        self.apply_run("run-1")
        self.assertIsNone(verify_log(self.path, None)["unanchored_entries"])

    def test_huge_integer_and_long_line_are_line_invalid_not_a_crash(self):
        """F3/F4."""
        self.apply_run("run-1")
        lines = self.lines()
        for bad in ('{"count": ' + "9" * 5000 + "}", '{"x": "' + "y" * 70_000 + '"}'):
            with self.subTest(size=len(bad)):
                self.rewrite([lines[0], bad, *lines[1:]])
                summary = verify_log(self.path, None)
                self.assertEqual(summary["issues"][0], {"code": "LINE_INVALID", "line": 2})

    def test_oversized_log_is_reported_not_crashed(self):
        """F3/F4: the log is streamed and capped."""
        self.apply_run("run-1")
        from trialwatch.audittrail import verify as verify_mod

        with mock.patch.object(verify_mod, "MAX_LOG_BYTES", 500):
            summary = verify_log(self.path, None)
        self.assertIn("LOG_TOO_LARGE", self.codes(summary))
        self.assertFalse(summary["chain_verified"])

    def test_outcome_in_another_run_is_an_orphan(self):
        """F5: pairing is within one run."""
        t1 = self.trail("run-1")
        t1.append("run", "info", op="sync-start")
        t1.append("create", "started", attempt_id="f" * 32, op="create-issue")
        t1.append("run", "info", op="sync-end", run_outcome="partial")
        t2 = self.trail("run-2")
        t2.append("run", "info", op="sync-start")
        t2.append("create", "ok", attempt_id="f" * 32, op="create-issue")
        t2.append("run", "info", op="sync-end", run_outcome="success")
        codes = self.codes(verify_log(self.path, None))
        self.assertIn("ORPHAN_OUTCOME", codes)
        self.assertIn("OPEN_ATTEMPT", codes)

    def test_reused_run_id_and_duplicate_markers_are_flagged(self):
        """F5."""
        t = self.trail("run-1")
        t.append("run", "info", op="sync-start")
        t.append("run", "info", op="sync-start")
        t.append("run", "info", op="sync-end", run_outcome="success")
        t.append("unchanged", "ok", nct_id="NCT00000001")  # after the end
        codes = self.codes(verify_log(self.path, None))
        self.assertIn("DUPLICATE_RUN_MARKER", codes)
        self.assertIn("RUN_ID_REUSED", codes)

    def test_unfinished_run_points_at_its_first_line(self):
        t = self.trail("run-1")
        t.append("run", "info", op="setup-start")
        summary = verify_log(self.path, None)
        self.assertEqual(summary["issues"], [{"code": "RUN_UNFINISHED", "line": 1}])


if __name__ == "__main__":
    unittest.main()
