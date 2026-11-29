"""End-to-end sync against an in-memory GitHub. No network.

Ref: URS-04 to URS-12, URS-14, URS-15; RSK-01, RSK-02, RSK-03, RSK-04, RSK-09, RSK-10, RSK-12;
api-client-standards TST-01 (1-6), TST-03, REL-02/03/04/05/08/09, AUD-01/04/05/06, SEC-01/05.
"""

import argparse
import contextlib
import hashlib
import io
import json
import logging
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fake_github import FakeGitHub, Resp  # noqa: E402
from fakes import study  # noqa: E402

from trialwatch import commands, config  # noqa: E402
from trialwatch.sink import render  # noqa: E402
from trialwatch.sink.github import GitHubClient, WritesDisabled  # noqa: E402
from trialwatch.source.ctgov import FetchResult  # noqa: E402

TOKEN = "test-token-not-real-0123456789"  # noqa: S105 - obviously fake test value
ENV = {
    "GITHUB_TOKEN": TOKEN,
    "SANDBOX_REPO": "owner/sandbox",
    "TRIALWATCH_CODE_VERSION": "abc1234def56",
}


class FakeSource:
    def __init__(self, raws):
        self.raws = raws

    def fetch_all(self):
        r = FetchResult(
            items=[(0, i, raw) for i, raw in enumerate(self.raws)],
            total_count=len(self.raws),
            pages=1,
            api_version="2.0.5",
            data_timestamp_before="2026-11-27T10:00:05",
            data_timestamp_after="2026-11-27T10:00:05",
        )
        return r


class SyncCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.paths = commands.Paths(
            state=os.path.join(self.tmp, "state"),
            audit=os.path.join(self.tmp, "audit"),
            reports=os.path.join(self.tmp, "reports"),
            dead_letter=os.path.join(self.tmp, "dead-letter"),
        )
        self.gh = FakeGitHub()
        patcher = mock.patch.dict(os.environ, ENV, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)

    # ---- helpers -------------------------------------------------------------------------
    def seed_setup(self):
        for name in render.LABEL_CATALOGUE:
            self.gh.labels[name] = {"name": name}
        self.gh.add_issue(render.ANCHOR_TITLE, render.anchor_root_body(), [render.LABEL_ANCHOR])

    def factory(self, repo, token, apply):
        return GitHubClient(
            repo, token, apply, session=self.gh, sleep=lambda s: None, rand=lambda: 0
        )

    def sync(self, raws, apply=False, only=(), ai=False):
        args = argparse.Namespace(apply=apply, env_file=None, only=list(only), ai=ai)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = commands.run_sync_command(
                args,
                ctgov=FakeSource(raws),
                gh_factory=self.factory,
                paths=self.paths,
                sleep=lambda s: None,
            )
        return code, json.loads(out.getvalue())

    def audit_entries(self):
        path = os.path.join(self.paths.audit, "audit.jsonl")
        with open(path, encoding="ascii") as fh:
            return [json.loads(line) for line in fh]

    def tracked(self):
        return [
            i for i in self.gh.issues.values() if "trialwatch" in [x["name"] for x in i["labels"]]
        ]


class TestDryRunAndCreate(SyncCase):
    def test_dry_run_makes_zero_writes_and_is_audited(self):
        """URS-09 | RSK-02 | TST-01.6 | AUD-04."""
        self.seed_setup()
        code, summary = self.sync([study("NCT00000001"), study("NCT00000002")])
        self.assertEqual(self.gh.writes(), [])
        self.assertEqual(code, commands.EXIT_OK)
        self.assertEqual(summary["result"]["would"], {"create-issue": 2})
        entries = [e for e in self.audit_entries() if e["action"] == "create"]
        self.assertEqual([e["outcome"] for e in entries], ["started", "would-create"] * 2)
        self.assertTrue(all(e["mode"] == "dry-run" and e["dry_run"] for e in entries))

    def test_dry_run_client_refuses_any_write(self):
        """RSK-02: the single write gate."""
        client = GitHubClient("owner/sandbox", TOKEN, apply=False, session=self.gh)
        with self.assertRaises(WritesDisabled):
            client.create_issue("t", "b", [])

    def test_apply_creates_one_issue_and_anchors_the_chain(self):
        """URS-04 | URS-12 | URS-13 | AUD-01."""
        self.seed_setup()
        code, summary = self.sync([study("NCT00000001")], apply=True)
        self.assertEqual(code, commands.EXIT_OK, summary)
        (issue,) = self.tracked()
        self.assertTrue(issue["title"].startswith("[NCT00000001] "))
        self.assertEqual(render.parse_marker(issue["body"])["nct"], "NCT00000001")
        self.assertIn("status:recruiting", [x["name"] for x in issue["labels"]])
        create = [e for e in self.audit_entries() if e["action"] == "create"]
        self.assertEqual([e["outcome"] for e in create], ["started", "ok"])
        self.assertEqual(create[0]["attempt_id"], create[1]["attempt_id"])
        anchor_comments = self.gh.comments[1]
        self.assertEqual(len(anchor_comments), 1)
        self.assertEqual(render.parse_marker(anchor_comments[0]["body"])["kind"], "anchor")
        self.assertTrue(summary["audit"]["anchored"])

    def test_audit_chain_links_every_entry(self):
        """URS-13 | AUD-06."""
        self.seed_setup()
        self.sync([study("NCT00000001")], apply=True)
        self.sync([study("NCT00000001")], apply=True)
        prev = "0" * 64
        for e in self.audit_entries():
            self.assertEqual(e["prev_hash"], prev)
            body = {k: v for k, v in e.items() if k != "entry_hash"}
            canonical = json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
            self.assertEqual(hashlib.sha256(canonical).hexdigest(), e["entry_hash"])
            prev = e["entry_hash"]

    def test_rerun_with_unchanged_source_makes_no_writes(self):
        """URS-05 | RSK-01: idempotent."""
        self.seed_setup()
        self.sync([study("NCT00000001")], apply=True)
        before = len(self.gh.writes())
        code, summary = self.sync([study("NCT00000001")], apply=True)
        content_writes = [
            w for w in self.gh.writes()[before:] if w != ("POST", "/issues/1/comments")
        ]
        self.assertEqual(content_writes, [])
        self.assertEqual(summary["result"]["unchanged"], 1)
        self.assertEqual(code, commands.EXIT_OK)


class TestChange(SyncCase):
    def test_status_change_comments_then_patches_and_swaps_label(self):
        """URS-06 | RSK-09."""
        self.seed_setup()
        self.sync([study("NCT00000001")], apply=True)
        code, summary = self.sync(
            [study("NCT00000001", status="COMPLETED", last_update="2027-01-15")], apply=True
        )
        self.assertEqual((summary["result"]["commented"], summary["result"]["patched"]), (1, 1))
        n = self.tracked()[0]["number"]
        self.assertIn("Status changed:** RECRUITING → COMPLETED", self.gh.comments[n][0]["body"])
        labels = [x["name"] for x in self.gh.issues[n]["labels"]]
        self.assertIn("status:completed", labels)
        self.assertNotIn("status:recruiting", labels)
        # a third run with the same data writes nothing more to the study
        _, s3 = self.sync(
            [study("NCT00000001", status="COMPLETED", last_update="2027-01-15")], apply=True
        )
        self.assertEqual(s3["result"]["unchanged"], 1)

    def test_comment_already_posted_means_patch_only(self):
        """ADR D5: a run that stopped between comment and patch doesn't comment twice."""
        self.seed_setup()
        self.sync([study("NCT00000001")], apply=True)
        changed = study("NCT00000001", last_update="2027-01-15")
        self.gh.fail("PATCH", r"/issues/2", Resp(500, {"message": "boom"}))
        self.gh.fail("GET", r"/issues/2", Resp(500, {"message": "boom"}))  # reconcile read fails
        self.sync([changed], apply=True)
        self.assertEqual(len(self.gh.comments[2]), 1)
        _, summary = self.sync([changed], apply=True)
        self.assertEqual(len(self.gh.comments[2]), 1)
        self.assertEqual(summary["result"]["patched"], 1)

    def test_date_regression_writes_nothing(self):
        self.seed_setup()
        self.sync([study("NCT00000001", last_update="2025-01-01")], apply=True)
        before = len(self.gh.writes())
        code, summary = self.sync([study("NCT00000001", last_update="2024-01-01")], apply=True)
        self.assertEqual(len(self.gh.writes()), before + 1)  # the anchor comment only
        self.assertEqual(summary["exceptions"], {"DATE_REGRESSION": 1})
        self.assertEqual(code, commands.EXIT_FAILURES)


class TestAmbiguousAndFailures(SyncCase):
    def test_timed_out_create_that_happened_is_reconciled_not_duplicated(self):
        """URS-07 | RSK-01 | REL-03 | TST-01.3."""
        self.seed_setup()
        self.gh.fail("POST", r"/issues", requests.ReadTimeout(), apply_first=True)
        code, summary = self.sync([study("NCT00000001")], apply=True)
        self.assertEqual(len(self.tracked()), 1)
        self.assertEqual(summary["result"]["reconciled"], 1)
        self.assertEqual(
            [c for c in self.gh.calls if c == ("POST", "/issues")], [("POST", "/issues")]
        )

    def test_timed_out_create_that_did_not_happen_is_not_resent(self):
        """URS-07: no blind retry; the next run's index decides."""
        self.seed_setup()
        self.gh.fail("POST", r"/issues", requests.ReadTimeout())
        code, summary = self.sync([study("NCT00000001")], apply=True)
        self.assertEqual(self.tracked(), [])
        self.assertEqual(summary["exceptions"].get("WRITE_UNCERTAIN"), 1)
        self.assertNotEqual(code, commands.EXIT_OK)
        _, again = self.sync([study("NCT00000001")], apply=True)
        self.assertEqual(len(self.tracked()), 1)
        self.assertEqual(again["result"]["created"], 1)

    def test_rate_limited_write_is_deferred_not_resent(self):
        """URS-08 | RSK-12: 429 → deferred; never resent in the same run."""
        self.seed_setup()
        self.gh.fail("POST", r"/issues", Resp(429, {"message": "x"}, {"Retry-After": "5"}))
        code, summary = self.sync([study("NCT00000001"), study("NCT00000002")], apply=True)
        self.assertEqual(summary["result"]["deferred"], 1)
        self.assertEqual(len(self.tracked()), 1)
        self.assertEqual(code, commands.EXIT_FAILURES)

    def test_failed_issue_list_blocks_all_writes(self):
        """REL-05 | TST-01.4: a lookup error is never 'not found'."""
        self.seed_setup()
        for _ in range(3):
            self.gh.fail("GET", r"/issues", Resp(502, {"message": "bad gateway"}))
        code, summary = self.sync([study("NCT00000001")], apply=True)
        self.assertEqual(self.gh.writes(), [])
        self.assertEqual(summary["error"], "GITHUB_RETRIES_EXHAUSTED")
        self.assertEqual(code, commands.EXIT_FAILURES)

    def test_failed_comment_lookup_blocks_that_change(self):
        self.seed_setup()
        self.sync([study("NCT00000001")], apply=True)
        for _ in range(3):
            self.gh.fail("GET", r"/issues/2/comments", Resp(503, {"message": "x"}))
        _, summary = self.sync([study("NCT00000001", last_update="2027-01-15")], apply=True)
        self.assertEqual(self.gh.comments[2], [])
        self.assertEqual(summary["exceptions"].get("LOOKUP_FAILED"), 1)

    def test_circuit_breaker_stops_the_run(self):
        """URS-10: abort after the failure threshold."""
        self.seed_setup()
        for _ in range(10):
            self.gh.fail("POST", r"/issues", Resp(422, {"message": "Validation Failed"}))
        raws = [study(f"NCT0000000{i}") for i in range(1, 10)]
        code, summary = self.sync(raws, apply=True)
        self.assertEqual(summary["result"]["stopped"], "CIRCUIT_BREAKER")
        self.assertEqual(code, commands.EXIT_ABORTED)
        self.assertLess(summary["result"]["writes_attempted"], 9)


class TestIndexAndGuards(SyncCase):
    def test_duplicate_and_damaged_markers_block_writes(self):
        """URS-04 | RSK-01: no create for a study whose issue can't be trusted."""
        self.seed_setup()
        s1 = study("NCT00000001")
        body = render.issue_body(
            __import__("trialwatch.models", fromlist=["parse_study"]).parse_study(s1),
            "r",
            "abc1234",
            "svc",
            "c" * 32,
        )
        self.gh.add_issue("[NCT00000001] a", body, ["trialwatch"])
        self.gh.add_issue("[NCT00000001] b", body, ["trialwatch"])
        self.gh.add_issue("[NCT00000002] damaged", "marker removed by hand", ["trialwatch"])
        self.gh.add_issue("no idea", "", ["trialwatch"])
        code, summary = self.sync([s1, study("NCT00000002"), study("NCT00000003")], apply=True)
        self.assertEqual(summary["result"]["created"], 1)  # only NCT00000003
        ex = summary["exceptions"]
        self.assertEqual(ex["DUPLICATE_MARKER"], 2)
        self.assertEqual(ex["MARKER_INVALID"], 1)
        self.assertEqual(ex["UNIDENTIFIABLE_ISSUE"], 1)
        self.assertEqual(code, commands.EXIT_FAILURES)
        with open(summary["exceptions_file"], encoding="ascii") as fh:
            codes = [json.loads(line)["code"] for line in fh]
        self.assertIn("UNIDENTIFIABLE_ISSUE", codes)

    def test_apply_requires_setup(self):
        code, summary = self.sync([study("NCT00000001")], apply=True)
        self.assertEqual(summary["error"], "SETUP_REQUIRED")
        self.assertEqual(self.gh.writes(), [])
        self.assertEqual(code, commands.EXIT_CONFIG)

    def test_apply_refused_on_unknown_code_version(self):
        """RSK-14."""
        self.seed_setup()
        with mock.patch.object(config, "code_version", return_value=("unknown", False)):
            code, summary = self.sync([study("NCT00000001")], apply=True)
        self.assertEqual(summary["error"], "CODE_VERSION_UNKNOWN")
        self.assertEqual(self.gh.writes(), [])

    def test_apply_refused_on_dirty_tree(self):
        self.seed_setup()
        with mock.patch.object(config, "code_version", return_value=("abc1234", False)):
            _, summary = self.sync([study("NCT00000001")], apply=True)
        self.assertEqual(summary["error"], "CODE_VERSION_DIRTY")

    def test_lock_held_exits_3_without_calls(self):
        """URS-11 | RSK-10."""
        os.makedirs(self.paths.state)
        with open(os.path.join(self.paths.state, "run.lock"), "w") as fh:
            json.dump({"pid": 1, "started": 2_000_000_000}, fh)
        code, summary = self.sync([study("NCT00000001")])
        self.assertEqual(code, commands.EXIT_LOCKED)
        self.assertEqual(self.gh.calls, [])

    def test_only_limits_writes_to_named_studies(self):
        self.seed_setup()
        _, summary = self.sync(
            [study("NCT00000001"), study("NCT00000002")], apply=True, only=["NCT00000002"]
        )
        self.assertEqual([i["title"][:13] for i in self.tracked()], ["[NCT00000002]"])

    def test_ai_is_refused_until_module_5(self):
        code, summary = self.sync([study()], ai=True)
        self.assertEqual(summary["error"], "AI_NOT_IMPLEMENTED")
        self.assertEqual(code, commands.EXIT_CONFIG)

    def test_quarantined_record_is_audited(self):
        """URS-12: every processed record has an audit entry."""
        self.seed_setup()
        self.sync([study("NCT00000001"), study(nct="bad")])
        q = [e for e in self.audit_entries() if e["action"] == "quarantined"]
        self.assertEqual([e["reason"] for e in q], ["NCT_ID_INVALID"])


class TestSecrets(SyncCase):
    def test_token_never_in_summary_audit_reports_or_logs(self):
        """URS-15 | RSK-03 | SEC-01/05 | TST-03."""
        self.seed_setup()
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        root = logging.getLogger()
        root.addHandler(handler)
        root.setLevel(logging.DEBUG)
        self.addCleanup(root.removeHandler, handler)
        self.gh.fail("POST", r"/issues", requests.ReadTimeout())
        _, summary = self.sync([study("NCT00000001")], apply=True)
        blobs = [json.dumps(summary), stream.getvalue()]
        for folder in (self.paths.audit, self.paths.reports):
            for name in os.listdir(folder):
                with open(os.path.join(folder, name), encoding="ascii") as fh:
                    blobs.append(fh.read())
        for blob in blobs:
            self.assertNotIn(TOKEN, blob)
        self.assertNotIn(TOKEN, repr(config.load_settings()))

    def test_env_file_sets_missing_names_only_and_never_echoes(self):
        path = os.path.join(self.tmp, "settings.env")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write('# comment\nNEW_NAME_XYZ="value-xyz"\nSANDBOX_REPO=other/repo\nnot a line\n')
        with mock.patch.dict(os.environ, {}, clear=False):
            names = config.load_env_file(path)
            self.assertEqual(names, ["NEW_NAME_XYZ"])
            self.assertEqual(os.environ["NEW_NAME_XYZ"], "value-xyz")
            self.assertEqual(os.environ["SANDBOX_REPO"], "owner/sandbox")
            os.environ.pop("NEW_NAME_XYZ")

    def test_missing_config_names_variables_not_values(self):
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": ""}, clear=False):
            code, summary = self.sync([study()])
        self.assertEqual(code, commands.EXIT_CONFIG)
        self.assertEqual(summary["variables"], ["GITHUB_TOKEN"])


class TestSetup(SyncCase):
    def run_setup(self, apply):
        args = argparse.Namespace(apply=apply, env_file=None)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = commands.run_setup_command(
                args, gh_factory=self.factory, paths=self.paths, sleep=lambda s: None
            )
        return code, json.loads(out.getvalue())

    def test_setup_dry_run_writes_nothing(self):
        code, summary = self.run_setup(False)
        self.assertEqual(self.gh.writes(), [])
        self.assertEqual(summary["labels_missing"], len(render.LABEL_CATALOGUE))
        self.assertTrue(summary["would"]["create_anchor"])

    def test_setup_apply_creates_labels_and_locked_anchor_once(self):
        code, summary = self.run_setup(True)
        self.assertEqual(code, commands.EXIT_OK, summary)
        self.assertEqual(set(self.gh.labels), set(render.LABEL_CATALOGUE))
        anchor = self.gh.issues[summary["anchor_issue"]]
        self.assertTrue(anchor.get("locked"))
        before = len(self.gh.writes())
        _, again = self.run_setup(True)
        self.assertEqual(len(self.gh.writes()), before)  # idempotent


class TestGitHubReads(unittest.TestCase):
    def client(self, gh, sleeps=None):
        return GitHubClient(
            "owner/sandbox",
            TOKEN,
            apply=False,
            session=gh,
            sleep=(sleeps.append if sleeps is not None else lambda s: None),
            rand=lambda: 0,
            now=lambda: 1000.0,
        )

    def test_pagination_follows_link_and_excludes_pull_requests(self):
        gh = FakeGitHub(per_page_override=2)
        for i in range(5):
            gh.add_issue(f"[NCT0000000{i}] t", "", ["trialwatch"])
        gh.issues[3]["pull_request"] = {"url": "x"}
        issues = self.client(gh).list_issues("trialwatch")
        self.assertEqual([i.number for i in issues], [1, 2, 4, 5])

    def test_primary_rate_limit_waits_until_reset_then_succeeds(self):
        gh = FakeGitHub()
        gh.fail(
            "GET",
            r"/labels",
            Resp(
                403,
                {"message": "rate"},
                {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1030"},
            ),
        )
        sleeps = []
        self.client(gh, sleeps).list_label_names()
        self.assertEqual(sleeps, [31.0])

    def test_long_rate_limit_stops_instead_of_waiting(self):
        gh = FakeGitHub()
        gh.fail("GET", r"/labels", Resp(429, {}, {"Retry-After": "3600"}))
        from trialwatch.sink.github import RateLimited

        with self.assertRaises(RateLimited):
            self.client(gh).list_label_names()

    def test_auth_failure_is_a_config_error(self):
        from trialwatch.sink.github import GitHubConfigError

        gh = FakeGitHub()
        gh.fail("GET", r"/labels", Resp(401, {"message": "Bad credentials"}))
        with self.assertRaises(GitHubConfigError) as ctx:
            self.client(gh).list_label_names()
        self.assertEqual(ctx.exception.code, "GITHUB_AUTH_FAILED")

    def test_foreign_next_link_fails_closed(self):
        from trialwatch.sink.github import LookupFailed

        gh = FakeGitHub()
        gh.fail("GET", r"/labels", Resp(200, [], {"Link": '<https://evil.example/x>; rel="next"'}))
        with self.assertRaises(LookupFailed):
            self.client(gh).list_label_names()

    def test_headers_pin_api_version_and_disable_env(self):
        gh = FakeGitHub()
        self.client(gh)
        self.assertEqual(gh.headers["X-GitHub-Api-Version"], "2022-11-28")
        self.assertFalse(gh.trust_env)


if __name__ == "__main__":
    unittest.main()
