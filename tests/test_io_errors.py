import json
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


class IoErrorsTest(unittest.TestCase):
    # Regression: a directory or non-UTF-8 source crashed check with a
    # raw Python traceback (also under --json, breaking AI/editor
    # consumers); a bad -o directory was misreported as
    # E_ICE_CODEGEN (a katc bug); a bad --emit-c path blamed the
    # source file. SPEC promises E_IO for read/write failures.

    def assert_io(self, r, *needles):
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("error[E_IO]", r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        for n in needles:
            self.assertIn(n, r.stderr)

    def test_directory_as_source(self):
        with tempfile.TemporaryDirectory() as td:
            self.assert_io(run("check", td), "is a directory")

    def test_non_utf8_source_and_json(self):
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td) / "bin.kat"
            p.write_bytes(b"\xff\xfe\x00bad")
            self.assert_io(run("check", str(p)), "not valid UTF-8")
            r = run("check", "--json", str(p))
            self.assertEqual(r.returncode, 1)
            self.assertNotIn("Traceback", r.stderr)
            diag = json.loads(r.stdout)["diagnostics"][0]
            self.assertEqual(diag["code"], "E_IO")
            self.assertIn("UTF-8", diag["message"])
            self.assertTrue(diag["hint"])

    def test_import_non_utf8_and_directory(self):
        with tempfile.TemporaryDirectory() as td:
            d = pathlib.Path(td)
            (d / "bin.kat").write_bytes(b"\xffbad")
            (d / "sub").mkdir()
            for target, needle in (("bin.kat", "not valid UTF-8"),
                                   ("sub", "is a directory")):
                main = d / "main.kat"
                main.write_text(
                    f'#strict\nimport "{target}"\n'
                    'fn main() {\n    println("x")\n}\n')
                r = run("check", str(main))
                self.assertEqual(r.returncode, 1, r.stderr)
                self.assertIn("error[E_IMPORT]", r.stderr)
                self.assertIn(needle, r.stderr)
                self.assertNotIn("Traceback", r.stderr)

    def test_build_output_parent_missing_not_ice(self):
        with tempfile.TemporaryDirectory() as td:
            out = str(pathlib.Path(td) / "nope" / "prog")
            r = run("build", HELLO, "-o", out)
            self.assert_io(r, "cannot write", "parent directory")
            self.assertNotIn("E_ICE_CODEGEN", r.stderr)

    def test_build_output_is_directory(self):
        with tempfile.TemporaryDirectory() as td:
            self.assert_io(run("build", HELLO, "-o", td),
                           "it is a directory")

    def test_emit_c_bad_path_names_output(self):
        with tempfile.TemporaryDirectory() as td:
            emit = str(pathlib.Path(td) / "nope" / "x.c")
            out = str(pathlib.Path(td) / "prog")
            r = run("build", HELLO, "--emit-c", emit, "-o", out)
            self.assert_io(r, f"cannot write {emit}")
            self.assertNotIn("no such file: examples/hello.kat",
                             r.stderr)

    def test_missing_source_still_e_io(self):
        self.assert_io(run("check", "/nonexistent-kat.kat"),
                       "no such file")


if __name__ == "__main__":
    unittest.main()
