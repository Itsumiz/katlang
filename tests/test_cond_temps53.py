#!/usr/bin/env python3
"""Slice 53: fresh-temp spills evaluate where the source does.

Before: temp_if_fresh/hoist_c hoisted a fresh owned temporary's
init above the whole statement in C99 #strict, so
`false && len(mk()) == 2` still called mk, an untaken match/if
arm ran its len(mk()), assert's message built itself on success,
and `while i < len(mk())` called mk once for the whole loop
(LLVM evaluated per condition check). Now temps created in a
conditional/repeated context (&&/|| RHS, match/if arm, while
condition, assert message) assign in place via a late-init
statement temp (slice 28 pattern): dead paths never run them,
loop conditions re-run and drop the previous value, and
allocLive returns to baseline on fallthrough/break/return.
"""
import os, shutil, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

BODY = """fn mkv() -> Vec<str> {
    println("mkv")
    return ["a" + "b", "c" + "d"]
}
fn mks() -> str {
    println("mks")
    return "x" + "y"
}
fn takeS(v: &str) -> i64 {
    return len(v)
}
fn early() -> i64 {
    var i = 0
    while i < len(mkv()) {
        return 7
    }
    return 0
}
fn main() {
    val base = allocLive()
    println(false && len(mkv()) == 2)
    println(true || len(mkv()) == 2)
    println(false && takeS(mks()) == 2)
    println(false && mkv() == mkv())
    println(false && len(mks() + "z") == 3)
    println(false && len("{mks()}!") == 3)
    println(if false { len(mkv()) } else { 9 })
    println(match 1 { 1 => 9, _ => len(mkv()) })
    assert(true, mks() + "!")
    println("assert-ok")
    var i = 0
    while i < len(mkv()) { i += 1 }
    println(i)
    var j = 0
    while j < 5 && len(mkv()) == 2 {
        j += 1
        if j == 2 { break }
    }
    println(j)
    var m: Map<str, i64> = Map.new()
    m["xy"] = 2
    var n = 0
    while n < m[mks()] { n += 1 }
    println(n)
    println(early())
    println(allocLive() == base + 1)
    println("done")
}
"""
# base+1: the bound Map m is still alive at the check.
EXPECTED = ("false\ntrue\nfalse\nfalse\nfalse\nfalse\n9\n9\n"
             "assert-ok\n"
             "mkv\nmkv\nmkv\n2\n"
             "mkv\nmkv\n2\n"
             "mks\nmks\nmks\n2\n"
             "mkv\n7\ntrue\ndone\n")


def build_and_run(src, target):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(src)
        exe = os.path.join(td, "prog")
        args = ["build", path, "-o", exe]
        if target:
            args += ["--target", target]
        r = subprocess.run(KATC + args, capture_output=True,
                           text=True, timeout=120, cwd=td)
        if r.returncode != 0:
            return r
        return subprocess.run([exe], capture_output=True,
                              text=True, timeout=60, cwd=td,
                              stdin=subprocess.DEVNULL)


class CondTemps53(unittest.TestCase):
    def test_conditional_temps_both_backends(self):
        for target in (None, "llvm"):
            with self.subTest(target=target or "c99"):
                r = build_and_run("#strict\n" + BODY, target)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                self.assertEqual(r.stdout, EXPECTED)

    def test_long_and_chain_dead_tail(self):
        # >32 operands take the flat-chain path; the tail is
        # still conditional.
        chain = " && ".join(["true"] * 20 + ["false"]
                            + ["len(mkv()) == 2"] * 20)
        src = ("#strict\n"
               "fn mkv() -> Vec<str> {\n"
               "    println(\"mkv\")\n"
               "    return [\"a\" + \"b\"]\n"
               "}\n"
               "fn main() {\n"
               f"    println({chain})\n"
               "}\n")
        for target in (None, "llvm"):
            with self.subTest(target=target or "c99"):
                r = build_and_run(src, target)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                self.assertEqual(r.stdout, "false\n")

    def test_assert_message_on_failure(self):
        src = ("#strict\n"
               "fn mks() -> str {\n"
               "    println(\"mks\")\n"
               "    return \"boom\"\n"
               "}\n"
               "fn main() {\n"
               "    assert(false, mks() + \"!\")\n"
               "}\n")
        for target in (None, "llvm"):
            with self.subTest(target=target or "c99"):
                r = build_and_run(src, target)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("mks", r.stdout)
                self.assertIn("boom!", r.stdout + r.stderr)

    @unittest.skipUnless(shutil.which("gcc")
                         or shutil.which("cc"),
                         "no C compiler for sanitizer gate")
    def test_body_asan_ubsan_c99(self):
        with tempfile.TemporaryDirectory() as td:
            kat = os.path.join(td, "prog.kat")
            with open(kat, "w", encoding="utf-8") as fh:
                fh.write("#strict\n" + BODY)
            c = os.path.join(td, "prog.c")
            r = subprocess.run(
                KATC + ["build", kat, "--emit-c", c,
                        "-o", os.path.join(td, "prog")],
                capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            exe = os.path.join(td, "prog-asan")
            cc = shutil.which("gcc") or shutil.which("cc")
            r = subprocess.run(
                [cc, "-std=c99", "-Wall", "-Wextra",
                 "-Werror", "-fsanitize=address,undefined",
                 "-fno-sanitize-recover=all", "-g", c,
                 "-o", exe, "-lm", "-lpthread", "-ldl"],
                capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            env = dict(os.environ,
                       ASAN_OPTIONS="detect_leaks=1")
            r = subprocess.run([exe], capture_output=True,
                               text=True, timeout=120, env=env)
            self.assertEqual(r.returncode, 0,
                             r.stdout + r.stderr)
            self.assertEqual(r.stdout, EXPECTED)


if __name__ == "__main__":
    unittest.main()
