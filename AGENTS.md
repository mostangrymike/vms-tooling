# Local OpenVMS automation

- Use the repository Python 3.9+ interpreter. `/usr/bin/python3` on macOS is
  Apple-signed and keeps the Local Network permission; MacPorts Python may not.
- Credentials live in `~/.config/openvms-vms/credentials.json`, owner-only mode
  `0600`, outside the repository. Never print values, never put them in
  arguments, never commit them.
- One command in flight. A command is complete only when the DCL `$` prompt
  returns. Never infer success from a screen change.
- Capture `$STATUS` and `$SEVERITY` for every command. Success is condition
  value low three bits `1`; warnings fail.
- A timeout means unknown state. Reconnect and inspect; do not retry
  automatically.
- Sessions use `SET TERMINAL/NOPAGE` and `SET PROCESS/PRIVILEGES=ALL`. Elevation
  is required for privileged work and fails closed.
- Line-mode Telnet only. No 3270, no screen scraping, no binary file transfer
  through this driver.
- Run offline tests before any live test:
  `/usr/bin/python3 -m unittest discover -s tests -t .`
- SSH and transfers use `vms_ssh.py` with the `SSH_ASKPASS` helper. Never pass
  the password on a command line or enable `sftp -b` expecting a prompt: it
  forces `BatchMode`.
- Do not claim live validation unless it ran against the target.
