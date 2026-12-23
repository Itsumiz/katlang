import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
BOM = b"\xef\xbb\xbf"


def run(*args):
    return subprocess.run([sys.executable, str(ROOT / "katc.py"), *args],
                          cwd=ROOT, capture_output=True, text=True,
                          timeout=60)


class BomSourceTest(unittest.TestCase):
    # Regression: a UTF-8 BOM (Windows editors) hid the directive
    # and then failed as an invisible parse error at 1:1, on a
    # language that claims cross-OS. One leading BOM is encoding
    # metadata; a BOM anywhere else is named, not invisible.

    def write(self, td, name, data):
        p = pathlib.Path(td) / name
        p.write_bytes(data)
        return str(p)

    def test_bom_before_directive_runs(self):
        with tempfile.TemporaryDirectory() as td:
            p = self.write(td, "a.kat", BOM + b'#nonstrict\n'
                           b'fn main() { println("bom") }\n')
            r = run("run", p)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("bom", r.stdout)

    def test_bom_strict_directive_still_enforced(self):
        with tempfile.TemporaryDirectory() as td:
            p = self.write(td, "a.kat", BOM + b"#strict\n"
                           b"fn main() {\n"
                           b'    val s = "x"\n'
                           b"    val t = s\n"
                           b"    println(s)\n}\n")
            r = run("check", p)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("E_MOVE", r.stderr)

    def test_bom_no_directive_and_import(self):
        with tempfile.TemporaryDirectory() as td:
            self.write(td, "lib.kat", BOM + b"#nonstrict\n"
                       b"fn helper() -> i64 { return 42 }\n")
            p = self.write(td, "main.kat", BOM + b"#nonstrict\n"
                           b'import "lib.kat";\n'
                           b"fn main() { println(helper()) }\n")
            r = run("run", p)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("42", r.stdout)
            q = self.write(td, "plain.kat", BOM +
                           b'fn main() { println("plain") }\n')
            r = run("run", q)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("plain", r.stdout)

    def test_mid_file_and_double_bom_named(self):
        with tempfile.TemporaryDirectory() as td:
            for name, data in (
                    ("mid.kat", b"#nonstrict\nfn main() {}\n" + BOM),
                    ("dbl.kat", BOM + BOM + b"#nonstrict\nfn main() {}\n")):
                p = self.write(td, name, data)
                r = run("check", p)
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn("byte-order mark", r.stderr)
                self.assertNotIn("Traceback", r.stderr)

    def test_fmt_drops_bom(self):
        with tempfile.TemporaryDirectory() as td:
            p = self.write(td, "a.kat", BOM + b"#nonstrict\n"
                           b'fn main() { println("x") }\n')
            r = run("fmt", p)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertTrue(r.stdout.startswith("#nonstrict\n"))
            self.assertNotIn("\ufeff", r.stdout)


if __name__ == "__main__":
    unittest.main()
