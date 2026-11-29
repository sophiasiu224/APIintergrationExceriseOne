"""Uncertain creates carried between runs, so a slow-to-appear issue can't be created twice.

When a create is AMBIGUOUS and reading back by its request ID can't find it, the NCT and
request ID are saved in state/pending-creates.json (apply runs only). On the next run, before
planning:
- The request ID or NCT is now in the full index → the create did happen: entry cleared.
- Not found, and the entry is younger than SETTLE_SECONDS → the NCT is blocked for this run
  (PENDING_CREATE). This covers a list that lags just after a write.
- Not found and older than SETTLE_SECONDS → the create didn't happen: entry cleared
  (PENDING_EXPIRED) and the NCT may be created again.
This takes the issue list's read-after-write lag out of the idempotency argument (security
review 2026-11-29 feat/github-sink, F2; POL-VAL-001 §9.3). The remaining assumption is that a
created issue shows in the list within SETTLE_SECONDS [ASSUMPTION].

The file holds NCT IDs, request IDs and timestamps only. It is rewritten atomically. If it
can't be read or has the wrong shape, the run stops (PendingCorrupt): an unreadable file is never
treated as "nothing pending".

Ref: ADR-0001 D5; URS-04, URS-07; RSK-01; api-client-standards REL-03, REL-05, REL-09.
"""

from __future__ import annotations

import json
import os
import re
import time

from trialwatch.report import ExceptionReport
from trialwatch.sync.index import Index

SETTLE_SECONDS = 15 * 60  # [ASSUMPTION] the issue list catches up within 15 minutes
MAX_FILE_BYTES = 1024 * 1024
CLOCK_SKEW = 60  # a timestamp further in the future than this is invalid (re-review F3)
_NCT = re.compile(r"^NCT[0-9]{8}$")
_REQ = re.compile(r"^[0-9a-f]{32}$")


class PendingCorrupt(Exception):
    pass


class PendingCreates:
    def __init__(self, directory: str, now=time.time):
        self.path = os.path.join(directory, "pending-creates.json")
        self.directory = directory
        self.now = now
        self.entries = self._load()

    def _load(self) -> dict[str, dict]:
        try:
            if os.path.getsize(self.path) > MAX_FILE_BYTES:
                raise PendingCorrupt("PENDING_STATE_CORRUPT")
            with open(self.path, encoding="ascii") as fh:
                data = json.load(fh)
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, UnicodeDecodeError):
            raise PendingCorrupt("PENDING_STATE_CORRUPT") from None
        if not isinstance(data, dict):
            raise PendingCorrupt("PENDING_STATE_CORRUPT")
        for nct, entry in data.items():
            if (
                not _NCT.fullmatch(nct)
                or not isinstance(entry, dict)
                or not _REQ.fullmatch(str(entry.get("req", "")))
                or not isinstance(entry.get("ts"), int)
                or isinstance(entry.get("ts"), bool)
                or not 0 < entry["ts"] <= self.now() + CLOCK_SKEW
            ):
                raise PendingCorrupt("PENDING_STATE_CORRUPT")
        return data

    def _save(self) -> None:
        """Atomic rewrite. A failure raises PendingCorrupt("PENDING_STATE_UNWRITABLE"), so
        callers can stop the run instead of crashing (re-review F2)."""
        tmp = self.path + ".tmp"
        try:
            os.makedirs(self.directory, exist_ok=True)
            with open(tmp, "w", encoding="ascii") as fh:
                json.dump(self.entries, fh, sort_keys=True)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)
        except OSError:
            raise PendingCorrupt("PENDING_STATE_UNWRITABLE") from None

    def add(self, nct: str, req: str) -> None:
        self.entries[nct] = {"req": req, "ts": int(self.now())}
        self._save()

    def reconcile(self, index: Index, report: ExceptionReport, apply: bool) -> None:
        """Clear what the index proves, block what is still settling. Dry-run never changes
        the file (AUD-04), it only blocks and reports."""
        changed = False
        for nct, entry in list(self.entries.items()):
            if nct in index.by_nct or entry["req"] in index.requests:
                del self.entries[nct]
                changed = True
            elif self.now() - entry["ts"] < SETTLE_SECONDS:
                index.blocked.add(nct)
                report.add("PENDING_CREATE", nct)
            else:
                del self.entries[nct]
                changed = True
                report.add("PENDING_EXPIRED", nct)
        if changed and apply:
            self._save()
