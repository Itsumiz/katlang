#!/usr/bin/env python3
"""String ordering (< <= > >=, byte-wise lexicographic like Rust/Go)
and swap(a, b) — exchange two mutable places of the same type, the
#strict way to reorder owned array elements/fields without a
partial move through a temporary.
python3 -m unittest tests.test_string_order_swap -v
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = os.path.join(ROOT, "katc.py")


def run_src(src):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as f:
            f.write(src)
        return subprocess.run([sys.executable, KATC, "run", path],
                              capture_output=True, text=True, timeout=60)


class StringOrder(unittest.TestCase):
    def assert_run(self, src, expected):
        r = run_src(src)
        self.assertEqual(r.returncode, 0, f"{src}\n{r.stdout}\n{r.stderr}")
        self.assertEqual(r.stdout.strip().splitlines(), expected)

    def test_ordering(self):
        self.assert_run(
            '#strict\nfn main() {\n'
            '    println("abc" < "abd"); println("abc" <= "abc");\n'
            '    println("b" > "a"); println("a" >= "b");\n'
            '    println("" < "a"); println("abc" < "abcd");\n'
            '    println("Z" < "a"); println("é" > "z");\n'
            '    println("same" >= "same"); println("same" > "same");\n'
            '}\n',
            ["true", "true", "true", "false", "true",
             "true", "true", "true", "true", "false"])

    def test_ordering_ref_operands(self):
        self.assert_run(
            '#strict\n'
            'fn lt(a: &str, b: &str) -> bool { return a < b; }\n'
            'fn main() {\n'
            '    var s: str = "mango"; var m: str = "melon";\n'
            '    println(lt(&s, &m)); println(s > "apple");\n'
            '}\n',
            ["true", "true"])

    def test_ordering_type_error(self):
        r = run_src('#strict\nfn main() { println("a" < 1); }\n')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("cannot apply '<' to str and i64", r.stderr)


class Swap(unittest.TestCase):
    def assert_run(self, src, expected):
        r = run_src(src)
        self.assertEqual(r.returncode, 0, f"{src}\n{r.stdout}\n{r.stderr}")
        self.assertEqual(r.stdout.strip().splitlines(), expected)

    def assert_rejected(self, src, needle):
        r = run_src(src)
        self.assertNotEqual(r.returncode, 0, f"{src}\n{r.stdout}")
        self.assertIn(needle, r.stderr)

    def test_sort_strings_strict(self):
        self.assert_run(
            '#strict\nfn main() {\n'
            '    var xs: [str; 4] = ["pear", "apple", "kiwi", "banana"];\n'
            '    var i = 0;\n'
            '    while i < 4 {\n'
            '        var j = 0;\n'
            '        while j + 1 < 4 - i {\n'
            '            if xs[j] > xs[j + 1] { swap(xs[j], xs[j + 1]); }\n'
            '            j += 1;\n'
            '        }\n'
            '        i += 1;\n'
            '    }\n'
            '    for x in xs { println(x); }\n'
            '}\n',
            ["apple", "banana", "kiwi", "pear"])

    def test_swap_places(self):
        self.assert_run(
            '#strict\n'
            'struct P { x: i64, s: str }\n'
            'fn flip(r: &mut i64, s: &mut i64) { swap(r, s); }\n'
            'fn main() {\n'
            '    var a = 1; var b = 2; flip(&mut a, &mut b);\n'
            '    println(a); println(b);\n'
            '    var p: P = P { x: 1, s: "one" };\n'
            '    var q: P = P { x: 2, s: "two" };\n'
            '    swap(p, q); println(p.s); println(q.s);\n'
            '    swap(p.x, q.x); println(p.x);\n'
            '    var xs: [i64; 2] = [1, 2]; var ys: [i64; 2] = [3, 4];\n'
            '    swap(xs, ys); println(xs[0]); println(ys[1]);\n'
            '    swap(xs[0], xs[0]); println(xs[0]);\n'
            '}\n',
            ["2", "1", "two", "one", "1", "3", "2", "3"])

    def test_swap_nonstrict(self):
        self.assert_run(
            '#nonstrict\nfn main() {\n'
            '    var xs: [str; 2] = ["b", "a"];\n'
            '    swap(xs[0], xs[1]); println(xs[0]);\n'
            '}\n',
            ["a"])

    def test_swap_rejections(self):
        self.assert_rejected(
            '#strict\nfn main() { val a = 1; var b = 2; swap(a, b); }\n',
            "val (immutable)")
        self.assert_rejected(
            '#strict\nfn main() { var a = 1; var s: str = "x";'
            ' swap(a, s); }\n',
            "same type")
        self.assert_rejected(
            '#strict\nfn main() { var a = 1; swap(a, 2); }\n',
            "mutable places")
        self.assert_rejected(
            '#strict\nfn main() { var xs: [str; 2] = ["b", "a"];'
            ' val r: &[str; 2] = &xs; swap(xs[0], xs[1]);'
            ' println(len(r)); }\n',
            "while it is borrowed")
        self.assert_rejected(
            '#strict\nstruct P { s: &str }\n'
            'fn main() { var a: str = "x";'
            ' var p: P = P { s: &a }; var q: P = P { s: &a };'
            ' swap(p, q); }\n',
            "contain a borrow")
        self.assert_rejected(
            '#strict\nfn main() { var a = 1; swap(a); }\n',
            "swap takes 2 arguments")


@unittest.skipUnless(shutil.which("node") and shutil.which("clang"),
                     "needs node + clang for wasm")
class TestOrderSwapWasm(unittest.TestCase):
    def test_wasm_matches_native(self):
        src = ('#strict\nfn main() {\n'
               '    var xs: [str; 3] = ["pear", "apple", "kiwi"];\n'
               '    if xs[0] > xs[1] { swap(xs[0], xs[1]); }\n'
               '    if xs[1] > xs[2] { swap(xs[1], xs[2]); }\n'
               '    if xs[0] > xs[1] { swap(xs[0], xs[1]); }\n'
               '    for x in xs { println(x); }\n'
               '    println("abc" < "abd");\n}\n')
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "prog.kat")
            w = os.path.join(d, "prog.wasm")
            with open(p, "w") as f:
                f.write(src)
            r = subprocess.run([sys.executable, KATC, "build", p,
                                "--target", "wasm", "-o", w],
                               capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            harness = os.path.join(ROOT, "examples", "run_wasm.mjs")
            r = subprocess.run(["node", harness, w],
                               capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout.split(),
                             ["apple", "kiwi", "pear", "true"])


if __name__ == "__main__":
    unittest.main()
