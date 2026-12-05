"""Offline tests for the SSH/SFTP transport. No network access."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import vms_credentials as creds
import vms_ssh

ROOT = Path(__file__).resolve().parents[1]


def sample_credentials():
    return creds.validate("192.168.1.72", 23, "mike", "secret1")


class ArgumentTests(unittest.TestCase):
    def test_ssh_argv_uses_account_and_command(self):
        argv = vms_ssh.ssh_argv(sample_credentials(), "SHOW TIME")
        self.assertEqual(argv[0], "/usr/bin/ssh")
        self.assertIn("mike@192.168.1.72", argv)
        self.assertEqual(argv[-1], "SHOW TIME")

    def test_ssh_argv_never_contains_password(self):
        argv = vms_ssh.ssh_argv(sample_credentials(), "SHOW TIME")
        self.assertNotIn("secret1", " ".join(argv))

    def test_non_default_port_is_passed_as_option(self):
        argv = vms_ssh.ssh_argv(sample_credentials(), "SHOW TIME", port=2222)
        self.assertEqual(argv[argv.index("-p") + 1], "2222")
        self.assertNotIn(":2222", argv[-2])

    def test_scp_argv_uses_port_option_not_host_suffix(self):
        argv = vms_ssh.scp_argv(sample_credentials(), "local.txt",
                                "mike@192.168.1.72:REMOTE.TXT", port=2222)
        self.assertEqual(argv[0], "/usr/bin/scp")
        self.assertEqual(argv[argv.index("-P") + 1], "2222")
        self.assertEqual(argv[-1], "mike@192.168.1.72:REMOTE.TXT")


class AskpassTests(unittest.TestCase):
    def test_askpass_prints_password_from_environment_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "credentials.json"
            path.write_text(json.dumps({
                "host": "192.168.1.72", "port": 23,
                "username": "MIKE", "password": "secret1",
            }), encoding="utf-8")
            os.chmod(path, 0o600)
            env = os.environ.copy()
            env["VMS_CREDENTIALS"] = str(path)
            completed = subprocess.run(
                [sys.executable, str(ROOT / "vms_askpass.py")],
                capture_output=True, text=True, env=env, timeout=30,
            )
            self.assertEqual(completed.returncode, 0)
            self.assertEqual(completed.stdout.strip(), "secret1")
            self.assertEqual(completed.stderr, "")

    def test_askpass_fails_closed_on_missing_file(self):
        env = os.environ.copy()
        env["VMS_CREDENTIALS"] = "/nonexistent/credentials.json"
        completed = subprocess.run(
            [sys.executable, str(ROOT / "vms_askpass.py")],
            capture_output=True, text=True, env=env, timeout=30,
        )
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(completed.stdout, "")


if __name__ == "__main__":
    unittest.main()
