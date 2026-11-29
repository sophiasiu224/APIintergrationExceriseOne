"""Command-line entry point.

`trialwatch` (no subcommand) is still the skeleton sync: it parses the safety flags and does
nothing else. Dry-run is the default; writes need --apply (URS-09, RSK-02).

`trialwatch fetch` is read-only. It fetches every study from ClinicalTrials.gov, validates
each one, quarantines bad records to dead-letter/, and prints a JSON summary to stdout. It
writes nothing to GitHub and nothing to state/. The summary holds counts, IDs, enums and
hashes only, never study text (SEC-05).

Exit codes (ADR-0001 D10): 0 ok, 1 record failures, 2 fetch incomplete or aborted,
4 configuration error, 5 internal error.

Ref: ADR-0001 D3, D10; URS-01, URS-02, URS-03, URS-09, URS-10, URS-20.
"""

from __future__ import annotations

import argparse
import json
import logging
import secrets
import sys
from collections import Counter
from datetime import UTC, datetime

from trialwatch import __version__

EXIT_OK = 0
EXIT_RECORD_FAILURES = 1
EXIT_ABORTED = 2
EXIT_CONFIG = 4
EXIT_INTERNAL = 5


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="trialwatch",
        description="Sync ClinicalTrials.gov studies into GitHub Issues. Dry-run by default.",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="perform writes. Without it, the run only reports what it would do.",
    )
    parser.add_argument(
        "--ai",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="draft AI summaries (default: off).",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command")
    fetch = sub.add_parser("fetch", help="read-only: fetch and validate studies, print a summary")
    fetch.add_argument("--dead-letter-dir", default="dead-letter", help="quarantine folder")
    verify = sub.add_parser(
        "verify", help="read-only: verify the trail and write evidence/audit-summary.json"
    )
    verify.add_argument("--env-file", help="read KEY=VALUE settings from this file first")
    verify.add_argument(
        "--no-anchors",
        action="store_true",
        help="offline: skip the anchor comparison (anchors_verified is null)",
    )
    for name, help_text in (
        ("setup", "create the label catalogue and the locked audit-anchor issue"),
        ("sync", "sync studies into GitHub Issues"),
    ):
        p = sub.add_parser(name, help=help_text + " (dry-run unless --apply)")
        p.add_argument("--apply", action="store_true", help="perform writes (default: dry-run)")
        p.add_argument("--env-file", help="read KEY=VALUE settings from this file first")
        if name == "sync":
            p.add_argument(
                "--only",
                action="append",
                default=[],
                metavar="NCT_ID",
                help="limit writes to these studies (repeatable); the index still reads all",
            )
            p.add_argument("--dead-letter-dir", default="dead-letter", help="quarantine folder")
            p.add_argument(
                "--ai",
                action=argparse.BooleanOptionalAction,
                default=False,
                help="draft AI summaries (not implemented yet: refused)",
            )
    return parser


def new_run_id() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%MZ-") + secrets.token_hex(2)


def configure_logging() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    # urllib3 logs full URLs with query strings at DEBUG; keep it quiet (SEC-05).
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def run_fetch(args: argparse.Namespace, client=None) -> int:
    from trialwatch.quarantine import QuarantineWriter, validate_items
    from trialwatch.source.ctgov import (
        CtGovClient,
        SourceConfigError,
        SourceError,
    )

    log = logging.getLogger("trialwatch.fetch")
    run_id = new_run_id()
    summary: dict = {"run_id": run_id, "mode": "fetch-only", "code_version": __version__}
    try:
        client = client or CtGovClient()
        result = client.fetch_all()
    except SourceConfigError as exc:
        summary.update(outcome="aborted", error=exc.code, http_status=exc.status)
        _emit(summary)
        return EXIT_CONFIG
    except SourceError as exc:
        summary.update(outcome="aborted", error=exc.code, http_status=exc.status)
        _emit(summary)
        return EXIT_ABORTED

    writer = QuarantineWriter(args.dead_letter_dir, run_id)
    checked = validate_items(result.items, writer)
    statuses = Counter(s.status.value for s in checked.studies)
    summary.update(
        api_version=result.api_version,
        data_timestamp=result.data_timestamp_before,
        refreshed_mid_run=result.refreshed_mid_run,
        total_count=result.total_count,
        pages=result.pages,
        received=len(result.items),
        complete=result.complete,
        valid=len(checked.studies),
        quarantined=checked.quarantined,
        duplicates=checked.duplicates,
        reasons=checked.reasons,
        statuses=dict(statuses.most_common()),
        sample=[
            {
                "nct_id": s.nct_id,
                "status": s.status.value,
                "last_update": s.last_update.isoformat(),
                "phases": list(s.phases),
                "fingerprint": s.fingerprint[:12],
            }
            for s in checked.studies[:3]
        ],
    )
    if checked.quarantined:
        summary["dead_letter_file"] = writer.path
    if not result.complete:
        log.error("FETCH_INCOMPLETE received=%d total=%d", len(result.items), result.total_count)
    if result.refreshed_mid_run:
        log.error("SOURCE_REFRESHED_MID_RUN")

    if not result.complete or result.refreshed_mid_run:
        summary["outcome"] = "incomplete"
        code = EXIT_ABORTED
    elif checked.failed:
        summary["outcome"] = "partial"
        code = EXIT_RECORD_FAILURES
    else:
        summary["outcome"] = "success"
        code = EXIT_OK
    _emit(summary)
    return code


def _emit(summary: dict) -> None:
    print(json.dumps(summary, indent=2))


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command in ("fetch", "setup", "sync", "verify"):
        configure_logging()
        from trialwatch import commands

        handler = {
            "fetch": run_fetch,
            "setup": commands.run_setup_command,
            "sync": commands.run_sync_command,
            "verify": commands.run_verify_command,
        }[args.command]
        try:
            return handler(args)
        except Exception as exc:  # last-resort guard: fixed code + type name, no traceback data
            print(f"INTERNAL_ERROR {type(exc).__name__}", file=sys.stderr)
            return EXIT_INTERNAL
    mode = "apply" if args.apply else "dry-run"
    print(f"trialwatch {__version__}: mode={mode} ai={'on' if args.ai else 'off'}")
    print("Not implemented yet (skeleton). Nothing was read or written.")
    return EXIT_OK
