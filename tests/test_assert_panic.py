"""assert(cond[, msg]) and panic(msg): the failure builtins.

panic prints `kat: panic: <msg>` to stderr and exits 101 (traps on
WASM, like division by zero). assert prints the source file:line and the
optional message; the message expression is only evaluated when the
condition fails. Both never return, so they satisfy a non-void fn's
return requirement and make following statements unreachable."""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = os.path.join(ROOT, "katc.py")


def run_src(src, *args):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "prog.kat")
        with open(p, "w") as f:
            f.write(src)
        return subprocess.run([sys.executable, KATC, *args, p],
                              capture_output=True, text=True, timeout=60)


class TestAssert(unittest.TestCase):
    def test_passing_assert_is_silent(self):
        r = run_src("#strict\nfn main() {\n"
                    "    assert(1 + 1 == 2);\n"
                    "    assert(2 > 1, \"never shown\");\n"
                    "    println(\"ok\");\n}\n", "run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "ok\n")
        self.assertEqual(r.stderr, "")

    def test_failing_assert_reports_line_and_message(self):
        r = run_src("fn main() {\n"
                    "    val n = 0 - 3;\n"
                    "    assert(n > 0, \"n must be positive, got {n}\");\n"
                    "    println(\"never\");\n}\n", "run")
        self.assertEqual(r.returncode, 101)
        self.assertEqual(r.stdout, "")
        self.assertIn(":3: assertion failed: "
                      "n must be positive, got -3", r.stderr)

    def test_failing_assert_without_message(self):
        r = run_src("fn main() {\n    assert(false);\n}\n", "run")
        self.assertEqual(r.returncode, 101)
        self.assertIn(":2: assertion failed\n", r.stderr)

    def test_message_only_evaluated_on_failure(self):
        r = run_src("#strict\n"
                    "fn boom() -> str { println(\"EVALUATED\"); "
                    "return \"x\"; }\n"
                    "fn main() {\n"
                    "    assert(true, boom());\n"
                    "    println(\"ok\");\n}\n", "run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "ok\n")

    def test_assert_condition_must_be_bool(self):
        r = run_src("fn main() { assert(1); }\n", "check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("assert condition must be bool, got i64", r.stderr)
        self.assertIn("expected: bool", r.stderr)

    def test_assert_message_must_be_str(self):
        r = run_src("fn main() { assert(true, 42); }\n", "check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("assert message must be str, got i64", r.stderr)

    def test_assert_arity(self):
        for src in ("fn main() { assert(); }\n",
                    "fn main() { assert(true, \"a\", \"b\"); }\n"):
            r = run_src(src, "check")
            self.assertEqual(r.returncode, 1, src)
            self.assertIn("assert takes 1 or 2 arguments", r.stderr)

    def test_assert_borrowed_bool_and_nonstrict(self):
        r = run_src("#strict\nfn main() {\n"
                    "    var b = true;\n"
                    "    val r = &b;\n"
                    "    assert(r);\n"
                    "    println(\"ok\");\n}\n", "run")
        self.assertEqual(r.returncode, 0, r.stderr)
        r = run_src("#nonstrict\nfn main() {\n"
                    "    var s = \"hi\";\n"
                    "    assert(len(s) == 2, s);\n"
                    "    println(s);\n}\n", "run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "hi\n")


class TestPanic(unittest.TestCase):
    def test_panic_message_and_exit_code(self):
        r = run_src("fn main() {\n"
                    "    println(\"before\");\n"
                    "    panic(\"boom\");\n"
                    "    println(\"never\");\n}\n", "run")
        self.assertEqual(r.returncode, 101)
        self.assertEqual(r.stdout, "before\n")
        self.assertIn(": boom", r.stderr)

    def test_panic_interpolated_message(self):
        r = run_src("#strict\n"
                    "fn must_pos(n: i64) -> i64 {\n"
                    "    if n <= 0 { panic(\"n must be positive, "
                    "got {n}\"); }\n"
                    "    return n;\n}\n"
                    "fn main() { println(must_pos(0 - 1)); }\n", "run")
        self.assertEqual(r.returncode, 101)
        self.assertIn("n must be positive, got -1", r.stderr)

    def test_panic_needs_str(self):
        r = run_src("fn main() { panic(42); }\n", "check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("panic needs a str message, got i64", r.stderr)
        self.assertIn("expected: str", r.stderr)

    def test_panic_arity(self):
        r = run_src("fn main() { panic(); }\n", "check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("panic takes 1 argument", r.stderr)

    def test_panic_and_exit_satisfy_return(self):
        # A diverging call ends every path, like return: no E_RETURN.
        for body in ("panic(\"x\");", "exit(1);"):
            r = run_src(f"fn f() -> i64 {{ {body} }}\n"
                        "fn main() { println(f()); }\n", "check")
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_code_after_panic_is_unreachable_warning(self):
        r = run_src("fn main() { panic(\"boom\"); println(1); }\n",
                    "check")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("W_UNREACHABLE", r.stderr)
        self.assertIn("after panic()", r.stderr)

    def test_names_are_reserved(self):
        for name in ("assert", "panic"):
            r = run_src(f"fn {name}() {{ }}\nfn main() {{ }}\n", "check")
            self.assertEqual(r.returncode, 1, name)
            self.assertIn("reserved name", r.stderr)

    @unittest.skipUnless(shutil.which("clang") and shutil.which("node"),
                         "needs clang + node")
    def test_wasm_assert_traps_with_message(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "prog.kat")
            wasm = os.path.join(d, "prog.wasm")
            with open(p, "w") as f:
                f.write("fn main() {\n"
                        "    assert(1 == 2, \"math broke\");\n}\n")
            r = subprocess.run([sys.executable, KATC, "build", p,
                                "--target", "wasm", "-o", wasm],
                               capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run(
                ["node", os.path.join(ROOT, "examples", "run_wasm.mjs"),
                 wasm], capture_output=True, text=True, timeout=60)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn(":2: assertion failed: math broke",
                          r.stdout)


if __name__ == "__main__":
    unittest.main()
