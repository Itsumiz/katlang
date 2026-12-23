#!/usr/bin/env python3
"""exec() returns the child's exit code, not the raw wait status.

Before the fix exec("false") was 256 and exec("exit 3") was 768 on
POSIX (system()'s wait status leaked through), so the natural
`if exec(cmd) != 0` worked but any exact-code check silently broke.
Signal death reports 128+signum (shell convention).
python3 -m unittest tests.test_exec_exit_code -v  (from repo root)
"""
import os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

SRC = """#strict
fn main() {
    println(exec("true"))
    println(exec("false"))
    println(exec("exit 3"))
    println(exec("exit 255"))
    println(exec("kill -TERM $$"))
}
"""

@unittest.skipUnless(os.name == "posix", "wait-status decoding is POSIX")
class ExecExitCode(unittest.TestCase):
    def test_exit_codes_not_wait_status(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "prog.kat")
            with open(path, "w", encoding="utf-8") as f:
                f.write(SRC)
            out = os.path.join(td, "prog")
            r = subprocess.run(KATC + ["build", path, "-o", out],
                               capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            run = subprocess.run([out], capture_output=True, text=True,
                                 timeout=30)
            self.assertEqual(run.returncode, 0, run.stderr)
            # true=0, false=1, exit 3, exit 255, SIGTERM -> 128+15
            self.assertEqual(run.stdout.split(), ["0", "1", "3", "255", "143"])

if __name__ == "__main__":
    unittest.main()
