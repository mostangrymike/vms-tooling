#!/usr/bin/env python3
"""Line-mode Telnet driver for OpenVMS.

One command in flight, wait for the DCL ``$`` prompt, capture ``$STATUS`` and
``$SEVERITY`` after each command, and stream complete lines while a command
runs.  Standard library only.

VMS specifics handled here:

* Telnet option negotiation (TTYPE, NAWS, SGA, ECHO).
* Terminal DA1/DA2 queries (``ESC [ c`` and ``ESC Z``) so VMS stops waiting and
  finishes the login.
* The NUL byte VMS writes before its prompt.
* ``SET TERMINAL/NOPAGE`` and, optionally, ``SET PROCESS/PRIVILEGES=ALL``.

CLI
---
    python3 vms_telnet_driver.py probe
    python3 vms_telnet_driver.py run "SHOW TIME"
    python3 vms_telnet_driver.py batch commands.txt
    python3 vms_telnet_driver.py shell

Credentials come from an owner-only JSON file outside the repository.  Values
are never printed and never accepted as command-line arguments.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import re
import select
import socket
import sys
import time
from typing import Callable, Iterator, Optional

from vms_credentials import CredentialError, load_credentials

IAC, DONT, DO, WONT, WILL, SB, SE = 255, 254, 253, 252, 251, 250, 240
BINARY, ECHO, SGA, STATUS, TTYPE, TSPEED, NAWS, XDISPLOC, LINEMODE = 0, 1, 3, 5, 24, 32, 31, 35, 34

ANSI_RE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|[@-_=>])")
CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
PROMPT_RE = re.compile(r"(?m)^\$\s*$")
LOGIN_PROMPT_RE = re.compile(r"Username:\s*$")
PASSWORD_RE = re.compile(r"Password:\s*$")
STATUS_RE = re.compile(r"VMSRC=(\S+)\s+VMSSEV=(\d)")


class VmsError(RuntimeError):
    """Connection or protocol failure."""


class VmsTimeout(VmsError):
    """The expected prompt did not arrive in time."""


class VmsLoginError(VmsError):
    """Logon did not reach a usable DCL prompt."""


def visible(text: str) -> str:
    """Remove ANSI sequences and control bytes, and normalise CRLF."""
    text = ANSI_RE.sub("", text.replace("\r", ""))
    return CONTROL_RE.sub("", text)


@dataclass
class CommandResult:
    command: str
    output: str
    status: Optional[int] = None
    severity: Optional[int] = None
    raw: str = field(default="", repr=False)

    @property
    def success(self) -> bool:
        # VMS condition value: low three bits 1 = success, 3 = severe.
        return self.status is not None and (self.status & 0x7) == 1


def parse_status(text: str) -> tuple[Optional[int], Optional[int]]:
    """Pull the status and severity out of the marker line."""
    match = STATUS_RE.search(text)
    if not match:
        return None, None
    try:
        if match.group(1).upper().startswith("%X"):
            status = int(match.group(1)[2:], 16)
        elif match.group(1).isdigit():
            status = int(match.group(1))
        else:
            status = None
    except ValueError:
        status = None
    return status, int(match.group(2))


def strip_telnet(data: bytes) -> tuple[bytes, bytes]:
    """Split Telnet commands from payload and build the negotiation reply."""
    out = bytearray()
    reply = bytearray()
    i = 0
    while i < len(data):
        byte = data[i]
        if byte != IAC:
            out.append(byte)
            i += 1
            continue
        if i + 1 >= len(data):
            break
        command = data[i + 1]
        if command == SB:
            j = i + 2
            option = data[j] if j < len(data) else None
            j += 1
            payload = bytearray()
            while j + 1 < len(data) and not (data[j] == IAC and data[j + 1] == SE):
                payload.append(data[j])
                j += 1
            j += 2
            if option == TTYPE and payload[:1] == b"\x01":
                reply += bytes([IAC, SB, TTYPE, 0]) + b"VT100" + bytes([IAC, SE])
            i = j
            continue
        if command in (WILL, WONT, DO, DONT):
            if i + 2 >= len(data):
                break
            option = data[i + 2]
            if command == DO:
                if option == TTYPE:
                    reply += bytes([IAC, WILL, TTYPE])
                elif option == NAWS:
                    reply += bytes([IAC, WILL, NAWS])
                    reply += bytes([IAC, SB, NAWS, 0, 80, 0, 24, IAC, SE])
                elif option == SGA:
                    reply += bytes([IAC, WILL, SGA])
                else:
                    reply += bytes([IAC, WONT, option])
            elif command == WILL and option in (ECHO, SGA, STATUS):
                reply += bytes([IAC, DO, option])
            elif command == WILL:
                reply += bytes([IAC, DONT, option])
            i += 3
            continue
        if command == IAC:
            out.append(IAC)
            i += 2
            continue
        i += 2
    return bytes(out), bytes(reply)


class VmsSession:
    """A persistent DCL session over the OpenVMS Telnet service."""

    def __init__(self, host: str, port: int = 23, username: str = "",
                 password: str = "", *, verbose: bool = False,
                 on_line: Optional[Callable[[str], None]] = None,
                 log: Optional[Callable[[str, str], None]] = None):
        self.host = host
        self.port = port
        self._username = username
        self._password = password
        self.verbose = verbose
        self.on_line = on_line
        self._log = log or (lambda level, message: None)
        self._sock: Optional[socket.socket] = None
        self._pending = b""
        self._logged_in = False
        self._da1_sent = False
        self._da2_sent = False

    # -- socket primitives -------------------------------------------------

    def _open(self) -> None:
        if self._sock is not None:
            return
        self._debug(f"connecting to {self.host}:{self.port}")
        try:
            sock = socket.create_connection((self.host, self.port), timeout=15)
        except OSError as exc:
            raise VmsError(f"cannot connect to {self.host}:{self.port}: {exc}") from exc
        sock.setblocking(False)
        self._sock = sock
        self._pending = b""

    def _close_socket(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
        self._sock = None
        self._pending = b""
        self._logged_in = False

    def _send_raw(self, data: bytes) -> None:
        if self._sock is None:
            raise VmsError("not connected")
        try:
            self._sock.sendall(data)
        except OSError as exc:
            raise VmsError(f"send failed: {exc}") from exc

    def _send(self, line: str) -> None:
        self._debug(f">>> {line}")
        self._send_raw(line.encode("latin-1") + b"\r\n")

    def _recv_chunk(self, deadline: float) -> bytes:
        if self._sock is None:
            raise VmsError("not connected")
        remaining = deadline - time.time()
        if remaining <= 0:
            return b""
        ready, _, _ = select.select([self._sock], [], [], min(0.2, remaining))
        if not ready:
            return b""
        try:
            chunk = self._sock.recv(65536)
        except (BlockingIOError, InterruptedError):
            return b""
        except OSError as exc:
            raise VmsError(f"receive failed: {exc}") from exc
        if not chunk:
            raise VmsError("connection closed by host")
        payload, reply = strip_telnet(chunk)
        if reply:
            self._send_raw(reply)
        self._answer_terminal_queries(chunk)
        if payload:
            self._pending += payload
        return payload

    def _answer_terminal_queries(self, chunk: bytes) -> None:
        """VMS asks for terminal capabilities during login and waits for a reply."""
        if not self._da1_sent and (b"\x1b[c" in chunk or b"\x1b[0c" in chunk):
            self._send_raw(b"\x1b[?1;2c")  # VT100 with advanced video
            self._da1_sent = True
            self._debug("answered DA1")
        if not self._da2_sent and b"\x1bZ" in chunk:
            self._send_raw(b"\x1b[?6c")  # VT102
            self._da2_sent = True
            self._debug("answered DA2")

    def _drain(self, seconds: float = 0.3) -> bytes:
        deadline = time.time() + seconds
        collected = bytearray(self._pending)
        self._pending = b""
        while time.time() < deadline:
            collected += self._recv_chunk(deadline)
        return bytes(collected)

    # -- reading -----------------------------------------------------------

    def _read_until(self, predicate: Callable[[str], bool], timeout: float,
                    *, stream: bool = True, label: str = "output") -> str:
        if self._sock is None:
            raise VmsError("not connected")
        deadline = time.time() + timeout
        raw = bytearray(self._pending)
        self._pending = b""
        emitted = 0
        last_data = time.time()
        while True:
            text = visible(raw.decode("latin-1", "replace"))
            if predicate(text):
                if stream and self.on_line:
                    for line in text.split("\n")[emitted:]:
                        if line.strip():
                            self.on_line(line.rstrip())
                self._log("recv", text.replace("\n", "\\n")[:2000])
                self._pending = b""
                return text
            if time.time() > deadline:
                self._pending = bytes(raw)
                raise VmsTimeout(
                    f"no {label} within {timeout:.0f}s; partial output: "
                    + visible(raw.decode("latin-1", "replace"))[-400:]
                )
            chunk = self._recv_chunk(deadline)
            if chunk:
                raw += chunk
                last_data = time.time()
            elif time.time() - last_data > 1.5 and raw and stream and self.on_line:
                text = visible(raw.decode("latin-1", "replace"))
                lines = text.split("\n")
                for line in lines[emitted:-1]:
                    if line.strip():
                        self.on_line(line.rstrip())
                emitted = max(0, len(lines) - 1)

    # -- session -----------------------------------------------------------

    def connect(self, *, timeout: float = 90.0, privileges: bool = True) -> str:
        """Log on and guarantee a usable, optionally elevated DCL prompt."""
        self._open()
        self._drain(0.5)
        self._read_until(
            lambda text: LOGIN_PROMPT_RE.search(text) is not None,
            timeout=15, stream=False, label="Username prompt",
        )
        self._send(self._username)
        self._read_until(
            lambda text: PASSWORD_RE.search(text) is not None,
            timeout=20, stream=False, label="Password prompt",
        )
        self._send(self._password)
        login = self._read_until(
            lambda text: PROMPT_RE.search(text.rstrip()) is not None,
            timeout=timeout, stream=False, label="DCL prompt",
        )
        if PROMPT_RE.search(visible(login).rstrip()) is None:
            raise VmsLoginError("no DCL prompt after logon: " + login.strip()[-400:])
        self._logged_in = True
        self._log("session", "logged on")
        self.command("SET TERMINAL/NOPAGE", timeout=20, capture_status=False)
        if privileges:
            result = self.command("SET PROCESS/PRIVILEGES=ALL", timeout=30)
            if not result.success:
                raise VmsLoginError("could not enable privileges: " + result.output.strip()[-400:])
            self._log("session", "privileges enabled")
        return "connected"

    def command(self, command: str, timeout: float = 120.0, *,
                stream: bool = True, capture_status: bool = True) -> CommandResult:
        """Run one DCL command and wait for the next ``$`` prompt."""
        if self._sock is None:
            raise VmsError("not connected; call connect() first")
        self._drain(0.2)
        self._send(command)
        raw = self._read_until(
            lambda text: PROMPT_RE.search(text.rstrip()) is not None,
            timeout=timeout, stream=stream, label="DCL prompt",
        )
        status = severity = None
        if capture_status:
            status, severity = self._read_status(timeout=min(timeout, 30))
        output = _strip_command_echo(raw, command)
        return CommandResult(command=command, output=output.strip("\n"),
                             status=status, severity=severity, raw=raw)

    def _read_status(self, *, timeout: float) -> tuple[Optional[int], Optional[int]]:
        self._send('WRITE SYS$OUTPUT "VMSRC=", $STATUS, " VMSSEV=", $SEVERITY')
        raw = self._read_until(
            lambda text: STATUS_RE.search(text) is not None,
            timeout=timeout, stream=False, label="status line",
        )
        return parse_status(raw)

    def run(self, commands: list[str], *, timeout: float = 120.0,
            keep_going: bool = False) -> list[CommandResult]:
        results: list[CommandResult] = []
        for command in commands:
            result = self.command(command, timeout=timeout)
            results.append(result)
            if not result.success and not keep_going:
                break
        return results

    def disconnect(self) -> None:
        if self._sock is None:
            return
        try:
            self._send("LOGOUT")
            try:
                self._read_until(lambda text: True, timeout=3, stream=False)
            except (VmsError, VmsTimeout):
                pass
        except VmsError:
            pass
        finally:
            self._close_socket()

    def __enter__(self) -> "VmsSession":
        return self

    def __exit__(self, *exc_info) -> None:
        self.disconnect()

    # -- logging -----------------------------------------------------------

    def _debug(self, message: str) -> None:
        if self.verbose:
            print(f"[vms] {message}", file=sys.stderr, flush=True)


def _strip_command_echo(raw: str, command: str) -> str:
    """Drop the echoed command line and the trailing prompt from output."""
    text = raw.replace("\r", "")
    first, _, rest = text.partition("\n")
    if first.strip().startswith(command.strip()[:40]):
        text = rest
    text = PROMPT_RE.sub("", text)
    return text


# -- CLI -------------------------------------------------------------------


def _iter_file_lines(path: str) -> Iterator[str]:
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line and not line.startswith("#"):
                yield line


def _emit_result(result: CommandResult, show_status: bool) -> None:
    if result.output:
        print(result.output, flush=True)
    if show_status:
        status = "?" if result.status is None else f"%X{result.status:08X}"
        print(f"--- {status} severity={result.severity} "
              f"{'OK' if result.success else 'FAIL'}", file=sys.stderr)
    if not result.success:
        raise SystemExit(1)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="OpenVMS line-mode Telnet driver")
    parser.add_argument("--credentials", default=None,
                        help="credential JSON path (default ~/.config/openvms-vms/credentials.json)")
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--no-privileges", action="store_true",
                        help="do not run SET PROCESS/PRIVILEGES=ALL")
    parser.add_argument("--quiet", action="store_true", help="suppress status lines")
    sub = parser.add_subparsers(dest="action", required=True)

    sub.add_parser("probe", help="verify logon and show core VMS state")
    run_parser = sub.add_parser("run", help="run one DCL command")
    run_parser.add_argument("command")
    batch_parser = sub.add_parser("batch", help="run DCL commands from a file")
    batch_parser.add_argument("path")
    batch_parser.add_argument("--keep-going", action="store_true")
    sub.add_parser("shell", help="interactive DCL prompt")
    sub.add_parser("privileges", help="show the process privilege vector")

    args = parser.parse_args(argv)
    try:
        credentials = load_credentials(args.credentials) if args.credentials else load_credentials()
    except CredentialError as exc:
        parser.exit(2, f"credentials: {exc}\n")

    def log(level: str, message: str) -> None:
        if args.verbose:
            print(f"[{level}] {message}", file=sys.stderr, flush=True)

    session = VmsSession(
        credentials.host, credentials.port, credentials.username,
        credentials.password, verbose=args.verbose, log=log,
    )
    try:
        session.connect(timeout=args.timeout, privileges=not args.no_privileges)
        if args.action == "probe":
            for command in ("SHOW TIME", "SHOW DEFAULT", "SHOW PROCESS/PRIVILEGES"):
                _emit_result(session.command(command, timeout=args.timeout), not args.quiet)
        elif args.action == "run":
            _emit_result(session.command(args.command, timeout=args.timeout), not args.quiet)
        elif args.action == "batch":
            failed = []
            for command in _iter_file_lines(args.path):
                result = session.command(command, timeout=args.timeout)
                if result.output:
                    print(result.output, flush=True)
                if not args.quiet:
                    status = "?" if result.status is None else f"%X{result.status:08X}"
                    print(f"--- {status} severity={result.severity} "
                          f"{'OK' if result.success else 'FAIL'}", file=sys.stderr)
                if not result.success:
                    failed.append(command)
                    if not args.keep_going:
                        break
            if failed:
                print("failed: " + ", ".join(failed), file=sys.stderr)
                return 1
        elif args.action == "privileges":
            _emit_result(session.command("SHOW PROCESS/PRIVILEGES", timeout=args.timeout),
                         not args.quiet)
        elif args.action == "shell":
            print("DCL session. Type EXIT to leave.")
            while True:
                try:
                    line = input("VMS> ").strip()
                except (EOFError, KeyboardInterrupt):
                    break
                if not line:
                    continue
                if line.upper() in ("EXIT", "QUIT", "LOGOUT"):
                    break
                try:
                    result = session.command(line, timeout=args.timeout)
                except VmsError as exc:
                    print(f"error: {exc}", file=sys.stderr)
                    break
                if result.output:
                    print(result.output)
                if not result.success:
                    print(f"status={'?' if result.status is None else hex(result.status)}",
                          file=sys.stderr)
        return 0
    except VmsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3
    finally:
        session.disconnect()


if __name__ == "__main__":
    raise SystemExit(main())
