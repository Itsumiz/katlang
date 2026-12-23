#!/usr/bin/env python3
"""Slice 80: diverging branches do not poison the move join.

`if len(s) == 0 { return s } return s + "!"` was E_MOVE: the
if/match merge counted moves from every branch, including ones
that return/break/continue and never reach the code after.
Clean guard-clause code hit this constantly (stdlib workers
worked around it with s + ""). The merge is now divergence-
aware: only branches that can fall through contribute moves
and loans. A fall-through branch that moves still poisons,
exactly as before.
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = r'''fn consume(s: str) -> i64 { return len(s) }
fn guard(s: str) -> str {
    if len(s) == 0 { return s }
    return s + "!"
}
fn elseReturns(s: str, c: bool) -> i64 {
    if c { return consume(s) + 100 }
    else { return consume(s) }
}
fn elseIf(s: str, n: i64) -> i64 {
    if n == 0 { return consume(s) }
    else if n == 1 { return consume(s) + 10 }
    return consume(s) + 20
}
fn nested(s: str, a: bool, b: bool) -> i64 {
    if a {
        if b { return consume(s) }
        else { return consume(s) + 1 }
    }
    return consume(s) + 2
}
fn matchArm(s: str, n: i64) -> i64 {
    match n {
        0 => { return consume(s) }
        _ => println("fall")
    }
    return consume(s) + 5
}
fn panicBranch(s: str, c: bool) -> i64 {
    if c { panic(s) }
    return consume(s)
}
fn loopBreak() -> i64 {
    var total = 0
    var i = 0
    while i < 5 {
        val s = "x" + "y"
        if i == 3 { total += consume(s); break }
        total += len(s)
        i += 1
    }
    return total
}
fn loopContinue() -> i64 {
    var total = 0
    var i = 0
    while i < 4 {
        val s = "abc"
        i += 1
        if i == 2 { total += consume(s); continue }
        total += len(s)
    }
    return total
}
fn main() {
    println("[" + guard("") + "]")
    println(guard("hi"))
    println(elseReturns("abcd", true))
    println(elseReturns("abcd", false))
    println(elseIf("ab", 0))
    println(elseIf("ab", 1))
    println(elseIf("ab", 2))
    println(nested("abc", true, true))
    println(nested("abc", true, false))
    println(nested("abc", false, false))
    println(matchArm("ab", 0))
    println(matchArm("ab", 9))
    println(panicBranch("abcd", false))
    println(loopBreak())
    println(loopContinue())
}
'''
EXPECTED = ("[]\nhi!\n104\n4\n2\n12\n22\n3\n4\n5\n2\nfall\n7\n4\n"
            "8\n12\n")

NEGATIVES = [
    # Fall-through then-branch move still poisons the join.
    ('''fn consume(s: str) -> i64 { return len(s) }
fn f(s: str, c: bool) -> i64 {
    if c { val n = consume(s); println(n) }
    return consume(s)
}
fn main() { println(f("ab", true)) }
''', "use of moved value 's'"),
    # Fall-through else-branch move still poisons the join.
    ('''fn consume(s: str) -> i64 { return len(s) }
fn f(s: str, c: bool) -> i64 {
    if c { return 0 }
    else { val n = consume(s); println(n) }
    return consume(s)
}
fn main() { println(f("ab", false)) }
''', "use of moved value 's'"),
    # Fall-through match arm move still poisons the join.
    ('''fn consume(s: str) -> i64 { return len(s) }
fn f(s: str, n: i64) -> i64 {
    match n {
        0 => { val m = consume(s); println(m) }
        _ => println("x")
    }
    return consume(s)
}
fn main() { println(f("ab", 0)) }
''', "use of moved value 's'"),
    # Use after move inside the diverging branch itself.
    ('''fn consume(s: str) -> i64 { return len(s) }
fn f(s: str, c: bool) -> i64 {
    if c { val n = consume(s); return consume(s) + n }
    return 0
}
fn main() { println(f("ab", true)) }
''', "use of moved value 's'"),
    # Only one side of a nested if returns: outer branch can
    # fall through with s moved.
    ('''fn consume(s: str) -> i64 { return len(s) }
fn f(s: str, a: bool, b: bool) -> i64 {
    if a {
        if b { return consume(s) }
        val n = consume(s); println(n)
    }
    return consume(s)
}
fn main() { println(f("ab", true, false)) }
''', "use of moved value 's'"),
]


def build_and_run(src, td, target=None, cc=None):
    path = os.path.join(td, "prog.kat")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("#strict\n" + src)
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


class BranchMove80(unittest.TestCase):
    def test_c_clang_gcc_llvm_agree(self):
        for target, cc in cases():
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(PROG, td, target=target, cc=cc)
                self.assertEqual(r.returncode, 0,
                                 (target, cc, r.stdout, r.stderr))
                self.assertEqual(r.stdout, EXPECTED, (target, cc))

    def test_fallthrough_moves_still_rejected(self):
        for src, needle in NEGATIVES:
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "prog.kat")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write("#strict\n" + src)
                r = subprocess.run(KATC + ["check", path],
                                   capture_output=True, text=True,
                                   timeout=60, cwd=td)
                self.assertNotEqual(r.returncode, 0, src)
                self.assertIn("error[E_MOVE]", r.stderr, src)
                self.assertIn(needle, r.stderr, src)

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
            self.assertEqual(r.returncode, 0, r.stderr)
            exe = os.path.join(td, "prog_asan")
            r = subprocess.run(
                [gcc, "-std=c99", "-Wall", "-Wextra", "-Werror",
                 "-fsanitize=address,undefined", "-g",
                 c_path, "-o", exe, "-lm", "-lpthread"],
                capture_output=True, text=True, timeout=120, cwd=td)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run([exe], capture_output=True,
                               text=True, timeout=30, cwd=td,
                               stdin=subprocess.DEVNULL)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout, EXPECTED)


if __name__ == "__main__":
    unittest.main()
