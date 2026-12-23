#!/usr/bin/env python3
"""Slice 76: call arguments evaluate left to right on C99 too.

C leaves argument evaluation order unspecified and gcc evaluates
right to left, so before this slice `show(trace(1), trace(2))`
printed 2,1 under KAT_CC=gcc and 1,2 under clang/LLVM. The C
backend now spills multi-argument user/generic/method/trait/
closure/native-builtin/min-max calls into temps in source order
(named arguments: parameter order, since the checker reorders
them first -- same on LLVM). Collection builtin methods still
emit direct calls and keep C order (staged, INVARIANTS.md).
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = """fn trace(n: i64) -> i64 { println(n); return n }
fn show(a: i64, b: i64, c: i64) { println(a * 100 + b * 10 + c) }
fn sub(a: i64, b: i64) -> i64 { return a - b }
struct P { x: i64 }
impl P {
    fn add(self, a: i64, b: i64) -> i64 { return self.x + a + b }
}
trait Bump { fn bump(self, a: i64, b: i64) -> i64 }
impl Bump for P {
    fn bump(self, a: i64, b: i64) -> i64 { return self.x + a + b }
}
fn pick<T>(x: T, a: i64, b: i64) -> i64 { return a + b }
fn mkStr(n: i64) -> str { println(n); return "s" }
fn take2(a: str, b: i64) -> i64 { println(a); return b }
fn main() {
    show(trace(1), trace(2), trace(3))
    println(sub(b: trace(4), a: trace(5)))
    val p = P { x: 100 }
    println(p.add(trace(6), trace(7)))
    println(p.bump(trace(8), trace(9)))
    println(pick("x", trace(10), trace(11)))
    val f = |a: i64, b: i64| a - b
    println(f(trace(12), trace(13)))
    println(min(trace(14), trace(15)))
    println(max(trace(16), trace(17)))
    println(take2(mkStr(18), trace(19)))
    println(allocLive())
}
"""
# sub(b:, a:) evaluates in parameter order: a=trace(5) first.
EXPECTED = ("1\n2\n3\n123\n5\n4\n1\n6\n7\n113\n8\n9\n117\n"
            "10\n11\n21\n12\n13\n-1\n14\n15\n14\n16\n17\n17\n"
            "18\n19\ns\n19\n0\n")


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


class ArgOrder76(unittest.TestCase):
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
                self.assertEqual(r.stdout, EXPECTED, target)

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
