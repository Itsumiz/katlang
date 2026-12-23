#!/usr/bin/env python3
"""Slice 90: stale-slot zeroing in Vec/Map removal (C99).

The GC scans a collection's whole buffer, so a removal that only
shrinks len (or tombstones a Map entry) left stale pointers that
retained every removed element forever: 100 strings pushed then
clear()ed still counted 102 live after gcCollect(), and a Map
with all 100 entries removed retained all 200 key/value strings.
Truncate and Map retain/clear already zeroed; Vec clear/pop/
remove/swapRemove/dedup/retain and Map remove did not. They now
memset the vacated slots (both modes: #strict drops first, then
the slot is zeroed, so no stale alias survives either).

Each scenario runs in its own process: conservative stack roots
in a shared main would retain a varying subset and make exact
counts flaky (dispatch is in main, not a helper, for the
same reason), and each scenario collects twice because the
first collect is incremental. Threshold is generous (conservative stack roots retain a
varying subset under ASLR; observed 1-34 with allocation churn scrubbing roots) but far below the
100+ retained before the fix. The LLVM backend has the
same retention (its clear/remove do not zero yet); that half is
queued for the perf loop, which owned llvm_backend.py when this
landed.
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = """
fn fillVec() -> Vec<str> {
    var xs: Vec<str> = Vec.new()
    var i = 0
    while i < 100 {
        xs.push("item-{i}-xxxxxxxxxxxxxxxxxxxx")
        i = i + 1
    }
    return xs
}
fn fillDup() -> Vec<str> {
    var xs: Vec<str> = Vec.new()
    var i = 0
    while i < 100 {
        xs.push("dup-xxxxxxxxxxxxxxxxxxxxxxxx")
        i = i + 1
    }
    return xs
}
fn fillMap() -> Map<str, str> {
    var m: Map<str, str> = Map.new()
    var i = 0
    while i < 100 {
        m.set("key-{i}-xxxxxxxxxxxxxxxxxxxx",
              "val-{i}-yyyyyyyyyyyyyyyyyyyy")
        i = i + 1
    }
    return m
}
fn churn() -> i64 {
    var total = 0
    var i = 0
    while i < 2000 {
        var ys: Vec<i64> = Vec.new()
        var j = 0
        while j < 64 { ys.push(j * i); j = j + 1 }
        total = total + ys.len()
        i = i + 1
    }
    return total
}
fn main() {
    val op = arg(1)
    if op == "full" {
        val xs = fillVec()
        println("len={xs.len()}")
        gcCollect(); gcCollect(); println(gcLive())
    }
    if op == "clear" {
        var xs = fillVec(); xs.clear()
        println(churn()); gcCollect(); gcCollect(); println(gcLive())
    }
    if op == "pop" {
        var xs = fillVec()
        while xs.len() > 0 { val _x = xs.pop() }
        println(churn()); gcCollect(); gcCollect(); println(gcLive())
    }
    if op == "remove" {
        var xs = fillVec()
        while xs.len() > 0 { val _x = xs.remove(0) }
        println(churn()); gcCollect(); gcCollect(); println(gcLive())
    }
    if op == "swapRemove" {
        var xs = fillVec()
        while xs.len() > 0 { val _x = xs.swapRemove(0) }
        println(churn()); gcCollect(); gcCollect(); println(gcLive())
    }
    if op == "dedup" {
        var xs = fillDup(); xs.dedup()
        println("len={xs.len()}")
        println(churn()); gcCollect(); gcCollect(); println(gcLive())
    }
    if op == "retain" {
        var xs = fillVec(); xs.retain(|_x| false)
        println(churn()); gcCollect(); gcCollect(); println(gcLive())
    }
    if op == "mapremove" {
        var m = fillMap()
        var i = 0
        while i < 100 {
            m.remove("key-{i}-xxxxxxxxxxxxxxxxxxxx")
            i = i + 1
        }
        println(churn()); gcCollect(); gcCollect(); println(gcLive())
    }
}
"""

STRICT_PROG = """
fn run() {
    var xs: Vec<str> = Vec.new()
    var i = 0
    while i < 50 { xs.push("s-{i}-zzzzzzzzzz"); i = i + 1 }
    xs.clear()
    i = 0
    while i < 50 { xs.push("t-{i}-zzzzzzzzzz"); i = i + 1 }
    while xs.len() > 0 { val _x = xs.pop() }
    i = 0
    while i < 50 { xs.push("u-{i}-zzzzzzzzzz"); i = i + 1 }
    xs.retain(|_x| false)
    var m: Map<str, str> = Map.new()
    i = 0
    while i < 50 {
        m.set("k-{i}-zzzzzzzzzz", "v-{i}-zzzzzzzzzz")
        i = i + 1
    }
    i = 0
    while i < 50 { m.remove("k-{i}-zzzzzzzzzz"); i = i + 1 }
    println("done")
}
fn main() { run(); println(allocLive()) }
"""


def build(src, td, mode, cc=None):
    path = os.path.join(td, "prog.kat")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(mode + "\n" + src)
    exe = os.path.join(td, "prog")
    env = dict(os.environ)
    env.pop("KAT_LINK", None)
    if cc:
        env["KAT_CC"] = cc
    r = subprocess.run(KATC + ["build", path, "-o", exe],
                       capture_output=True, text=True,
                       timeout=120, cwd=td, env=env)
    return r, exe


class StaleSlots90(unittest.TestCase):
    def test_removed_elements_released_gc(self):
        with tempfile.TemporaryDirectory() as td:
            r, exe = build(PROG, td, "#nonstrict")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertNotIn("warning", r.stderr)
            for op in ("full", "clear", "pop", "remove",
                       "swapRemove", "dedup", "retain",
                       "mapremove"):
                out = subprocess.run([exe, op],
                                     capture_output=True,
                                     text=True, timeout=30)
                self.assertEqual(out.returncode, 0,
                                 (op, out.stderr))
                lines = out.stdout.strip().splitlines()
                live = int(lines[-1])
                if op == "full":
                    self.assertGreaterEqual(live, 100, out.stdout)
                elif op == "dedup":
                    self.assertEqual(lines[0], "len=1")
                    self.assertLessEqual(live, 40, (op, live))
                else:
                    self.assertLessEqual(live, 40, (op, live))

    def test_strict_still_leak_free(self):
        ccs = [None]
        if shutil.which("gcc"):
            ccs.append("gcc")
        for cc in ccs:
            with tempfile.TemporaryDirectory() as td:
                r, exe = build(STRICT_PROG, td, "#strict", cc)
                self.assertEqual(r.returncode, 0, (cc, r.stderr))
                out = subprocess.run([exe], capture_output=True,
                                     text=True, timeout=30)
                self.assertEqual(out.returncode, 0,
                                 (cc, out.stderr))
                self.assertEqual(out.stdout, "done\n0\n", cc)


if __name__ == "__main__":
    unittest.main()
