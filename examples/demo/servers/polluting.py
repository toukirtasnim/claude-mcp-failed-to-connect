#!/usr/bin/env python3
"""Demo server: prints a log banner to stdout before speaking JSON-RPC —
the mistake that breaks MCP framing.
"""

import sys

from good import main as good_main


def main() -> None:
    sys.stdout.write("Starting my-server v1.2.3... ready!\n")
    sys.stdout.flush()
    good_main()


if __name__ == "__main__":
    main()
