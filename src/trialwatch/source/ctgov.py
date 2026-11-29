"""ClinicalTrials.gov API v2 client: GET only, timeouts, bounded retry with backoff, safe paging.

Behaviour (api-client-standards rule IDs in brackets):
- Every request has a separate connect and read timeout [REL-01].
- Retries are for this read-only client only. It retries connection errors, read timeouts and
  HTTP 429/502/503/504, at most MAX_ATTEMPTS times. The wait is exponential backoff with
  jitter, or the server's Retry-After when sent, both capped [REL-02, REL-10]. Other 4xx and
  500 are never retried. A 400 means our query is wrong (bad field list or page token), so it
  is a configuration error.
- Pagination follows `nextPageToken`. It fails closed on a bad page shape, a malformed or
  repeated token, or the page cap [REL-07]. A missing `studies` list or `totalCount` is an
  error, never "no studies" [REL-05].
- Responses are decoded as UTF-8 explicitly (a Windows default codec crashed on live data) and
  must be JSON objects [REL-06].
- https only, host allowlist, redirects not followed [SEC-03, SEC-06].
- Only the fields TrialWatch uses are requested [SEC-08].
- Logs carry the path, page number, status codes and exception type names only. Never URLs
  with query strings, bodies or headers [SEC-05].

The API publishes no rate limit, and sends no rate-limit headers (docs/external-api-limits.md §1),
so the client also pauses PAGE_PAUSE seconds between pages.

Ref: ADR-0001 D3, D10; docs/source-api-fields.md; URS-01, URS-03; RSK-07, RSK-08, RSK-12.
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
from typing import Any
from urllib.parse import urlparse

import requests

from trialwatch import __version__

log = logging.getLogger(__name__)

BASE_URL = "https://clinicaltrials.gov/api/v2"
ALLOWED_HOSTS = frozenset({"clinicaltrials.gov"})
CONDITION = "idiopathic pulmonary fibrosis"
USER_AGENT = f"TrialWatch/{__version__} (automated read-only sync; practice project)"

TIMEOUT = (5.0, 30.0)  # (connect, read) seconds [REL-01]
MAX_ATTEMPTS = 3  # first try + 2 retries (ADR-0001 D10)
BACKOFF_BASE = 2.0  # seconds; doubles per attempt
BACKOFF_CAP = 60.0
RETRY_AFTER_CAP = 60.0
RETRY_STATUSES = frozenset({429, 502, 503, 504})
PAGE_SIZE = 200  # tested live 2026-11-29; the API caps pageSize at 1,000
PAGE_PAUSE = 1.0  # politeness between pages
MAX_PAGES = 100  # 20,000 studies; IPF has 644, so hitting this means paging is broken
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{1,512}$")
TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$")

# The 11 fields TrialWatch uses (docs/source-api-fields.md §2). An invalid name gives HTTP 400.
FIELDS = (
    "protocolSection.identificationModule.nctId",
    "protocolSection.identificationModule.briefTitle",
    "protocolSection.statusModule.overallStatus",
    "protocolSection.statusModule.lastUpdatePostDateStruct",
    "protocolSection.statusModule.statusVerifiedDate",
    "protocolSection.designModule.phases",
    "protocolSection.designModule.studyType",
    "protocolSection.sponsorCollaboratorsModule.leadSponsor",
    "protocolSection.descriptionModule.briefSummary",
    "protocolSection.eligibilityModule.eligibilityCriteria",
    "protocolSection.conditionsModule.conditions",
)


class SourceError(Exception):
    """Base for source failures. `code` is a fixed reason code; `status` an HTTP code or None.
    The message never contains response text or URLs."""

    def __init__(self, code: str, status: int | None = None):
        super().__init__(code if status is None else f"{code} (http {status})")
        self.code = code
        self.status = status


class SourceConfigError(SourceError):
    """Our request is wrong (4xx other than 429). Never retried. CLI exit 4."""


class SourceUnavailable(SourceError):
    """Retries exhausted, or a non-retryable server error. The fetch is incomplete."""


class SourceBadResponse(SourceError):
    """Not JSON, wrong shape, or a redirect. Treated as an error, never as "no data"."""


class SourcePaginationError(SourceError):
    """Malformed or repeated page token, or page cap reached."""


@dataclass
class FetchResult:
    items: list[tuple[int, int, Any]] = field(default_factory=list)  # (page, item, raw)
    total_count: int = 0
    pages: int = 0
    api_version: str | None = None
    data_timestamp_before: str | None = None
    data_timestamp_after: str | None = None

    @property
    def complete(self) -> bool:
        return len(self.items) == self.total_count

    @property
    def refreshed_mid_run(self) -> bool:
        return self.data_timestamp_before != self.data_timestamp_after


class CtGovClient:
    def __init__(
        self,
        session: requests.Session | None = None,
        base_url: str = BASE_URL,
        sleep: Callable[[float], None] = time.sleep,
        rand: Callable[[], float] = random.random,
    ):
        parsed = urlparse(base_url)
        if parsed.scheme != "https":  # [SEC-03]
            raise SourceConfigError("SOURCE_URL_NOT_HTTPS")
        if parsed.hostname not in ALLOWED_HOSTS:  # [SEC-06]
            raise SourceConfigError("SOURCE_HOST_NOT_ALLOWED")
        self.base = base_url.rstrip("/")
        self.sleep = sleep
        self.rand = rand
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})

    # ---- transport ----------------------------------------------------------------------
    def get_json(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """GET base+path and return the JSON object, retrying only safe, transient failures."""
        last_status: int | None = None
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                resp = self.session.get(
                    self.base + path, params=params, timeout=TIMEOUT, allow_redirects=False
                )
            except requests.exceptions.SSLError:
                # A certificate problem won't fix itself in seconds. Fail, never downgrade.
                raise SourceUnavailable("SOURCE_TLS_ERROR") from None
            except (
                requests.ConnectionError,
                requests.Timeout,
                requests.exceptions.ChunkedEncodingError,
            ) as exc:
                # ConnectTimeout, ReadTimeout, refused/reset connections and a body cut off
                # mid-transfer. All safe to retry because this is a GET.
                reason, wait = type(exc).__name__, self._backoff(attempt)
                last_status = None
            except requests.RequestException as exc:
                raise SourceUnavailable(f"SOURCE_REQUEST_{type(exc).__name__.upper()}") from None
            else:
                status = resp.status_code
                if status == 200:
                    return self._decode(resp)
                if 300 <= status < 400:
                    raise SourceBadResponse("SOURCE_REDIRECT", status)  # [SEC-06]
                if status in RETRY_STATUSES:
                    reason, last_status = f"http {status}", status
                    wait = self._retry_after(resp)
                    if wait is None:
                        wait = self._backoff(attempt)
                elif 400 <= status < 500:
                    raise SourceConfigError("SOURCE_HTTP_4XX", status)
                else:
                    raise SourceUnavailable("SOURCE_HTTP_ERROR", status)
            if attempt == MAX_ATTEMPTS:
                raise SourceUnavailable("SOURCE_RETRIES_EXHAUSTED", last_status)
            log.warning(
                "GET %s attempt %d/%d failed (%s), retrying in %.1fs",
                path,
                attempt,
                MAX_ATTEMPTS,
                reason,
                wait,
            )
            self.sleep(wait)
        raise AssertionError("unreachable")

    def _backoff(self, attempt: int) -> float:
        """Exponential backoff with jitter: 50-100% of base * 2^(attempt-1), capped."""
        ceiling = min(BACKOFF_CAP, BACKOFF_BASE * 2 ** (attempt - 1))
        return ceiling * (0.5 + 0.5 * self.rand())

    @staticmethod
    def _retry_after(resp: requests.Response) -> float | None:
        """Retry-After as seconds or an HTTP date, capped. None if absent or unreadable."""
        value = resp.headers.get("Retry-After")
        if not value:
            return None
        value = value.strip()
        if value.isdigit():
            return min(float(value), RETRY_AFTER_CAP)
        try:
            when = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return None
        if when.tzinfo is None:
            return None
        return max(0.0, min((when - datetime.now(UTC)).total_seconds(), RETRY_AFTER_CAP))

    @staticmethod
    def _decode(resp: requests.Response) -> dict[str, Any]:
        if "json" not in resp.headers.get("Content-Type", "").lower():
            raise SourceBadResponse("SOURCE_NOT_JSON", resp.status_code)
        try:
            data = json.loads(resp.content.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise SourceBadResponse("SOURCE_NOT_JSON", resp.status_code) from None
        if not isinstance(data, dict):
            raise SourceBadResponse("SOURCE_BAD_SHAPE", resp.status_code)
        return data

    # ---- endpoints ----------------------------------------------------------------------
    def version(self) -> tuple[str, str]:
        """(apiVersion, dataTimestamp) from GET /version."""
        data = self.get_json("/version")
        api, ts = data.get("apiVersion"), data.get("dataTimestamp")
        if not isinstance(api, str) or not isinstance(ts, str) or not TIMESTAMP_RE.match(ts):
            raise SourceBadResponse("SOURCE_BAD_VERSION_SHAPE")
        return api, ts

    def fetch_all(self, condition: str = CONDITION, page_size: int = PAGE_SIZE) -> FetchResult:
        """Fetch every study for the condition. Raises SourceError if the list can't be trusted
        to be complete; a count mismatch is reported in the result (`complete`)."""
        result = FetchResult()
        result.api_version, result.data_timestamp_before = self.version()
        params: dict[str, Any] = {
            "query.cond": condition,
            "pageSize": page_size,
            "countTotal": "true",
            "fields": ",".join(FIELDS),
            "format": "json",
        }
        seen_tokens: set[str] = set()
        for page_index in range(MAX_PAGES):
            data = self.get_json("/studies", params)
            studies = data.get("studies")
            if not isinstance(studies, list):
                raise SourceBadResponse("SOURCE_BAD_SHAPE")
            if page_index == 0:
                total = data.get("totalCount")
                if not isinstance(total, int) or isinstance(total, bool) or total < 0:
                    raise SourceBadResponse("SOURCE_NO_TOTAL_COUNT")
                result.total_count = total
            result.items.extend((page_index, i, raw) for i, raw in enumerate(studies))
            result.pages = page_index + 1
            log.info("page %d: %d studies", page_index + 1, len(studies))
            token = data.get("nextPageToken")
            if token is None:
                break
            if not isinstance(token, str) or not TOKEN_RE.fullmatch(token):
                raise SourcePaginationError("SOURCE_BAD_PAGE_TOKEN")
            if token in seen_tokens:
                raise SourcePaginationError("SOURCE_REPEATED_PAGE_TOKEN")
            seen_tokens.add(token)
            params["pageToken"] = token
            self.sleep(PAGE_PAUSE)
        else:
            raise SourcePaginationError("SOURCE_PAGE_CAP")
        _, result.data_timestamp_after = self.version()
        return result
