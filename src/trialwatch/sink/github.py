"""GitHub Issues client for the sandbox repo. Reads retry safely; writes go through one gate.

Reads (GET) [REL-01/02/05/07]:
- (5 s, 30 s) timeouts, at most 3 attempts on connection errors, timeouts and 502/503/504,
  with jittered exponential backoff.
- Rate limits: 403/429 with `retry-after`, `x-ratelimit-remaining: 0` or a secondary-limit
  message. The client waits `retry-after`, else until `x-ratelimit-reset`, else 60 s. If the
  wait would exceed RATE_WAIT_MAX it stops with RateLimited instead of waiting (ADR-0001 D10).
- 401 → GITHUB_AUTH_FAILED, other 403 → GITHUB_FORBIDDEN, 404 → GITHUB_NOT_FOUND, 410 →
  GITHUB_GONE. All are configuration errors, never retried.
- Pagination follows the `Link: rel="next"` URL only if it stays on this repo's API path. A
  repeated URL, a page cap or a page that isn't a list fails closed (LookupFailed): an error is
  never read as "no issues".

Writes (POST/PATCH/PUT) [REL-02/03, AUD-04, CLAUDE.md "never auto-retry non-idempotent calls"]:
- Refused unless the client was built with apply=True (the single write gate, RSK-02).
- Sent exactly once. The result is classified, never retried here:
  OK (2xx with the expected id), REJECTED (4xx: the target refused; nothing written),
  DEFERRED (clearly not processed: connect timeout, 429/403 rate limit, 503 with retry-after
  [ASSUMPTION: GitHub's 503 + Retry-After means the request wasn't processed, per
  api-client-standards REL-02; not stated in GitHub's docs]; safe for a later run),
  AMBIGUOUS (may have been applied: read timeout, reset, TLS error, 500/502/504, 2xx
  without an id). The executor reconciles AMBIGUOUS by reading (REL-03).

Safety: https only, api.github.com only, no redirects, no env proxies or .netrc, pinned API
version header, token only in the Authorization header. Logs hold method, path, status and
exception type names only [SEC-03/05/06, REL-10].

Ref: ADR-0001 D5, D10; docs/external-api-limits.md §2-4; URS-04, URS-07, URS-08, URS-09,
URS-14; RSK-01, RSK-02, RSK-12.
"""

from __future__ import annotations

import json
import logging
import random
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from enum import StrEnum
from typing import Any

import requests

from trialwatch import __version__

log = logging.getLogger(__name__)

API = "https://api.github.com"
API_VERSION = "2022-11-28"  # [VERIFY] current pinned REST API version
USER_AGENT = f"TrialWatch/{__version__} (automated sync; practice project)"
TIMEOUT = (5.0, 30.0)
MAX_ATTEMPTS = 3
BACKOFF_BASE = 2.0
BACKOFF_CAP = 60.0
RETRY_AFTER_CAP = 900.0
RATE_WAIT_MAX = 900.0  # 15 min; longer waits stop the run cleanly instead
RETRY_STATUSES = frozenset({502, 503, 504})
PER_PAGE = 100
PAGE_CAP = 50  # 5,000 issues
MAX_RESPONSE_BYTES = 10 * 1024 * 1024
_NEXT_RE = re.compile(r'<([^>]+)>;\s*rel="next"')
_SECONDS_RE = re.compile(r"^[0-9]{1,9}$")


class GitHubError(Exception):
    def __init__(self, code: str, status: int | None = None):
        super().__init__(code if status is None else f"{code} (http {status})")
        self.code = code
        self.status = status


class GitHubConfigError(GitHubError):
    """Wrong token, scope, repo or a disabled feature. Never retried. CLI exit 4."""


class LookupFailed(GitHubError):
    """A read could not prove presence or absence [REL-05]. Don't write on it."""


class RateLimited(GitHubError):
    """The required wait is longer than RATE_WAIT_MAX. Stop cleanly; next run continues."""


class WritesDisabled(Exception):
    """A write was attempted on a client built without apply=True (bug guard, RSK-02)."""


class Outcome(StrEnum):
    OK = "ok"
    REJECTED = "rejected"
    DEFERRED = "deferred"
    AMBIGUOUS = "ambiguous"


@dataclass
class WriteResult:
    outcome: Outcome
    status: int | None = None
    data: dict[str, Any] | None = None
    reason: str = ""
    wait: float | None = None  # suggested pause before the next write (rate limit)


@dataclass
class IssueRef:
    number: int
    title: str
    body: str
    labels: list[str] = field(default_factory=list)
    state: str = "open"
    locked: bool = False
    author: str | None = None  # user.login, only compared


@dataclass
class CommentRef:
    id: int
    body: str
    author: str | None = None  # user.login, only compared, never printed
    created_at: str | None = None
    updated_at: str | None = None


def _parse_issue(raw: Any) -> IssueRef | None:
    """Validate one issue from a list response. Pull requests return None. Anything else
    malformed raises LookupFailed: a bad shape is never skipped silently [REL-05/06]."""
    if not isinstance(raw, dict):
        raise LookupFailed("GITHUB_BAD_ISSUE_SHAPE")
    if "pull_request" in raw:
        return None
    number, title, body = raw.get("number"), raw.get("title"), raw.get("body")
    labels, state = raw.get("labels"), raw.get("state")
    if (
        not isinstance(number, int)
        or isinstance(number, bool)
        or number <= 0
        or not isinstance(title, str)
        or not (body is None or isinstance(body, str))
        or not isinstance(labels, list)
        or state not in ("open", "closed")
    ):
        raise LookupFailed("GITHUB_BAD_ISSUE_SHAPE")
    names = []
    for label in labels:
        name = label.get("name") if isinstance(label, dict) else None
        if not isinstance(name, str):
            raise LookupFailed("GITHUB_BAD_ISSUE_SHAPE")
        names.append(name)
    locked = raw.get("locked", False)
    if not isinstance(locked, bool):
        raise LookupFailed("GITHUB_BAD_ISSUE_SHAPE")
    return IssueRef(
        number=number,
        title=title,
        body=body or "",
        labels=names,
        state=state,
        locked=locked,
        author=_login(raw),
    )


_LOGIN = re.compile(r"^[A-Za-z0-9-]{1,39}(\[bot\])?$")
_ISO = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")


def _login(raw: dict) -> str | None:
    user = raw.get("user")
    login = user.get("login") if isinstance(user, dict) else None
    return login if isinstance(login, str) and _LOGIN.fullmatch(login) else None


def _iso(value) -> str | None:
    return value if isinstance(value, str) and _ISO.fullmatch(value) else None


class GitHubClient:
    def __init__(
        self,
        repo: str,
        token: str,
        apply: bool,
        session: requests.Session | None = None,
        sleep: Callable[[float], None] = time.sleep,
        rand: Callable[[], float] = random.random,
        now: Callable[[], float] = time.time,
    ):
        self.repo = repo
        self.repo_base = f"{API}/repos/{repo}"
        self.apply = apply
        self.sleep, self.rand, self.now = sleep, rand, now
        self.session = session or requests.Session()
        self.session.trust_env = False
        self.session.headers.update(
            {
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": API_VERSION,
                "User-Agent": USER_AGENT,
            }
        )

    # ---- reads -------------------------------------------------------------------------
    def _get(self, url: str, params: dict[str, Any] | None, label: str) -> requests.Response:
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                resp = self.session.get(url, params=params, timeout=TIMEOUT, allow_redirects=False)
            except requests.exceptions.SSLError:
                raise LookupFailed("GITHUB_TLS_ERROR") from None
            except (
                requests.ConnectionError,
                requests.Timeout,
                requests.exceptions.ChunkedEncodingError,
            ) as exc:
                reason, wait = type(exc).__name__, self._backoff(attempt)
            except requests.RequestException as exc:
                raise LookupFailed(f"GITHUB_REQUEST_{type(exc).__name__.upper()}") from None
            else:
                status = resp.status_code
                if status == 200:
                    return resp
                rate_wait = self._rate_limit_wait(resp)
                if rate_wait is not None:
                    if rate_wait > RATE_WAIT_MAX:
                        raise RateLimited("GITHUB_RATE_LIMITED", status)
                    reason, wait = f"rate limited (http {status})", rate_wait
                elif status in RETRY_STATUSES:
                    reason, wait = f"http {status}", self._backoff(attempt)
                else:
                    self._raise_for_read(status)
            if attempt == MAX_ATTEMPTS:
                raise LookupFailed("GITHUB_RETRIES_EXHAUSTED")
            log.warning(
                "GET %s attempt %d/%d failed (%s), retrying in %.1fs",
                label,
                attempt,
                MAX_ATTEMPTS,
                reason,
                wait,
            )
            self.sleep(wait)
        raise AssertionError("unreachable")

    @staticmethod
    def _raise_for_read(status: int) -> None:
        if 300 <= status < 400:
            raise LookupFailed("GITHUB_REDIRECT", status)
        codes = {
            401: "GITHUB_AUTH_FAILED",
            403: "GITHUB_FORBIDDEN",
            404: "GITHUB_NOT_FOUND",
            410: "GITHUB_GONE",
        }
        if status in codes:
            raise GitHubConfigError(codes[status], status)
        if 400 <= status < 500:
            raise GitHubConfigError("GITHUB_HTTP_4XX", status)
        raise LookupFailed("GITHUB_HTTP_ERROR", status)

    @staticmethod
    def _json(resp: requests.Response) -> Any:
        if len(resp.content) > MAX_RESPONSE_BYTES:
            raise LookupFailed("GITHUB_RESPONSE_TOO_LARGE")
        try:
            return json.loads(resp.content.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
            raise LookupFailed("GITHUB_NOT_JSON") from None

    def _get_all(self, path: str, params: dict[str, Any], label: str) -> list[Any]:
        url: str | None = self.repo_base + path
        query: dict[str, Any] | None = {**params, "per_page": PER_PAGE}
        seen: set[str] = set()
        items: list[Any] = []
        for _ in range(PAGE_CAP):
            resp = self._get(url, query, label)
            page = self._json(resp)
            if not isinstance(page, list):
                raise LookupFailed("GITHUB_BAD_PAGE_SHAPE")
            items.extend(page)
            m = _NEXT_RE.search(resp.headers.get("Link", ""))
            if not m:
                return items
            nxt = m.group(1)
            if not nxt.startswith(self.repo_base + path) or nxt in seen:
                raise LookupFailed("GITHUB_BAD_NEXT_LINK")
            seen.add(nxt)
            url, query = nxt, None  # the next URL already carries the query
        raise LookupFailed("GITHUB_PAGE_CAP")

    def list_issues(self, label: str | None = None, since: str | None = None) -> list[IssueRef]:
        """All issues (open and closed), optionally filtered by one label. Pull requests are
        excluded. With no label it lists every issue, so the index can find a tracked issue
        even after someone removed its `trialwatch` label (security review F1)."""
        params: dict[str, Any] = {"state": "all", "sort": "created"}
        if label:
            params["labels"] = label
        if since:
            params["since"] = since
        out = []
        for raw in self._get_all("/issues", params, "/issues"):
            issue = _parse_issue(raw)
            if issue is not None:
                out.append(issue)
        return out

    def get_issue(self, number: int) -> IssueRef:
        resp = self._get(f"{self.repo_base}/issues/{number}", None, "/issues/{n}")
        issue = _parse_issue(self._json(resp))
        if issue is None:
            raise LookupFailed("GITHUB_NOT_AN_ISSUE")
        return issue

    def list_comments(self, number: int) -> list[CommentRef]:
        out = []
        for raw in self._get_all(f"/issues/{number}/comments", {}, "/issues/{n}/comments"):
            cid = raw.get("id") if isinstance(raw, dict) else None
            body = raw.get("body") if isinstance(raw, dict) else None
            if not isinstance(cid, int) or not (body is None or isinstance(body, str)):
                raise LookupFailed("GITHUB_BAD_COMMENT_SHAPE")
            out.append(
                CommentRef(
                    id=cid,
                    body=body or "",
                    author=_login(raw),
                    created_at=_iso(raw.get("created_at")),
                    updated_at=_iso(raw.get("updated_at")),
                )
            )
        return out

    def list_label_names(self) -> set[str]:
        names = set()
        for raw in self._get_all("/labels", {}, "/labels"):
            name = raw.get("name") if isinstance(raw, dict) else None
            if not isinstance(name, str):
                raise LookupFailed("GITHUB_BAD_LABEL_SHAPE")
            names.add(name)
        return names

    # ---- writes (single gate) ------------------------------------------------------------
    def _write(self, method: str, path: str, body: dict[str, Any], label: str) -> WriteResult:
        if not self.apply:
            raise WritesDisabled(label)
        try:
            resp = self.session.request(
                method,
                self.repo_base + path,
                json=body,
                timeout=TIMEOUT,
                allow_redirects=False,
            )
        except requests.ConnectTimeout as exc:
            # Failed while connecting, so the request was never sent: clearly not processed.
            return WriteResult(Outcome.DEFERRED, reason=type(exc).__name__)
        except requests.exceptions.SSLError as exc:
            # A TLS error can also happen after the request was sent, so it may have been
            # applied: AMBIGUOUS, reconcile by reading (security review F7).
            return WriteResult(Outcome.AMBIGUOUS, reason=type(exc).__name__)
        except (
            requests.ConnectionError,
            requests.Timeout,
            requests.exceptions.ChunkedEncodingError,
        ) as exc:
            return WriteResult(Outcome.AMBIGUOUS, reason=type(exc).__name__)
        except requests.RequestException as exc:
            return WriteResult(Outcome.AMBIGUOUS, reason=type(exc).__name__)
        status = resp.status_code
        log.info("%s %s -> http %d", method, label, status)
        if 200 <= status < 300:
            if status == 204:
                return WriteResult(Outcome.OK, status, {})
            try:
                data = self._json(resp)
            except LookupFailed:
                return WriteResult(Outcome.AMBIGUOUS, status, reason="UNREADABLE_SUCCESS_BODY")
            if not isinstance(data, dict):
                return WriteResult(Outcome.AMBIGUOUS, status, reason="UNREADABLE_SUCCESS_BODY")
            return WriteResult(Outcome.OK, status, data)
        rate_wait = self._rate_limit_wait(resp)
        if rate_wait is not None:
            return WriteResult(Outcome.DEFERRED, status, reason="RATE_LIMITED", wait=rate_wait)
        if status == 503 and resp.headers.get("Retry-After"):
            return WriteResult(Outcome.DEFERRED, status, reason="SERVICE_UNAVAILABLE")
        if status >= 500:
            return WriteResult(Outcome.AMBIGUOUS, status, reason="SERVER_ERROR")
        return WriteResult(Outcome.REJECTED, status, reason=f"HTTP_{status}")

    def create_issue(self, title: str, body: str, labels: list[str]) -> WriteResult:
        result = self._write(
            "POST", "/issues", {"title": title, "body": body, "labels": labels}, "/issues"
        )
        return self._require_int(result, "number")

    def add_comment(self, number: int, body: str) -> WriteResult:
        result = self._write(
            "POST", f"/issues/{number}/comments", {"body": body}, "/issues/{n}/comments"
        )
        return self._require_int(result, "id")

    def update_issue(self, number: int, body: str, labels: list[str]) -> WriteResult:
        result = self._write(
            "PATCH", f"/issues/{number}", {"body": body, "labels": labels}, "/issues/{n}"
        )
        return self._require_int(result, "number")

    def create_label(self, name: str, color: str, description: str) -> WriteResult:
        return self._write(
            "POST",
            "/labels",
            {"name": name, "color": color, "description": description},
            "/labels",
        )

    def lock_issue(self, number: int) -> WriteResult:
        return self._write(
            "PUT", f"/issues/{number}/lock", {"lock_reason": "resolved"}, "/issues/{n}/lock"
        )

    @staticmethod
    def _require_int(result: WriteResult, key: str) -> WriteResult:
        """A 2xx without the id we need is AMBIGUOUS: it may exist, so reconcile [REL-06]."""
        if result.outcome is Outcome.OK:
            value = (result.data or {}).get(key)
            if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
                return WriteResult(Outcome.AMBIGUOUS, result.status, reason="NO_ID_IN_RESPONSE")
        return result

    # ---- timing helpers --------------------------------------------------------------------
    def _backoff(self, attempt: int) -> float:
        ceiling = min(BACKOFF_CAP, BACKOFF_BASE * 2 ** (attempt - 1))
        return ceiling * (0.5 + 0.5 * self.rand())

    def _rate_limit_wait(self, resp: requests.Response) -> float | None:
        """Seconds to wait if this response is a rate limit, else None (GitHub docs)."""
        if resp.status_code not in (403, 429):
            return None
        headers = resp.headers
        retry_after = (headers.get("Retry-After") or "").strip()
        if _SECONDS_RE.fullmatch(retry_after):
            return min(float(retry_after), RETRY_AFTER_CAP + 1)
        if retry_after:
            try:
                when = parsedate_to_datetime(retry_after)
                if when.tzinfo is not None:
                    return max(0.0, (when - datetime.now(UTC)).total_seconds())
            except (TypeError, ValueError, IndexError, OverflowError):
                pass
        remaining = (headers.get("x-ratelimit-remaining") or "").strip()
        reset = (headers.get("x-ratelimit-reset") or "").strip()
        if remaining == "0" and _SECONDS_RE.fullmatch(reset):
            return max(0.0, float(reset) - self.now()) + 1.0
        if resp.status_code == 429 or self._mentions_secondary_limit(resp):
            return 60.0
        return None

    @staticmethod
    def _mentions_secondary_limit(resp: requests.Response) -> bool:
        """Only used to classify, never logged."""
        try:
            message = json.loads(resp.content.decode("utf-8")).get("message", "")
        except (UnicodeDecodeError, json.JSONDecodeError, AttributeError, RecursionError):
            return False
        return isinstance(message, str) and "secondary rate limit" in message.lower()
