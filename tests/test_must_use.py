"""W_MUST_USE: a Result/Option used as a bare statement warns.

Pinned semantics: fires in both modes, for calls, method chains,
bare variables, nested blocks and defer; binding (including to _)
or handling with unwrapOr/?/match stays silent. The diagnostic
carries a hint (message stays short for --json consumers), and
--deny-warnings turns it into a failing exit. Also pinned: bare
pure expression statements (x, 1 + 2, xs.len()) emit C99 that
passes -Wall -Wextra -Werror (the (void) cast), and an ignored
owned Result<str, str> is dropped, not leaked.
"""
import json, os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = os.path.join(ROOT, "katc.py")


def run_src(src, *args):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "prog.kat")
        with open(p, "w") as f:
            f.write(src)
        return subprocess.run([sys.executable, KATC, *args, p],
                              capture_output=True, text=True, timeout=60)


class TestMustUse(unittest.TestCase):
    def test_result_and_option_warn_strict(self):
        r = run_src(
            "#strict\n"
            "fn mayFail() -> Result<i64, str> { return Ok(1) }\n"
            "fn maybe() -> Option<i64> { return Some(2) }\n"
            "fn main() { mayFail(); maybe(); println(\"done\") }\n",
            "check")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr.count("warning[W_MUST_USE]"), 2)
        self.assertIn("ignored Result<i64,str>", r.stderr)
        self.assertIn("ignored Option<i64>", r.stderr)
        self.assertIn("bind it to _", r.stderr)

    def test_bound_or_handled_is_silent(self):
        r = run_src(
            "#strict\n"
            "fn mayFail() -> Result<i64, str> { return Ok(1) }\n"
            "fn main() {\n"
            "    val _ = mayFail()\n"
            "    val r = mayFail()\n"
            "    println(r.unwrapOr(0))\n"
            "}\n", "check", "--deny-warnings")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("W_MUST_USE", r.stderr)

    def test_nested_chain_and_defer_warn_nonstrict(self):
        r = run_src(
            "#nonstrict\n"
            "fn mayFail() -> Result<str, str> { return Ok(\"x\") }\n"
            "fn main() {\n"
            "    if true { mayFail() }\n"
            "    mayFail().map(|s| s)\n"
            "    defer mayFail()\n"
            "    println(\"done\")\n"
            "}\n", "check")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr.count("warning[W_MUST_USE]"), 3)

    def test_bare_variable_warns(self):
        r = run_src(
            "#strict\n"
            "fn mayFail() -> Result<i64, str> { return Ok(1) }\n"
            "fn main() { val r = mayFail(); r; println(\"done\") }\n",
            "check")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr.count("warning[W_MUST_USE]"), 1)

    def test_json_shape_and_hint(self):
        r = run_src(
            "#strict\n"
            "fn mayFail() -> Result<i64, str> { return Ok(1) }\n"
            "fn main() {\n    mayFail()\n}\n",
            "check", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        d = json.loads(r.stdout)
        self.assertTrue(d["ok"])
        self.assertEqual(len(d["diagnostics"]), 1)
        diag = d["diagnostics"][0]
        self.assertEqual(diag["code"], "W_MUST_USE")
        self.assertEqual(diag["severity"], "warning")
        self.assertEqual(diag["message"], "ignored Result<i64,str>")
        self.assertIn("bind it to _", diag["hint"])
        self.assertEqual((diag["line"], diag["column"]), (4, 5))

    def test_deny_warnings_fails(self):
        r = run_src(
            "#strict\n"
            "fn mayFail() -> Result<i64, str> { return Ok(1) }\n"
            "fn main() { mayFail() }\n",
            "check", "--deny-warnings")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("warning[W_MUST_USE]", r.stderr)

    def test_explain_covers_warnings(self):
        for code in ("W_MUST_USE", "W_UNUSED", "W_UNREACHABLE",
                     "W_UNUSED_FN"):
            r = subprocess.run([sys.executable, KATC, "explain", code],
                               capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, code + r.stderr)
            self.assertIn(code + ":", r.stdout)

    def test_ignored_owned_result_runs(self):
        r = run_src(
            "#strict\n"
            "fn mayFail() -> Result<str, str> "
            "{ return Ok(\"hello\" + \"!\") }\n"
            "fn main() { mayFail(); println(\"done\") }\n", "run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "done\n")
        self.assertIn("warning[W_MUST_USE]", r.stderr)


@unittest.skipUnless(shutil.which("cc"), "needs a C compiler")
class TestBareExprStmtC99(unittest.TestCase):
    def test_pure_expr_statements_pass_werror(self):
        src = ("#strict\nfn main() {\n"
               "    val x = 1\n    x\n    1 + 2\n    \"hi\"\n"
               "    val xs: Vec<i64> = [1, 2]\n    xs.len()\n"
               "    !true\n    println(\"done\")\n}\n")
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "prog.kat")
            c = os.path.join(d, "prog.c")
            with open(p, "w") as f:
                f.write(src)
            r = subprocess.run(
                [sys.executable, KATC, "build", p, "--target", "c",
                 "-o", c], capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run(
                ["cc", "-std=c99", "-Wall", "-Wextra", "-Werror",
                 "-fsyntax-only", c],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
