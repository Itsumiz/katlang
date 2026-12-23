#!/usr/bin/env python3
"""Perf loop 2026-12-23: LLVM strOf(i64) concat fusion.

"lit" + strOf(i), strOf(i) + s and "item-{i}" used to allocate
the digit string (snprintf into a fixed 32-byte buffer) and
then allocate again for the concat, each with a registry
insert/free. They now fuse into kat_llvm_concat_i64 /
kat_llvm_i64_concat: manual digits, one exact allocation,
mirroring C's kat_cat_lit_i64. Values (incl. INT64_MIN) and
allocLive must stay byte-identical to C99 in #strict.
"""
import os, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

BODY = """fn main() {
    val a: i64 = 0 - 9223372036854775807 - 1
    println(strOf(a))
    println(strOf(0))
    println(strOf(0 - 1))
    println("x=" + strOf(a))
    println(strOf(42) + "!")
    println("n={a} m={0 - 7}")
    var total: i64 = 0
    for i in 0..1000 {
        val s: str = "item-" + strOf(i)
        total += len(s)
    }
    println(total)
    println(allocLive())
}
"""
EXPECTED = ("-9223372036854775808\n0\n-1\n"
            "x=-9223372036854775808\n42!\n"
            "n=-9223372036854775808 m=-7\n7890\n0\n")


def build_and_run(src, target, emit_llvm=None):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(src)
        exe = os.path.join(td, "prog")
        args = ["build", path, "-o", exe]
        if target:
            args += ["--target", target]
        if emit_llvm:
            args += ["--emit-llvm", emit_llvm]
        r = subprocess.run(KATC + args, capture_output=True,
                           text=True, timeout=120, cwd=td)
        if r.returncode != 0:
            return r
        return subprocess.run([exe], capture_output=True,
                              text=True, timeout=60, cwd=td,
                              stdin=subprocess.DEVNULL)


class LlvmConcatI64Perf(unittest.TestCase):
    def test_strict_both_backends(self):
        for target in (None, "llvm"):
            with self.subTest(target=target or "c99"):
                r = build_and_run("#strict\n" + BODY, target)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                self.assertEqual(r.stdout, EXPECTED)

    def test_nonstrict_values(self):
        for target in (None, "llvm"):
            with self.subTest(target=target or "c99"):
                r = build_and_run("#nonstrict\n" + BODY, target)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                # allocLive granularity differs under GC.
                self.assertEqual(
                    r.stdout.splitlines()[:-1],
                    EXPECTED.splitlines()[:-1])

    def test_ir_uses_fusion(self):
        with tempfile.TemporaryDirectory() as td:
            ll = os.path.join(td, "prog.ll")
            r = build_and_run("#strict\n" + BODY, "llvm",
                              emit_llvm=ll)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            ir = open(ll, encoding="utf-8").read()
            main = ir.split("define void @kat_fn_main", 1)[1]
            self.assertIn("@kat_llvm_concat_i64", main)
            self.assertIn("@kat_llvm_i64_concat", main)
            self.assertNotIn("@snprintf", main)


if __name__ == "__main__":
    unittest.main()
