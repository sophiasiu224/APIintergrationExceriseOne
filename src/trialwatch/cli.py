"""Command-line entry point.

Skeleton only: parses the safety flags and does nothing else. It makes no network calls and
writes nothing. Dry-run is the default; writes need --apply (URS-09, RSK-02).

Ref: ADR-0001 D3, D10; URS-09, URS-10, URS-20.
"""

import argparse

from trialwatch import __version__

EXIT_OK = 0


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
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    mode = "apply" if args.apply else "dry-run"
    print(f"trialwatch {__version__}: mode={mode} ai={'on' if args.ai else 'off'}")
    print("Not implemented yet (skeleton). Nothing was read or written.")
    return EXIT_OK
