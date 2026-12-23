#!/usr/bin/env python3
"""Slice 115: [T; N] isSorted/binarySearch/reverse/swap.

Vec had the order family since slice 32; fixed arrays got
read/search (111), aggregates (113) and predicates (114) but
not these, so sorting-adjacent code had to move into a Vec.
Now exact Vec semantics on both backends: sort() comparator
order (f64 total, NaN greatest and never binarySearch-found,
str lexicographic, Ord impls), leftmost binarySearch match,
probe borrowed, reverse/swap trade owned slots dropping
nothing and need a var receiver, swap bounds panic located.
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = r'''struct Pt { pub x: i64, pub name: str }
impl Ord for Pt {
    fn cmp(self, other: &Pt) -> i64 { return self.x - other.x }
}
fn run() {
    val ys: [i64; 4] = [1, 2, 2, 5]
    println(ys.isSorted())
    println(ys.binarySearch(2))
    println(ys.binarySearch(5))
    println(ys.binarySearch(4))
    println(ys.binarySearch(0))
    var xs: [i64; 3] = [3, 1, 2]
    println(xs.isSorted())
    xs.reverse()
    println("{xs[0]},{xs[1]},{xs[2]}")
    xs.swap(0, 2)
    println("{xs[0]},{xs[1]},{xs[2]}")
    xs.swap(1, 1)
    println(xs[1])
    val one: [i64; 1] = [7]
    println(one.isSorted())
    println(one.binarySearch(7))
    val fs: [f64; 3] = [1.0, 2.5, 2.5]
    println(fs.isSorted())
    println(fs.binarySearch(2.5))
    val nan = 0.0 / 0.0
    val withNan: [f64; 3] = [1.0, nan, 2.0]
    println(withNan.isSorted())
    val nanLast: [f64; 3] = [1.0, 2.0, nan]
    println(nanLast.isSorted())
    println(nanLast.binarySearch(nan))
    val ws: [str; 3] = ["apple", "fig", "plum"]
    println(ws.isSorted())
    println(ws.binarySearch("fig"))
    println(ws.binarySearch("fig" + ""))
    val bs: [bool; 3] = [false, true, true]
    println(bs.isSorted())
    println(bs.binarySearch(true))
    val pts: [Pt; 3] = [Pt { x: 1, name: "a" },
                        Pt { x: 5, name: "b" },
                        Pt { x: 9, name: "c" }]
    println(pts.isSorted())
    println(pts.binarySearch(Pt { x: 5, name: "b" }))
    var owned: [str; 3] = ["one" + "", "two" + "",
                           "three" + ""]
    owned.reverse()
    println("{owned[0]},{owned[2]}")
    owned.swap(0, 1)
    println("{owned[0]},{owned[1]}")
    println((&ys).isSorted())
    var throughMut: [i64; 2] = [2, 1]
    { val r = &mut throughMut
      r.reverse() }
    println(throughMut[0])
}
fn main() {
    run()
    println(allocLive())
}
'''
EXPECTED = ('true\nSome(1)\nSome(3)\nNone\nNone\nfalse\n'
            '2,1,3\n3,1,2\n1\ntrue\nSome(0)\ntrue\nSome(1)\n'
            'false\ntrue\nNone\ntrue\nSome(1)\nSome(1)\n'
            'true\nSome(1)\ntrue\nSome(1)\nthree,one\n'
            'two,three\ntrue\n1\n0\n')


def build_and_run(src, td, target=None, mode="#strict"):
    path = os.path.join(td, "prog.kat")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(mode + "\n" + src)
    exe = os.path.join(td, "prog")
    args = ["build", path, "-o", exe]
    if target:
        args += ["--target", target]
    env = dict(os.environ)
    env.pop("KAT_LINK", None)
    r = subprocess.run(KATC + args, capture_output=True,
                       text=True, timeout=120, cwd=td, env=env)
    if r.returncode != 0:
        return r
    return subprocess.run([exe], capture_output=True, text=True,
                          timeout=30, cwd=td, env=env,
                          stdin=subprocess.DEVNULL)


def check(src, td, mode="#strict"):
    path = os.path.join(td, "prog.kat")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(mode + "\n" + src)
    return subprocess.run(KATC + ["check", path],
                          capture_output=True, text=True,
                          timeout=60, cwd=td)


class ArrayOrder115(unittest.TestCase):
    def test_both_backends_strict(self):
        for target in (None, "llvm"):
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(PROG, td, target)
                self.assertEqual(r.returncode, 0,
                                 (target, r.stdout, r.stderr))
                self.assertEqual(r.stdout, EXPECTED, target)

    def test_nonstrict(self):
        for target in (None, "llvm"):
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(PROG, td, target,
                                  mode="#nonstrict")
                self.assertEqual(r.returncode, 0,
                                 (target, r.stdout, r.stderr))
                # allocLive differs under GC; body identical.
                self.assertTrue(
                    r.stdout.startswith(
                        EXPECTED.rsplit("\n", 2)[0] + "\n"),
                    (target, r.stdout))

    def test_swap_out_of_bounds_panics_located(self):
        src = ("fn main() {\n"
               "    var xs: [i64; 2] = [1, 2]\n"
               "    xs.swap(0, 5)\n"
               "}\n")
        for target in (None, "llvm"):
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(src, td, target)
                self.assertNotEqual(r.returncode, 0, target)
                self.assertIn("out of bounds",
                              r.stdout + r.stderr, target)

    def test_errors_pointed(self):
        cases = [
            # val receiver mutator
            ("fn main() { val xs = [2, 1]\n"
             "    xs.reverse() }", "E_IMMUTABLE"),
            ("fn main() { val xs = [2, 1]\n"
             "    xs.swap(0, 1) }", "E_IMMUTABLE"),
            # temporary receiver
            ("fn mk() -> [i64; 2] { return [2, 1] }\n"
             "fn main() { mk().reverse() }", "E_ASSIGN"),
            # shared borrow mutator
            ("fn main() { var xs = [2, 1]\n"
             "    val r = &xs\n"
             "    r.reverse() }", "E_BORROW"),
            # no Ord impl
            ("struct P { pub x: i64 }\n"
             "fn main() { val xs = [P { x: 1 }]\n"
             "    println(xs.isSorted()) }", "E_TYPE"),
            ("struct P { pub x: i64 }\n"
             "fn main() { val xs = [P { x: 1 }]\n"
             "    println(xs.binarySearch(P { x: 1 })) }",
             "E_TYPE"),
            # wrong arg types / arity
            ("fn main() { val xs = [1, 2]\n"
             "    println(xs.binarySearch(\"a\")) }", "E_TYPE"),
            ("fn main() { var xs = [1, 2]\n"
             "    xs.swap(0, \"a\") }", "E_TYPE"),
            ("fn main() { val xs = [1, 2]\n"
             "    println(xs.isSorted(1)) }", "E_ARITY"),
            ("fn main() { var xs = [1, 2]\n"
             "    xs.swap(0) }", "E_ARITY"),
        ]
        for src, code in cases:
            with tempfile.TemporaryDirectory() as td:
                r = check(src, td)
                self.assertNotEqual(r.returncode, 0, src)
                self.assertIn(code, r.stdout + r.stderr, src)


if __name__ == "__main__":
    unittest.main()
