#!/usr/bin/env python3
"""Phase 2: Option/Result + ? and scoped Mutex<T>.

python3 -m unittest tests.test_errors_mutex -v
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]


def run_src(src, cmd="run"):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as f:
            f.write(src)
        return subprocess.run(KATC + [cmd, path], capture_output=True,
                              text=True, timeout=60)


class T(unittest.TestCase):
    def ok(self, src, expected):
        r = run_src(src)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), expected)

    def err(self, src, code):
        r = run_src(src, "check")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn(f"error[{code}]", r.stderr)

    def test_example(self):
        r = subprocess.run(
            KATC + ["run", os.path.join(ROOT, "examples",
                                        "errors.kat")],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip().split("\n")[:5],
                         ["10", "-1", "1", "true", "42"])

    def test_try_cleanup(self):
        # ? early return must run defers and drops (LIFO cleanup).
        self.ok(
            "#strict\n"
            "fn fail() -> Result<i64, str> { return Err(\"no\") }\n"
            "fn work() -> Result<i64, str> {\n"
            "    var s = \"x\" + strOf(1)\n"
            "    defer println(\"cleanup {s}\")\n"
            "    val v = fail()?\n"
            "    return Ok(v)\n"
            "}\n"
            "fn main() {\n"
            "    println(work().unwrapOr(-1))\n"
            "    println(allocLive())\n"
            "}\n",
            "cleanup x1\n-1\n0")

    def test_map_unwrap(self):
        self.ok(
            "#strict\n"
            "fn main() {\n"
            "    val a: Option<i64> = Some(20)\n"
            "    println(a.isSome())\n"
            "    println(a.map(|v| v + 1).unwrap())\n"
            "    val b: Result<i64, str> = Err(\"bad\")\n"
            "    println(b.map(|v| v + 1).isErr())\n"
            "}\n",
            "true\n21\ntrue")

    def test_try_misuse(self):
        self.err("#strict\nfn main() {\n val x = 1?\n println(x)\n}\n",
                 "E_TRY")
        self.err(
            "#strict\n"
            "fn f() -> Option<i64> { return None }\n"
            "fn main() {\n val x = f()?\n println(x)\n}\n",
            "E_TRY")
        self.err(
            "#strict\n"
            "fn f() -> Result<i64, str> { return Err(\"x\") }\n"
            "fn g() -> Result<i64, i64> {\n val v = f()?\n return Ok(v)\n}\n"
            "fn main() { println(g().isErr()) }\n",
            "E_TRY")

    def test_mutex_scoped(self):
        self.ok(
            "#strict\n"
            "fn main() {\n"
            "    val m = mutex<str>(\"a\")\n"
            "    m.lock { data => data += \"b\" }\n"
            "    println(m.lock { data => data })\n"
            "}\n",
            "ab")

    def test_mutex_generic_and_nested(self):
        # Regression: mutex<T> inside a generic fn ICE'd the
        # C backend (mutex_new annotation never substituted),
        # and a nested lock's &mut Mutex receiver emitted a
        # handle pointer where a handle was expected. The
        # <T: Send> bound is required since Send/Sync landed:
        # the payload crosses to whichever thread locks it.
        self.ok(
            "#nonstrict\n"
            "fn make<T: Send>(v: T) -> Mutex<T> { return mutex<T>(v) }\n"
            "fn main() {\n"
            "    val m = make(41)\n"
            "    m.lock { data => data += 1 }\n"
            "    println(m.lock { data => data })\n"
            "    val outer = mutex<Mutex<i64>>(mutex<i64>(9))\n"
            "    println(outer.lock { data => "
            "data.lock { inner => inner } })\n"
            "}\n",
            "42\n9")

    @unittest.skipUnless(shutil.which("gcc"), "gcc needed for TSan")
    def test_mutex_stress_tsan(self):
        src = (
            "#strict\n"
            "fn main() {\n"
            "    val m = mutex<i64>(0)\n"
            "    val done = chan<i64>(8)\n"
            "    for _t in 0..8 {\n"
            "        spawn {\n"
            "            for _i in 0..1000 {\n"
            "                m.lock { data => data += 1 }\n"
            "            }\n"
            "            done.send(1)\n"
            "        }\n"
            "    }\n"
            "    var got = 0\n"
            "    for _t in 0..8 { got += done.recv() }\n"
            "    println(m.lock { data => data })\n"
            "    println(got)\n"
            "}\n")
        with tempfile.TemporaryDirectory() as td:
            kat = os.path.join(td, "s.kat")
            c = os.path.join(td, "s.c")
            exe = os.path.join(td, "s-tsan")
            with open(kat, "w", encoding="utf-8") as f:
                f.write(src)
            r = subprocess.run(KATC + ["build", kat, "--emit-c", c,
                                       "-o", os.path.join(td, "s")],
                               capture_output=True, text=True,
                               timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run(
                ["gcc", "-std=c99", "-Wall", "-Wextra", "-Werror",
                 "-fsanitize=thread", "-g", c, "-o", exe,
                 "-lm", "-lpthread", "-ldl"],
                capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            cmd = [exe]
            if shutil.which("setarch"):
                cmd = ["setarch", os.uname().machine, "-R", exe]
            r = subprocess.run(cmd, capture_output=True, text=True,
                               timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout.strip(), "8000\n8")
            self.assertNotIn("ThreadSanitizer", r.stderr)


if __name__ == "__main__":
    unittest.main()
