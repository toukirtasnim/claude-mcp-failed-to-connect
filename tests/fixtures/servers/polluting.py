#!/usr/bin/env python3
"""Fixture: a stdout-polluting stdio MCP server.

Prints a log banner to stdout before speaking JSON-RPC — the exact
mistake that breaks MCP framing, because the client expects the first
stdout line to be a JSON-RPC message.
"""

import sys

from good import main as good_main


def main() -> None:
    sys.stdout.write("Starting my-server v1.2.3... ready!\n")
    sys.stdout.flush()
    good_main()


if __name__ == "__main__":
    main()
