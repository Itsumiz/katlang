"""katbind CLI args: missing option values used to crash with a raw
IndexError traceback, --help was read as a spec filename, stray args
and unknown flags were silently ignored, and a duplicate -o/--out
silently took the last value. All are pointed usage errors (exit 2)
now, validated before anything is generated or built."""
import os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATBIND = os.path.join(ROOT, "katbind.py")
SPEC = os.path.join(ROOT, "examples", "cpp", "stdcxx.purr")


def run(args, cwd):
    return subprocess.run([sys.executable, KATBIND] + args,
                          capture_output=True, text=True, timeout=60,
                          cwd=cwd)


class TestKatbindArgs(unittest.TestCase):
    def assert_usage(self, args, needle):
        with tempfile.TemporaryDirectory() as d:
            r = run(args, d)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn(needle, r.stderr)
            self.assertNotIn("Traceback", r.stderr)
            self.assertEqual(os.listdir(d), [])  # nothing generated

    def test_missing_option_values_no_traceback(self):
        self.assert_usage(["gen", "a.purr", "--out"],
                          "option --out needs a value")
        self.assert_usage(["build", "a.purr", "b.kat", "-o"],
                          "option -o needs a value")
        self.assert_usage(["build", "a.purr", "b.kat", "--link"],
                          "option --link needs a value")
        self.assert_usage(["gen", "a.purr", "--out="],
                          "option --out needs a value")

    def test_help_and_version(self):
        with tempfile.TemporaryDirectory() as d:
            for args in (["gen", "--help"], ["build", "-h"],
                         ["--help"], ["--version"]):
                r = run(args, d)
                self.assertEqual(r.returncode, 0, args)
                self.assertEqual(os.listdir(d), [])
        self.assert_usage(["--help", "extra"], "takes no arguments")
        self.assert_usage(["--version", "extra"], "takes no arguments")

    def test_unknown_and_stray_args_named(self):
        self.assert_usage(["bogus"], "unknown command 'bogus'")
        self.assert_usage(["gen", "a.purr", "b.purr"],
                          "exactly one <spec.purr>")
        self.assert_usage(["gen"], "exactly one <spec.purr>")
        self.assert_usage(["build", "only.purr"],
                          "needs <spec.purr> and <main.kat>")
        self.assert_usage(["build", "a.purr", "b.kat", "extra"],
                          "needs <spec.purr> and <main.kat>")
        self.assert_usage(["gen", "a.purr", "--bogus", "x"],
                          "unknown option '--bogus'")
        self.assert_usage(["build", "a.purr", "b.kat", "--bogus"],
                          "unknown option '--bogus'")

    def test_duplicate_single_value_options(self):
        self.assert_usage(["gen", "a.purr", "--out", "x", "--out=y"],
                          "option --out given twice ('x', then 'y')")
        self.assert_usage(["build", "a.purr", "b.kat", "-o", "x", "-oy"],
                          "option -o given twice ('x', then 'y')")

    def test_valid_gen_still_works_all_forms(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "gen")
            r = run(["gen", SPEC, f"--out={out}"], d)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertTrue(os.listdir(out))
            # -- before a flag-like spec name reaches the file check,
            # not the option parser.
            r = run(["gen", "--", "-x.purr"], d)
            self.assertEqual(r.returncode, 1)
            self.assertIn("-x.purr", r.stderr)
            self.assertNotIn("unknown option", r.stderr)


if __name__ == "__main__":
    unittest.main()
