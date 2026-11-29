"""Exclusive run lock in state/. A stale lock is reported, never broken automatically.

The lock file is created with O_CREAT|O_EXCL, so two runs can't both hold it. It holds the
PID and start time. A lock older than STALE_AFTER is reported as LOCK_STALE so an operator
can check the old run is really gone and delete the file (ADR-0001 D3; runbook).

Ref: URS-11; RSK-10, RSK-11; api-client-standards REL-10.
"""

from __future__ import annotations

import json
import os
import time

STALE_AFTER = 3 * 60 * 60  # 3 h: longer than the scheduler's 2 h run limit (ADR-0001 D9)


class LockHeld(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class RunLock:
    def __init__(self, directory: str, now=time.time):
        self.path = os.path.join(directory, "run.lock")
        self.directory = directory
        self.now = now
        self.held = False

    def __enter__(self) -> RunLock:
        os.makedirs(self.directory, exist_ok=True)
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            raise LockHeld(self._held_code()) from None
        with os.fdopen(fd, "w", encoding="ascii") as fh:
            json.dump({"pid": os.getpid(), "started": int(self.now())}, fh)
        self.held = True
        return self

    def _held_code(self) -> str:
        try:
            with open(self.path, encoding="ascii") as fh:
                started = int(json.load(fh)["started"])
        except (OSError, ValueError, KeyError, TypeError, UnicodeDecodeError):
            return "LOCK_UNREADABLE"
        return "LOCK_STALE" if self.now() - started > STALE_AFTER else "LOCK_HELD"

    def __exit__(self, *exc) -> None:
        if self.held:
            try:
                os.remove(self.path)
            except FileNotFoundError:
                pass
            self.held = False
