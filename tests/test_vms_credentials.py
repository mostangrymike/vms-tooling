"""Offline tests for credential validation and storage."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest

import vms_credentials as creds


class ValidationTests(unittest.TestCase):
    def test_accepts_valid_values_and_uppercases_user(self):
        result = creds.validate("192.168.1.72", 23, "mike", "secret1")
        self.assertEqual(result.username, "MIKE")
        self.assertEqual(result.port, 23)

    def test_rejects_bad_port(self):
        with self.assertRaises(creds.CredentialError):
            creds.validate("host", 70000, "MIKE", "secret1")

    def test_rejects_control_characters_in_password(self):
        with self.assertRaises(creds.CredentialError):
            creds.validate("host", 23, "MIKE", "bad\npass")

    def test_rejects_empty_username(self):
        with self.assertRaises(creds.CredentialError):
            creds.validate("host", 23, "", "secret1")


class FileTests(unittest.TestCase):
    def test_loads_owner_only_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "credentials.json"
            path.write_text(json.dumps({
                "host": "192.168.1.72", "port": 23,
                "username": "MIKE", "password": "secret1",
            }), encoding="utf-8")
            os.chmod(path, 0o600)
            result = creds.load_credentials(str(path))
            self.assertEqual(result.host, "192.168.1.72")
            self.assertEqual(result.username, "MIKE")

    def test_rejects_world_readable_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "credentials.json"
            path.write_text(json.dumps({
                "host": "host", "port": 23,
                "username": "MIKE", "password": "secret1",
            }), encoding="utf-8")
            os.chmod(path, 0o644)
            with self.assertRaises(creds.CredentialError):
                creds.load_credentials(str(path))

    def test_rejects_unknown_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "credentials.json"
            path.write_text(json.dumps({
                "host": "host", "port": 23, "username": "MIKE",
                "password": "secret1", "extra": "nope",
            }), encoding="utf-8")
            os.chmod(path, 0o600)
            with self.assertRaises(creds.CredentialError):
                creds.load_credentials(str(path))


if __name__ == "__main__":
    unittest.main()
