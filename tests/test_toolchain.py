import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
HELLO = "examples/hello.kat"


def run(*args, env=None):
    return subprocess.run([sys.executable, str(ROOT / "katc.py"), *args],
                          cwd=ROOT, capture_output=True, text=True,
                          timeout=60, env={**os.environ, **(env or {})})


class ToolchainTest(unittest.TestCase):
    # Regression: KAT_CC pointing at a nonexistent compiler was
    # silently ignored and katc built with whatever clang/gcc it
    # found -- the user explicitly chose a compiler and got a
    # different one with no word. KAT_CC with args ("ccache clang")
    # likewise never resolved. An explicit KAT_CC must be honored
    # exactly or fail pointedly as E_TOOLCHAIN.

    def test_bad_kat_cc_is_pointed_error_not_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            out = str(pathlib.Path(td) / "prog")
            r = run("build", HELLO, "-o", out,
                    env={"KAT_CC": "/nonexistent/cc"})
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("error[E_TOOLCHAIN]", r.stderr)
            self.assertIn("/nonexistent/cc", r.stderr)
            self.assertIn("hint:", r.stderr)
            self.assertNotIn("Traceback", r.stderr)
            self.assertFalse(pathlib.Path(out).exists())

    def test_bad_kat_cc_json(self):
        with tempfile.TemporaryDirectory() as td:
            out = str(pathlib.Path(td) / "prog")
            r = run("build", HELLO, "-o", out, "--json",
                    env={"KAT_CC": "nosuchcompilerxyz"})
            self.assertEqual(r.returncode, 1)
            diag = json.loads(r.stdout)["diagnostics"][0]
            self.assertEqual(diag["code"], "E_TOOLCHAIN")
            self.assertTrue(diag["hint"])

    def test_bad_kat_cc_unbalanced_quote(self):
        with tempfile.TemporaryDirectory() as td:
            out = str(pathlib.Path(td) / "prog")
            r = run("build", HELLO, "-o", out,
                    env={"KAT_CC": 'clang "'})
            self.assertEqual(r.returncode, 1, r.stderr)
            self.assertIn("error[E_TOOLCHAIN]", r.stderr)
            self.assertNotIn("Traceback", r.stderr)

    def test_kat_cc_with_args_builds_and_runs(self):
        cc = shutil.which("gcc") or shutil.which("clang") \
            or shutil.which("cc")
        if not cc:
            self.skipTest("no C compiler on this machine")
        with tempfile.TemporaryDirectory() as td:
            out = str(pathlib.Path(td) / "prog")
            r = run("build", HELLO, "-o", out,
                    env={"KAT_CC": f"{cc} -m64"})
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            got = subprocess.run([out], capture_output=True,
                                 text=True, timeout=30)
            self.assertEqual(got.returncode, 0, got.stderr)
            self.assertTrue(got.stdout.strip())

    def test_target_c_needs_no_compiler(self):
        with tempfile.TemporaryDirectory() as td:
            out = str(pathlib.Path(td) / "hello.c")
            r = run("build", HELLO, "--target", "c", "-o", out,
                    env={"KAT_CC": "/nonexistent/cc"})
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("main", pathlib.Path(out).read_text())


if __name__ == "__main__":
    unittest.main()
