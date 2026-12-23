#!/usr/bin/env python3
"""match statement: enum/i64/bool/str patterns, or-patterns, _,
exhaustiveness + duplicate + unreachable checking (E_MATCH),
scrutinee evaluated once and never moved, arm scopes, break/
continue/return/defer through arms, branch merge of moves/loans.
Statement form; payload variants are roadmap, match-as-expression
is tests/test_matchexpr.py.
python3 -m unittest tests.test_match -v
"""
import json, os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = os.path.join(ROOT, "katc.py")


def run_kat(args, src):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as f:
            f.write(src)
        return subprocess.run([sys.executable, KATC] + args + [path],
                              capture_output=True, text=True, timeout=60)


class Match(unittest.TestCase):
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

    def test_enum_or_pattern_and_return_all_arms(self):
        # No return after the match: exhaustiveness + every arm
        # returning satisfies the fn's return check.
        self.assert_run(
            '#strict\n'
            'enum Color { Red, Green, Blue }\n'
            'fn name(c: Color) -> str {\n'
            '    match c {\n'
            '        Color.Red => return "red";\n'
            '        Color.Green | Color.Blue => return "cool";\n'
            '    }\n'
            '}\n'
            'fn main() {\n'
            '    println(name(Color.Red));\n'
            '    println(name(Color.Green));\n'
            '    println(name(Color.Blue));\n'
            '}\n',
            ["red", "cool", "cool"])

    def test_i64_bool_str_patterns(self):
        self.assert_run(
            '#strict\n'
            'fn main() {\n'
            '    match -5 {\n'
            '        -5 => println("neg five");\n'
            '        0 => println("zero");\n'
            '        _ => println("other");\n'
            '    }\n'
            '    match 0x10 { 16 => println("hex"); _ => println("no"); }\n'
            '    match -9223372036854775808 {\n'
            '        -9223372036854775808 => println("min");\n'
            '        _ => println("no");\n'
            '    }\n'
            '    val cmd: str = "go";\n'
            '    match cmd {\n'
            '        "stop" => println("halt");\n'
            '        "go" | "run" => println("moving");\n'
            '        _ => println("?");\n'
            '    }\n'
            '    println(cmd);\n'  # scrutinee read, not moved
            '    match true { true => println("yes"); false => println("no"); }\n'
            '    match false { true => println("yes"); _ => println("no"); }\n'
            '}\n',
            ["neg five", "hex", "min", "moving", "go", "yes", "no"])

    def test_scrutinee_once_and_borrowed(self):
        self.assert_run(
            '#strict\n'
            'enum C { A, B }\n'
            'fn side() -> C { println("called"); return C.B; }\n'
            'fn main() {\n'
            '    match side() { C.A => println("a"); C.B => println("b"); }\n'
            '    var n = 1;\n'
            '    match &n { 1 => println("ref one"); _ => println("other"); }\n'
            '    val xs: [i64; 3] = [10, 20, 30];\n'
            '    match xs[1] { 20 => println("twenty"); _ => println("no"); }\n'
            '}\n',
            ["called", "b", "ref one", "twenty"])

    def test_break_continue_defer_in_arms(self):
        self.assert_run(
            '#strict\n'
            'fn main() {\n'
            '    var i = 0;\n'
            '    while i < 5 {\n'
            '        i += 1;\n'
            '        match i {\n'
            '            3 => continue;\n'
            '            5 => break;\n'
            '            _ => { defer println("defer {i}");'
            ' println("body {i}"); },\n'
            '        }\n'
            '        println("after {i}");\n'
            '    }\n'
            '    println("done");\n'
            '}\n',
            ["body 1", "defer 1", "after 1",
             "body 2", "defer 2", "after 2",
             "body 4", "defer 4", "after 4", "done"])

    def test_arm_scope_and_nested_match(self):
        self.assert_run(
            '#nonstrict\n'
            'fn main() {\n'
            '    match 1 {\n'
            '        1 => { val x = 10; println(x); },\n'
            '        _ => { val x = 20; println(x); },\n'
            '    }\n'
            '    val x = 30;\n'
            '    println(x);\n'
            '    match "a" {\n'
            '        "a" => match 2 { 2 => println("nested");'
            ' _ => println("no"); },\n'
            '        _ => println("outer");\n'
            '    }\n'
            '}\n',
            ["10", "30", "nested"])

    def test_move_and_loan_in_one_arm_count_after(self):
        self.assert_error(
            '#strict\n'
            'enum C { A, B }\n'
            'fn main() {\n'
            '    val s: str = "owned";\n'
            '    match C.B {\n'
            '        C.A => println(s);\n'
            '        C.B => { val t: str = s; println(t); },\n'
            '    }\n'
            '    println(s);\n'
            '}\n',
            "E_MOVE", "moved value 's'")
        self.assert_error(
            '#strict\n'
            'fn main() {\n'
            '    var s: str = "x";\n'
            '    var r: &str = &s;\n'
            '    match 1 {\n'
            '        1 => { r = &s; println(r); },\n'
            '        _ => println("no");\n'
            '    }\n'
            '    s = "y";\n'
            '    println(r);\n'
            '}\n',
            "E_BORROW", "while it is borrowed")

    def test_exhaustiveness_errors(self):
        self.assert_error(
            '#strict\nenum C { A, B }\n'
            'fn main() { match C.A { C.A => println(1); } }\n',
            "E_MATCH", "missing C.B")
        self.assert_error(
            '#strict\nfn main() { match true { true => println(1); } }\n',
            "E_MATCH", "missing false")
        self.assert_error(
            '#strict\nfn main() { match 1 { 1 => println(1); } }\n',
            "E_MATCH", "needs a _ arm")
        self.assert_error(
            '#strict\nfn main() { match "x" { "x" => println(1); } }\n',
            "E_MATCH", "needs a _ arm")
        self.assert_error(
            '#strict\nfn main() { match 1 { } }\n',
            "E_MATCH", "no arms")

    def test_duplicate_and_unreachable(self):
        self.assert_error(
            '#strict\nfn main() { match 1 { 1 => println(1);'
            ' 1 => println(2); _ => println(3); } }\n',
            "E_MATCH", "duplicate match pattern 1")
        self.assert_error(
            '#strict\nenum C { A, B }\n'
            'fn main() { match C.A { C.A | C.A => println(1);'
            ' _ => println(2); } }\n',
            "E_MATCH", "duplicate match pattern C.A")
        self.assert_error(
            '#strict\nfn main() { match 1 { _ => println(1);'
            ' 2 => println(2); } }\n',
            "E_MATCH", "unreachable match arm")
        self.assert_error(
            '#strict\nenum C { A, B }\n'
            'fn main() { match C.A { C.A => println(1);'
            ' C.B => println(2); _ => println(3); } }\n',
            "E_MATCH", "unreachable match arm")

    def test_pattern_type_errors(self):
        self.assert_error(
            '#strict\nenum C { A, B }\n'
            'fn main() { match 1 { C.A => println(1); _ => println(2); } }\n',
            "E_MATCH", "matched value is i64")
        self.assert_error(
            '#strict\nenum C { A, B }\n'
            'fn main() { match C.A { 1 => println(1); _ => println(2); } }\n',
            "E_MATCH", "matched value is C")
        self.assert_error(
            '#strict\nfn main() { match 1.5 { _ => println(1); } }\n',
            "E_MATCH", "cannot match f64")
        # Slice 93: a bare variant pattern resolves against
        # the scrutinee enum (A above is legal now); a bare
        # name that is no variant is E_NAME, never a catch-all.
        self.assert_error(
            '#strict\nenum C { A, B }\n'
            'fn main() { match C.A { Z => println(1); _ => println(2); } }\n',
            "E_NAME", "has no variant 'Z'")
        self.assert_error(
            '#strict\nenum C { A, B }\n'
            'fn main() { match C.A { C.Z => println(1); _ => println(2); } }\n',
            "E_NAME", "has no variant 'Z'")
        self.assert_error(
            '#strict\nfn main() { match 1 {'
            ' 9223372036854775808 => println(1); _ => println(2); } }\n',
            "E_LITERAL", "does not fit i64")
        self.assert_error(
            '#strict\nfn main() { val x = 1; match "a" {'
            ' "{x}" => println(1); _ => println(2); } }\n',
            "E_MATCH", "cannot interpolate")

    def test_fmt_and_warnings(self):
        src = ('#strict\n'
               'enum Color {\n'
               '    Red,\n'
               '    Green\n'
               '}\n'
               '\n'
               'fn main() {\n'
               '    val c: Color = Color.Red\n'
               '    match c {\n'
               '        Color.Red => println("r"),\n'
               '        Color.Green => {\n'
               '            println("g")\n'
               '        }\n'
               '    }\n'
               '}\n')
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "prog.kat")
            with open(path, "w", encoding="utf-8") as f:
                f.write(src)
            r = subprocess.run([sys.executable, KATC, "fmt", "--check", path],
                               capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            r = subprocess.run(
                [sys.executable, KATC, "check", "--deny-warnings", path],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_wasm_nonstrict(self):
        src = ('#nonstrict\n'
               'enum C { A, B }\n'
               'fn main() {\n'
               '    var s: str = "go";\n'
               '    match s + "!" {\n'
               '        "go!" => println("moving");\n'
               '        _ => println("other");\n'
               '    }\n'
               '    match C.B { C.A => println("a"); C.B => println("b"); }\n'
               '}\n')
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "prog.kat")
            wasm = os.path.join(td, "prog.wasm")
            with open(path, "w", encoding="utf-8") as f:
                f.write(src)
            r = subprocess.run([sys.executable, KATC, "build", path,
                                "--target", "wasm", "-o", wasm],
                               capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            r = subprocess.run(
                ["node", os.path.join(ROOT, "examples", "run_wasm.mjs"), wasm],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(r.stdout.strip().splitlines(),
                             ["moving", "b"])


if __name__ == "__main__":
    unittest.main()
