#!/usr/bin/env python3
"""Slice 89: formatter spacing before `(` / `[`.

kat fmt ate the space after operators, separators and keywords:
`return[]`, `return[:]`, `bool =(a) ||(b)`, `f((1),(2))`,
`in[1, 2]`, `==(1)` (reported by the stdlib loop). A group or
list opening now takes a space after those, and still hugs a
callee/indexee (`f(x)`, `xs[0]`, `Some([1])`) or a prefix
(`!(a)`, `-(a)`). Formatting stays idempotent and the formatted
program still compiles and runs identically.
"""
import os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

SRC = """#strict
fn f(a: i64, b: i64) -> i64 { return a + b }
fn id<T>(x: T) -> T { return x }
fn empty() -> Vec<i64> { return [] }
fn blank() -> Map<str, i64> { return [:] }
fn main() {
    val a = true
    val b = false
    val x: bool = (a) || (b)
    val y = (1 + 2) * 3
    val p = f((1), (2))
    val q = [[1], [2]]
    val u = (1) + (2)
    val v = -(1)
    val w = !(a)
    for n in [1, 2] { println(n) }
    println(x)
    println(y + p + q.len() + u + v + empty().len() + blank().len())
    println(w)
    println(a == (true))
    println(id<i64>(5))
    println(a > (false))
}
"""

EXPECTED_LINES = [
    "    return []",
    "    return [:]",
    "    val x: bool = (a) || (b)",
    "    val y = (1 + 2) * 3",
    "    val p = f((1), (2))",
    "    val q = [[1], [2]]",
    "    val u = (1) + (2)",
    "    val v = -(1)",
    "    val w = !(a)",
    "    for n in [1, 2] {",
    "    println(a == (true))",
    "fn id<T>(x: T) -> T {",
    "    println(id<i64>(5))",
    "    println(a > (false))",
]


def fmt(path):
    r = subprocess.run(KATC + ["fmt", path], capture_output=True,
                       text=True, cwd=ROOT)
    assert r.returncode == 0, r.stderr
    return r.stdout


class FmtSpacing89(unittest.TestCase):
    def test_spacing_and_idempotence(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.kat")
            with open(p, "w") as fh:
                fh.write(SRC)
            once = fmt(p)
            for line in EXPECTED_LINES:
                self.assertIn(line, once)
            for eaten in ("return[]", "return[:]", "=(a)", "||(b)",
                          "((1),(2))", "in[1", "==(true)"):
                self.assertNotIn(eaten, once)
            with open(p, "w") as fh:
                fh.write(once)
            self.assertEqual(fmt(p), once)

    def test_formatted_program_runs(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.kat")
            with open(p, "w") as fh:
                fh.write(SRC)
            formatted = fmt(p)
            with open(p, "w") as fh:
                fh.write(formatted)
            exe = os.path.join(d, "a")
            r = subprocess.run(KATC + ["build", p, "-o", exe],
                               capture_output=True, text=True, cwd=ROOT)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run([exe], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout, "1\n2\ntrue\n16\nfalse\ntrue\n5\ntrue\n")


if __name__ == "__main__":
    unittest.main()
