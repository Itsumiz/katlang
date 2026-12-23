#!/usr/bin/env python3
"""Slice 118: [T; N] takeWhile/dropWhile/minBy/maxBy/sumBy.

Transform family landed in slice 116 but these five were a
pointed E_NAME while Vec had them. Now exact Vec semantics
on both backends: takeWhile/dropWhile -> fresh Vec<T>
(copy/str elements, str deep-copied, predicate stops at
the first false), minBy/maxBy -> Option<T> (copy/str
elements, i64/f64/bool/str/&str key, first wins ties, NaN
key never replaces the best), sumBy -> i64/f64 key sum
(any element, owned lent &T). Closure literal or
fn-typed value.
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = r'''struct Pt { pub x: i64, pub name: str }
fn lt4(x: i64) -> bool { return x < 4 }
fn sq(x: i64) -> i64 { return x * x }
fn keyOf(x: i64) -> f64 {
    if x == 2 { return 0.0 / 0.0 }
    return x.toF64()
}
fn mkArr() -> [i64; 3] { println(8); return [3, 1, 4] }
fn run() {
    val xs: [i64; 5] = [1, 2, 9, 3, 1]
    println(xs.takeWhile(|x| x < 4))
    println(xs.takeWhile(lt4))
    println(xs.dropWhile(|x| x < 4))
    println(xs.takeWhile(|x| x > 0))
    println(xs.takeWhile(|x| x > 100))
    println(xs.dropWhile(|x| x > 0))
    println(xs.dropWhile(|x| x > 100))
    println(xs.takeWhile(|x| {
        println(x); return x < 4 }))
    println(xs.dropWhile(|x| {
        println(x); return x < 4 }))
    val lim = 3
    println(xs.takeWhile(|x| x <= lim))
    println(xs.minBy(|x| x))
    println(xs.maxBy(|x| x))
    println(xs.minBy(|x| -x))
    println(xs.sumBy(|x| x * x))
    println(xs.sumBy(sq))
    println(xs.sumBy(|x| x.toF64() / 2.0))
    val f: fn(i64) -> i64 = sq
    println(xs.sumBy(f))
    val words: [str; 3] = ["pear", "fig", "plum"]
    println(words.minBy(|w| w.len()))
    println(words.maxBy(|w| w.len()))
    println(words.minBy(|w| w))
    println(words.maxBy(|w| w > "g"))
    println(words.takeWhile(|w| w.len() > 3))
    println(words.dropWhile(|w| w.len() > 3))
    var mutw: [str; 2] = ["aa", "b"]
    val taken = mutw.takeWhile(|w| w.len() > 0)
    mutw[0] = "zz"
    println(taken)
    println(mutw.minBy(|w| w.len()))
    val pts: [Pt; 3] = [Pt { x: 1, name: "a" },
                        Pt { x: 9, name: "bb" },
                        Pt { x: 5, name: "ccc" }]
    println(pts.sumBy(|pt| pt.x))
    println(pts.sumBy(|pt| pt.name.len()))
    val nan: [i64; 3] = [3, 2, 1]
    println(nan.minBy(keyOf))
    val nanFirst: [i64; 2] = [2, 1]
    println(nanFirst.minBy(keyOf))
    println(mkArr().takeWhile(|x| x < 4))
    println(mkArr().sumBy(|x| x))
    println((&xs).maxBy(|x| x))
    println(xs.sumBy(|x| x + lim))
}
fn main() {
    run()
    println(allocLive())
}
'''
EXPECTED = ('[1, 2]\n[1, 2]\n[9, 3, 1]\n[1, 2, 9, 3, 1]\n[]\n'
            '[]\n[1, 2, 9, 3, 1]\n1\n2\n9\n[1, 2]\n'
            '1\n2\n9\n[9, 3, 1]\n[1, 2]\n'
            'Some(1)\nSome(9)\nSome(9)\n96\n96\n8.0\n96\n'
            'Some("fig")\nSome("pear")\nSome("fig")\n'
            'Some("pear")\n["pear"]\n["fig", "plum"]\n'
            '["aa", "b"]\nSome("b")\n15\n6\nSome(1)\n'
            'Some(2)\n8\n[3, 1]\n8\n8\nSome(9)\n31\n0\n')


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


class ArrayBy118(unittest.TestCase):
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
            ("struct Pt { pub x: i64 }\n"
             "fn main() {\n"
             "    val xs: [Pt; 1] = [Pt { x: 1 }]\n"
             "    println(xs.takeWhile(|p| p.x > 0))\n}\n",
             "E_TYPE", "takeWhile needs a copy or str"),
            ("struct Pt { pub x: i64 }\n"
             "fn main() {\n"
             "    val xs: [Pt; 1] = [Pt { x: 1 }]\n"
             "    println(xs.minBy(|p| p.x))\n}\n",
             "E_TYPE", "minBy needs a copy or str"),
            ("fn main() {\n    val xs: [i64; 2] = [1, 2]\n"
             "    println(xs.minBy(|x| [x]))\n}\n",
             "E_TYPE", "minBy key must be i64/f64/bool/str"),
            ("fn main() {\n    val xs: [i64; 2] = [1, 2]\n"
             "    println(xs.sumBy(|x| x > 0))\n}\n",
             "E_TYPE", "sumBy key must be i64/f64"),
            ("fn main() {\n    val xs: [i64; 2] = [1, 2]\n"
             "    println(xs.dropWhile(|x| x))\n}\n",
             "E_TYPE", "closure returns bool, got i64"),
            ("fn main() {\n    val xs: [i64; 2] = [1, 2]\n"
             "    println(xs.sumBy())\n}\n",
             "E_ARITY", "takes 1 argument(s), got 0"),
            ("fn main() {\n    val xs: [i64; 2] = [1, 2]\n"
             "    println(xs.frobnicate())\n}\n",
             "E_NAME", "takeWhile/dropWhile/minBy/maxBy/sumBy"),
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
