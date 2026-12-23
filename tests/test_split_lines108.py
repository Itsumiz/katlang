#!/usr/bin/env python3
"""Slice 108: C99 split/lines single-pass.

The C99 gen loop called kat_split_count + kat_split_part(i) /
kat_lines_count + kat_lines_part(i), and part(i) rescanned from
the start (plus a substring strlen of the tail) per piece --
O(n^2), the bug the LLVM backend already fixed with its
split_into. kat_split_into/kat_lines_into now walk the input
once, pushing each piece through the generated Vec<str> push
(same growth/capacity, GC barrier, per-piece allocation count),
with bounded piece copies replicating kat_os_substring's UTF-8
snap exactly. Measured: 200x split+lines of 2000 fields/lines
4.6-4.9s -> 82-113ms (string setup included, interleaved).
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = r'''fn show(xs: Vec<str>) {
    println(xs.len())
    for x in xs { println("[" + x + "]") }
}
fn mkSep() -> str { return "," + "" }
fn run() {
    show("".split(","))
    show(",".split(","))
    show("a,,b,".split(","))
    show("aaaa".split("aa"))
    show("aaa".split("aa"))
    show("abc".split(""))
    show("".split(""))
    show("héllo".split(""))
    show("héllo".split("é"))
    show(("x" + ",y").split(mkSep()))
    show("a\r\nb\nc\r\nd".lines())
    show("".lines())
    show("\n".lines())
    show("a\n\n".lines())
    show("a\rb".lines())
    show("a\r".lines())
    show(("p" + "\nq").lines())
    val xs = "a,b,c,d,e,f,g,h,i".split(",")
    println(xs.capacity())
}
fn main() {
    run()
    println(allocLive())
}
'''
EXPECTED = ("1\n[]\n2\n[]\n[]\n4\n[a]\n[]\n[b]\n[]\n"
            "3\n[]\n[]\n[]\n2\n[]\n[a]\n4\n[a]\n[b]\n[c]\n[]\n"
            "1\n[]\n7\n[h]\n[]\n[]\n[l]\n[l]\n[o]\n[]\n"
            "2\n[h]\n[llo]\n2\n[x]\n[y]\n"
            "4\n[a]\n[b]\n[c]\n[d]\n0\n1\n[]\n2\n[a]\n[]\n"
            "1\n[a\rb]\n1\n[a\r]\n2\n[p]\n[q]\n16\n0\n")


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


class SplitLines108(unittest.TestCase):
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
            self.assertIn("kat_split_into", emitted)
            self.assertNotIn("kat_split_part", emitted)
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
