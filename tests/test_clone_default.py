#!/usr/bin/env python3
"""Slice 36: Clone/Default trait wiring.

impl Clone { fn clone(self) -> T } makes owned elements
cloneable: Vec clone/take/drop/slice, Map clone/keys/values
(and nested containers/Option/array recursively), x.clone()
on any cloneable receiver, <T: Clone> bounds and clone
requirements in generic bodies/impls. impl Default
{ fn default() -> T } plus builtin defaults (scalar/str/
Vec/Map/Option) drive T.default() and
Option/Result.unwrapOrDefault() (default built only on
None/Err, Err payload drops). LLVM also gains Vec
take/drop/slice, which it was missing entirely.
Both backends, identical output, allocLive flat in #strict
churn (bound values; fresh-temporary field access is the
pre-existing documented leak, not exercised here).
python3 -m unittest tests.test_clone_default -v
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

CORE = """#strict
struct P { name: str, n: i64 }
impl Clone for P { fn clone(self) -> P { return P { name: self.name + "", n: self.n } } }
impl Default for P { fn default() -> P { return P { name: "def", n: 7 } } }
fn dup<T: Clone>(x: &T) -> T { return x.clone() }
fn main() {
  var xs: Vec<P> = Vec.new()
  xs.push(P { name: "a" + "1", n: 1 })
  xs.push(P { name: "b" + "2", n: 2 })
  var ys = xs.clone()
  ys.set(0, P { name: "z" + "9", n: 9 })
  println(xs.get(0).name + ys.get(0).name + ys.get(1).name)
  val t1 = xs.take(1)
  println(t1.get(0).name)
  val t2 = xs.drop(1)
  println(t2.get(0).name)
  val t3 = xs.slice(1, 99)
  println(t3.get(0).name)
  var m: Map<str, P> = Map.new()
  m.set("k" + "", P { name: "v" + "1", n: 3 })
  val m2 = m.clone()
  println(m2.get("k").name)
  val mv = m.values()
  println(mv.get(0).name)
  val mk = m.keys()
  println(mk.get(0))
  val none: Option<P> = None
  val dflt = none.unwrapOrDefault()
  println(dflt.name)
  println(P.default().n)
  val p = P { name: "q" + "", n: 5 }
  val q = dup(p)
  println(q.name)
  val s = "hi" + "!"
  println(s.clone())
  val o: Option<i64> = None
  println(o.unwrapOrDefault())
  val r: Result<i64, str> = Err("no" + "")
  println(r.unwrapOrDefault())
  var nested: Vec<Vec<P>> = Vec.new()
  nested.push(xs.clone())
  val nested2 = nested.clone()
  val inner = nested2.get(0).clone()
  println(inner.get(1).name)
  val opt: Option<P> = Some(P { name: "o" + "1", n: 4 })
  val opt2 = opt.clone()
  val ov = opt2.unwrap()
  println(ov.name)
}
"""

CHURN = """#strict
struct P { name: str, n: i64 }
impl Clone for P { fn clone(self) -> P { return P { name: self.name + "", n: self.n } } }
impl Default for P { fn default() -> P { return P { name: "d" + "", n: 0 } } }
struct Pair<A, B> { a: A, b: B }
impl Clone for Pair<A, B> { fn clone(self) -> Pair<A, B> { return Pair { a: self.a.clone(), b: self.b.clone() } } }
fn make<T: Default>() -> T { val o: Option<T> = None; return o.unwrapOrDefault() }
fn main() {
  var total = 0
  var i = 0
  while i < 300 {
    var xs: Vec<P> = Vec.new()
    xs.push(P { name: "x" + strOf(i), n: i })
    xs.push(P { name: "y" + strOf(i), n: i })
    val ys = xs.clone()
    val zs = xs.slice(1, 99)
    var m: Map<str, P> = Map.new()
    m.set("k" + strOf(i), ys.get(0).clone())
    val m2 = m.clone()
    val vs = m2.values()
    val ks = m2.keys()
    total += len(ys.get(0).name) + len(zs.get(0).name) + len(vs.get(0).name) + len(ks.get(0))
    val r: Result<P, str> = Err("e" + strOf(i))
    val dflt = r.unwrapOrDefault()
    total += len(dflt.name)
    i += 1
  }
  println(total)
  val pr = Pair { a: P { name: "p" + "", n: 1 }, b: "s" + "" }
  val pr2 = pr.clone()
  println(pr2.a.name + pr2.b)
  val made = make<P>()
  println(made.n)
  println(make<i64>())
  val arr = [P { name: "a" + "", n: 1 }, P { name: "b" + "", n: 2 }]
  val arr2 = arr.clone()
  println(arr2[1].name)
  val plain = Pair { a: 1, b: 2 }
  val plain2 = plain.clone()
  println(plain2.a + plain2.b)
}
"""


class CloneDefault(unittest.TestCase):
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

    def run_both(self, src, expected_out):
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
            self.assertEqual(outs[0], expected_out)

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

    def test_core_both_backends(self):
        self.run_both(CORE, "a1z9b2\na1\nb2\nb2\nv1\nv1\nk\n"
                            "def\n7\nq\nhi!\n0\n0\nb2\no1\n")

    def test_churn_generic_alloc_flat(self):
        # per i: len("x"+i)+len("y"+i)+len("x"+i)+len("k"+i)
        # + len("d"); i<10: 2*4+1, i<100: 3*4+1, else 4*4+1
        # 90 + 1170 + 3400 = 4660
        self.run_both(CHURN, "4660\nps\n0\n0\nb\n3\n")

    def test_enum_map_key_builtin_defaults(self):
        self.run_both("""#strict
struct K { name: str }
impl Hash for K { fn hash(self) -> i64 { return len(self.name) } }
impl Eq for K { fn eq(self, other: &K) -> bool { return self.name == other.name } }
impl Clone for K { fn clone(self) -> K { return K { name: self.name + "" } } }
enum Shape { Dot, Box(str) }
impl Clone for Shape { fn clone(self) -> Shape { match self { Shape.Dot => return Shape.Dot, Shape.Box(s) => return Shape.Box(s + "") } } }
fn main() {
  var m: Map<K, i64> = Map.new()
  m.set(K { name: "a" + "b" }, 42)
  val ks = m.keys()
  println(ks.get(0).name)
  val m2 = m.clone()
  val probe = K { name: "ab" }
  println(m2.get(probe))
  val sh = Shape.Box("x" + "y")
  val sh2 = sh.clone()
  match sh2 { Shape.Dot => println("dot"), Shape.Box(s) => println(s) }
  val ov: Option<Vec<i64>> = None
  val v = ov.unwrapOrDefault()
  println(v.len())
  val oo: Option<Option<i64>> = None
  val inner = oo.unwrapOrDefault()
  println(inner.isNone())
  val sf: Option<f64> = None
  println(sf.unwrapOrDefault())
  val sb: Option<bool> = None
  println(sb.unwrapOrDefault())
  val ss: Option<str> = None
  println(len(ss.unwrapOrDefault()))
}
""", "ab\n42\nxy\n0\ntrue\n0.0\nfalse\n0\n")

    def test_nonstrict_core(self):
        self.run_both(CORE.replace("#strict", "#nonstrict"),
                      "a1z9b2\na1\nb2\nb2\nv1\nv1\nk\n"
                      "def\n7\nq\nhi!\n0\n0\nb2\no1\n")

    def test_clone_missing_impl(self):
        self.check_fails(
            "#strict\nstruct P { name: str }\n"
            "fn main() { var xs: Vec<P> = Vec.new()\n"
            "  val ys = xs.clone() }\n",
            "E_TYPE", "Vec.clone needs a cloneable")

    def test_unwrap_or_default_missing_impl(self):
        self.check_fails(
            "#strict\nstruct P { name: str }\n"
            "fn main() { val o: Option<P> = None\n"
            "  val p = o.unwrapOrDefault() }\n",
            "E_TRAIT", "unwrapOrDefault needs a Default payload")

    def test_clone_wrong_return(self):
        self.check_fails(
            "#strict\nstruct P { name: str }\n"
            "impl Clone for P { fn clone(self) -> i64 "
            "{ return 1 } }\nfn main() {}\n",
            "E_TRAIT", "Clone.clone returns P")

    def test_clone_move_self(self):
        self.check_fails(
            "#strict\nstruct P { name: str }\n"
            "impl Clone for P { fn clone(move self) -> P "
            "{ return self } }\nfn main() {}\n",
            "E_TRAIT", "Clone.clone takes borrow self")

    def test_default_with_self(self):
        self.check_fails(
            "#strict\nstruct P { name: str }\n"
            "impl Default for P { fn default(self) -> P "
            "{ return P { name: \"x\" } } }\nfn main() {}\n",
            "E_TRAIT", "Default.default takes 0 argument(s) and no self")

    def test_clone_bound_accepts_scalar(self):
        # Slice 37: <T: Clone> is satisfied by every cloneable
        # type; i64 clones via copy, no impl fn needed. (Slice
        # 36 rejected this; see test_clone_default_bounds.)
        self.run_both(
            "#strict\nfn dup<T: Clone>(x: &T) -> T "
            "{ return x.clone() }\n"
            "fn main() { val x = 1\n  println(dup(x)) }\n",
            "1\n")

    def test_clone_requirement_rejects_owned(self):
        self.check_fails(
            "#strict\nstruct P { name: str }\n"
            "fn dup<T>(x: &T) -> T { return x.clone() }\n"
            "fn main() { val p = P { name: \"x\" }\n"
            "  val q = dup(p) }\n",
            "E_GENERIC", "cannot be cloned")


if __name__ == "__main__":
    unittest.main()
