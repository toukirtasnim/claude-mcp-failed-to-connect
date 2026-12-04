#!/usr/bin/env python3
"""Demo server: crashes immediately on start (non-zero exit, no output)."""

import sys

if __name__ == "__main__":
    sys.stderr.write("boom: failed to start\n")
    sys.exit(1)
