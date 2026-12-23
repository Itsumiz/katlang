#!/usr/bin/env python3
"""Slice 31: Display/Error trait wiring.

impl Display for T now drives println/print/strOf/interpolation
(it overrides enum variant-name rendering), and impl Error for E
drives the fallible-main report (`error: <message()>`). Both
backends, identical output, allocLive flat in #strict, and the
impl fns count as reachable (no W_UNUSED_FN) when only the
wiring calls them.
python3 -m unittest tests.test_display_error_wiring -v
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

DISPLAY = """#strict
struct P { x: i64, name: str }
impl Display for P {
  fn display(self) -> str { return "P({self.x},{self.name})" }
}
enum Color { Red, Blue }
impl Display for Color {
  fn display(self) -> str { return "colour!" }
}
struct Pair<A, B> { a: A, b: B }
impl Display for Pair<A, B> {
  fn display(self) -> str { return "pair" }
}
fn mk() -> P { return P { x: 9, name: "n" + strOf(1) } }
fn show<T: Display>(v: &T) { println(v) }
fn show2<T>(v: T) { println(v) }
fn borrowP(p: &P) { println(p) }
struct Wrap { p: P }
fn main() {
  val p = P { x: 3, name: "kaity" }
  println(p)
  print(p)
  println("")
  println(strOf(p))
  println("got {p} and {Color.Red}")
  println(Color.Blue)
  println(mk())
  borrowP(p)
  show(p)
  show2(p)
  show2(42)
  val pr = Pair { a: 1, b: "x" }
  println(pr)
  val w = Wrap { p: P { x: 1, name: "w" } }
  println(w.p)
  var vs: Vec<P> = Vec.new()
  vs.push(P { x: 5, name: "v" })
  println(vs[0])
  var i = 0
  while i < 100 { println(mk()); i += 1 }
  println(allocLive())
}
"""

PAYLOAD = """#strict
enum AppError { Msg(str), Code(i64) }
impl Display for AppError {
  fn display(self) -> str {
    match self {
      AppError.Msg(m) => return "E:" + m,
      AppError.Code(c) => return "E#" + strOf(c)
    }
  }
}
fn main() {
  var i = 0
  while i < 100 {
    println(AppError.Msg("x" + strOf(i)))
    i += 1
  }
  println("s=" + strOf(AppError.Code(3)))
  println(allocLive())
}
"""

ERROR_MAIN = """#strict
enum AppError { Msg(str), Code(i64) }
impl Error for AppError {
  fn message(self) -> str {
    match self {
      AppError.Msg(m) => return m + "",
      AppError.Code(c) => return "code " + strOf(c)
    }
  }
}
fn run() -> i64 ! AppError { return Err(AppError.Code(42)) }
fn main() -> i64 ! AppError {
  val n = run()?
  return n
}
"""


class DisplayErrorWiring(unittest.TestCase):
    def build(self, td, src, target=None):
        kat = os.path.join(td, "prog.kat")
        with open(kat, "w", encoding="utf-8") as f:
            f.write(src)
        exe = os.path.join(td, "prog" + (target or "c"))
        cmd = KATC + ["build", kat, "-o", exe]
        if target:
            if not shutil.which("clang"):
                self.skipTest("clang not available")
            cmd += ["--target", target]
        r = subprocess.run(cmd, capture_output=True, text=True,
                           timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("W_UNUSED_FN", r.stderr)
        return exe

    def run_both(self, src, expected):
        with tempfile.TemporaryDirectory() as td:
            outs = []
            for target in (None, "llvm"):
                exe = self.build(td, src, target)
                r = subprocess.run([exe], capture_output=True,
                                   text=True, timeout=60)
                self.assertEqual(r.returncode, 0, r.stderr)
                outs.append(r.stdout)
            self.assertEqual(outs[0], outs[1])
            self.assertEqual(outs[0], expected)

    def test_display_both_backends(self):
        head = ("P(3,kaity)\nP(3,kaity)\nP(3,kaity)\n"
                "got P(3,kaity) and colour!\ncolour!\n"
                "P(9,n1)\nP(3,kaity)\nP(3,kaity)\nP(3,kaity)\n"
                "42\npair\nP(1,w)\nP(5,v)\n")
        self.run_both(DISPLAY,
                      head + "P(9,n1)\n" * 100 + "1\n")

    def test_display_payload_variant_fresh(self):
        body = "".join(f"E:x{i}\n" for i in range(100))
        self.run_both(PAYLOAD, body + "s=E#3\n0\n")

    def test_display_nonstrict(self):
        self.run_both("""#nonstrict
struct P { x: i64 }
impl Display for P {
  fn display(self) -> str { return "P{self.x}" }
}
fn main() {
  val p = P { x: 7 }
  println(p)
  println("{p}!")
}
""", "P7\nP7!\n")

    def test_error_main_both_backends(self):
        with tempfile.TemporaryDirectory() as td:
            for target in (None, "llvm"):
                exe = self.build(td, ERROR_MAIN, target)
                r = subprocess.run([exe], capture_output=True,
                                   text=True, timeout=60)
                self.assertEqual(r.returncode, 1)
                self.assertEqual(r.stderr, "error: code 42\n")
                self.assertEqual(r.stdout, "")

    def test_error_main_struct_and_ok(self):
        self.run_both("""#strict
struct AppError { msg: str }
impl Error for AppError {
  fn message(self) -> str { return self.msg + "!" }
}
fn main() -> i64 ! AppError {
  println("fine")
  return 0
}
""", "fine\n")

    def test_no_display_hint(self):
        with tempfile.TemporaryDirectory() as td:
            kat = os.path.join(td, "prog.kat")
            with open(kat, "w", encoding="utf-8") as f:
                # Slice 88: plain structs render natively;
                # an unrenderable field still points at
                # impl Display.
                f.write("#strict\n"
                        "struct P { f: fn(i64) -> i64 }\n"
                        "fn inc(x: i64) -> i64 { return x + 1 }\n"
                        "fn main() { val p = P { f: inc }\n"
                        "  println(p) }\n")
            r = subprocess.run(KATC + ["check", kat],
                               capture_output=True, text=True,
                               timeout=120)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("impl Display for P", r.stderr)


if __name__ == "__main__":
    unittest.main()
