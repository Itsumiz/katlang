#!/usr/bin/env python3
"""Slice 96: C99 evaluates collection calls and lit+strOf once,
left to right.

Three C99-only divergences from LLVM, found probing slice 76's
staged remainder:

- Collection builtin methods emitted direct C calls, so gcc
  evaluated `xs.insert(trace(1), trace(99))` right to left
  (99 before 1); clang and LLVM went left to right. Receiver
  then arguments now spill in source order (sequenced_call)
  for the fallthrough methods and the get/getOr/resize/fill
  special paths, and those paths generate key/size before
  default/fill so hoisted temps keep source order too.
- `"k" + strOf(trace(2))` ran trace twice: the concat code
  generated the right operand first (hoisting strOf(...) into
  a statement temp), then the literal+strOf fusion regenerated
  the argument inline and dropped the temp unused. The fusion
  is now decided before either operand is generated.
- `println(ms.getOr(k, &fallback))` with an aggregate element
  ICE'd: show_value dereferenced the &T result a second time
  after gen_value had already read through it.
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = """fn trace(n: i64) -> i64 { println(n); return n }
fn mkStr(n: i64) -> str { println(n); return "s" }
fn run() {
    println("k" + strOf(trace(1)))
    var xs: Vec<i64> = [10, 20, 30]
    xs.insert(trace(1), trace(99))
    println(xs)
    xs.set(trace(0), trace(7))
    xs.swap(trace(0), trace(1))
    println(xs)
    var m: Map<str, i64> = [:]
    m.set("k" + strOf(trace(2)), trace(3))
    println(m.getOr("k" + strOf(trace(4)), trace(5)))
    var ms: Map<str, Vec<i64>> = [:]
    ms.set("a", [1])
    val fallback: Vec<i64> = [9]
    println(ms.getOr(mkStr(trace(6)), &fallback))
    var ws: Vec<str> = ["x"]
    ws.resize(trace(3), mkStr(trace(8)))
    println(ws)
    var grid: Vec<Vec<i64>> = [[1], [2]]
    grid[trace(1)].insert(trace(0), trace(42))
    println(grid)
}
fn main() {
    run()
    println(allocLive())
}
"""
EXPECTED = ("1\nk1\n1\n99\n[10, 99, 20, 30]\n0\n7\n0\n1\n"
            "[99, 7, 20, 30]\n2\n3\n4\n5\n5\n6\n6\n[9]\n"
            "3\n8\n8\n[\"x\", \"s\", \"s\"]\n1\n0\n42\n"
            "[[1], [42, 2]]\n0\n")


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


class EvalOrder96(unittest.TestCase):
    def test_c_clang_gcc_llvm_agree(self):
        cases = [(None, None), ("llvm", None)]
        if shutil.which("gcc"):
            cases.append((None, "gcc"))
        if shutil.which("clang"):
            cases.append((None, "clang"))
        for target, cc in cases:
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(PROG, td, target=target, cc=cc)
                self.assertEqual(r.returncode, 0,
                                 (target, cc, r.stdout, r.stderr))
                self.assertEqual(r.stdout, EXPECTED, (target, cc))

    def test_nonstrict(self):
        for target in (None, "llvm"):
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(PROG, td, target=target,
                                  mode="#nonstrict")
                self.assertEqual(r.returncode, 0,
                                 (target, r.stdout, r.stderr))
                # allocLive under GC counts registry entries
                # not yet collected (LLVM), so only the
                # evaluation-order output must agree.
                self.assertTrue(
                    r.stdout.startswith(EXPECTED[:-2]),
                    (target, r.stdout))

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
