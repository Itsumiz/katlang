#!/usr/bin/env python3
"""Slice 113: [T; N] aggregates min/max/sum/product/avg.

Fixed arrays got read/search in slice 111 but aggregates were
still a pointed E_NAME while Vec had them. Now min/max
(i64/f64/str -> Option<T>, first element wins, strict
improvement only, so a leading NaN sticks and later NaNs are
ignored; str winner deep-copied so it outlives the array),
sum/product (i64 wrapping / f64) and avg (Option<f64>,
incremental mean, no sum overflow) work on [T; N] with exact
Vec semantics on both backends. Option return even though
[T; 0] cannot be declared, so swapping Vec/array just works.
Also fixes LLVM Vec<str>.min()/max() aliasing the element
pointer (C deep-copied; the Option dangled after Vec drop).
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = r'''fn mkWords() -> [str; 3] {
    println(99)
    return ["pear" + "", "fig" + "", "plum" + ""]
}
fn pick() -> str {
    val m = mkWords().min() else "none"
    return m
}
fn vecPick() -> str {
    val xs: Vec<str> = ["pear" + "", "fig" + ""]
    val m = xs.min() else "none"
    return m
}
fn run() {
    val xs: [i64; 5] = [10, -3, 30, -3, 40]
    println(xs.min())
    println(xs.max())
    println(xs.sum())
    println(xs.product())
    println(xs.avg())
    val one: [i64; 1] = [42]
    println(one.min())
    println(one.avg())
    val fs: [f64; 3] = [1.5, 2.5, -1.0]
    println(fs.min())
    println(fs.max())
    println(fs.sum())
    println(fs.product())
    println(fs.avg())
    val nanFirst: [f64; 3] = [0.0 / 0.0, 1.0, 2.0]
    println((nanFirst.min() else 1.0) != (nanFirst.min() else 1.0))
    println((nanFirst.max() else 1.0) != (nanFirst.max() else 1.0))
    val nanLater: [f64; 3] = [2.0, 0.0 / 0.0, 1.0]
    println(nanLater.min())
    println(nanLater.max())
    val words: [str; 3] = ["pear", "fig", "plum"]
    println(words.min())
    println(words.max())
    println(pick())
    println(vecPick())
    val empty: Vec<str> = []
    println(empty.min())
    val big: [i64; 2] = [9223372036854775807, 1]
    println(big.sum())
    println(big.product())
    val huge: [i64; 2] = [9223372036854775807, 9223372036854775807]
    println(huge.avg())
    println((&xs).sum())
    var mutarr: [i64; 3] = [5, 6, 5]
    mutarr[0] = 1
    println(mutarr.min())
    println(mutarr.sum())
}
fn main() {
    run()
    println(allocLive())
}
'''
EXPECTED = ('Some(-3)\nSome(40)\n74\n108000\nSome(14.8)\n'
            'Some(42)\nSome(42.0)\nSome(-1.0)\nSome(2.5)\n3.0\n'
            '-3.75\nSome(1.0)\ntrue\ntrue\nSome(1.0)\n'
            'Some(2.0)\nSome("fig")\nSome("plum")\n99\nfig\nfig\n'
            'None\n-9223372036854775808\n9223372036854775807\n'
            'Some(9.223372037e+18)\n74\nSome(1)\n12\n0\n')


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


class ArrayAgg113(unittest.TestCase):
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
            ("fn main() {\n    val xs: [bool; 2] = [true, false]\n"
             "    println(xs.sum())\n}\n",
             "E_TYPE", "needs i64/f64 elements, got bool"),
            ("fn main() {\n    val xs: [bool; 2] = [true, false]\n"
             "    println(xs.min())\n}\n",
             "E_TYPE", "needs i64/f64/str elements, got bool"),
            ("struct N { score: i64 }\n"
             "fn main() {\n"
             "    val xs: [N; 1] = [N { score: 1 }]\n"
             "    println(xs.max())\n}\n",
             "E_TYPE", "needs i64/f64/str elements, got N"),
            ("fn main() {\n    val xs: [i64; 2] = [1, 2]\n"
             "    println(xs.min(1))\n}\n",
             "E_ARITY", "takes 0 argument(s), got 1"),
            ("fn main() {\n    val xs: [i64; 2] = [1, 2]\n"
             "    println(xs.frobnicate())\n}\n",
             "E_NAME", "min/max/sum/product/avg"),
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
