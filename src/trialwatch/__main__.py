"""Allow `python -m trialwatch`."""

import sys

from trialwatch.cli import main

if __name__ == "__main__":
    sys.exit(main())
