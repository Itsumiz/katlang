#!/usr/bin/env python3
"""Slice 39: generic From impls.

Parameters are declared by use on either side of the impl --
impl From<Wrap<T>> for MyErr (source-side), impl From<T> for
Wrap<T> (both), impl From<str> for Wrap<T> (target-side) -- and
? matches by unification, monomorphizing the conversion fn per
error-type pair on both backends. Overlapping impls (generic vs
concrete, blanket vs anything) are E_REDECLARE at the impl, the
generic identity is E_TRAIT, and a longer unknown source name
stays E_NAME (a typo is never a blanket conversion).
python3 -m unittest tests.test_generic_from -v
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

SOURCE_SIDE = """#strict
struct Wrap<T> { v: T }
struct MyErr { msg: str }
impl From<Wrap<T>> for MyErr {
  fn from(value: Wrap<T>) -> MyErr {
    println("convert")
    return MyErr { msg: "wrapped" }
  }
}
fn inner() -> i64 ! Wrap<str> { return Err(Wrap { v: "bad" + "!" }) }
fn outer() -> i64 ! MyErr {
  defer println("defer outer")
  val x = inner()?
  return x
}
fn generic<T>(r: Result<i64, Wrap<T>>) -> i64 ! MyErr {
  val x = r?
  return x
}
fn main() {
  println(outer().err().unwrapOr(MyErr { msg: "?" }).msg)
  println(generic<i64>(Err(Wrap { v: 7 })).err()
    .unwrapOr(MyErr { msg: "?" }).msg)
  println(generic<str>(Ok(3)).unwrapOr(-1))
  var i = 0
  while i < 1000 { val q = outer(); i += 1 }
  println(allocLive())
}
"""

BOTH_SIDES = """#strict
struct Wrap<T> { v: T }
impl From<T> for Wrap<T> {
  fn from(value: T) -> Wrap<T> { return Wrap { v: value } }
}
fn inner() -> i64 ! str { return Err("bad" + "!") }
fn outer() -> i64 ! Wrap<str> {
  val x = inner()?
  return x
}
fn main() {
  {
    println(outer().err().unwrapOr(Wrap { v: "?" }).v)
    val w = Wrap.from("hi" + "!")
    println(w.v)
  }
  println(allocLive())
}
"""

EXPLICIT = """#strict
struct Wrap<T> { v: T }
struct MyErr { msg: str }
impl From<Wrap<T>> for MyErr {
  fn from(_value: Wrap<T>) -> MyErr {
    return MyErr { msg: "wrapped" }
  }
}
fn id<T>(x: Wrap<T>) -> Wrap<T> { return x }
fn main() {
  {
    val e = MyErr.from(Wrap { v: 7 })
    println(e.msg)
    println(id(Wrap { v: "s" + "!" }).v)
  }
  println(allocLive())
}
"""

NONOVERLAP = """#strict
struct Pair<A, B> { a: A, b: B }
struct MyErr { msg: str }
impl From<Pair<T, T>> for MyErr {
  fn from(_value: Pair<T, T>) -> MyErr {
    return MyErr { msg: "same" }
  }
}
impl From<Pair<i64, str>> for MyErr {
  fn from(_value: Pair<i64, str>) -> MyErr {
    return MyErr { msg: "mixed" }
  }
}
fn inner1() -> i64 ! Pair<i64, i64> {
  return Err(Pair { a: 1, b: 2 })
}
fn inner2() -> i64 ! Pair<i64, str> {
  return Err(Pair { a: 1, b: "x" })
}
fn outer1() -> i64 ! MyErr { val x = inner1()?; return x }
fn outer2() -> i64 ! MyErr { val x = inner2()?; return x }
fn main() {
  println(outer1().err().unwrapOr(MyErr { msg: "?" }).msg)
  println(outer2().err().unwrapOr(MyErr { msg: "?" }).msg)
}
"""

NONSTRICT = """#nonstrict
struct MyErr { msg: str }
impl From<Vec<T>> for MyErr {
  fn from(_value: Vec<T>) -> MyErr { return MyErr { msg: "vec" } }
}
impl From<Option<T>> for MyErr {
  fn from(_value: Option<T>) -> MyErr { return MyErr { msg: "opt" } }
}
fn inner() -> i64 ! Vec<str> { return Err(["a", "b"]) }
fn inner2() -> i64 ! Option<i64> { return Err(Some(3)) }
fn outer() -> i64 ! MyErr { val x = inner()?; return x }
fn outer2() -> i64 ! MyErr { val x = inner2()?; return x }
fn main() {
  println(outer().err().unwrapOr(MyErr { msg: "?" }).msg)
  println(outer2().err().unwrapOr(MyErr { msg: "?" }).msg)
}
"""


class GenericFrom(unittest.TestCase):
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

    def test_source_side_convert(self):
        # defer before conversion, conversion only on Err,
        # generic-fn caller instantiates its own clone, 1000
        # iterations leak nothing.
        head = "defer outer\nconvert\nwrapped\nconvert\nwrapped\n3\n"
        body = "defer outer\nconvert\n" * 1000
        self.run_both(SOURCE_SIDE, head + body + "0\n")

    def test_both_sides_convert_and_explicit(self):
        self.run_both(BOTH_SIDES, "bad!\nhi!\n0\n")

    def test_explicit_from_and_structlit_inference(self):
        self.run_both(EXPLICIT, "wrapped\ns!\n0\n")

    def test_nonoverlapping_pair_patterns(self):
        self.run_both(NONOVERLAP, "same\nmixed\n")

    def test_nonstrict_vec_option_sources(self):
        self.run_both(NONSTRICT, "vec\nopt\n")

    def test_fresh_field_temp_drops_llvm(self):
        # Exposed by the explicit-from probe: make().v leaked
        # one allocation per iteration on LLVM (the fresh base
        # spilled untracked); C already dropped it.
        self.run_both("""#strict
struct Wrap<T> { v: T }
fn make() -> Wrap<str> { return Wrap { v: "s" + "!" } }
fn main() {
  var i = 0
  while i < 1000 { val n = len(make().v); i += 1 }
  println(allocLive())
}
""", "0\n")

    def test_overlap_generic_concrete(self):
        self.check_fails("""#strict
struct Wrap<T> { v: T }
struct MyErr { msg: str }
impl From<Wrap<T>> for MyErr {
  fn from(_value: Wrap<T>) -> MyErr { return MyErr { msg: "g" } }
}
impl From<Wrap<i64>> for MyErr {
  fn from(_value: Wrap<i64>) -> MyErr { return MyErr { msg: "c" } }
}
fn main() { println(1) }
""", "E_REDECLARE", "overlaps")

    def test_overlap_blanket(self):
        self.check_fails("""#strict
struct MyErr { msg: str }
impl From<T> for MyErr {
  fn from(_value: T) -> MyErr { return MyErr { msg: "any" } }
}
impl From<str> for MyErr {
  fn from(value: str) -> MyErr { return MyErr { msg: value } }
}
fn main() { println(1) }
""", "E_REDECLARE", "overlaps")

    def test_generic_identity_rejected(self):
        self.check_fails("""#strict
struct Wrap<T> { v: T }
impl From<Wrap<T>> for Wrap<T> {
  fn from(value: Wrap<T>) -> Wrap<T> { return value }
}
fn main() { println(1) }
""", "E_TRAIT", "identity conversion")

    def test_unknown_source_name_not_blanket(self):
        self.check_fails("""#strict
struct MyErr { msg: str }
impl From<Nope> for MyErr {
  fn from(value: Nope) -> MyErr { return MyErr { msg: "x" } }
}
fn main() { println(1) }
""", "E_NAME", "unknown type 'Nope'")

    def test_wrong_param_type_exact(self):
        self.check_fails("""#strict
struct Wrap<T> { v: T }
struct MyErr { msg: str }
impl From<Wrap<T>> for MyErr {
  fn from(value: Wrap<i64>) -> MyErr { return MyErr { msg: "x" } }
}
fn main() { println(1) }
""", "E_TRAIT", "fn from(value: Wrap<T>) -> MyErr")

    def test_requirement_validated_at_try(self):
        self.check_fails("""#strict
struct Wrap<T> { v: T }
struct Inner { x: i64 }
struct MyErr { msg: str }
impl From<Wrap<T>> for MyErr {
  fn from(value: Wrap<T>) -> MyErr {
    println(value.v)
    return MyErr { msg: "x" }
  }
}
fn inner() -> i64 ! Wrap<Inner> {
  return Err(Wrap { v: Inner { x: 1 } })
}
fn outer() -> i64 ! MyErr { val x = inner()?; return x }
fn main() { println(outer().isOk()) }
""", "E_GENERIC", "cannot be printed")


if __name__ == "__main__":
    unittest.main()
