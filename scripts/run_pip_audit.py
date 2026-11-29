"""Run pip-audit on every requirements file, the same check CI runs.

All three files are hash-pinned (or empty), so one resolve covers them.
pip-audit runs as `<this python> -I -m pip_audit`. `-I` (isolated mode) stops Python from
putting the current directory first on sys.path, so a planted `pip_audit` module in the repo
can't run instead of the installed one. The parent's `-I` doesn't carry over to a child
process, so it is passed explicitly (security review 3, F1; earlier F7).
Usage: python -I scripts/run_pip_audit.py
Ref: URS-22; RSK-03.
"""

import subprocess
import sys

FILES = ["requirements.txt", "requirements-dev.txt", "requirements-ci.txt"]


def build_argv() -> list[str]:
    argv = [sys.executable, "-I", "-m", "pip_audit", "--strict"]
    for name in FILES:
        argv += ["-r", name]
    return argv


def main() -> int:
    return subprocess.run(build_argv(), check=False).returncode  # noqa: S603 - fixed argv, no shell


if __name__ == "__main__":
    sys.exit(main())
