#!/usr/bin/env python3
"""Slice 98: Map.capacity/reserve/shrinkToFit.

Vec had the trio; Map had none (ROADMAP: Map.reserve), so a
program that knew its entry count paid repeated rehashes and
could not release a grown table. Semantics mirror Vec, adapted
to the hash table's 70% load factor:

- capacity() is allocated table slots (>= len, 0 when empty).
- reserve(n) guarantees n more NEW keys insert without a
  rehash (n <= 0 no-op, huge n OOM-panics); a rehash it triggers
  also reclaims tombstones, possibly at the same capacity.
- shrinkToFit() rehashes to the smallest table holding len at
  70% load (empty frees the table, capacity 0).

Both backends, both modes; #strict ends allocLive() == 0.
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = r'''
fn run() {
    var m: Map<str, i64> = [:]
    println(m.capacity())
    m.reserve(100)
    println(m.capacity())
    var i = 0
    while i < 100 { m["k{i}"] = i; i++ }
    println(m.capacity())
    println(m.len())
    println(m.get("k99"))
    m.reserve(0)
    m.reserve(-5)
    println(m.capacity())
    var j = 0
    while j < 99 { m.remove("k{j}"); j++ }
    println(m.len())
    m.shrinkToFit()
    println(m.capacity())
    println(m.get("k99"))
    m.remove("k99")
    m.shrinkToFit()
    println(m.capacity())
    m["again"] = 7
    println(m.get("again"))
    println(m.capacity())
    // Tombstone reclaim: 11 entries fill cap 16 to the load
    // limit; removing 10 leaves filled=11, len=1. reserve(10)
    // rehashes at the SAME capacity (tombstones cleared), so
    // 10 new keys then insert with no growth.
    var t: Map<str, i64> = [:]
    var a = 0
    while a < 11 { t["t{a}"] = a; a++ }
    println(t.capacity())
    var b = 0
    while b < 10 { t.remove("t{b}"); b++ }
    t.reserve(10)
    println(t.capacity())
    var c = 0
    while c < 10 { t["u{c}"] = c; c++ }
    println(t.capacity())
    println(t.len())
    println(t.get("t10"))
    println(t.get("u9"))
    // Owned values survive reserve/shrink rehashes.
    var o: Map<str, str> = [:]
    o.reserve(50)
    o["x"] = "ex" + "x"
    o["y"] = "why" + "y"
    o.shrinkToFit()
    println(o.capacity())
    println(o.get("x"))
    println(o.get("y"))
}
fn main() {
    run()
    println(allocLive())
}
'''
EXPECTED = ("0\n256\n256\n100\n99\n256\n1\n16\n99\n0\n7\n16\n"
            "16\n16\n16\n11\n10\n9\n16\nexx\nwhyy\n0\n")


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


class MapReserve98(unittest.TestCase):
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
                self.assertTrue(
                    r.stdout.startswith(
                        EXPECTED.rsplit("0\n", 1)[0]),
                    (target, cc, r.stdout))

    def test_pointed_errors(self):
        bad = [
            ("fn main() { val m: Map<str, i64> = [:]\n"
             "    m.reserve(10) }\n",
             "E_IMMUTABLE", "cannot call reserve() on val"),
            ("fn main() { val m: Map<str, i64> = [:]\n"
             "    m.shrinkToFit() }\n",
             "E_IMMUTABLE", "cannot call shrinkToFit() on val"),
            ("fn main() { var m: Map<str, i64> = [:]\n"
             "    m.reserve(\"lots\") }\n",
             "E_TYPE", "Map.reserve argument 1 is i64, got str"),
            ("fn main() { var m: Map<str, i64> = [:]\n"
             "    m.reserve() }\n",
             "E_ARITY", "Map.reserve takes 1 argument(s), got 0"),
            ("fn main() { var m: Map<str, i64> = [:]\n"
             "    println(m.capacity(1)) }\n",
             "E_ARITY", "Map.capacity takes 0 argument(s), got 1"),
        ]
        for src, code, needle in bad:
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "prog.kat")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write("#strict\n" + src)
                r = subprocess.run(KATC + ["check", path],
                                   capture_output=True, text=True,
                                   timeout=60, cwd=td)
                self.assertNotEqual(r.returncode, 0, src)
                self.assertIn(f"error[{code}]", r.stderr, src)
                self.assertIn(needle, r.stderr, src)


if __name__ == "__main__":
    unittest.main()
