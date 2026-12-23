import pathlib
import subprocess
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent


def repl(stdin):
    return subprocess.run(
        [sys.executable, str(ROOT / "katc.py"), "repl"],
        cwd=ROOT, input=stdin, capture_output=True, text=True,
        timeout=60)


class ReplTest(unittest.TestCase):
    # Regression: continuation was decided by raw brace counting, so
    # a "{" in a string/comment swallowed every following line
    # (including :q); diagnostics pointed into a temp repl.kat at
    # generated-session line numbers; :bogus/:help fell through to a
    # baffling E_PARSE on ':'; a panicking entry was silently dropped
    # and a hung entry crashed the REPL with a TimeoutExpired
    # traceback, losing the session.

    def test_brace_in_comment_does_not_swallow_input(self):
        r = repl("val x = 1 // {\nx + 1\n/* { */ 40 + 2\n:q\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("\n2\n", r.stdout.replace("kat> ", "\n"))
        self.assertIn("42", r.stdout)
        self.assertNotIn("...", r.stdout)

    def test_multiline_decl_still_continues(self):
        r = repl("fn add(a: i64, b: i64) -> i64 {\n"
                 "    return a + b\n}\nadd(2, 3)\n:q\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("...", r.stdout)
        self.assertIn("5", r.stdout)

    def test_error_points_at_typed_line_not_temp_file(self):
        r = repl("1 + 1\nnosuchname\n:q\n")
        self.assertEqual(r.returncode, 0)
        self.assertIn("--> <repl>:1:1", r.stderr)
        self.assertNotIn("repl.kat", r.stderr)
        self.assertNotIn("/tmp/", r.stderr)

    def test_unknown_command_and_help(self):
        r = repl(":bogus\n:help\n:q\n")
        self.assertEqual(r.returncode, 0)
        self.assertIn("unknown REPL command ':bogus'", r.stderr)
        self.assertIn("commands:", r.stdout)
        self.assertNotIn("E_PARSE", r.stderr)

    def test_panicking_entry_reported_not_kept_session_alive(self):
        r = repl('1 / 0\nprintln("alive")\n:q\n')
        self.assertEqual(r.returncode, 0)
        self.assertIn("not kept in the session", r.stderr)
        self.assertIn("alive", r.stdout)
        self.assertNotIn("Traceback", r.stderr)

    def test_hung_entry_times_out_without_traceback(self):
        # Patch the 30s wait down by stubbing subprocess.run to raise
        # the same TimeoutExpired the real wait raises.
        code = (
            "import builtins, subprocess, sys\n"
            "sys.path.insert(0, %r)\n"
            "import katc\n"
            "lines = iter(['while true { }', ':q'])\n"
            "builtins.input = lambda prompt='': next(lines)\n"
            "real_run = subprocess.run\n"
            "def boom(*a, **k):\n"
            "    if k.get('timeout') == 30:  # the entry run, not clang\n"
            "        raise subprocess.TimeoutExpired(a[0], 30)\n"
            "    return real_run(*a, **k)\n"
            "katc.subprocess.run = boom\n"
            "sys.exit(katc._repl())\n" % str(ROOT))
        r = subprocess.run([sys.executable, "-c", code], cwd=ROOT,
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("timed out", r.stderr)
        self.assertNotIn("Traceback", r.stderr)


if __name__ == "__main__":
    unittest.main()
