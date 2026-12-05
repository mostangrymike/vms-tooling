# vms-tooling

Guarded line-mode Telnet automation for OpenVMS x86_64. Standard library only.
No 3270, no screen scraping, no MCP server.

Verified against OpenVMS V9.2-3 at `192.168.1.72`.

## Components

| Path | Purpose |
| --- | --- |
| `vms_telnet_driver.py` | Persistent DCL session: logon, prompt detection, one command at a time, `$STATUS`/`$SEVERITY` capture, privilege elevation, CLI (`probe`, `run`, `batch`, `shell`, `privileges`). |
| `vms_ssh.py` | SSH command execution and SFTP-protocol file transfer over the system OpenSSH clients (`run`, `put`, `get`, `ls`, `rm`). Password comes from an `SSH_ASKPASS` helper. |
| `vms_askpass.py` | `SSH_ASKPASS` helper: prints the stored password for OpenSSH. Never logs or takes a value on the command line. |
| `vms_credentials.py` | Owner-only local credential store. Values are never printed or passed as arguments. |

Runtime uses the Python standard library. Python 3.9 or newer.

## Credentials

Credentials live outside the repository, owner-only, mode `0600`:

```
~/.config/openvms-vms/credentials.json
```

Create it with the helper (prompts, never echoes):

```
/usr/bin/python3 vms_credentials.py
```

Format:

```json
{"host": "192.168.1.72", "port": 23, "username": "MIKE", "password": "..."}
```

The driver refuses a file that is not a regular file, not owned by you, or not
mode `0600`.

## Usage

```
/usr/bin/python3 vms_telnet_driver.py probe
/usr/bin/python3 vms_telnet_driver.py run "SHOW TIME"
/usr/bin/python3 vms_telnet_driver.py batch commands.txt
/usr/bin/python3 vms_telnet_driver.py shell
```

`probe` logs on, runs `SHOW TIME`, `SHOW DEFAULT`, and `SHOW PROCESS/PRIVILEGES`.
Exit code is `1` when any command's VMS condition value is not success.

## SSH and file transfer

```
/usr/bin/python3 vms_ssh.py run "SHOW TIME"
/usr/bin/python3 vms_ssh.py put local.txt VMSTEST.TXT
/usr/bin/python3 vms_ssh.py get VMSTEST.TXT local.txt
/usr/bin/python3 vms_ssh.py ls "SYS$SYSDEVICE:[MIKE]"
/usr/bin/python3 vms_ssh.py rm "VMSTEST.TXT;*"
```

Uses `/usr/bin/ssh` and `/usr/bin/scp`. The password is supplied through
`vms_askpass.py` via `SSH_ASKPASS`, so no prompt appears and no password enters
an argument list.

Transfers use `scp`, which speaks the SFTP protocol. The `sftp` binary is not
used: `sftp -b` forces `BatchMode` and rejects password authentication.

Remote file specs are VMS filespecs. A download names no version, so the server
returns the highest version; `scp -O` fails on downloads with
`protocol error: filename does not match request`, so use the default SCP mode.
Each `ssh host "command"` writes `SSH$CMDRUN.LOG` in the default directory;
delete it with `vms_telnet_driver.py run "DELETE SSH$CMDRUN.LOG;*"`.

Batch files hold one DCL command per line. Blank lines and `#` comments are
ignored. `--keep-going` continues after a failure.

Every session runs:

```
SET TERMINAL/NOPAGE
SET PROCESS/PRIVILEGES=ALL
```

Pass `--no-privileges` to skip elevation. Elevation fails closed: the driver
refuses to continue if `SET PROCESS/PRIVILEGES=ALL` is rejected.

## Prompt and status contract

* A command is complete only when the DCL `$` prompt returns.
* Each command is followed by one status query:
  `WRITE SYS$OUTPUT "VMSRC=", $STATUS, " VMSSEV=", $SEVERITY`.
* Success means the low three bits of the condition value are `1`.
  Warnings (`severity 0`) and errors fail the command.
* Timeout means unknown state. Do not retry blindly; reconnect and inspect.

## Telnet details

The driver negotiates terminal type (`VT100`), window size, and suppress-go-ahead,
and answers VMS terminal DA1/DA2 queries during logon. It strips the NUL byte
VMS writes before its prompt.

## macOS Local Network permission

On macOS 26, a third-party binary spawned by an app without Local Network
permission gets `EHOSTUNREACH`. Apple-signed `/usr/bin/python3` works; a
MacPorts Python may not. If the driver reports "No route to host", run it from
Terminal.app or with `/usr/bin/python3`.

## Tests

```
/usr/bin/python3 -m unittest discover -s tests -t . -v
```

Tests are offline; they do not touch VMS.
