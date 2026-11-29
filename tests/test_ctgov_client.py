"""ClinicalTrials.gov client: timeouts, retry, backoff, pagination, fail-closed responses.

Ref: URS-01, URS-03; RSK-07, RSK-08, RSK-12; ADR-0001 D10;
api-client-standards REL-01, REL-02, REL-05, REL-06, REL-07, SEC-03, SEC-05, SEC-06, TST-01, TST-03.
"""

import io
import logging
import sys
import unittest
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fakes import FakeResponse, FakeSession, page, study, version  # noqa: E402

from trialwatch.source import ctgov  # noqa: E402
from trialwatch.source.ctgov import (  # noqa: E402
    CtGovClient,
    SourceBadResponse,
    SourceConfigError,
    SourcePaginationError,
    SourceUnavailable,
)


def make(script, rand=0.0):
    sleeps = []
    session = FakeSession(script)
    client = CtGovClient(session=session, sleep=sleeps.append, rand=lambda: rand)
    return client, session, sleeps


class TestSetup(unittest.TestCase):
    def test_rejects_non_https_and_unknown_hosts(self):
        """SEC-03 / SEC-06."""
        with self.assertRaises(SourceConfigError):
            CtGovClient(session=FakeSession([]), base_url="http://clinicaltrials.gov/api/v2")
        with self.assertRaises(SourceConfigError):
            CtGovClient(session=FakeSession([]), base_url="https://evil.example/api/v2")

    def test_every_call_has_connect_and_read_timeout_and_no_redirects(self):
        """URS-03 | REL-01: no call may hang forever; SEC-06: redirects not followed."""
        client, session, _ = make([FakeResponse(body={"ok": True})])
        client.get_json("/x")
        self.assertEqual(session.calls[0]["timeout"], ctgov.TIMEOUT)
        self.assertEqual(len(ctgov.TIMEOUT), 2)
        self.assertFalse(session.calls[0]["allow_redirects"])

    def test_sends_user_agent(self):
        client, session, _ = make([])
        self.assertIn("TrialWatch/", session.headers["User-Agent"])


class TestRetry(unittest.TestCase):
    def test_read_timeout_then_success(self):
        """URS-03 | REL-02: a GET read timeout is retried."""
        client, session, sleeps = make([requests.ReadTimeout(), FakeResponse(body={"a": 1})])
        self.assertEqual(client.get_json("/x"), {"a": 1})
        self.assertEqual(len(session.calls), 2)
        self.assertEqual(len(sleeps), 1)

    def test_persistent_timeout_gives_up_after_max_attempts(self):
        """REL-02: bounded attempts; the run gets a clear error, not a hang."""
        client, session, sleeps = make([requests.ConnectTimeout()] * ctgov.MAX_ATTEMPTS)
        with self.assertRaises(SourceUnavailable) as ctx:
            client.get_json("/x")
        self.assertEqual(ctx.exception.code, "SOURCE_RETRIES_EXHAUSTED")
        self.assertEqual(len(session.calls), ctgov.MAX_ATTEMPTS)
        self.assertEqual(len(sleeps), ctgov.MAX_ATTEMPTS - 1)

    def test_429_with_retry_after_then_success(self):
        """URS-03 | RSK-12 | TST-01.2: Retry-After is honoured."""
        client, _, sleeps = make(
            [
                FakeResponse(429, headers={"Retry-After": "7"}),
                FakeResponse(body={"ok": True}),
            ]
        )
        self.assertEqual(client.get_json("/x"), {"ok": True})
        self.assertEqual(sleeps, [7.0])

    def test_retry_after_is_capped(self):
        client, _, sleeps = make(
            [FakeResponse(503, headers={"Retry-After": "3600"}), FakeResponse(body={})]
        )
        client.get_json("/x")
        self.assertEqual(sleeps, [ctgov.RETRY_AFTER_CAP])

    def test_unreadable_retry_after_falls_back_to_backoff(self):
        client, _, sleeps = make(
            [FakeResponse(503, headers={"Retry-After": "soon"}), FakeResponse(body={})]
        )
        client.get_json("/x")
        self.assertEqual(sleeps, [ctgov.BACKOFF_BASE * 0.5])

    def test_502_and_504_are_retried_for_get(self):
        for status in (502, 504):
            with self.subTest(status=status):
                client, session, _ = make([FakeResponse(status), FakeResponse(body={})])
                client.get_json("/x")
                self.assertEqual(len(session.calls), 2)

    def test_other_4xx_is_a_config_error_and_not_retried(self):
        """REL-02: 400 (bad field list or token) is never retried."""
        for status in (400, 401, 404):
            with self.subTest(status=status):
                client, session, _ = make([FakeResponse(status)])
                with self.assertRaises(SourceConfigError) as ctx:
                    client.get_json("/x")
                self.assertEqual(ctx.exception.status, status)
                self.assertEqual(len(session.calls), 1)

    def test_500_is_not_retried(self):
        client, session, _ = make([FakeResponse(500)])
        with self.assertRaises(SourceUnavailable):
            client.get_json("/x")
        self.assertEqual(len(session.calls), 1)

    def test_tls_error_is_not_retried(self):
        client, session, _ = make([requests.exceptions.SSLError()])
        with self.assertRaises(SourceUnavailable) as ctx:
            client.get_json("/x")
        self.assertEqual(ctx.exception.code, "SOURCE_TLS_ERROR")
        self.assertEqual(len(session.calls), 1)

    def test_redirect_is_an_error(self):
        client, _, _ = make([FakeResponse(301, headers={"Location": "https://elsewhere"})])
        with self.assertRaises(SourceBadResponse) as ctx:
            client.get_json("/x")
        self.assertEqual(ctx.exception.code, "SOURCE_REDIRECT")

    def test_backoff_is_exponential_jittered_and_capped(self):
        """REL-10: jitter keeps every wait between 50% and 100% of the step, under the cap."""
        low, _, _ = make([], rand=0.0)
        high, _, _ = make([], rand=1.0)
        self.assertEqual([low._backoff(a) for a in (1, 2, 3)], [1.0, 2.0, 4.0])
        self.assertEqual([high._backoff(a) for a in (1, 2, 3)], [2.0, 4.0, 8.0])
        self.assertEqual(high._backoff(20), ctgov.BACKOFF_CAP)


class TestDecoding(unittest.TestCase):
    def test_utf8_body_is_decoded_explicitly(self):
        """A non-ASCII body that crashed a cp1252 default decode on Windows."""
        raw = '{"t": "Sjögren — ±5%"}'.encode()
        client, _, _ = make([FakeResponse(raw=raw)])
        self.assertEqual(client.get_json("/x")["t"], "Sjögren — ±5%")

    def test_absurdly_nested_json_is_a_bad_response_not_a_crash(self):
        """Third review F2: deep nesting used to raise an uncaught RecursionError."""
        client, _, _ = make([FakeResponse(raw=b"[" * 100_000 + b"]" * 100_000)])
        with self.assertRaises(SourceBadResponse) as ctx:
            client.get_json("/x")
        self.assertEqual(ctx.exception.code, "SOURCE_NOT_JSON")

    def test_non_json_or_non_object_is_an_error_not_empty(self):
        """REL-05 / REL-06: an odd body is never read as 'no data'."""
        cases = [
            FakeResponse(raw=b"<html>oops</html>", headers={"Content-Type": "text/html"}),
            FakeResponse(raw=b"not json"),
            FakeResponse(raw=b"[1, 2]"),
        ]
        for resp in cases:
            with self.subTest(body=resp.content[:10]):
                client, _, _ = make([resp])
                with self.assertRaises(SourceBadResponse):
                    client.get_json("/x")


class TestPagination(unittest.TestCase):
    def test_follows_tokens_across_pages_and_checks_completeness(self):
        """URS-01 | RSK-08: every page is fetched; count matches totalCount."""
        client, session, sleeps = make(
            [
                version(),
                page([study("NCT00000001"), study("NCT00000002")], total=5, next_page="tok1"),
                page([study("NCT00000003"), study("NCT00000004")], next_page="tok2"),
                page([study("NCT00000005")]),
                version(),
            ]
        )
        result = client.fetch_all()
        self.assertEqual(result.pages, 3)
        self.assertEqual(len(result.items), 5)
        self.assertTrue(result.complete)
        self.assertFalse(result.refreshed_mid_run)
        self.assertEqual(session.calls[2]["params"]["pageToken"], "tok1")
        self.assertEqual(session.calls[3]["params"]["pageToken"], "tok2")
        self.assertEqual(sleeps, [ctgov.PAGE_PAUSE, ctgov.PAGE_PAUSE])
        self.assertEqual([i[:2] for i in result.items][:3], [(0, 0), (0, 1), (1, 0)])

    def test_requests_only_the_needed_fields(self):
        """SEC-08: a fixed field list, so unused text never enters memory."""
        client, session, _ = make([version(), page([], total=0), version()])
        client.fetch_all()
        self.assertEqual(session.calls[1]["params"]["fields"], ",".join(ctgov.FIELDS))

    def test_count_mismatch_is_reported_as_incomplete(self):
        client, _, _ = make([version(), page([study()], total=2), version()])
        self.assertFalse(client.fetch_all().complete)

    def test_data_refresh_mid_run_is_detected(self):
        client, _, _ = make(
            [version("2026-11-27T10:00:05"), page([], total=0), version("2026-11-28T10:00:05")]
        )
        self.assertTrue(client.fetch_all().refreshed_mid_run)

    def test_repeated_token_stops_with_error(self):
        """REL-07 | TST-03: a repeated page token can't loop forever."""
        client, _, _ = make(
            [version(), page([], total=0, next_page="same"), page([], next_page="same")]
        )
        with self.assertRaises(SourcePaginationError) as ctx:
            client.fetch_all()
        self.assertEqual(ctx.exception.code, "SOURCE_REPEATED_PAGE_TOKEN")

    def test_malformed_token_is_an_error(self):
        client, _, _ = make([version(), page([], total=0, next_page="bad token; drop")])
        with self.assertRaises(SourcePaginationError):
            client.fetch_all()

    def test_page_cap_stops_runaway_paging(self):
        script = [version(), page([], total=0, next_page="t0")]
        script += [page([], next_page=f"t{i}") for i in range(1, ctgov.MAX_PAGES)]
        client, _, _ = make(script)
        with self.assertRaises(SourcePaginationError) as ctx:
            client.fetch_all()
        self.assertEqual(ctx.exception.code, "SOURCE_PAGE_CAP")

    def test_missing_studies_or_total_count_fails_closed(self):
        """REL-05: an error-shaped page is never treated as 'no studies'."""
        for body in ({"totalCount": 3}, {"studies": "x", "totalCount": 1}, {"studies": []}):
            with self.subTest(body=body):
                client, _, _ = make([version(), FakeResponse(body=body)])
                with self.assertRaises(SourceBadResponse):
                    client.fetch_all()

    def test_page_failure_after_retries_fails_the_fetch(self):
        """RSK-08: a page that never arrives makes the whole fetch fail, not shrink."""
        script = [version(), page([study()], total=2, next_page="t1")]
        script += [FakeResponse(503)] * ctgov.MAX_ATTEMPTS
        client, _, _ = make(script)
        with self.assertRaises(SourceUnavailable):
            client.fetch_all()

    def test_bad_version_shape_fails(self):
        client, _, _ = make([FakeResponse(body={"apiVersion": "2", "dataTimestamp": 5})])
        with self.assertRaises(SourceBadResponse):
            client.fetch_all()


class TestReviewFixes(unittest.TestCase):
    """Security review 2026-11-29 (feat/source-client) F1-F4."""

    def test_unvalidated_api_version_is_rejected(self):
        """F1: apiVersion reaches the summary, so it must match a version pattern."""
        for bad in ("2.0.5; IGNORE-MARKER", "v2", "", "2.0.5\n"):
            with self.subTest(api=bad):
                client, _, _ = make(
                    [FakeResponse(body={"apiVersion": bad, "dataTimestamp": "2026-11-27T10:00:05"})]
                )
                with self.assertRaises(SourceBadResponse):
                    client.version()

    def test_unicode_digit_retry_after_falls_back_to_backoff(self):
        """F2: a non-ASCII digit no longer raises an uncaught ValueError."""
        client, _, sleeps = make(
            [FakeResponse(503, headers={"Retry-After": "²"}), FakeResponse(body={})]
        )
        client.get_json("/x")
        self.assertEqual(sleeps, [ctgov.BACKOFF_BASE * 0.5])

    def test_http_date_retry_after_is_honoured(self):
        client, _, sleeps = make(
            [
                FakeResponse(503, headers={"Retry-After": "Wed, 21 Oct 2099 07:28:00 GMT"}),
                FakeResponse(body={}),
            ]
        )
        client.get_json("/x")
        self.assertEqual(sleeps, [ctgov.RETRY_AFTER_CAP])

    def test_session_ignores_environment_proxy_and_netrc(self):
        """F3."""
        _, session, _ = make([])
        self.assertFalse(session.trust_env)

    def test_requests_are_streamed_and_closed(self):
        resp = FakeResponse(body={"a": 1})
        client, session, _ = make([resp])
        client.get_json("/x")
        self.assertTrue(session.calls[0]["stream"])
        self.assertTrue(resp.closed)

    def test_oversized_declared_body_is_refused(self):
        """F4: a Content-Length above the cap is refused before reading."""
        resp = FakeResponse(
            body={},
            headers={
                "Content-Type": "application/json",
                "Content-Length": str(ctgov.MAX_RESPONSE_BYTES + 1),
            },
        )
        client, session, _ = make([resp])
        with self.assertRaises(SourceBadResponse) as ctx:
            client.get_json("/x")
        self.assertEqual(ctx.exception.code, "SOURCE_RESPONSE_TOO_LARGE")
        self.assertEqual(len(session.calls), 1)

    def test_oversized_streamed_body_is_refused(self):
        """F4: a body that grows past the cap without a Content-Length is cut off."""
        resp = FakeResponse(raw=b"x" * (ctgov.MAX_RESPONSE_BYTES + 1))
        client, _, _ = make([resp])
        with self.assertRaises(SourceBadResponse):
            client.get_json("/x")

    def test_total_deadline_is_retried_like_a_timeout(self):
        """F4: a body that trickles in past REQUEST_DEADLINE is treated as a timeout."""
        ticks = iter([0.0, ctgov.REQUEST_DEADLINE + 1, 100.0, 100.0, 100.0, 100.0])
        sleeps = []
        session = FakeSession([FakeResponse(body={"slow": 1}), FakeResponse(body={"ok": 1})])
        client = CtGovClient(
            session=session, sleep=sleeps.append, rand=lambda: 0.0, clock=lambda: next(ticks)
        )
        self.assertEqual(client.get_json("/x"), {"ok": 1})
        self.assertEqual(len(session.calls), 2)
        self.assertEqual(len(sleeps), 1)

    def test_connection_drop_while_streaming_is_retried(self):
        broken = FakeResponse(body={"a": 1})
        broken.chunk_error = requests.exceptions.ChunkedEncodingError()
        client, session, _ = make([broken, FakeResponse(body={"a": 2})])
        self.assertEqual(client.get_json("/x"), {"a": 2})
        self.assertTrue(broken.closed)


class TestSafeLogging(unittest.TestCase):
    def test_logs_and_errors_hold_no_query_or_body(self):
        """SEC-05 | TST-03: retry logs show the path and reason only."""
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        logger = logging.getLogger("trialwatch.source.ctgov")
        logger.addHandler(handler)
        self.addCleanup(logger.removeHandler, handler)
        body_marker = b'{"note": "BODY-MARKER-123"}'
        client, _, _ = make(
            [
                FakeResponse(503, raw=body_marker),
                FakeResponse(503, raw=body_marker),
                FakeResponse(503, raw=body_marker),
            ]
        )
        with self.assertRaises(SourceUnavailable) as ctx:
            client.get_json("/studies", {"query.cond": "QUERY-MARKER"})
        text = stream.getvalue() + str(ctx.exception)
        self.assertIn("/studies", text)
        self.assertNotIn("BODY-MARKER", text)
        self.assertNotIn("QUERY-MARKER", text)


if __name__ == "__main__":
    unittest.main()
