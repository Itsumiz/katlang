#!/usr/bin/env python3
"""Slice 105: scalar method sugar + x.toString().

`(-5).abs()`, `(3.7).floor()`, `(5).toF64()`, `true.toString()`
were all E_NAME ("i64 is a builtin type and takes no impl; use a
free function") -- the first spelling Kotlin/Java/Go arrivals
reach for. Numeric builtins are now callable as methods with the
receiver first (x.min(y) is min(x, y)), and x.toString() is
strOf(x) on every receiver strOf accepts. Both desugar in the
checker to the existing builtin call, so C99 and LLVM inherit
identical semantics. A user method, fn-typed field, or trait
signature of the same name wins; ?. keeps its Option desugar
(opt?.toString() is Option<str>, not strOf(opt)).
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = r'''struct P { x: i64, y: i64 }
struct Q { toString: fn(i64) -> i64 }
struct R { x: i64 }
impl R { fn toString(self) -> str { return "custom" } }
fn inc(x: i64) -> i64 { return x + 1 }
fn show<T: Display>(v: T) -> str { return v.toString() }
fn run() {
    println((-5).abs())
    println((5).toF64())
    println((3.7).toI64())
    println((3.7).floor())
    println((3.2).ceil())
    println((3.5).round())
    println((3.9).trunc())
    println((16.0).sqrt())
    println((-2.5).abs())
    println((3).min(7))
    println((3).max(7))
    println((3.5).min(2.5))
    println(true.toString())
    println("hi".toString())
    println((255).toString())
    println((1.5).toString())
    var v: Vec<i64> = [1, 2]
    println(v.toString())
    println(v)
    println(Some(3).toString())
    println(P { x: 1, y: 2 }.toString())
    println(["a": 1].toString())
    println([1, 2].toString())
    var q = Q { toString: inc }
    println(q.toString(41))
    println(R { x: 1 }.toString())
    println(show(9))
    val o: Option<i64> = Some(4)
    println(o?.toString())
    val n: Option<i64> = None
    println(n?.toString())
    println("x=" + (42).toString())
    println((-2.5).abs().toString())
    val s = "kept"
    println(s.toString())
    println(s)
}
fn main() {
    run()
    println(allocLive())
}
'''
EXPECTED = ("5\n5.0\n3\n3.0\n4.0\n4.0\n3.0\n4.0\n2.5\n3\n7\n2.5\n"
            "true\nhi\n255\n1.5\n[1, 2]\n[1, 2]\nSome(3)\n"
            "P { x: 1, y: 2 }\n[\"a\": 1]\n[1, 2]\n42\ncustom\n9\n"
            "Some(\"4\")\nNone\nx=42\n2.5\nkept\nkept\n0\n")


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


class ScalarMethods105(unittest.TestCase):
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
            ("fn main() { println((5).toString(1)) }\n",
             "E_ARITY", "i64.toString takes 0 argument(s)"),
            ("fn main() { println((5).min()) }\n",
             "E_ARITY", "value.min(other)"),
            ("fn main() { println((5).floor(2)) }\n",
             "E_ARITY", "i64.floor takes 0 argument(s)"),
            ("fn main() { println(true.abs()) }\n",
             "E_NAME", "bool methods: clone, display, toString"),
            ("fn main() { println((5).toStrng()) }\n",
             "E_NAME", "did you mean 'toString'?"),
            ("fn main() { println((5).min(\"x\")) }\n",
             "E_KAT", "min needs numbers, got str"),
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
