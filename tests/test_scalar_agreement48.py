#!/usr/bin/env python3
"""Slice 48: scalar semantics agreement, C99 vs LLVM.

The audit compared builtin/method families across backends
(every Vec/Map/str/Option/Result/Chan method and all 134
builtins are present on LLVM since slice 47) and then probed
scalar sub-cases, where five divergences were hiding:

- bool ordering: orderable() promised false < true to generic
  code and Vec<bool>.sort(), and C99 ran lt(false, true)
  through a generic fn, but the direct form was E_TYPE and
  the generic form was E_TOOLCHAIN on LLVM. Now both work
  everywhere.
- toI64 saturation: documented NaN -> 0 / clamp to
  INT64_MIN/MAX, but LLVM emitted a bare fptosi (poison out
  of range): toI64(1e30) returned garbage there.
- min/max NaN propagation: documented, but LLVM's select
  dropped a NaN first argument (min(NaN, 1.0) was 1.0).
- abs(-0.0): C's kat_fabs (v < 0 ? -v : v) keeps -0.0;
  llvm.fabs cleared the sign (0.0, 1/abs = +inf vs -inf).
- f64 %=: compound assignment mirrors the binary operator
  and % is i64-only, but the checker let f64 %= through --
  C99 emitted invalid C (E_ICE_CODEGEN) while LLVM ran frem.
  Now a pointed E_TYPE on both backends.

Everything below is byte-identical on C99/LLVM x
#strict/#nonstrict, allocLive() returns to 0 on #strict,
and the emitted C99 is ASan+UBSan clean. NaN results are
asserted via x != x, not the printed spelling: gcc/ASan
prints -nan where clang prints nan for the same bits.
"""
import os, shutil, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

BODY = """fn lt<T>(a: T, b: T) -> bool { return a < b }
fn main() {
    println(false < true)
    println(true <= true)
    println(true > false)
    println(false >= true)
    println(lt(false, true))
    println(lt(true, false))
    println(lt(1, 2))
    println(lt("a", "b"))
    val oa: Option<bool> = Some(false)
    val ob: Option<bool> = Some(true)
    println(oa < ob)
    var bs: Vec<bool> = [true, false, true]
    bs.sort()
    println(bs.get(0))
    println(bs.isSorted())
    println(bs.binarySearch(true).unwrapOr(-1))
    println(toI64(3.99))
    println(toI64(-3.99))
    println(toI64(1e30))
    println(toI64(-1e30))
    println(toI64(0.0 / 0.0))
    println(toI64(1.0 / 0.0))
    println(toI64(-1.0 / 0.0))
    println(toI64(9223372036854775807.0))
    println(toI64(-9223372036854775808.0))
    println(toI64(9.223372036854775e18))
    println(toI64(-9.223372036854775e18))
    println(toI64(42))
    println(min(0.0 / 0.0, 1.0) != min(0.0 / 0.0, 1.0))
    println(min(1.0, 0.0 / 0.0) != min(1.0, 0.0 / 0.0))
    println(max(0.0 / 0.0, 1.0) != max(0.0 / 0.0, 1.0))
    println(max(1.0, 0.0 / 0.0) != max(1.0, 0.0 / 0.0))
    println(min(3, 9))
    println(max(2.5, 2))
    println(min(0.0, -0.0))
    println(min(-0.0, 0.0))
    println(max(0.0, -0.0))
    println(max(-0.0, 0.0))
    println(abs(-0.0))
    println(abs(0.0))
    println(1.0 / abs(-0.0))
    println(abs(-2.5))
    println(abs(0.0 / 0.0) != abs(0.0 / 0.0))
    println(abs(-7))
    var n = 17
    n %= 5
    println(n)
    var x = 5.5
    x += 1.5
    x /= 2.0
    println(x)
    println("done")
}
"""
EXPECTED = ("true\ntrue\ntrue\nfalse\ntrue\nfalse\ntrue\ntrue\n"
            "true\nfalse\ntrue\n1\n"
            "3\n-3\n9223372036854775807\n-9223372036854775808\n"
            "0\n9223372036854775807\n-9223372036854775808\n"
            "9223372036854775807\n-9223372036854775808\n"
            "9223372036854774784\n-9223372036854774784\n42\n"
            "true\ntrue\ntrue\ntrue\n3\n2.5\n"
            "-0.0\n0.0\n-0.0\n0.0\n"
            "-0.0\n0.0\n-inf\n2.5\ntrue\n7\n"
            "2\n3.5\ndone\n")

OWNERSHIP = """fn probe() -> i64 {
    val s = "a" + "b"
    println(s)
    println(false < true)
    println(toI64(1e30) > 0)
    return 0
}
fn main() {
    println(probe())
    println(allocLive())
}
"""
OWNERSHIP_EXPECTED = "ab\ntrue\ntrue\n0\n0\n"

REJECTED = [
    ("var x = 5.5\n    x %= 2.0", "'%=' needs i64 operands"),
    ("var x = 5.5\n    x %= 2", "'%=' needs i64 operands"),
    ("var n = 5\n    n %= 2.0", "'%=' needs i64 operands"),
    ("println(5.5 % 2.0)", "'%' needs i64 operands"),
    ("println(true + false)", "cannot apply '+' to bool and bool"),
    ("println(false < 1)", "cannot apply '<' to bool and i64"),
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
        return subprocess.run([exe], capture_output=True,
                              text=True, timeout=60, cwd=td,
                              stdin=subprocess.DEVNULL)


class ScalarAgreement48(unittest.TestCase):
    def test_scalars_match_c99(self):
        for mode in ("#strict", "#nonstrict"):
            for target in (None, "llvm"):
                with self.subTest(mode=mode,
                                  target=target or "c99"):
                    r = build_and_run(mode + "\n" + BODY,
                                      target)
                    self.assertEqual(r.returncode, 0,
                                     r.stdout + r.stderr)
                    self.assertEqual(r.stdout, EXPECTED)

    def test_ownership_alloc_live_flat_strict(self):
        for target in (None, "llvm"):
            with self.subTest(target=target or "c99"):
                r = build_and_run("#strict\n" + OWNERSHIP,
                                  target)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                self.assertEqual(r.stdout,
                                 OWNERSHIP_EXPECTED)

    def test_rejected_forms_pointed_both_backends(self):
        for body, frag in REJECTED:
            src = "#strict\nfn main() {\n    " + body + "\n}\n"
            for target in (None, "llvm"):
                with self.subTest(body=body,
                                  target=target or "c99"):
                    r = build_and_run(src, target)
                    self.assertNotEqual(r.returncode, 0)
                    self.assertIn("E_TYPE", r.stderr)
                    self.assertIn(frag, r.stderr)
                    self.assertNotIn("E_ICE", r.stderr)

    @unittest.skipUnless(shutil.which("gcc")
                         or shutil.which("cc"),
                         "no C compiler for sanitizer gate")
    def test_body_asan_ubsan_c99(self):
        with tempfile.TemporaryDirectory() as td:
            kat = os.path.join(td, "prog.kat")
            with open(kat, "w", encoding="utf-8") as f:
                f.write("#strict\n" + BODY)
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
