#!/usr/bin/env python3
"""Fixture: a slow stdio MCP server — sleeps before answering initialize.

Usage: slow.py [DELAY_SECONDS]  (default 5)

With a short --timeout the handshake times out; with a long one it
connects. The delay is a command-line argument so tests can stay fast
while the demo uses a >30s delay.
"""

import sys
import time

from good import main as good_main


def main() -> None:
    delay = float(sys.argv[1]) if len(sys.argv) > 1 else 5.0
    time.sleep(delay)
    good_main()


if __name__ == "__main__":
    main()
