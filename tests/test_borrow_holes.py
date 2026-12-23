#!/usr/bin/env python3
"""Regression tests for checker holes closed 2026-12-22:
dangling borrow returns, missing returns, main signature, moves in a
while condition, same-call &mut conflicts, reserved names, duplicate
struct fields, borrows stored in structs, borrow escaping via assign.
python3 -m unittest tests.test_borrow_holes -v  (or discover -s tests)
"""
import os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

def run_src(src, cmd="check"):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as f: f.write(src)
        return subprocess.run(KATC + [cmd, path], capture_output=True, text=True)

class Holes(unittest.TestCase):
    def assert_error(self, src, needle):
        r = run_src(src)
        self.assertNotEqual(r.returncode, 0, f"expected error: {src}")
        self.assertIn(needle, r.stderr)

    def assert_ok(self, src, cmd="check"):
        r = run_src(src, cmd)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r

    def test_return_borrow_of_local_dangles(self):
        self.assert_error(
            "#strict\nfn f() -> &i64 { var n: i64 = 42; return &n; }\n"
            "fn main() { val r: &i64 = f(); println(r); }", "would dangle")

    def test_return_borrow_via_variable_dangles(self):
        self.assert_error(
            "#strict\nfn f() -> &i64 { var n: i64 = 42; val r: &i64 = &n;"
            " return r; }\nfn main() { println(f()); }", "would dangle")

    def test_return_borrow_of_owned_param_dangles(self):
        self.assert_error(
            "#strict\nfn f(s: str) -> &str { val r: &str = &s; return r; }\n"
            "fn main() { println(f(\"x\")); }", "would dangle")

    def test_dangling_return_rejected_in_nonstrict_too(self):
        self.assert_error(
            "#nonstrict\nfn f() -> &i64 { var n: i64 = 42; return &n; }\n"
            "fn main() { println(f()); }", "would dangle")

    def test_return_borrow_param_ok(self):
        r = self.assert_ok(
            "#strict\nfn id(s: &str) -> &str { return s; }\n"
            "fn main() { val s: str = \"x\"; println(id(&s)); }", cmd="run")
        self.assertEqual(r.stdout.strip(), "x")

    def test_missing_return(self):
        self.assert_error(
            "#strict\nfn f() -> i64 { val x: i64 = 1; }\n"
            "fn main() { println(f()); }", "without returning")

    def test_missing_return_one_branch(self):
        self.assert_error(
            "#strict\nfn f(b: bool) -> i64 { if b { return 1; } }\n"
            "fn main() { println(f(false)); }", "without returning")

    def test_both_branches_return_ok(self):
        self.assert_ok(
            "#strict\nfn f(b: bool) -> i64 { if b { return 1; }"
            " else { return 2; } }\nfn main() { println(f(true)); }")

    def test_while_true_return_ok_but_break_is_not(self):
        self.assert_ok(
            "#strict\nfn f() -> i64 { while true { return 1; } }\n"
            "fn main() { println(f()); }")
        self.assert_error(
            "#strict\nfn f() -> i64 { while true { break; } }\n"
            "fn main() { println(f()); }", "without returning")

    def test_main_signature(self):
        self.assert_error("#strict\nfn main(x: i64) { println(x); }",
                          "main must take no parameters")
        self.assert_error("#strict\nfn main() -> str { return \"hi\"; }",
                          "main must return void, i64, or ! Error")
        r = self.assert_ok("#strict\nfn main() -> i64 { println(7);"
                           " return 0; }", cmd="run")
        self.assertEqual(r.stdout.strip(), "7")

    def test_move_in_while_condition(self):
        self.assert_error(
            "#strict\nfn eat(s: str) -> bool { println(s); return true; }\n"
            "fn main() { val s: str = \"x\"; var i = 0;"
            " while i < 2 && eat(s) { i += 1; } }", "inside a loop")

    def test_two_mut_borrows_same_call(self):
        self.assert_error(
            "#strict\nfn f(a: &mut i64, b: &mut i64) { a += 1; b += 1; }\n"
            "fn main() { var n = 1; f(&mut n, &mut n); println(n); }",
            "same call")

    def test_mut_borrow_and_use_same_call(self):
        self.assert_error(
            "#strict\nfn f(a: &mut i64, b: i64) { println(b); }\n"
            "fn main() { var n = 1; f(&mut n, n); }", "same call")

    def test_two_shared_borrows_same_call_ok(self):
        self.assert_ok(
            "#strict\nfn f(a: &i64, b: &i64) -> i64 { return a + b; }\n"
            "fn main() { val n = 1; println(f(&n, &n)); }")

    def test_reserved_names_and_dup_fields(self):
        self.assert_error("#strict\nfn println(x: i64) { }\n"
                          "fn main() { println(1); }", "reserved name")
        self.assert_error("#strict\nstruct str { x: i64 }\n"
                          "fn main() { println(1); }", "reserved name")
        self.assert_error("#strict\nstruct P { x: i64, x: i64 }\n"
                          "fn main() { println(1); }", "duplicate field")

    def test_borrow_in_struct_holds_loan(self):
        self.assert_error(
            "#strict\nstruct P { r: &i64 }\n"
            "fn main() { var n = 1; val p: P = P { r: &n };"
            " n = 2; println(p.r); }", "while it is borrowed")

    def test_borrow_escapes_via_assign(self):
        self.assert_error(
            "#strict\nfn main() { var m = 0; var r: &i64 = &m;"
            " { var n = 7; r = &n; } println(r); }", "escapes its scope")

if __name__ == "__main__":
    unittest.main()
