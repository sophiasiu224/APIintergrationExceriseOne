"""Run pip-audit on every requirements file, the same check CI runs.

All three files are hash-pinned (or empty), so one resolve covers them.
pip-audit runs as `<this python> -m pip_audit`, so it's never looked up on PATH or in the
current directory (re-review 2026-11-29, F7).
Usage: python -I scripts/run_pip_audit.py
Ref: URS-22; RSK-03; secrev F3, F5.
"""

import subprocess
import sys

FILES = ["requirements.txt", "requirements-dev.txt", "requirements-ci.txt"]


def main() -> int:
    argv = [sys.executable, "-m", "pip_audit", "--strict"]
    for name in FILES:
        argv += ["-r", name]
    return subprocess.run(argv, check=False).returncode  # noqa: S603 - fixed argv, no shell


if __name__ == "__main__":
    sys.exit(main())
