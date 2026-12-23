#!/usr/bin/env python3
"""Slice 35: Error.source cause chain.

impl Error may add fn source(self) -> Option<str>; without it a
default returning None is synthesized, so e.source(), T: Error
bounds and the fallible-main report (`error: ...` then
`caused by: ...`) work either way. Both backends, identical
output, allocLive flat in #strict. Also covers the trait-bound
call on a &T receiver (double-& ICE found by this slice's probe)
and exact-arity trait signatures.
python3 -m unittest tests.test_error_source -v
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

CHAIN = """#strict
enum AppError { Io(str), Wrap(str) }
impl Error for AppError {
  fn message(self) -> str {
    match self {
      AppError.Io(_m) => return "io failed",
      AppError.Wrap(m) => return "wrap: " + m
    }
  }
  fn source(self) -> Option<str> {
    match self {
      AppError.Io(_m) => return None,
      AppError.Wrap(m) => return Some(m + "")
    }
  }
}
fn main() -> i64 ! AppError {
  return Err(AppError.Wrap("disk full"))
}
"""

NO_SOURCE = """#strict
struct AppError { msg: str }
impl Error for AppError {
  fn message(self) -> str { return self.msg + "" }
}
fn show<T: Error>(e: &T) {
  println(e.message() + "/" + e.source().unwrapOr("none"))
}
fn main() -> i64 ! AppError {
  val e = AppError { msg: "boom" }
  show(e)
  println(e.source().unwrapOr("direct-none"))
  return Err(AppError { msg: "top" })
}
"""

CHURN = """#strict
struct AppError { msg: str, cause: str }
impl Error for AppError {
  fn message(self) -> str { return self.msg + "" }
  fn source(self) -> Option<str> { return Some(self.cause + "") }
}
struct Wrap<T> { v: T, msg: str }
impl Error for Wrap<T> {
  fn message(self) -> str { return self.msg + "" }
}
fn show<T: Error>(e: &T) {
  println(e.message() + "/" + e.source().unwrapOr("none"))
}
fn main() {
  var i = 0
  var total = 0
  while i < 200 {
    val e = AppError { msg: "m" + strOf(i), cause: "c" + strOf(i) }
    total += len(e.source().unwrapOr(""))
    total += len(e.message())
    i += 1
  }
  println(total)
  val w = Wrap { v: 1, msg: "gen" }
  show(w)
  println(allocLive())
}
"""


class ErrorSource(unittest.TestCase):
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

    def run_both(self, src, expected_out, expected_err="",
                 expected_rc=0):
        with tempfile.TemporaryDirectory() as td:
            outs = []
            for target in (None, "llvm"):
                exe = self.build(td, src, target)
                r = subprocess.run([exe], capture_output=True,
                                   text=True, timeout=60)
                self.assertEqual(r.returncode, expected_rc,
                                 r.stdout + r.stderr)
                outs.append((r.stdout, r.stderr))
            self.assertEqual(outs[0], outs[1])
            self.assertEqual(outs[0],
                             (expected_out, expected_err))

    def check_fails(self, src, code, needle):
        with tempfile.TemporaryDirectory() as td:
            kat = os.path.join(td, "prog.kat")
            with open(kat, "w", encoding="utf-8") as f:
                f.write(src)
            r = subprocess.run(KATC + ["check", kat],
                               capture_output=True, text=True,
                               timeout=120)
            self.assertNotEqual(r.returncode, 0, r.stdout)
            self.assertIn(code, r.stderr)
            self.assertIn(needle, r.stderr)

    def test_chain_both_backends(self):
        self.run_both(CHAIN, "",
                      "error: wrap: disk full\n"
                      "caused by: disk full\n", 1)

    def test_default_source_and_bound_receiver(self):
        self.run_both(NO_SOURCE, "boom/none\ndirect-none\n",
                      "error: top\n", 1)

    def test_churn_generic_default_alloc_flat(self):
        # sum len("c"+i)+len("m"+i) for i in 0..200:
        # i<10: 2+2, i<100: 3+3, else 4+4 -> 40+540+800
        self.run_both(CHURN, "1380\ngen/none\n0\n")

    def test_nonstrict_chain(self):
        self.run_both(CHAIN.replace("#strict", "#nonstrict"), "",
                      "error: wrap: disk full\n"
                      "caused by: disk full\n", 1)

    def test_source_wrong_return(self):
        self.check_fails(
            "#strict\nstruct E { m: str }\nimpl Error for E {\n"
            "  fn message(self) -> str { return self.m + \"\" }\n"
            "  fn source(self) -> str { return \"x\" }\n}\n"
            "fn main() {}\n",
            "E_TRAIT", "Error.source returns Option<str>")

    def test_source_extra_argument(self):
        self.check_fails(
            "#strict\nstruct E { m: str }\nimpl Error for E {\n"
            "  fn message(self) -> str { return self.m + \"\" }\n"
            "  fn source(self, x: i64) -> Option<str> "
            "{ return None }\n}\nfn main() {}\n",
            "E_TRAIT", "Error.source takes 0 argument(s)")

    def test_message_extra_argument(self):
        self.check_fails(
            "#strict\nstruct E { m: str }\nimpl Error for E {\n"
            "  fn message(self, x: i64) -> str "
            "{ return self.m + \"\" }\n}\nfn main() {}\n",
            "E_TRAIT", "Error.message takes 0 argument(s)")

    def test_source_only_missing_message(self):
        self.check_fails(
            "#strict\nstruct E { m: str }\nimpl Error for E {\n"
            "  fn source(self) -> Option<str> { return None }\n}\n"
            "fn main() {}\n",
            "E_TRAIT", "missing fn message")

    def test_source_move_self(self):
        self.check_fails(
            "#strict\nstruct E { m: str }\nimpl Error for E {\n"
            "  fn message(self) -> str { return self.m + \"\" }\n"
            "  fn source(move self) -> Option<str> "
            "{ return None }\n}\nfn main() {}\n",
            "E_TRAIT", "Error.source takes borrow self")


if __name__ == "__main__":
    unittest.main()
