"""Owner-only credential store for OpenVMS automation.

Credentials live outside the repository. Values are never printed, logged, or
accepted as command-line arguments.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import getpass
import json
import os
from pathlib import Path
import re
import stat

DEFAULT_PATH = "~/.config/openvms-vms/credentials.json"


class CredentialError(RuntimeError):
    """A credential file or value failed validation."""


@dataclass(repr=False)
class Credentials:
    host: str
    username: str = field(repr=False)
    password: str = field(repr=False)
    port: int = 23


def validate(host: str, port, username: str, password: str) -> Credentials:
    if not isinstance(host, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,255}", host):
        raise CredentialError("Host must be a hostname or IP address")
    try:
        port_number = int(port)
    except (TypeError, ValueError):
        raise CredentialError("Port must be an integer") from None
    if not 1 <= port_number <= 65535:
        raise CredentialError("Port must be between 1 and 65535")
    if not isinstance(username, str) or not re.fullmatch(r"[A-Za-z0-9$_.-]{1,32}", username):
        raise CredentialError("Username must be 1..32 VMS identifier characters")
    if (not isinstance(password, str) or not 1 <= len(password) <= 64
            or any(ord(c) < 33 or ord(c) > 126 for c in password)):
        raise CredentialError("Password must be 1..64 printable ASCII characters")
    return Credentials(host=host, port=port_number, username=username.upper(), password=password)


class FileCredentialProvider:
    def __init__(self, path: str = DEFAULT_PATH):
        self.path = Path(path).expanduser()

    def load(self) -> Credentials:
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError:
            raise CredentialError("Credential file is unavailable; create it outside the repository") from None
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 4096):
                raise CredentialError("Credential file must be owner-owned, regular, mode 0600, at most 4096 bytes")
            with os.fdopen(fd, "r", encoding="utf-8") as handle:
                fd = None
                try:
                    data = json.loads(handle.read(4097))
                except (ValueError, UnicodeError):
                    raise CredentialError("Credential file is not valid JSON") from None
        finally:
            if fd is not None:
                os.close(fd)
        if not isinstance(data, dict):
            raise CredentialError("Credential JSON must be an object")
        allowed = {"host", "port", "username", "password"}
        if set(data) - allowed:
            raise CredentialError("Credential JSON contains unknown keys")
        if not {"host", "username", "password"} <= set(data):
            raise CredentialError("Credential JSON must contain host, username, and password")
        return validate(data["host"], data.get("port", 23), data["username"], data["password"])


def load_credentials(path: str = DEFAULT_PATH) -> Credentials:
    return FileCredentialProvider(path).load()


def store_new(path: str, credentials: Credentials) -> None:
    path_obj = Path(path).expanduser()
    path_obj.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path_obj.parent.stat()
    if path_obj.parent.is_symlink() or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
        raise CredentialError("Credential directory must be owner-only and not a symlink")
    try:
        fd = os.open(path_obj, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except OSError:
        raise CredentialError("Credential destination exists or cannot be created; no overwrite performed") from None
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump({
            "host": credentials.host,
            "port": credentials.port,
            "username": credentials.username,
            "password": credentials.password,
        }, handle)
        handle.write("\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default=DEFAULT_PATH)
    parser.add_argument("--host")
    parser.add_argument("--port", type=int, default=23)
    parser.add_argument("--username")
    args = parser.parse_args()
    try:
        host = args.host or input("VMS host: ").strip()
        username = args.username or input("VMS username: ").strip()
        password = getpass.getpass("VMS password: ")
        credentials = validate(host, args.port, username, password)
        store_new(args.output, credentials)
    except (CredentialError, EOFError, KeyboardInterrupt) as exc:
        parser.exit(1, (str(exc) or "cancelled") + "\n")
    print(f"Created {args.output} with mode 0600. Values were not printed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
