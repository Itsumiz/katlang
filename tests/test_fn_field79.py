#!/usr/bin/env python3
"""Slice 79: fn-typed struct field call s.f(41) ICE'd C99.

Structlit fields are (name, expr) tuples in the AST, and
CodeGen.scan_fn_values only walked dicts/lists, so a bare fn
stored in a struct field never got its kat_fnvalue_* trampoline
emitted: the C compiler rejected the emitted code and katc
reported E_ICE_CODEGEN. LLVM's scan already walked tuples, so
LLVM ran the same program. The scan is tuple-aware now (the
trait-call scan for W_UNUSED_FN had the same blind spot), and a
fn used as a value counts as reachable, so W_UNUSED_FN no
longer fires for `val f = inc` / `S { f: inc }`.
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = """struct S { f: fn(i64) -> i64 }
struct Outer { inner: S }
struct Greeter { greet: fn(str) -> str }
fn inc(x: i64) -> i64 { return x + 1 }
fn dbl(x: i64) -> i64 { return x * 2 }
fn shout(s: str) -> str { return s + "!" }
fn make() -> S { return S { f: dbl } }
fn main() {
    val s = S { f: inc }
    println(s.f(41))
    val o = Outer { inner: S { f: inc } }
    println(o.inner.f(41))
    println(make().f(21))
    var m = S { f: inc }
    m.f = dbl
    println(m.f(21))
    val g = Greeter { greet: shout }
    println(g.greet("kaity"))
    var total = 0
    var i = 0
    while i < 1000 {
        val t = S { f: inc }
        total = total + t.f(i)
        i = i + 1
    }
    println(total)
}
"""
EXPECTED = "42\n42\n42\n42\nkaity!\n500500\n"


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


class FnField79(unittest.TestCase):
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
                self.assertEqual(r.stdout, EXPECTED, (target, cc))

    def test_fn_as_value_not_unused(self):
        src = ("#strict\n"
               "struct S { f: fn(i64) -> i64 }\n"
               "fn inc(x: i64) -> i64 { return x + 1 }\n"
               "fn dead(x: i64) -> i64 { return x }\n"
               "fn main() {\n"
               "    val s = S { f: inc }\n"
               "    println(s.f(41))\n"
               "}\n")
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "prog.kat")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(src)
            r = subprocess.run(KATC + ["check", path],
                               capture_output=True, text=True,
                               timeout=60, cwd=td)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertNotIn("unused fn 'inc'", r.stderr)
            # A genuinely dead fn still warns.
            self.assertIn("unused fn 'dead'", r.stderr)

    def test_asan_ubsan_gcc(self):
        gcc = shutil.which("gcc")
        if not gcc:
            self.skipTest("gcc unavailable")
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "prog.kat")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("#strict\n" + PROG)
            c_path = os.path.join(td, "prog.c")
            r = subprocess.run(
                KATC + ["build", path, "--target", "c",
                        "-o", c_path],
                capture_output=True, text=True, timeout=120, cwd=td)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            exe = os.path.join(td, "prog_asan")
            r = subprocess.run(
                [gcc, "-std=c99", "-Wall", "-Wextra", "-Werror",
                 "-fsanitize=address,undefined", "-g",
                 c_path, "-o", exe, "-lm", "-lpthread", "-ldl"],
                capture_output=True, text=True, timeout=180, cwd=td)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            r = subprocess.run([exe], capture_output=True,
                               text=True, timeout=30, cwd=td,
                               stdin=subprocess.DEVNULL)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(r.stdout, EXPECTED)


if __name__ == "__main__":
    unittest.main()
