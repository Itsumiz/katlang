#!/usr/bin/env python3
"""Slice 109: C99 search/replace/repeat/pad fast paths.

kat_os_contains/index_of/replace scanned byte-by-byte with an
inner compare at every offset; replace fill, copy-out, repeat
and pad copied byte-by-byte (LLVM got strstr + doubling memcpy
in the perf loop; C99 is the default backend). Now a shared
kat_find_sub jumps first-byte to first-byte via kat_memchr
(native memchr, WASM byte loop; dense hits landing exactly on
the start offset stay call-free) and verifies with kat_memcmp,
replace fills with memcpy spans, and repeat/pad fill by
doubling memcpy. Semantics, 256MiB ceilings and one-allocation
shape unchanged. Measured interleaved (best ms, setup concat
included): sparse replace 17.2 -> 10.8, no-match
replace+contains+indexOf 15.9 -> 12.1, dense replace neutral
269.9 -> 267.8, repeat+pad neutral 8.2 -> 8.2.
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = r'''fn run() {
    println("aaaa".replace("aa", "b"))
    println("aaa".replace("aa", "b"))
    println("abc".replace("", "x"))
    println("abc".replace("abcd", "x"))
    println("abc".replace("z", "x"))
    println("".replace("a", "x"))
    println("ababab".replace("ab", "xyz"))
    println("héllo".replace("é", "e"))
    println(("a" + "b").replace("a" + "", "x" + "y"))
    println("hello".contains("ell"))
    println("hello".contains(""))
    println("hello".contains("z"))
    println("hi".contains("hello"))
    println("hello".indexOf("l"))
    println("hello".indexOf(""))
    println("hello".indexOf("z"))
    println("🎀x".indexOf("x"))
    println("ab".repeat(3))
    println("ab".repeat(0) + "!")
    println("ab".repeat(-2) + "!")
    println("".repeat(5) + "!")
    println("x".repeat(1))
    println("abc".repeat(2))
    println("x".padStart(5, "ab"))
    println("x".padEnd(5, "ab"))
    println("hello".padStart(3, "ab"))
    println("x".padStart(5, ""))
    println("x".padEnd(1, "ab"))
}
fn main() { run(); println(allocLive()) }
'''
EXPECTED = ("bb\nba\nabc\nabc\nabc\n\nxyzxyzxyz\nhello\nxyb\n"
            "true\ntrue\nfalse\nfalse\n2\n0\n-1\n4\n"
            "ababab\n!\n!\n!\nx\nabcabc\n"
            "ababx\nxabab\nhello\nx\nx\n0\n")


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
    # Bytes, decoded by hand: text mode would translate the
    # lone-\r line contents to \n and hide a regression.
    r = subprocess.run([exe], capture_output=True,
                       timeout=30, cwd=td,
                       stdin=subprocess.DEVNULL, env=env)
    r.stdout = r.stdout.decode("utf-8")
    r.stderr = r.stderr.decode("utf-8", "replace")
    return r


def cases():
    out = [(None, None), ("llvm", None)]
    if shutil.which("gcc"):
        out.append((None, "gcc"))
    if shutil.which("clang"):
        out.append((None, "clang"))
    return out


class Replace109(unittest.TestCase):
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
            with open(c, encoding="utf-8") as f:
                emitted = f.read()
            self.assertIn("kat_find_sub", emitted)
            self.assertIn("kat_fill_repeat", emitted)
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
                               timeout=60, env=env)
            self.assertEqual(r.returncode, 0,
                             r.stderr.decode("utf-8", "replace"))
            self.assertEqual(r.stdout.decode("utf-8"), EXPECTED)


if __name__ == "__main__":
    unittest.main()
