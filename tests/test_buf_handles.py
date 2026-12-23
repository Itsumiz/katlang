#!/usr/bin/env python3
"""Slice 41: validated buffer handles, both backends.

A buf handle is a raw i64. Before this slice every buf* op except
LLVM bufFree dereferenced it unchecked: bufCap(12345) segfaulted
on C99 and LLVM alike, C buffers were invisible to allocLive,
and LLVM #nonstrict bufFree was a no-op (collector-owned) while
C freed immediately. Now: bogus / double-freed / use-after-free
handles are no-ops with default returns, buffers count in
allocLive on both backends, and bufFree really frees in
#nonstrict too. Output must be byte-identical across
C99/LLVM x #strict/#nonstrict.
"""
import os, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

BODY = """fn main() {
    println(allocLive())
    val b = bufNew(64)
    bufSet(b, 0, 65)
    println(allocLive())
    println(bufCap(b))
    println(bufGet(b, 0))
    bufFree(b)
    bufFree(b)
    println(allocLive())
    println(bufCap(b))
    println(bufCap(12345))
    println(bufGet(12345, 0))
    bufSet(12345, 0, 66)
    bufFree(12345)
    bufFree(0)
    bufFree(-7)
    println(bufSaveFile(12345, "kat-should-not-exist", 1))
    println(bufRecv(-1, 12345))
    println(bufSend(-1, 12345, 1))
    println(bufSendPart(-1, 12345, 0, 1))
    println(bufUdpRecv(-1, 12345))
    println(bufUdpSendTo(-1, 12345, 1, "127.0.0.1", 9))
    println(bufZlibCompress(12345, 1, 6))
    println(bufZlibDecompress(12345, 0, 1, 64))
    println("survived")
    println(allocLive())
}
"""
EXPECTED = ("0\n1\n64\n65\n0\n0\n0\n0\nfalse\n-1\nfalse\n-1\n"
            "-1\nfalse\n-1\n-1\nsurvived\n0\n")

# Overflow-shaped offsets must not wrap past the bounds check.
OVERFLOW = """fn main() {
    val b = bufNew(16)
    bufSet(b, 0, 65)
    println(bufZlibDecompress(b, 9223372036854775807, 2, 64))
    println(bufSendPart(-1, b, 9223372036854775807, 2))
    println(bufSendPart(-1, b, 16, 1))
    bufFree(b)
    println(allocLive())
}
"""
OVERFLOW_EXPECTED = "-1\n-1\n-1\n0\n"

# Many live buffers: registry growth + tombstone reuse, then a
# second wave reusing freed slots; allocLive returns to 0.
CHURN = """fn main() {
    var hs: Vec<i64> = Vec.new()
    for i in 0..500 { hs.push(bufNew(32)) }
    println(allocLive() >= 500)
    for h in hs { bufFree(h) }
    hs.clear()
    for i in 0..500 { hs.push(bufNew(32)) }
    for h in hs { bufSet(h, 0, 66) }
    println(bufGet(hs[499], 0))
    for h in hs { bufFree(h) }
    hs.clear()
    println(allocLive())
}
"""
# Final 1 is hs's own Vec buffer (clear keeps capacity); every
# buf handle is freed. #nonstrict exact counts are the
# collector's, so churn asserts #strict only.
CHURN_STRICT = "true\n66\n1\n"


def build_and_run(src, target):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as f:
            f.write(src)
        exe = os.path.join(td, "prog")
        args = ["build", path, "-o", exe]
        if target:
            args += ["--target", target]
        r = subprocess.run(KATC + args, capture_output=True,
                           text=True, timeout=120, cwd=td)
        if r.returncode != 0:
            return r
        # Bogus bufSaveFile must not create its file either.
        out = subprocess.run([exe], capture_output=True, text=True,
                             timeout=60, cwd=td)
        out.created_bogus_file = os.path.exists(
            os.path.join(td, "kat-should-not-exist"))
        return out


class BufHandles(unittest.TestCase):
    def run_all(self, body, expected, modes=("#strict", "#nonstrict")):
        for mode in modes:
            for target in (None, "llvm"):
                with self.subTest(mode=mode, target=target or "c99"):
                    r = build_and_run(mode + "\n" + body, target)
                    self.assertEqual(r.returncode, 0,
                                     r.stdout + r.stderr)
                    self.assertEqual(r.stdout, expected)
                    self.assertFalse(
                        getattr(r, "created_bogus_file", False))

    def test_bogus_and_freed_handles(self):
        self.run_all(BODY, EXPECTED)

    def test_overflow_offsets(self):
        self.run_all(OVERFLOW, OVERFLOW_EXPECTED)

    def test_registry_churn_strict(self):
        self.run_all(CHURN, CHURN_STRICT, modes=("#strict",))


if __name__ == "__main__":
    unittest.main()
