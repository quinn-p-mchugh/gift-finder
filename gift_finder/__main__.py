"""Allow ``python -m gift_finder``."""

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
