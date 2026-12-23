#!/usr/bin/env python3
"""Labeled loops: `outer: while/for ...` with `break outer` /
`continue outer` from nested loops, defer-aware, pointed errors."""
import os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

def run_src(src, cmd="run", extra=()):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as f: f.write(src)
        return subprocess.run(KATC + [cmd, path, *extra],
                              capture_output=True, text=True)

class LabeledLoops(unittest.TestCase):
    def test_break_outer_for(self):
        r = run_src("""
#strict
fn main() {
    var found = -1
    search: for i in 0..5 {
        for j in 0..5 {
            if i * j == 12 { found = i * 10 + j; break search }
        }
    }
    println(found)
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["34"])

    def test_continue_outer_for_runs_increment(self):
        r = run_src("""
#strict
fn main() {
    outer: for i in 0..3 {
        for j in 0..3 {
            if j == 1 { continue outer }
            println("{i},{j}")
        }
        println("unreached {i}")
    }
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["0,0", "1,0", "2,0"])

    def test_while_and_foreach_labels(self):
        r = run_src("""
#strict
fn main() {
    var n = 0
    rows: while n < 3 {
        n += 1
        val xs = [10, 20, 30]
        for x in xs {
            if x == 20 { continue rows }
            println("{n}:{x}")
        }
    }
    done: for x in [1, 2, 3] {
        for y in [4, 5] {
            if x + y == 7 { println("hit"); break done }
        }
    }
    println("end")
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(),
                         ["1:10", "2:10", "3:10", "hit", "end"])

    def test_defers_run_for_every_scope_jumped_over(self):
        r = run_src("""
#strict
fn main() {
    outer: for i in 0..3 {
        defer println("outer {i}")
        for j in 0..3 {
            defer println("inner {i},{j}")
            if i == 1 { break outer }
            continue outer
        }
    }
    println("done")
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        # continue outer: inner defer, then outer defer, next i.
        # break outer: same two defers, then out of both loops.
        self.assertEqual(r.stdout.splitlines(),
                         ["inner 0,0", "outer 0",
                          "inner 1,0", "outer 1", "done"])

    def test_label_reusable_after_loop_and_in_nonstrict(self):
        r = run_src("""
#nonstrict
fn main() {
    again: for i in 0..2 { if i == 1 { break again } println(i) }
    again: for i in 0..2 { if i == 1 { break again } println(i + 10) }
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["0", "10"])

    def test_unknown_label_is_pointed(self):
        r = run_src("""
#strict
fn main() {
    outer: for i in 0..3 {
        break nowhere
    }
}
""", cmd="check")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("E_CONTROL", r.stderr)
        self.assertIn("nowhere", r.stderr)
        self.assertIn("outer", r.stderr)  # active labels named

    def test_duplicate_nested_label_rejected(self):
        r = run_src("""
#strict
fn main() {
    same: for i in 0..3 {
        same: for j in 0..3 { break same }
    }
}
""", cmd="check")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("already used", r.stderr)

    def test_label_must_precede_loop(self):
        r = run_src("""
#strict
fn main() {
    notaloop: println("hi")
}
""", cmd="check")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("must precede a loop", r.stderr)

    def test_break_label_inside_closure_rejected(self):
        r = run_src("""
#strict
fn main() {
    outer: for i in 0..3 {
        val f = || { break outer }
        println(i)
    }
}
""", cmd="check")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("E_CONTROL", r.stderr)

    def test_fmt_keeps_label(self):
        src = ("#strict\nfn main() {\n    outer: for i in 0..3 {\n"
               "        if i == 1 { break outer }\n"
               "        println(i)\n    }\n}\n")
        r = run_src(src, cmd="fmt")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("outer: for i in 0..3 {", r.stdout)
        self.assertIn("break outer", r.stdout)
        r2 = run_src(r.stdout, cmd="fmt")
        self.assertEqual(r2.stdout, r.stdout)  # idempotent

if __name__ == "__main__":
    unittest.main()
