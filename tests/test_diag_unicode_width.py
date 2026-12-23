import pathlib
import subprocess
import sys
import tempfile
import unicodedata
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent


def run(*args):
    return subprocess.run([sys.executable, str(ROOT / "katc.py"), *args],
                          cwd=ROOT, capture_output=True, text=True,
                          timeout=60)


def disp(s):
    return sum(0 if unicodedata.combining(c) or ord(c) in (0x200D, 0xFE0F)
               else 2 if unicodedata.east_asian_width(c) in ("W", "F")
               else 1 for c in s)


class DiagUnicodeWidthTest(unittest.TestCase):
    # Regression: format_human placed the caret by character count,
    # so wide chars (emoji/CJK, 2 terminal cells) before the span
    # shifted the caret left of the offending text, combining marks
    # (0 cells) shifted it right, and the long-line window budgeted
    # chars so 120 emoji still printed 240 cells wide.

    def check_src(self, src):
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td) / "x.kat"
            p.write_text(src, encoding="utf-8")
            return run("check", str(p))

    def shown_and_caret(self, r):
        lines = r.stderr.splitlines()
        shown = next(l for l in lines if " | " in l and "^" not in l)
        caret = next(l for l in lines if "^" in l)
        return shown, caret

    def test_wide_chars_before_span(self):
        r = self.check_src(
            'fn main() {\n    val s: str = "🎀🎀" + 42\n}\n')
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        shown, caret = self.shown_and_caret(r)
        self.assertEqual(caret.index("^"), disp(shown[:shown.index("+")]))

    def test_combining_marks_before_span(self):
        r = self.check_src(
            'fn main() {\n    val s: str = "e\u0301\u0e01\u0e34" + 42\n}\n')
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        shown, caret = self.shown_and_caret(r)
        self.assertEqual(caret.index("^"), disp(shown[:shown.index("+")]))

    def test_tab_after_wide_char(self):
        r = self.check_src(
            'fn main() {\n    val s: str = "🎀"\t+ 42\n}\n')
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        shown, caret = self.shown_and_caret(r)
        self.assertNotIn("\t", shown)
        self.assertEqual(caret.index("^"), disp(shown[:shown.index("+")]))

    def test_long_wide_line_windowed_by_cells(self):
        src = 'fn main() { val s: str = "' + "🎀" * 200 + '" + nope; }\n'
        r = self.check_src(src)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        shown, caret = self.shown_and_caret(r)
        self.assertIn("...", shown)
        self.assertIn("nope", shown)
        self.assertLessEqual(disp(shown), 150)
        self.assertEqual(caret.index("^"), disp(shown[:shown.index("nope")]))
        self.assertEqual(caret.count("^"), 4)

    def test_ascii_unchanged(self):
        r = self.check_src("fn main() {\n\tval x = nope;\n}\n")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        shown, caret = self.shown_and_caret(r)
        self.assertEqual(caret.index("^"), shown.index("nope"))
        self.assertEqual(caret.count("^"), 4)


if __name__ == "__main__":
    unittest.main()
