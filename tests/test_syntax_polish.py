#!/usr/bin/env python3
"""Syntax 10/10: optional semicolons, val/var only, auto-borrow,
impl methods, closures, match commas. #strict directive stays.
python3 -m unittest tests.test_syntax_polish -v
"""
import os, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]
def run_src(src, cmd="run"):
    for kw in ("parallel ", "select {", "spawn ", "println(", "val ", "var ", "for ", "xs.", "m.", "ch.", "p.", "c.", "total", "s +=", "select {", "parallel ", "out.", "d = ", "e = ", "v.", "grid.", "row.", "bump(" ):
        src = src.replace(" " + kw, "\n" + kw)
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as f: f.write(src)
        return subprocess.run(KATC + [cmd, path], capture_output=True, timeout=60)
class T(unittest.TestCase):
    def ok(self, src, expected):
        r = run_src(src)
        self.assertEqual(r.returncode, 0, f"{src}\n{r.stdout!r}\n{r.stderr!r}")
        self.assertEqual(r.stdout.decode().strip(), expected)
    def err(self, src, needle):
        r = run_src(src)
        self.assertNotEqual(r.returncode, 0, f"{src}\n{r.stdout!r}")
        self.assertIn(needle, r.stderr.decode())
    def test_no_semicolons(self):
        self.ok("#strict\nfn main() {\n val x = 41\n println(x + 1)\n}\n", "42")
    def test_semicolons_still_ok(self):
        self.ok("#strict\nfn main() { val x = 41; println(x + 1); }", "42")
    def test_same_line_needs_semicolon(self):
        self.err("#strict\nfn main() { var x = 1 x = 2 println(x) }", "newline or ';'")
    def test_assign_op_rejected(self):
        self.err("#strict\nfn main() { x := 1 println(x) }", "use var x =")
    def test_assign_op_in_decl_rejected(self):
        self.err("#strict\nfn main() { var x := 1 println(x) }", "one declaration story")
    def test_auto_borrow(self):
        self.ok("#strict\nfn greet(name: &str) -> i64 { return len(name) }\nfn main() { val who = \"kaity\" println(greet(who)) println(greet(&who)) }", "5\n5")
    def test_auto_borrow_generic(self):
        self.ok("#strict\nfn show<T>(x: &T) -> i64 { println(x); return 1 }\nfn main() { var n = 42 println(show(n)) }", "42\n1")
    def test_mut_borrow_stays_explicit(self):
        self.err("#strict\nfn bump(x: &mut i64) { x += 1 }\nfn main() { var n = 1; bump(n) println(n) }", "&mut")
    def test_methods(self):
        self.ok("#strict\nstruct Point { x: i64, y: i64 }\nimpl Point {\n fn dist2(self) -> i64 { return self.x * self.x + self.y * self.y }\n fn move_by(&mut self, dx: i64) { self.x += dx }\n fn origin() -> Point { return Point { x: 0, y: 0 } }\n}\nfn main() { var p = Point.origin() p.move_by(3) p.y = 4 println(p.dist2()) }", "25")
    def test_method_val_mut_reject(self):
        self.err("#strict\nstruct P { x: i64 }\nimpl P { fn bump(&mut self) { self.x += 1 } }\nfn main() { val p = P{x:1} p.bump() }", "val")
    def test_generic_method(self):
        self.ok("#strict\nstruct Pair<A, B> { first: A, second: B }\nimpl Pair<A, B> { fn swap(move self) -> Pair<B, A> { return Pair { first: self.second, second: self.first } } }\nfn main() { val q = Pair { first: 41, second: 1 } val r = q.swap() println(r.second + 1) }", "42")
    def test_enum_method(self):
        self.ok("#strict\nenum Color { Red, Green }\nimpl Color { fn label(self) -> str { return match self { Color.Red => \"red\", Color.Green => \"green\", } } }\nfn main() { println(Color.Red.label()) }", "red")
    def test_closure_store_call(self):
        self.ok("#strict\nfn main() { val add = |x: i64| x + 1 println(add(41)) }", "42")
    def test_closure_capture_borrow(self):
        self.ok("#strict\nfn main() { val base = 100 val f = |x: i64| x + base println(f(1)) }", "101")
    def test_closure_pass_fn_type(self):
        self.ok("#strict\nfn apply(f: fn(i64) -> i64, x: i64) -> i64 { return f(x) }\nfn main() { println(apply(|x| x * 2, 21)) }", "42")
    def test_closure_block(self):
        self.ok("#strict\nfn main() { val f = |x: i64| { var y = x + 1; return y * 2 } println(f(20)) }", "42")
    def test_closure_move_capture(self):
        self.ok("#strict\nfn main() { val s = \"hi\" val f = move || s println(f()) }", "hi")
    def test_closure_return_borrow_reject(self):
        self.err("#strict\nfn make() -> fn() -> str { val s = \"hi\"; return || s }\nfn main() { println(make()()) }", "borrowed capture")
    def test_vec_map_filter(self):
        self.ok("#strict\nfn main() { var xs: Vec<i64> = Vec.new() xs.push(1) xs.push(2) xs.push(3) val d = xs.map(|x| x * 2) println(d.get(2)) val e = xs.filter(|x| x % 2 == 1) println(e.len()) }", "6\n2")
    def test_match_commas_both(self):
        self.ok("#strict\nfn main() { val x = 1; match x { 1 => println(\"one\"), _ => println(\"other\"), } val y = match x { 1 => 10, _ => 20, } println(y) }", "one\n10")
    def test_old_snake_builtin_pointed(self):
        self.err("#strict\nfn main() { println(read_file(\"x\")) }",
                 "did you mean readFile? builtins are camelCase")
    def test_directive_still_required_style(self):
        self.ok("#nonstrict\nfn main() { println(42) }", "42")
if __name__ == "__main__": unittest.main()
