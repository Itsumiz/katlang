import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent


def run(*args):
    return subprocess.run([sys.executable, str(ROOT / "katc.py"), *args],
                          cwd=ROOT, capture_output=True, text=True,
                          timeout=60)


class DiagLongLinesTest(unittest.TestCase):
    # Regression: format_human printed the whole source line, so an
    # error on a multi-KB line flooded the terminal (and an AI
    # reader's context) and buried the caret; control chars (NUL)
    # rendered invisibly in the line and in expected/got.

    def check_src(self, src, *extra):
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td) / "x.kat"
            if isinstance(src, bytes):
                p.write_bytes(src)
            else:
                p.write_text(src)
            return run("check", str(p), *extra)

    def test_long_line_windowed_caret_aligned(self):
        src = ("fn main() { val x = 1 + " + "+".join(["1"] * 3000)
               + " + nope; }\n")
        r = self.check_src(src)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        lines = r.stderr.splitlines()
        shown = next(l for l in lines if " | " in l and "^" not in l)
        caret = next(l for l in lines if "^" in l)
        self.assertLess(len(shown), 200)
        self.assertIn("...", shown)
        self.assertIn("nope", shown)
        # caret sits exactly under "nope" in the windowed line
        self.assertEqual(caret.index("^"), shown.index("nope"))
        self.assertEqual(caret.count("^"), 4)

    def test_long_line_error_at_start(self):
        src = "fn main() { val x = " + "-" * 5000 + "1; }\n"
        r = self.check_src(src)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        for line in r.stderr.splitlines():
            self.assertLess(len(line), 200, line)
        self.assertIn("^^", r.stderr)

    def test_short_line_unchanged(self):
        r = self.check_src("fn main() {\n\tval x = nope;\n}\n")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("    val x = nope;", r.stderr)
        self.assertNotIn("...", r.stderr)

    def test_nul_visible_not_raw(self):
        r = self.check_src(b'fn main() { println("hi"); }\x00\n')
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertNotIn("\x00", r.stderr)
        self.assertIn("␀", r.stderr)
        self.assertIn("got:      \\x00", r.stderr)

    def test_json_source_line_stays_exact(self):
        src = ("fn main() { val x = 1 + " + "+".join(["1"] * 3000)
               + " + nope; }\n")
        r = self.check_src(src, "--json")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        diag = json.loads(r.stdout)["diagnostics"][0]
        self.assertEqual(diag["source_line"], src.rstrip("\n"))


if __name__ == "__main__":
    unittest.main()
