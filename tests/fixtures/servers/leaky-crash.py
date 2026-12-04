#!/usr/bin/env python3
"""Fixture: a server that crashes on start printing a fake secret to stderr.

The secret must never appear in any output — diagnosis takes nothing from
stderr except a missing-env-var NAME, and this stderr names none.
"""

import sys

if __name__ == "__main__":
    sys.stderr.write(
        "FATAL: could not authenticate with sk-LEAKSECRET-0123456789abcdef\n"
    )
    sys.exit(1)
