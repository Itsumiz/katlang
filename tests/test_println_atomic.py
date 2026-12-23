#!/usr/bin/env python3
"""println/eprintln are atomic per line across threads.

Regression: println lowered to two unlocked writes (value, then
"\\n"), so parallel/spawn output interleaved mid-line
("2223" + blank line instead of "22\\n23\\n"). Each println must
land as one whole line; order between threads is unspecified.
"""
import os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

def run_src(src):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as f:
            f.write(src)
        return subprocess.run(KATC + ["run", path],
                              capture_output=True, text=True, timeout=60)

class PrintlnAtomic(unittest.TestCase):
    def test_parallel_println_lines_whole(self):
        r = run_src("""
#strict
fn main() {
    var xs: Vec<i64> = Vec.new()
    for i in 0..200 { xs.push(i) }
    parallel for x in xs {
        println(x)
    }
    println("done")
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = r.stdout.splitlines()
        self.assertEqual(lines[-1], "done")
        nums = lines[:-1]
        self.assertEqual(len(nums), 200, nums)
        # every line is exactly one number, each exactly once
        self.assertEqual(sorted(int(n) for n in nums), list(range(200)))

    def test_spawn_eprintln_lines_whole(self):
        r = run_src("""
#strict
fn main() {
    val done = chan<bool>(8)
    for t in 0..8 {
        spawn {
            for i in 0..50 {
                eprintln(strOf(t * 1000 + i))
            }
            done.send(true)
        }
    }
    for _t in 0..8 { println(done.recv()) }
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = r.stderr.splitlines()
        self.assertEqual(len(lines), 400, lines[:20])
        want = sorted(t * 1000 + i for t in range(8) for i in range(50))
        self.assertEqual(sorted(int(n) for n in lines), want)

    def test_println_types_unchanged(self):
        r = run_src("""
enum Color { Red, Blue }
fn main() {
    println(42)
    println(1.5)
    println(true)
    println("hi")
    println(Color.Blue)
    print("a")
    print(1)
    println("")
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(),
                         ["42", "1.5", "true", "hi", "Blue", "a1"])

if __name__ == "__main__":
    unittest.main()
