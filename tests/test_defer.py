#!/usr/bin/env python3
"""defer: scope-exit cleanup, LIFO, on fallthrough/return/break/
continue; by-reference reads; #strict pinning of owned vars."""
import os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

def run_src(src, cmd="run", extra=()):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as f: f.write(src)
        return subprocess.run(KATC + [cmd, path, *extra],
                              capture_output=True, text=True)

class Defer(unittest.TestCase):
    def test_lifo_and_fallthrough(self):
        r = run_src("""
fn main() {
    defer println("a");
    defer println("b");
    println("body");
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["body", "b", "a"])

    def test_return_inner_scopes_first(self):
        r = run_src("""
fn f(n: i64) -> i64 {
    defer println("fn");
    if n > 0 {
        defer println("inner");
        return n * 2;
    }
    return 0;
}
fn main() { println(f(21)); println(f(0)); }
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(),
                         ["inner", "fn", "42", "fn", "0"])

    def test_return_value_computed_before_defers(self):
        r = run_src("""
fn f() -> i64 {
    var x = 10;
    defer x = 99;
    return x;
}
fn main() { println(f()); }
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["10"])

    def test_break_continue_and_per_iteration(self):
        r = run_src("""
fn main() {
    for i in 0..5 {
        defer println(i);
        if i == 1 { continue; }
        if i == 3 { break; }
        println("body");
    }
    println("done");
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(),
                         ["body", "0", "1", "body", "2", "3", "done"])

    def test_while_and_foreach(self):
        r = run_src("""
fn main() {
    var xs = [1, 2, 3];
    for x in xs {
        defer println(x);
        if x == 2 { break; }
    }
    var i = 0;
    while i < 10 {
        defer println(i);
        i += 1;
        if i == 2 { break; }
    }
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["1", "2", "1", "2"])

    def test_by_reference_and_shadowing(self):
        # Deferred read sees the value at scope exit, and a shadowing
        # inner declaration must not rebind the defer's names.
        r = run_src("""
fn main() {
    var x = 1;
    {
        defer println(x);
        x = 2;
        var x = 99;
        println(x);
    }
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["99", "2"])

    def test_shadowed_return_still_reaches_outer(self):
        r = run_src("""
fn f() -> i64 {
    var x = 7;
    defer println(x);
    {
        var x = 99;
        println(x);
        return x;
    }
}
fn main() { println(f()); }
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["99", "7", "99"])

    def test_assign_defer(self):
        r = run_src("""
fn main() {
    var x = 1;
    {
        defer x = 5;
        println(x);
    }
    println(x);
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["1", "5"])

    def test_strict_owned_var_stays_usable_until_exit(self):
        # The deferred move has not run yet: reading s meanwhile is
        # fine, and the defer consumes it at scope exit.
        r = run_src("""
#strict
fn take(s: str) { println(s); }
fn main() {
    var s = "hi";
    defer take(s);
    println(s);
    println("body");
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["hi", "body", "hi"])

    def test_strict_move_of_pinned_var_is_error(self):
        r = run_src("""
#strict
fn take(s: str) { println(s); }
fn main() {
    var s = "hi";
    defer take(s);
    var t = s;
    println(t);
}
""")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("E_MOVE", r.stderr)
        self.assertIn("defer", r.stderr)

    def test_strict_return_of_pinned_var_is_error(self):
        r = run_src("""
#strict
fn f() -> str {
    var s = "hi";
    defer println(s);
    return s;
}
fn main() { println(f()); }
""")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("E_MOVE", r.stderr)

    def test_pin_ends_with_scope(self):
        # Defer inside a branch pins only until that branch exits;
        # moving after the if is fine.
        r = run_src("""
#strict
fn take(s: str) { println(s); }
fn main() {
    var s = "hi";
    if true {
        defer println("branch");
    }
    take(s);
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["branch", "hi"])

    def test_nonstrict_aliasing(self):
        r = run_src("""
#nonstrict
fn main() {
    var s = "a";
    defer println(s);
    s = "b";
    println(s);
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["b", "b"])

    def test_defer_needs_call_or_assign(self):
        for bad in ("defer var x = 1;", "defer return;",
                    "defer defer println(1);",
                    "defer if true { println(1); }"):
            r = run_src(f"fn main() {{ {bad} }}", cmd="check")
            self.assertNotEqual(r.returncode, 0, bad)
            self.assertIn("defer needs a call or assignment", r.stderr)

    def test_defer_unknown_name_pointed(self):
        r = run_src("fn main() { defer println(nope); }", cmd="check")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("unknown name 'nope'", r.stderr)

    def test_defer_is_keyword(self):
        r = run_src("fn main() { var defer = 1; println(defer); }",
                    cmd="check")
        self.assertNotEqual(r.returncode, 0)

    def test_example(self):
        r = subprocess.run(
            KATC + ["run", os.path.join(ROOT, "examples", "defer.kat")],
            capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = r.stdout.splitlines()
        self.assertEqual(lines[:3], ["start", "inner", "inner scope done"])
        self.assertEqual(lines[-2:], ["cleaning up", "main done"])

class DeferReceiverPin(unittest.TestCase):
    # Regression: stmt_referenced_vars skipped a call's callee, so a
    # method receiver in a defer (defer p.take(), defer
    # println(v.len())) was never pinned and the owner could be moved
    # (consumed a second time) before the defer ran at scope exit.
    HDR = """
#strict
struct P { s: str }
impl P {
    fn take(move self) { println(self.s); }
    fn show(self) { println(self.s); }
}
"""

    def test_defer_move_self_then_move_is_error(self):
        r = run_src(self.HDR + """
fn main() {
    val p = P { s: "hi" };
    defer p.take();
    p.take();
}
""", cmd="check")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("E_MOVE", r.stderr)
        self.assertIn("defer", r.stderr)

    def test_defer_move_self_twice_is_error(self):
        r = run_src(self.HDR + """
fn main() {
    val p = P { s: "hi" };
    defer p.take();
    defer p.take();
}
""", cmd="check")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("E_MOVE", r.stderr)

    def test_defer_borrow_method_then_move_is_error(self):
        r = run_src(self.HDR + """
fn main() {
    val p = P { s: "hi" };
    defer p.show();
    p.take();
}
""", cmd="check")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("E_MOVE", r.stderr)

    def test_defer_nested_receiver_then_move_is_error(self):
        r = run_src("""
#strict
fn main() {
    var v: Vec<i64> = Vec.new();
    v.push(1);
    defer println(v.len());
    var w = v;
    println(w.len());
}
""", cmd="check")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("E_MOVE", r.stderr)

    def test_defer_move_self_read_before_exit_ok(self):
        # Same as a plain deferred move: reading meanwhile is fine,
        # the defer consumes it at scope exit.
        r = run_src(self.HDR + """
fn main() {
    val p = P { s: "hi" };
    defer p.take();
    println(p.s);
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["hi", "hi"])

    def test_defer_move_self_nonstrict_unchanged(self):
        r = run_src("""
#nonstrict
struct P { s: str }
impl P {
    fn take(move self) { println(self.s); }
}
fn main() {
    val p = P { s: "hi" };
    defer p.take();
    p.take();
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["hi", "hi"])

if __name__ == "__main__":
    unittest.main()
