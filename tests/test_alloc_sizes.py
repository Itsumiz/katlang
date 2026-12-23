#!/usr/bin/env python3
"""Slice 46: validated allocation sizes, both backends.

Allocation sizes are i64 in Kat but size_t at the OS edge.
Before this slice chan<i64>(2^61) wrapped cap*elem to a
0-byte buffer and sends corrupted the heap (silent on C99,
glibc abort on LLVM), bufNew(i64max) OOM-exited on C99 and
segfaulted on LLVM, and padStart/padEnd re-concatenated per
pad copy -- O(width^2) copying, leaking every intermediate
on LLVM, with no ceiling so a huge width hung instead of
panicking like repeat. Now all three share the 256MiB
allocation ceiling: chan/pad panic cleanly, bufNew returns
the -1 failure handle (bufLoadFile/zlib propagate it), and
pad fills one allocation in O(width). Normal sizes must
stay byte-identical on C99/LLVM x #strict/#nonstrict.
"""
import os, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

BODY = """fn main() {
    println(bufNew(9223372036854775807))
    println(bufNew(268435457))
    val h = bufNew(64)
    bufSet(h, 0, 65)
    println(bufGet(h, 0))
    bufFree(h)
    println(padStart("x", 5, "ab"))
    println(padEnd("x", 5, "ab"))
    println(padStart("hello", 3, " "))
    println(padStart("x", 5, ""))
    println(len(padStart("x", 100000, " ")))
    println(len(padEnd("x", 100000, "ab")))
    val c = chan<i64>(4)
    c.send(9)
    println(c.recv())
    println("done")
}
"""
EXPECTED = ("-1\n-1\n65\nababx\nxabab\nhello\nx\n"
            "100000\n100000\n9\ndone\n")

STRICT_BODY = """fn main() {
    var i = 0
    while i < 1000 {
        val s = padStart("x", 7, "ab")
        i = i + len(s) - 6
    }
    println(i)
    println(allocLive())
}
"""

PANICS = [
    ("""fn main() {
    val c = chan<i64>(2305843009213693952)
    println(c.len())
}
""", "chan capacity too large"),
    ("""fn main() {
    println(len(padStart("x", 9223372036854775807, " ")))
}
""", "pad result too large"),
    ("""fn main() {
    println(len(padEnd("x", 268435457, " ")))
}
""", "pad result too large"),
]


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
        return subprocess.run([exe], capture_output=True, text=True,
                              timeout=60, cwd=td,
                              stdin=subprocess.DEVNULL)


class AllocSizes(unittest.TestCase):
    def test_sizes_validated_normal_work_unchanged(self):
        for mode in ("#strict", "#nonstrict"):
            for target in (None, "llvm"):
                with self.subTest(mode=mode, target=target or "c99"):
                    r = build_and_run(mode + "\n" + BODY, target)
                    self.assertEqual(r.returncode, 0,
                                     r.stdout + r.stderr)
                    self.assertEqual(r.stdout, EXPECTED)

    def test_pad_loop_alloc_live_flat_strict(self):
        for target in (None, "llvm"):
            with self.subTest(target=target or "c99"):
                r = build_and_run("#strict\n" + STRICT_BODY, target)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertEqual(r.stdout, "1000\n0\n")

    def test_oversize_panics_cleanly(self):
        for body, msg in PANICS:
            for mode in ("#strict", "#nonstrict"):
                for target in (None, "llvm"):
                    with self.subTest(msg=msg, mode=mode,
                                      target=target or "c99"):
                        r = build_and_run(mode + "\n" + body, target)
                        self.assertNotEqual(r.returncode, 0)
                        self.assertIn(msg, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
