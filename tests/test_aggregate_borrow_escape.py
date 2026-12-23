#!/usr/bin/env python3
"""Regression tests: borrows hidden inside aggregates / call results /
branches must not dangle or lose their loan, and assigning to a
temporary (or through an immutable borrow) is a Kat diagnostic,
never a raw C error or a silent no-op. 2026-12-22 loop round.
python3 -m unittest tests.test_aggregate_borrow_escape -v
"""
import os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

def run_src(src, cmd="check"):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as f: f.write(src)
        return subprocess.run(KATC + [cmd, path], capture_output=True, text=True)

BOX = "struct Box { r: &i64 }\n"

class AggregateEscape(unittest.TestCase):
    def assert_error(self, src, needle):
        r = run_src(src)
        self.assertNotEqual(r.returncode, 0, f"expected error: {src}\n{r.stdout}")
        self.assertIn(needle, r.stderr)
        self.assertNotIn("C compiler failed", r.stderr)

    def assert_ok_run(self, src, want):
        r = run_src(src, "run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), want)

    # --- dangling through aggregates ---
    def test_return_struct_holding_local_borrow_dangles(self):
        self.assert_error(
            "#strict\n" + BOX +
            "fn make() -> Box { val x = 5; return Box { r: &x }; }\n"
            "fn main() { val b: Box = make(); println(b.r); }", "would dangle")

    def test_return_array_holding_local_borrow_dangles(self):
        self.assert_error(
            "#strict\n"
            "fn make() -> [&i64; 1] { val x = 5; return [&x]; }\n"
            "fn main() { val a: [&i64; 1] = make(); println(a[0]); }",
            "would dangle")

    def test_return_field_borrow_of_local_dangles(self):
        self.assert_error(
            "#strict\n" + BOX +
            "fn make() -> &i64 { val x = 5; val b: Box = Box { r: &x };"
            " return b.r; }\nfn main() { println(make()); }", "would dangle")

    def test_return_call_result_holding_local_borrow_dangles(self):
        self.assert_error(
            "#strict\n" + BOX +
            "fn id(b: Box) -> Box { return b; }\n"
            "fn make() -> Box { val x = 5; return id(Box { r: &x }); }\n"
            "fn main() { val b: Box = make(); println(b.r); }", "would dangle")

    def test_assign_aggregate_borrow_to_outer_escapes(self):
        self.assert_error(
            "#strict\n" + BOX +
            "fn main() { val dummy = 0; var b: Box = Box { r: &dummy };"
            " { val x = 5; b = Box { r: &x }; } println(b.r); }",
            "escapes its scope")

    def test_assign_array_borrow_to_outer_escapes(self):
        self.assert_error(
            "#strict\n"
            "fn main() { val dummy = 0; var a: [&i64; 1] = [&dummy];"
            " { val x = 5; a = [&x]; } println(a[0]); }",
            "escapes its scope")

    def test_assign_aggregate_var_to_outer_escapes(self):
        self.assert_error(
            "#strict\n" + BOX +
            "fn main() { val dummy = 0; var b: Box = Box { r: &dummy };"
            " { val x = 5; val inner: Box = Box { r: &x }; b = inner; }"
            " println(b.r); }", "escapes its scope")

    def test_aggregate_borrow_of_param_ok(self):
        self.assert_ok_run(
            "#strict\n" + BOX +
            "fn wrap(x: &i64) -> Box { return Box { r: x }; }\n"
            "fn main() { val n = 7; val b: Box = wrap(&n); println(b.r); }",
            "7")

    def test_plain_value_from_borrow_arg_still_returns(self):
        # Provenance only sticks to types that can hold a reference:
        # returning an i64 computed from &x is fine.
        self.assert_ok_run(
            "#strict\nfn get(x: &i64) -> i64 { return x + 0; }\n"
            "fn f() -> i64 { val n = 3; val m: i64 = get(&n); return m; }\n"
            "fn main() { println(f()); }", "3")

    # --- loans survive the paths that carry the borrow ---
    def test_call_returned_borrow_holds_loan(self):
        self.assert_error(
            "#strict\nfn id(s: &i64) -> &i64 { return s; }\n"
            "fn main() { var n = 1; val r: &i64 = id(&n); n = 2;"
            " println(r); }", "while it is borrowed")

    def test_branch_assigned_borrow_holds_loan_after_branch(self):
        self.assert_error(
            "#strict\nfn main() { var n = 1; var m = 0;"
            " var r: &i64 = &m; if true { r = &n; } n = 2; println(r); }",
            "while it is borrowed")

    def test_branch_assigned_aggregate_holds_loan_after_branch(self):
        self.assert_error(
            "#strict\n" + BOX +
            "fn main() { var n = 1; var m = 0;"
            " var b: Box = Box { r: &m };"
            " if true { b = Box { r: &n }; } n = 2; println(b.r); }",
            "while it is borrowed")

    def test_inner_assign_aggregate_loan_outlives_block(self):
        self.assert_error(
            "#strict\n" + BOX +
            "fn main() { var n = 1; var m = 0;"
            " var b: Box = Box { r: &m };"
            " { b = Box { r: &n }; } n = 2; println(b.r); }",
            "while it is borrowed")

    # --- assigning to temporaries / through immutable borrows ---
    def test_assign_temp_struct_field_is_diagnostic(self):
        self.assert_error(
            "#strict\nstruct P { x: i64 }\n"
            "fn make() -> P { return P { x: 1 }; }\n"
            "fn main() { make().x = 2; println(1); }", "temporary")

    def test_assign_temp_array_elem_is_diagnostic(self):
        self.assert_error(
            "#strict\nfn main() { [1, 2][0] = 9; println(1); }",
            "temporary")

    def test_assign_call_result_elem_is_diagnostic(self):
        self.assert_error(
            "#strict\nfn make() -> [i64; 2] { return [1, 2]; }\n"
            "fn main() { make()[0] = 9; println(1); }", "temporary")

    def test_assign_through_immutable_ref_temp(self):
        self.assert_error(
            "#strict\nstruct P { x: i64 }\n"
            "fn get(p: &P) -> &P { return p; }\n"
            "fn main() { var p: P = P { x: 1 }; get(&p).x = 9;"
            " println(p.x); }", "&mut")

    def test_assign_through_immutable_ref_field(self):
        self.assert_error(
            "#strict\nstruct P { x: i64 }\nstruct Box { r: &P }\n"
            "fn main() { var p: P = P { x: 1 };"
            " var b: Box = Box { r: &p }; b.r.x = 9; println(p.x); }",
            "&mut")

    def test_assign_through_mut_ref_temp_ok(self):
        self.assert_ok_run(
            "#strict\nstruct P { x: i64 }\n"
            "fn get(p: &mut P) -> &mut P { return p; }\n"
            "fn main() { var p: P = P { x: 1 }; get(&mut p).x = 9;"
            " println(p.x); }", "9")

if __name__ == "__main__":
    unittest.main()
