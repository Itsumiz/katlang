#!/usr/bin/env python3
"""Slice 38: trait impl parameter types are exact.

Before: validate_trait_impls checked self kind, arity and
return type, but never the non-self parameter types. An
`impl Eq for P { fn eq(self, other: P) }` (by value instead
of &P) was accepted, then ICE'd the C99 backend (the eq
helper passes &other) and made LLVM compare the wrong shape
(false for equal values). Same hole for Ord, &mut other, a
different type entirely, and user traits. Generic methods
inside a trait impl (fn eq<U>) ICE'd C too, and Self
substitution in return types was a substring replace that
mangled a type named Selfish into Pish.

Now every parameter type must match the trait signature
exactly (Self = the impl type, generic impls included),
with E_TRAIT at the parameter span naming expected/got.
Correct signatures, inherent generic methods and Selfish
keep working on both backends.
python3 -m unittest tests.test_trait_signature_params -v
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

CORE = """#strict
struct Wrap<T> { v: T }
impl Eq for Wrap<T> {
  fn eq(self, other: &Wrap<T>) -> bool {
    return self.v == other.v
  }
}
impl Ord for Wrap<T> {
  fn cmp(self, other: &Wrap<T>) -> i64 {
    if self.v < other.v { return 0 - 1 }
    if self.v > other.v { return 1 }
    return 0
  }
}
trait Same { fn same(self, other: &Self) -> bool }
impl Same for Wrap<T> {
  fn same(self, other: &Wrap<T>) -> bool {
    return self.v == other.v
  }
}
struct Selfish { x: i64 }
trait Make { fn make(self) -> Selfish }
struct P { x: i64 }
impl Make for P {
  fn make(self) -> Selfish { return Selfish { x: self.x } }
}
impl P {
  fn pick<U>(self, x: U) -> U { return x }
}
fn main() {
  println(Wrap { v: 1 } == Wrap { v: 1 })
  println(Wrap { v: "x" } == Wrap { v: "y" })
  println(Wrap { v: 1 } < Wrap { v: 2 })
  val a = Wrap { v: "a" }
  val b = Wrap { v: "a" }
  println(a.same(b))
  println(P { x: 7 }.make().x)
  println(P { x: 1 }.pick(2))
  println(P { x: 1 }.pick("hi"))
  var hits = 0
  var i = 0
  while i < 200 {
    if Wrap { v: "k" + strOf(i) } == Wrap { v: "k" + strOf(i) } {
      hits += 1
    }
    i += 1
  }
  println(hits)
  println(allocLive())
}
"""


class TraitSignatureParams(unittest.TestCase):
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
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                outs.append(r.stdout)
            self.assertEqual(outs[0], outs[1])
            self.assertEqual(outs[0], expected)

    def check_fails(self, src, *needles):
        with tempfile.TemporaryDirectory() as td:
            kat = os.path.join(td, "prog.kat")
            with open(kat, "w", encoding="utf-8") as f:
                f.write(src)
            r = subprocess.run(KATC + ["check", kat],
                               capture_output=True, text=True,
                               timeout=120)
            self.assertNotEqual(r.returncode, 0, r.stdout)
            self.assertIn("E_TRAIT", r.stderr)
            self.assertNotIn("E_ICE", r.stderr)
            for needle in needles:
                self.assertIn(needle, r.stderr)

    def test_core_both_backends(self):
        self.run_both(CORE, "true\nfalse\ntrue\ntrue\n7\n2\nhi\n"
                            "200\n0\n")

    def test_eq_other_by_value_rejected(self):
        self.check_fails(
            "#strict\nstruct P { x: i64 }\n"
            "impl Eq for P { fn eq(self, other: P) -> bool "
            "{ return self.x == other.x } }\n"
            "fn main() { println(P(1) == P(1)) }\n",
            "Eq.eq parameter 'other' is &P, impl takes P",
            "expected: other: &P", "got:      other: P",
            ":3:29")

    def test_ord_other_mut_ref_rejected(self):
        self.check_fails(
            "#strict\nstruct P { x: i64 }\n"
            "impl Ord for P { fn cmp(self, other: &mut P) "
            "-> i64 { return self.x - other.x } }\n"
            "fn main() { println(P(1) < P(2)) }\n",
            "Ord.cmp parameter 'other' is &P, "
            "impl takes &mut P")

    def test_eq_other_wrong_type_rejected(self):
        self.check_fails(
            "#strict\nstruct P { x: i64 }\nstruct Q { x: i64 }\n"
            "impl Eq for P { fn eq(self, other: &Q) -> bool "
            "{ return self.x == other.x } }\n"
            "fn main() { println(P(1) == P(1)) }\n",
            "Eq.eq parameter 'other' is &P, impl takes &Q")

    def test_generic_eq_other_by_value_rejected(self):
        self.check_fails(
            "#strict\nstruct Wrap<T> { v: T }\n"
            "impl Eq for Wrap<T> { fn eq(self, other: Wrap<T>) "
            "-> bool { return self.v == other.v } }\n"
            "fn main() { println(Wrap { v: 1 } == "
            "Wrap { v: 1 }) }\n",
            "Eq.eq parameter 'other' is &Wrap<T>, "
            "impl takes Wrap<T>",
            "Self is Wrap<T> in this impl")

    def test_user_trait_param_rejected(self):
        self.check_fails(
            "#strict\ntrait Add { fn add(self, n: i64) -> i64 }\n"
            "struct P { x: i64 }\n"
            "impl Add for P { fn add(self, n: str) -> i64 "
            "{ return self.x + len(n) } }\n"
            "fn main() { println(P { x: 1 }.add(1)) }\n",
            "Add.add parameter 'n' is i64, impl takes str")

    def test_user_trait_ref_param_rejected(self):
        self.check_fails(
            "#strict\n"
            "trait Add { fn add(self, n: &i64) -> i64 }\n"
            "struct P { x: i64 }\n"
            "impl Add for P { fn add(self, n: i64) -> i64 "
            "{ return self.x + n } }\n"
            "fn main() { println(P { x: 1 }.add(1)) }\n",
            "Add.add parameter 'n' is &i64, impl takes i64")

    def test_associated_fn_param_rejected(self):
        self.check_fails(
            "#strict\ntrait Make { fn make(n: i64) -> Self }\n"
            "struct P { x: i64 }\n"
            "impl Make for P { fn make(n: str) -> P "
            "{ return P { x: len(n) } } }\n"
            "fn main() { println(P.make(1).x) }\n",
            "Make.make parameter 'n' is i64, impl takes str")

    def test_generic_method_in_trait_impl_rejected(self):
        self.check_fails(
            "#strict\nstruct P { x: i64 }\n"
            "impl Eq for P { fn eq<U>(self, other: &P) -> bool "
            "{ return self.x == other.x } }\n"
            "fn main() { println(P(1) == P(1)) }\n",
            "Eq.eq is not generic",
            "generic method in an inherent impl P block")


if __name__ == "__main__":
    unittest.main()
