#!/usr/bin/env python3
"""Slice 34: Iterator trait wiring.

`impl Iterator<Item> for T` with `fn next(&mut self) ->
Option<Item>` makes `for x in it` (and `for i, x in it`) drive
next() until None, on both backends. The iterator must be a
mutable place (var / field of var / &mut) or a fresh temporary
the loop owns and drops; elements are owned by the binding and
drop per iteration unless moved out, like Chan recv. Generic-
struct impls (impl Iterator<A> for Bag<A>) monomorphize.
python3 -m unittest tests.test_iterator_wiring -v
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

CORE = """#strict
struct Words { xs: Vec<str>, i: i64 }
impl Iterator<str> for Words {
  fn next(&mut self) -> Option<str> {
    if self.i >= self.xs.len() { return None }
    val w = self.xs[self.i] + "!"
    self.i = self.i + 1
    return Some(w)
  }
}
struct Bag<A> { a: A, b: A, i: i64 }
impl Iterator<A> for Bag<A> {
  fn next(&mut self) -> Option<A> {
    self.i = self.i + 1
    if self.i == 1 { return Some(self.a) }
    if self.i == 2 { return Some(self.b) }
    return None
  }
}
enum Phase { Start, Mid, Done }
impl Iterator<i64> for Phase {
  fn next(&mut self) -> Option<i64> {
    if self == Phase.Start {
      self = Phase.Mid
      return Some(1)
    }
    if self == Phase.Mid {
      self = Phase.Done
      return Some(2)
    }
    return None
  }
}
fn mkWords() -> Words {
  var xs: Vec<str> = Vec.new()
  xs.push("a")
  xs.push("b")
  xs.push("c")
  return Words(xs, 0)
}
fn main() {
  val base = allocLive()
  for i, w in mkWords() {
    if i == 1 { continue }
    println("{i}:{w}")
  }
  println(allocLive() - base)
  var bag = Bag { a: 10, b: 20, i: 0 }
  for v in bag { println(v) }
  var ph = Phase.Start
  for n in ph { println(n) }
  var w2 = mkWords()
  for w in w2 {
    println(w)
    break
  }
  for w in w2 { println(w) }
  println(allocLive() - base)
}
"""

CONTROL = """#strict
struct Counter { n: i64, max: i64 }
impl Iterator<i64> for Counter {
  fn next(&mut self) -> Option<i64> {
    if self.n >= self.max { return None }
    self.n = self.n + 1
    return Some(self.n)
  }
}
struct Holder { c: Counter }
fn sumFirst(it: &mut Counter, take: i64) -> i64 {
  var total = 0
  for x in it {
    total = total + x
    if x >= take { return total }
  }
  return total
}
fn main() {
  var h = Holder(Counter(0, 3))
  outer: for x in h.c {
    for y in Counter(0, 2) {
      if y == 2 { continue outer }
      println("{x},{y}")
    }
  }
  var c = Counter(0, 10)
  println(sumFirst(&mut c, 3))
  println(c.n)
  for x in c {
    defer println("deferred {x}")
    if x == 5 { break }
    println(x)
  }
  println(allocLive())
}
"""

NONSTRICT = """#nonstrict
struct C { n: i64 }
impl Iterator<i64> for C {
  fn next(&mut self) -> Option<i64> {
    self.n = self.n + 1
    if self.n > 3 { return None }
    return Some(self.n)
  }
}
fn main() {
  val c = C(0)
  for x in c { println(x) }
  println(c.n)
}
"""

# Regression: C Chan foreach counted the index after the body,
# so a plain continue (which jumps to the next recv) skipped
# the increment and the index undercounted. LLVM was right.
CHAN_INDEX = """#strict
fn main() {
  val ch: Chan<i64> = chan<i64>(4)
  spawn {
    ch.send(10)
    ch.send(20)
    ch.send(30)
    ch.close()
  }
  for i, x in ch {
    if x == 20 { continue }
    println("{i}:{x}")
  }
}
"""

PRE = ("#strict\nstruct C { n: i64 }\n"
       "impl Iterator<i64> for C {\n"
       "  fn next(&mut self) -> Option<i64> {\n"
       "    self.n = self.n + 1\n"
       "    if self.n > 2 { return None }\n"
       "    return Some(self.n)\n  }\n}\n")


class IteratorWiring(unittest.TestCase):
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
        self.assertNotIn("W_UNNECESSARY_VAR", r.stderr)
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

    def check_fails(self, src, *needles):
        with tempfile.TemporaryDirectory() as td:
            kat = os.path.join(td, "prog.kat")
            with open(kat, "w", encoding="utf-8") as f:
                f.write(src)
            r = subprocess.run(KATC + ["check", kat],
                               capture_output=True, text=True,
                               timeout=120)
            self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
            for needle in needles:
                self.assertIn(needle, r.stderr)

    def test_core_both_backends(self):
        self.run_both(CORE,
                      "0:a!\n2:c!\n0\n10\n20\n1\n2\na!\nb!\nc!\n1\n")

    def test_control_flow_both_backends(self):
        self.run_both(CONTROL,
                      "1,1\n2,1\n3,1\n6\n3\n4\n"
                      "deferred 4\ndeferred 5\n0\n")

    def test_nonstrict(self):
        self.run_both(NONSTRICT, "1\n2\n3\n4\n")

    def test_chan_index_counts_at_recv(self):
        self.run_both(CHAN_INDEX, "0:10\n2:30\n")

    def test_val_iterator_rejected(self):
        self.check_fails(
            PRE + "fn main() {\n  val c = C(0)\n"
                  "  for x in c { println(x) }\n}\n",
            "E_IMMUTABLE", "declare it var")

    def test_body_cannot_touch_iterator(self):
        self.check_fails(
            PRE + "fn main() {\n  var c = C(0)\n"
                  "  for x in c { println(c.n) }\n}\n",
            "E_BORROW", "mutably borrowed")

    def test_missing_item_type(self):
        self.check_fails(
            "#strict\nstruct C { n: i64 }\n"
            "impl Iterator for C {\n"
            "  fn next(&mut self) -> Option<i64> { return None }\n"
            "}\nfn main() { }\n",
            "E_TRAIT", "impl Iterator<Item> for C")

    def test_wrong_next_signature(self):
        self.check_fails(
            "#strict\nstruct C { n: i64 }\n"
            "impl Iterator<i64> for C {\n"
            "  fn next(&mut self) -> Option<str> { return None }\n"
            "}\nfn main() { }\n",
            "E_TRAIT", "Iterator.next returns Option<i64>")
        self.check_fails(
            "#strict\nstruct C { n: i64 }\n"
            "impl Iterator<i64> for C {\n"
            "  fn next(self) -> Option<i64> { return None }\n"
            "}\nfn main() { }\n",
            "E_TRAIT", "mut self")
        self.check_fails(
            "#strict\nstruct C { n: i64 }\n"
            "impl Iterator<&i64> for C {\n"
            "  fn next(&mut self) -> Option<&i64> { return None }\n"
            "}\nfn main() { }\n",
            "E_TRAIT", "cannot be a borrow")

    def test_generic_bound_cannot_name_item(self):
        self.check_fails(
            "#strict\n"
            "fn drain<T: Iterator>(it: &mut T) -> i64 {\n"
            "  var t = 0\n"
            "  for x in it { t = t + 1 }\n"
            "  return t\n}\n"
            "fn main() { println(1) }\n",
            "E_TYPE", "does not name an item type")


if __name__ == "__main__":
    unittest.main()
