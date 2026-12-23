#!/usr/bin/env python3
"""`kat new` must validate the package name like katpkg does: before
this, `kat new --help` created a directory named --help, a quote in
the name wrote a broken kat.toml, `../x` escaped the directory, extra
args were silently ignored, and an existing file / empty name crashed
with a raw Python traceback."""
import os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KAT = [sys.executable, os.path.join(ROOT, "kat")]

def kat_new(td, *args):
    return subprocess.run(KAT + ["new", *args], cwd=td,
                          capture_output=True, text=True)

class KatNew(unittest.TestCase):
    def test_valid_name_scaffolds_and_runs(self):
        with tempfile.TemporaryDirectory() as td:
            r = kat_new(td, "my-app_1")
            self.assertEqual(r.returncode, 0, r.stderr)
            toml = open(os.path.join(td, "my-app_1", "kat.toml")).read()
            self.assertIn('name = "my-app_1"', toml)
            r = subprocess.run(KAT + ["run", "my-app_1/main.kat"], cwd=td,
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("hello from Kat", r.stdout)

    def test_help_is_not_a_directory(self):
        with tempfile.TemporaryDirectory() as td:
            r = kat_new(td, "--help")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("usage: kat new", r.stdout)
            self.assertEqual(os.listdir(td), [])

    def test_invalid_names_rejected_nothing_created(self):
        for name in ('a"b', "../escape", "a/b", "", "9lives", "Upper",
                     "-x", "has space", ".hidden"):
            with tempfile.TemporaryDirectory() as td:
                r = kat_new(td, name)
                self.assertEqual(r.returncode, 2, (name, r.stdout, r.stderr))
                self.assertIn("invalid package name", r.stderr)
                self.assertNotIn("Traceback", r.stderr)
                self.assertEqual(os.listdir(td), [], name)

    def test_extra_and_missing_args_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            for args in ((), ("app", "extra")):
                r = kat_new(td, *args)
                self.assertEqual(r.returncode, 2, args)
                self.assertIn("usage: kat new", r.stderr)
            self.assertEqual(os.listdir(td), [])

    def test_existing_file_is_pointed_error_not_traceback(self):
        with tempfile.TemporaryDirectory() as td:
            open(os.path.join(td, "app"), "w").write("x")
            r = kat_new(td, "app")
            self.assertEqual(r.returncode, 2)
            self.assertIn("a file with that name exists", r.stderr)
            self.assertNotIn("Traceback", r.stderr)

    def test_top_level_help_rejects_stray_args(self):
        r = subprocess.run(KAT + ["--help", "extra"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        self.assertIn("takes no arguments", r.stderr)

if __name__ == "__main__":
    unittest.main()
