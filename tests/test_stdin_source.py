import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = '#strict\nfn main() {\n    println("hi stdin")\n}\n'


def run(*args, stdin=SRC.encode(), cwd=ROOT):
    return subprocess.run([sys.executable, str(ROOT / "katc.py"), *args],
                          cwd=cwd, input=stdin, capture_output=True,
                          timeout=60)


class StdinSourceTest(unittest.TestCase):
    # "-" as the source file reads Kat source from stdin (the usual
    # Unix convention; tools/AI generate code and pipe it to
    # `katc check - --json`). It used to fail E_IO "no such file: -".

    def test_check_and_json(self):
        r = run("check", "-")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(b"ok (strict): -", r.stdout)
        bad = '#strict\nfn main() {\n    val x: i64 = "s"\n}\n'
        r = run("check", "-", "--json", stdin=bad.encode())
        self.assertEqual(r.returncode, 1)
        diag = json.loads(r.stdout)["diagnostics"][0]
        self.assertEqual((diag["code"], diag["file"], diag["line"]),
                         ("E_TYPE", "-", 3))

    def test_run_and_test(self):
        r = run("run", "-")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(b"hi stdin", r.stdout)
        src = ('#strict\ntest "adds" {\n    assert(1 + 1 == 2)\n}\n'
               'fn main() {\n    println(0)\n}\n')
        r = run("test", "-", stdin=src.encode())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(b"1 test(s) passed", r.stdout)

    def test_fmt_prints_but_write_refused(self):
        r = run("fmt", "-")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.decode(), SRC)
        with tempfile.TemporaryDirectory() as td:
            r = run("fmt", "--write", "-", cwd=td)
            self.assertEqual(r.returncode, 1)
            self.assertIn(b"error[E_IO]", r.stderr)
            self.assertIn(b"cannot write back to stdin", r.stderr)
            self.assertFalse((pathlib.Path(td) / "-").exists())

    def test_build_needs_o_and_dash_output_refused(self):
        with tempfile.TemporaryDirectory() as td:
            r = run("build", "-", cwd=td)
            self.assertEqual(r.returncode, 1)
            self.assertIn(b"building from stdin needs -o", r.stderr)
            r = run("build", "-", "-o", "-", cwd=td)
            self.assertEqual(r.returncode, 1)
            self.assertIn(b"output path '-'", r.stderr)
            self.assertFalse((pathlib.Path(td) / "-").exists())
            out = str(pathlib.Path(td) / "prog")
            r = run("build", "-", "-o", out, cwd=td)
            self.assertEqual(r.returncode, 0, r.stderr)
            got = subprocess.run([out], capture_output=True,
                                 timeout=60)
            self.assertIn(b"hi stdin", got.stdout)

    def test_non_utf8_stdin_is_e_io_json(self):
        r = run("check", "-", "--json", stdin=b"\xff\xfe bad")
        self.assertEqual(r.returncode, 1)
        self.assertNotIn(b"Traceback", r.stderr)
        diag = json.loads(r.stdout)["diagnostics"][0]
        self.assertEqual(diag["code"], "E_IO")
        self.assertIn("not valid UTF-8: <stdin>", diag["message"])

    def test_imports_relative_to_cwd_and_dash_not_importable(self):
        with tempfile.TemporaryDirectory() as td:
            d = pathlib.Path(td)
            (d / "helper.kat").write_text(
                "#strict\nfn helper() -> i64 {\n    return 7\n}\n")
            src = ('#strict\nimport "helper.kat"\nfn main() {\n'
                   '    println(helper())\n}\n')
            r = run("run", "-", stdin=src.encode(), cwd=td)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn(b"7", r.stdout)
            src = ('#strict\nimport "-"\nfn main() {\n'
                   '    println(1)\n}\n')
            r = run("check", "-", stdin=src.encode(), cwd=td)
            self.assertEqual(r.returncode, 1)
            self.assertIn(b"error[E_IMPORT]", r.stderr)


if __name__ == "__main__":
    unittest.main()
