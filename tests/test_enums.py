#!/usr/bin/env python3
"""Unit enums: enum Color { Red, Green }, values Color.Red. A copy
type (an i64 tag): equality + declaration-order comparison, variant
name via println/strOf/interpolation, usable in structs/arrays/fn
signatures/borrows. Payload variants are roadmap.
python3 -m unittest tests.test_enums -v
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


class Enums(unittest.TestCase):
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

    def test_basics_copy_and_order(self):
        self.assert_run(
            '#strict\n'
            'enum Color { Red, Green, Blue }\n'
            'fn pick(c: Color) -> Color {\n'
            '    if c == Color.Red { return Color.Green; }\n'
            '    return c;\n'
            '}\n'
            'fn main() {\n'
            '    var c: Color = Color.Red;\n'
            '    val d = pick(c);  // copy: c stays usable\n'
            '    println(d); println(c);\n'
            '    println(c < d); println(d <= Color.Green);\n'
            '    println(Color.Blue > Color.Green);\n'
            '    println(c != d); println("{c} {strOf(d)}");\n'
            '    c = Color.Blue; println(c);\n'
            '    for _i in 0..2 { val e: Color = c; println(e); }\n'
            '}\n',
            ["Green", "Red", "true", "true", "true", "true",
             "Red Green", "Blue", "Blue", "Blue"])

    def test_struct_array_borrow_swap(self):
        self.assert_run(
            '#strict\n'
            'enum Dir { North, East, South, West }\n'
            'struct Step { dir: Dir, n: i64 }\n'
            'fn turn(d: &mut Dir) { d = Dir.East; }\n'
            'fn show(d: &Dir) { println(d); }\n'
            'fn main() {\n'
            '    var d: Dir = Dir.North;\n'
            '    turn(&mut d); show(&d);\n'
            '    var xs: [Dir; 3] = [Dir.North, Dir.South, Dir.West];\n'
            '    for x in xs { print(x); print(" "); }\n'
            '    println("");\n'
            '    swap(xs[0], xs[2]); println(xs[0]);\n'
            '    val a: Step = Step { dir: Dir.South, n: 2 };\n'
            '    val b: Step = Step { dir: Dir.South, n: 2 };\n'
            '    println(a == b); println(a.dir);\n'
            '}\n',
            ["East", "North South West ", "West", "true", "South"])

    def test_nonstrict_and_shadow(self):
        self.assert_run(
            '#nonstrict\n'
            'enum Color { Red, Green }\n'
            'struct P { Red: i64 }\n'
            'fn main() {\n'
            '    var s = "";\n'
            '    for _i in 0..3 { s = strOf(Color.Red) + "!"; }\n'
            '    println(s);\n'
            '    val Color: P = P { Red: 42 };  // local shadows the type\n'
            '    println(Color.Red);\n'
            '}\n',
            ["Red!", "42"])

    def test_errors_are_pointed(self):
        self.assert_error(
            '#strict\nenum Color { Red, Green }\n'
            'fn main() { val c = Color.Gren; println(c); }\n',
            "E_NAME", "did you mean 'Green'?")
        self.assert_error(
            '#strict\nenum Color { Red }\n'
            'fn main() { val c = Color; println(c); }\n',
            "E_ENUM", "Color.Red")
        self.assert_error(
            '#strict\nenum Color { Red, Green }\n'
            'fn main() { Color.Red = Color.Green; }\n',
            "E_ASSIGN", "cannot assign to enum variant")
        self.assert_error(
            '#strict\nenum Color { Red }\n'
            'fn main() { println(Color.Red == 0); }\n',
            "E_TYPE", "cannot compare Color with i64")
        self.assert_error(
            '#strict\nenum Color { Red, Green }\n'
            'fn main() { println(Color.Red + Color.Green); }\n',
            "E_TYPE", "cannot apply '+' to Color and Color")
        self.assert_error(
            '#strict\nenum Color { Red, Red }\nfn main() {}\n',
            "E_REDECLARE", "duplicate variant 'Red'")
        self.assert_error(
            '#strict\nenum Color {}\nfn main() {}\n',
            "E_ENUM", "has no variants")
        self.assert_error(
            '#strict\nenum Color { Red }\n'
            'struct Color { x: i64 }\nfn main() {}\n',
            "E_REDECLARE", "duplicate struct Color")
        self.assert_error(
            '#strict\nenum Color { Red }\n'
            'fn main() { swap(Color.Red, Color.Red); }\n',
            "E_ASSIGN", "not enum variants")
        self.assert_error(
            '#strict\nenum Color { Red }\n'
            'fn main() { val c: Colour = Color.Red; println(c); }\n',
            "E_NAME", "unknown type 'Colour'")

    def test_fmt_and_example(self):
        src = ('#strict\nenum Color { Red, Green, Blue }\n'
               'fn main() { val c = Color.Green; println(c); }\n')
        r = run_kat(["fmt"], src)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("enum Color {\n    Red,\n    Green,\n    Blue\n}",
                      r.stdout)
        r2 = run_kat(["fmt"], r.stdout)
        self.assertEqual(r.stdout, r2.stdout)  # idempotent

    def test_wasm(self):
        src = ('#strict\nenum Color { Red, Green }\n'
               'fn main() { val c = Color.Green; println(c); '
               'println(c > Color.Red); }\n')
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
                ["node", os.path.join(ROOT, "examples", "run_wasm.mjs"),
                 wasm], capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(r.stdout.strip().splitlines(),
                             ["Green", "true"])


if __name__ == "__main__":
    unittest.main()
