#!/usr/bin/env python3
"""Slice 92: str.isEmpty() and str.lines().

Vec/Map/Chan all had isEmpty(); str was the odd one out, so
empty checks read `s.len() == 0`. And lines() had to be faked
with split("\\n") plus trailing-empty cleanup at every call
site -- exactly the workaround-looking code in file-reading
programs. Both are pure str helpers, so they work as methods
(receiver borrowed, never moved) and as free calls, like
split/join. lines() has Rust semantics: split at \\n or \\r\\n,
no final empty line for a trailing newline, "" has zero
lines, a lone \\r not before \\n stays in the line.
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = r'''fn show(label: str, s: str) {
    val ls = s.lines()
    println(label + " n=" + strOf(ls.len()) +
            " empty=" + strOf(s.isEmpty()))
    for i in 0..ls.len() {
        println("  [" + ls[i] + "]")
    }
}
fn main() {
    show("empty", "")
    show("one", "hello")
    show("trail", "a\nb\n")
    show("notrail", "a\nb")
    show("blankmid", "a\n\nb")
    show("crlf", "a\r\nb\r\n")
    val lc = "a\r".lines()
    println("lonecr n=" + strOf(lc.len()) + " len=" +
            strOf(lc[0].len()) + " byte=" + strOf(byteAt(lc[0], 1)))
    show("justnl", "\n")
    show("twonl", "\n\n")
    println(isEmpty(""))
    println(isEmpty("x"))
    println(lines("x\ny").len())
    println("  ".trim().isEmpty())
    println(("a" + "b").isEmpty())
    println("p\nq\n".lines().join("+"))
    for line in "one\ntwo\nthree".lines() {
        println(line)
    }
}
'''
EXPECTED = (
    "empty n=0 empty=true\n"
    "one n=1 empty=false\n  [hello]\n"
    "trail n=2 empty=false\n  [a]\n  [b]\n"
    "notrail n=2 empty=false\n  [a]\n  [b]\n"
    "blankmid n=3 empty=false\n  [a]\n  []\n  [b]\n"
    "crlf n=2 empty=false\n  [a]\n  [b]\n"
    "lonecr n=1 len=2 byte=13\n"
    "justnl n=1 empty=false\n  []\n"
    "twonl n=2 empty=false\n  []\n  []\n"
    "true\nfalse\n2\ntrue\nfalse\np+q\n"
    "one\ntwo\nthree\n")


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


class StrLines92(unittest.TestCase):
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

    def test_strict_no_leak(self):
        # Fresh owned receivers/args drop after the statement
        # on both backends (split/join leaked these on C99
        # before slice 92; lines/isEmpty never may).
        prog = r'''fn main() {
    println(split(" a,b ".trim(), ",").len())
    println(join(split("a,b", ","), " ".trim()))
    println(" a\nb ".trim().lines().len())
    println("  ".trim().isEmpty())
    println(isEmpty("  ".trim()))
    for line in "one\ntwo".lines() { println(line) }
    println(allocLive())
}
'''
        for target, cc in cases():
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(prog, td, target=target, cc=cc)
                self.assertEqual(r.returncode, 0,
                                 (target, cc, r.stdout, r.stderr))
                self.assertEqual(
                    r.stdout, "2\nab\n2\ntrue\ntrue\none\ntwo\n0\n",
                    (target, cc))

    def test_pointed_errors(self):
        bad = [
            ('println("".lines(1))', "E_ARITY",
             "str.lines takes 0 argument(s)"),
            ('println("".isEmpty(1))', "E_ARITY",
             "str.isEmpty takes 0 argument(s)"),
            ("println(lines(3))", "E_TYPE", "lines wants str, got i64"),
            ("println(isEmpty(3))", "E_TYPE",
             "isEmpty wants str, got i64"),
            ('println("".is_empty())', "E_NAME",
             "did you mean 'isEmpty'?"),
            ('println(is_empty(""))', "E_NAME",
             "did you mean isEmpty?"),
        ]
        for stmt, code, needle in bad:
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "prog.kat")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write("#strict\nfn main() {\n    " + stmt +
                             "\n}\n")
                r = subprocess.run(KATC + ["check", path],
                                   capture_output=True, text=True,
                                   timeout=60, cwd=td)
                self.assertNotEqual(r.returncode, 0, stmt)
                self.assertIn(f"error[{code}]", r.stderr, stmt)
                self.assertIn(needle, r.stderr, stmt)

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
                 "-fsanitize=address,undefined", "-o", exe, c_path,
                 "-lm", "-lpthread", "-ldl"],
                capture_output=True, text=True, timeout=120, cwd=td)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run([exe], capture_output=True,
                               text=True, timeout=30, cwd=td,
                               stdin=subprocess.DEVNULL)
            self.assertEqual(r.returncode, 0, (r.stdout, r.stderr))
            self.assertEqual(r.stdout, EXPECTED)


if __name__ == "__main__":
    unittest.main()
