"""`trialwatch setup` and `trialwatch sync`: wiring of config, lock, audit, source, sink.

Order for `sync` (ADR-0001 §2a system flow):
config → apply checks (code version known and clean) → run lock → audit `run started` →
fetch and validate (quarantine + one audit entry per bad record) → GitHub: labels present,
anchor present (apply only) → index → plan → execute → anchor the chain head (apply only) →
audit `run finished` → JSON summary on stdout → exit code.

Exit codes (ADR-0001 D10): 0 ok · 1 record failures, exceptions, deferred or uncertain writes,
budget or rate limit reached · 2 circuit breaker or incomplete fetch · 3 lock held ·
4 configuration or authentication error · 5 internal error (including audit failure).

Ref: ADR-0001 D3, D7, D9, D10; URS-01 to URS-15; RSK-01 to RSK-14.
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from trialwatch import config
from trialwatch.audittrail.verify import (
    anchors_from_comments,
    problems,
    verify_log,
    write_summary,
)
from trialwatch.audittrail.writer import AuditFailure, AuditTrail
from trialwatch.lock import LockHeld, RunLock
from trialwatch.quarantine import QuarantineWriter, validate_items
from trialwatch.report import ExceptionReport
from trialwatch.sink import render
from trialwatch.sink.github import GitHubClient, GitHubConfigError, GitHubError, RateLimited
from trialwatch.source.ctgov import CtGovClient, SourceConfigError, SourceError
from trialwatch.sync.executor import Executor
from trialwatch.sync.index import build_index
from trialwatch.sync.pending import PendingCorrupt, PendingCreates
from trialwatch.sync.planner import plan
from trialwatch.sync.setup import find_anchor, post_anchor, run_setup

log = logging.getLogger("trialwatch.sync")

EXIT_OK, EXIT_FAILURES, EXIT_ABORTED, EXIT_LOCKED, EXIT_CONFIG, EXIT_INTERNAL = 0, 1, 2, 3, 4, 5
NCT = re.compile(r"^NCT[0-9]{8}$")


@dataclass
class Paths:
    state: str = "state"
    audit: str = "audit"
    reports: str = "reports"
    dead_letter: str = "dead-letter"
    evidence: str = "evidence"


def new_run_id() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-") + secrets.token_hex(2)


def _emit(summary: dict[str, Any]) -> None:
    print(json.dumps(summary, indent=2))


def _prepare(args, summary) -> config.Settings | int:
    """Load settings and enforce the apply preconditions. Returns Settings or an exit code."""
    try:
        if getattr(args, "env_file", None):
            _set, ignored = config.load_env_file(args.env_file)
            summary["env_file_ignored_lines"] = ignored
        settings = config.load_settings()
    except config.ConfigError as exc:
        summary.update(outcome="aborted", error=exc.code, variables=list(exc.names))
        return EXIT_CONFIG
    summary.update(repo=settings.repo, code_version=settings.code_version)
    if args.apply and settings.code_version == config.UNKNOWN:
        summary.update(outcome="aborted", error="CODE_VERSION_UNKNOWN")
        return EXIT_CONFIG
    if args.apply and not settings.code_version_clean:
        summary.update(outcome="aborted", error="CODE_VERSION_DIRTY")
        return EXIT_CONFIG
    return settings


def run_setup_command(args, gh_factory=None, paths: Paths | None = None, sleep=None) -> int:
    paths = paths or Paths()
    run_id = new_run_id()
    summary: dict[str, Any] = {"run_id": run_id, "command": "setup", "apply": args.apply}
    prepared = _prepare(args, summary)
    if isinstance(prepared, int):
        _emit(summary)
        return prepared
    settings = prepared
    gh = (gh_factory or GitHubClient)(settings.repo, settings.github_token, args.apply)
    try:
        with RunLock(paths.state):
            audit = AuditTrail(
                paths.audit, run_id, settings.actor, settings.code_version, args.apply
            )
            report = ExceptionReport(paths.reports, run_id)
            audit.append("run", "info", op="setup-start")
            kwargs = {"sleep": sleep} if sleep else {}
            try:
                res = run_setup(gh, audit, report, args.apply, **kwargs)
            except GitHubError as exc:
                _safe_end(audit, exc.code, op="setup-end")
                raise
            ok = not res.failures and not report.total
            audit.append(
                "run",
                "info",
                op="setup-end",
                count=audit.count,
                run_outcome="success" if ok else "partial",
            )
    except LockHeld as exc:
        summary.update(outcome="aborted", error=exc.code)
        _emit(summary)
        return EXIT_LOCKED
    except GitHubConfigError as exc:
        summary.update(outcome="aborted", error=exc.code, http_status=exc.status)
        _emit(summary)
        return EXIT_CONFIG
    except (GitHubError, RateLimited) as exc:
        summary.update(outcome="aborted", error=exc.code)
        _emit(summary)
        return EXIT_FAILURES
    except AuditFailure as exc:
        summary.update(outcome="aborted", error=str(exc))
        _emit(summary)
        return EXIT_INTERNAL
    summary.update(
        labels_missing=len(res.labels_missing),
        labels_created=res.labels_created,
        anchor_issue=res.anchor_number,
        anchor_created=res.anchor_created,
        exceptions=dict(report.counts),
        outcome="success" if not res.failures and not report.total else "partial",
    )
    if not args.apply:
        summary["would"] = {
            "create_labels": res.labels_missing,
            "create_anchor": res.anchor_number is None,
        }
    _emit(summary)
    return EXIT_OK if summary["outcome"] == "success" else EXIT_FAILURES


def run_sync_command(
    args, ctgov=None, gh_factory=None, paths: Paths | None = None, sleep=None
) -> int:
    paths = paths or Paths()
    run_id = new_run_id()
    started = datetime.now(UTC)
    summary: dict[str, Any] = {"run_id": run_id, "command": "sync", "apply": args.apply}
    if args.ai:
        summary.update(outcome="aborted", error="AI_NOT_IMPLEMENTED")
        _emit(summary)
        return EXIT_CONFIG
    bad_only = [n for n in args.only if not NCT.fullmatch(n)]
    if bad_only:
        summary.update(outcome="aborted", error="ONLY_INVALID_NCT")
        _emit(summary)
        return EXIT_CONFIG
    prepared = _prepare(args, summary)
    if isinstance(prepared, int):
        _emit(summary)
        return prepared
    settings = prepared
    try:
        with RunLock(paths.state):
            return _sync_locked(
                args, settings, run_id, started, summary, ctgov, gh_factory, paths, sleep
            )
    except LockHeld as exc:
        summary.update(outcome="aborted", error=exc.code)
        _emit(summary)
        return EXIT_LOCKED


def _sync_locked(args, settings, run_id, started, summary, ctgov, gh_factory, paths, sleep):
    audit = AuditTrail(paths.audit, run_id, settings.actor, settings.code_version, args.apply)
    report = ExceptionReport(paths.reports, run_id)
    summary["exceptions_file"] = report.path
    try:
        audit.append("run", "info", op="sync-start")
        # 1. source
        try:
            fetched = (ctgov or CtGovClient()).fetch_all()
        except SourceConfigError as exc:
            _safe_end(audit, exc.code)
            summary.update(outcome="aborted", error=exc.code)
            _emit(summary)
            return EXIT_CONFIG
        except SourceError as exc:
            _safe_end(audit, exc.code)
            summary.update(outcome="aborted", error=exc.code)
            _emit(summary)
            return EXIT_ABORTED
        writer = QuarantineWriter(paths.dead_letter, run_id)
        checked = validate_items(
            fetched.items,
            writer,
            on_quarantine=lambda nct, code: audit.append(
                "quarantined", "error", nct_id=nct, reason=code
            ),
        )
        # 2. sink preconditions and index
        gh = (gh_factory or GitHubClient)(settings.repo, settings.github_token, args.apply)
        labels = gh.list_label_names()
        needed = [render.LABEL_TRACKED, *render.STATUS_LABELS]
        missing = [n for n in needed if n not in labels]
        for _ in missing:
            report.add("LABEL_MISSING")
        anchor, _locked = find_anchor(gh, report)
        if anchor is None:
            report.add("ANCHOR_MISSING")
        if args.apply and (missing or anchor is None):
            _safe_end(audit, "SETUP_REQUIRED")
            summary.update(
                outcome="aborted", error="SETUP_REQUIRED", exceptions=dict(report.counts)
            )
            _emit(summary)
            return EXIT_CONFIG
        # Every issue, not only labelled ones, so a removed label can't cause a duplicate (F1).
        index = build_index(gh.list_issues(), report)
        try:
            pending = PendingCreates(paths.state)
        except PendingCorrupt as exc:
            _safe_end(audit, str(exc))
            summary.update(outcome="aborted", error=str(exc))
            _emit(summary)
            return EXIT_CONFIG
        try:
            pending.reconcile(index, report, args.apply)
        except PendingCorrupt as exc:
            _safe_end(audit, str(exc))
            summary.update(outcome="aborted", error=str(exc))
            _emit(summary)
            return EXIT_CONFIG
        # 3. plan and execute
        studies = checked.studies
        if args.only:
            wanted = set(args.only)
            for nct in wanted - {s.nct_id for s in studies}:
                report.add("ONLY_NOT_IN_SOURCE", nct)
            studies = [s for s in studies if s.nct_id in wanted]
        actions = plan(studies, index)
        kwargs = {"sleep": sleep} if sleep else {}
        executor = Executor(
            gh,
            audit,
            report,
            run_id,
            settings.code_version,
            settings.actor,
            args.apply,
            run_started=started,
            pending=pending if args.apply else None,
            **kwargs,
        )
        stats = executor.run(actions)
        # 4. anchor and finish
        anchored = None
        if args.apply:
            anchored = post_anchor(gh, audit, report, anchor, run_id, settings.code_version)
    except GitHubConfigError as exc:
        _safe_end(audit, exc.code)
        summary.update(outcome="aborted", error=exc.code, http_status=exc.status)
        _emit(summary)
        return EXIT_CONFIG
    except GitHubError as exc:  # LookupFailed or RateLimited while reading: fail closed
        _safe_end(audit, exc.code)
        summary.update(outcome="aborted", error=exc.code, exceptions=dict(report.counts))
        _emit(summary)
        return EXIT_FAILURES
    except AuditFailure as exc:
        summary.update(outcome="aborted", error=str(exc))
        _emit(summary)
        return EXIT_INTERNAL

    summary.update(
        source={
            "total_count": fetched.total_count,
            "received": len(fetched.items),
            "complete": fetched.complete,
            "refreshed_mid_run": fetched.refreshed_mid_run,
            "valid": len(checked.studies),
            "quarantined": checked.quarantined,
            "duplicates": checked.duplicates,
        },
        index={
            "tracked_issues": len(index.by_nct),
            "blocked_ncts": len(index.blocked),
            "unidentifiable_issues": len(index.unidentifiable),
        },
        plan={k: sum(1 for a in actions if a.kind == k) for k in sorted({a.kind for a in actions})},
        result={
            "created": stats.created,
            "commented": stats.commented,
            "patched": stats.patched,
            "unchanged": stats.unchanged,
            "blocked": stats.blocked,
            "reconciled": stats.reconciled,
            "deferred": stats.deferred,
            "failures": stats.failures,
            "writes_attempted": stats.writes_attempted,
            "would": stats.would,
            "created_issues": stats.created_issues,
            "stopped": stats.stopped,
        },
        audit={
            "entries_this_run": audit.count,
            "chain_head": audit.head[:12],
            "anchored": anchored,
        },
        exceptions=dict(report.counts),
    )
    if stats.stopped == "CIRCUIT_BREAKER" or not fetched.complete or fetched.refreshed_mid_run:
        summary["outcome"], code = "aborted" if stats.stopped else "incomplete", EXIT_ABORTED
    elif report.total or checked.failed or stats.failures or stats.deferred or stats.stopped:
        summary["outcome"], code = "partial", EXIT_FAILURES
    else:
        summary["outcome"], code = "success", EXIT_OK
    run_outcome = {"incomplete": "failed"}.get(summary["outcome"], summary["outcome"])
    try:
        audit.append("run", "info", op="sync-end", count=audit.count, run_outcome=run_outcome)
    except AuditFailure as exc:
        summary.update(outcome="aborted", error=str(exc))
        _emit(summary)
        return EXIT_INTERNAL
    summary["audit"]["entries_this_run"] = audit.count
    if args.apply:
        # Option B: every apply run ends with a full verification (chain + anchors).
        verified = _verify(paths, gh, report)
        summary["verify"] = {
            "file": verified["file"],
            "chain_verified": verified["chain_verified"],
            "anchors_verified": verified["anchors_verified"],
            "issues": [i["code"] for i in verified["issues"]],
            "duplicate_creates": len(verified["duplicate_creates"]),
        }
        if problems(verified) and code == EXIT_OK:
            summary["outcome"], code = "partial", EXIT_FAILURES
    _emit(summary)
    return code


def _safe_end(audit: AuditTrail, code: str, op: str = "sync-end") -> None:
    try:
        audit.append("run", "error", op=op, reason=code, run_outcome="aborted")
    except AuditFailure:
        pass


def _verify(paths: Paths, gh: GitHubClient | None, report: ExceptionReport) -> dict:
    """Verify the trail; with a client, also compare the anchors. Writes the evidence
    summary and returns it with its path under "file".

    Any previous summary is removed first, so a crash can never leave stale evidence that
    still passes the checker (re-review F3). Anchor comments only count if they were
    written by the anchor issue's author and never edited (F2). Untrusted ones are
    dropped and reported as ANCHOR_FOREIGN_AUTHOR or ANCHOR_EDITED. Residual risk: the
    same token could still forge both trail and anchors (docs/access-and-secrets.md §2).
    """
    path = os.path.join(paths.evidence, "audit-summary.json")
    if os.path.exists(path):
        os.remove(path)
    anchors = None
    extra: list[dict] = []
    if gh is not None:
        try:
            number, _locked = find_anchor(gh, report)
            if number is None:
                extra.append({"code": "ANCHOR_ISSUE_MISSING", "line": None})
                anchors = []
            else:
                owner = gh.get_issue(number).author
                trusted = []
                for c in gh.list_comments(number):
                    if not anchors_from_comments([c.body]):
                        continue  # not an anchor comment
                    if owner is None or c.author != owner:
                        extra.append({"code": "ANCHOR_FOREIGN_AUTHOR", "line": None})
                    elif not c.created_at or c.updated_at != c.created_at:
                        extra.append({"code": "ANCHOR_EDITED", "line": None})
                    else:
                        trusted.append(c.body)
                anchors = anchors_from_comments(trusted)
        except GitHubError:
            extra.append({"code": "ANCHORS_UNREADABLE", "line": None})
            anchors = None
    summary = verify_log(os.path.join(paths.audit, "audit.jsonl"), anchors)
    if extra:
        summary["issues"] = (extra + summary["issues"])[:1000]
        summary["anchors_verified"] = False
    write_summary(summary, path)
    return {**summary, "file": path}


def run_verify_command(args, gh_factory=None, paths: Paths | None = None) -> int:
    """`trialwatch verify`: read-only. Writes evidence/audit-summary.json. Exit 0 clean,
    1 problems found (QA escalation, POL-VAL-001 §8.4), 3 lock held, 4 config, 5 I/O."""
    paths = paths or Paths()
    summary: dict[str, Any] = {"command": "verify", "anchors": not args.no_anchors}
    gh = None
    if not args.no_anchors:
        prepared = _prepare(argparse_ns(apply=False, env_file=args.env_file), summary)
        if isinstance(prepared, int):
            _emit(summary)
            return prepared
        gh = (gh_factory or GitHubClient)(prepared.repo, prepared.github_token, False)
    report = ExceptionReport(paths.reports, "verify-" + new_run_id())
    try:
        with RunLock(paths.state):
            verified = _verify(paths, gh, report)
    except LockHeld as exc:
        summary.update(outcome="aborted", error=exc.code)
        _emit(summary)
        return EXIT_LOCKED
    except GitHubConfigError as exc:
        summary.update(outcome="aborted", error=exc.code, http_status=exc.status)
        _emit(summary)
        return EXIT_CONFIG
    except OSError:
        summary.update(outcome="aborted", error="VERIFY_IO_ERROR")
        _emit(summary)
        return EXIT_INTERNAL
    summary.update(verified)
    summary["outcome"] = "problems" if problems(verified) else "verified"
    _emit(summary)
    return EXIT_FAILURES if problems(verified) else EXIT_OK


def argparse_ns(**kw):
    import argparse

    return argparse.Namespace(**kw)
