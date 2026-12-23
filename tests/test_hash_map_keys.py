#!/usr/bin/env python3
"""Slice 33: Hash trait wiring for Map keys.

A user struct/enum (incl. generic-struct instantiations) with both
`impl Hash` and `impl Eq` can be a Map key on both backends. The
stored key moves in on set/index-assign; probe keys borrow (a fresh
probe drops after the statement). keys()/clone() copy plain-value
keys and reject owned keys they cannot deep-copy.
python3 -m unittest tests.test_hash_map_keys -v
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

CORE = """#strict
struct P { x: i64, name: str }
impl Eq for P { fn eq(self, other: &P) -> bool { return self.x == other.x } }
impl Hash for P { fn hash(self) -> i64 { return self.x * 31 + 7 } }
struct Q { x: i64, y: i64 }
impl Eq for Q {
  fn eq(self, other: &Q) -> bool { return self.x == other.x && self.y == other.y }
}
impl Hash for Q { fn hash(self) -> i64 { return self.x * 31 + self.y } }
enum Color { Red, Green, Blue }
impl Eq for Color {
  fn eq(self, other: &Color) -> bool { return self.hash() == other.hash() }
}
impl Hash for Color {
  fn hash(self) -> i64 {
    return match self { Color.Red => 1, Color.Green => 2, Color.Blue => 3 }
  }
}
struct Pair<A, B> { a: A, b: B }
impl Eq for Pair<A, B> {
  fn eq(self, other: &Pair<A, B>) -> bool { return self.a == other.a }
}
impl Hash for Pair<A, B> { fn hash(self) -> i64 { return 7 } }
fn mk(x: i64) -> P { return P(x, "n{x}") }
fn lookup<K: Hash + Eq>(k: K) -> i64 {
  var m: Map<K, i64> = Map.new()
  m.set(k, 42)
  return m.len()
}
fn main() {
  var m: Map<P, str> = Map.new()
  m.set(mk(1), "one")
  m.set(mk(1), "uno")
  m[mk(2)] = "two"
  val probe = mk(1)
  println(m.get(probe))
  println(probe.name)
  println(m.has(mk(2)))
  val none = "none"
  println(m.getOr(mk(9), &none))
  println(m[mk(2)])
  println(m.len())
  println(m.count(|k, v| k.x > 0 && len(v) > 0))
  var other: Map<P, str> = Map.new()
  other.set(mk(3), "three")
  other.set(mk(2), "dos")
  m.extend(other)
  println(m.len())
  println(m.get(mk(2)))
  println(m.remove(mk(3)))
  println(m.remove(mk(3)))
  var q: Map<Q, i64> = Map.new()
  q.set(Q(1, 2), 12)
  q.set(Q(3, 4), 34)
  val qk = q.keys()
  println(len(qk))
  val qc = q.clone()
  println(qc.get(Q(3, 4)))
  var c: Map<Color, i64> = Map.new()
  c.set(Color.Green, 2)
  println(c.get(Color.Green))
  println(c.has(Color.Red))
  var pair: Map<Pair<i64, str>, i64> = Map.new()
  pair.set(Pair { a: 5, b: "x" }, 55)
  println(pair.get(Pair { a: 5, b: "y" }))
  println(lookup(mk(8)))
  println(lookup(8))
  val before = allocLive()
  var i = 0
  var hits = 0
  while i < 200 {
    if m.has(mk(1)) { hits += 1 }
    if len(m.getOr(mk(9), &none)) == 4 { hits += 1 }
    if m[mk(2)] == "dos" { hits += 1 }
    if !m.remove(mk(99)) { hits += 1 }
    i += 1
  }
  println(hits)
  println(allocLive() == before)
}
"""

NONSTRICT = """#nonstrict
struct P { x: i64, name: str }
impl Eq for P { fn eq(self, other: &P) -> bool { return self.x == other.x } }
impl Hash for P { fn hash(self) -> i64 { return self.x } }
fn main() {
  var m: Map<P, i64> = Map.new()
  val k = P(1, "a")
  m[k] = 7
  println(m.get(P(1, "b")))
  println(k.name)
  m.clear()
  println(m.len())
}
"""


COLLIDE = """#strict
struct P { x: i64, name: str }
impl Eq for P { fn eq(self, other: &P) -> bool { return self.x == other.x } }
impl Hash for P { fn hash(self) -> i64 { return 0 - 1 } }
fn mk(x: i64) -> P { return P(x, "n{x}") }
fn main() {
  var m: Map<P, i64> = Map.new()
  for i in 0..100 { m.set(mk(i), i * 10) }
  for i in 0..100 {
    if i % 2 == 0 { m.remove(mk(i)) }
  }
  println(m.len())
  println(m.get(mk(99)))
  println(m.has(mk(98)))
  m.set(mk(99), 7)
  println(m.get(mk(99)))
  println(m.len())
}
"""


class HashMapKeys(unittest.TestCase):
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
        self.run_both(CORE, (
            "uno\nn1\ntrue\nnone\ntwo\n2\n2\n3\ndos\ntrue\nfalse\n"
            "2\n34\n2\nfalse\n55\n1\n1\n800\ntrue\n"))

    def test_nonstrict(self):
        self.run_both(NONSTRICT, "7\na\n0\n")

    def test_constant_hash_collisions_and_growth(self):
        self.run_both(COLLIDE, "50\n990\nfalse\n7\n50\n")

    def test_missing_hash_hint(self):
        self.check_fails(
            "#strict\nstruct P { x: i64 }\n"
            "impl Eq for P { fn eq(self, other: &P) -> bool "
            "{ return self.x == other.x } }\n"
            "fn main() { var m: Map<P, i64> = Map.new() }\n",
            "impl Hash for P", "E_GENERIC")

    def test_missing_eq_hint(self):
        self.check_fails(
            "#strict\nstruct P { x: i64 }\n"
            "impl Hash for P { fn hash(self) -> i64 "
            "{ return self.x } }\n"
            "fn main() { var m: Map<P, i64> = Map.new() }\n",
            "impl Eq for P", "E_GENERIC")

    def test_f64_key_rejected(self):
        self.check_fails(
            "#strict\nfn main() { var m: Map<f64, i64> = Map.new() }\n",
            "Map key type", "f64")

    def test_owned_keys_not_copied_by_keys_or_clone(self):
        pre = ("#strict\nstruct P { x: i64, name: str }\n"
               "impl Eq for P { fn eq(self, other: &P) -> bool "
               "{ return self.x == other.x } }\n"
               "impl Hash for P { fn hash(self) -> i64 "
               "{ return self.x } }\n")
        self.check_fails(
            pre + "fn main() { var m: Map<P, i64> = Map.new()\n"
                  "  val ks = m.keys() }\n",
            "Map.keys", "E_TYPE")
        self.check_fails(
            pre + "fn main() { var m: Map<P, i64> = Map.new()\n"
                  "  val c = m.clone() }\n",
            "Map.clone", "E_TYPE")

    def test_index_assign_moves_key(self):
        # m[k] = v stores k like set(k, v): k moves in, so using
        # it afterwards is a use-after-move, not an alias.
        self.check_fails(
            "#strict\nfn main() {\n"
            "  var m: Map<str, i64> = Map.new()\n"
            "  val k = \"a\" + \"b\"\n"
            "  m[k] = 7\n"
            "  println(k) }\n",
            "moved")

    def test_generic_struct_field_key_requirement(self):
        self.check_fails(
            "#strict\nstruct P { x: i64 }\n"
            "struct Box<K> { m: Map<K, i64> }\n"
            "fn main() { var b: Box<P> = Box { m: Map.new() } }\n",
            "impl Hash", "impl Eq")

    def test_generic_key_requirement(self):
        self.check_fails(
            "#strict\nstruct P { x: i64 }\n"
            "fn build<K>(k: K) -> i64 {\n"
            "  var m: Map<K, i64> = Map.new()\n"
            "  m.set(k, 1)\n  return m.len() }\n"
            "fn main() { println(build(P(1))) }\n",
            "Hash", "E_GENERIC")


if __name__ == "__main__":
    unittest.main()
