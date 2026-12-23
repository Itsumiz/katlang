#!/usr/bin/env python3
"""if as an expression: val x = if c { 1 } else { 2 };

Desugars to a bool match expression, so branch type unification
(i64 widens to f64, &mut T downgrades to &T), move/loan merging,
and codegen are shared with match -- but diagnostics speak in if
terms (missing else, non-bool condition, branch type mismatch,
void/statement/empty branches). The condition is evaluated once,
only the taken branch runs, a value moved in either branch counts
as moved after, and a borrow yielded by a branch holds its loan.
python3 -m unittest tests.test_ifexpr -v
"""
import json, os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = os.path.join(ROOT, "katc.py")


def run_kat(args, src):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as f:
            f.write(src)
        return subprocess.run([sys.executable, KATC] + args + [path],
                              capture_output=True, text=True, timeout=60)


class IfExpr(unittest.TestCase):
    def assert_run(self, src, expected):
        r = run_kat(["run"], src)
        self.assertEqual(r.returncode, 0, f"{src}\n{r.stdout}\n{r.stderr}")
        self.assertEqual(r.stdout.strip().splitlines(), expected)

    def assert_error(self, src, code, needle):
        r = run_kat(["check", "--json"], src)
        self.assertNotEqual(r.returncode, 0, src)
        diag = json.loads(r.stdout)["diagnostics"][0]
        self.assertEqual(diag["code"], code, diag)
        self.assertIn(needle, diag["message"] + (diag["hint"] or ""))

    def test_basic_and_else_if_chain(self):
        self.assert_run(
            '#strict\n'
            'fn classify(n: i64) -> str {\n'
            '    return if n < 0 { "neg" }'
            ' else if n == 0 { "zero" } else { "pos" };\n'
            '}\n'
            'fn main() {\n'
            '    val x = if true { 1 } else { 2 };\n'
            '    println(x);\n'
            '    println(classify(-5));\n'
            '    println(classify(0));\n'
            '    println(classify(9));\n'
            '}\n',
            ["1", "neg", "zero", "pos"])

    def test_positions_and_widening(self):
        self.assert_run(
            '#strict\n'
            'fn show(n: i64) { println(n); }\n'
            'fn main() {\n'
            '    show(if 3 > 2 { 10 } else { 20 });\n'
            '    println(1 + if false { 10 } else { 20 });\n'
            '    val f = if true { 1 } else { 2.5 };\n'
            '    println(f);\n'
            '    val g = if false { 1 } else { 2.5 };\n'
            '    println(g);\n'
            '    println("n={if 1 < 2 { 7 } else { 8 }}");\n'
            '    val nested = if true { if false { 1 } else { 2 } }'
            ' else { 3 };\n'
            '    println(nested);\n'
            '}\n',
            ["10", "21", "1.0", "2.5", "n=7", "2"])

    def test_condition_once_only_taken_branch(self):
        self.assert_run(
            '#strict\n'
            'fn cond() -> bool { println("cond"); return true; }\n'
            'fn side(v: i64) -> i64 { println(v); return v; }\n'
            'fn main() {\n'
            '    val x = if cond() { side(1) } else { side(2) };\n'
            '    println(x);\n'
            '}\n',
            ["cond", "1", "1"])

    def test_branch_move_counts_after(self):
        self.assert_error(
            '#strict\n'
            'fn main() {\n'
            '    var s: str = "a";\n'
            '    val t = if true { s } else { "b" };\n'
            '    println(s);\n'
            '    println(t);\n'
            '}\n',
            "E_MOVE", "moved")

    def test_borrow_branch_holds_loan(self):
        self.assert_error(
            '#strict\n'
            'fn main() {\n'
            '    var s: str = "a";\n'
            '    val r = if true { &s } else { &s };\n'
            '    s = "b";\n'
            '    println(r);\n'
            '}\n',
            "E_BORROW", "borrowed")

    def test_owned_branch_value_runs(self):
        self.assert_run(
            '#strict\n'
            'fn main() {\n'
            '    var s: str = "owned";\n'
            '    val t = if len(s) > 100 { s } else { "short" };\n'
            '    println(t);\n'
            '}\n',
            ["short"])

    def test_errors_speak_if(self):
        self.assert_error(
            '#strict\nfn main() { val x = if true { 1 }; println(x); }\n',
            "E_PARSE", "needs an else branch")
        self.assert_error(
            '#strict\nfn main() { val x = if 1 { 1 } else { 2 };'
            ' println(x); }\n',
            "E_TYPE", "if condition must be bool")
        self.assert_error(
            '#strict\nfn main() { val x = if true { 1 }'
            ' else { "s" }; println(x); }\n',
            "E_MATCH", "if branches must yield one type")
        self.assert_error(
            '#strict\nfn main() { val x = if true { println("a") }'
            ' else { 2 }; println(x); }\n',
            "E_MATCH", "branch yields void")
        self.assert_error(
            '#strict\nfn main() { val x = if true { val y = 1; y }'
            ' else { 2 }; println(x); }\n',
            "E_PARSE", "single expression")
        self.assert_error(
            '#strict\nfn main() { val x = if true { 1; 2 }'
            ' else { 3 }; println(x); }\n',
            "E_PARSE", "single expression")
        self.assert_error(
            '#strict\nfn main() { val x = if true { } else { 2 };'
            ' println(x); }\n',
            "E_PARSE", "branch is empty")

    def test_nonstrict_gc_str_branches(self):
        self.assert_run(
            '#nonstrict\n'
            'fn main() {\n'
            '    var s: str = "a";\n'
            '    val t = if true { s + "b" } else { s + "c" };\n'
            '    println(t);\n'
            '    println(s);\n'
            '    println(gcLive() >= 0);\n'
            '}\n',
            ["ab", "a", "true"])

    def test_fmt_idempotent(self):
        src = ('#strict\n'
               'fn main() {\n'
               '    val x = if true { 1 } else { 2 };\n'
               '    println(x);\n'
               '}\n')
        r = run_kat(["fmt"], src)
        self.assertEqual(r.returncode, 0, r.stderr)
        r2 = run_kat(["fmt"], r.stdout)
        self.assertEqual(r2.stdout, r.stdout)
        r3 = run_kat(["run"], r.stdout)
        self.assertEqual(r3.stdout.strip(), "1")

    @unittest.skipUnless(shutil.which("node"), "node not available")
    def test_wasm(self):
        src = ('#nonstrict\n'
               'fn main() {\n'
               '    var s: str = "go";\n'
               '    println(if s == "go" { "yes" } else { "no" });\n'
               '}\n')
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "prog.kat")
            wasm = os.path.join(td, "prog.wasm")
            with open(path, "w", encoding="utf-8") as f:
                f.write(src)
            r = subprocess.run(
                [sys.executable, KATC, "build", path,
                 "--target", "wasm", "-o", wasm],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            r = subprocess.run(
                ["node", os.path.join(ROOT, "examples", "run_wasm.mjs"),
                 wasm], capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(r.stdout.strip(), "yes")


if __name__ == "__main__":
    unittest.main()
