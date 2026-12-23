#!/usr/bin/env python3
"""Slice 63: same-thread lock re-entry panics, both backends.

Before: locking a Mutex you already hold (directly, through
an alias copy of the handle, or through a fn parameter),
upgrading an RwLock read lock to write, taking a read lock
inside the write lock, or re-entering a write lock all
deadlocked silently forever on C99 and LLVM -- no output,
no error, a hung program. Now a per-thread held-lock list
(thread-local, so legit cross-thread contention never
touches it) is checked before acquiring and the program
panics pointedly (exit 101), like send on a closed channel.
Recursive read locks and nesting *different* locks stay
legal, sequential relocking works, and contended counters
still land exact.
"""
import os, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

OK_BODY = """fn bump(m: Mutex<i64>) {
    m.lock { d => d += 1 }
}
fn main() {
    val m = mutex<i64>(0)
    val other = mutex<i64>(10)
    // Nesting different locks and sequential relock are fine.
    m.lock { d =>
        other.lock { e => d += e }
    }
    bump(m)
    bump(m)
    println(m.lock { d => d })
    val rw = rwlock<i64>(5)
    // Recursive read is legal.
    println(rw.read { d => rw.read { e => d + e } })
    rw.write { d => d += 1 }
    println(rw.read { d => d })
    // Real contention: 8 threads x 2000 increments, exact.
    val counter = mutex<i64>(0)
    val done = chan<i64>(8)
    for _t in 0..8 {
        spawn {
            for _i in 0..2000 { counter.lock { d => d += 1 } }
            done.send(1)
        }
    }
    var joined = 0
    for _t in 0..8 { joined += done.recv() }
    println(counter.lock { d => d })
    println(joined)
    println(allocLive())
}
"""
OK_EXPECTED = "12\n10\n6\n16000\n8\n"

PANICS = {
    "mutex_direct": (
        "fn main() {\n"
        "    val m = mutex<i64>(1)\n"
        "    m.lock { d => println(d);"
        " m.lock { e => println(e) } }\n"
        "    println(\"done\")\n}\n",
        "1\n", "Mutex locked again by the same thread"),
    "mutex_alias": (
        "fn main() {\n"
        "    val m = mutex<i64>(1)\n"
        "    val alias = m\n"
        "    m.lock { d => alias.lock { e => println(e) } }\n"
        "    println(\"done\")\n}\n",
        "", "Mutex locked again by the same thread"),
    "mutex_via_fn": (
        "fn again(m: Mutex<i64>) {\n"
        "    m.lock { d => println(d) }\n}\n"
        "fn main() {\n"
        "    val m = mutex<i64>(1)\n"
        "    m.lock { d => again(m) }\n"
        "    println(\"done\")\n}\n",
        "", "Mutex locked again by the same thread"),
    "rw_upgrade": (
        "fn main() {\n"
        "    val rw = rwlock<i64>(1)\n"
        "    rw.read { d => println(d);"
        " rw.write { e => println(e) } }\n"
        "    println(\"done\")\n}\n",
        "1\n", "RwLock write lock while this thread"),
    "rw_read_in_write": (
        "fn main() {\n"
        "    val rw = rwlock<i64>(1)\n"
        "    rw.write { d => println(d);"
        " rw.read { e => println(e) } }\n"
        "    println(\"done\")\n}\n",
        "1\n", "RwLock read lock while this thread"),
    "rw_write_reenter": (
        "fn main() {\n"
        "    val rw = rwlock<i64>(1)\n"
        "    rw.write { d => println(d);"
        " rw.write { e => println(e) } }\n"
        "    println(\"done\")\n}\n",
        "1\n", "RwLock write lock while this thread"),
}


def build_and_run(src, target):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(src)
        exe = os.path.join(td, "prog")
        args = ["build", path, "-o", exe]
        if target:
            args += ["--target", target]
        r = subprocess.run(KATC + args, capture_output=True,
                           text=True, timeout=120, cwd=td)
        if r.returncode != 0:
            return r
        # A regression here hangs forever; the timeout turns
        # that into a test failure instead of a stuck suite.
        return subprocess.run([exe], capture_output=True,
                              text=True, timeout=30, cwd=td,
                              stdin=subprocess.DEVNULL)


class LockReentry63(unittest.TestCase):
    def test_legal_locking_both_backends(self):
        for target in (None, "llvm"):
            with self.subTest(target=target or "c99"):
                r = build_and_run("#strict\n" + OK_BODY, target)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                lines = r.stdout.splitlines()
                self.assertEqual("\n".join(lines[:5]) + "\n",
                                 OK_EXPECTED)
                # m/other/rw/counter/done handles still alive.
                self.assertTrue(lines[5].isdigit(), r.stdout)

    def test_reentry_panics_both_backends(self):
        for name, (body, want_out, want_msg) in PANICS.items():
            for target in (None, "llvm"):
                with self.subTest(case=name,
                                  target=target or "c99"):
                    r = build_and_run("#strict\n" + body, target)
                    self.assertEqual(r.returncode, 101,
                                     r.stdout + r.stderr)
                    self.assertEqual(r.stdout, want_out)
                    # Slice 66: located panic, exact site
                    # asserted in test_located_chan_lock_panics66.
                    self.assertTrue(
                        r.stderr.startswith("kat: panic: "),
                        r.stderr)
                    self.assertIn("prog.kat:", r.stderr)
                    self.assertIn(want_msg, r.stderr)
                    self.assertIn("(deadlock)", r.stderr)

    def test_nonstrict_void_lock_closure(self):
        # Regression found en route: a #nonstrict lock
        # closure ending in a void expression (println) --
        # and main ending in a void lock call -- ICE'd on
        # C99 (the GC return path wrapped the void value
        # in __auto_type). LLVM was fine.
        body = ("fn main() {\n"
                "    val m = mutex<i64>(1)\n"
                "    m.lock { d => println(d) }\n"
                "    val rw = rwlock<str>(\"hi\")\n"
                "    rw.read { d => println(d) }\n"
                "    m.lock { d => d += 1 }\n"
                "}\n")
        for target in (None, "llvm"):
            with self.subTest(target=target or "c99"):
                r = build_and_run("#nonstrict\n" + body, target)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                self.assertEqual(r.stdout, "1\nhi\n")

    def test_reentry_panics_nonstrict(self):
        body = PANICS["mutex_direct"][0]
        for target in (None, "llvm"):
            with self.subTest(target=target or "c99"):
                r = build_and_run("#nonstrict\n" + body, target)
                self.assertEqual(r.returncode, 101,
                                 r.stdout + r.stderr)
                self.assertIn("Mutex locked again", r.stderr)


if __name__ == "__main__":
    unittest.main()
