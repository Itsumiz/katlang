#!/usr/bin/env python3
"""match as an expression: val x = match c { Color.Red => "red", ... };
Arms yield one type (i64 widens to f64, &mut T downgrades to &T),
exhaustiveness/duplicate/unreachable checking is shared with the
statement form, the scrutinee is evaluated once and never moved, an
owned value moved in any arm counts as moved after, and a borrow
yielded by an arm holds its loan like a plain &x initializer.
python3 -m unittest tests.test_matchexpr -v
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


class MatchExpr(unittest.TestCase):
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

    def test_enum_i64_str_bool(self):
        self.assert_run(
            '#strict\n'
            'enum Color { Red, Green, Blue }\n'
            'fn main() {\n'
            '    val c: Color = Color.Green;\n'
            '    val label = match c {\n'
            '        Color.Red => "red",\n'
            '        Color.Green => "green",\n'
            '        Color.Blue => "blue",\n'
            '    };\n'
            '    println(label);\n'
            '    println(match 7 { 0 => "zero", 7 => "seven",'
            ' _ => "other", });\n'
            '    println(match "go" { "go" => 1, _ => 0, });\n'
            '    println(match true { true => "y", false => "n", });\n'
            '    println(match c { Color.Red | Color.Green => "warm",'
            ' Color.Blue => "cool", });\n'
            '}\n',
            ["green", "seven", "1", "y", "warm"])

    def test_positions_return_arg_binop_if_nested(self):
        self.assert_run(
            '#strict\n'
            'fn pick(n: i64) -> str {\n'
            '    return match n { 0 => "zero", _ => "many", };\n'
            '}\n'
            'fn main() {\n'
            '    println(pick(0));\n'
            '    println(match 2 { 2 => 10, _ => 20, } + 1);\n'
            '    if match 3 { 3 => true, _ => false, } {\n'
            '        println("three");\n'
            '    }\n'
            '    println(match 1 {\n'
            '        1 => match 2 { 2 => "inner", _ => "x", },\n'
            '        _ => "outer",\n'
            '    });\n'
            '}\n',
            ["zero", "11", "three", "inner"])

    def test_widening_and_aggregate_arms(self):
        self.assert_run(
            '#strict\n'
            'struct Point { x: i64, y: i64 }\n'
            'fn main() {\n'
            '    val n = match true { true => 1, false => 2.5, };\n'
            '    println(n);\n'
            '    val p = match true {\n'
            '        true => Point { x: 3, y: 4 },\n'
            '        false => Point { x: 0, y: 0 },\n'
            '    };\n'
            '    println(p.x + p.y);\n'
            '    val xs = match 1 { 1 => [10, 20], _ => [0, 0], };\n'
            '    println(xs[0] + xs[1]);\n'
            '}\n',
            ["1.0", "7", "30"])

    def test_scrutinee_once_and_not_moved(self):
        self.assert_run(
            '#strict\n'
            'fn main() {\n'
            '    var t: str = "keep";\n'
            '    val u = match t { "keep" => "yes", _ => "no", };\n'
            '    println(t);\n'
            '    println(u);\n'
            '}\n',
            ["keep", "yes"])

    def test_arm_move_counts_after(self):
        self.assert_error(
            '#strict\n'
            'fn main() {\n'
            '    var s: str = "hi";\n'
            '    val t = match 1 { 1 => s, _ => "x", };\n'
            '    println(s);\n'
            '    println(t);\n'
            '}\n',
            "E_MOVE", "moved")

    def test_borrow_arm_holds_loan(self):
        self.assert_run(
            '#strict\n'
            'fn main() {\n'
            '    var s: str = "hi";\n'
            '    val r: &str = match 1 { 1 => &s, _ => &s, };\n'
            '    println(r);\n'
            '}\n',
            ["hi"])
        self.assert_error(
            '#strict\n'
            'fn main() {\n'
            '    var s: str = "hi";\n'
            '    val r: &str = match 1 { 1 => &s, _ => &s, };\n'
            '    s = "changed";\n'
            '    println(r);\n'
            '}\n',
            "E_BORROW", "borrowed")

    def test_type_mismatch_and_void_arm(self):
        self.assert_error(
            '#strict\n'
            'fn main() {\n'
            '    val x = match 1 { 1 => 1, _ => "s", };\n'
            '    println(x);\n'
            '}\n',
            "E_MATCH", "one type")
        self.assert_error(
            '#strict\n'
            'fn main() {\n'
            '    val x = match 1 { 1 => println("a"), _ => 2, };\n'
            '    println(x);\n'
            '}\n',
            "E_MATCH", "void")

    def test_exhaustiveness_shared(self):
        self.assert_error(
            '#strict\n'
            'enum Color { Red, Green, Blue }\n'
            'fn main() {\n'
            '    val x = match Color.Red { Color.Red => 1, };\n'
            '    println(x);\n'
            '}\n',
            "E_MATCH", "non-exhaustive")

    def test_arm_syntax_hints(self):
        self.assert_error(
            '#strict\n'
            'fn main() {\n'
            '    val x = match 1 { 1 => 1; _ => 2 };\n'
            '    println(x);\n'
            '}\n',
            "E_MATCH", "commas")
        self.assert_error(
            '#strict\n'
            'fn main() {\n'
            '    val x = match 1 { _ => { 1 } };\n'
            '    println(x);\n'
            '}\n',
            "E_MATCH", "not blocks")

    def test_nonstrict_gc_str_arms(self):
        self.assert_run(
            '#nonstrict\n'
            'fn main() {\n'
            '    var acc: str = "";\n'
            '    for i in 0..2000 {\n'
            '        acc = match i % 3 {\n'
            '            0 => acc + "a",\n'
            '            1 => acc + "b",\n'
            '            _ => acc + "c",\n'
            '        };\n'
            '    }\n'
            '    println(len(acc));\n'
            '}\n',
            ["2000"])

    def test_fmt_idempotent(self):
        src = ('#strict\n'
               'fn main() {\n'
               '    println(match 7 { 0 => "zero", _ => "other", });\n'
               '    val n = match 1 { 1 => 10, _ => 20, } + 1;\n'
               '    println(n);\n'
               '}\n')
        r = run_kat(["fmt"], src)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('        0 => "zero",\n', r.stdout)
        r2 = run_kat(["fmt"], r.stdout)
        self.assertEqual(r2.stdout, r.stdout)

    @unittest.skipUnless(shutil.which("node"), "node not available")
    def test_wasm(self):
        src = ('#nonstrict\n'
               'fn main() {\n'
               '    var s: str = "go";\n'
               '    println(match s + "!" {\n'
               '        "go!" => "matched",\n'
               '        _ => "no",\n'
               '    });\n'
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
            self.assertEqual(r.stdout.strip(), "matched")

    def test_borrow_of_temp_scrutinee_payload_rejected(self):
        # The fresh scrutinee drops when the match ends; a
        # borrow of its payload would dangle (was accepted,
        # C freed it under the borrow).
        self.assert_error(
            '#strict\n'
            'enum E { A(str), B }\n'
            'fn make() -> E { return E.A("payload xyz") }\n'
            'fn main() {\n'
            '    val fallback = "none"\n'
            '    val r = match make() {\n'
            '        E.A(x) => &x\n'
            '        E.B => &fallback\n'
            '    }\n'
            '    println(r)\n'
            '}\n',
            "E_BORROW", "escapes the match")

    def test_borrow_of_bound_scrutinee_payload_ok(self):
        self.assert_run(
            '#strict\n'
            'enum E { A(str), B }\n'
            'fn main() {\n'
            '    val e = E.A("outer payload")\n'
            '    val fallback = "none"\n'
            '    val r = match e {\n'
            '        E.A(x) => &x\n'
            '        E.B => &fallback\n'
            '    }\n'
            '    println(r)\n'
            '}\n',
            ["outer payload"])

    def test_alloc_gc_builtins_bind_inferred(self):
        # allocLive/gcPause* bound to an inferred val used to
        # emit `void` C (E_ICE_CODEGEN).
        self.assert_run(
            '#nonstrict\n'
            'fn main() {\n'
            '    val a = allocLive()\n'
            '    val b = gcLive()\n'
            '    val c = gcPauseAvgMs()\n'
            '    val d = gcPauseMaxMs()\n'
            '    val e = gcCollections()\n'
            '    println("{a} {b} {c} {d} {e}")\n'
            '}\n',
            ["0 0 0.0 0.0 0"])


if __name__ == "__main__":
    unittest.main()
