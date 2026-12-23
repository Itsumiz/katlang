#!/usr/bin/env python3
"""Slice 81: storing an owned value computed from a borrow is not
a borrow escape.

`out.push(csvRow(&row))` was E_BORROW "borrow of 'row' escapes
into 'out'" even though csvRow returns an owned str and the Vec
holds str: the push/insert/set/send site collected borrow
lenders unguarded, unlike decl/assign/return, which only track
provenance when the stored type can hold a borrow
(type_contains_ref). The stdlib csv package worked around it by
inlining its row loop. Lenders are now guarded by the element
type (and the Map key type) the same way; a stored type that
really can hold a borrow (struct with a & field, closure,
unbounded generic) keeps the escape check exactly as before.
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = r'''struct Box { r: &i64 }
struct Named { name: str }
fn rowText(row: &Vec<str>) -> str { return row[0] + "!" }
fn shout(s: &str) -> str { return s + "?" }
fn main() {
    var out: Vec<str> = []
    val rows: Vec<Vec<str>> = [["a"], ["b"]]
    for row in rows {
        out.push(rowText(&row))
    }
    out.insert(0, shout(&out[0]))
    println(out[0])
    println(out[1])
    println(out[2])
    var m: Map<str, str> = Map.new()
    val key = "k"
    m.set(shout(&key), rowText(&rows[0]))
    println(m.get("k?"))
    var nums: Vec<i64> = []
    var i = 0
    while i < 3 {
        val x = i + 10
        nums.push(x + len(shout(&key)))
        i += 1
    }
    println(nums[2])
    var named: Vec<Named> = []
    for row in rows {
        named.push(Named { name: rowText(&row) })
    }
    println(named[1].name)
    val outer = 42
    var boxes: Vec<Box> = []
    var j = 0
    while j < 2 {
        boxes.push(Box { r: &outer })
        j += 1
    }
    println(boxes[1].r)
}
'''
EXPECTED = "a!?\na!\nb!\na!\n14\nb!\n42\n"

NEGATIVES = [
    # Stored type really holds a borrow: push of &loop-local.
    ('''struct Box { r: &i64 }
fn main() {
    var out: Vec<Box> = []
    var i = 0
    while i < 3 {
        val x = i + 1
        out.push(Box { r: &x })
        i += 1
    }
    println(out.len())
}
''', "borrow of 'x' escapes into 'out'"),
    # Same through insert.
    ('''struct Box { r: &i64 }
fn main() {
    var out: Vec<Box> = []
    {
        val x = 5
        out.insert(0, Box { r: &x })
    }
    println(out.len())
}
''', "borrow of 'x' escapes into 'out'"),
    # Same through a Map value.
    ('''struct Box { r: &i64 }
fn main() {
    var m: Map<str, Box> = Map.new()
    {
        val x = 5
        m.set("k", Box { r: &x })
    }
    println(m.len())
}
''', "borrow of 'x' escapes into 'm'"),
    # Call result that hands the borrow back inside a struct.
    ('''struct Box { r: &i64 }
fn wrap(x: &i64) -> Box { return Box { r: x } }
fn main() {
    var out: Vec<Box> = []
    {
        val x = 5
        out.push(wrap(&x))
    }
    println(out.len())
}
''', "borrow of 'x' escapes into 'out'"),
]


def build_and_run(src, td, target=None, cc=None):
    path = os.path.join(td, "prog.kat")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("#strict\n" + src)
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


class OwnedPush81(unittest.TestCase):
    def test_c_clang_gcc_llvm_agree(self):
        for target, cc in cases():
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(PROG, td, target=target, cc=cc)
                self.assertEqual(r.returncode, 0,
                                 (target, cc, r.stdout, r.stderr))
                self.assertEqual(r.stdout, EXPECTED, (target, cc))

    def test_real_escapes_still_rejected(self):
        for src, needle in NEGATIVES:
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "prog.kat")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write("#strict\n" + src)
                r = subprocess.run(KATC + ["check", path],
                                   capture_output=True, text=True,
                                   timeout=60, cwd=td)
                self.assertNotEqual(r.returncode, 0, src)
                self.assertIn("error[E_BORROW]", r.stderr, src)
                self.assertIn(needle, r.stderr, src)

    def test_asan_ubsan_gcc(self):
        gcc = shutil.which("gcc")
        if not gcc:
            self.skipTest("gcc unavailable")
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "prog.kat")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("#strict\n" + PROG)
            c_path = os.path.join(td, "prog.c")
            r = subprocess.run(
                KATC + ["build", path, "--target", "c",
                        "-o", c_path],
                capture_output=True, text=True, timeout=120, cwd=td)
            self.assertEqual(r.returncode, 0, r.stderr)
            exe = os.path.join(td, "prog_asan")
            r = subprocess.run(
                [gcc, "-std=c99", "-Wall", "-Wextra", "-Werror",
                 "-fsanitize=address,undefined", "-g",
                 c_path, "-o", exe, "-lm", "-lpthread"],
                capture_output=True, text=True, timeout=120, cwd=td)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run([exe], capture_output=True,
                               text=True, timeout=30, cwd=td,
                               stdin=subprocess.DEVNULL)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout, EXPECTED)


if __name__ == "__main__":
    unittest.main()
