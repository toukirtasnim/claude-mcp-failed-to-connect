#!/usr/bin/env python3
"""Fixture: a crashing stdio MCP server — exits immediately, no output."""

import sys

if __name__ == "__main__":
    sys.stderr.write("boom: failed to start\n")
    sys.exit(1)
