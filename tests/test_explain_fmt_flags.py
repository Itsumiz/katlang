import pathlib
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent


def run(*args):
    return subprocess.run([sys.executable, str(ROOT / "katc.py"), *args],
                          cwd=ROOT, capture_output=True, text=True,
                          timeout=60)


class ExplainFmtFlagsTest(unittest.TestCase):
    # Regression: `fmt --write --check` rewrote the file while
    # reporting "would reformat" -- --check must never modify.
    # `explain` also covered only 6 of the 31 error codes katc
    # emits (E_IO/E_TOOLCHAIN/... had no explanation), explain
    # with no code said "no explanation for ''", and fmt's
    # unknown-option message printed a Python list repr.

    def test_fmt_write_check_conflict_never_modifies(self):
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td) / "x.kat"
            src = '#nonstrict\nfn main( ){println( "hi" );}\n'
            p.write_text(src)
            r = run("fmt", str(p), "--write", "--check")
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("conflict", r.stderr)
            self.assertEqual(p.read_text(), src)

    def test_fmt_unknown_option_is_readable(self):
        r = run("fmt", "examples/hello.kat", "--bogus")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("unknown option --bogus", r.stderr)
        self.assertNotIn("['--bogus']", r.stderr)

    def test_every_emitted_code_has_explanation(self):
        src = (ROOT / "katc.py").read_text()
        emitted = set(re.findall(r'"([EW]_[A-Z_]+)"', src))
        # EXPLAIN keys are the only quoted codes defined as dict keys
        # at line start; collect them from the table itself.
        table = src[src.index("EXPLAIN = {"):src.index("\ndef _explain")]
        explained = set(re.findall(r'^    "([EW]_[A-Z_]+)":', table, re.M))
        self.assertEqual(emitted - explained, set())

    def test_explain_new_codes_and_case_insensitive(self):
        for code in ("E_IO", "e_toolchain", "E_NAME", "E_PARSE"):
            r = run("explain", code)
            self.assertEqual(r.returncode, 0, code + r.stderr)
            self.assertIn(code.upper() + ":", r.stdout)

    def test_explain_no_code_is_usage(self):
        r = run("explain")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("usage: katc explain", r.stderr)
        self.assertNotIn("no explanation for ''", r.stderr)

    def test_explain_move_example_braces(self):
        r = run("explain", "E_MOVE")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("{{", r.stdout)


if __name__ == "__main__":
    unittest.main()
