#!/usr/bin/env python3
"""Slice 47: LLVM Vec rotateLeft/rotateRight/shuffle/resize/fill.

These were the last Vec methods missing from the LLVM backend:
any program using them got a pointed E_TOOLCHAIN there while
C99 ran it. Now both backends agree byte for byte: rotate wraps
modulo len (negative = other way, huge n included, empty and
singleton no-ops, owned elements trade slots), shuffle is
Fisher-Yates over randomI64 (permutation only is asserted --
the seed is time/pid), resize grows with per-slot copies
(str deep-copied, refcounted copies retained, value borrowed
and still usable, fresh value dropped after the statement),
shrinks dropping the tail, n < 0 empties, huge n panics
"out of memory" instead of wrapping the allocation, and fill
replaces every slot the same way (old elements dropped, an
aliasing value copied before the loop). Ownership is proven
by allocLive() returning to 0 after the scope on #strict,
plus an ASan/UBSan run of the emitted C99.
"""
import os, shutil, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

BODY = """fn main() {
    var xs: Vec<i64> = [1, 2, 3, 4]
    xs.rotateLeft(1)
    println(xs.get(0))
    xs.rotateRight(-2)
    println(xs.get(0))
    xs.rotateLeft(9223372036854775807)
    println(xs.get(0))
    xs.rotateRight(4)
    println(xs.get(0))
    xs.resize(6, 9)
    println(xs.len())
    println(xs.sum())
    println(xs.capacity())
    xs.resize(6, 0)
    println(xs.get(5))
    xs.resize(2, 0)
    println(xs.len())
    xs.fill(7)
    println(xs.sum())
    xs.resize(-3, 1)
    println(xs.len())
    var ws: Vec<str> = ["a", "bb", "ccc"]
    ws.rotateLeft(2)
    println(ws.join(","))
    val v = "x" + "y"
    ws.fill(v)
    println(v)
    ws.set(0, "z")
    println(ws.get(1))
    ws.resize(5, "q" + "r")
    println(ws.join(","))
    ws.resize(1, "s")
    println(ws.join(","))
    var e: Vec<i64> = Vec.new()
    e.shuffle()
    e.rotateLeft(3)
    e.fill(5)
    e.resize(3, 4)
    println(e.sum())
    var big: Vec<i64> = [1, 2, 3, 4, 5, 6, 7, 8]
    big.shuffle()
    println(big.len())
    println(big.sum())
    big.sort()
    println(big.get(0))
    println(big.get(7))
    println("done")
}
"""
EXPECTED = ("2\n4\n3\n3\n6\n28\n8\n9\n2\n14\n0\n"
            "ccc,a,bb\nxy\nxy\nz,xy,xy,qr,qr\nz\n"
            "12\n8\n36\n1\n8\ndone\n")

# #strict ownership: handle/fn/str elements through
# resize/fill, struct rotate/shuffle, bool and
# Option<Mutex> fills. allocLive must return to 0.
OWNERSHIP = """struct P { name: str, hp: i64 }
fn probe() -> i64 {
    var ms: Vec<Mutex<i64>> = Vec.new()
    val m = mutex<i64>(41)
    ms.resize(3, m)
    ms.get(1).lock { d => println(d) }
    ms.fill(m)
    ms.resize(1, m)
    println(ms.len())
    var fs: Vec<fn(i64) -> i64> = Vec.new()
    val inc = |x: i64| -> i64 { return x + 1 }
    fs.resize(2, inc)
    println(fs.get(0)(10))
    fs.fill(inc)
    println(fs.get(1)(20))
    var ps: Vec<P> = Vec.new()
    ps.push(P { name: "a", hp: 1 })
    ps.push(P { name: "bb", hp: 2 })
    ps.push(P { name: "ccc", hp: 3 })
    ps.rotateRight(1)
    println(ps.get(0).name)
    ps.shuffle()
    println(ps.get(0).hp + ps.get(1).hp + ps.get(2).hp)
    var bs: Vec<bool> = [true, false]
    bs.resize(4, true)
    bs.fill(false)
    println(bs.get(3))
    var os: Vec<Option<Mutex<i64>>> = Vec.new()
    os.resize(2, Some(m))
    os.fill(None)
    println(os.get(0).isNone())
    var ws: Vec<str> = ["a", "bb"]
    ws.fill(ws.get(0) + "")
    println(ws.join(","))
    ws.resize(4, ws.get(1) + "")
    println(ws.join(","))
    return 0
}
fn main() {
    println(probe())
    println(allocLive())
}
"""
OWNERSHIP_EXPECTED = ("41\n1\n11\n21\nccc\n6\nfalse\ntrue\n"
                      "a,a\na,a,a,a\n0\n0\n")

HUGE = """fn main() {
    var xs: Vec<i64> = [1]
    xs.resize(2305843009213693952, 0)
    println(xs.len())
}
"""


def build_and_run(src, target):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as f:
            f.write(src)
        exe = os.path.join(td, "prog")
        args = ["build", path, "-o", exe]
        if target:
            args += ["--target", target]
        r = subprocess.run(KATC + args, capture_output=True,
                           text=True, timeout=120, cwd=td)
        if r.returncode != 0:
            return r
        return subprocess.run([exe], capture_output=True,
                              text=True, timeout=60, cwd=td,
                              stdin=subprocess.DEVNULL)


class LlvmVecMethods47(unittest.TestCase):
    def test_methods_match_c99(self):
        for mode in ("#strict", "#nonstrict"):
            for target in (None, "llvm"):
                with self.subTest(mode=mode,
                                  target=target or "c99"):
                    r = build_and_run(mode + "\n" + BODY,
                                      target)
                    self.assertEqual(r.returncode, 0,
                                     r.stdout + r.stderr)
                    self.assertEqual(r.stdout, EXPECTED)

    def test_ownership_alloc_live_flat_strict(self):
        for target in (None, "llvm"):
            with self.subTest(target=target or "c99"):
                r = build_and_run("#strict\n" + OWNERSHIP,
                                  target)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                self.assertEqual(r.stdout,
                                 OWNERSHIP_EXPECTED)

    def test_huge_resize_panics_cleanly(self):
        for mode in ("#strict", "#nonstrict"):
            for target in (None, "llvm"):
                with self.subTest(mode=mode,
                                  target=target or "c99"):
                    r = build_and_run(mode + "\n" + HUGE,
                                      target)
                    self.assertEqual(r.returncode, 101,
                                     r.stdout + r.stderr)
                    self.assertIn("out of memory",
                                  r.stdout + r.stderr)

    @unittest.skipUnless(shutil.which("gcc")
                         or shutil.which("cc"),
                         "no C compiler for sanitizer gate")
    def test_ownership_asan_ubsan_c99(self):
        with tempfile.TemporaryDirectory() as td:
            kat = os.path.join(td, "prog.kat")
            with open(kat, "w", encoding="utf-8") as f:
                f.write("#strict\n" + OWNERSHIP)
            c = os.path.join(td, "prog.c")
            r = subprocess.run(
                KATC + ["build", kat, "--emit-c", c,
                        "-o", os.path.join(td, "prog")],
                capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            exe = os.path.join(td, "prog-asan")
            cc = shutil.which("gcc") or shutil.which("cc")
            r = subprocess.run(
                [cc, "-std=c99", "-Wall", "-Wextra",
                 "-Werror", "-fsanitize=address,undefined",
                 "-fno-sanitize-recover=all", "-g", c,
                 "-o", exe, "-lm", "-lpthread", "-ldl"],
                capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            env = dict(os.environ,
                       ASAN_OPTIONS="detect_leaks=1")
            r = subprocess.run([exe], capture_output=True,
                               text=True, timeout=120, env=env)
            self.assertEqual(r.returncode, 0,
                             r.stdout + r.stderr)
            self.assertEqual(r.stdout, OWNERSHIP_EXPECTED)


if __name__ == "__main__":
    unittest.main()
