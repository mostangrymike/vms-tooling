#!/usr/bin/env python3
"""SSH command execution and SFTP-protocol file transfer for OpenVMS.

Uses the system OpenSSH clients and the owner-only credential file. The
password is supplied through an ``SSH_ASKPASS`` helper, so no value appears in
an argument list and no interactive prompt is needed.

Transfers use ``scp``, which speaks the SFTP protocol by default. The ``sftp``
binary is not used because ``sftp -b`` forces ``BatchMode`` and refuses
password authentication.

CLI
---
    python3 vms_ssh.py run "SHOW TIME"
    python3 vms_ssh.py put local.txt VMSTEST.TXT
    python3 vms_ssh.py get VMSTEST.TXT local.txt
    python3 vms_ssh.py ls "SYS$SYSDEVICE:[MIKE]"
    python3 vms_ssh.py rm "VMSTEST.TXT;*"
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
import os
import subprocess
import sys
from typing import Optional

from vms_credentials import DEFAULT_PATH, CredentialError, Credentials, load_credentials

SSH = "/usr/bin/ssh"
SCP = "/usr/bin/scp"
ASKPASS = Path(__file__).resolve().with_name("vms_askpass.py")
OPTIONS = [
    "-o", "StrictHostKeyChecking=accept-new",
    "-o", "PubkeyAuthentication=no",
    "-o", "PreferredAuthentications=password,keyboard-interactive",
    "-o", "ConnectTimeout=15",
]


@dataclass
class Outcome:
    command: list[str]
    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0


def askpass_environment(credentials_path: Optional[str] = None) -> dict[str, str]:
    """Environment that points OpenSSH at the askpass helper."""
    environment = os.environ.copy()
    environment["SSH_ASKPASS"] = str(ASKPASS)
    environment["SSH_ASKPASS_REQUIRE"] = "force"
    environment.setdefault("DISPLAY", ":0")
    if credentials_path:
        environment["VMS_CREDENTIALS"] = str(Path(credentials_path).expanduser())
    return environment


def target(credentials: Credentials) -> str:
    """OpenVMS account used by ssh and scp."""
    return f"{credentials.username.lower()}@{credentials.host}"


def ssh_argv(credentials: Credentials, command: str, port: int = 22) -> list[str]:
    argv = [SSH, "-p", str(port), *OPTIONS, target(credentials), command]
    return argv


def scp_argv(credentials: Credentials, source: str, destination: str,
             port: int = 22) -> list[str]:
    return [SCP, "-P", str(port), *OPTIONS, source, destination]


def _run(argv: list[str], *, credentials_path: Optional[str], timeout: float) -> Outcome:
    try:
        completed = subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=askpass_environment(credentials_path),
        )
    except subprocess.TimeoutExpired:
        return Outcome(argv, 124, "", f"timed out after {timeout:.0f}s")
    except OSError as exc:
        return Outcome(argv, 127, "", f"cannot run {argv[0]}: {exc}")
    return Outcome(argv, completed.returncode, completed.stdout, completed.stderr)


def run(credentials: Credentials, command: str, *, port: int = 22,
        timeout: float = 120.0, credentials_path: Optional[str] = None) -> Outcome:
    return _run(ssh_argv(credentials, command, port),
                credentials_path=credentials_path, timeout=timeout)


def put(credentials: Credentials, local: str, remote: str, *, port: int = 22,
        timeout: float = 300.0, credentials_path: Optional[str] = None) -> Outcome:
    if not Path(local).is_file():
        return Outcome([], 1, "", f"local file not found: {local}")
    argv = scp_argv(credentials, str(Path(local).expanduser()),
                    f"{target(credentials)}:{remote}", port)
    return _run(argv, credentials_path=credentials_path, timeout=timeout)


def get(credentials: Credentials, remote: str, local: str, *, port: int = 22,
        timeout: float = 300.0, credentials_path: Optional[str] = None) -> Outcome:
    argv = scp_argv(credentials, f"{target(credentials)}:{remote}",
                    str(Path(local).expanduser()), port)
    return _run(argv, credentials_path=credentials_path, timeout=timeout)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="OpenVMS SSH and SFTP-protocol transfer")
    parser.add_argument("--credentials", default=None)
    parser.add_argument("--port", type=int, default=22, help="SSH port (default 22)")
    parser.add_argument("--timeout", type=float, default=120.0)
    sub = parser.add_subparsers(dest="action", required=True)

    run_parser = sub.add_parser("run", help="run one DCL command over SSH")
    run_parser.add_argument("command")
    put_parser = sub.add_parser("put", help="upload a file")
    put_parser.add_argument("local")
    put_parser.add_argument("remote")
    get_parser = sub.add_parser("get", help="download a file")
    get_parser.add_argument("remote")
    get_parser.add_argument("local")
    ls_parser = sub.add_parser("ls", help="list a remote filespec")
    ls_parser.add_argument("path", nargs="?", default="")
    rm_parser = sub.add_parser("rm", help="delete a remote filespec")
    rm_parser.add_argument("path")

    args = parser.parse_args(argv)
    try:
        credentials = load_credentials(args.credentials or DEFAULT_PATH)
    except CredentialError as exc:
        parser.exit(2, f"credentials: {exc}\n")

    if args.action == "run":
        outcome = run(credentials, args.command, port=args.port,
                      timeout=args.timeout, credentials_path=args.credentials)
    elif args.action == "put":
        outcome = put(credentials, args.local, args.remote, port=args.port,
                      timeout=args.timeout, credentials_path=args.credentials)
    elif args.action == "get":
        outcome = get(credentials, args.remote, args.local, port=args.port,
                      timeout=args.timeout, credentials_path=args.credentials)
    elif args.action == "ls":
        command = "DIRECTORY" + (f" {args.path}" if args.path else "")
        outcome = run(credentials, command, port=args.port,
                      timeout=args.timeout, credentials_path=args.credentials)
    elif args.action == "rm":
        outcome = run(credentials, f"DELETE {args.path}", port=args.port,
                      timeout=args.timeout, credentials_path=args.credentials)
    else:  # pragma: no cover - argparse enforces the choices
        parser.error("unknown action")

    if outcome.stdout:
        print(outcome.stdout, end="")
    if outcome.stderr:
        print(outcome.stderr, end="", file=sys.stderr)
    return 0 if outcome.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
