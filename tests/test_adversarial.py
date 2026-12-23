#!/usr/bin/env python3
"""Adversarial soundness suite: every program in tests/adversarial/
must be rejected at compile time with a pointed error (they were
ASan-confirmed UAF/aliasing holes before the Phase 1 fixes), and the
positive RAII programs must run leak-free under ASan+UBSan.

python3 -m unittest tests.test_adversarial -v
"""
import glob
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

# filename prefix -> expected error code
EXPECTED = {
    "01": "E_MOVE", "03": "E_MOVE", "18": "E_MOVE", "22": "E_MOVE",
    "33": "E_BORROW", "51": "E_BORROW", "54": "E_BORROW",
    "56": "E_MOVE", "57": "E_BORROW", "62": "E_THREAD",
    "63": "E_THREAD", "68": "E_BORROW", "74": "E_BORROW",
    # 75: Send/Sync (2026-12-23) rejects chan<Box> at creation with
    # E_THREAD before the borrow escape is even reached -- earlier
    # and more pointed than the old E_BORROW.
    "75": "E_THREAD", "76": "E_BORROW", "88": "E_MOVE",
    "96": "E_MOVE", "99": "E_BORROW", "100": "E_BORROW",
    "102": "E_BORROW", "104": "E_MOVE", "111": "E_BORROW",
    "117": "E_BORROW",
}


def check(path):
    return subprocess.run(KATC + ["check", path], capture_output=True,
                          text=True, timeout=60)


class AdversarialRejected(unittest.TestCase):
    def test_all_rejected_with_codes(self):
        files = sorted(glob.glob(os.path.join(
            ROOT, "tests", "adversarial", "*.kat")))
        self.assertGreaterEqual(len(files), 20)
        for path in files:
            name = os.path.basename(path)
            prefix = name.split("_")[0]
            with self.subTest(name=name):
                r = check(path)
                self.assertNotEqual(r.returncode, 0,
                                    f"{name} was accepted:\n{r.stdout}")
                self.assertIn(f"error[{EXPECTED[prefix]}]", r.stderr,
                              f"{name}:\n{r.stderr}")


CHURN = """#strict
struct User { name: str, tags: Vec<str> }
enum Shape { Named(str), Unit }
fn make(i: i64) -> User {
    var tags: Vec<str> = Vec.new()
    tags.push("t" + strOf(i))
    tags.push("u" + strOf(i))
    return User { name: "user-" + strOf(i), tags: tags }
}
fn main() {
    var total = 0
    for i in 0..2000 {
        var u = make(i)
        var m: Map<str, str> = Map.new()
        m.set("k" + strOf(i), "v" + strOf(i))
        m.set("k" + strOf(i), "w" + strOf(i))
        var s = "a" + strOf(i)
        s = "b" + strOf(i)
        s = s
        var sh = Shape.Named("n" + strOf(i))
        if i % 2 == 0 {
            var moved = u
            total += len(moved.name)
        } else {
            total += len(u.name)
        }
        total += len(s)
        match sh {
            Shape.Named(n) => { total += len(n) }
            Shape.Unit => { total += 1 }
        }
    }
    println(total)
    println(allocLive())
}
"""

DEFER_ORDER = """#strict
fn trace(tag: str) -> str {
    println(tag)
    return tag
}
fn main() {
    var s = trace("decl")
    defer println("defer1 {s}")
    {
        var t = trace("inner")
        defer println("defer2 {t}")
        println("body")
    }
    println("after")
    println(allocLive())
}
"""


def build_asan(src):
    td = tempfile.mkdtemp()
    kat = os.path.join(td, "prog.kat")
    with open(kat, "w", encoding="utf-8") as f:
        f.write(src)
    c = os.path.join(td, "prog.c")
    r = subprocess.run(KATC + ["build", kat, "--emit-c", c,
                               "-o", os.path.join(td, "prog")],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    exe = os.path.join(td, "prog-asan")
    cc = shutil.which("gcc") or shutil.which("cc")
    r = subprocess.run(
        [cc, "-std=c99", "-Wall", "-Wextra", "-Werror",
         "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
         "-g", c, "-o", exe, "-lm", "-lpthread", "-ldl"],
        capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    env = dict(os.environ, ASAN_OPTIONS="detect_leaks=1")
    return subprocess.run([exe], capture_output=True, text=True,
                          timeout=120, env=env)


@unittest.skipUnless(shutil.which("gcc") or shutil.which("cc"),
                     "no C compiler for sanitizer gate")
class SanitizerGate(unittest.TestCase):
    def test_churn_leak_free(self):
        r = build_asan(CHURN)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(r.stdout.strip().endswith("\n0"), r.stdout)

    def test_defer_order_and_drops(self):
        r = build_asan(DEFER_ORDER)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout.strip().split("\n"),
            ["decl", "inner", "body", "defer2 inner", "after",
             "0", "defer1 decl"])  # literal, unregistered

    def test_examples_sanitizer_clean(self):
        for name in ("hello.kat", "fib.kat", "generics.kat"):
            with self.subTest(name=name):
                path = os.path.join(ROOT, "examples", name)
                with open(path, encoding="utf-8") as f:
                    r = build_asan(f.read())
                self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
