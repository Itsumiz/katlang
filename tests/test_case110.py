#!/usr/bin/env python3
"""Slice 110: C99 toUpper/toLower ASCII SWAR fast path.

kat_os_case copied byte-by-byte then ran utf8_decode + case_map
per codepoint (LLVM got the SWAR flip in the perf loop; C99 is
the default backend). Now memcpy copy-out, 8 ASCII bytes flipped
at a time with the same SWAR range mask, scalar ASCII tail, and
any byte >= 128 hands off to decode/map/encode with the wide
loop re-entering after it. Semantics and one-allocation shape
unchanged. Measured interleaved 21 rounds, verified identical
output (best/median ms, 120KB x50 upper+lower): ASCII
29.29/30.23 -> 8.35/8.67; mixed Unicode 36.67/37.93 ->
27.34/27.99.
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = r'''fn run() {
    println(toUpper("") + "|")
    println(toUpper("@az[`AZ{{09 !~"))
    println(toLower("@AZ[`az{{09 !~"))
    println(toUpper("àéÿçø÷"))
    println(toLower("ÀÉŸÇØ×"))
    println(toUpper("α-ρ ς σ-ϋ"))
    println(toLower("Α-Ρ Σ-Ϋ"))
    println(toUpper("а-я ѐ-џ"))
    println(toLower("А-Я Ѐ-Џ"))
    println(toUpper("ß"))
    var k = 0
    while k <= 8 {
        println(toUpper("0".repeat(k) + "aBéCd"))
        println(toLower("0".repeat(k) + "AbÉcD"))
        k += 1
    }
    val s = "abCDefgh".repeat(40)
    println(len(s.toUpper()))
    println(s.toUpper().substring(60, 16))
    println(s.toLower().substring(61, 16))
    val m = "abcdefgé".repeat(20)
    val u = m.toUpper()
    println(len(u))
    println(byteAt(u, 7))
    println(byteAt(u, 8))
    println(byteAt(u, 0))
    println(toUpper("a" + "b"))
    println(("X" + "Y").toLower())
}
fn main() { run(); println(allocLive()) }
'''
EXPECTED = ("|\n@AZ[`AZ{09 !~\n@az[`az{09 !~\n"
            "ÀÉŸÇØ÷\nàéÿçø×\nΑ-Ρ Σ Σ-Ϋ\nα-ρ σ-ϋ\n"
            "А-Я Ѐ-Џ\nа-я ѐ-џ\nß\n"
            + "".join("0" * k + "ABÉCD\n" + "0" * k + "abécd\n"
                      for k in range(9))
            + "320\nEFGHABCDEFGHABCD\nfghabcdefghabcde\n"
            "180\n195\n137\n65\nAB\nxy\n0\n")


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


class Case110(unittest.TestCase):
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
            self.assertIn("0x8080808080808080ULL", emitted)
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
