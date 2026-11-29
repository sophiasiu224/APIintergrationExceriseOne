"""Run pip-audit the way CI does: unhashed files together, the hashed CI lock separately.

pip-audit can't mix hashed and unhashed requirement files in one resolve.
Usage: python -I scripts/run_pip_audit.py
Ref: URS-22; RSK-03; secrev 2026-11-29 F3.
"""

import shutil
import subprocess
import sys

CALLS = [
    ["--strict", "-r", "requirements.txt", "-r", "requirements-dev.txt"],
    ["--strict", "-r", "requirements-ci.txt"],
]


def main() -> int:
    exe = shutil.which("pip-audit")
    if not exe:
        print("pip-audit not found: install requirements-dev.txt", file=sys.stderr)
        return 1
    rc = 0
    for args in CALLS:
        rc |= subprocess.run([exe, *args], check=False).returncode  # noqa: S603 - fixed argv
    return 1 if rc else 0


if __name__ == "__main__":
    sys.exit(main())
