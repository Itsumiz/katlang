"""Emitted C99 must compile -Wall -Wextra -Werror clean
(AGENTS.md hard law). Regression: Vec<Point>.fill emitted
`x = x;` for copy element types, which clang rejects as
-Wself-assign; the identity copy now emits nothing."""
import os, shutil, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

SRC = """#strict
struct Point { x: i64, y: i64 }
fn main() {
  val xs: Vec<Point> = [Point { x: 1, y: 2 }]
  println(xs[0].x)
}
"""


class EmittedCWerror(unittest.TestCase):
    def test_vec_struct_fill_emitted_c_is_werror_clean(self):
        cc = shutil.which("clang") or shutil.which("gcc")
        if not cc:
            self.skipTest("no C compiler")
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "main.kat")
            c = os.path.join(td, "main.c")
            exe = os.path.join(td, "prog")
            open(src, "w").write(SRC)
            r = subprocess.run(KATC + ["build", src, "--emit-c", c,
                                       "-o", exe],
                               capture_output=True, text=True,
                               timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertNotIn("x = x;", open(c).read())
            r = subprocess.run([cc, "-std=c99", "-Wall", "-Wextra",
                                "-Werror", "-c", c, "-o",
                                os.path.join(td, "main.o")],
                               capture_output=True, text=True,
                               timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
