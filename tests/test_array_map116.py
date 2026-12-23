#!/usr/bin/env python3
"""Slice 116: [T; N] map/filter/fold/partitionPoint.

Order family landed in slice 115 but these four were a
pointed E_NAME while Vec had them. Now exact Vec semantics
on both backends: map -> fresh Vec<U> (owned return),
filter -> fresh Vec<T> (copy elements only, like Vec),
fold(init, |acc, x|) with acc moving through, owned
elements lent &T, partitionPoint binary-searches the
true->false boundary in O(log n) predicate calls.
Closure literal or fn-typed value; fold evaluates
receiver, closure, then init, like Vec.
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = r'''struct Pt { pub x: i64, pub name: str }
fn dbl(x: i64) -> i64 { return x * 2 }
fn big(x: i64) -> bool { return x > 2 }
fn add(a: i64, x: i64) -> i64 { return a + x }
fn mkInit() -> i64 { println(7); return 100 }
fn mkArr() -> [i64; 3] { println(8); return [3, 1, 4] }
fn run() {
    val xs: [i64; 5] = [10, -3, 30, -3, 40]
    println(xs.map(|x| x + 1))
    println(xs.map(dbl))
    val f: fn(i64) -> i64 = dbl
    println(xs.map(f))
    println(xs.filter(|x| x > 0))
    println(xs.filter(big))
    println(xs.filter(|x| x > 100))
    println(xs.fold(0, |a, x| a + x))
    println(xs.fold(0, add))
    println(xs.fold("", |a, x| a + "{x},"))
    val lim = 5
    println(xs.map(|x| x + lim))
    println(xs.filter(|x| x > lim))
    val sorted: [i64; 6] = [1, 2, 2, 5, 9, 9]
    println(sorted.partitionPoint(|x| x < 2))
    println(sorted.partitionPoint(|x| x <= 2))
    println(sorted.partitionPoint(|x| x < 0))
    println(sorted.partitionPoint(|x| x < 100))
    println(sorted.partitionPoint(|x| {
        println(x); return x < 5 }))
    val pts: [Pt; 3] = [Pt { x: 1, name: "a" },
                        Pt { x: 9, name: "bb" },
                        Pt { x: 5, name: "ccc" }]
    println(pts.map(|pt| pt.name + ""))
    println(pts.map(|pt| pt.x * pt.x))
    println(pts.fold("", |a, pt| a + pt.name))
    println(pts.partitionPoint(|pt| pt.x < 5))
    println(mkArr().map(|x| x * 10))
    println(mkArr().filter(|x| x > 2))
    println((&xs).map(|x| x))
    println(xs.fold(mkInit(), |a, x| a + x))
    val words: [str; 3] = ["pear", "fig", "plum"]
    println(words.map(|w| w.len()))
    println(words.fold(0, |a, w| a + w.len()))
    var mutarr: [i64; 3] = [5, 6, 5]
    mutarr[0] = 1
    println(mutarr.map(|x| x * 3))
    println(mutarr.fold(1, |a, x| a * x))
}
fn main() {
    run()
    println(allocLive())
}
'''
EXPECTED = ('[11, -2, 31, -2, 41]\n[20, -6, 60, -6, 80]\n'
            '[20, -6, 60, -6, 80]\n[10, 30, 40]\n'
            '[10, 30, 40]\n[]\n74\n74\n'
            '10,-3,30,-3,40,\n[15, 2, 35, 2, 45]\n'
            '[10, 30, 40]\n1\n3\n0\n6\n5\n2\n2\n3\n'
            '["a", "bb", "ccc"]\n[1, 81, 25]\nabbccc\n'
            '1\n8\n[30, 10, 40]\n8\n[3, 4]\n'
            '[10, -3, 30, -3, 40]\n7\n174\n[4, 3, 4]\n'
            '11\n[3, 18, 15]\n30\n0\n')


def build_and_run(src, td, target=None, mode="#strict", cc=None,
                  env_extra=None):
    path = os.path.join(td, "prog.kat")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(mode + "\n" + src)
    exe = os.path.join(td, "prog")
    args = ["build", path, "-o", exe]
    if target:
        args += ["--target", target]
    env = dict(os.environ)
    env.pop("KAT_LINK", None)
    if cc:
        env["KAT_CC"] = cc
    if env_extra:
        env.update(env_extra)
    r = subprocess.run(KATC + args, capture_output=True,
                       text=True, timeout=120, cwd=td, env=env)
    if r.returncode != 0:
        return r
    return subprocess.run([exe], capture_output=True, text=True,
                          timeout=30, cwd=td, env=env,
                          stdin=subprocess.DEVNULL)


def cases():
    out = [(None, None), ("llvm", None)]
    if shutil.which("gcc"):
        out.append((None, "gcc"))
    if shutil.which("clang"):
        out.append((None, "clang"))
    return out


class ArrayMap116(unittest.TestCase):
    def test_c_clang_gcc_llvm_agree(self):
        for target, cc in cases():
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(PROG, td, target=target, cc=cc)
                self.assertEqual(r.returncode, 0,
                                 (target, cc, r.stdout, r.stderr))
                self.assertEqual(r.stdout, EXPECTED, (target, cc))

    def test_nonstrict_gc_stress(self):
        for target, cc in cases():
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(
                    PROG, td, target=target, mode="#nonstrict",
                    cc=cc, env_extra={"KAT_GC_STRESS": "1"})
                self.assertEqual(r.returncode, 0,
                                 (target, cc, r.stdout, r.stderr))
                self.assertTrue(
                    r.stdout.startswith(
                        EXPECTED.rsplit("0\n", 1)[0]),
                    (target, cc, r.stdout))

    @unittest.skipUnless(shutil.which("gcc") or
                         shutil.which("cc"), "no C compiler")
    def test_asan_clean(self):
        with tempfile.TemporaryDirectory() as td:
            kat = os.path.join(td, "prog.kat")
            with open(kat, "w", encoding="utf-8") as f:
                f.write("#strict\n" + PROG)
            c = os.path.join(td, "prog.c")
            r = subprocess.run(
                KATC + ["build", kat, "--emit-c", c,
                        "-o", os.path.join(td, "prog")],
                capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            exe = os.path.join(td, "prog-asan")
            cc = shutil.which("gcc") or shutil.which("cc")
            r = subprocess.run(
                [cc, "-std=c99", "-Wall", "-Wextra", "-Werror",
                 "-fsanitize=address,undefined",
                 "-fno-sanitize-recover=all", "-g", c,
                 "-o", exe, "-lm", "-lpthread", "-ldl"],
                capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            env = dict(os.environ, ASAN_OPTIONS="detect_leaks=1")
            r = subprocess.run([exe], capture_output=True,
                               text=True, timeout=60, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout, EXPECTED)

    def test_pointed_errors(self):
        bad = [
            ("fn main() {\n    val xs: [i64; 2] = [1, 2]\n"
             "    println(xs.map(|x| { println(x) }))\n}\n",
             "E_TYPE", "map closure must return an owned"),
            ("fn main() {\n    val xs: [str; 2] = [\"a\", \"b\"]\n"
             "    println(xs.filter(|s| s.len() > 0))\n}\n",
             "E_TYPE", "filter needs a copy element type"),
            ("fn main() {\n    val xs: [i64; 2] = [1, 2]\n"
             "    println(xs.filter(|x| x))\n}\n",
             "E_TYPE", "closure returns bool, got i64"),
            ("fn main() {\n    val xs: [i64; 2] = [1, 2]\n"
             "    println(xs.partitionPoint(|x| x))\n}\n",
             "E_TYPE", "closure returns bool, got i64"),
            ("fn main() {\n    val xs: [i64; 2] = [1, 2]\n"
             "    println(xs.fold(0))\n}\n",
             "E_ARITY", "takes 2 argument(s), got 1"),
            ("fn main() {\n    val xs: [i64; 2] = [1, 2]\n"
             "    val n = 3\n"
             "    println(xs.fold(&n, |a, x| a + x))\n}\n",
             "E_TYPE", "fold accumulator must be an owned"),
            ("fn main() {\n    val xs: [i64; 2] = [1, 2]\n"
             "    println(xs.frobnicate())\n}\n",
             "E_NAME", "map/filter/fold/partitionPoint"),
        ]
        for src, code, frag in bad:
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "bad.kat")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write("#strict\n" + src)
                r = subprocess.run(
                    KATC + ["check", path], capture_output=True,
                    text=True, timeout=60, cwd=td)
                self.assertNotEqual(r.returncode, 0, src)
                self.assertIn(code, r.stderr, src)
                self.assertIn(frag, r.stderr, src)


if __name__ == "__main__":
    unittest.main()
