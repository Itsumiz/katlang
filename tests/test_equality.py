#!/usr/bin/env python3
"""Deep value equality: struct/array == and != compare fieldwise /
elementwise (strings by content), like Go. A type containing a
reference anywhere has no value equality (pointee comparison could
chase a &Self cycle; pointer comparison would lie).
python3 -m unittest tests.test_equality -v
"""
import os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = os.path.join(ROOT, "katc.py")


def run_src(src):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as f:
            f.write(src)
        return subprocess.run([sys.executable, KATC, "run", path],
                              capture_output=True, text=True, timeout=60)


class Equality(unittest.TestCase):
    def assert_run(self, src, expected):
        r = run_src(src)
        self.assertEqual(r.returncode, 0, f"{src}\n{r.stdout}\n{r.stderr}")
        self.assertEqual(r.stdout.strip().splitlines(), expected)

    def test_struct_equality(self):
        self.assert_run(
            '#strict\n'
            'struct Point { x: i64, y: i64 }\n'
            'fn make() -> Point { return Point { x: 1, y: 2 }; }\n'
            'fn same(a: &Point, b: &Point) -> bool { return a == b; }\n'
            'fn main() {\n'
            '    val a: Point = Point { x: 1, y: 2 };\n'
            '    val b: Point = Point { x: 1, y: 2 };\n'
            '    val c: Point = Point { x: 1, y: 3 };\n'
            '    println(a == b); println(a != c); println(a == make());\n'
            '    println(same(&a, &c)); println(&a == &b);\n'
            '    println(a == b);  // comparing reads, does not move\n'
            '}\n',
            ["true", "true", "true", "false", "true", "true"])

    def test_array_and_nested_equality(self):
        self.assert_run(
            '#strict\n'
            'struct Named { name: str, pts: [i64; 2], w: f64, ok: bool }\n'
            'fn main() {\n'
            '    var xs: [i64; 3] = [1, 2, 3];\n'
            '    val ys: [i64; 3] = [1, 2, 3];\n'
            '    println(xs == ys);\n'
            '    xs[2] = 9;\n'
            '    println(xs == ys); println(xs != ys);\n'
            '    val n1: Named = Named { name: "ka" + "ity",'
            ' pts: [1, 2], w: 1.5, ok: true };\n'
            '    val n2: Named = Named { name: "kaity",'
            ' pts: [1, 2], w: 1.5, ok: true };\n'
            '    println(n1 == n2);\n'
            '    val ss: [str; 2] = ["x" + "y", "z"];\n'
            '    println(ss == ["xy", "z"]);\n'
            '    println([[1, 2], [3, 4]] == [[1, 2], [3, 4]]);\n'
            '    println([[1, 2], [3, 4]] == [[1, 2], [3, 5]]);\n'
            '}\n',
            ["true", "false", "true", "true", "true", "true", "false"])

    def test_empty_struct_and_nan(self):
        self.assert_run(
            '#strict\n'
            'struct E {}\n'
            'struct P { x: f64 }\n'
            'fn main() {\n'
            '    val a: E = E {}; val b: E = E {};\n'
            '    println(a == b);\n'
            '    val nan: f64 = 0.0 / 0.0;\n'
            '    val p: P = P { x: nan };\n'
            '    println(p == p); println(p != p);  // IEEE: NaN != NaN\n'
            '}\n',
            ["true", "false", "true"])

    def test_operand_evaluated_once(self):
        self.assert_run(
            '#strict\n'
            'struct P { x: i64 }\n'
            'fn make(v: i64) -> P { println(v); return P { x: v }; }\n'
            'fn main() { println(make(1) == make(1)); }\n',
            ["1", "1", "true"])

    def test_nonstrict_equality(self):
        self.assert_run(
            '#nonstrict\n'
            'struct P { x: i64, s: str }\n'
            'fn main() {\n'
            '    val a: P = P { x: 1, s: "a" + "b" };\n'
            '    val b: P = P { x: 1, s: "ab" };\n'
            '    println(a == b); println(a != b);\n'
            '}\n',
            ["true", "false"])

    def test_reference_containing_type_rejected(self):
        r = run_src(
            '#strict\n'
            'struct P { x: i64 }\n'
            'struct Box { r: &P }\n'
            'fn main() {\n'
            '    var p: P = P { x: 1 };\n'
            '    val b1: Box = Box { r: &p };\n'
            '    val b2: Box = Box { r: &p };\n'
            '    println(b1 == b2);\n'
            '}\n')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("cannot compare Box values with '=='", r.stderr)
        self.assertIn("containing a reference", r.stderr)

    def test_mismatched_types_rejected(self):
        r = run_src('#strict\nfn main() {'
                    ' val a: [i64; 2] = [1, 2];'
                    ' val b: [i64; 3] = [1, 2, 3];'
                    ' println(a == b); }\n')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("cannot compare [i64;2] with [i64;3]", r.stderr)

    def test_mut_borrow_conflict(self):
        r = run_src(
            '#strict\n'
            'struct P { x: i64 }\n'
            'fn main() {\n'
            '    var p: P = P { x: 1 }; val q: P = P { x: 1 };\n'
            '    val r: &mut P = &mut p;\n'
            '    println(p == q); println(r.x);\n'
            '}\n')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("mutably borrowed", r.stderr)

    def test_vec_and_struct_of_option_result_equality(self):
        # Regression: Vec/struct eq helpers call the Option/
        # Result eq helpers; those need forward declarations or
        # the emitted C does not compile (E_ICE_CODEGEN).
        self.assert_run(
            '#strict\n'
            'struct B { v: Option<i64> }\n'
            'fn main() {\n'
            '    var vs: Vec<Result<i64, str>> = Vec.new();\n'
            '    vs.push(Ok(1));\n'
            '    var ws: Vec<Result<i64, str>> = Vec.new();\n'
            '    ws.push(Ok(1));\n'
            '    println(vs == ws);\n'
            '    ws.push(Err("x"));\n'
            '    println(vs == ws);\n'
            '    val a = B(Some(1)); val b = B(Some(1));\n'
            '    val c = B(None);\n'
            '    println(a == b); println(a == c);\n'
            '}\n',
            ["true", "false", "true", "false"])


if __name__ == "__main__":
    unittest.main()
