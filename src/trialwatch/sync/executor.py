"""Apply planned actions in order: audit before and after each write, never resend, reconcile.

Per write (api-client-standards AUD-01, REL-02/03/04/05, ADR-0001 D5):
1. Generate a request ID (`req`), put it in the hidden marker, and append an audit entry with
   outcome `started` and the payload hash.
2. Dry-run: append `would-<op>` and move on. Nothing is sent [AUD-04].
3. Apply: send once through the client's write gate, then record the classified outcome:
   - ok → record the issue number or comment id.
   - rejected (4xx) → WRITE_REJECTED, counts toward the circuit breaker.
   - deferred (clearly not processed, e.g. rate limited) → WRITE_DEFERRED; wait the suggested
     time if it's under the cap, else stop the run cleanly (RATE_LIMITED). Next run retries.
   - ambiguous (may have happened) → read back by `req` (GET only). Found → `reconciled`.
     Not found → `unknown` + WRITE_UNCERTAIN; no second POST. The next run's index decides.
A change is a comment then a PATCH. Before commenting, the issue's comments are read. If this
change's comment (same fingerprint) is already there, a previous run stopped between the two
writes, so only the PATCH is sent. If reading comments fails, nothing is written for that study
(fail closed). Writes are paced WRITE_PAUSE apart and capped at WRITE_BUDGET per run. The
circuit breaker stops the run after min(5, 10% of planned writes) failures.
If the audit trail can't be written, AuditFailure propagates and the run stops at once.

Ref: ADR-0001 D5, D10; docs/external-api-limits.md §2, §4; URS-05, URS-06, URS-07, URS-08,
URS-09, URS-10, URS-12; RSK-01, RSK-02, RSK-04, RSK-12.
"""

from __future__ import annotations

import logging
import math
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from trialwatch.audittrail.writer import AuditTrail, payload_sha256
from trialwatch.report import ExceptionReport
from trialwatch.sink import render
from trialwatch.sink.github import (
    RATE_WAIT_MAX,
    GitHubClient,
    LookupFailed,
    Outcome,
    WriteResult,
)
from trialwatch.sync.pending import PendingCorrupt
from trialwatch.sync.planner import BLOCKED, CHANGE, CREATE, REGRESSION, UNCHANGED, Action

log = logging.getLogger(__name__)

WRITE_PAUSE = 8.0  # ~450 writes/hour, under GitHub's 500/hour content limit
WRITE_BUDGET = 400
BREAKER_MAX = 5
BREAKER_RATIO = 0.10
WOULD = {
    "create-issue": "would-create",
    "change-comment": "would-comment",
    "patch-issue": "would-patch",
}


class StopRun(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass
class ExecStats:
    created: int = 0
    commented: int = 0
    patched: int = 0
    unchanged: int = 0
    blocked: int = 0
    reconciled: int = 0
    failures: int = 0
    deferred: int = 0
    writes_attempted: int = 0
    would: dict[str, int] = field(default_factory=dict)
    stopped: str | None = None
    created_issues: list[int] = field(default_factory=list)


class Executor:
    def __init__(
        self,
        gh: GitHubClient,
        audit: AuditTrail,
        report: ExceptionReport,
        run_id: str,
        code_version: str,
        actor: str,
        apply: bool,
        sleep: Callable[[float], None] = time.sleep,
        write_pause: float = WRITE_PAUSE,
        budget: int = WRITE_BUDGET,
        run_started: datetime | None = None,
        pending=None,
    ):
        self.gh, self.audit, self.report = gh, audit, report
        self.run_id, self.code_version, self.actor = run_id, code_version, actor
        self.apply, self.sleep = apply, sleep
        self.write_pause, self.budget = write_pause, budget
        self.run_started = run_started or datetime.now(UTC)
        self.stats = ExecStats()
        self.pending = pending  # PendingCreates, apply runs only (F2)
        self.breaker = BREAKER_MAX

    # ---- entry point -----------------------------------------------------------------------
    def run(self, actions: list[Action]) -> ExecStats:
        planned = sum(a.writes for a in actions)
        self.breaker = min(BREAKER_MAX, max(1, math.ceil(planned * BREAKER_RATIO)))
        try:
            for action in actions:
                self._one(action)
        except StopRun as stop:
            self.stats.stopped = stop.code
            self.report.add(stop.code)
        return self.stats

    def _one(self, action: Action) -> None:
        s = action.study
        fp = s.fingerprint
        if action.kind == UNCHANGED:
            self.audit.append(
                "unchanged",
                "ok",
                nct_id=s.nct_id,
                issue_number=action.tracked.issue.number,
                fingerprint=fp,
            )
            self.stats.unchanged += 1
        elif action.kind == BLOCKED:
            self.audit.append(
                "error", "skipped-blocked", nct_id=s.nct_id, fingerprint=fp, reason="NCT_BLOCKED"
            )
            self.stats.blocked += 1
        elif action.kind == REGRESSION:
            self.report.add("DATE_REGRESSION", s.nct_id, action.tracked.issue.number)
            self.audit.append(
                "error",
                "error",
                nct_id=s.nct_id,
                issue_number=action.tracked.issue.number,
                fingerprint=fp,
                reason="DATE_REGRESSION",
            )
            self.stats.blocked += 1
        elif action.kind == CREATE:
            self._create(action)
        elif action.kind == CHANGE:
            self._change(action)

    # ---- write plumbing ----------------------------------------------------------------------
    def _budget_check(self, needed: int) -> None:
        if self.stats.writes_attempted + needed > self.budget:
            raise StopRun("WRITE_BUDGET_REACHED")

    def _send(self, op: str, action: str, payload: dict, send: Callable[[], WriteResult], **ids):
        """Audit `started`, then dry-run or one real send. Returns (attempt_id, result|None)."""
        attempt_id = uuid.uuid4().hex
        common = dict(
            attempt_id=attempt_id,
            op=op,
            target=f"github:{op}",
            payload_sha256=payload_sha256(payload),
            **ids,
        )
        self.audit.append(action, "started", **common)
        if not self.apply:
            self.audit.append(action, WOULD.get(op, "would-setup"), **common)
            self.stats.would[op] = self.stats.would.get(op, 0) + 1
            return common, None
        if self.stats.writes_attempted:
            self.sleep(self.write_pause)
        self.stats.writes_attempted += 1
        result = send()
        http = result.status if result.status else None
        if result.outcome is Outcome.OK:
            return common, result
        if result.outcome is Outcome.REJECTED:
            self.audit.append(action, "rejected", http_status=http, reason=result.reason, **common)
            self.report.add("WRITE_REJECTED", ids.get("nct_id"), ids.get("issue_number"))
            self._fail()
        elif result.outcome is Outcome.DEFERRED:
            self.audit.append(action, "deferred", http_status=http, reason=result.reason, **common)
            self.report.add("WRITE_DEFERRED", ids.get("nct_id"), ids.get("issue_number"))
            self.stats.deferred += 1
            if result.wait is not None:
                if result.wait > RATE_WAIT_MAX:
                    raise StopRun("RATE_LIMITED")
                self.sleep(result.wait)
        else:  # AMBIGUOUS: the caller reconciles
            self.audit.append(action, "ambiguous", http_status=http, reason=result.reason, **common)
        return common, result

    def _fail(self) -> None:
        self.stats.failures += 1
        if self.stats.failures >= self.breaker:
            raise StopRun("CIRCUIT_BREAKER")

    def _unknown(self, action: str, common: dict, nct: str, issue: int | None) -> None:
        self.audit.append(action, "unknown", reason="WRITE_UNCERTAIN", **common)
        self.report.add("WRITE_UNCERTAIN", nct, issue)
        self._fail()

    # ---- create ------------------------------------------------------------------------------
    def _create(self, action: Action) -> None:
        s = action.study
        self._budget_check(1)
        req = uuid.uuid4().hex
        payload = {
            "title": render.title(s),
            "body": render.issue_body(s, self.run_id, self.code_version, self.actor, req),
            "labels": render.issue_labels([], s),
        }
        ids = dict(nct_id=s.nct_id, fingerprint=s.fingerprint, request_id=req)
        common, result = self._send(
            "create-issue",
            "create",
            payload,
            lambda: self.gh.create_issue(payload["title"], payload["body"], payload["labels"]),
            **ids,
        )
        if result is None:
            return
        if result.outcome is Outcome.OK:
            number = result.data["number"]
            self.audit.append(
                "create", "ok", http_status=result.status, issue_number=number, **common
            )
            self.stats.created += 1
            self.stats.created_issues.append(number)
        elif result.outcome is Outcome.AMBIGUOUS:
            number = self._find_created(req)
            if number is not None:
                self.audit.append("create", "reconciled", issue_number=number, **common)
                self.stats.reconciled += 1
                self.stats.created_issues.append(number)
            else:
                # Save first: _unknown may trip the circuit breaker and end the run (F2).
                saved = True
                if self.pending is not None:
                    try:
                        self.pending.add(s.nct_id, req)  # block next run until settled
                    except PendingCorrupt:
                        saved = False
                if not saved:
                    # Record the uncertain write, then stop: without the pending entry a later
                    # run could duplicate this create (re-review F2).
                    self.audit.append("create", "unknown", reason="WRITE_UNCERTAIN", **common)
                    self.report.add("WRITE_UNCERTAIN", s.nct_id, None)
                    raise StopRun("PENDING_STATE_UNWRITABLE")
                self._unknown("create", common, s.nct_id, None)

    def _find_created(self, req: str) -> int | None:
        """Read back a possibly-created issue by its request ID (REL-03). A failed read is
        not "not found": it returns None and the caller records WRITE_UNCERTAIN."""
        since = (self.run_started - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            issues = self.gh.list_issues(render.LABEL_TRACKED, since=since)
        except LookupFailed:
            self.report.add("LOOKUP_FAILED")
            return None
        for issue in issues:
            marker = render.parse_marker(issue.body)
            if marker and marker.get("req") == req:
                return issue.number
        return None

    # ---- change ------------------------------------------------------------------------------
    def _change(self, action: Action) -> None:
        s, tracked = action.study, action.tracked
        number = tracked.issue.number
        new_fp = "sha256:" + s.fingerprint
        try:
            comments = self.gh.list_comments(number)
        except LookupFailed:
            self.report.add("LOOKUP_FAILED", s.nct_id, number)
            self.audit.append(
                "error", "error", nct_id=s.nct_id, issue_number=number, reason="LOOKUP_FAILED"
            )
            self._fail()
            return
        prev_fp = tracked.marker["fp"]
        already = any(
            (m := render.parse_marker(c.body))
            and m["kind"] == "change"
            and m["fp"] == new_fp
            and m["prev_fp"] == prev_fp  # same transition, not an older one (F9)
            for c in comments
        )
        self._budget_check(1 if already else 2)
        ids = dict(nct_id=s.nct_id, issue_number=number, fingerprint=s.fingerprint)
        if already:
            self.audit.append("comment", "skipped-existing", op="change-comment", **ids)
        else:
            req = uuid.uuid4().hex
            body = render.change_comment(tracked.marker, s, self.run_id, self.code_version, req)
            common, result = self._send(
                "change-comment",
                "comment",
                {"body": body},
                lambda: self.gh.add_comment(number, body),
                request_id=req,
                **ids,
            )
            if result is not None:
                if result.outcome is Outcome.OK:
                    self.audit.append("comment", "ok", http_status=result.status, **common)
                    self.stats.commented += 1
                elif result.outcome is Outcome.AMBIGUOUS:
                    if self._comment_exists(number, req):
                        self.audit.append("comment", "reconciled", **common)
                        self.stats.reconciled += 1
                    else:
                        self._unknown("comment", common, s.nct_id, number)
                        return
                else:
                    return  # rejected or deferred: no PATCH, next run retries the change
        self._patch(s, tracked)

    def _comment_exists(self, number: int, req: str) -> bool:
        try:
            comments = self.gh.list_comments(number)
        except LookupFailed:
            self.report.add("LOOKUP_FAILED", None, number)
            return False
        return any((m := render.parse_marker(c.body)) and m.get("req") == req for c in comments)

    def _patch(self, s, tracked) -> None:
        number = tracked.issue.number
        req = uuid.uuid4().hex
        body = render.issue_body(s, self.run_id, self.code_version, self.actor, req)
        labels = render.issue_labels(tracked.issue.labels, s)
        common, result = self._send(
            "patch-issue",
            "comment",
            {"body": body, "labels": labels},
            lambda: self.gh.update_issue(number, body, labels),
            nct_id=s.nct_id,
            issue_number=number,
            fingerprint=s.fingerprint,
            request_id=req,
        )
        if result is None:
            return
        if result.outcome is Outcome.OK:
            self.audit.append("comment", "ok", http_status=result.status, **common)
            self.stats.patched += 1
        elif result.outcome is Outcome.AMBIGUOUS:
            try:
                marker = render.parse_marker(self.gh.get_issue(number).body)
            except LookupFailed:
                marker = None
            if marker and marker.get("req") == req:
                self.audit.append("comment", "reconciled", **common)
                self.stats.reconciled += 1
            else:
                self._unknown("comment", common, s.nct_id, number)
