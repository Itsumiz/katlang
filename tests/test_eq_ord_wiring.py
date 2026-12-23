#!/usr/bin/env python3
"""Slice 32: Eq/Ord trait wiring.

impl Eq drives ==/!= (overriding structural equality, nested in
Vec/fields/payloads/Option), impl Ord drives < <= > >= and
Vec.sort/isSorted/binarySearch; contains/indexOf/countOf/dedup/
startsWith/endsWith accept Eq elements. Both backends, identical
output, allocLive flat in #strict (fresh operands/probes drop),
impl fns reachable (no W_UNUSED_FN) when only wiring calls them.
python3 -m unittest tests.test_eq_ord_wiring -v
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

CORE = """#strict
struct P { x: i64, name: str }
impl Eq for P { fn eq(self, other: &P) -> bool { return self.x == other.x } }
impl Ord for P { fn cmp(self, other: &P) -> i64 { return self.x - other.x } }
struct Wrap { p: P, tag: i64 }
enum Shape { Dot, Box(P) }
impl Ord for Shape { fn cmp(self, other: &Shape) -> i64 { return 1 } }
enum Color { Red, Green, Blue }
impl Eq for Color { fn eq(self, other: &Color) -> bool { return true } }
impl Ord for Color { fn cmp(self, other: &Color) -> i64 { return 0 - 1 } }
struct Pair<A, B> { a: A, b: B }
impl Eq for Pair<A, B> {
  fn eq(self, other: &Pair<A, B>) -> bool { return self.a == other.a }
}
fn same<T: Eq>(a: &T, b: &T) -> bool { return a == b }
fn before<T: Ord>(a: &T, b: &T) -> bool { return a < b }
fn mk(x: i64) -> P { return P(x, "n{x}") }
fn main() {
  val g1 = mk(1)
  val g2 = mk(1)
  val g3 = mk(2)
  println(same(&g1, &g2))
  println(before(&g1, &g3))
  var v: Vec<P> = [mk(3), mk(1), mk(2)]
  var w: Vec<P> = [mk(3), mk(1), mk(2)]
  println(v == w)
  println(Wrap(mk(1), 9) == Wrap(mk(1), 9))
  println(Shape.Box(mk(1)) == Shape.Box(mk(1)))
  println(Shape.Dot < Shape.Box(mk(1)))
  println(Color.Red == Color.Blue)
  println(Color.Red < Color.Blue)
  println(Pair { a: 1, b: "x" } == Pair { a: 1, b: "y" })
  val some: Option<P> = Some(mk(5))
  val some2: Option<P> = Some(mk(5))
  println(some == some2)
  println(v.contains(g3))
  println(g3.x)
  println(v.indexOf(mk(2)))
  println(v.countOf(mk(1)))
  v.sort()
  println(v.isSorted())
  println(v[0].name + v[1].name + v[2].name)
  println(v.binarySearch(mk(2)).unwrap())
  println(v.binarySearch(mk(9)).isNone())
  println(v.startsWith([mk(1)]))
  println(v.endsWith([mk(3), mk(9)]))
  var dup: Vec<P> = [mk(1), mk(1), mk(2)]
  dup.dedup()
  println(len(dup))
  var xs: Vec<i64> = [3, 1, 1, 2]
  println(xs.isSorted())
  xs.sort()
  xs.dedup()
  println(xs.binarySearch(2).unwrap())
  println(len(xs))
  var i = 0
  var hits = 0
  while i < 200 {
    if mk(1) == mk(1) { hits += 1 }
    if v.contains(mk(1)) { hits += 1 }
    i += 1
  }
  println(hits)
}
"""

NONSTRICT = """#nonstrict
struct P { x: i64, name: str }
impl Eq for P { fn eq(self, other: &P) -> bool { return self.x == other.x } }
impl Ord for P { fn cmp(self, other: &P) -> i64 { return self.x - other.x } }
fn main() {
  var v: Vec<P> = [P(3, "c"), P(1, "a"), P(2, "d")]
  v.sort()
  println(v[0].name + v[1].name + v[2].name)
  println(v.binarySearch(P(9, "z")).isNone())
  println(P(1, "a") != P(2, "a"))
  println(P(2, "a") >= P(2, "b"))
}
"""

WIDE = """#strict
struct Wide { a: i64, b: i64, c: i64, d: i64, e: i64, f: i64, g: i64, h: i64, i: i64, name: str }
impl Ord for Wide { fn cmp(self, other: &Wide) -> i64 { return self.a - other.a } }
fn mk(a: i64) -> Wide { return Wide(a, a, a, a, a, a, a, a, a, "w{a}") }
fn main() {
  var v: Vec<Wide> = [mk(5), mk(1), mk(4), mk(2), mk(3)]
  v.sort()
  println(v[0].name + v[4].name)
  println(v.isSorted())
}
"""


class EqOrdWiring(unittest.TestCase):
    def build(self, td, src, target=None):
        kat = os.path.join(td, "prog.kat")
        with open(kat, "w", encoding="utf-8") as f:
            f.write(src)
        exe = os.path.join(td, "prog" + (target or "c"))
        cmd = KATC + ["build", kat, "-o", exe]
        if target:
            if not shutil.which("clang"):
                self.skipTest("clang not available")
            cmd += ["--target", target]
        r = subprocess.run(cmd, capture_output=True, text=True,
                           timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("W_UNUSED_FN", r.stderr)
        return exe

    def run_both(self, src, expected):
        with tempfile.TemporaryDirectory() as td:
            outs = []
            for target in (None, "llvm"):
                exe = self.build(td, src, target)
                r = subprocess.run([exe], capture_output=True,
                                   text=True, timeout=60)
                self.assertEqual(r.returncode, 0, r.stderr)
                outs.append(r.stdout)
            self.assertEqual(outs[0], outs[1])
            self.assertEqual(outs[0], expected)

    def test_core_both_backends(self):
        self.run_both(CORE, (
            "true\ntrue\ntrue\ntrue\ntrue\nfalse\ntrue\ntrue\n"
            "true\ntrue\ntrue\n2\n2\n1\ntrue\nn1n2n3\n1\ntrue\n"
            "true\nfalse\n2\nfalse\n1\n3\n400\n"))

    def test_nonstrict(self):
        self.run_both(NONSTRICT, "adc\ntrue\ntrue\ntrue\n")

    def test_wide_struct_sort(self):
        # Element > 64 bytes: C sort temp is heap-allocated.
        self.run_both(WIDE, "w1w5\ntrue\n")

    def test_no_ord_hint(self):
        with tempfile.TemporaryDirectory() as td:
            kat = os.path.join(td, "prog.kat")
            with open(kat, "w", encoding="utf-8") as f:
                f.write("#strict\nstruct P { x: i64 }\n"
                        "fn main() { val a = P(1)\n"
                        "  val b = P(2)\n  println(a < b) }\n")
            r = subprocess.run(KATC + ["check", kat],
                               capture_output=True, text=True,
                               timeout=120)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("impl Ord for P", r.stderr)
            self.assertIn("E_TYPE", r.stderr)

    def test_no_eq_for_contains_hint(self):
        with tempfile.TemporaryDirectory() as td:
            kat = os.path.join(td, "prog.kat")
            with open(kat, "w", encoding="utf-8") as f:
                f.write("#strict\n"
                        "struct P { x: i64, f: fn(i64) -> i64 }\n"
                        "fn main() {\n"
                        "  var v: Vec<P> = [P(1, |x| x)]\n"
                        "  println(v.contains(P(1, |x| x))) }\n")
            r = subprocess.run(KATC + ["check", kat],
                               capture_output=True, text=True,
                               timeout=120)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("impl Eq for P", r.stderr)


if __name__ == "__main__":
    unittest.main()
