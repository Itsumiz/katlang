#!/usr/bin/env python3
"""Slice 82: move-in-loop + reinitialize is legal in #strict.

`out.push(cur); cur = ""` inside a loop was E_MOVE "cannot move
'cur' inside a loop" even though the hint itself said "reassign it
before reuse". The blanket ban in use_var is now a deferred verdict:
the move is recorded on the innermost loop frame and judged when the
body has been checked -- legal iff the var is reinitialized on every
path that can repeat the loop (fall-through end state live, continue
only after reassign). A break while moved leaves the var moved after
the loop (reinitializable there); while-condition moves stay banned
(the condition re-runs before any body reassign). Branch merging now
also counts reinitialization: moved before an if/match but reassigned
on every fall-through branch/arm is live after.
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = r'''struct Named { name: str }
fn main() {
    var out: Vec<str> = []
    var cur = "seed"
    for i in 0..3 {
        cur = cur + "-{i}"
        out.push(cur)
        cur = ""
    }
    println(out[0])
    println(out[2])
    println(cur.len())
    var rows: Vec<Named> = []
    var row = Named { name: "r0" }
    var i = 0
    while i < 3 {
        rows.push(row)
        row = Named { name: "r{i + 1}" }
        i += 1
    }
    println(rows[2].name)
    println(row.name)
    val words: Vec<str> = ["a", "b", "c"]
    var acc = "start"
    for w in words {
        out.push(acc)
        acc = w + ""
    }
    println(out[3])
    println(acc)
    var cur2 = "a"
    for j in 0..3 {
        out.push(cur2)
        if j == 1 { cur2 = "one" } else { cur2 = "x{j}" }
    }
    println(out[6])
    println(cur2)
    var cur3 = "a"
    for j in 0..3 {
        out.push(cur3)
        match j {
            1 => { cur3 = "uno" }
            _ => { cur3 = "y{j}" }
        }
    }
    println(out[9])
    println(cur3)
    var cur4 = "a"
    for j in 0..5 {
        out.push(cur4)
        cur4 = "z{j}"
        if j == 1 { continue }
        cur4 = cur4 + "!"
    }
    println(out[12])
    println(cur4)
    var cur5 = "keep"
    for _j in 0..3 {
        out.push(cur5)
        break
    }
    cur5 = "after"
    println(cur5)
    println(out[15])
}
'''
EXPECTED = ("seed-0\n-2\n0\nr2\nr3\nstart\nc\na\nx2\n"
            "a\ny2\na\nz4!\nafter\nz2!\n")

NEGATIVES = [
    # No reassign: next iteration would move again.
    ('''fn main() {
    var out: Vec<str> = []
    var cur = "a"
    for i in 0..3 { out.push(cur) }
    println(out.len())
}
''', "error[E_MOVE]", "inside a loop"),
    # Continue before the reassign repeats with a moved var.
    ('''fn main() {
    var out: Vec<str> = []
    var cur = "a"
    for i in 0..3 {
        out.push(cur)
        if i == 1 { continue }
        cur = "x{i}"
    }
    println(out.len())
}
''', "error[E_MOVE]", "cannot continue"),
    # Labeled continue to the outer loop, same hole.
    ('''fn main() {
    var out: Vec<str> = []
    var cur = "a"
    outer: for i in 0..3 {
        out.push(cur)
        for j in 0..2 {
            if j == 1 { continue outer }
        }
        cur = "x{i}"
    }
    println(out.len())
}
''', "error[E_MOVE]", "cannot continue"),
    # Reassign in only one branch: the other path repeats moved.
    ('''fn main() {
    var out: Vec<str> = []
    var cur = "a"
    for i in 0..3 {
        out.push(cur)
        if i == 1 { cur = "one" }
    }
    println(out.len())
}
''', "error[E_MOVE]", "inside a loop"),
    # Break while moved: moved after the loop until reassigned.
    ('''fn main() {
    var out: Vec<str> = []
    var cur = "a"
    for i in 0..3 {
        out.push(cur)
        break
    }
    println(cur)
}
''', "error[E_MOVE]", "use of moved value 'cur'"),
    # While-condition move stays banned (re-runs before the body).
    ('''fn eat(s: str) -> bool { println(s); return true }
fn main() {
    var s = "x"
    var i = 0
    while i < 2 && eat(s) { i += 1; s = "y" }
}
''', "error[E_MOVE]", "inside a loop"),
    # Inner loop repeats before the outer reassign runs.
    ('''fn main() {
    var out: Vec<str> = []
    var cur = "a"
    for i in 0..3 {
        for j in 0..2 { out.push(cur) }
        cur = "x{i}"
    }
    println(out.len())
}
''', "error[E_MOVE]", "inside a loop"),
    # Use between move and reassign is still use-after-move.
    ('''fn main() {
    var out: Vec<str> = []
    var cur = "a"
    for i in 0..3 {
        out.push(cur)
        println(cur)
        cur = "x{i}"
    }
}
''', "error[E_MOVE]", "use of moved value 'cur'"),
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


class LoopReinit82(unittest.TestCase):
    def test_c_clang_gcc_llvm_agree(self):
        for target, cc in cases():
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(PROG, td, target=target, cc=cc)
                self.assertEqual(r.returncode, 0,
                                 (target, cc, r.stdout, r.stderr))
                self.assertEqual(r.stdout, EXPECTED, (target, cc))

    def test_unsound_shapes_still_rejected(self):
        for src, code, needle in NEGATIVES:
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "prog.kat")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write("#strict\n" + src)
                r = subprocess.run(KATC + ["check", path],
                                   capture_output=True, text=True,
                                   timeout=60, cwd=td)
                self.assertNotEqual(r.returncode, 0, src)
                self.assertIn(code, r.stderr, src)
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
