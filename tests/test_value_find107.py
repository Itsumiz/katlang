#!/usr/bin/env python3
"""Slice 107: value-form Vec.count/find/rfind/position/rposition.

xs.count(2) / xs.find(2) were E_TYPE (closure-only); only the
countOf/indexOf spellings matched by value. The argument type now
picks the form: a closure literal or fn-typed value is the
predicate form, anything else is an equality probe borrowed like
contains() (evaluated once, fresh owned drops after the statement,
&T accepted). count(v) is exactly countOf(v); find/rfind return
Option<T> (copy/str elements, like the predicate form),
position/rposition Option<i64> for any Eq element. NaN never
matches, as with ==.
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = r'''struct P { x: i64 }
impl Eq for P {
    fn eq(self, other: &P) -> bool { return self.x == other.x }
}
fn tap(n: i64) -> i64 {
    println(n)
    return n
}
fn mk() -> Vec<i64> {
    return [5, 6, 6]
}
fn isEven(x: i64) -> bool { return x % 2 == 0 }
fn run() {
    val xs: Vec<i64> = [1, 2, 2, 3, 2]
    println(xs.count(2))
    println(xs.count(9))
    println(xs.find(2).unwrapOr(-1))
    println(xs.find(9).unwrapOr(-1))
    println(xs.rfind(2).unwrapOr(-1))
    println(xs.position(2).unwrapOr(-1))
    println(xs.rposition(2).unwrapOr(-1))
    println(xs.position(9).unwrapOr(-1))
    println(xs.count(tap(2)))
    println(xs.find(tap(3)).unwrapOr(-1))
    println(mk().find(6).unwrapOr(-1))
    println(mk().count(6))
    val p: fn(i64) -> bool = |x| x % 2 == 0
    println(xs.count(p))
    println(xs.count(isEven))
    println(xs.find(p).unwrapOr(-1))
    println(xs.count(|x| x > 1))
    val words: Vec<str> = ["ana", "kaity", "ana"]
    println(words.count("ana"))
    println(words.find("kaity").unwrapOr("none"))
    println(words.rposition("ana").unwrapOr(-1))
    val want = "ana"
    println(words.count(&want))
    println(words.find("ka" + "ity").unwrapOr("none"))
    println(words.count("an" + "a"))
    val ps: Vec<P> = [P { x: 1 }, P { x: 2 }, P { x: 2 }]
    println(ps.count(P { x: 2 }))
    println(ps.position(P { x: 2 }).unwrapOr(-1))
    println(ps.rposition(P { x: 2 }).unwrapOr(-1))
    val fs: Vec<f64> = [1.5, 0.0 / 0.0]
    println(fs.count(0.0 / 0.0))
    println(fs.find(1.5).unwrapOr(-1.0))
    val empty: Vec<i64> = []
    println(empty.count(1))
    println(empty.find(1).unwrapOr(-1))
}
fn main() {
    run()
    println(allocLive())
}
'''
EXPECTED = '3\n0\n2\n-1\n2\n1\n4\n-1\n2\n3\n3\n3\n6\n2\n3\n3\n2\n4\n2\nkaity\n2\n2\nkaity\n2\n2\n1\n2\n0\n1.5\n0\n-1\n0\n'


def build_and_run(src, td, target=None, mode="#strict", cc=None):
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
    r = subprocess.run(KATC + args, capture_output=True,
                       text=True, timeout=120, cwd=td, env=env)
    if r.returncode != 0:
        return r
    return subprocess.run([exe], capture_output=True, text=True,
                          timeout=30, cwd=td,
                          stdin=subprocess.DEVNULL)


def cases():
    out = [(None, None), ("llvm", None)]
    if shutil.which("gcc"):
        out.append((None, "gcc"))
    if shutil.which("clang"):
        out.append((None, "clang"))
    return out



class ValueFind107(unittest.TestCase):
    def test_c_clang_gcc_llvm_agree(self):
        for target, cc in cases():
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(PROG, td, target=target, cc=cc)
                self.assertEqual(r.returncode, 0,
                                 (target, cc, r.stdout, r.stderr))
                self.assertEqual(r.stdout, EXPECTED, (target, cc))

    def test_nonstrict(self):
        for target, cc in cases():
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(PROG, td, target=target,
                                  mode="#nonstrict", cc=cc)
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
            ("fn main() {\n    val xs: Vec<i64> = [1]\n"
             "    println(xs.count(\"x\"))\n}\n",
             "E_TYPE", "or i64 value"),
            ("fn main() {\n    val xs: Vec<i64> = [1]\n"
             "    println(xs.find(true).unwrapOr(-1))\n}\n",
             "E_TYPE", "pass a closure"),
            ("fn main() {\n"
             "    val ms: Vec<Map<str, i64>> = [[\"a\": 1]]\n"
             "    val m: Map<str, i64> = [\"a\": 1]\n"
             "    println(ms.count(m))\n}\n",
             "E_TYPE", "impl Eq for Map<str,i64>"),
            ("struct P { x: i64 }\n"
             "impl Eq for P { fn eq(self, other: &P) -> bool "
             "{ return self.x == other.x } }\n"
             "fn main() {\n    val ps: Vec<P> = [P { x: 1 }]\n"
             "    println(ps.find(P { x: 1 })"
             ".unwrapOr(P { x: 0 }).x)\n}\n",
             "E_TYPE", "xs.position(value)"),
            ("fn main() {\n    val xs: Vec<i64> = [1]\n"
             "    val p: fn(str) -> bool = |s| true\n"
             "    println(xs.count(p))\n}\n",
             "E_TYPE", "or i64 value"),
        ]
        for src, code, needle in bad:
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "prog.kat")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write("#strict\n" + src)
                r = subprocess.run(KATC + ["check", path],
                                   capture_output=True, text=True,
                                   timeout=60, cwd=td)
                self.assertNotEqual(r.returncode, 0, src)
                self.assertIn(f"error[{code}]", r.stderr, src)
                self.assertIn(needle, r.stderr, src)


if __name__ == "__main__":
    unittest.main()
