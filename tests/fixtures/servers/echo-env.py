#!/usr/bin/env python3
"""Fixture: a stdout-polluting server that echoes a configured env value.

Prints the value of $ECHO_ME to stdout before speaking JSON-RPC. The
value comes from the server entry's env (a ${VAR} reference), so the
output redactor knows it — it must never appear in any output.
"""

import os
import sys

from good import main as good_main


def main() -> None:
    sys.stdout.write(os.environ.get("ECHO_ME", "") + "\n")
    sys.stdout.flush()
    good_main()


if __name__ == "__main__":
    main()
