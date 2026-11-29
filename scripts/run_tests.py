"""Run every unittest suite in the repo, the same set CI runs. Exit non-zero on any failure.

Usage: python -I scripts/run_tests.py
Ref: URS-22; POL-VAL-001 §7.2 (results must be produced, not asserted).
"""

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SUITES = [
    ROOT / "tests",
    ROOT / ".claude" / "hooks",
    ROOT / ".claude" / "skills" / "validation-pack" / "scripts",
]


def main() -> int:
    ok = True
    for start in SUITES:
        print(f"== {start.relative_to(ROOT).as_posix()}")
        suite = unittest.defaultTestLoader.discover(str(start), pattern="test_*.py")
        result = unittest.TextTestRunner(verbosity=1).run(suite)
        ok = ok and result.wasSuccessful() and result.testsRun > 0
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
