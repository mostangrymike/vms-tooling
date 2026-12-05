"""Offline tests for the VMS Telnet driver. No network access."""
from __future__ import annotations

import unittest

import vms_telnet_driver as driver


class TelnetParsingTests(unittest.TestCase):
    def test_plain_payload_passes_through(self):
        payload, reply = driver.strip_telnet(b"Username: ")
        self.assertEqual(payload, b"Username: ")
        self.assertEqual(reply, b"")

    def test_do_ttype_is_accepted(self):
        payload, reply = driver.strip_telnet(bytes([driver.IAC, driver.DO, driver.TTYPE]))
        self.assertEqual(payload, b"")
        self.assertEqual(reply, bytes([driver.IAC, driver.WILL, driver.TTYPE]))

    def test_do_unknown_option_is_refused(self):
        _, reply = driver.strip_telnet(bytes([driver.IAC, driver.DO, driver.XDISPLOC]))
        self.assertEqual(reply, bytes([driver.IAC, driver.WONT, driver.XDISPLOC]))

    def test_ttype_send_answers_vt100(self):
        data = (bytes([driver.IAC, driver.SB, driver.TTYPE, 1])
                + bytes([driver.IAC, driver.SE]))
        _, reply = driver.strip_telnet(data)
        self.assertIn(b"VT100", reply)
        self.assertTrue(reply.startswith(bytes([driver.IAC, driver.SB, driver.TTYPE, 0])))

    def test_escaped_iac_survives(self):
        payload, _ = driver.strip_telnet(bytes([driver.IAC, driver.IAC]))
        self.assertEqual(payload, bytes([driver.IAC]))


class TextTests(unittest.TestCase):
    def test_visible_strips_keypad_mode_and_nul(self):
        text = driver.visible("SET TERMINAL/NOPAGE\n\x1b>\r\x00$ ")
        self.assertEqual(text, "SET TERMINAL/NOPAGE\n$ ")
        self.assertIsNotNone(driver.PROMPT_RE.search(text.rstrip()))

    def test_prompt_does_not_match_mid_output(self):
        text = "$ SHOW TIME\n   5-DEC-2026\n$ "
        self.assertIsNotNone(driver.PROMPT_RE.search(text.rstrip()))

    def test_status_parsing(self):
        status, severity = driver.parse_status("VMSRC=%X10000001 VMSSEV=1")
        self.assertEqual(status, 0x10000001)
        self.assertEqual(severity, 1)

    def test_status_parsing_absent(self):
        self.assertEqual(driver.parse_status("nothing here"), (None, None))

    def test_success_bit(self):
        self.assertTrue(driver.CommandResult("x", "", status=0x10000001).success)
        self.assertFalse(driver.CommandResult("x", "", status=0x00038060).success)
        self.assertFalse(driver.CommandResult("x", "", status=None).success)

    def test_command_echo_removed(self):
        raw = "SHOW TIME\r\n   5-DEC-2026\r\n$ "
        self.assertEqual(driver._strip_command_echo(raw, "SHOW TIME").strip(), "5-DEC-2026")


if __name__ == "__main__":
    unittest.main()
