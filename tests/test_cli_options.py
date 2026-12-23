import pathlib
import subprocess
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
HELLO = "examples/hello.kat"


def run(*args, prog="katc.py"):
    return subprocess.run([sys.executable, str(ROOT / prog), *args],
                          cwd=ROOT, capture_output=True, text=True,
                          timeout=60)


class CliOptionsTest(unittest.TestCase):
    # Regression: check/run silently ignored unknown options (incl. the
    # advertised-but-unimplemented --fix), `test --filter` with no value
    # and `build -o` with no value crashed with a raw Python traceback,
    # and `kat --version` was an unknown command.

    def test_check_rejects_unknown_option(self):
        r = run("check", HELLO, "--bogus-flag")
        self.assertEqual(r.returncode, 2)
        self.assertIn("unknown option --bogus-flag", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_check_rejects_unimplemented_fix(self):
        r = run("check", HELLO, "--fix")
        self.assertEqual(r.returncode, 2)
        self.assertIn("unknown option --fix", r.stderr)

    def test_check_rejects_extra_positional(self):
        r = run("check", HELLO, "extra.kat")
        self.assertEqual(r.returncode, 2)
        self.assertIn("unexpected argument extra.kat", r.stderr)

    def test_check_still_accepts_documented_flags(self):
        for args in (("check", HELLO), ("check", "--json", HELLO),
                     ("check", HELLO, "--json", "--deny-warnings")):
            self.assertEqual(run(*args).returncode, 0, args)

    def test_run_rejects_unknown_option_but_keeps_prog_args(self):
        r = run("run", HELLO, "--bogus")
        self.assertEqual(r.returncode, 2)
        self.assertIn("unknown option --bogus", r.stderr)
        r = run("run", HELLO, "--", "--bogus")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("hello Kaity", r.stdout)

    def test_run_link_needs_value(self):
        r = run("run", HELLO, "--link")
        self.assertEqual(r.returncode, 2)
        self.assertIn("option --link needs a value", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_test_filter_needs_value_no_traceback(self):
        r = run("test", HELLO, "--filter")
        self.assertEqual(r.returncode, 2)
        self.assertIn("option --filter needs a value", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_test_rejects_unknown_option(self):
        r = run("test", HELLO, "--bogus")
        self.assertEqual(r.returncode, 2)
        self.assertIn("unknown option --bogus", r.stderr)

    def test_build_value_flag_needs_value_no_traceback(self):
        for flag in ("-o", "--target", "--emit-c", "--link"):
            r = run("build", HELLO, flag)
            self.assertEqual(r.returncode, 2, flag)
            self.assertIn(f"option {flag} needs a value", r.stderr)
            self.assertNotIn("Traceback", r.stderr)

    def test_explain_and_targets_reject_stray_args(self):
        self.assertEqual(run("explain", "E_TYPE", "extra").returncode, 2)
        self.assertEqual(run("targets", "extra").returncode, 2)
        self.assertEqual(run("explain", "E_TYPE").returncode, 0)
        self.assertEqual(run("targets").returncode, 0)

    def test_equals_and_attached_value_options(self):
        # --link=/--filter= worked but --target=/--emit-c=/-o<out>
        # were "unknown option"; empty =values slipped through too.
        import tempfile, os
        with tempfile.TemporaryDirectory() as td:
            out = os.path.join(td, "out.c")
            r = run("build", HELLO, "--target=c", f"-o{out}")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(os.path.exists(out))
            r = run("build", "--target=c", HELLO, f"-o={out}")
            self.assertEqual(r.returncode, 0, r.stderr)
            emit = os.path.join(td, "x.c")
            r = run("build", HELLO, "--target=c", f"--emit-c={emit}",
                    "-o", out)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(os.path.exists(emit))
        for args, msg in (
                (("build", HELLO, "--target="),
                 "option --target needs a value"),
                (("build", HELLO, "--emit-c="),
                 "option --emit-c needs a value"),
                (("build", HELLO, "--link="),
                 "option --link needs a value"),
                (("build", HELLO, "-o="), "option -o needs a value"),
                (("test", HELLO, "--filter="),
                 "option --filter needs a value"),
                (("run", HELLO, "--link="),
                 "option --link needs a value")):
            r = run(*args)
            self.assertEqual(r.returncode, 2, args)
            self.assertIn(msg, r.stderr)

    def test_boolean_flag_takes_no_value(self):
        for args in (("check", HELLO, "--json=true"),
                     ("build", HELLO, "--static=yes"),
                     ("fmt", HELLO, "--check=true")):
            r = run(*args)
            self.assertEqual(r.returncode, 2, args)
            self.assertIn("takes no value", r.stderr)
        r = run("check", HELLO, "--filter=x")
        self.assertEqual(r.returncode, 2)
        self.assertIn("unknown option --filter=x", r.stderr)

    def test_help_version_reject_stray_args(self):
        for args in (("--version", "extra"), ("--help", "extra")):
            r = run(*args)
            self.assertEqual(r.returncode, 2, args)
            self.assertIn("unexpected argument extra", r.stderr)
        self.assertEqual(run("--version").returncode, 0)
        self.assertEqual(run("--help").returncode, 0)

    def test_kat_wrapper_version_and_help(self):
        r = run("--version", prog="kat")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("katc ", r.stdout)
        r = run("--help", prog="kat")
        self.assertEqual(r.returncode, 0)
        self.assertNotIn("--fix", r.stdout)
        for word in ("repl", "targets", "--version"):
            self.assertIn(word, r.stdout)

    def test_double_dash_before_dash_file(self):
        # `--` before the file was unusable: fmt/build/run treated it
        # as the file name (E_IO "no such file: --") and check/test
        # rejected it, so a source named -x.kat was only reachable as
        # ./-x.kat. A stray `--` after the file was silently ignored
        # by fmt (fmt f.kat -- --write printed instead of writing).
        import os, tempfile
        with tempfile.TemporaryDirectory() as td:
            def run_td(*args):
                return subprocess.run(
                    [sys.executable, str(ROOT / "katc.py"), *args],
                    cwd=td, capture_output=True, text=True, timeout=60)
            pathlib.Path(td, "-x.kat").write_text(
                "#strict\nfn main() { println(2) }\n")
            pathlib.Path(td, "ok.kat").write_text(
                "#strict\nfn main(){println(1)}\n")
            r = run_td("check", "--", "-x.kat")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("ok (strict): -x.kat", r.stdout)
            r = run_td("check", "--json", "--", "-x.kat")
            self.assertEqual(r.returncode, 0, r.stderr)
            r = run_td("build", "--", "-x.kat", "-o", "dashprog")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(os.path.exists(os.path.join(td, "dashprog")))
            r = run_td("run", "--", "-x.kat", "--", "--bogus")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout.strip(), "2")
            before = pathlib.Path(td, "ok.kat").read_text()
            r = run_td("fmt", "ok.kat", "--", "--write")
            self.assertEqual(r.returncode, 2)
            self.assertIn("unexpected argument --", r.stderr)
            self.assertEqual(pathlib.Path(td, "ok.kat").read_text(),
                             before)
            for args, msg in ((("check", "--"), "missing file after --"),
                              (("check", "--json"), "missing file"),
                              (("check", "--bogus"),
                               "unknown option --bogus")):
                r = run_td(*args)
                self.assertEqual(r.returncode, 2, args)
                self.assertIn(msg, r.stderr)

    def test_flag_value_equal_to_file_name(self):
        # Flags-before-file reordering removed every token equal to
        # the file name: build --link ok.kat ok.kat -o prog ate the
        # link value and then called prog an unknown option.
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            def run_td(*args):
                return subprocess.run(
                    [sys.executable, str(ROOT / "katc.py"), *args],
                    cwd=td, capture_output=True, text=True, timeout=60)
            pathlib.Path(td, "ok.kat").write_text(
                "#strict\nfn main() { println(1) }\n")
            r = run_td("build", "--link", "ok.kat", "ok.kat",
                       "-o", "prog")
            self.assertNotEqual(r.returncode, 2, r.stderr)
            self.assertNotIn("unknown option", r.stderr)
            self.assertIn("E_TOOLCHAIN", r.stderr)
            r = run_td("build", "-o", "ok.kat", "ok.kat")
            self.assertEqual(r.returncode, 1, r.stderr)
            self.assertIn("E_IO", r.stderr)


if __name__ == "__main__":
    unittest.main()
