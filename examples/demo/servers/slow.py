#!/usr/bin/env python3
"""Demo server: sleeps DELAY seconds before answering initialize.

Usage: slow.py [DELAY_SECONDS]  (default 5; the demo uses 35, past
Claude Code's 30-second timeout).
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
