#!/usr/bin/env python3
"""Allow `python -m mcp_failed_to_connect check ...`."""

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
