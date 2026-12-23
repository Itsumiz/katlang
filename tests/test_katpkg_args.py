"""katpkg argument validation: stray/duplicate/missing-value options
are pointed errors, and add/remove validate every name before
mutating anything (remove used to delete kat_modules/<name> and
then fail on a later bad name, leaving kat.toml listing a package
whose files were gone)."""
import os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATPKG = os.path.join(ROOT, "katpkg.py")


def run(args, cwd):
    return subprocess.run([sys.executable, KATPKG] + args,
                          capture_output=True, text=True, timeout=60, cwd=cwd)


def scaffold(d, deps=("foo",)):
    with open(os.path.join(d, "kat.toml"), "w") as f:
        f.write('[package]\nname = "probe"\nversion = "0.1.0"\n\n'
                "[dependencies]\n")
        for name in deps:
            f.write(f'{name} = "0.1.0"\n')
            os.makedirs(os.path.join(d, "kat_modules", name))
            with open(os.path.join(d, "kat_modules", name,
                                   name + ".kat"), "w") as g:
                g.write("#strict\n")


class TestKatpkgArgs(unittest.TestCase):
    def test_remove_validates_before_deleting(self):
        with tempfile.TemporaryDirectory() as d:
            scaffold(d)
            r = run(["remove", "foo", "nosuch"], d)
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn("'nosuch' is not a dependency", r.stderr)
            self.assertNotIn("removed foo", r.stdout)
            self.assertTrue(os.path.exists(
                os.path.join(d, "kat_modules", "foo", "foo.kat")))
            with open(os.path.join(d, "kat.toml")) as f:
                self.assertIn("foo", f.read())

    def test_remove_duplicate_name(self):
        with tempfile.TemporaryDirectory() as d:
            scaffold(d)
            r = run(["remove", "foo", "foo"], d)
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn("given twice", r.stderr)
            self.assertTrue(os.path.isdir(
                os.path.join(d, "kat_modules", "foo")))

    def test_add_resolves_before_claiming(self):
        with tempfile.TemporaryDirectory() as d:
            scaffold(d, deps=())
            r = run(["add", "mathx", "nosuchpkg"], d)
            self.assertNotEqual(r.returncode, 0)
            self.assertNotIn("added mathx", r.stdout)
            with open(os.path.join(d, "kat.toml")) as f:
                self.assertNotIn("mathx", f.read())

    def test_stray_args_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            for args in (["init", "a", "b"], ["install", "mathx"],
                         ["list", "extra"], ["--help", "extra"],
                         ["--version", "extra"]):
                r = run(args, d)
                self.assertNotEqual(r.returncode, 0, args)
                self.assertNotIn("Traceback", r.stderr)
            self.assertFalse(os.path.exists(os.path.join(d, "kat.toml")))

    def test_registry_option_validation(self):
        with tempfile.TemporaryDirectory() as d:
            for args in (["--registry"], ["--registry=", "search"],
                         ["search", "--registry"],
                         ["--registry", "a", "--registry", "b", "search"]):
                r = run(args, d)
                self.assertEqual(r.returncode, 2, (args, r.stdout, r.stderr))
                self.assertIn("--registry", r.stderr)

    def test_unknown_command_named(self):
        with tempfile.TemporaryDirectory() as d:
            r = run(["boguscmd"], d)
            self.assertEqual(r.returncode, 2)
            self.assertIn("unknown command 'boguscmd'", r.stderr)

    def test_happy_paths_unchanged(self):
        with tempfile.TemporaryDirectory() as d:
            r = run(["init", "demo"], d)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = run(["search", "json"], d)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("json", r.stdout)
            r = run(["--version"], d)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("katpkg", r.stdout)


if __name__ == "__main__":
    unittest.main()
