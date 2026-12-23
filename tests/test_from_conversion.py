#!/usr/bin/env python3
"""Slice 30: From<E> auto-conversion for ?.

impl From<Source> for Target { fn from(value: Source) -> Target }
lets ? cross error types (Rust-style): Result<_, Source>? inside a
fn returning Result<_, Target> (or ! Target) converts the Err via
the impl on the error path only. Several From impls may coexist
for one target; explicit Target.from(x) works when there is one
and is a pointed E_TRAIT when ambiguous. Both backends, identical
output, allocLive flat in #strict.
python3 -m unittest tests.test_from_conversion -v
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

CONVERT = """#strict
enum AppError { Msg(str), Code(i64) }
impl From<str> for AppError {
  fn from(value: str) -> AppError {
    println("convert str")
    return AppError.Msg(value)
  }
}
impl From<i64> for AppError {
  fn from(value: i64) -> AppError { return AppError.Code(value) }
}
fn inner() -> Result<i64, str> { return Err("bad" + " input") }
fn innerCode() -> Result<i64, i64> { return Err(42) }
fn okInner() -> Result<i64, str> { return Ok(7) }
fn outer() -> Result<i64, AppError> {
  defer println("defer outer")
  val n = inner()?
  return Ok(n + 1)
}
fn outerCode() -> i64 ! AppError {
  val n = innerCode()?
  return n + 1
}
fn outerOk() -> Result<i64, AppError> {
  val n = okInner()?
  return Ok(n + 1)
}
fn show(r: Result<i64, AppError>) {
  if r.isOk() { println(r.unwrapOr(-1)) } else {
    val e = r.err().unwrapOr(AppError.Code(-1))
    match e {
      AppError.Msg(m) => println(m),
      AppError.Code(c) => println(c)
    }
  }
}
fn main() {
  show(outer())
  show(outerCode())
  show(outerOk())
  var i = 0
  while i < 1000 { show(outer()); i += 1 }
  println(allocLive())
}
"""

EXPLICIT = """#strict
struct Wrapped { msg: str }
impl From<str> for Wrapped {
  fn from(value: str) -> Wrapped { return Wrapped { msg: value } }
}
fn main() {
  {
    val w = Wrapped.from("hi" + strOf(1))
    println(w.msg)
  }
  println(allocLive())
}
"""

NONSTRICT = """#nonstrict
enum AppError { Msg(str) }
impl From<str> for AppError {
  fn from(value: str) -> AppError { return AppError.Msg(value) }
}
fn inner() -> Result<i64, str> { return Err("nope") }
fn outer() -> Result<i64, AppError> {
  val n = inner()?
  return Ok(n)
}
fn main() {
  val e = outer().err().unwrapOr(AppError.Msg("?"))
  match e { AppError.Msg(m) => println(m) }
}
"""


class FromConversion(unittest.TestCase):
    def build_run(self, td, src, target=None):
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
        r = subprocess.run([exe], capture_output=True, text=True,
                           timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def run_both(self, src, expected):
        with tempfile.TemporaryDirectory() as td:
            outs = [self.build_run(td, src),
                    self.build_run(td, src, "llvm")]
            self.assertEqual(outs[0], outs[1])
            self.assertEqual(outs[0], expected)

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

    def test_convert_both_backends(self):
        # defer runs before the conversion print, conversion
        # only on Err, 1000 iterations leak nothing.
        head = "defer outer\nconvert str\nbad input\n42\n8\n"
        body = "defer outer\nconvert str\nbad input\n" * 1000
        self.run_both(CONVERT, head + body + "0\n")

    def test_explicit_from_single_impl(self):
        self.run_both(EXPLICIT, "hi1\n0\n")

    def test_generic_fn_convert(self):
        # ? conversion inside a generic fn, plus Ok(x) building
        # Result<T, E> (variant type substituted in the clone;
        # that ICE'd before this slice).
        self.run_both("""#strict
enum AppError { Msg(str), Many(Vec<str>) }
impl From<Vec<str>> for AppError {
  fn from(value: Vec<str>) -> AppError {
    return AppError.Many(value)
  }
}
fn innerVec() -> Result<i64, Vec<str>> {
  var v: Vec<str> = Vec.new()
  v.push("a" + strOf(1))
  return Err(v)
}
fn generic<T>(x: T) -> Result<T, AppError> {
  val _n = innerVec()?
  return Ok(x)
}
fn main() {
  val r = generic<i64>(5)
  println(r.isOk())
  val e = r.err().unwrapOr(AppError.Msg("?"))
  match e {
    AppError.Msg(m) => println(m),
    AppError.Many(v) => println(v.join(","))
  }
  println(allocLive())
}
""", "false\na1\n2\n")

    def test_nonstrict_convert(self):
        self.run_both(NONSTRICT, "nope\n")

    def test_missing_impl_hint(self):
        self.check_fails("""#strict
enum AppError { Msg(str) }
fn inner() -> Result<i64, str> { return Err("x") }
fn outer() -> Result<i64, AppError> {
  val n = inner()?
  return Ok(n)
}
fn main() { println(outer().isOk()) }
""", "E_TRY", "impl From<str> for AppError")

    def test_wrong_param_type(self):
        self.check_fails("""#strict
enum AppError { Msg(str) }
impl From<str> for AppError {
  fn from(value: i64) -> AppError { return AppError.Msg("x") }
}
fn main() { println(1) }
""", "E_TRAIT", "fn from(value: str) -> AppError")

    def test_missing_source_type(self):
        self.check_fails("""#strict
enum AppError { Msg(str) }
impl From for AppError {
  fn from(value: str) -> AppError { return AppError.Msg(value) }
}
fn main() { println(1) }
""", "E_TRAIT", "impl From<Source> for AppError")

    def test_identity_rejected(self):
        self.check_fails("""#strict
enum AppError { Msg(str) }
impl From<AppError> for AppError {
  fn from(value: AppError) -> AppError { return value }
}
fn main() { println(1) }
""", "E_TRAIT", "identity conversion")

    def test_duplicate_rejected(self):
        self.check_fails("""#strict
enum AppError { Msg(str) }
impl From<str> for AppError {
  fn from(value: str) -> AppError { return AppError.Msg(value) }
}
impl From<str> for AppError {
  fn from(value: str) -> AppError { return AppError.Msg(value) }
}
fn main() { println(1) }
""", "E_REDECLARE", "duplicate impl From<str> for AppError")

    def test_ambiguous_explicit_from(self):
        self.check_fails("""#strict
enum AppError { Msg(str), Code(i64) }
impl From<str> for AppError {
  fn from(value: str) -> AppError { return AppError.Msg(value) }
}
impl From<i64> for AppError {
  fn from(value: i64) -> AppError { return AppError.Code(value) }
}
fn main() {
  val e = AppError.from("x")
  println(match e { AppError.Msg(m) => m, AppError.Code(c) => strOf(c) })
}
""", "E_TRAIT", "ambiguous")

    def test_other_trait_args_rejected(self):
        self.check_fails("""#strict
struct P { x: i64 }
impl Display<i64> for P {
  fn display(self) -> str { return "p" }
}
fn main() { println(1) }
""", "E_TRAIT", "takes no type arguments")

    @unittest.skipUnless(shutil.which("gcc") or
                         shutil.which("cc"), "no C compiler")
    def test_asan_clean(self):
        with tempfile.TemporaryDirectory() as td:
            kat = os.path.join(td, "prog.kat")
            with open(kat, "w", encoding="utf-8") as f:
                f.write(CONVERT)
            c = os.path.join(td, "prog.c")
            r = subprocess.run(
                KATC + ["build", kat, "--emit-c", c,
                        "-o", os.path.join(td, "prog")],
                capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            exe = os.path.join(td, "prog-asan")
            cc = shutil.which("gcc") or shutil.which("cc")
            r = subprocess.run(
                [cc, "-std=c99", "-Wall", "-Wextra", "-Werror",
                 "-fsanitize=address,undefined",
                 "-fno-sanitize-recover=all", "-g", c,
                 "-o", exe, "-lm", "-lpthread", "-ldl"],
                capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            env = dict(os.environ, ASAN_OPTIONS="detect_leaks=1")
            r = subprocess.run([exe], capture_output=True,
                               text=True, timeout=60, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
