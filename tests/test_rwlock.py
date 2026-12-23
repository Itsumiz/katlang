"""Scoped RwLock<T>: read lends &T, write lends &mut T.

Regression pinned here: the Windows runtime's kat_rwlock_unlock was
a no-op, so the first read/write on Windows never released the
SRWLOCK and the next writer deadlocked. Unlock is now split into
kat_rwlock_unlock_read (ReleaseSRWLockShared) and
kat_rwlock_unlock_write (ReleaseSRWLockExclusive); POSIX maps both
to pthread_rwlock_unlock, WASM both to no-ops.

python3 -m unittest tests.test_rwlock -v
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]


def run_src(src, cmd="run"):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as f:
            f.write(src)
        return subprocess.run(KATC + [cmd, path], capture_output=True,
                              text=True, timeout=60)


class RwLock(unittest.TestCase):
    def ok(self, src, expected):
        r = run_src(src)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), expected)

    def err(self, src, code):
        r = run_src(src, "check")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn(f"error[{code}]", r.stderr)

    def test_read_write_strict(self):
        self.ok(
            "#strict\n"
            "fn main() {\n"
            "    val m = rwlock<str>(\"a\")\n"
            "    m.write { data => data += \"b\" }\n"
            "    println(m.read { data => data })\n"
            "    println(m.read { data => len(data) })\n"
            "}\n",
            "ab\n2")

    def test_str_read_len_and_copy_out_is_isolated(self):
        # &str inside read is the string value (len/data.len() were
        # strlen of the slot pointer before), and returning the
        # payload deep-copies it under the lock: later writes do
        # not change the copy.
        self.ok(
            "#strict\n"
            "fn main() {\n"
            "    val m = rwlock<str>(\"a\")\n"
            "    m.write { d => d += \"b\" }\n"
            "    println(m.read { d => len(d) })\n"
            "    println(m.read { d => d.len() })\n"
            "    val copy = m.read { d => d }\n"
            "    m.write { d => d += \"c\" }\n"
            "    println(copy)\n"
            "    println(m.read { d => d })\n"
            "}\n",
            "2\n2\nab\nabc")

    def test_owned_payload_cannot_escape_lock(self):
        # Returning an owned payload (Vec/Map/struct) would shallow
        # -copy it out: aliasing the locked value + double drop.
        # Same rule on Mutex.lock.
        self.err("#strict\nfn main() {\n"
                 "    val m = rwlock<Vec<i64>>(vecNew<i64>())\n"
                 "    var stolen = m.read { d => d }\n"
                 "    println(stolen.len())\n}\n", "E_BORROW")
        self.err("#strict\nfn main() {\n"
                 "    val m = mutex<Vec<i64>>(vecNew<i64>())\n"
                 "    var stolen = m.lock { d => d }\n"
                 "    println(stolen.len())\n}\n", "E_BORROW")

    def test_nonstrict(self):
        self.ok(
            "#nonstrict\n"
            "fn main() {\n"
            "    val m = rwlock<i64>(41)\n"
            "    m.write { d => d += 1 }\n"
            "    println(m.read { d => d })\n"
            "}\n",
            "42")

    def test_pointed_errors(self):
        # No Mutex-style lock() on RwLock.
        self.err("#strict\nfn main() {\n"
                 "    val m = rwlock<i64>(1)\n"
                 "    m.lock { d => d }\n}\n", "E_NAME")
        # Read closure gets &T: mutation is rejected.
        r = run_src("#strict\nfn main() {\n"
                    "    val m = rwlock<i64>(1)\n"
                    "    m.read { d => d += 1 }\n}\n", "check")
        self.assertNotEqual(r.returncode, 0)
        # Read borrow cannot be upgraded to &mut.
        self.err("#strict\n"
                 "fn bump(x: &mut i64) { x += 1 }\n"
                 "fn main() {\n"
                 "    val m = rwlock<i64>(1)\n"
                 "    m.read { d => bump(d) }\n}\n", "E_TYPE")
        # Exactly one closure.
        self.err("#strict\nfn main() {\n"
                 "    val m = rwlock<i64>(1)\n"
                 "    m.read()\n}\n", "E_ARITY")

    def test_emitted_c_unlocks_by_kind(self):
        src = ("#strict\nfn main() {\n"
               "    val m = rwlock<i64>(1)\n"
               "    m.write { d => d += 1 }\n"
               "    println(m.read { d => d })\n}\n")
        with tempfile.TemporaryDirectory() as td:
            kat = os.path.join(td, "p.kat")
            c = os.path.join(td, "p.c")
            with open(kat, "w", encoding="utf-8") as f:
                f.write(src)
            r = subprocess.run(
                KATC + ["build", kat, "--emit-c", c,
                        "-o", os.path.join(td, "p")],
                capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(c, encoding="utf-8") as f:
                emitted = f.read()
        # Call sites pick the unlock matching the lock kind, and the
        # Windows runtime really releases both SRW modes (the old
        # single unlock was a Windows no-op).
        self.assertIn("kat_rwlock_unlock_read(kat_m_", emitted)
        self.assertIn("kat_rwlock_unlock_write(kat_m_", emitted)
        self.assertIn("ReleaseSRWLockShared", emitted)
        self.assertIn("ReleaseSRWLockExclusive", emitted)
        self.assertNotIn("kat_rwlock_unlock(void* p){ (void)p; }",
                         emitted)

    @unittest.skipUnless(shutil.which("gcc"), "gcc needed for TSan")
    def test_readers_writers_tsan(self):
        src = (
            "#strict\n"
            "fn main() {\n"
            "    val m = rwlock<i64>(0)\n"
            "    val done = chan<i64>(8)\n"
            "    for _t in 0..4 {\n"
            "        spawn {\n"
            "            for _i in 0..250 {\n"
            "                m.write { data => data += 1 }\n"
            "            }\n"
            "            done.send(1)\n"
            "        }\n"
            "        spawn {\n"
            "            var seen = 0\n"
            "            for _i in 0..250 {\n"
            "                seen += m.read { data => data }\n"
            "            }\n"
            "            if seen < 0 { println(\"neg\") }\n"
            "            done.send(1)\n"
            "        }\n"
            "    }\n"
            "    var got = 0\n"
            "    for _t in 0..8 { got += done.recv() }\n"
            "    println(m.read { data => data })\n"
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
            self.assertEqual(r.stdout.strip(), "1000\n8")


if __name__ == "__main__":
    unittest.main()
