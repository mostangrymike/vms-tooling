#!/usr/bin/env python3
"""SSH_ASKPASS helper for vms-tooling.

OpenSSH runs this when it needs the account password. It reads the same
owner-only credential file as the Telnet driver and prints the password to
standard output. Nothing is logged and no value is passed on a command line.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from vms_credentials import DEFAULT_PATH, load_credentials


def main() -> int:
    try:
        credentials = load_credentials(os.environ.get("VMS_CREDENTIALS", DEFAULT_PATH))
    except Exception:
        return 1
    sys.stdout.write(credentials.password + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
