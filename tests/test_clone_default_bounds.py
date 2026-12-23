#!/usr/bin/env python3
"""Slice 37: builtin types satisfy <T: Clone>; T.default().

Before: <T: Clone> meant an explicit impl Clone only, so
dup(41)/dup("hi")/dup(vec) were E_TRAIT with the impossible
hint "add impl Clone for i64", and T.default() / i64.default()
were unknown-name errors even though Default bounds and
builtin defaults existed. Now every cloneable type (copy/str/
plain, Vec/Map/Option/Result/array of cloneable parts, impl
Clone) satisfies the bound, x.clone() on a bound parameter
lowers through clone_method (impl or builtin clone per
concrete type), T.default() records a default requirement
like clone, and scalar/str .default() works directly. Impls
reached only through a generic instantiation no longer warn
W_UNUSED_FN. Both backends, identical output, allocLive flat.
python3 -m unittest tests.test_clone_default_bounds -v
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

CORE = """#strict
struct P { s: str }
impl Clone for P { fn clone(self) -> P { return P { s: self.s.clone() } } }
impl Default for P { fn default() -> P { return P { s: "pd" } } }
fn dup<T: Clone>(x: T) -> T { return x.clone() }
fn dflt<T: Default>() -> T { return T.default() }
fn dflt2<T>() -> T { return T.default() }
fn outer<T>(v: Vec<T>) -> Vec<T> { return dup(v) }
fn dupRef<T: Clone>(x: &T) -> T { return x.clone() }
fn main() {
  println(dup(41))
  println(dup("hi"))
  println(dup(2.5))
  println(dup(true))
  var v: Vec<str> = Vec.new()
  v.push("a" + "")
  v.push("b" + "")
  val o = outer(v.clone())
  println(o.get(0))
  val w = dup(v)
  println(w.len())
  println(w.get(1))
  var m: Map<str, i64> = Map.new()
  m.set("k" + "", 7)
  val m2 = dup(m)
  println(m2.get("k"))
  val opt = dup(Some("x" + ""))
  println(opt.unwrap())
  val p = dup(P { s: "p" + "" })
  println(p.s)
  println(dflt<i64>())
  println(dflt<str>() == "")
  val pd = dflt<P>()
  println(pd.s)
  println(dflt2<bool>())
  val dv = dflt2<Vec<i64>>()
  println(dv.len())
  println(i64.default())
  println(f64.default())
  println(bool.default())
  println(str.default() == "")
  val ri = 9
  println(dupRef(ri))
  var rv: Vec<str> = Vec.new()
  rv.push("r" + "")
  val rw = dupRef(rv)
  println(rw.get(0))
  println(rv.len())
  val ro = Some("o" + "")
  println(dupRef(ro).unwrap())
}
"""

CHURN = """#strict
fn dup<T: Clone>(x: T) -> T { return x.clone() }
fn dflt<T: Default>() -> T { return T.default() }
fn main() {
  var total = 0
  var i = 0
  while i < 200 {
    var v: Vec<str> = Vec.new()
    v.push("x" + strOf(i))
    val w = dup(v)
    total += len(w.get(0))
    val s = dup("y" + strOf(i))
    total += len(s)
    total += dflt<i64>()
    i += 1
  }
  println(total)
  println(allocLive())
}
"""


class CloneDefaultBounds(unittest.TestCase):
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
        self.run_both(CORE, "41\nhi\n2.5\ntrue\na\n2\nb\n7\nx\np\n"
                            "0\ntrue\npd\nfalse\n0\n0\n0.0\n"
                            "false\ntrue\n9\nr\n1\no\n")

    def test_churn_alloc_flat(self):
        # per i: len("x"+i) + len("y"+i); i<10: 4, i<100: 6,
        # else 8 -> 40 + 540 + 800 = 1380
        self.run_both(CHURN, "1380\n0\n")

    def test_emitted_c_werror_clean_borrowed_temp(self):
        # Slice 28 late temps declared uninitialized: the
        # assign site's `if (live) drop(tmp)` tripped clang
        # -Wuninitialized under -Werror (found via dup(m)["k"]).
        if not shutil.which("clang"):
            self.skipTest("clang not available")
        src = """#strict
fn idm(m: Map<str, i64>) -> Map<str, i64> { return m }
fn main() {
  var m: Map<str, i64> = Map.new()
  m.set("k" + "", 7)
  println(idm(m)["k"])
}
"""
        with tempfile.TemporaryDirectory() as td:
            kat = os.path.join(td, "prog.kat")
            c = os.path.join(td, "prog.c")
            with open(kat, "w", encoding="utf-8") as f:
                f.write(src)
            r = subprocess.run(KATC + ["build", "--emit-c", c, kat],
                               capture_output=True, text=True,
                               timeout=120)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            r = subprocess.run(
                ["clang", "-std=c99", "-Wall", "-Wextra",
                 "-Werror", "-O3", "-c", c, "-o",
                 os.path.join(td, "prog.o")],
                capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_noncloneable_bound_rejected(self):
        self.check_fails("""#strict
struct P { s: str }
fn dup<T: Clone>(x: T) -> T { return x.clone() }
fn main() { println(dup(P { s: "p" }).s) }
""", "E_TRAIT", "add impl Clone for P")

    def test_vec_of_noncloneable_rejected(self):
        self.check_fails("""#strict
struct P { s: str }
fn dup<T: Clone>(x: T) -> T { return x.clone() }
fn main() { var v: Vec<P> = Vec.new(); println(dup(v).len()) }
""", "E_TRAIT", "Vec<P> does not implement Clone")

    def test_fn_type_not_cloneable(self):
        self.check_fails("""#strict
fn dup<T: Clone>(x: T) -> T { return x.clone() }
fn g() -> i64 { return 1 }
fn main() { println(dup(g)()) }
""", "E_TRAIT", "does not implement Clone")

    def test_propagation_through_unbounded_generic(self):
        self.check_fails("""#strict
struct P { s: str }
fn dup<T: Clone>(x: T) -> T { return x.clone() }
fn outer<T>(v: Vec<T>) -> Vec<T> { return dup(v) }
fn main() { var v: Vec<P> = Vec.new(); println(outer(v).len()) }
""", "E_GENERIC", "cannot be cloned")

    def test_nondefaultable_bound_rejected(self):
        self.check_fails("""#strict
struct P { s: str }
fn d<T: Default>() -> T { return T.default() }
fn main() { println(d<P>().s) }
""", "E_TRAIT", "P does not implement Default")

    def test_default_arity(self):
        self.check_fails("""#strict
fn main() { println(i64.default(1)) }
""", "E_ARITY", "i64.default() takes no arguments")

    def test_builtin_trait_hint_not_impossible_impl(self):
        self.check_fails("""#strict
fn first<T: Error>(x: T) -> i64 { return 0 }
fn main() { println(first(41)) }
""", "E_TRAIT", "impls can only be added for your own")


if __name__ == "__main__":
    unittest.main()
