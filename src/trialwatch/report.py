"""Exception report: one JSON Lines file per run in reports/, for a person to act on.

Each entry holds the run ID, a timestamp, a fixed exception code, and the NCT ID and/or issue
number when known. No source text, no payloads. Codes include DUPLICATE_MARKER,
MARKER_INVALID, UNIDENTIFIABLE_ISSUE, DATE_REGRESSION, WRITE_UNCERTAIN, WRITE_REJECTED,
WRITE_DEFERRED, LOOKUP_FAILED, LABEL_MISSING, ANCHOR_MISSING, WRITE_BUDGET_REACHED,
CIRCUIT_BREAKER (docs/issue-format.md §7).

Ref: ADR-0001 D10; URS-10; api-client-standards REL-08.
"""

from __future__ import annotations

import json
import os
import re
from collections import Counter
from datetime import UTC, datetime

_CODE = re.compile(r"^[A-Z_]{1,40}$")
_NCT = re.compile(r"^NCT[0-9]{8}$")


class ExceptionReport:
    def __init__(self, directory: str, run_id: str):
        self.directory = directory
        self.path = os.path.join(directory, f"{run_id}-exceptions.jsonl")
        self.run_id = run_id
        self.counts: Counter[str] = Counter()

    def add(self, code: str, nct_id: str | None = None, issue_number: int | None = None) -> None:
        if not _CODE.fullmatch(code):
            raise ValueError("bad exception code")
        entry = {
            "run_id": self.run_id,
            "ts": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "code": code,
            "nct_id": nct_id if isinstance(nct_id, str) and _NCT.fullmatch(nct_id) else None,
            "issue_number": issue_number if isinstance(issue_number, int) else None,
        }
        os.makedirs(self.directory, exist_ok=True)
        with open(self.path, "a", encoding="ascii") as fh:
            fh.write(json.dumps(entry, sort_keys=True) + "\n")
        self.counts[code] += 1

    @property
    def total(self) -> int:
        return sum(self.counts.values())
