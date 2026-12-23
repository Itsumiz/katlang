#!/usr/bin/env python3
"""Slice 66: located channel/lock/select panics, both backends.

Slice 65 located Vec/Map method panics but channel and lock
misuse stayed bare: send/recv on a closed channel, negative or
huge chan capacity, select with all channels closed, and the
slice-63 held-lock panics (Mutex re-entry, RwLock upgrade,
read-inside-write) printed "kat: panic: <msg>" with no site.
Now they carry the exact call site
("kat: panic: <file>:<line>: <msg>", exit 101), byte-identical
on C99 and LLVM, including an imported file. Runtime-internal
callers (parallel-for / spawn done channels) keep the plain
form. WASM channel-would-block stays bare (no site threaded
through the wait helpers yet).
"""
import os, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

# name -> (body after #strict, panic line, stdout, message)
PANICS = {
    "send_closed": (
        "fn main() {\n    val c = chan<i64>(1)\n"
        "    c.close()\n    c.send(1)\n}\n",
        5, "", "send on closed channel"),
    "recv_closed": (
        "fn main() {\n    val c = chan<i64>(1)\n"
        "    c.close()\n    println(c.recv())\n}\n",
        5, "", "recv from closed channel"),
    "neg_cap": (
        "fn main() {\n    val c = chan<i64>(0 - 1)\n"
        "    println(c.len())\n}\n",
        3, "", "chan capacity cannot be negative"),
    "huge_cap": (
        "fn main() {\n    val c = chan<i64>(100000000)\n"
        "    println(c.len())\n}\n",
        3, "", "chan capacity too large"),
    "select_closed": (
        "fn main() {\n    val c = chan<i64>(1)\n"
        "    c.close()\n    select {\n"
        "        v = c.recv() => println(v),\n    }\n}\n",
        5, "", "select: all channels closed"),
    "mutex_reenter": (
        "fn main() {\n    val m = mutex<i64>(1)\n"
        "    m.lock { d =>\n        println(d)\n"
        "        m.lock { e => println(e) }\n    }\n}\n",
        6, "1\n",
        "Mutex locked again by the same thread (deadlock): "
        "restructure so the inner lock is not taken while "
        "the outer is held"),
    "rw_upgrade": (
        "fn main() {\n    val rw = rwlock<i64>(1)\n"
        "    rw.read { d =>\n        println(d)\n"
        "        rw.write { e => println(e) }\n    }\n}\n",
        6, "1\n",
        "RwLock write lock while this thread already holds "
        "it (deadlock): read-to-write upgrade and write "
        "re-entry cannot proceed"),
    "rw_read_in_write": (
        "fn main() {\n    val rw = rwlock<i64>(1)\n"
        "    rw.write { d =>\n        println(d)\n"
        "        rw.read { e => println(e) }\n    }\n}\n",
        6, "1\n",
        "RwLock read lock while this thread holds the "
        "write lock (deadlock)"),
}

OK_BODY = """fn main() {
    val c = chan<i64>(2)
    c.send(40)
    c.send(2)
    println(c.recv() + c.recv())
    val m = mutex<i64>(7)
    m.lock { d => println(d) }
    val rw = rwlock<i64>(8)
    rw.read { d => println(d) }
    rw.write { d => println(d) }
    val s = chan<i64>(1)
    s.send(9)
    select {
        v = s.recv() => println(v),
    }
    var total = 0
    val out = chan<i64>(4)
    parallel for x in [1, 2, 3] {
        out.send(x)
    }
    out.close()
    for v in out {
        total += v
    }
    println(total)
}
"""
OK_EXPECTED = "42\n7\n8\n8\n9\n6\n"


def build_and_run(src, target, td, name="prog.kat"):
    path = os.path.join(td, name)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(src)
    exe = os.path.join(td, "prog")
    args = ["build", path, "-o", exe]
    if target:
        args += ["--target", target]
    r = subprocess.run(KATC + args, capture_output=True,
                       text=True, timeout=120, cwd=td)
    if r.returncode != 0:
        return path, r
    # A regression here can deadlock; the timeout turns that
    # into a test failure instead of a stuck suite.
    return path, subprocess.run([exe], capture_output=True,
                                text=True, timeout=30, cwd=td,
                                stdin=subprocess.DEVNULL)


class LocatedChanLockPanics66(unittest.TestCase):
    def test_located_panics_both_backends(self):
        for name, (body, line, out, msg) in PANICS.items():
            outputs = []
            for target in (None, "llvm"):
                with self.subTest(case=name,
                                  target=target or "c99"):
                    with tempfile.TemporaryDirectory() as td:
                        path, r = build_and_run(
                            "#strict\n" + body, target, td)
                        self.assertEqual(r.returncode, 101,
                                         r.stdout + r.stderr)
                        self.assertEqual(r.stdout, out)
                        self.assertEqual(
                            r.stderr,
                            f"kat: panic: {path}:{line}: {msg}\n")
                        outputs.append(r.stderr.replace(path,
                                                        "<file>"))
            self.assertEqual(outputs[0], outputs[1])

    def test_imported_file_location(self):
        lib = ("#strict\npub fn boom() {\n"
               "    val c = chan<i64>(1)\n"
               "    c.close()\n    c.send(1)\n}\n")
        main = ("#strict\nimport \"lib.kat\"\nfn main() {\n"
                "    boom()\n}\n")
        for target in (None, "llvm"):
            with self.subTest(target=target or "c99"):
                with tempfile.TemporaryDirectory() as td:
                    with open(os.path.join(td, "lib.kat"),
                              "w", encoding="utf-8") as fh:
                        fh.write(lib)
                    _path, r = build_and_run(main, target, td,
                                             "main.kat")
                    lib_path = os.path.join(td, "lib.kat")
                    self.assertEqual(r.returncode, 101,
                                     r.stdout + r.stderr)
                    self.assertEqual(
                        r.stderr,
                        f"kat: panic: {lib_path}:5: "
                        "send on closed channel\n")

    def test_happy_path_unchanged(self):
        for target in (None, "llvm"):
            with self.subTest(target=target or "c99"):
                with tempfile.TemporaryDirectory() as td:
                    _path, r = build_and_run("#strict\n" + OK_BODY,
                                             target, td)
                    self.assertEqual(r.returncode, 0,
                                     r.stdout + r.stderr)
                    self.assertEqual(r.stdout, OK_EXPECTED)


if __name__ == "__main__":
    unittest.main()
