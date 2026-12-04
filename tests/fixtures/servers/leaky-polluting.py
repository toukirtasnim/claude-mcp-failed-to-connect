#!/usr/bin/env python3
"""Fixture: a stdout-polluting server that prints a fake token.

Prints a bearer-style token to stdout before speaking JSON-RPC. The token
must never appear in any output — the polluted-stdout error embeds the
line, so the output redactor has to blank it.
"""

import sys

from good import main as good_main


def main() -> None:
    sys.stdout.write("sk-LEAKTEST-0123456789abcdef\n")
    sys.stdout.flush()
    good_main()


if __name__ == "__main__":
    main()
