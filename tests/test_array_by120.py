#!/usr/bin/env python3
"""Slice 120: [T; N] productBy/avgBy.

Arrays had minBy/maxBy/sumBy (118) but productBy/avgBy were
a pointed E_NAME while Vec had them. Now exact Vec semantics
on both backends: productBy -> i64 (defined wrap) / f64 key
product, avgBy -> Option<f64> incremental mean (i64 keys
widen, NaN poisons, 1e308 pair stays finite). Arrays are
N >= 1, so Vec's empty identity/None is guard-parity only.
Any element type, owned lent &T, closure literal or
fn-typed value, nothing allocated.
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = r'''struct Pt { pub x: i64, pub name: str }
fn dbl(x: i64) -> i64 { return x * 2 }
fn run() {
    val xs: [i64; 4] = [2, 3, 4, 5]
    println(xs.productBy(|x| x))
    println(xs.productBy(dbl))
    val f: fn(i64) -> i64 = dbl
    println(xs.productBy(f))
    println(xs.productBy(|x| x.toF64() / 2.0))
    println(xs.avgBy(|x| x))
    println(xs.avgBy(|x| x * x))
    println(xs.avgBy(|x| x.toF64() / 2.0))
    val one: [i64; 1] = [7]
    println(one.productBy(|x| x))
    println(one.avgBy(|x| x))
    val big: [i64; 2] = [9223372036854775807, 2]
    println(big.productBy(|x| x))
    val huge: [f64; 2] = [1e308, 1e308]
    println(huge.avgBy(|x| x))
    val nan: [f64; 2] = [1.0, 0.0 / 0.0]
    val na = nan.avgBy(|x| x)
    println(na.isSome() && na.unwrap() != na.unwrap())
    val pts: [Pt; 2] = [Pt { x: 3, name: "a" },
                        Pt { x: 7, name: "bb" }]
    println(pts.productBy(|p| p.x))
    println(pts.avgBy(|p| p.name.len()))
    println((&xs).productBy(|x| x))
    println((&xs).avgBy(|x| x))
    val lim = 10
    println(xs.productBy(|x| x + lim))
    println(xs.avgBy(|x| x + lim))
}
fn main() {
    run()
    println(allocLive())
}
'''
EXPECTED = '120\n1920\n1920\n7.5\nSome(3.5)\nSome(13.5)\nSome(1.75)\n7\nSome(7.0)\n-2\nSome(1e+308)\ntrue\n21\nSome(1.5)\n120\nSome(3.5)\n32760\nSome(13.5)\n0\n'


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


class ArrayBy120(unittest.TestCase):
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
             "    println(xs.productBy(|x| x > 0))\n}\n",
             "E_TYPE", "productBy key must be i64/f64"),
            ("fn main() {\n    val xs: [i64; 2] = [1, 2]\n"
             "    println(xs.avgBy(|x| \"s\"))\n}\n",
             "E_TYPE", "avgBy key must be i64/f64"),
            ("fn main() {\n    val xs: [i64; 2] = [1, 2]\n"
             "    println(xs.avgBy())\n}\n",
             "E_ARITY", "takes 1 argument(s), got 0"),
            ("fn main() {\n    val xs: [i64; 2] = [1, 2]\n"
             "    println(xs.frobnicate())\n}\n",
             "E_NAME",
             "minBy/maxBy/sumBy/productBy/avgBy"),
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
