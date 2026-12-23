"""Write-through assignment through &mut places, str +=, and defined
evaluation order (assignment target before RHS, for-range lo before hi).

Regression: `fn bump(s: &mut str) { s = s + "!"; }` was a type error
even though borrow.kat promises "&mut str mutates through the borrow";
`r += 1` through an immutable &i64 was accepted in #strict; a &mut
field compound leaked raw C errors; `s += "x"` was rejected; for-range
evaluated hi before lo and assignment RHS before the target index.
"""
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def run_src(src):
    with tempfile.NamedTemporaryFile("w", suffix=".kat", delete=False) as f:
        f.write(src)
        path = f.name
    try:
        return subprocess.run(
            [sys.executable, os.path.join(ROOT, "katc.py"), "run", path],
            capture_output=True, text=True, timeout=60)
    finally:
        os.unlink(path)


class MutRefAssign(unittest.TestCase):
    def assert_runs(self, src, want_stdout):
        r = run_src(src)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, want_stdout)

    def assert_error(self, src, needle):
        r = run_src(src)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn(needle, r.stderr)

    def test_mut_str_param_writes_through(self):
        self.assert_runs(
            "#strict\n"
            "fn bump(s: &mut str) { s = s + \"!\"; }\n"
            "fn main() { var s: str = \"a\"; bump(&mut s); println(s); }\n",
            "a!\n")

    def test_mut_str_local_assign_and_append(self):
        self.assert_runs(
            "#strict\nfn main() {\n"
            "    var s: str = \"a\";\n"
            "    { val r: &mut str = &mut s; r += \"b\"; r = r + \"c\"; }\n"
            "    println(s);\n}\n",
            "abc\n")

    def test_mut_scalar_and_struct_whole_assign(self):
        self.assert_runs(
            "#strict\nstruct P { x: i64, s: str }\nfn main() {\n"
            "    var n: i64 = 1;\n"
            "    { val r: &mut i64 = &mut n; r = 9; }\n"
            "    println(n);\n"
            "    var p: P = P { x: 1, s: \"a\" };\n"
            "    { val q: &mut P = &mut p; q = P { x: 2, s: \"z\" }; }\n"
            "    println(p.x);\n    println(p.s);\n}\n",
            "9\n2\nz\n")

    def test_mut_ref_field_compound_and_read(self):
        self.assert_runs(
            "#strict\nstruct P { r: &mut i64 }\nfn main() {\n"
            "    var n: i64 = 1;\n"
            "    var p: P = P { r: &mut n };\n"
            "    p.r += 10;\n"
            "    println(p.r);\n}\n",
            "11\n")

    def test_mut_str_field_append(self):
        self.assert_runs(
            "#strict\nstruct P { r: &mut str }\nfn main() {\n"
            "    var s: str = \"a\";\n"
            "    var p: P = P { r: &mut s };\n"
            "    p.r += \"b\";\n"
            "    println(p.r);\n}\n",
            "ab\n")

    def test_mut_ref_passed_on_and_downgraded(self):
        self.assert_runs(
            "#strict\n"
            "fn show(s: &str) { println(s); }\n"
            "fn bump(s: &mut str) { s += \"!\"; show(s); }\n"
            "fn main() { var s: str = \"a\"; bump(&mut s); println(s); }\n",
            "a!\na!\n")

    def test_immutable_ref_compound_rejected_strict(self):
        self.assert_error(
            "#strict\nfn main() { var n: i64 = 1; var r: &i64 = &n;"
            " r += 10; println(r); }\n",
            "&mut")

    def test_immutable_str_ref_append_rejected_strict(self):
        self.assert_error(
            "#strict\nfn main() { var s: str = \"a\"; var r: &str = &s;"
            " r += \"b\"; println(r); }\n",
            "&mut")

    def test_val_mut_ref_cannot_rebind(self):
        self.assert_error(
            "#strict\nfn main() { var a: i64 = 1; var b: i64 = 2;"
            " val r: &mut i64 = &mut a; r = &mut b; println(r); }\n",
            "val")

    def test_var_mut_ref_can_rebind(self):
        self.assert_runs(
            "#strict\nfn main() { var a: i64 = 1; var b: i64 = 2;"
            " var r: &mut i64 = &mut a; r = &mut b; r += 10;"
            " println(r); }\n",
            "12\n")


class StrAppend(unittest.TestCase):
    def assert_runs(self, src, want_stdout):
        r = run_src(src)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, want_stdout)

    def assert_error(self, src, needle):
        r = run_src(src)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn(needle, r.stderr)

    def test_str_append_var_field_element_self(self):
        self.assert_runs(
            "#strict\nstruct P { s: str }\nfn main() {\n"
            "    var s: str = \"a\"; s += \"b\"; s += s; println(s);\n"
            "    var p: P = P { s: \"x\" }; p.s += \"y\"; println(p.s);\n"
            "    var xs: [str; 2] = [\"m\", \"n\"];\n"
            "    xs[1] += \"!\"; println(xs[1]);\n}\n",
            "abab\nxy\nn!\n")

    def test_str_append_nonstrict(self):
        self.assert_runs(
            "#nonstrict\nfn main() { var s: str = \"a\";"
            " for i in 0..3 { s += \"x\"; } println(s); }\n",
            "axxx\n")

    def test_compound_type_errors_are_e_type(self):
        self.assert_error(
            "#strict\nfn main() { var s: str = \"a\"; s += 1;"
            " println(s); }\n",
            "error[E_TYPE]")
        self.assert_error(
            "#strict\nfn main() { var n: i64 = 1; n += \"a\";"
            " println(n); }\n",
            "error[E_TYPE]")
        self.assert_error(
            "#strict\nfn main() { var s: str = \"a\"; s -= \"b\";"
            " println(s); }\n",
            "error[E_TYPE]")


class EvalOrder(unittest.TestCase):
    def assert_runs(self, src, want_stdout):
        r = run_src(src)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, want_stdout)

    def test_for_bounds_lo_before_hi(self):
        self.assert_runs(
            "#nonstrict\n"
            "fn lo() -> i64 { println(\"lo\"); return 0; }\n"
            "fn hi() -> i64 { println(\"hi\"); return 2; }\n"
            "fn main() { for i in lo()..hi() { println(i); } }\n",
            "lo\nhi\n0\n1\n")

    def test_assign_target_index_before_rhs(self):
        self.assert_runs(
            "#nonstrict\n"
            "fn idx() -> i64 { println(\"idx\"); return 0; }\n"
            "fn rhs() -> i64 { println(\"rhs\"); return 7; }\n"
            "fn main() {\n"
            "    var xs: [i64; 2] = [1, 2];\n"
            "    xs[idx()] = rhs();\n"
            "    xs[idx()] += rhs();\n"
            "    var fs: [f64; 2] = [1.0, 2.0];\n"
            "    fs[idx()] += 0.5;\n"
            "    println(xs[0]);\n    println(fs[0]);\n}\n",
            "idx\nrhs\nidx\nrhs\nidx\n14\n1.5\n")

    def test_bounds_panic_before_rhs(self):
        r = run_src(
            "#nonstrict\n"
            "fn rhs() -> i64 { println(\"rhs\"); return 7; }\n"
            "fn main() { var xs: [i64; 2] = [1, 2]; xs[5] = rhs(); }\n")
        self.assertEqual(r.returncode, 101, r.stderr)
        self.assertNotIn("rhs", r.stdout)
        self.assertIn("out of bounds", r.stderr)


if __name__ == "__main__":
    unittest.main()
