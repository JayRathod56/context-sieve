"""Allow ``python -m context_sieve``."""

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
