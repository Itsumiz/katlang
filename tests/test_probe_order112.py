#!/usr/bin/env python3
"""Slice 112: C99 receiver-then-probe evaluation order.

A fresh owned probe (Vec contains/indexOf/find/binarySearch
value, join separator, Map key) was hoisted above the
statement by probe_value/temp_if_fresh while a fresh
receiver late-spilled in place, so mkVec().contains(probe())
ran probe() BEFORE mkVec() on C99; LLVM ran receiver first.
Slice 111 fixed the array path and noted this. Now the probe
spills in place (late_spill), binarySearch/join/index calls
sequence their arguments (join also evaluated the receiver
address twice), startsWith/endsWith arguments spill in
place, and sequenced_call no longer bails on a fresh
receiver address &(kat_recv_N) -- that bail left getOr /
insert / set argument order unspecified under gcc (the
default ran before the key). Every program below prints
side-effect markers; C default/gcc/clang and LLVM must
agree byte for byte, allocLive 0 in #strict.
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

HELPERS = r'''fn mkVec() -> Vec<str> {
    println(1)
    return ["ana", "kaity"]
}
fn probe() -> str {
    println(2)
    return "ana"
}
fn mkMap() -> Map<str, i64> {
    println(3)
    var m: Map<str, i64> = [:]
    m.set("ana", 7)
    return m
}
'''

# Probe methods: receiver marker before probe marker, always.
PROG_A = HELPERS + r'''fn main() {
    println(mkVec().contains(probe()))
    println(mkVec().indexOf(probe()))
    println(mkVec().countOf(probe()))
    println(mkVec().find(probe()))
    println(mkVec().rfind(probe()))
    println(mkVec().position(probe()))
    println(mkVec().binarySearch(probe()))
    println(mkVec().join(probe()))
    println(mkMap().has(probe()))
    println(mkMap().get(probe()))
    println(allocLive())
}
'''
EXPECTED_A = ("1\n2\ntrue\n1\n2\n0\n1\n2\n1\n1\n2\nSome(\"ana\")\n"
              "1\n2\nSome(\"ana\")\n1\n2\nSome(0)\n1\n2\nSome(0)\n"
              "1\n2\nanaanakaity\n3\n2\ntrue\n3\n2\n7\n0\n")

# Index / startsWith / getOr / while-condition re-evaluation.
PROG_B = HELPERS + r'''fn mkVec2() -> Vec<str> {
    println(5)
    return ["ana"]
}
fn main() {
    println(mkMap()[probe()])
    println(mkVec().startsWith(mkVec2()))
    println(mkVec().endsWith(mkVec2()))
    var n = 0
    while n < 2 && mkVec().contains(probe()) {
        n = n + 1
    }
    println(n)
    println(allocLive())
}
'''
EXPECTED_B = ("3\n2\n7\n1\n5\ntrue\n1\n5\nfalse\n"
              "1\n2\n1\n2\n2\n0\n")

# getOr key before default; short-circuit never evaluates the
# probe; return path drops receiver+probe; index expression.
PROG_C = HELPERS + r'''fn dflt() -> i64 {
    println(4)
    return 9
}
fn early() -> bool {
    return mkVec().contains(probe())
}
fn main() {
    println(mkMap().getOr(probe(), dflt()))
    println(false && mkVec().contains(probe()))
    println(true || mkVec().contains(probe()))
    println(early())
    println(mkVec()[dflt() - 9])
    println(allocLive())
}
'''
EXPECTED_C = ("3\n2\n4\n7\nfalse\ntrue\n1\n2\ntrue\n"
              "1\n4\nana\n0\n")

# Multi-argument collection calls on fresh/bound receivers:
# arguments left to right (sequenced_call kat_recv_ bail).
PROG_D = r'''fn tap(n: i64) -> i64 {
    println(n)
    return n
}
fn mkVec() -> Vec<i64> {
    println(1)
    return [10, 20]
}
fn mkMap() -> Map<str, i64> {
    println(3)
    val m: Map<str, i64> = [:]
    return m
}
fn key() -> str {
    println(2)
    return "ana"
}
fn main() {
    var xs = mkVec()
    xs.insert(tap(0), tap(6))
    println(xs)
    println(mkVec().slice(tap(0), tap(1)))
    var m = mkMap()
    m.set(key(), tap(7))
    println(m.get(key()))
    println(mkMap().getOr(key(), tap(9)))
}
'''
EXPECTED_D = ("1\n0\n6\n[6, 10, 20]\n1\n0\n1\n[10]\n"
              "3\n2\n7\n2\n7\n3\n2\n9\n9\n")

PROGRAMS = [(PROG_A, EXPECTED_A), (PROG_B, EXPECTED_B),
            (PROG_C, EXPECTED_C), (PROG_D, EXPECTED_D)]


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
    return subprocess.run([exe], capture_output=True, text=True,
                          timeout=30, cwd=td, env=env,
                          stdin=subprocess.DEVNULL)


def cases():
    out = [(None, None), ("llvm", None)]
    if shutil.which("gcc"):
        out.append((None, "gcc"))
    if shutil.which("clang"):
        out.append((None, "clang"))
    return out


class ProbeOrder112(unittest.TestCase):
    def test_receiver_then_probe_all_backends(self):
        for src, expected in PROGRAMS:
            for target, cc in cases():
                with tempfile.TemporaryDirectory() as td:
                    r = build_and_run(src, td, target=target,
                                      cc=cc)
                    self.assertEqual(
                        r.returncode, 0,
                        (target, cc, r.stdout, r.stderr))
                    self.assertEqual(r.stdout, expected,
                                     (target, cc))

    def test_nonstrict_gc_stress(self):
        for target, cc in cases():
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(
                    PROG_A, td, target=target, mode="#nonstrict",
                    cc=cc, env_extra={"KAT_GC_STRESS": "1"})
                self.assertEqual(r.returncode, 0,
                                 (target, cc, r.stdout, r.stderr))
                self.assertTrue(
                    r.stdout.startswith(
                        EXPECTED_A.rsplit("0\n", 1)[0]),
                    (target, cc, r.stdout))

    @unittest.skipUnless(shutil.which("gcc") or
                         shutil.which("cc"), "no C compiler")
    def test_asan_clean(self):
        for src, expected in PROGRAMS[:3]:
            with tempfile.TemporaryDirectory() as td:
                kat = os.path.join(td, "prog.kat")
                with open(kat, "w", encoding="utf-8") as f:
                    f.write("#strict\n" + src)
                c = os.path.join(td, "prog.c")
                r = subprocess.run(
                    KATC + ["build", kat, "--emit-c", c,
                            "-o", os.path.join(td, "prog")],
                    capture_output=True, text=True, timeout=120)
                self.assertEqual(r.returncode, 0, r.stderr)
                exe = os.path.join(td, "prog-asan")
                cc = shutil.which("gcc") or shutil.which("cc")
                r = subprocess.run(
                    [cc, "-std=c99", "-Wall", "-Wextra", "-Werror",
                     "-fsanitize=address,undefined",
                     "-fno-sanitize-recover=all", "-g", c,
                     "-o", exe, "-lm", "-lpthread", "-ldl"],
                    capture_output=True, text=True, timeout=120)
                self.assertEqual(r.returncode, 0, r.stderr)
                env = dict(os.environ,
                           ASAN_OPTIONS="detect_leaks=1")
                r = subprocess.run([exe], capture_output=True,
                                   text=True, timeout=60, env=env)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(r.stdout, expected)


if __name__ == "__main__":
    unittest.main()
