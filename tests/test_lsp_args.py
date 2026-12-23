#!/usr/bin/env python3
"""kat_lsp startup args/env: no tracebacks, no silently-dead server.

--katc with no value used to crash with a raw IndexError, --help and
--version exited 2, a nonexistent --katc path was accepted and then
diagnostics silently never arrived, and KAT_LSP_DEBUG=0 turned debug
logging ON (any non-empty string was truthy)."""
import json
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LSP = os.path.join(ROOT, "kat_lsp.py")
KATC = os.path.join(ROOT, "katc.py")


def run(args, env=None, stdin=b""):
    e = dict(os.environ)
    e.pop("KAT_LSP_DEBUG", None)
    e.pop("KAT_LSP_KATC", None)
    e.update(env or {})
    return subprocess.run([sys.executable, LSP] + args, input=stdin,
                          capture_output=True, env=e, timeout=10)


class LspArgs(unittest.TestCase):
    def test_help_and_version(self):
        for flag in ("--help", "-h"):
            r = run([flag])
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn(b"--katc", r.stdout)
        r = run(["--version"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(b"kat_lsp", r.stdout)
        for args in (["--help", "extra"], ["--version", "extra"]):
            r = run(args)
            self.assertEqual(r.returncode, 2)
            self.assertIn(b"takes no other arguments", r.stderr)

    def test_katc_missing_or_empty_value(self):
        for args in (["--katc"], ["--katc="], ["--stdio", "--katc"]):
            r = run(args)
            self.assertEqual(r.returncode, 2, args)
            self.assertIn(b"--katc needs", r.stderr)
            self.assertNotIn(b"Traceback", r.stderr)

    def test_unknown_and_duplicate(self):
        r = run(["--bogus"])
        self.assertEqual(r.returncode, 2)
        self.assertIn(b"unknown argument '--bogus'", r.stderr)
        r = run(["--katc", KATC, "--katc=" + KATC])
        self.assertEqual(r.returncode, 2)
        self.assertIn(b"given twice", r.stderr)

    def test_missing_katc_fails_at_startup(self):
        r = run(["--katc", "/nope/katc.py"])
        self.assertEqual(r.returncode, 2)
        self.assertIn(b"katc.py not found: /nope/katc.py (from --katc)",
                      r.stderr)
        r = run([], env={"KAT_LSP_KATC": "/nope.py"})
        self.assertEqual(r.returncode, 2)
        self.assertIn(b"(from KAT_LSP_KATC)", r.stderr)
        # The = form with a real path serves (EOF on stdin ends it).
        r = run(["--stdio", "--katc=" + KATC])
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_debug_env_spellings(self):
        r = run(["--stdio"], env={"KAT_LSP_DEBUG": "maybe"})
        self.assertEqual(r.returncode, 2)
        self.assertIn(b"KAT_LSP_DEBUG='maybe'", r.stderr)
        msg = json.dumps({"jsonrpc": "2.0", "id": 1,
                          "method": "initialize", "params": {}}).encode()
        framed = b"Content-Length: %d\r\n\r\n" % len(msg) + msg
        for value, expect_log in (("0", False), ("false", False),
                                  ("1", True), ("yes", True)):
            r = run(["--stdio"], env={"KAT_LSP_DEBUG": value},
                    stdin=framed)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(b"[kat_lsp]" in r.stderr, expect_log,
                             (value, r.stderr))


if __name__ == "__main__":
    unittest.main(verbosity=2)
