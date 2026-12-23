import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
MAIN = ('#strict\nimport "lib.kat"\nfn main() {\n'
        '    println(helper())\n}\n')
LIB = '#strict\nfn helper() -> i64 {\n    return 7\n}\n'


def run(cwd, *args):
    return subprocess.run([sys.executable, str(ROOT / "katc.py"), *args],
                          cwd=cwd, capture_output=True, text=True,
                          timeout=60)


class OutputOverwriteTest(unittest.TestCase):
    # Regression: `build main.kat -o main.kat` (or --emit-c onto the
    # source/an import, or a default output name colliding with an
    # extensionless source) silently replaced the source with the
    # binary/C and exited 0. Building must never destroy its input.

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.d = pathlib.Path(self.td.name)
        (self.d / "main.kat").write_text(MAIN)
        (self.d / "lib.kat").write_text(LIB)

    def tearDown(self):
        self.td.cleanup()

    def assert_refused(self, r, *needles):
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("error[E_IO]", r.stderr)
        self.assertIn("refusing to overwrite", r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        for n in needles:
            self.assertIn(n, r.stderr)
        self.assertEqual((self.d / "main.kat").read_text(), MAIN)
        self.assertEqual((self.d / "lib.kat").read_text(), LIB)

    def test_dash_o_onto_root_source(self):
        self.assert_refused(run(self.d, "build", "main.kat",
                                "-o", "main.kat"), "main.kat")
        self.assert_refused(run(self.d, "build", "main.kat",
                                "-o", "./main.kat"))

    def test_emit_c_onto_import(self):
        self.assert_refused(run(self.d, "build", "main.kat",
                                "--emit-c", "lib.kat"), "lib.kat")
        self.assert_refused(run(self.d, "build", "main.kat",
                                "-o", "lib.kat"), "lib.kat")

    def test_symlink_and_hardlink_onto_source(self):
        try:
            os.symlink("main.kat", self.d / "link.kat")
            os.link(self.d / "main.kat", self.d / "hard.kat")
        except OSError as e:
            self.skipTest(f"links unsupported: {e}")
        self.assert_refused(run(self.d, "build", "main.kat",
                                "-o", "link.kat"))
        self.assert_refused(run(self.d, "build", "main.kat",
                                "--emit-c", "hard.kat"))

    def test_default_output_collides_with_extensionless_source(self):
        (self.d / "prog").write_text(MAIN)
        r = run(self.d, "build", "prog")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("refusing to overwrite", r.stderr)
        self.assertEqual((self.d / "prog").read_text(), MAIN)

    def test_emit_c_same_as_build_output(self):
        r = run(self.d, "build", "main.kat", "-o", "out",
                "--emit-c", "out")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("error[E_IO]", r.stderr)
        self.assertFalse((self.d / "out").exists())

    def test_unknown_target_writes_nothing(self):
        r = run(self.d, "build", "main.kat", "--target", "bogus",
                "--emit-c", "bogus.c")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("unknown target", r.stderr)
        self.assertFalse((self.d / "bogus.c").exists())

    def test_json_diagnostic_and_normal_build_still_work(self):
        r = run(self.d, "build", "--json", "main.kat",
                "-o", "main.kat")
        self.assertEqual(r.returncode, 1)
        diag = json.loads(r.stdout)["diagnostics"][0]
        self.assertEqual(diag["code"], "E_IO")
        self.assertTrue(diag["hint"])
        r = run(self.d, "build", "main.kat", "-o", "prog2",
                "--emit-c", "main.c")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = subprocess.run([str(self.d / "prog2")],
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(out.stdout.strip(), "7")


if __name__ == "__main__":
    unittest.main()
