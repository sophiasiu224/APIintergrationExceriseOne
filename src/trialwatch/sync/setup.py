"""One-time repo set-up: the label catalogue and the locked audit-anchor issue. Plus the
end-of-run anchor comment that records the audit chain head outside the runtime.

Same write rules as the executor: dry-run by default, audit `started` before each write,
send once, never resend (ADR-0001 D7; api-client-standards AUD-01/04, REL-02/03).
Set-up writes are few and fixed, so they're paced SETUP_PAUSE apart (GitHub's 1 s minimum).

The anchor comment's own `started` entry is written first, so the head it records covers every
entry of the run up to and including that intent. Its outcome entry starts the next segment and
is anchored by the next apply run.

Ref: ADR-0001 D7; URS-12, URS-13; RSK-04.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

from trialwatch.audittrail.writer import AuditTrail, payload_sha256
from trialwatch.report import ExceptionReport
from trialwatch.sink import render
from trialwatch.sink.github import GitHubClient, Outcome

SETUP_PAUSE = 1.0


@dataclass
class SetupResult:
    labels_missing: list[str] = field(default_factory=list)
    labels_created: int = 0
    anchor_number: int | None = None
    anchor_created: bool = False
    failures: int = 0


def find_anchor(gh: GitHubClient, report: ExceptionReport) -> tuple[int | None, bool]:
    """(anchor issue number or None, locked). Found by its `kind=anchor-root` marker across
    all issues, so removing its label can't make setup create a second anchor (re-review F7).
    More than one → DUPLICATE_ANCHOR, use the oldest. Unlocked → ANCHOR_UNLOCKED (F6).
    Missing label → ANCHOR_LABEL_MISSING."""
    found = sorted(
        (
            i
            for i in gh.list_issues()
            if (m := render.parse_marker(i.body)) and m["kind"] == "anchor-root"
        ),
        key=lambda i: i.number,
    )
    if len(found) > 1:
        report.add("DUPLICATE_ANCHOR", None, found[-1].number)
    if not found:
        return None, False
    if render.LABEL_ANCHOR not in found[0].labels:
        report.add("ANCHOR_LABEL_MISSING", None, found[0].number)
    if not found[0].locked:
        report.add("ANCHOR_UNLOCKED", None, found[0].number)
    return found[0].number, found[0].locked


def _write(audit, report, apply, sleep, op, payload, send, **ids):
    attempt_id = uuid.uuid4().hex
    common = dict(
        attempt_id=attempt_id,
        op=op,
        target=f"github:{op}",
        payload_sha256=payload_sha256(payload),
        **ids,
    )
    audit.append("setup", "started", **common)
    if not apply:
        audit.append("setup", "would-setup", **common)
        return None
    sleep(SETUP_PAUSE)
    result = send()
    outcome = {
        Outcome.OK: "ok",
        Outcome.REJECTED: "rejected",
        Outcome.DEFERRED: "deferred",
        Outcome.AMBIGUOUS: "ambiguous",
    }[result.outcome]
    audit.append(
        "setup", outcome, http_status=result.status or None, reason=result.reason or None, **common
    )
    if result.outcome is not Outcome.OK:
        report.add(f"SETUP_{outcome.upper()}")
    return result


def run_setup(
    gh: GitHubClient,
    audit: AuditTrail,
    report: ExceptionReport,
    apply: bool,
    sleep: Callable[[float], None] = time.sleep,
) -> SetupResult:
    res = SetupResult()
    existing = gh.list_label_names()
    res.labels_missing = sorted(n for n in render.LABEL_CATALOGUE if n not in existing)
    for name in res.labels_missing:
        color, description = render.LABEL_CATALOGUE[name]
        payload = {"name": name, "color": color, "description": description}
        result = _write(
            audit,
            report,
            apply,
            sleep,
            "create-label",
            payload,
            lambda p=payload: gh.create_label(p["name"], p["color"], p["description"]),
        )
        if result is not None:
            if result.outcome is Outcome.OK:
                res.labels_created += 1
            else:
                res.failures += 1
    res.anchor_number, locked = find_anchor(gh, report)
    if res.anchor_number is not None and not locked:
        # Re-lock an anchor that was created but never locked, or was unlocked (F6).
        lock = _write(
            audit,
            report,
            apply,
            sleep,
            "lock-anchor",
            {"lock_reason": "resolved"},
            lambda: gh.lock_issue(res.anchor_number),
            issue_number=res.anchor_number,
        )
        if lock is not None and lock.outcome is not Outcome.OK:
            res.failures += 1
    if res.anchor_number is None:
        payload = {
            "title": render.ANCHOR_TITLE,
            "body": render.anchor_root_body(),
            "labels": [render.LABEL_ANCHOR],
        }
        result = _write(
            audit,
            report,
            apply,
            sleep,
            "create-anchor",
            payload,
            lambda: gh.create_issue(payload["title"], payload["body"], payload["labels"]),
        )
        if result is not None and result.outcome is Outcome.OK:
            res.anchor_number = result.data["number"]
            res.anchor_created = True
            lock = _write(
                audit,
                report,
                apply,
                sleep,
                "lock-anchor",
                {"lock_reason": "resolved"},
                lambda: gh.lock_issue(res.anchor_number),
                issue_number=res.anchor_number,
            )
            if lock is not None and lock.outcome is not Outcome.OK:
                res.failures += 1
        elif result is not None:
            res.failures += 1
    return res


def post_anchor(
    gh: GitHubClient,
    audit: AuditTrail,
    report: ExceptionReport,
    anchor_number: int,
    run_id: str,
    code_version: str,
) -> bool:
    """Record the chain head on the anchor issue. Apply runs only."""
    attempt_id = uuid.uuid4().hex
    common = dict(attempt_id=attempt_id, op="anchor-comment", target="github:anchor-comment")
    audit.append("run", "started", issue_number=anchor_number, **common)
    body = render.anchor_comment(run_id, audit.count, audit.head, code_version)
    result = gh.add_comment(anchor_number, body)
    outcome = "ok" if result.outcome is Outcome.OK else result.outcome.value
    audit.append(
        "run",
        outcome,
        issue_number=anchor_number,
        http_status=result.status or None,
        payload_sha256=payload_sha256({"body": body}),
        **common,
    )
    if result.outcome is not Outcome.OK:
        report.add("ANCHOR_NOT_RECORDED", None, anchor_number)
        return False
    return True
