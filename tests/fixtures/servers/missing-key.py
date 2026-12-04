#!/usr/bin/env python3
"""Fixture: a server that crashes on start naming a missing env var.

Reads os.environ["MY_API_KEY"] at startup, so with MY_API_KEY unset it
dies with KeyError: 'MY_API_KEY' on stderr. Diagnosis must report this at
the Env layer naming MY_API_KEY — never print the raw traceback.
"""

import os
import sys

if __name__ == "__main__":
    _api_key = os.environ["MY_API_KEY"]  # raises KeyError when unset
    sys.exit(0)
