import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
HELLO = "examples/hello.kat"


def run(*args):
    return subprocess.run([sys.executable, str(ROOT / "katc.py"), *args],
                          cwd=ROOT, capture_output=True, text=True,
                          timeout=60)


class DuplicateOptionsTest(unittest.TestCase):
    # Regression: single-value options given twice silently took the
    # last value, so a script/AI appending -o/--target/--emit-c/
    # --filter built or filtered the wrong thing with no sign.
    # --link is repeatable by design and booleans stay idempotent.

    def test_duplicate_output_rejected_all_forms(self):
        with tempfile.TemporaryDirectory() as td:
            a, b = f"{td}/a", f"{td}/b"
            for args in (("build", HELLO, "-o", a, "-o", b),
                         ("build", HELLO, f"-o{a}", "-o", b),
                         ("build", HELLO, "-o", a, f"-o={b}"),
                         ("build", HELLO, "-o", a, "-o", a)):
                r = run(*args)
                self.assertEqual(r.returncode, 2, args)
                self.assertIn("option -o given twice", r.stderr)
                self.assertIn("pick one", r.stderr)
                self.assertFalse(pathlib.Path(b).exists(), args)

    def test_duplicate_target_and_emit_c_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            out = f"{td}/prog"
            r = run("build", HELLO, "--target", "native",
                    "--target=wasm", "-o", out)
            self.assertEqual(r.returncode, 2)
            self.assertIn("option --target given twice "
                          "('native', then 'wasm')", r.stderr)
            r = run("build", HELLO, "--emit-c", f"{td}/a.c",
                    "--emit-c", f"{td}/b.c", "-o", out)
            self.assertEqual(r.returncode, 2)
            self.assertIn("option --emit-c given twice", r.stderr)
            self.assertFalse(pathlib.Path(out).exists())

    def test_duplicate_filter_rejected(self):
        for args in (("test", HELLO, "--filter", "a", "--filter", "b"),
                     ("test", HELLO, "--filter=a", "--filter", "b")):
            r = run(*args)
            self.assertEqual(r.returncode, 2, args)
            self.assertIn("option --filter given twice "
                          "('a', then 'b')", r.stderr)

    def test_repeatable_and_boolean_options_still_work(self):
        with tempfile.TemporaryDirectory() as td:
            r = run("build", HELLO, "--link", "m", "--link=m",
                    "--json", "--json", "-o", f"{td}/prog")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(pathlib.Path(f"{td}/prog").exists())
        r = run("check", HELLO, "--json", "--json",
                "--deny-warnings", "--deny-warnings")
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
