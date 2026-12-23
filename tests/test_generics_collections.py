#!/usr/bin/env python3
"""Generics (monomorphized fn/struct), Vec<T>, Map<K,V>.
python3 -m unittest tests.test_generics_collections -v
"""
import os, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]
def run_src(src, cmd="run"):
    for kw in ("parallel ", "select {", "spawn ", "println(", "val ", "var ", "for ", "xs.", "m.", "ch.", "p.", "c.", "total", "s +=", "select {", "parallel ", "out.", "d = ", "e = ", "v.", "grid.", "row.", "bump(" ):
        src = src.replace(" " + kw, "\n" + kw)
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as f: f.write(src)
        return subprocess.run(KATC + [cmd, path], capture_output=True, timeout=60)
class T(unittest.TestCase):
    def ok(self, src, expected):
        r = run_src(src)
        self.assertEqual(r.returncode, 0, f"{src}\n{r.stdout!r}\n{r.stderr!r}")
        self.assertEqual(r.stdout.decode().strip(), expected)
    def err(self, src, needle):
        r = run_src(src)
        self.assertNotEqual(r.returncode, 0, f"{src}\n{r.stdout!r}")
        self.assertIn(needle, r.stderr.decode())
    def test_generic_fn_infer(self):
        self.ok("#strict\nfn id<T>(x: T) -> T { return x }\nfn main() { println(id(41) + 1) println(id(\"hi\")) }", "42\nhi")
    def test_generic_fn_explicit(self):
        self.ok("#strict\nfn id<T>(x: T) -> T { return x }\nfn main() { println(id<i64>(7)) }", "7")
    def test_generic_requirement_order(self):
        self.ok("#strict\nfn max_of<T>(a: T, b: T) -> T { if a > b { return a } return b }\nfn main() { println(max_of(3, 9)) println(max_of(\"a\", \"b\")) }", "9\nb")
    def test_generic_requirement_reject(self):
        self.err("#strict\nstruct P { x: i64 }\nfn max_of<T>(a: T, b: T) -> T { if a > b { return a } return b }\nfn main() { println(max_of(P{x:1}, P{x:2}).x) }", "cannot be ordered")
    def test_generic_arity(self):
        self.err("#strict\nfn id<T>(x: T) -> T { return x }\nfn main() { println(id<i64, str>(7)) }", "type argument")
    def test_generic_conflict(self):
        self.err("#strict\nfn pair<T>(a: T, b: T) -> T { return a }\nfn main() { println(pair(1, \"x\")) }", "type parameter T is both")
    def test_generic_struct(self):
        self.ok("#strict\nstruct Pair<A, B> { first: A, second: B }\nfn main() { val p = Pair { first: 41, second: \"x\" } println(p.first + 1) println(p.second) }", "42\nx")
    def test_generic_struct_explicit(self):
        self.ok("#strict\nstruct Pair<A, B> { first: A, second: B }\nfn main() { val p: Pair<i64, str> = Pair.new_pair() println(p.first) }".replace("Pair.new_pair()", "Pair { first: 1, second: \"x\" }"), "1")
    def test_nested_generic(self):
        self.ok("#strict\nfn wrap<T>(x: T) -> Vec<T> { var v: Vec<T> = Vec.new() v.push(x); return v }\nfn main() { val xs = wrap(41) println(xs.get(0) + 1) }", "42")
    def test_vec_basics(self):
        self.ok("#strict\nfn main() { var xs: Vec<i64> = Vec.new() xs.push(1) xs.push(2) xs.push(3) println(xs.len()) println(xs.pop()) println(xs.get(0)) xs.set(0, 9) println(xs[0]) }", "3\n3\n1\n9")
    def test_vec_iter_str(self):
        self.ok("#strict\nfn main() { var xs: Vec<str> = Vec.new() xs.push(\"a\") xs.push(\"b\") for x in xs { println(x) } }", "a\nb")
    def test_vec_grow(self):
        self.ok("#strict\nfn main() { var xs: Vec<i64> = Vec.new() for i in 0..1000 { xs.push(i) } var s = 0 for x in xs { s += x } println(s) }", "499500")
    def test_vec_sort_reverse(self):
        self.ok("#strict\nfn main() { var xs = vecNew<i64>() xs.push(3) xs.push(1) xs.push(2) xs.sort() println(xs.get(0)) xs.reverse() println(xs.get(0)) }", "1\n3")
    def test_map_basics(self):
        self.ok("#strict\nfn main() { var m: Map<str, i64> = Map.new() m.set(\"a\", 7) m.set(\"b\", 8) println(m.get(\"a\")) println(m.has(\"b\")) println(m.getOr(\"z\", 0)) println(m.remove(\"a\")) println(m.len()) }", "7\ntrue\n0\ntrue\n1")
    def test_map_i64_key_grow(self):
        self.ok("#strict\nfn main() { var m: Map<i64, i64> = Map.new() for i in 0..500 { m.set(i, i * 2) } println(m.get(499)) println(m.len()) }", "998\n500")
    def test_map_keys_values(self):
        # Order is unspecified (hash slots): sort before printing.
        self.ok("#strict\nfn main() { var m: Map<str, i64> = Map.new() m.set(\"b\", 2) m.set(\"a\", 1) m.set(\"c\", 3) var ks = m.keys()\n ks.sort() for k in ks { println(k) } var vs = m.values()\n vs.sort() for v in vs { println(v) } println(m.len()) }", "a\nb\nc\n1\n2\n3\n3")
    def test_map_keys_empty_and_tombstones(self):
        self.ok("#strict\nfn main() { var m: Map<i64, i64> = Map.new() println(m.keys().len()) for i in 0..100 { m.set(i, i) } for i in 0..100 { if i % 2 == 0 { m.remove(i) } } var ks = m.keys()\n ks.sort() println(ks.len()) println(ks.get(0)) println(ks.get(49)) }", "0\n50\n1\n99")
    def test_map_str_values_outlive_clear(self):
        # values() deep-copies str: clearing the Map must not
        # invalidate (or double-free) the collected strings.
        self.ok("#strict\nfn main() { var m: Map<i64, str> = Map.new() m.set(1, \"one\") m.set(2, \"two\") var names = m.values()\n names.sort() m.clear() for s in names { println(s) } var ks = m.keys()\n println(ks.len()) }", "one\ntwo\n0")
    def test_map_keys_outlive_map_mutation(self):
        self.ok("#nonstrict\nfn main() { var m: Map<str, str> = Map.new() m.set(\"x\", \"1\") var ks = m.keys()\n m.remove(\"x\") m.set(\"y\", \"2\") println(ks.get(0))\n var ks2 = m.keys()\n println(ks2.get(0)) }", "x\ny")
    def test_map_values_owned_reject(self):
        self.err("#strict\nstruct P { name: str }\nfn main() { var m: Map<str, P> = Map.new() var vs = m.values()\n println(vs.len()) }", "Map.values needs a cloneable")
    def test_map_keys_arity(self):
        self.err("#strict\nfn main() { var m: Map<str, i64> = Map.new() var ks = m.keys(1)\n println(ks.len()) }", "Map.keys takes 0")
    def test_temporary_collection_receiver(self):
        # m.keys().len() / xs.map(f).len(): the temporary must live
        # for the call and be dropped after (was stack-use-after-
        # scope + leaked buffer; ASan-verified manually).
        self.ok("#strict\nfn main() { var m: Map<str, i64> = Map.new() m.set(\"a\", 1) m.set(\"b\", 2) println(m.keys().len()) println(m.values().len()) var xs: Vec<i64> = Vec.new() xs.push(1) xs.push(2) xs.push(3) println(xs.map(|x| x * 10).len()) println(xs.filter(|x| x > 1).len()) }", "2\n2\n3\n2")
    def test_vec_map_str_elem(self):
        # Regression: Vec<str>.map lent &str as char** (slot
        # pointer) instead of const char* -> E_ICE_CODEGEN.
        self.ok("#strict\nfn main() { var xs: Vec<str> = Vec.new() xs.push(\"hi\") xs.push(\"hello\") val ys = xs.map(|s| s.len())\n println(ys.get(0)) println(ys.get(1)) println(xs.len()) }", "2\n5\n2")
    def test_vec_any_all_count(self):
        self.ok("#strict\nfn main() { var xs: Vec<str> = Vec.new() xs.push(\"hi\") xs.push(\"hello\") val empty: Vec<i64> = Vec.new() println(xs.any(|s| s.len() > 3)) println(xs.all(|s| s.len() > 3)) println(xs.count(|s| s.len() > 1)) println(empty.any(|x| x > 0)) println(empty.all(|x| x > 0)) println(empty.count(|x| x > 0)) println(xs.len()) }", "true\nfalse\n2\nfalse\ntrue\n0\n2")
    def test_vec_any_all_short_circuit(self):
        src = "#strict\nfn main() {\n var xs: Vec<i64> = Vec.new()\n xs.push(1)\n xs.push(2)\n xs.push(3)\n println(xs.any(|x| { println(x); return x == 2 }))\n println(xs.all(|x| { println(x); return x < 2 }))\n println(xs.count(|x| x > 1))\n}"
        self.ok(src, "1\n2\ntrue\n1\n2\nfalse\n2")
    def test_vec_predicate_owned_struct_and_nonstrict(self):
        self.ok("#strict\nstruct P { x: i64 }\nfn main() { var xs: Vec<P> = Vec.new() xs.push(P { x: 1 }) xs.push(P { x: 9 }) println(xs.any(|p| p.x > 5)) println(xs.count(|p| p.x > 0)) println(xs.len()) }", "true\n2\n2")
        self.ok("#nonstrict\nfn main() { var xs: Vec<str> = Vec.new() xs.push(\"a\") println(xs.all(|s| s.len() == 1)) }", "true")
    def test_vec_predicate_errors(self):
        self.err("#strict\nfn main() { var xs: Vec<i64> = Vec.new() println(xs.any(|x| x)) }", "closure returns bool, got i64")
        self.err("#strict\nfn main() { var xs: Vec<i64> = Vec.new() println(xs.count()) }", "Vec.count takes 1")
        self.err("#strict\nfn main() { var xs: Vec<i64> = Vec.new() println(xs.all(|x, y| true)) }", "cannot infer the type of closure parameter")
    def test_vec_find_position(self):
        self.ok("#strict\nfn main() { var xs: Vec<str> = Vec.new() xs.push(\"hi\") xs.push(\"hello\") println(xs.find(|s| s.len() > 3).unwrapOr(\"none\")) println(xs.find(|s| s.len() > 9).isNone()) println(xs.position(|s| s.len() > 3).unwrapOr(-1)) println(xs.position(|s| s.len() > 9).unwrapOr(-1)) println(xs.len()) }", "hello\ntrue\n1\n-1\n2")
        # find deep-copies str: clearing the Vec must not invalidate it
        self.ok("#strict\nfn main() { var xs: Vec<str> = Vec.new() xs.push(\"keep\") val f = xs.find(|s| true)\n xs.clear() println(f.unwrapOr(\"gone\")) }", "keep")
    def test_vec_position_owned_struct_and_nonstrict(self):
        self.ok("#strict\nstruct P { x: i64 }\nfn main() { var xs: Vec<P> = Vec.new() xs.push(P { x: 1 }) xs.push(P { x: 9 }) println(xs.position(|p| p.x > 5).unwrapOr(-1)) println(xs.len()) }", "1\n2")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new() xs.push(4) xs.push(8) println(xs.find(|x| x > 5).unwrapOr(-1)) }", "8")
    def test_vec_find_errors(self):
        self.err("#strict\nstruct P { x: i64 }\nfn main() { var xs: Vec<P> = Vec.new() println(xs.find(|p| true).isSome()) }", "Vec.find needs a copy or str")
        self.err("#strict\nfn main() { var xs: Vec<i64> = Vec.new() println(xs.position()) }", "Vec.position takes 1")
        self.err("#strict\nfn main() { var xs: Vec<i64> = Vec.new() println(xs.find(|x| x).isSome()) }", "closure returns bool, got i64")
    def test_vec_min_max_sum(self):
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [3, 1, 2] println(xs.min().unwrapOr(-1)) println(xs.max().unwrapOr(-1)) println(xs.sum()) val empty: Vec<i64> = Vec.new() println(empty.min().isNone()) println(empty.max().isNone()) println(empty.sum()) }", "1\n3\n6\ntrue\ntrue\n0")
        self.ok("#strict\nfn main() { val ws: Vec<str> = [\"pear\", \"apple\", \"fig\"] println(ws.min().unwrapOr(\"none\")) println(ws.max().unwrapOr(\"none\")) val fs: Vec<f64> = [1.5, -0.5, 2.25] println(fs.min().unwrapOr(0.0)) println(fs.sum()) }", "apple\npear\n-0.5\n3.25")
        # min deep-copies str: clearing the Vec must not invalidate it
        self.ok("#strict\nfn main() { var xs: Vec<str> = Vec.new() xs.push(\"keep\") val held = xs.min()\n xs.clear() println(held.unwrapOr(\"gone\")) }", "keep")
        self.ok("#nonstrict\nfn main() { val xs: Vec<i64> = [5, 2, 8] println(xs.max().unwrapOr(-1)) println(xs.sum()) }", "8\n15")
    def test_vec_min_max_sum_errors(self):
        self.err("#strict\nstruct P { x: i64 }\nfn main() { val xs: Vec<P> = Vec.new() println(xs.min().isSome()) }", "Vec.min needs i64/f64/str")
        self.err("#strict\nfn main() { val xs: Vec<str> = [\"a\"] println(xs.sum()) }", "Vec.sum needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1] println(xs.min(1).isSome()) }", "Vec.min takes 0")
    def test_vec_product_join(self):
        self.ok("#strict\nfn main() { val ns: Vec<i64> = [2, 3, 4] println(ns.product()) val fs: Vec<f64> = [1.5, 2.0] println(fs.product()) val none: Vec<i64> = Vec.new() println(none.product()) }", "24\n3.0\n1")
        self.ok("#strict\nfn main() { var xs: Vec<str> = Vec.new() xs.push(\"a\") xs.push(\"bb\") println(xs.join(\"-\")) println(join(xs, \",\")) val empty: Vec<str> = Vec.new() println(\"[\" + empty.join(\"-\") + \"]\") println(xs.len()) }", "a-bb\na,bb\n[]\n2")
        self.ok("#nonstrict\nfn main() { val xs: Vec<str> = [\"x\", \"y\"] println(xs.join(\"+\")) val ns: Vec<i64> = [3, 3] println(ns.product()) }", "x+y\n9")
    def test_vec_product_join_errors(self):
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1]\n println(xs.join(\"-\")) }", "Vec.join needs str")
        self.err("#strict\nfn main() { val xs: Vec<str> = [\"a\"]\n println(xs.product()) }", "Vec.product needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<str> = [\"a\"]\n println(xs.join(1)) }", "Vec.join argument 1 is str")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1]\n println(xs.product(1)) }", "Vec.product takes 0")
    def test_vec_fold(self):
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [1, 2, 3, 4] println(xs.fold(0, |acc, x| acc + x)) println(xs.fold(1, |acc, x| acc * x)) val empty: Vec<i64> = Vec.new() println(empty.fold(42, |acc, x| acc + x)) println(xs.len()) }", "10\n24\n42\n4")
        # owned str accumulator + owned elements lent &str
        self.ok("#strict\nfn main() { val ws: Vec<str> = [\"a\", \"bb\", \"ccc\"] println(ws.fold(\"\", |acc, w| acc + w)) println(ws.fold(0, |acc, w| acc + w.len())) println(ws.len()) }", "abbccc\n6\n3")
        # Vec accumulator (block closure) + struct elements lent &P
        # + temporary receiver
        self.ok("#strict\nstruct P { x: i64 }\nfn main() { val xs: Vec<i64> = [1, 2, 3] val seed: Vec<i64> = Vec.new() val grown = xs.fold(seed, |acc, x| { var a = acc\n a.push(x * 10)\n return a })\n println(grown.get(0))\n println(grown.get(2))\n var ps: Vec<P> = Vec.new()\n ps.push(P { x: 5 })\n ps.push(P { x: 7 })\n println(ps.fold(0, |acc, p| acc + p.x))\n println(xs.map(|x| x + 1).fold(0, |acc, x| acc + x)) }", "10\n30\n12\n9")
        self.ok("#nonstrict\nfn main() { val xs: Vec<i64> = [5, 2, 8] println(xs.fold(0, |acc, x| acc + x)) }", "15")
    def test_vec_fold_errors(self):
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1]\n println(xs.fold(0)) }", "Vec.fold takes 2")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1]\n println(xs.fold(0, |acc, x| \"no\")) }", "closure returns i64, got str")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1] val s = \"hi\"\n println(xs.fold(&s, |acc, x| acc)) }", "Vec.fold accumulator must be an owned")
        # init moves in: reuse after is E_MOVE
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1] val seed = \"hi\"\n println(xs.fold(seed, |acc, x| acc))\n println(seed) }", "use of moved value 'seed'")
    def test_vec_take_drop(self):
        # clamping: n past len, negative n, empty source; source intact
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [1, 2, 3, 4]\n val head = xs.take(2)\n println(head.get(0))\n println(head.get(1))\n val tail = xs.drop(3)\n println(tail.len())\n println(tail.get(0))\n println(xs.take(99).len())\n println(xs.drop(99).len())\n println(xs.take(-1).len())\n println(xs.drop(-1).len())\n println(xs.take(0).len())\n println(xs.drop(0).len())\n println(xs.len())\n println(xs.map(|x| x * 10).drop(1).get(0)) }", "1\n2\n1\n4\n4\n0\n0\n4\n0\n4\n4\n20")
        # str elements deep-copy: result outlives clear() of source
        self.ok("#strict\nfn main() { var ws: Vec<str> = [\"a\", \"bb\", \"ccc\"]\n val head = ws.take(2)\n val tail = ws.drop(2)\n ws.clear()\n println(head.get(1))\n println(tail.get(0)) }", "bb\nccc")
        self.ok("#nonstrict\nfn main() { val xs: Vec<i64> = [5, 2, 8] println(xs.drop(1).get(0)) }", "2")
    def test_vec_take_drop_errors(self):
        self.err("#strict\nstruct P { name: str }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"x\" })\n println(ps.take(1).len()) }", "Vec.take needs a cloneable")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1]\n println(xs.drop(\"x\").len()) }", "Vec.drop argument 1 is i64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1]\n println(xs.take().len()) }", "Vec.take takes 1")
    def test_vec_slice(self):
        # bounds clamp to 0..len; hi <= lo is empty; source intact
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [10, 20, 30, 40]\n val mid = xs.slice(1, 3)\n println(mid.len())\n println(mid.get(0))\n println(mid.get(1))\n println(xs.slice(-5, 99).len())\n println(xs.slice(3, 1).len())\n println(xs.slice(2, 2).len())\n println(xs.slice(0, 0).len())\n println(xs.len())\n println(xs.map(|x| x * 10).slice(1, 2).get(0)) }", "2\n20\n30\n4\n0\n0\n0\n4\n200")
        # str elements deep-copy: result outlives clear() of source
        self.ok("#strict\nfn main() { var ws: Vec<str> = [\"a\", \"bb\", \"ccc\"]\n val mid = ws.slice(1, 3)\n ws.clear()\n println(mid.get(0))\n println(mid.get(1)) }", "bb\nccc")
        self.ok("#nonstrict\nfn main() { val xs: Vec<i64> = [5, 2, 8] println(xs.slice(1, 9).get(1)) }", "8")
    def test_vec_slice_errors(self):
        self.err("#strict\nstruct P { name: str }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"x\" })\n println(ps.slice(0, 1).len()) }", "Vec.slice needs a cloneable")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1]\n println(xs.slice(0, \"x\").len()) }", "Vec.slice argument 2 is i64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1]\n println(xs.slice(1).len()) }", "Vec.slice takes 2")
    def test_vec_dedup(self):
        # consecutive duplicates only; sort() first for all of them
        self.ok("#strict\nfn main() { var xs: Vec<i64> = [1, 1, 2, 1, 3, 3, 3]\n xs.dedup()\n println(xs.len())\n println(xs.get(0))\n println(xs.get(1))\n println(xs.get(2))\n println(xs.get(3))\n var ys: Vec<i64> = [3, 1, 3, 1]\n ys.sort()\n ys.dedup()\n println(ys.len())\n var e: Vec<i64> = Vec.new()\n e.dedup()\n println(e.len())\n var one: Vec<i64> = [7, 7]\n one.dedup()\n println(one.len()) }", "4\n1\n2\n1\n3\n2\n0\n1")
        # str duplicates are dropped, kept strings stay owned
        self.ok("#strict\nfn main() { var ws: Vec<str> = [\"a\", \"a\", \"bb\", \"bb\", \"a\"]\n ws.dedup()\n println(ws.join(\",\")) }", "a,bb,a")
        self.ok("#nonstrict\nfn main() { var ws: Vec<str> = [\"x\", \"x\", \"y\"]\n ws.dedup()\n println(ws.join(\",\")) }", "x,y")
    def test_vec_dedup_errors(self):
        # slice 32: equatable struct dedup works; fn-field rejects
        self.ok("#strict\nstruct P { x: i64 }\nfn main() { var ps: Vec<P> = [P { x: 1 }, P { x: 1 }]\n ps.dedup()\n println(ps.len()) }", "1")
        self.err("#strict\nstruct P { f: fn(i64) -> i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.dedup() }", "Vec.dedup needs i64/f64/bool/str or Eq")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 1]\n xs.dedup() }", "cannot call dedup() on val")
        self.err("#strict\nfn main() { var xs: Vec<i64> = [1, 1]\n xs.dedup(1) }", "Vec.dedup takes 0")
    def test_vec_retain(self):
        # in-place filter; owned elements work (filter cannot)
        self.ok("#strict\nfn main() { var xs: Vec<i64> = [1, 2, 3, 4, 5]\n xs.retain(|x| x % 2 == 1)\n println(xs.len())\n println(xs.sum())\n var e: Vec<i64> = Vec.new()\n e.retain(|x| true)\n println(e.len()) }", "3\n9\n0")
        self.ok("#strict\nstruct P { name: str, hp: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", hp: 0 })\n ps.push(P { name: \"bb\", hp: 5 })\n ps.push(P { name: \"ccc\", hp: 0 })\n ps.retain(|p| p.hp > 0)\n println(ps.len())\n println(ps.get(0).name) }", "1\nbb")
        self.ok("#strict\nfn main() { var ws: Vec<str> = [\"a\", \"bb\", \"c\"]\n ws.retain(|w| w.len() > 1)\n println(ws.join(\",\")) }", "bb")
        self.ok("#nonstrict\nfn main() { var ws: Vec<str> = [\"x\", \"yy\", \"z\"]\n ws.retain(|w| w.len() > 1)\n println(ws.join(\",\")) }", "yy")
    def test_vec_retain_errors(self):
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1]\n xs.retain(|x| true) }", "cannot call retain() on val")
        self.err("#strict\nfn main() { var xs: Vec<i64> = [1]\n xs.retain() }", "Vec.retain takes 1")
        self.err("#strict\nfn main() { var xs: Vec<i64> = [1]\n xs.retain(|x| x) }", "closure returns bool, got i64")
    def test_vec_is_sorted_binary_search(self):
        # leftmost match; absent/empty -> None; duplicates, ends
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [1, 2, 2, 2, 5, 9]\n println(xs.isSorted())\n println(xs.binarySearch(1).unwrapOr(-1))\n println(xs.binarySearch(2).unwrapOr(-1))\n println(xs.binarySearch(9).unwrapOr(-1))\n println(xs.binarySearch(3).unwrapOr(-1))\n println(xs.binarySearch(0).unwrapOr(-1))\n println(xs.binarySearch(99).unwrapOr(-1))\n val bad: Vec<i64> = [1, 3, 2]\n println(bad.isSorted())\n val e: Vec<i64> = Vec.new()\n println(e.isSorted())\n println(e.binarySearch(1).unwrapOr(-1))\n val one: Vec<i64> = [7]\n println(one.isSorted())\n println(one.binarySearch(7).unwrapOr(-1)) }", "true\n0\n1\n5\n-1\n-1\n-1\nfalse\ntrue\n-1\ntrue\n0")
        # str lexicographic, bool, f64; sort() then search round-trip
        self.ok("#strict\nfn main() { var ws: Vec<str> = [\"pear\", \"apple\", \"fig\"]\n println(ws.isSorted())\n ws.sort()\n println(ws.isSorted())\n println(ws.binarySearch(\"fig\").unwrapOr(-1))\n println(ws.binarySearch(\"kiwi\").unwrapOr(-1))\n val bs: Vec<bool> = [false, true, true]\n println(bs.isSorted())\n println(bs.binarySearch(true).unwrapOr(-1))\n val fs: Vec<f64> = [0.5, 1.5, 2.5]\n println(fs.binarySearch(1.5).unwrapOr(-1)) }", "false\ntrue\n1\n-1\ntrue\n1\n1")
        self.ok("#nonstrict\nfn main() { val xs: Vec<i64> = [3, 1] println(xs.isSorted()) }", "false")
    def test_vec_is_sorted_binary_search_errors(self):
        self.err("#strict\nstruct P { x: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { x: 1 })\n println(ps.isSorted()) }", "Vec.isSorted needs i64/f64/bool/str or Ord")
        self.err("#strict\nstruct P { x: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n println(ps.binarySearch(P { x: 1 }).unwrapOr(-1)) }", "Vec.binarySearch needs i64/f64/bool/str or Ord")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1]\n println(xs.binarySearch(\"x\").unwrapOr(-1)) }", "Vec.binarySearch argument 1 is i64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1]\n println(xs.isSorted(1)) }", "Vec.isSorted takes 0")
    def test_vec_swap(self):
        # exchange in place; same index is a no-op
        self.ok("#strict\nfn main() { var xs: Vec<i64> = [1, 2, 3]\n xs.swap(0, 2)\n println(xs.get(0))\n println(xs.get(1))\n println(xs.get(2))\n xs.swap(1, 1)\n println(xs.get(1)) }", "3\n2\n1\n2")
        # owned elements trade slots, nothing drops early
        self.ok("#strict\nstruct P { name: str, hp: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", hp: 1 })\n ps.push(P { name: \"bb\", hp: 2 })\n ps.swap(0, 1)\n println(ps.get(0).name)\n println(ps.get(1).name)\n var ws: Vec<str> = [\"x\", \"yy\"]\n ws.swap(0, 1)\n println(ws.join(\",\")) }", "bb\na\nyy,x")
        self.ok("#nonstrict\nfn main() { var ws: Vec<str> = [\"x\", \"yy\"]\n ws.swap(1, 0)\n println(ws.join(\",\")) }", "yy,x")
    def test_vec_swap_errors(self):
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n xs.swap(0, 1) }", "cannot call swap() on val")
        self.err("#strict\nfn main() { var xs: Vec<i64> = [1, 2]\n xs.swap(0) }", "Vec.swap takes 2")
        self.err("#strict\nfn main() { var xs: Vec<i64> = [1, 2]\n xs.swap(0, \"x\") }", "Vec.swap argument 2 is i64")
    def test_vec_extend(self):
        # appends all, source moves in, empty source is a no-op
        self.ok("#strict\nfn main() { var xs: Vec<i64> = [1, 2]\n val ys: Vec<i64> = [3, 4, 5]\n xs.extend(ys)\n println(xs.len())\n println(xs.get(4))\n val e: Vec<i64> = Vec.new()\n xs.extend(e)\n println(xs.len()) }", "5\n5\n5")
        # owned elements transfer, str included; growth in one shot
        self.ok("#strict\nstruct P { name: str, hp: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"x\", hp: 1 })\n var qs: Vec<P> = Vec.new()\n qs.push(P { name: \"y\", hp: 2 })\n ps.extend(qs)\n println(ps.len())\n println(ps.get(1).name)\n var ws: Vec<str> = [\"a\"]\n val vs: Vec<str> = [\"bb\", \"ccc\"]\n ws.extend(vs)\n println(ws.join(\",\")) }", "2\ny\na,bb,ccc")
        self.ok("#nonstrict\nfn main() { var ws: Vec<str> = [\"a\"]\n val vs: Vec<str> = [\"b\", \"c\"]\n ws.extend(vs)\n println(ws.join(\",\")) }", "a,b,c")
    def test_vec_extend_errors(self):
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1]\n val ys: Vec<i64> = [2]\n xs.extend(ys) }", "cannot call extend() on val")
        self.err("#strict\nfn main() { var xs: Vec<i64> = [1]\n xs.extend(xs) }", "cannot extend 'xs' with itself")
        self.err("#strict\nfn main() { var xs: Vec<i64> = [1]\n val ys: Vec<str> = [\"a\"]\n xs.extend(ys) }", "Vec.extend argument 1 is Vec<i64>")
        self.err("#strict\nfn main() { var xs: Vec<i64> = [1]\n val ys: Vec<i64> = [2]\n xs.extend(ys)\n println(ys.len()) }", "use of moved value 'ys'")
    def test_vec_truncate(self):
        # keep first n in place; n clamps 0..len; regrowth works
        self.ok("#strict\nfn main() { var xs: Vec<i64> = [1, 2, 3, 4]\n xs.truncate(2)\n println(xs.len())\n println(xs.get(1))\n xs.truncate(99)\n println(xs.len())\n xs.truncate(-1)\n println(xs.len())\n xs.push(9)\n println(xs.get(0))\n var e: Vec<i64> = Vec.new()\n e.truncate(0)\n println(e.len()) }", "2\n2\n2\n0\n9\n0")
        # owned tail elements drop; kept ones stay owned
        self.ok("#strict\nstruct P { name: str, hp: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", hp: 1 })\n ps.push(P { name: \"bb\", hp: 2 })\n ps.push(P { name: \"ccc\", hp: 3 })\n ps.truncate(1)\n println(ps.len())\n println(ps.get(0).name)\n var ws: Vec<str> = [\"x\", \"yy\", \"zzz\"]\n ws.truncate(2)\n println(ws.join(\",\")) }", "1\na\nx,yy")
        self.ok("#nonstrict\nfn main() { var ws: Vec<str> = [\"a\", \"b\", \"c\"]\n ws.truncate(1)\n println(ws.join(\",\"))\n ws.push(\"d\")\n println(ws.join(\",\")) }", "a\na,d")
    def test_vec_truncate_errors(self):
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n xs.truncate(1) }", "cannot call truncate() on val")
        self.err("#strict\nfn main() { var xs: Vec<i64> = [1, 2]\n xs.truncate() }", "Vec.truncate takes 1")
        self.err("#strict\nfn main() { var xs: Vec<i64> = [1, 2]\n xs.truncate(\"x\") }", "Vec.truncate argument 1 is i64")
    def test_vec_rotate(self):
        # in-place rotate; n wraps modulo len, negative = other way
        self.ok("#strict\nfn main() { var xs: Vec<i64> = [1, 2, 3, 4]\n xs.rotateLeft(1)\n println(xs.get(0))\n println(xs.get(3))\n xs.rotateRight(1)\n println(xs.get(0))\n xs.rotateLeft(6)\n println(xs.get(0))\n xs.rotateLeft(-1)\n println(xs.get(0))\n xs.rotateRight(-2)\n println(xs.get(0))\n var e: Vec<i64> = Vec.new()\n e.rotateLeft(5)\n println(e.len())\n var one: Vec<i64> = [7]\n one.rotateRight(3)\n println(one.get(0)) }", "2\n1\n1\n3\n2\n4\n0\n7")
        # owned elements trade slots, nothing drops or aliases
        self.ok("#strict\nstruct P { name: str, hp: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", hp: 1 })\n ps.push(P { name: \"bb\", hp: 2 })\n ps.push(P { name: \"ccc\", hp: 3 })\n ps.rotateRight(1)\n println(ps.get(0).name)\n println(ps.get(1).name)\n var ws: Vec<str> = [\"x\", \"yy\", \"zzz\"]\n ws.rotateLeft(2)\n println(ws.join(\",\")) }", "ccc\na\nzzz,x,yy")
        self.ok("#nonstrict\nfn main() { var ws: Vec<str> = [\"a\", \"b\", \"c\"]\n ws.rotateLeft(1)\n println(ws.join(\",\"))\n ws.rotateRight(4)\n println(ws.join(\",\")) }", "b,c,a\na,b,c")
    def test_vec_rotate_errors(self):
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n xs.rotateLeft(1) }", "cannot call rotateLeft() on val")
        self.err("#strict\nfn main() { var xs: Vec<i64> = [1, 2]\n xs.rotateRight() }", "Vec.rotateRight takes 1")
        self.err("#strict\nfn main() { var xs: Vec<i64> = [1, 2]\n xs.rotateLeft(\"x\") }", "Vec.rotateLeft argument 1 is i64")
    def test_vec_last_index_of(self):
        # last matching index, -1 absent; indexOf stays first match
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [2, 7, 2, 2, 9]\n println(xs.indexOf(2))\n println(xs.lastIndexOf(2))\n println(xs.lastIndexOf(9))\n println(xs.lastIndexOf(5))\n val ws: Vec<str> = [\"a\", \"b\", \"a\"]\n println(ws.lastIndexOf(\"a\"))\n println(ws.lastIndexOf(\"z\"))\n val fs: Vec<f64> = [1.5, 2.5, 1.5]\n println(fs.lastIndexOf(1.5))\n val bs: Vec<bool> = [true, false, true]\n println(bs.lastIndexOf(true))\n val e: Vec<i64> = Vec.new()\n println(e.lastIndexOf(1)) }", "0\n3\n4\n-1\n2\n-1\n2\n2\n-1")
        self.ok("#nonstrict\nfn main() { val ws: Vec<str> = [\"x\", \"y\", \"x\"]\n println(ws.lastIndexOf(\"x\")) }", "2")
    def test_vec_last_index_of_errors(self):
        self.ok("#strict\nstruct P { hp: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { hp: 1 })\n println(ps.lastIndexOf(P { hp: 1 })) }", "0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.lastIndexOf()) }", "Vec.lastIndexOf takes 1")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.lastIndexOf(\"x\")) }", "Vec.lastIndexOf argument 1 is i64")
    def test_vec_count_of(self):
        # how many elements equal x, 0 absent; == so NaN never counts
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [2, 7, 2, 2, 9]\n println(xs.countOf(2))\n println(xs.countOf(9))\n println(xs.countOf(5))\n val ws: Vec<str> = [\"a\", \"b\", \"a\"]\n println(ws.countOf(\"a\"))\n val fs: Vec<f64> = [1.5, 1.5, 0.0 / 0.0]\n println(fs.countOf(1.5))\n println(fs.countOf(0.0 / 0.0))\n val bs: Vec<bool> = [true, false, true]\n println(bs.countOf(true))\n val e: Vec<i64> = Vec.new()\n println(e.countOf(1)) }", "3\n1\n0\n2\n2\n0\n2\n0")
        self.ok("#nonstrict\nfn main() { val ws: Vec<str> = [\"x\", \"y\", \"x\"]\n println(ws.countOf(\"x\")) }", "2")
    def test_vec_count_of_errors(self):
        self.ok("#strict\nstruct P { hp: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { hp: 1 })\n println(ps.countOf(P { hp: 1 })) }", "1")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.countOf()) }", "Vec.countOf takes 1")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.countOf(\"x\")) }", "Vec.countOf argument 1 is i64")
    def test_vec_take_drop_while(self):
        # prefix/suffix by predicate, fresh owned Vec, val ok;
        # first false ends the run (later matches not kept)
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [1, 2, 9, 3]\n val a = xs.takeWhile(|x| x < 5)\n println(a.len())\n println(a.get(1))\n val b = xs.dropWhile(|x| x < 5)\n println(b.len())\n println(b.get(0))\n println(b.get(1))\n println(xs.takeWhile(|x| x < 0).len())\n println(xs.dropWhile(|x| x < 100).len())\n println(xs.takeWhile(|x| x < 100).len())\n println(xs.dropWhile(|x| x < 0).len())\n val e: Vec<i64> = Vec.new()\n println(e.takeWhile(|x| true).len())\n println(e.dropWhile(|x| true).len())\n println(xs.len()) }", "2\n2\n2\n9\n3\n0\n0\n4\n4\n0\n0\n4")
        # predicate stops at first false: sees 1, 2, 9 only
        src = "#strict\nfn main() {\n val xs: Vec<i64> = [1, 2, 9, 3]\n println(xs.takeWhile(|x| { println(x); return x < 5 }).len())\n println(xs.dropWhile(|x| { println(x); return x < 5 }).len())\n}"
        self.ok(src, "1\n2\n9\n2\n1\n2\n9\n2")
        # str deep-copied: result outlives clear() of the source
        self.ok("#strict\nfn main() { var ws: Vec<str> = Vec.new()\n for i in 0..100 { ws.push(\"s{i}\") }\n val c = ws.dropWhile(|w| w.len() < 3)\n val d = ws.takeWhile(|w| w.len() < 3)\n ws.clear()\n println(c.len())\n println(c.get(0))\n println(d.len())\n println(d.get(9)) }", "90\ns10\n10\ns9")
        self.ok("#nonstrict\nfn main() { val ws: Vec<str> = [\"a\", \"bb\", \"ccc\", \"d\"]\n println(ws.takeWhile(|w| w.len() < 3).len())\n val t = ws.dropWhile(|w| w.len() < 3)\n println(t.get(0)) }", "2\nccc")
    def test_vec_take_drop_while_errors(self):
        self.err("#strict\nstruct P { hp: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { hp: 1 })\n println(ps.takeWhile(|p| p.hp > 0).len()) }", "Vec.takeWhile needs a copy or str")
        self.err("#strict\nstruct P { hp: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { hp: 1 })\n println(ps.dropWhile(|p| p.hp > 0).len()) }", "Vec.dropWhile needs a copy or str")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1]\n println(xs.takeWhile().len()) }", "Vec.takeWhile takes 1")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1]\n println(xs.dropWhile(|x| x).len()) }", "closure returns bool, got i64")
    def test_vec_resize(self):
        # grow fills copies, shrink drops tail, n<0 empties,
        # same-size no-op; value borrowed (stays usable)
        self.ok("#strict\nfn main() { var xs: Vec<i64> = [1, 2]\n xs.resize(5, 9)\n println(xs.len())\n println(xs.get(0))\n println(xs.get(4))\n xs.resize(5, 0)\n println(xs.get(4))\n xs.resize(1, 0)\n println(xs.len())\n println(xs.get(0))\n xs.resize(-3, 7)\n println(xs.len())\n xs.resize(3, 4)\n println(xs.sum()) }", "5\n1\n9\n9\n1\n1\n0\n12")
        # str deep-copied per slot: set() one, others intact,
        # fill value itself still usable after
        self.ok("#strict\nfn main() { var ws: Vec<str> = Vec.new()\n val fill = \"ab\" + \"c\"\n ws.resize(100, fill)\n println(fill)\n ws.set(0, \"z\")\n println(ws.get(0))\n println(ws.get(99))\n ws.resize(2, \"q\")\n println(ws.len())\n println(ws.get(1)) }", "abc\nz\nabc\n2\nabc")
        self.ok("#nonstrict\nfn main() { var ws: Vec<str> = [\"a\"]\n ws.resize(100, \"x\")\n println(ws.len())\n println(ws.get(99))\n ws.resize(2, \"y\")\n println(ws.len())\n println(ws.get(1)) }", "100\nx\n2\nx")
    def test_vec_resize_errors(self):
        self.err("#strict\nstruct P { hp: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.resize(2, P { hp: 1 }) }", "Vec.resize needs a copy or str")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1]\n xs.resize(2, 0) }", "cannot call resize() on val")
        self.err("#strict\nfn main() { var xs: Vec<i64> = [1]\n xs.resize(2) }", "Vec.resize takes 2")
        self.err("#strict\nfn main() { var xs: Vec<i64> = [1]\n xs.resize(2, \"x\") }", "Vec.resize argument 2 is i64")
    def test_vec_fill(self):
        # replace every element, length unchanged, empty no-op
        self.ok("#strict\nfn main() { var xs: Vec<i64> = [1, 2, 3]\n xs.fill(9)\n println(xs.len())\n println(xs.sum())\n println(xs.get(1))\n var e: Vec<i64> = Vec.new()\n e.fill(5)\n println(e.len())\n xs.fill(-1)\n println(xs.sum()) }", "3\n27\n9\n0\n-3")
        # str deep-copied per slot, value borrowed/stays usable,
        # temp value clean
        self.ok("#strict\nfn main() { var ws: Vec<str> = [\"a\", \"bb\", \"ccc\"]\n val v = \"x\" + \"y\"\n ws.fill(v)\n println(v)\n ws.set(0, \"z\")\n println(ws.get(0))\n println(ws.get(2))\n ws.fill(v)\n println(ws.get(0))\n println(ws.get(2))\n ws.fill(\"t\" + \"u\")\n println(ws.get(1)) }", "xy\nz\nxy\nxy\nxy\ntu")
        self.ok("#nonstrict\nfn main() { var ws: Vec<str> = [\"a\", \"b\"]\n ws.fill(\"q\")\n println(ws.len())\n println(ws.get(0))\n println(ws.get(1)) }", "2\nq\nq")
    def test_vec_fill_errors(self):
        self.err("#strict\nstruct P { hp: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.fill(P { hp: 1 }) }", "Vec.fill needs a copy or str")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1]\n xs.fill(0) }", "cannot call fill() on val")
        self.err("#strict\nfn main() { var xs: Vec<i64> = [1]\n xs.fill() }", "Vec.fill takes 1")
        self.err("#strict\nfn main() { var xs: Vec<i64> = [1]\n xs.fill(\"x\") }", "Vec.fill argument 1 is i64")
    def test_vec_capacity_reserve_shrink(self):
        # capacity >= len; reserve(n) = room for n MORE, no len
        # change, n<=0 no-op; shrinkToFit makes cap == len and
        # an empty Vec frees its buffer (cap 0, still pushable)
        self.ok("#strict\nfn main() { var xs: Vec<i64> = Vec.new()\n println(xs.capacity())\n xs.reserve(100)\n println(xs.capacity() >= 100)\n println(xs.len())\n for i in 0..100 { xs.push(i) }\n println(xs.sum())\n xs.reserve(0)\n xs.reserve(-5)\n println(xs.len())\n xs.truncate(3)\n xs.shrinkToFit()\n println(xs.capacity())\n println(xs.sum())\n xs.clear()\n xs.shrinkToFit()\n println(xs.capacity())\n xs.push(7)\n println(xs.get(0)) }", "0\ntrue\n0\n4950\n100\n3\n3\n0\n7")
        # str + owned elements survive realloc/shrink intact
        self.ok("#strict\nfn main() { var ws: Vec<str> = [\"a\", \"bb\"]\n ws.reserve(50)\n ws.push(\"ccc\")\n ws.shrinkToFit()\n println(ws.capacity())\n println(ws.join(\",\")) }", "3\na,bb,ccc")
        self.ok("#nonstrict\nfn main() { var ws: Vec<str> = [\"a\", \"b\"]\n ws.reserve(64)\n for i in 0..64 { ws.push(\"x\" + strOf(i)) }\n ws.truncate(2)\n ws.shrinkToFit()\n println(ws.capacity())\n println(ws.join(\",\")) }", "2\na,b")
    def test_vec_capacity_reserve_shrink_errors(self):
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1]\n xs.reserve(4) }", "cannot call reserve() on val")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1]\n xs.shrinkToFit() }", "cannot call shrinkToFit() on val")
        self.err("#strict\nfn main() { var xs: Vec<i64> = [1]\n xs.reserve() }", "Vec.reserve takes 1")
        self.err("#strict\nfn main() { var xs: Vec<i64> = [1]\n xs.reserve(\"x\") }", "Vec.reserve argument 1 is i64")
        self.err("#strict\nfn main() { var xs: Vec<i64> = [1]\n println(xs.capacity(1)) }", "Vec.capacity takes 0")
    def test_vec_starts_ends_with(self):
        # prefix/suffix vs another Vec<T>, borrowed not moved;
        # empty is true, longer is false, literal/slice temps drop
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [1, 2, 3, 4]\n val pre: Vec<i64> = [1, 2]\n val suf: Vec<i64> = [3, 4]\n val empty: Vec<i64> = Vec.new()\n val longer: Vec<i64> = [1, 2, 3, 4, 5]\n println(xs.startsWith(pre))\n println(xs.endsWith(suf))\n println(xs.startsWith(empty))\n println(xs.endsWith(empty))\n println(xs.startsWith(longer))\n println(xs.endsWith([2, 4]))\n println(xs.startsWith([1, 2]))\n println(xs.endsWith(xs.slice(2, 4)))\n println(xs.startsWith(xs))\n println(xs.startsWith(&pre))\n println(pre.len())\n val ws: Vec<str> = [\"a\", \"b\", \"c\"]\n println(ws.startsWith([\"a\"]))\n println(ws.endsWith([\"b\", \"c\"]))\n println(ws.len()) }", "true\ntrue\ntrue\ntrue\nfalse\nfalse\ntrue\ntrue\ntrue\ntrue\n2\ntrue\ntrue\n3")
        self.ok("#strict\nfn check(vec: &Vec<i64>, pre: &Vec<i64>) -> bool { return vec.startsWith(pre) }\nfn main() { val xs: Vec<i64> = [1, 2, 3]\n val pre: Vec<i64> = [1]\n println(check(&xs, &pre)) }", "true")
        self.ok("#nonstrict\nfn main() { val ws: Vec<str> = [\"x\", \"y\"]\n println(ws.startsWith([\"x\"]))\n println(ws.endsWith([\"z\"])) }", "true\nfalse")
    def test_vec_starts_ends_with_errors(self):
        self.ok("#strict\nstruct P { hp: i64 }\nfn main() { val ps: Vec<P> = [P { hp: 1 }]\n println(ps.startsWith(ps)) }", "true")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1]\n println(xs.startsWith()) }", "Vec.startsWith takes 1")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1]\n val ws: Vec<str> = [\"a\"]\n println(xs.endsWith(ws)) }", "Vec.endsWith argument 1 is Vec<i64>")
    def test_vec_clone(self):
        # fresh owned copy: mutating/clearing either side leaves
        # the other intact; str elements deep-copied
        self.ok("#strict\nfn main() { var xs: Vec<i64> = [1, 2, 3]\n var ys = xs.clone()\n ys.push(4)\n ys.set(0, 99)\n println(xs.len())\n println(xs.get(0))\n println(ys.len())\n println(ys.get(0))\n println(ys.get(3))\n var ws: Vec<str> = [\"a\", \"b\"]\n var vs = ws.clone()\n ws.clear()\n println(vs.len())\n println(vs.get(1))\n val e: Vec<i64> = Vec.new()\n println(e.clone().len())\n var zs: Vec<i64> = [5, 6]\n zs.extend(zs.clone())\n println(zs.len())\n println(zs.get(2)) }", "3\n1\n4\n99\n4\n2\nb\n0\n4\n5")
        self.ok("#strict\nfn dup(vec: &Vec<str>) -> Vec<str> { return vec.clone() }\nfn main() { val ws: Vec<str> = [\"x\"]\n val vs = dup(&ws)\n println(vs.get(0))\n println(ws.len()) }", "x\n1")
        self.ok("#nonstrict\nfn main() { var ws: Vec<str> = [\"x\", \"y\"]\n var vs = ws.clone()\n vs.push(\"z\")\n println(ws.len())\n println(vs.len()) }", "2\n3")
    def test_vec_clone_errors(self):
        self.err("#strict\nstruct P { name: str }\nfn main() { val ps: Vec<P> = Vec.new()\n val qs = ps.clone() }", "Vec.clone needs a cloneable")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1]\n val ys = xs.clone(1) }", "Vec.clone takes 0")
    def test_map_clone(self):
        # fresh owned copy: mutating/clearing either side leaves
        # the other intact; str keys/values deep-copied
        self.ok("#strict\nfn main() { var m: Map<str, str> = Map.new()\n m.set(\"a\", \"1\")\n m.set(\"b\", \"2\")\n var c = m.clone()\n m.clear()\n m.set(\"a\", \"changed\")\n println(c.len())\n println(c.get(\"a\"))\n println(c.get(\"b\"))\n c.remove(\"b\")\n c.set(\"z\", \"9\")\n println(m.len())\n println(m.has(\"z\"))\n println(m.get(\"a\"))\n val e: Map<i64, i64> = Map.new()\n println(e.clone().len()) }", "2\n1\n2\n1\nfalse\nchanged\n0")
        self.ok("#strict\nfn dup(mp: &Map<str, i64>) -> Map<str, i64> { return mp.clone() }\nfn main() { var m: Map<str, i64> = Map.new()\n m.set(\"x\", 7)\n var c = dup(&m)\n c.set(\"x\", 8)\n println(m.get(\"x\"))\n println(c.get(\"x\")) }", "7\n8")
        self.ok("#nonstrict\nfn main() { var m: Map<str, str> = Map.new()\n m.set(\"x\", \"1\")\n var c = m.clone()\n c.set(\"x\", \"2\")\n println(m.get(\"x\"))\n println(c.get(\"x\")) }", "1\n2")
    def test_map_clone_errors(self):
        self.err("#strict\nstruct P { name: str }\nfn main() { val m: Map<str, P> = Map.new()\n val c = m.clone() }", "Map.clone needs a cloneable")
        self.err("#strict\nfn main() { val m: Map<str, i64> = Map.new()\n val c = m.clone(1) }", "Map.clone takes 0")
    def test_map_extend(self):
        # merges in place, duplicates overwrite, source moves in
        self.ok("#strict\nfn main() { var m: Map<str, i64> = Map.new()\n m.set(\"a\", 1)\n m.set(\"b\", 2)\n var n: Map<str, i64> = Map.new()\n n.set(\"b\", 20)\n n.set(\"c\", 30)\n m.extend(n)\n println(m.len())\n println(m.get(\"a\"))\n println(m.get(\"b\"))\n println(m.get(\"c\"))\n val e: Map<str, i64> = Map.new()\n m.extend(e)\n println(m.len())\n m.extend(m.clone())\n println(m.len())\n println(m.get(\"b\")) }", "3\n1\n20\n30\n3\n3\n20")
        # owned values transfer (clone() cannot); str dup drops old
        self.ok("#strict\nfn main() { var m: Map<str, Vec<str>> = Map.new()\n var v: Vec<str> = [\"x\"]\n m.set(\"k\", v)\n var n: Map<str, Vec<str>> = Map.new()\n var w: Vec<str> = [\"yy\", \"zzz\"]\n n.set(\"k\", w)\n var u: Vec<str> = [\"q\"]\n n.set(\"j\", u)\n m.extend(n)\n println(m.len())\n println(m.get(\"k\").len())\n println(m.get(\"k\").get(1))\n println(m.get(\"j\").get(0))\n var s: Map<str, str> = Map.new()\n s.set(\"a\", \"old-value\")\n var t: Map<str, str> = Map.new()\n t.set(\"a\", \"new\")\n s.extend(t)\n println(s.get(\"a\")) }", "2\n2\nzzz\nq\nnew")
        self.ok("#nonstrict\nfn main() { var m: Map<str, str> = Map.new()\n m.set(\"a\", \"1\")\n var n: Map<str, str> = Map.new()\n n.set(\"a\", \"2\")\n n.set(\"b\", \"3\")\n m.extend(n)\n println(m.len())\n println(m.get(\"a\"))\n println(m.get(\"b\")) }", "2\n2\n3")
    def test_map_extend_errors(self):
        self.err("#strict\nfn main() { val m: Map<str, i64> = Map.new()\n val n: Map<str, i64> = Map.new()\n m.extend(n) }", "cannot call extend() on val")
        self.err("#strict\nfn main() { var m: Map<str, i64> = Map.new()\n m.extend(m) }", "cannot extend 'm' with itself")
        self.err("#strict\nfn main() { var m: Map<str, i64> = Map.new()\n val n: Map<str, str> = Map.new()\n m.extend(n) }", "Map.extend argument 1 is Map<str,i64>")
        self.err("#strict\nfn main() { var m: Map<str, i64> = Map.new()\n val n: Map<str, i64> = Map.new()\n m.extend(n)\n println(n.len()) }", "use of moved value 'n'")
        self.err("#strict\nfn main() { var m: Map<str, i64> = Map.new()\n m.extend() }", "Map.extend takes 1")
    def test_map_retain(self):
        # in-place filter; tombstones keep probe chains intact,
        # removed keys can be re-inserted
        self.ok("#strict\nfn main() { var m: Map<str, i64> = Map.new()\n m.set(\"a\", 1)\n m.set(\"bb\", 2)\n m.set(\"ccc\", 3)\n m.retain(|_k, v| v % 2 == 1)\n println(m.len())\n println(m.get(\"a\"))\n println(m.has(\"bb\"))\n println(m.get(\"ccc\"))\n m.set(\"bb\", 20)\n println(m.get(\"bb\"))\n var e: Map<str, i64> = Map.new()\n e.retain(|_k, _v| true)\n println(e.len()) }", "2\n1\nfalse\n3\n20\n0")
        # owned values work (values()/clone() cannot); key lent &str
        self.ok("#strict\nfn main() { var n: Map<i64, Vec<str>> = Map.new()\n val v1: Vec<str> = [\"x\"]\n val v2: Vec<str> = [\"yy\", \"zzz\"]\n n.set(1, v1)\n n.set(2, v2)\n n.retain(|_k, v| v.len() > 1)\n println(n.len())\n println(n.get(2).get(1))\n var s: Map<str, str> = Map.new()\n s.set(\"a\", \"1\")\n s.set(\"bb\", \"22\")\n s.retain(|k, _v| k.len() > 1)\n println(s.get(\"bb\")) }", "1\nzzz\n22")
        self.ok("#nonstrict\nfn main() { var m: Map<str, str> = Map.new()\n m.set(\"a\", \"1\")\n m.set(\"bb\", \"22\")\n m.retain(|k, _v| k.len() > 1)\n println(m.len())\n println(m.get(\"bb\")) }", "1\n22")
    def test_map_retain_errors(self):
        self.err("#strict\nfn main() { val m: Map<str, i64> = Map.new()\n m.retain(|_k, _v| true) }", "cannot call retain() on val")
        self.err("#strict\nfn main() { var m: Map<str, i64> = Map.new()\n m.retain() }", "Map.retain takes 1")
        self.err("#strict\nfn main() { var m: Map<str, i64> = Map.new()\n m.retain(|_k, v| v) }", "closure returns bool, got i64")
        self.err("#strict\nfn main() { var m: Map<str, i64> = Map.new()\n m.retain(|_k| true) }", "closure takes 1 parameter(s), expected 2")
    def test_map_any_all_count(self):
        self.ok("#strict\nfn main() { var m: Map<str, i64> = Map.new()\n m.set(\"a\", 1)\n m.set(\"bb\", 2)\n m.set(\"ccc\", 3)\n println(m.any(|_k, v| v > 2))\n println(m.any(|k, _v| k.len() > 9))\n println(m.all(|_k, v| v > 0))\n println(m.all(|_k, v| v > 1))\n println(m.count(|_k, v| v % 2 == 1))\n println(m.len())\n val e: Map<str, i64> = Map.new()\n println(e.any(|_k, _v| true))\n println(e.all(|_k, _v| false))\n println(e.count(|_k, _v| true)) }", "true\nfalse\ntrue\nfalse\n2\n3\nfalse\ntrue\n0")
        # short-circuit: order is hash-slot, but a predicate that
        # decides on every entry must run exactly once
        r = run_src("#strict\nfn main() { var m: Map<i64, i64> = Map.new()\n for i in 0..50 { m.set(i, i) }\n println(m.any(|_k, _v| { println(1); return true }))\n println(m.all(|_k, _v| { println(2); return false }))\n println(m.count(|_k, v| v >= 0)) }")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.decode().strip(), "1\ntrue\n2\nfalse\n50")
        # owned values lent &V (values()/clone() cannot); val ok
        self.ok("#strict\nfn main() { var n: Map<i64, Vec<str>> = Map.new()\n val v1: Vec<str> = [\"x\"]\n val v2: Vec<str> = [\"yy\", \"zzz\"]\n n.set(1, v1)\n n.set(2, v2)\n println(n.count(|_k, v| v.len() > 1))\n println(n.any(|_k, v| v.len() > 5)) }", "1\nfalse")
        self.ok("#nonstrict\nfn main() { var m: Map<str, str> = Map.new()\n m.set(\"a\", \"1\")\n m.set(\"bb\", \"22\")\n println(m.count(|k, _v| k.len() > 1))\n println(m.all(|_k, v| v.len() > 0)) }", "1\ntrue")
    def test_map_any_all_count_errors(self):
        self.err("#strict\nfn main() { var m: Map<str, i64> = Map.new()\n println(m.any()) }", "Map.any takes 1")
        self.err("#strict\nfn main() { var m: Map<str, i64> = Map.new()\n println(m.all(|_k, v| v)) }", "closure returns bool, got i64")
        self.err("#strict\nfn main() { var m: Map<str, i64> = Map.new()\n println(m.count(|_k| true)) }", "closure takes 1 parameter(s), expected 2")
    def test_vec_map_for_each(self):
        # effect-only block closure per element/entry; val ok,
        # owned lent &T (values()/clone() cannot), empty no-op
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [3, 1, 2]\n xs.forEach(|x| { println(x) })\n val words: Vec<str> = [\"a\", \"bb\"]\n words.forEach(|w| { println(w.len()) })\n val e: Vec<i64> = Vec.new()\n e.forEach(|x| { println(x) })\n println(xs.len()) }", "3\n1\n2\n1\n2\n3")
        self.ok("#strict\nfn main() { var m: Map<str, Vec<str>> = Map.new()\n val v: Vec<str> = [\"x\", \"yy\"]\n m.set(\"k\", v)\n m.forEach(|k, val2| { println(k); println(val2.len()) })\n println(m.len()) }", "k\n2\n1")
        self.ok("#nonstrict\nfn main() { val xs: Vec<str> = [\"a\", \"bb\"]\n xs.forEach(|w| { println(w) })\n var m: Map<str, i64> = Map.new()\n m.set(\"a\", 1)\n m.forEach(|_k, v| { println(v) }) }", "a\nbb\n1")
        # regression: #nonstrict closure with &owned param ICE'd
        # (GC root slot used .data on a pointer)
        self.ok("#nonstrict\nfn main() { var xs: Vec<Vec<str>> = Vec.new()\n val v: Vec<str> = [\"x\"]\n xs.push(v)\n println(xs.any(|v| v.len() > 0))\n xs.forEach(|v| { println(v.len()) }) }", "true\n1")
    def test_vec_map_for_each_errors(self):
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1]\n xs.forEach(|x| x > 0) }", "must return void, got a discarded value")
        self.err("#strict\nfn main() { var m: Map<str, i64> = Map.new()\n m.forEach(|_k, v| v > 0) }", "must return void, got a discarded value")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1]\n xs.forEach() }", "Vec.forEach takes 1")
        self.err("#strict\nfn main() { var m: Map<str, i64> = Map.new()\n m.forEach(|k| { println(k) }) }", "closure takes 1 parameter(s), expected 2")
    def test_vec_swap_remove(self):
        # O(1) remove: last element fills the hole, order not kept
        self.ok("#strict\nfn main() { var xs: Vec<i64> = [10, 20, 30, 40]\n println(xs.swapRemove(1))\n println(xs.len())\n println(xs.get(0))\n println(xs.get(1))\n println(xs.get(2))\n println(xs.swapRemove(2))\n println(xs.swapRemove(0))\n println(xs.len())\n println(xs.get(0)) }", "20\n3\n10\n40\n30\n30\n10\n1\n40")
        # owned struct with str field moves out; hole gets last
        self.ok("#strict\nstruct P { name: str, hp: i64 }\nfn main() { var xs: Vec<P> = Vec.new()\n xs.push(P { name: \"a\", hp: 1 })\n xs.push(P { name: \"b\", hp: 2 })\n xs.push(P { name: \"c\", hp: 3 })\n val gone = xs.swapRemove(0)\n println(gone.name)\n println(xs.get(0).name)\n println(xs.get(1).name) }", "a\nc\nb")
        # str strict + nonstrict; singleton drains to empty
        self.ok("#strict\nfn main() { var xs: Vec<str> = [\"x\", \"y\"]\n println(xs.swapRemove(0))\n println(xs.get(0))\n println(xs.swapRemove(0))\n println(xs.isEmpty()) }", "x\ny\ny\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<str> = Vec.new()\n for i in 0..50 { xs.push(\"item-{i}\") }\n println(xs.swapRemove(0))\n println(xs.get(0))\n println(xs.len()) }", "item-0\nitem-49\n49")
    def test_vec_swap_remove_errors(self):
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.swapRemove(0)) }", "val")
        self.err("#strict\nfn main() { var xs: Vec<i64> = [1, 2]\n println(xs.swapRemove()) }", "Vec.swapRemove takes 1")
        self.err("#strict\nfn main() { var xs: Vec<i64> = [1, 2]\n println(xs.swapRemove(\"a\")) }", "argument 1 is i64, got str")
    def test_vec_sort_by(self):
        # stable key sort, any element type; descending via -key
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var xs: Vec<P> = Vec.new()\n xs.push(P { name: \"b\", score: 2 })\n xs.push(P { name: \"a\", score: 1 })\n xs.push(P { name: \"c\", score: 2 })\n xs.sortBy(|p| p.score)\n println(xs.get(0).name)\n println(xs.get(1).name)\n println(xs.get(2).name)\n xs.sortBy(|p| -p.score)\n println(xs.get(0).name)\n println(xs.get(2).name) }", "a\nb\nc\nb\na")
        # scalar vec by computed key; f64/bool keys; empty/singleton
        self.ok("#strict\nfn main() { var xs: Vec<i64> = [5, -1, 3, -4]\n xs.sortBy(|x| x * x)\n println(xs.get(0))\n println(xs.get(3))\n var ws: Vec<str> = [\"ccc\", \"a\", \"bb\"]\n ws.sortBy(|w| w.len())\n println(ws.get(0))\n println(ws.get(2))\n var e: Vec<i64> = Vec.new()\n e.sortBy(|x| x)\n println(e.isEmpty())\n var one: Vec<i64> = [7]\n one.sortBy(|x| -x)\n println(one.get(0)) }", "-1\n5\na\nccc\ntrue\n7")
        # key computed once per element (capture-free counter via fold check: sort 100 owned)
        self.ok("#nonstrict\nfn main() { var xs: Vec<str> = Vec.new()\n for i in 0..100 { xs.push(\"item-{99 - i}\") }\n xs.sortBy(|w| w.len())\n println(xs.len())\n println(xs.get(0).len())\n println(xs.get(99).len()) }", "100\n6\n7")
    def test_vec_sort_by_errors(self):
        self.err("#strict\nfn main() { val xs: Vec<i64> = [2, 1]\n xs.sortBy(|x| x) }", "val")
        self.err("#strict\nstruct P { x: i64 }\nfn main() { var xs: Vec<P> = Vec.new()\n xs.sortBy(|p| p) }", "sortBy key must be i64/f64/bool/str, got &P")
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var xs: Vec<P> = Vec.new()\n xs.push(P { name: \"bob\", score: 1 })\n xs.push(P { name: \"amy\", score: 9 })\n xs.sortBy(|p| &p.name)\n println(xs.get(0).name)\n println(xs.get(1).name) }", "amy\nbob")
        self.err("#strict\nfn main() { var xs: Vec<i64> = [2, 1]\n xs.sortBy() }", "Vec.sortBy takes 1")
    def test_vec_min_max_by(self):
        # extremum by key in one pass; first wins ties, empty None,
        # val receiver ok (read-only)
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [5, -1, 3, -4]\n println(xs.minBy(|x| x * x).unwrapOr(-99))\n println(xs.maxBy(|x| x * x).unwrapOr(-99))\n println(xs.minBy(|x| x).unwrapOr(-99))\n println(xs.maxBy(|x| x).unwrapOr(-99))\n val e: Vec<i64> = Vec.new()\n println(e.minBy(|x| x).isNone())\n println(e.maxBy(|x| x).isNone())\n val one: Vec<i64> = [7]\n println(one.maxBy(|x| -x).unwrapOr(-99)) }", "-1\n5\n-4\n5\ntrue\ntrue\n7")
        # str elements deep-copied out (outlives clear); str key
        self.ok("#strict\nfn main() { var ws: Vec<str> = [\"ccc\", \"a\", \"bb\"]\n val lo = ws.minBy(|w| w.len())\n val hi = ws.maxBy(|w| w)\n ws.clear()\n println(lo.unwrapOr(\"none\"))\n println(hi.unwrapOr(\"none\")) }", "a\nccc")
        self.ok("#nonstrict\nfn main() { var xs: Vec<str> = Vec.new()\n for i in 0..100 { xs.push(\"item-{i}\") }\n println(xs.maxBy(|w| w.len()).unwrapOr(\"none\"))\n println(xs.minBy(|w| w).unwrapOr(\"none\")) }", "item-10\nitem-0")
    def test_vec_min_max_by_errors(self):
        self.err("#strict\nstruct P { x: i64 }\nfn main() { var xs: Vec<P> = Vec.new()\n println(xs.minBy(|p| p.x).isSome()) }", "Vec.minBy needs a copy or str")
        self.err("#strict\nfn main() { var xs: Vec<i64> = [2, 1]\n println(xs.maxBy(|x| [x]).isSome()) }", "maxBy key must be i64/f64/bool/str")
        self.err("#strict\nfn main() { var xs: Vec<i64> = [2, 1]\n println(xs.minBy().isSome()) }", "Vec.minBy takes 1")
    def test_vec_sum_by(self):
        # sum a numeric key in one pass; empty 0/0.0, val ok,
        # any element type (owned lent &T, unlike minBy)
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [5, -1, 3]\n println(xs.sumBy(|x| x * x))\n println(xs.sumBy(|x| x))\n val e: Vec<i64> = Vec.new()\n println(e.sumBy(|x| x))\n val one: Vec<i64> = [7]\n println(one.sumBy(|x| -x)) }", "35\n7\n0\n-7")
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"amy\", score: 9 })\n ps.push(P { name: \"bob\", score: 1 })\n println(ps.sumBy(|p| p.score))\n println(ps.len())\n val ws: Vec<str> = [\"a\", \"bb\", \"ccc\"]\n println(ws.sumBy(|w| w.len())) }", "10\n2\n6")
        self.ok("#strict\nfn main() { val fs: Vec<f64> = [1.5, 2.25]\n println(fs.sumBy(|x| x * 2.0))\n val fe: Vec<f64> = Vec.new()\n println(fe.sumBy(|x| x)) }", "7.5\n0.0")
        self.ok("#nonstrict\nfn main() { var xs: Vec<str> = Vec.new()\n for i in 0..100 { xs.push(\"item-{i}\") }\n println(xs.sumBy(|w| w.len())) }", "690")
    def test_vec_sum_by_errors(self):
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.sumBy(|x| x > 1)) }", "Vec.sumBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.sumBy(|w| w)) }", "Vec.sumBy key must be i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.sumBy()) }", "Vec.sumBy takes 1")
    def test_vec_product_by(self):
        # multiply a numeric key in one pass; empty 1/1.0, val ok,
        # any element type (owned lent &T, unlike minBy), i64 wraps
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [2, -3, 4]\n println(xs.productBy(|x| x + 1))\n println(xs.productBy(|x| x))\n val e: Vec<i64> = Vec.new()\n println(e.productBy(|x| x))\n val one: Vec<i64> = [7]\n println(one.productBy(|x| -x))\n val big: Vec<i64> = [4611686018427387904, 4]\n println(big.productBy(|x| x)) }", "-30\n-24\n1\n-7\n0")
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"amy\", score: 9 })\n ps.push(P { name: \"bob\", score: 3 })\n println(ps.productBy(|p| p.score))\n println(ps.len())\n val ws: Vec<str> = [\"a\", \"bb\", \"ccc\"]\n println(ws.productBy(|w| w.len())) }", "27\n2\n6")
        self.ok("#strict\nfn main() { val fs: Vec<f64> = [1.5, 2.0]\n println(fs.productBy(|x| x * 2.0))\n val fe: Vec<f64> = Vec.new()\n println(fe.productBy(|x| x)) }", "12.0\n1.0")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..6 { xs.push(i) }\n println(xs.productBy(|x| x)) }", "120")
    def test_vec_product_by_errors(self):
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.productBy(|x| x > 1)) }", "Vec.productBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.productBy(|w| w)) }", "Vec.productBy key must be i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.productBy()) }", "Vec.productBy takes 1")
    def test_vec_avg(self):
        # mean as Option<f64>: empty None (not 0.0), val ok,
        # incremental so huge f64s do not overflow via the sum
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [1, 2, 3, 4]\n println(xs.avg().unwrapOr(-1.0))\n val one: Vec<i64> = [7]\n println(one.avg().unwrapOr(-1.0))\n val e: Vec<i64> = Vec.new()\n println(e.avg().isNone())\n val fs: Vec<f64> = [1.5, 2.5]\n println(fs.avg().unwrapOr(-1.0)) }", "2.5\n7.0\ntrue\n2.0")
        self.ok("#strict\nfn main() { val fs: Vec<f64> = [1e308, 1e308]\n println(fs.avg().unwrapOr(-1.0))\n val neg: Vec<i64> = [-5, 5]\n println(neg.avg().unwrapOr(9.0)) }", "1e+308\n0.0")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.avg().unwrapOr(-1.0)) }", "50.5")
    def test_vec_avg_by(self):
        # mean of a numeric key; any element type (owned lent &T)
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [1, 2, 4]\n println(xs.avgBy(|x| x * x).unwrapOr(-1.0))\n val e: Vec<i64> = Vec.new()\n println(e.avgBy(|x| x).isNone()) }", "7.0\ntrue")
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"amy\", score: 9 })\n ps.push(P { name: \"bob\", score: 3 })\n println(ps.avgBy(|p| p.score).unwrapOr(-1.0))\n println(ps.len())\n val ws: Vec<str> = [\"a\", \"bbb\"]\n println(ws.avgBy(|w| w.len()).unwrapOr(-1.0)) }", "6.0\n2\n2.0")
        self.ok("#nonstrict\nfn main() { var xs: Vec<str> = Vec.new()\n for i in 0..100 { xs.push(\"item-{i}\") }\n println(xs.avgBy(|w| w.len()).unwrapOr(-1.0)) }", "6.9")
    def test_vec_avg_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.avg().isSome()) }", "Vec.avg needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.avgBy(|x| x > 1).isSome()) }", "Vec.avgBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.avg(1).isSome()) }", "Vec.avg takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.avgBy().isSome()) }", "Vec.avgBy takes 1")
    def test_vec_variance_stddev(self):
        # population variance/stddev as Option<f64>: empty None,
        # singleton 0.0, val receiver ok
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [2, 4, 4, 4, 5, 5, 7, 9]\n println(xs.variance().unwrapOr(-1.0))\n println(xs.stddev().unwrapOr(-1.0))\n val one: Vec<i64> = [7]\n println(one.variance().unwrapOr(-1.0))\n println(one.stddev().unwrapOr(-1.0))\n val e: Vec<i64> = Vec.new()\n println(e.variance().isNone())\n println(e.stddev().isNone()) }", "4.0\n2.0\n0.0\n0.0\ntrue\ntrue")
        # Welford: huge offset, tiny spread (E[x^2]-mean^2 cancels)
        self.ok("#strict\nfn main() { val xs: Vec<f64> = [1000000001.0, 1000000002.0, 1000000003.0]\n println(xs.variance().unwrapOr(-1.0)) }", "0.6666666667")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.variance().unwrapOr(-1.0)) }", "833.25")
    def test_vec_variance_stddev_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"amy\", score: 2 })\n ps.push(P { name: \"bob\", score: 4 })\n println(ps.varianceBy(|p| p.score).unwrapOr(-1.0))\n println(ps.stddevBy(|p| p.score).unwrapOr(-1.0))\n println(ps.len())\n val ws: Vec<str> = [\"a\", \"bbb\"]\n println(ws.stddevBy(|w| w.len()).unwrapOr(-1.0))\n val e: Vec<i64> = Vec.new()\n println(e.varianceBy(|x| x).isNone()) }", "1.0\n1.0\n2\n1.0\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<str> = Vec.new()\n for i in 0..100 { xs.push(\"item-{i}\") }\n println(xs.varianceBy(|w| w.len()).unwrapOr(-1.0)) }", "0.09")
    def test_vec_variance_stddev_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.variance().isSome()) }", "Vec.variance needs i64/f64")
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.stddev().isSome()) }", "Vec.stddev needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.varianceBy(|x| x > 1).isSome()) }", "Vec.varianceBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.stddevBy(|x| \"s\").isSome()) }", "Vec.stddevBy key must be i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.variance(1).isSome()) }", "Vec.variance takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.stddevBy().isSome()) }", "Vec.stddevBy takes 1")
    def test_vec_sample_variance_stddev(self):
        # sample pair divides by n-1 (Bessel): classic data pop
        # var 4.0 -> sample 32/7; fewer than two elements is None
        # (unlike population singleton 0.0), val receiver ok
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [2, 4, 4, 4, 5, 5, 7, 9]\n println(xs.sampleVariance().unwrapOr(-1.0))\n println(xs.sampleStddev().unwrapOr(-1.0))\n val one: Vec<i64> = [7]\n println(one.sampleVariance().isNone())\n println(one.sampleStddev().isNone())\n val e: Vec<i64> = Vec.new()\n println(e.sampleVariance().isNone())\n val two: Vec<i64> = [0, 2]\n println(two.sampleVariance().unwrapOr(-1.0)) }", "4.571428571\n2.138089935\ntrue\ntrue\ntrue\n2.0")
        # Welford stability carries over: huge offset, tiny spread
        self.ok("#strict\nfn main() { val xs: Vec<f64> = [1000000001.0, 1000000002.0, 1000000003.0]\n println(xs.sampleVariance().unwrapOr(-1.0)) }", "1.0")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.sampleVariance().unwrapOr(-1.0))\n println(xs.sampleStddev().unwrapOr(-1.0)) }", "841.6666667\n29.01149198")
    def test_vec_sample_variance_stddev_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"amy\", score: 2 })\n ps.push(P { name: \"bob\", score: 4 })\n println(ps.sampleVarianceBy(|p| p.score).unwrapOr(-1.0))\n println(ps.sampleStddevBy(|p| p.score).unwrapOr(-1.0))\n println(ps.len())\n val ws: Vec<str> = [\"a\", \"bbb\"]\n println(ws.sampleStddevBy(|w| w.len()).unwrapOr(-1.0))\n val one: Vec<i64> = [7]\n println(one.sampleVarianceBy(|x| x).isNone()) }", "2.0\n1.414213562\n2\n1.414213562\ntrue")
    def test_vec_sample_variance_stddev_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.sampleVariance().isSome()) }", "Vec.sampleVariance needs i64/f64")
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.sampleStddev().isSome()) }", "Vec.sampleStddev needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.sampleVarianceBy(|x| x > 1).isSome()) }", "Vec.sampleVarianceBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.sampleStddevBy().isSome()) }", "Vec.sampleStddevBy takes 1")
    def test_vec_skewness(self):
        # population skewness m3/m2^1.5: classic data 0.65625,
        # negated data flips the sign, symmetric/singleton/
        # constant 0.0, empty None, val receiver ok
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [2, 4, 4, 4, 5, 5, 7, 9]\n println(xs.skewness().unwrapOr(-99.0))\n val neg: Vec<i64> = [-2, -4, -4, -4, -5, -5, -7, -9]\n println(neg.skewness().unwrapOr(-99.0))\n val sym: Vec<i64> = [1, 2, 3, 4, 5]\n println(sym.skewness().unwrapOr(-99.0))\n val one: Vec<i64> = [7]\n println(one.skewness().unwrapOr(-99.0))\n val flat: Vec<i64> = [3, 3, 3]\n println(flat.skewness().unwrapOr(-99.0))\n val e: Vec<i64> = Vec.new()\n println(e.skewness().isNone()) }", "0.65625\n-0.65625\n0.0\n0.0\n0.0\ntrue")
        # Pebay moments: huge offset keeps the classic value
        self.ok("#strict\nfn main() { val xs: Vec<f64> = [1000000002.0, 1000000004.0, 1000000004.0, 1000000004.0, 1000000005.0, 1000000005.0, 1000000007.0, 1000000009.0]\n println(xs.skewness().unwrapOr(-99.0)) }", "0.6562499868")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.skewness().unwrapOr(-99.0)) }", "0.0")
    def test_vec_skewness_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"amy\", score: 2 })\n ps.push(P { name: \"bob\", score: 4 })\n ps.push(P { name: \"cy\", score: 4 })\n ps.push(P { name: \"di\", score: 4 })\n ps.push(P { name: \"ed\", score: 5 })\n ps.push(P { name: \"fy\", score: 5 })\n ps.push(P { name: \"gy\", score: 7 })\n ps.push(P { name: \"hy\", score: 9 })\n println(ps.skewnessBy(|p| p.score).unwrapOr(-99.0))\n println(ps.len())\n val ws: Vec<str> = [\"a\", \"bbb\", \"cc\"]\n println(ws.skewnessBy(|w| w.len()).unwrapOr(-99.0))\n val e: Vec<i64> = Vec.new()\n println(e.skewnessBy(|x| x).isNone()) }", "0.65625\n8\n0.0\ntrue")
    def test_vec_skewness_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.skewness().isSome()) }", "Vec.skewness needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.skewnessBy(|x| x > 1).isSome()) }", "Vec.skewnessBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.skewness(1).isSome()) }", "Vec.skewness takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.skewnessBy().isSome()) }", "Vec.skewnessBy takes 1")
    def test_vec_kurtosis(self):
        # excess kurtosis m4/m2^2-3: classic data -0.21875,
        # uniform-ish [1..5] -1.3 (light tails), singleton/
        # constant 0.0, empty None, val receiver ok
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [2, 4, 4, 4, 5, 5, 7, 9]\n println(xs.kurtosis().unwrapOr(-99.0))\n val sym: Vec<i64> = [1, 2, 3, 4, 5]\n println(sym.kurtosis().unwrapOr(-99.0))\n val one: Vec<i64> = [7]\n println(one.kurtosis().unwrapOr(-99.0))\n val flat: Vec<i64> = [3, 3, 3]\n println(flat.kurtosis().unwrapOr(-99.0))\n val e: Vec<i64> = Vec.new()\n println(e.kurtosis().isNone()) }", "-0.21875\n-1.3\n0.0\n0.0\ntrue")
        # Pebay moments: huge offset keeps the classic value
        self.ok("#strict\nfn main() { val xs: Vec<f64> = [1000000002.0, 1000000004.0, 1000000004.0, 1000000004.0, 1000000005.0, 1000000005.0, 1000000007.0, 1000000009.0]\n println(xs.kurtosis().unwrapOr(-99.0)) }", "-0.2187500255")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.kurtosis().unwrapOr(-99.0)) }", "-1.200240024")
    def test_vec_kurtosis_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"amy\", score: 2 })\n ps.push(P { name: \"bob\", score: 4 })\n ps.push(P { name: \"cy\", score: 4 })\n ps.push(P { name: \"di\", score: 4 })\n ps.push(P { name: \"ed\", score: 5 })\n ps.push(P { name: \"fy\", score: 5 })\n ps.push(P { name: \"gy\", score: 7 })\n ps.push(P { name: \"hy\", score: 9 })\n println(ps.kurtosisBy(|p| p.score).unwrapOr(-99.0))\n println(ps.len())\n val ws: Vec<str> = [\"a\", \"bbb\", \"cc\"]\n println(ws.kurtosisBy(|w| w.len()).unwrapOr(-99.0))\n val e: Vec<i64> = Vec.new()\n println(e.kurtosisBy(|x| x).isNone()) }", "-0.21875\n8\n-1.5\ntrue")
    def test_vec_kurtosis_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.kurtosis().isSome()) }", "Vec.kurtosis needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.kurtosisBy(|x| x > 1).isSome()) }", "Vec.kurtosisBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.kurtosis(1).isSome()) }", "Vec.kurtosis takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.kurtosisBy().isSome()) }", "Vec.kurtosisBy takes 1")

    def test_vec_geometric_harmonic_mean(self):
        # geometric exp(mean(log x)) / harmonic n/sum(1/x) as
        # Option<f64>: empty None, zero 0.0, negative geometric
        # NaN, huge values do not overflow the product
        self.ok("#strict\nfn main() { val xs: Vec<f64> = [1.0, 2.0, 4.0, 8.0]\n println(xs.geometricMean().unwrapOr(-99.0))\n println(xs.harmonicMean().unwrapOr(-99.0))\n val ys: Vec<i64> = [2, 8]\n println(ys.geometricMean().unwrapOr(-99.0))\n println(ys.harmonicMean().unwrapOr(-99.0))\n val one: Vec<i64> = [9]\n println(one.geometricMean().unwrapOr(-99.0))\n println(one.harmonicMean().unwrapOr(-99.0))\n val e: Vec<i64> = Vec.new()\n println(e.geometricMean().isNone())\n println(e.harmonicMean().isNone()) }", "2.828427125\n2.133333333\n4.0\n3.2\n9.0\n9.0\ntrue\ntrue")
        self.ok("#strict\nfn main() { val big: Vec<f64> = [1e308, 1e308]\n println(big.geometricMean().unwrapOr(-99.0))\n println(big.harmonicMean().unwrapOr(-99.0))\n val small: Vec<f64> = [1e-308, 1e-308]\n println(small.geometricMean().unwrapOr(-99.0))\n val z: Vec<f64> = [0.0, 5.0]\n println(z.geometricMean().unwrapOr(-99.0))\n println(z.harmonicMean().unwrapOr(-99.0))\n val neg: Vec<f64> = [-2.0, 8.0]\n println(neg.geometricMean().unwrapOr(-99.0)) }", "1e+308\n1e+308\n1e-308\n0.0\n0.0\n-nan")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.geometricMean().unwrapOr(-99.0))\n println(xs.harmonicMean().unwrapOr(-99.0)) }", "37.99268934\n19.2775636")
    def test_vec_geometric_harmonic_mean_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"amy\", score: 2 })\n ps.push(P { name: \"bob\", score: 8 })\n println(ps.geometricMeanBy(|p| p.score).unwrapOr(-99.0))\n println(ps.harmonicMeanBy(|p| p.score).unwrapOr(-99.0))\n println(ps.len())\n val ws: Vec<str> = [\"a\", \"bbb\"]\n println(ws.geometricMeanBy(|w| w.len()).unwrapOr(-99.0))\n val e: Vec<i64> = Vec.new()\n println(e.harmonicMeanBy(|x| x).isNone()) }", "4.0\n3.2\n2\n1.732050808\ntrue")
    def test_vec_geometric_harmonic_mean_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.geometricMean().isSome()) }", "Vec.geometricMean needs i64/f64")
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.harmonicMean().isSome()) }", "Vec.harmonicMean needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.geometricMeanBy(|x| x > 1).isSome()) }", "Vec.geometricMeanBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.harmonicMeanBy().isSome()) }", "Vec.harmonicMeanBy takes 1")
    def test_vec_rms(self):
        # rms sqrt(mean(x^2)) as Option<f64>: empty None,
        # singleton |x|, scaled by running max |x| so huge
        # values do not overflow and tiny do not underflow
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [3, 4]\n println(xs.rms().unwrapOr(-99.0))\n val neg: Vec<i64> = [-5]\n println(neg.rms().unwrapOr(-99.0))\n val z: Vec<f64> = [0.0, 0.0]\n println(z.rms().unwrapOr(-99.0))\n val e: Vec<i64> = Vec.new()\n println(e.rms().isNone()) }", "3.535533906\n5.0\n0.0\ntrue")
        self.ok("#strict\nfn main() { val big: Vec<f64> = [1e308, 1e308]\n println(big.rms().unwrapOr(-99.0))\n val small: Vec<f64> = [1e-308, 1e-308]\n println(small.rms().unwrapOr(-99.0))\n val grow: Vec<f64> = [1.0, 1e308]\n println(grow.rms().unwrapOr(-99.0)) }", "1e+308\n1e-308\n7.071067812e+307")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.rms().unwrapOr(-99.0)) }", "58.16786054")
    def test_vec_rms_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"amy\", score: 3 })\n ps.push(P { name: \"bob\", score: 4 })\n println(ps.rmsBy(|p| p.score).unwrapOr(-99.0))\n println(ps.len())\n val ws: Vec<str> = [\"a\", \"bbb\"]\n println(ws.rmsBy(|w| w.len()).unwrapOr(-99.0))\n val e: Vec<i64> = Vec.new()\n println(e.rmsBy(|x| x).isNone()) }", "3.535533906\n2\n2.236067977\ntrue")
    def test_vec_rms_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.rms().isSome()) }", "Vec.rms needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.rmsBy(|x| x > 1).isSome()) }", "Vec.rmsBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.rms(1).isSome()) }", "Vec.rms takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.rmsBy().isSome()) }", "Vec.rmsBy takes 1")
    def test_vec_median(self):
        # median as Option<f64>: empty None, receiver untouched,
        # even count averages middles overflow-safe, NaN poisons
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [5, 1, 3]\n println(xs.median().unwrapOr(-1.0))\n println(xs.get(0))\n val ys: Vec<i64> = [4, 1, 3, 2]\n println(ys.median().unwrapOr(-1.0))\n val big: Vec<f64> = [1e308, 1e308]\n println(big.median().unwrapOr(-1.0))\n val e: Vec<i64> = Vec.new()\n println(e.median().isNone()) }", "3.0\n5\n2.5\n1e+308\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.median().unwrapOr(-1.0)) }", "50.5")
    def test_vec_median_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"amy\", score: 10 })\n ps.push(P { name: \"bob\", score: 2 })\n println(ps.medianBy(|p| p.score).unwrapOr(-1.0))\n println(ps.len())\n val ws: Vec<str> = [\"a\", \"bbb\", \"cc\"]\n println(ws.medianBy(|w| w.len()).unwrapOr(-1.0))\n val e: Vec<i64> = Vec.new()\n println(e.medianBy(|x| x).isNone()) }", "6.0\n2\n2.0\ntrue")
    def test_vec_median_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.median().isSome()) }", "Vec.median needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.medianBy(|x| x > 1).isSome()) }", "Vec.medianBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.median(1).isSome()) }", "Vec.median takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.medianBy().isSome()) }", "Vec.medianBy takes 1")
    def test_vec_quantile(self):
        # linear interpolation at q*(len-1); median is q=0.5;
        # empty or q outside 0..=1 is None (never clamped)
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [4, 1, 3, 2]\n println(xs.quantile(0.0).unwrapOr(-1.0))\n println(xs.quantile(0.25).unwrapOr(-1.0))\n println(xs.quantile(0.5).unwrapOr(-1.0))\n println(xs.quantile(1.0).unwrapOr(-1.0))\n println(xs.get(0))\n println(xs.quantile(1.5).isNone())\n println(xs.quantile(-0.1).isNone())\n val e: Vec<i64> = Vec.new()\n println(e.quantile(0.5).isNone())\n val one: Vec<f64> = [7.5]\n println(one.quantile(0.9).unwrapOr(-1.0)) }", "1.0\n1.75\n2.5\n4.0\n4\ntrue\ntrue\ntrue\n7.5")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.quantile(0.9).unwrapOr(-1.0)) }", "90.1")
    def test_vec_quantile_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"amy\", score: 10 })\n ps.push(P { name: \"bob\", score: 2 })\n println(ps.quantileBy(0.5, |p| p.score).unwrapOr(-1.0))\n println(ps.len())\n val ws: Vec<str> = [\"a\", \"bbb\", \"cc\", \"dddd\"]\n println(ws.quantileBy(0.75, |w| w.len()).unwrapOr(-1.0)) }", "6.0\n2\n3.25")
        # out-of-range q: None and the closure never runs
        src = "#strict\nfn main() {\n val ws: Vec<str> = [\"a\", \"bb\"]\n println(ws.quantileBy(2.0, |w| { println(\"ran\"); return w.len() }).isNone())\n}"
        self.ok(src, "true")
    def test_vec_quantile_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.quantile(0.5).isSome()) }", "Vec.quantile needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.quantile(\"hi\").isSome()) }", "Vec.quantile argument 1 is f64, got str")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.quantile().isSome()) }", "Vec.quantile takes 1")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.quantileBy(0.5, |x| x > 1).isSome()) }", "Vec.quantileBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.quantileBy(|x| x).isSome()) }", "Vec.quantileBy takes 2")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.quantileBy(\"hi\", |x| x).isSome()) }", "Vec.quantileBy argument 1 is f64, got str")
    def test_vec_iqr(self):
        # iqr = quantile(0.75) - quantile(0.25) over the sorted
        # scratch copy; empty None, singleton 0.0, receiver
        # untouched, NaN poisons
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [4, 1, 3, 2]\n println(xs.iqr().unwrapOr(-1.0))\n println(xs.get(0))\n val one: Vec<f64> = [7.5]\n println(one.iqr().unwrapOr(-1.0))\n val e: Vec<i64> = Vec.new()\n println(e.iqr().isNone()) }", "1.5\n4\n0.0\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.iqr().unwrapOr(-1.0)) }", "49.5")
    def test_vec_iqr_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"amy\", score: 10 })\n ps.push(P { name: \"bob\", score: 2 })\n ps.push(P { name: \"cy\", score: 4 })\n ps.push(P { name: \"di\", score: 8 })\n println(ps.iqrBy(|p| p.score).unwrapOr(-1.0))\n println(ps.len())\n val ws: Vec<str> = [\"a\", \"bbb\", \"cc\", \"dddd\"]\n println(ws.iqrBy(|w| w.len()).unwrapOr(-1.0))\n val e: Vec<i64> = Vec.new()\n println(e.iqrBy(|x| x).isNone()) }", "5.0\n4\n1.5\ntrue")
    def test_vec_iqr_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.iqr().isSome()) }", "Vec.iqr needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.iqrBy(|x| x > 1).isSome()) }", "Vec.iqrBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.iqr(1).isSome()) }", "Vec.iqr takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.iqrBy().isSome()) }", "Vec.iqrBy takes 1")
    def test_vec_mode(self):
        # mode = most frequent element over the sorted scratch
        # copy; ties keep the smallest, empty None, receiver
        # untouched, NaN poisons
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [3, 1, 3, 2, 3, 1]\n println(xs.mode().unwrapOr(-1.0))\n println(xs.get(0))\n val tie: Vec<i64> = [2, 2, 1, 1]\n println(tie.mode().unwrapOr(-1.0))\n val tail: Vec<f64> = [1.5, 2.5, 2.5]\n println(tail.mode().unwrapOr(-1.0))\n val one: Vec<i64> = [7]\n println(one.mode().unwrapOr(-1.0))\n val e: Vec<i64> = Vec.new()\n println(e.mode().isNone()) }", "3.0\n3\n1.0\n2.5\n7.0\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 0..100 { xs.push(i % 7) }\n println(xs.mode().unwrapOr(-1.0)) }", "0.0")
    def test_vec_mode_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"amy\", score: 10 })\n ps.push(P { name: \"bob\", score: 2 })\n ps.push(P { name: \"cy\", score: 10 })\n println(ps.modeBy(|p| p.score).unwrapOr(-1.0))\n println(ps.len())\n val ws: Vec<str> = [\"a\", \"bbb\", \"cc\", \"dd\"]\n println(ws.modeBy(|w| w.len()).unwrapOr(-1.0))\n val e: Vec<i64> = Vec.new()\n println(e.modeBy(|x| x).isNone()) }", "10.0\n3\n2.0\ntrue")
    def test_vec_mode_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.mode().isSome()) }", "Vec.mode needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.modeBy(|x| x > 1).isSome()) }", "Vec.modeBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.mode(1).isSome()) }", "Vec.mode takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.modeBy().isSome()) }", "Vec.modeBy takes 1")
    def test_vec_mad(self):
        # mad = median absolute deviation from the median;
        # empty None, singleton 0.0, receiver untouched
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [2, 4, 4, 4, 5, 5, 7, 9]\n println(xs.mad().unwrapOr(-1.0))\n println(xs.get(0))\n val odd: Vec<i64> = [1, 1, 2, 2, 4, 6, 9]\n println(odd.mad().unwrapOr(-1.0))\n val ev: Vec<f64> = [1.0, 2.0, 3.0, 10.0]\n println(ev.mad().unwrapOr(-1.0))\n val one: Vec<i64> = [7]\n println(one.mad().unwrapOr(-1.0))\n val e: Vec<i64> = Vec.new()\n println(e.mad().isNone()) }", "0.5\n2\n1.0\n1.0\n0.0\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.mad().unwrapOr(-1.0)) }", "25.0")
    def test_vec_mad_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"amy\", score: 10 })\n ps.push(P { name: \"bob\", score: 2 })\n ps.push(P { name: \"cy\", score: 10 })\n println(ps.madBy(|p| p.score).unwrapOr(-1.0))\n println(ps.len())\n val ws: Vec<str> = [\"a\", \"bbb\", \"cc\", \"dd\"]\n println(ws.madBy(|w| w.len()).unwrapOr(-1.0))\n val e: Vec<i64> = Vec.new()\n println(e.madBy(|x| x).isNone()) }", "0.0\n3\n0.5\ntrue")
    def test_vec_mad_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.mad().isSome()) }", "Vec.mad needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.madBy(|x| x > 1).isSome()) }", "Vec.madBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.mad(1).isSome()) }", "Vec.mad takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.madBy().isSome()) }", "Vec.madBy takes 1")
    def test_vec_trimmed_mean(self):
        # trimmedMean(p): drop floor(p*len) from each tail of the
        # sorted scratch copy, incremental mean of the rest;
        # empty or p outside 0..0.5 is None, never clamped
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [100, 1, 2, 3, 4]\n println(xs.trimmedMean(0.2).unwrapOr(-1.0))\n println(xs.trimmedMean(0.0).unwrapOr(-1.0))\n println(xs.get(0))\n println(xs.trimmedMean(0.5).isNone())\n println(xs.trimmedMean(-0.1).isNone())\n val big: Vec<f64> = [1e308, 1e308]\n println(big.trimmedMean(0.0).unwrapOr(-1.0))\n val e: Vec<i64> = Vec.new()\n println(e.trimmedMean(0.1).isNone()) }", "3.0\n22.0\n100\ntrue\ntrue\n1e+308\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.trimmedMean(0.1).unwrapOr(-1.0)) }", "50.5")
    def test_vec_trimmed_mean_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 10 })\n ps.push(P { name: \"bb\", score: 2 })\n ps.push(P { name: \"ccc\", score: 10 })\n ps.push(P { name: \"dddd\", score: 100 })\n ps.push(P { name: \"eeeee\", score: 1 })\n println(ps.trimmedMeanBy(0.2, |p| p.score).unwrapOr(-1.0))\n println(ps.len())\n val ws: Vec<str> = [\"a\", \"bbb\", \"cc\", \"dddd\", \"ee\"]\n println(ws.trimmedMeanBy(0.2, |w| w.len()).unwrapOr(-1.0))\n val e: Vec<i64> = Vec.new()\n println(e.trimmedMeanBy(0.1, |x| x).isNone()) }", "7.333333333\n5\n2.333333333\ntrue")
        # out-of-range p: None and the closure never runs
        src = "#strict\nfn main() {\n val ws: Vec<str> = [\"a\", \"bb\"]\n println(ws.trimmedMeanBy(0.5, |w| { println(\"ran\"); return w.len() }).isNone())\n}"
        self.ok(src, "true")
    def test_vec_trimmed_mean_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.trimmedMean(0.1).isSome()) }", "Vec.trimmedMean needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.trimmedMeanBy(0.1, |x| x > 1).isSome()) }", "Vec.trimmedMeanBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.trimmedMean().isSome()) }", "Vec.trimmedMean takes 1")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.trimmedMeanBy(|x| x).isSome()) }", "Vec.trimmedMeanBy takes 2")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.trimmedMean(\"x\").isSome()) }", "")
    def test_vec_winsorized_mean(self):
        # winsorizedMean(p): clamp floor(p*len) values at each tail
        # of the sorted scratch copy to the nearest kept value
        # (not dropped like trimmedMean), incremental mean over
        # all len; empty or p outside 0..0.5 is None, never clamped
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [0, 0, 0, 10, 11, 12, 100]\n println(xs.winsorizedMean(0.2).unwrapOr(-1.0))\n println(xs.winsorizedMean(0.0).unwrapOr(-1.0))\n println(xs.get(6))\n println(xs.winsorizedMean(0.5).isNone())\n println(xs.winsorizedMean(-0.1).isNone())\n val big: Vec<f64> = [1e308, 1e308]\n println(big.winsorizedMean(0.0).unwrapOr(-1.0))\n val e: Vec<i64> = Vec.new()\n println(e.winsorizedMean(0.1).isNone()) }", "6.428571429\n19.0\n100\ntrue\ntrue\n1e+308\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.winsorizedMean(0.1).unwrapOr(-1.0)) }", "50.5")
    def test_vec_winsorized_mean_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 10 })\n ps.push(P { name: \"bb\", score: 2 })\n ps.push(P { name: \"ccc\", score: 10 })\n ps.push(P { name: \"dddd\", score: 100 })\n ps.push(P { name: \"eeeee\", score: 1 })\n println(ps.winsorizedMeanBy(0.2, |p| p.score).unwrapOr(-1.0))\n println(ps.len())\n val ws: Vec<str> = [\"a\", \"bbb\", \"cc\", \"dddd\", \"ee\"]\n println(ws.winsorizedMeanBy(0.2, |w| w.len()).unwrapOr(-1.0))\n val e: Vec<i64> = Vec.new()\n println(e.winsorizedMeanBy(0.1, |x| x).isNone()) }", "6.8\n5\n2.4\ntrue")
        # out-of-range p: None and the closure never runs
        src = "#strict\nfn main() {\n val ws: Vec<str> = [\"a\", \"bb\"]\n println(ws.winsorizedMeanBy(0.5, |w| { println(\"ran\"); return w.len() }).isNone())\n}"
        self.ok(src, "true")
    def test_vec_winsorized_mean_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.winsorizedMean(0.1).isSome()) }", "Vec.winsorizedMean needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.winsorizedMeanBy(0.1, |x| x > 1).isSome()) }", "Vec.winsorizedMeanBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.winsorizedMean().isSome()) }", "Vec.winsorizedMean takes 1")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.winsorizedMeanBy(|x| x).isSome()) }", "Vec.winsorizedMeanBy takes 2")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.winsorizedMean(\"x\").isSome()) }", "")
    def test_vec_coefficient_of_variation(self):
        # coefficientOfVariation = population stddev / |mean|
        # (ratio, not percent); empty None, constant 0.0,
        # zero mean with spread inf, NaN poisons
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [2, 4, 4, 4, 5, 5, 7, 9]\n println(xs.coefficientOfVariation().unwrapOr(-1.0))\n val neg: Vec<i64> = [-2, -4, -4, -4, -5, -5, -7, -9]\n println(neg.coefficientOfVariation().unwrapOr(-1.0))\n val zero: Vec<i64> = [0, 0, 0]\n println(zero.coefficientOfVariation().unwrapOr(-1.0))\n val zm: Vec<i64> = [-1, 1]\n println(zm.coefficientOfVariation().unwrapOr(-1.0))\n val one: Vec<i64> = [7]\n println(one.coefficientOfVariation().unwrapOr(-1.0))\n val e: Vec<i64> = Vec.new()\n println(e.coefficientOfVariation().isNone()) }", "0.4\n0.4\n0.0\ninf\n0.0\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.coefficientOfVariation().unwrapOr(-1.0)) }", "0.5716053475")
    def test_vec_coefficient_of_variation_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 4 })\n ps.push(P { name: \"ccc\", score: 4 })\n ps.push(P { name: \"dddd\", score: 4 })\n ps.push(P { name: \"eeeee\", score: 5 })\n ps.push(P { name: \"ffffff\", score: 5 })\n ps.push(P { name: \"ggggggg\", score: 7 })\n ps.push(P { name: \"hhhhhhhh\", score: 9 })\n println(ps.coefficientOfVariationBy(|p| p.score).unwrapOr(-1.0))\n println(ps.coefficientOfVariationBy(|p| p.name.len()).unwrapOr(-1.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.coefficientOfVariationBy(|x| x).isNone()) }", "0.4\n0.5091750772\n8\ntrue")
    def test_vec_coefficient_of_variation_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.coefficientOfVariation().isSome()) }", "Vec.coefficientOfVariation needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.coefficientOfVariationBy(|x| x > 1).isSome()) }", "Vec.coefficientOfVariationBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.coefficientOfVariation(1).isSome()) }", "Vec.coefficientOfVariation takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.coefficientOfVariationBy().isSome()) }", "Vec.coefficientOfVariationBy takes 1")
    def test_vec_standard_error(self):
        # standardError = sample stddev / sqrt(len); fewer
        # than two elements None, constant 0.0, NaN poisons
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [2, 4, 4, 4, 5, 5, 7, 9]\n println(xs.standardError().unwrapOr(-1.0))\n val c: Vec<i64> = [3, 3, 3]\n println(c.standardError().unwrapOr(-1.0))\n val one: Vec<i64> = [7]\n println(one.standardError().isNone())\n val e: Vec<i64> = Vec.new()\n println(e.standardError().isNone()) }", "0.755928946\n0.0\ntrue\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.standardError().unwrapOr(-1.0)) }", "2.901149198")
    def test_vec_standard_error_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 4 })\n ps.push(P { name: \"ccc\", score: 4 })\n ps.push(P { name: \"dddd\", score: 4 })\n ps.push(P { name: \"eeeee\", score: 5 })\n ps.push(P { name: \"ffffff\", score: 5 })\n ps.push(P { name: \"ggggggg\", score: 7 })\n ps.push(P { name: \"hhhhhhhh\", score: 9 })\n println(ps.standardErrorBy(|p| p.score).unwrapOr(-1.0))\n println(ps.standardErrorBy(|p| p.name.len()).unwrapOr(-1.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.standardErrorBy(|x| x).isNone()) }", "0.755928946\n0.8660254038\n8\ntrue")
    def test_vec_standard_error_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.standardError().isSome()) }", "Vec.standardError needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.standardErrorBy(|x| x > 1).isSome()) }", "Vec.standardErrorBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.standardError(1).isSome()) }", "Vec.standardError takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.standardErrorBy().isSome()) }", "Vec.standardErrorBy takes 1")
    def test_vec_midhinge(self):
        # midhinge = (Q1+Q3)/2, quartiles linear-interpolated
        # like iqr/quantile; empty None, singleton is itself,
        # receiver order untouched
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [9, 2, 5, 4, 7, 4, 5, 4]\n println(xs.midhinge().unwrapOr(-1.0))\n println(xs.get(0))\n val c: Vec<i64> = [3, 3, 3]\n println(c.midhinge().unwrapOr(-1.0))\n val one: Vec<i64> = [7]\n println(one.midhinge().unwrapOr(-1.0))\n val e: Vec<i64> = Vec.new()\n println(e.midhinge().isNone()) }", "4.75\n9\n3.0\n7.0\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.midhinge().unwrapOr(-1.0)) }", "50.5")
    def test_vec_midhinge_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 4 })\n ps.push(P { name: \"ccc\", score: 4 })\n ps.push(P { name: \"dddd\", score: 4 })\n ps.push(P { name: \"eeeee\", score: 5 })\n ps.push(P { name: \"ffffff\", score: 5 })\n ps.push(P { name: \"ggggggg\", score: 7 })\n ps.push(P { name: \"hhhhhhhh\", score: 9 })\n println(ps.midhingeBy(|p| p.score).unwrapOr(-1.0))\n println(ps.midhingeBy(|p| p.name.len()).unwrapOr(-1.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.midhingeBy(|x| x).isNone()) }", "4.75\n4.5\n8\ntrue")
    def test_vec_midhinge_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.midhinge().isSome()) }", "Vec.midhinge needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.midhingeBy(|x| x > 1).isSome()) }", "Vec.midhingeBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.midhinge(1).isSome()) }", "Vec.midhinge takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.midhingeBy().isSome()) }", "Vec.midhingeBy takes 1")

    def test_vec_trimean(self):
        # trimean = (Q1+2*median+Q3)/4, quartiles/median
        # linear-interpolated like iqr/midhinge; empty None,
        # singleton is itself, receiver order untouched
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [9, 2, 5, 4, 7, 4, 5, 4]\n println(xs.trimean().unwrapOr(-1.0))\n println(xs.get(0))\n val c: Vec<i64> = [3, 3, 3]\n println(c.trimean().unwrapOr(-1.0))\n val one: Vec<i64> = [7]\n println(one.trimean().unwrapOr(-1.0))\n val e: Vec<i64> = Vec.new()\n println(e.trimean().isNone()) }", "4.625\n9\n3.0\n7.0\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.trimean().unwrapOr(-1.0)) }", "50.5")
    def test_vec_trimean_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 4 })\n ps.push(P { name: \"ccc\", score: 4 })\n ps.push(P { name: \"dddd\", score: 4 })\n ps.push(P { name: \"eeeee\", score: 5 })\n ps.push(P { name: \"ffffff\", score: 5 })\n ps.push(P { name: \"ggggggg\", score: 7 })\n ps.push(P { name: \"hhhhhhhh\", score: 9 })\n println(ps.trimeanBy(|p| p.score).unwrapOr(-1.0))\n println(ps.trimeanBy(|p| p.name.len()).unwrapOr(-1.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.trimeanBy(|x| x).isNone()) }", "4.625\n4.5\n8\ntrue")
    def test_vec_trimean_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.trimean().isSome()) }", "Vec.trimean needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.trimeanBy(|x| x > 1).isSome()) }", "Vec.trimeanBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.trimean(1).isSome()) }", "Vec.trimean takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.trimeanBy().isSome()) }", "Vec.trimeanBy takes 1")
    def test_vec_bowley_skewness(self):
        # bowley = ((Q3-med)-(med-Q1))/(Q3-Q1) in [-1,1];
        # empty/singleton/constant (Q3==Q1) None, receiver untouched
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [9, 2, 5, 4, 7, 4, 5, 4]\n println(xs.bowleySkewness().unwrapOr(-9.0))\n println(xs.get(0))\n val c: Vec<i64> = [3, 3, 3]\n println(c.bowleySkewness().isNone())\n val one: Vec<i64> = [7]\n println(one.bowleySkewness().isNone())\n val e: Vec<i64> = Vec.new()\n println(e.bowleySkewness().isNone()) }", "0.3333333333\n9\ntrue\ntrue\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.bowleySkewness().unwrapOr(-9.0)) }", "0.0")
    def test_vec_bowley_skewness_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 4 })\n ps.push(P { name: \"ccc\", score: 4 })\n ps.push(P { name: \"dddd\", score: 4 })\n ps.push(P { name: \"eeeee\", score: 5 })\n ps.push(P { name: \"ffffff\", score: 5 })\n ps.push(P { name: \"ggggggg\", score: 7 })\n ps.push(P { name: \"hhhhhhhh\", score: 9 })\n println(ps.bowleySkewnessBy(|p| p.score).unwrapOr(-9.0))\n println(ps.bowleySkewnessBy(|p| p.name.len()).unwrapOr(-9.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.bowleySkewnessBy(|x| x).isNone()) }", "0.3333333333\n0.0\n8\ntrue")
    def test_vec_bowley_skewness_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.bowleySkewness().isSome()) }", "Vec.bowleySkewness needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.bowleySkewnessBy(|x| x > 1).isSome()) }", "Vec.bowleySkewnessBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.bowleySkewness(1).isSome()) }", "Vec.bowleySkewness takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.bowleySkewnessBy().isSome()) }", "Vec.bowleySkewnessBy takes 1")
    def test_vec_kelly_skewness(self):
        # kelly = ((P90-med)-(med-P10))/(P90-P10) in [-1,1];
        # P10=3.4, med=4.5, P90=7.6 -> 2.0/4.2 = 0.4761904762
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [9, 2, 5, 4, 7, 4, 5, 4]\n println(xs.kellySkewness().unwrapOr(-9.0))\n println(xs.get(0))\n val c: Vec<i64> = [3, 3, 3]\n println(c.kellySkewness().isNone())\n val one: Vec<i64> = [7]\n println(one.kellySkewness().isNone())\n val e: Vec<i64> = Vec.new()\n println(e.kellySkewness().isNone()) }", "0.4761904762\n9\ntrue\ntrue\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.kellySkewness().unwrapOr(-9.0)) }", "8.971499189e-17")  # symmetric, deciles not binary-exact
    def test_vec_kelly_skewness_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 4 })\n ps.push(P { name: \"ccc\", score: 4 })\n ps.push(P { name: \"dddd\", score: 4 })\n ps.push(P { name: \"eeeee\", score: 5 })\n ps.push(P { name: \"ffffff\", score: 5 })\n ps.push(P { name: \"ggggggg\", score: 7 })\n ps.push(P { name: \"hhhhhhhh\", score: 9 })\n println(ps.kellySkewnessBy(|p| p.score).unwrapOr(-9.0))\n println(ps.kellySkewnessBy(|p| p.name.len()).unwrapOr(-9.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.kellySkewnessBy(|x| x).isNone()) }", "0.4761904762\n0.0\n8\ntrue")
    def test_vec_kelly_skewness_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.kellySkewness().isSome()) }", "Vec.kellySkewness needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.kellySkewnessBy(|x| x > 1).isSome()) }", "Vec.kellySkewnessBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.kellySkewness(1).isSome()) }", "Vec.kellySkewness takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.kellySkewnessBy().isSome()) }", "Vec.kellySkewnessBy takes 1")
    def test_vec_midrange(self):
        # midrange = min/2 + max/2; empty None, singleton itself, receiver untouched
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [9, 2, 5, 4]\n println(xs.midrange().unwrapOr(-9.0))\n println(xs.get(0))\n val fs: Vec<f64> = [1.5, -2.5, 4.0]\n println(fs.midrange().unwrapOr(-9.0))\n val one: Vec<i64> = [7]\n println(one.midrange().unwrapOr(-9.0))\n val e: Vec<i64> = Vec.new()\n println(e.midrange().isNone()) }", "5.5\n9\n0.75\n7.0\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.midrange().unwrapOr(-9.0)) }", "50.5")
    def test_vec_midrange_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 9 })\n ps.push(P { name: \"ccc\", score: 5 })\n println(ps.midrangeBy(|p| p.score).unwrapOr(-9.0))\n println(ps.midrangeBy(|p| p.name.len()).unwrapOr(-9.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.midrangeBy(|x| x).isNone()) }", "5.5\n2.0\n3\ntrue")
    def test_vec_midrange_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.midrange().isSome()) }", "Vec.midrange needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.midrangeBy(|x| x > 1).isSome()) }", "Vec.midrangeBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.midrange(1).isSome()) }", "Vec.midrange takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.midrangeBy().isSome()) }", "Vec.midrangeBy takes 1")
    def test_vec_mean_absolute_deviation(self):
        # mean |x - mean|; empty None, singleton/constant 0.0, receiver untouched
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [9, 2, 5, 4]\n println(xs.meanAbsoluteDeviation().unwrapOr(-9.0))\n println(xs.get(0))\n val fs: Vec<f64> = [1.0, 2.0, 4.0, 5.0]\n println(fs.meanAbsoluteDeviation().unwrapOr(-9.0))\n val one: Vec<i64> = [7]\n println(one.meanAbsoluteDeviation().unwrapOr(-9.0))\n val e: Vec<i64> = Vec.new()\n println(e.meanAbsoluteDeviation().isNone()) }", "2.0\n9\n1.5\n0.0\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.meanAbsoluteDeviation().unwrapOr(-9.0)) }", "25.0")
    def test_vec_mean_absolute_deviation_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 5 })\n ps.push(P { name: \"ccc\", score: 8 })\n println(ps.meanAbsoluteDeviationBy(|p| p.score).unwrapOr(-9.0))\n println(ps.meanAbsoluteDeviationBy(|p| p.score * 2).unwrapOr(-9.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.meanAbsoluteDeviationBy(|x| x).isNone()) }", "2.0\n4.0\n3\ntrue")
    def test_vec_mean_absolute_deviation_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.meanAbsoluteDeviation().isSome()) }", "Vec.meanAbsoluteDeviation needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.meanAbsoluteDeviationBy(|x| x > 1).isSome()) }", "Vec.meanAbsoluteDeviationBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.meanAbsoluteDeviation(1).isSome()) }", "Vec.meanAbsoluteDeviation takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.meanAbsoluteDeviationBy().isSome()) }", "Vec.meanAbsoluteDeviationBy takes 1")
    def test_vec_gini_coefficient(self):
        # Gini inequality in [0, (n-1)/n]; equal/all-zero/singleton
        # 0.0, empty None, negative NaN, receiver untouched, max-scaled
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [4, 1, 3, 2]\n println(xs.giniCoefficient().unwrapOr(-9.0))\n println(xs.get(0))\n val conc: Vec<i64> = [0, 0, 0, 10]\n println(conc.giniCoefficient().unwrapOr(-9.0))\n val eq: Vec<i64> = [5, 5, 5, 5]\n println(eq.giniCoefficient().unwrapOr(-9.0))\n val z: Vec<i64> = [0, 0]\n println(z.giniCoefficient().unwrapOr(-9.0))\n val one: Vec<i64> = [7]\n println(one.giniCoefficient().unwrapOr(-9.0))\n val neg: Vec<f64> = [1.0, -1.0]\n println(neg.giniCoefficient().unwrapOr(-9.0))\n val big: Vec<f64> = [0.0, 1e308]\n println(big.giniCoefficient().unwrapOr(-9.0))\n val e: Vec<i64> = Vec.new()\n println(e.giniCoefficient().isNone()) }", "0.25\n4\n0.75\n0.0\n0.0\n0.0\n-nan\n0.5\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.giniCoefficient().unwrapOr(-9.0)) }", "0.33")
    def test_vec_gini_coefficient_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 5 })\n ps.push(P { name: \"ccc\", score: 8 })\n println(ps.giniCoefficientBy(|p| p.score).unwrapOr(-9.0))\n println(ps.giniCoefficientBy(|p| p.name.len()).unwrapOr(-9.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.giniCoefficientBy(|x| x).isNone()) }", "0.2666666667\n0.2222222222\n3\ntrue")
    def test_vec_gini_coefficient_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.giniCoefficient().isSome()) }", "Vec.giniCoefficient needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.giniCoefficientBy(|x| x > 1).isSome()) }", "Vec.giniCoefficientBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.giniCoefficient(1).isSome()) }", "Vec.giniCoefficient takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.giniCoefficientBy().isSome()) }", "Vec.giniCoefficientBy takes 1")
    def test_vec_herfindahl_index(self):
        # Herfindahl sum of squared shares in [1/n, 1]; equal 1/n,
        # concentrated/singleton 1.0, all-zero 0.0, empty None,
        # negative NaN, receiver untouched, max-scaled
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [4, 1, 3, 2]\n println(xs.herfindahlIndex().unwrapOr(-9.0))\n println(xs.get(0))\n val conc: Vec<i64> = [0, 0, 0, 10]\n println(conc.herfindahlIndex().unwrapOr(-9.0))\n val eq: Vec<i64> = [5, 5, 5, 5]\n println(eq.herfindahlIndex().unwrapOr(-9.0))\n val z: Vec<i64> = [0, 0]\n println(z.herfindahlIndex().unwrapOr(-9.0))\n val one: Vec<i64> = [7]\n println(one.herfindahlIndex().unwrapOr(-9.0))\n val neg: Vec<f64> = [1.0, -1.0]\n println(neg.herfindahlIndex().unwrapOr(-9.0))\n val big: Vec<f64> = [0.0, 1e308]\n println(big.herfindahlIndex().unwrapOr(-9.0))\n val e: Vec<i64> = Vec.new()\n println(e.herfindahlIndex().isNone()) }", "0.3\n4\n1.0\n0.25\n0.0\n1.0\n-nan\n1.0\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.herfindahlIndex().unwrapOr(-9.0)) }", "0.01326732673")
    def test_vec_herfindahl_index_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 5 })\n ps.push(P { name: \"ccc\", score: 8 })\n println(ps.herfindahlIndexBy(|p| p.score).unwrapOr(-9.0))\n println(ps.herfindahlIndexBy(|p| p.name.len()).unwrapOr(-9.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.herfindahlIndexBy(|x| x).isNone()) }", "0.4133333333\n0.3888888889\n3\ntrue")
    def test_vec_herfindahl_index_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.herfindahlIndex().isSome()) }", "Vec.herfindahlIndex needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.herfindahlIndexBy(|x| x > 1).isSome()) }", "Vec.herfindahlIndexBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.herfindahlIndex(1).isSome()) }", "Vec.herfindahlIndex takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.herfindahlIndexBy().isSome()) }", "Vec.herfindahlIndexBy takes 1")
    def test_vec_shannon_entropy(self):
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [4, 1, 3, 2]\n println(xs.shannonEntropy().unwrapOr(-9.0))\n println(xs.get(0))\n val eq: Vec<i64> = [5, 5, 5, 5]\n println(eq.shannonEntropy().unwrapOr(-9.0))\n val conc: Vec<i64> = [0, 0, 0, 10]\n println(conc.shannonEntropy().unwrapOr(-9.0))\n val z: Vec<i64> = [0, 0]\n println(z.shannonEntropy().unwrapOr(-9.0))\n val one: Vec<i64> = [7]\n println(one.shannonEntropy().unwrapOr(-9.0))\n val neg: Vec<f64> = [1.0, -1.0]\n println(neg.shannonEntropy().unwrapOr(-9.0))\n val big: Vec<f64> = [1e308, 1e308]\n println(big.shannonEntropy().unwrapOr(-9.0))\n val e: Vec<i64> = Vec.new()\n println(e.shannonEntropy().isNone()) }", "1.279854226\n4\n1.386294361\n0.0\n0.0\n0.0\n-nan\n0.6931471806\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.shannonEntropy().unwrapOr(-9.0)) }", "4.41689759")
    def test_vec_shannon_entropy_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 5 })\n ps.push(P { name: \"ccc\", score: 8 })\n println(ps.shannonEntropyBy(|p| p.score).unwrapOr(-9.0))\n println(ps.shannonEntropyBy(|p| p.name.len()).unwrapOr(-9.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.shannonEntropyBy(|x| x).isNone()) }", "0.970115784\n1.011404265\n3\ntrue")
    def test_vec_shannon_entropy_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.shannonEntropy().isSome()) }", "Vec.shannonEntropy needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.shannonEntropyBy(|x| x > 1).isSome()) }", "Vec.shannonEntropyBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.shannonEntropy(1).isSome()) }", "Vec.shannonEntropy takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.shannonEntropyBy().isSome()) }", "Vec.shannonEntropyBy takes 1")
    def test_vec_theil_index(self):
        # Theil T (1/n) sum(r ln r), r=x/mean, in [0, ln n]; equal/
        # all-zero/singleton 0.0, one holder ln n, empty None,
        # negative NaN, receiver untouched, max-scaled
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [4, 1, 3, 2]\n println(xs.theilIndex().unwrapOr(-9.0))\n println(xs.get(0))\n val eq: Vec<i64> = [5, 5, 5, 5]\n println(eq.theilIndex().unwrapOr(-9.0))\n val conc: Vec<i64> = [0, 0, 0, 10]\n println(conc.theilIndex().unwrapOr(-9.0))\n val z: Vec<i64> = [0, 0]\n println(z.theilIndex().unwrapOr(-9.0))\n val one: Vec<i64> = [7]\n println(one.theilIndex().unwrapOr(-9.0))\n val neg: Vec<f64> = [1.0, -1.0]\n println(neg.theilIndex().unwrapOr(-9.0))\n val big: Vec<f64> = [0.0, 1e308]\n println(big.theilIndex().unwrapOr(-9.0))\n val e: Vec<i64> = Vec.new()\n println(e.theilIndex().isNone()) }", "0.1064401353\n4\n0.0\n1.386294361\n0.0\n0.0\n-nan\n0.6931471806\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.theilIndex().unwrapOr(-9.0)) }", "0.188272596")
    def test_vec_theil_index_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 5 })\n ps.push(P { name: \"ccc\", score: 8 })\n println(ps.theilIndexBy(|p| p.score).unwrapOr(-9.0))\n println(ps.theilIndexBy(|p| p.name.len()).unwrapOr(-9.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.theilIndexBy(|x| x).isNone()) }", "0.1284965047\n0.08720802396\n3\ntrue")
    def test_vec_theil_index_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.theilIndex().isSome()) }", "Vec.theilIndex needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.theilIndexBy(|x| x > 1).isSome()) }", "Vec.theilIndexBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.theilIndex(1).isSome()) }", "Vec.theilIndex takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.theilIndexBy().isSome()) }", "Vec.theilIndexBy takes 1")
    def test_vec_hoover_index(self):
        # hoover = 0.5*sum|x-mean|/sum in [0,(n-1)/n]; equal/zero/singleton 0, negative NaN
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [4, 1, 3, 2]\n println(xs.hooverIndex().unwrapOr(-9.0))\n println(xs.get(0))\n val eq: Vec<i64> = [5, 5, 5, 5]\n println(eq.hooverIndex().unwrapOr(-9.0))\n val conc: Vec<i64> = [0, 0, 0, 10]\n println(conc.hooverIndex().unwrapOr(-9.0))\n val z: Vec<i64> = [0, 0]\n println(z.hooverIndex().unwrapOr(-9.0))\n val one: Vec<i64> = [7]\n println(one.hooverIndex().unwrapOr(-9.0))\n val neg: Vec<f64> = [1.0, -1.0]\n println(neg.hooverIndex().unwrapOr(-9.0))\n val big: Vec<f64> = [0.0, 1e308]\n println(big.hooverIndex().unwrapOr(-9.0))\n val e: Vec<i64> = Vec.new()\n println(e.hooverIndex().isNone()) }", "0.2\n4\n0.0\n0.75\n0.0\n0.0\n-nan\n0.5\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.hooverIndex().unwrapOr(-9.0)) }", "0.2475247525")
    def test_vec_hoover_index_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 5 })\n ps.push(P { name: \"ccc\", score: 8 })\n println(ps.hooverIndexBy(|p| p.score).unwrapOr(-9.0))\n println(ps.hooverIndexBy(|p| p.name.len()).unwrapOr(-9.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.hooverIndexBy(|x| x).isNone()) }", "0.2\n0.1666666667\n3\ntrue")
    def test_vec_hoover_index_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.hooverIndex().isSome()) }", "Vec.hooverIndex needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.hooverIndexBy(|x| x > 1).isSome()) }", "Vec.hooverIndexBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.hooverIndex(1).isSome()) }", "Vec.hooverIndex takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.hooverIndexBy().isSome()) }", "Vec.hooverIndexBy takes 1")
    def test_vec_palma_ratio(self):
        # palma = share(top 10%) / share(bottom 40%), discrete counts at least 1
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [4, 1, 3, 2]\n println(xs.palmaRatio().unwrapOr(-9.0))\n println(xs.get(0))\n val eq: Vec<i64> = [5, 5, 5, 5]\n println(eq.palmaRatio().unwrapOr(-9.0))\n val conc: Vec<i64> = [0, 0, 0, 10]\n println(conc.palmaRatio().unwrapOr(-9.0))\n val z: Vec<i64> = [0, 0]\n println(z.palmaRatio().unwrapOr(-9.0))\n val one: Vec<i64> = [7]\n println(one.palmaRatio().unwrapOr(-9.0))\n val neg: Vec<f64> = [1.0, -1.0]\n println(neg.palmaRatio().unwrapOr(-9.0))\n val big: Vec<f64> = [0.0, 1e308]\n println(big.palmaRatio().unwrapOr(-9.0))\n val e: Vec<i64> = Vec.new()\n println(e.palmaRatio().isNone()) }", "4.0\n4\n1.0\ninf\n0.0\n1.0\n-nan\ninf\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.palmaRatio().unwrapOr(-9.0)) }", "1.164634146")
    def test_vec_palma_ratio_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 5 })\n ps.push(P { name: \"ccc\", score: 8 })\n println(ps.palmaRatioBy(|p| p.score).unwrapOr(-9.0))\n println(ps.palmaRatioBy(|p| p.name.len()).unwrapOr(-9.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.palmaRatioBy(|x| x).isNone()) }", "4.0\n3.0\n3\ntrue")
    def test_vec_palma_ratio_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.palmaRatio().isSome()) }", "Vec.palmaRatio needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.palmaRatioBy(|x| x > 1).isSome()) }", "Vec.palmaRatioBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.palmaRatio(1).isSome()) }", "Vec.palmaRatio takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.palmaRatioBy().isSome()) }", "Vec.palmaRatioBy takes 1")
    def test_vec_atkinson_index(self):
        # atkinson (eps=0.5) = 1 - ((1/n) sum sqrt(x/mean))^2, in [0,1]
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [4, 1, 3, 2]\n println(xs.atkinsonIndex().unwrapOr(-9.0))\n println(xs.get(0))\n val eq: Vec<i64> = [5, 5, 5, 5]\n println(eq.atkinsonIndex().unwrapOr(-9.0))\n val conc: Vec<i64> = [0, 0, 0, 10]\n println(conc.atkinsonIndex().unwrapOr(-9.0))\n val z: Vec<i64> = [0, 0]\n println(z.atkinsonIndex().unwrapOr(-9.0))\n val one: Vec<i64> = [7]\n println(one.atkinsonIndex().unwrapOr(-9.0))\n val neg: Vec<f64> = [1.0, -1.0]\n println(neg.atkinsonIndex().unwrapOr(-9.0))\n val big: Vec<f64> = [0.0, 1e308]\n println(big.atkinsonIndex().unwrapOr(-9.0))\n val e: Vec<i64> = Vec.new()\n println(e.atkinsonIndex().isNone()) }", "0.05558585737\n4\n0.0\n0.75\n0.0\n0.0\n-nan\n0.5\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.atkinsonIndex().unwrapOr(-9.0)) }", "0.1072029914")
    def test_vec_atkinson_index_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 5 })\n ps.push(P { name: \"ccc\", score: 8 })\n println(ps.atkinsonIndexBy(|p| p.score).unwrapOr(-9.0))\n println(ps.atkinsonIndexBy(|p| p.name.len()).unwrapOr(-9.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.atkinsonIndexBy(|x| x).isNone()) }", "0.06725186753\n0.0449162097\n3\ntrue")
    def test_vec_atkinson_index_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.atkinsonIndex().isSome()) }", "Vec.atkinsonIndex needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.atkinsonIndexBy(|x| x > 1).isSome()) }", "Vec.atkinsonIndexBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.atkinsonIndex(1).isSome()) }", "Vec.atkinsonIndex takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.atkinsonIndexBy().isSome()) }", "Vec.atkinsonIndexBy takes 1")
    def test_vec_quintile_ratio(self):
        # S80/S20: share(top 20%) / share(bottom 20%), discrete floor(n/5) >= 1 each tail
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [4, 1, 3, 2]\n println(xs.quintileRatio().unwrapOr(-9.0))\n println(xs.get(0))\n val eq: Vec<i64> = [5, 5, 5, 5]\n println(eq.quintileRatio().unwrapOr(-9.0))\n val conc: Vec<i64> = [0, 0, 0, 10]\n println(conc.quintileRatio().unwrapOr(-9.0))\n val z: Vec<i64> = [0, 0]\n println(z.quintileRatio().unwrapOr(-9.0))\n val one: Vec<i64> = [7]\n println(one.quintileRatio().unwrapOr(-9.0))\n val neg: Vec<f64> = [1.0, -1.0]\n println(neg.quintileRatio().unwrapOr(-9.0))\n val big: Vec<f64> = [0.0, 1e308]\n println(big.quintileRatio().unwrapOr(-9.0))\n val e: Vec<i64> = Vec.new()\n println(e.quintileRatio().isNone()) }", "4.0\n4\n1.0\ninf\n0.0\n1.0\n-nan\ninf\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.quintileRatio().unwrapOr(-9.0)) }", "8.619047619")
    def test_vec_quintile_ratio_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 5 })\n ps.push(P { name: \"ccc\", score: 8 })\n println(ps.quintileRatioBy(|p| p.score).unwrapOr(-9.0))\n println(ps.quintileRatioBy(|p| p.name.len()).unwrapOr(-9.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.quintileRatioBy(|x| x).isNone()) }", "4.0\n3.0\n3\ntrue")
    def test_vec_quintile_ratio_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.quintileRatio().isSome()) }", "Vec.quintileRatio needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.quintileRatioBy(|x| x > 1).isSome()) }", "Vec.quintileRatioBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.quintileRatio(1).isSome()) }", "Vec.quintileRatio takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.quintileRatioBy().isSome()) }", "Vec.quintileRatioBy takes 1")
    def test_vec_decile_ratio(self):
        # S90/S10: share(top 10%) / share(bottom 10%), discrete floor(n/10) >= 1 each tail
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [4, 1, 3, 2]\n println(xs.decileRatio().unwrapOr(-9.0))\n println(xs.get(0))\n val eq: Vec<i64> = [5, 5, 5, 5]\n println(eq.decileRatio().unwrapOr(-9.0))\n val conc: Vec<i64> = [0, 0, 0, 10]\n println(conc.decileRatio().unwrapOr(-9.0))\n val z: Vec<i64> = [0, 0]\n println(z.decileRatio().unwrapOr(-9.0))\n val one: Vec<i64> = [7]\n println(one.decileRatio().unwrapOr(-9.0))\n val neg: Vec<f64> = [1.0, -1.0]\n println(neg.decileRatio().unwrapOr(-9.0))\n val big: Vec<f64> = [0.0, 1e308]\n println(big.decileRatio().unwrapOr(-9.0))\n val e: Vec<i64> = Vec.new()\n println(e.decileRatio().isNone()) }", "4.0\n4\n1.0\ninf\n0.0\n1.0\n-nan\ninf\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.decileRatio().unwrapOr(-9.0)) }", "17.36363636")
    def test_vec_decile_ratio_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 5 })\n ps.push(P { name: \"ccc\", score: 8 })\n println(ps.decileRatioBy(|p| p.score).unwrapOr(-9.0))\n println(ps.decileRatioBy(|p| p.name.len()).unwrapOr(-9.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.decileRatioBy(|x| x).isNone()) }", "4.0\n3.0\n3\ntrue")
    def test_vec_decile_ratio_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.decileRatio().isSome()) }", "Vec.decileRatio needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.decileRatioBy(|x| x > 1).isSome()) }", "Vec.decileRatioBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.decileRatio(1).isSome()) }", "Vec.decileRatio takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.decileRatioBy().isSome()) }", "Vec.decileRatioBy takes 1")
    def test_vec_p90p10_ratio(self):
        # P90/P10 value ratio, linear interpolation pos=q*(n-1)
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [4, 1, 3, 2]\n println(xs.p90p10Ratio().unwrapOr(-9.0))\n println(xs.get(0))\n val eq: Vec<i64> = [5, 5, 5, 5]\n println(eq.p90p10Ratio().unwrapOr(-9.0))\n val conc: Vec<i64> = [0, 0, 0, 10]\n println(conc.p90p10Ratio().unwrapOr(-9.0))\n val z: Vec<i64> = [0, 0]\n println(z.p90p10Ratio().unwrapOr(-9.0))\n val one: Vec<i64> = [7]\n println(one.p90p10Ratio().unwrapOr(-9.0))\n val neg: Vec<f64> = [1.0, -1.0]\n println(neg.p90p10Ratio().unwrapOr(-9.0))\n val big: Vec<f64> = [1e308, 1e308]\n println(big.p90p10Ratio().unwrapOr(-9.0))\n val e: Vec<i64> = Vec.new()\n println(e.p90p10Ratio().isNone()) }", "2.846153846\n4\n1.0\ninf\n0.0\n1.0\n-nan\n1.0\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.p90p10Ratio().unwrapOr(-9.0)) }", "8.266055046")
    def test_vec_p90p10_ratio_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 5 })\n ps.push(P { name: \"ccc\", score: 8 })\n println(ps.p90p10RatioBy(|p| p.score).unwrapOr(-9.0))\n println(ps.p90p10RatioBy(|p| p.name.len()).unwrapOr(-9.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.p90p10RatioBy(|x| x).isNone()) }", "2.846153846\n2.333333333\n3\ntrue")
    def test_vec_p90p10_ratio_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.p90p10Ratio().isSome()) }", "Vec.p90p10Ratio needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.p90p10RatioBy(|x| x > 1).isSome()) }", "Vec.p90p10RatioBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.p90p10Ratio(1).isSome()) }", "Vec.p90p10Ratio takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.p90p10RatioBy().isSome()) }", "Vec.p90p10RatioBy takes 1")
    def test_vec_quartile_ratio(self):
        # Q3/Q1 value ratio, linear interpolation pos=q*(n-1)
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [4, 1, 3, 2]\n println(xs.quartileRatio().unwrapOr(-9.0))\n println(xs.get(0))\n val eq: Vec<i64> = [5, 5, 5, 5]\n println(eq.quartileRatio().unwrapOr(-9.0))\n val conc: Vec<i64> = [0, 0, 0, 10]\n println(conc.quartileRatio().unwrapOr(-9.0))\n val z: Vec<i64> = [0, 0]\n println(z.quartileRatio().unwrapOr(-9.0))\n val one: Vec<i64> = [7]\n println(one.quartileRatio().unwrapOr(-9.0))\n val neg: Vec<f64> = [1.0, -1.0]\n println(neg.quartileRatio().unwrapOr(-9.0))\n val big: Vec<f64> = [1e308, 1e308]\n println(big.quartileRatio().unwrapOr(-9.0))\n val e: Vec<i64> = Vec.new()\n println(e.quartileRatio().isNone()) }", "1.857142857\n4\n1.0\ninf\n0.0\n1.0\n-nan\n1.0\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.quartileRatio().unwrapOr(-9.0)) }", "2.922330097")
    def test_vec_quartile_ratio_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 5 })\n ps.push(P { name: \"ccc\", score: 8 })\n println(ps.quartileRatioBy(|p| p.score).unwrapOr(-9.0))\n println(ps.quartileRatioBy(|p| p.name.len()).unwrapOr(-9.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.quartileRatioBy(|x| x).isNone()) }", "1.857142857\n1.666666667\n3\ntrue")
    def test_vec_quartile_ratio_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.quartileRatio().isSome()) }", "Vec.quartileRatio needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.quartileRatioBy(|x| x > 1).isSome()) }", "Vec.quartileRatioBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.quartileRatio(1).isSome()) }", "Vec.quartileRatio takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.quartileRatioBy().isSome()) }", "Vec.quartileRatioBy takes 1")
    def test_vec_interdecile_range(self):
        # P90-P10, linear interpolation pos=q*(n-1); negatives allowed
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [4, 1, 3, 2]\n println(xs.interdecileRange().unwrapOr(-9.0))\n println(xs.get(0))\n val eq: Vec<i64> = [5, 5, 5]\n println(eq.interdecileRange().unwrapOr(-9.0))\n val one: Vec<i64> = [7]\n println(one.interdecileRange().unwrapOr(-9.0))\n val neg: Vec<f64> = [-10.0, 10.0]\n println(neg.interdecileRange().unwrapOr(-9.0))\n val e: Vec<i64> = Vec.new()\n println(e.interdecileRange().isNone()) }", "2.4\n4\n0.0\n0.0\n16.0\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.interdecileRange().unwrapOr(-9.0)) }", "79.2")
    def test_vec_interdecile_range_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 5 })\n ps.push(P { name: \"ccc\", score: 8 })\n println(ps.interdecileRangeBy(|p| p.score).unwrapOr(-9.0))\n println(ps.interdecileRangeBy(|p| p.name.len()).unwrapOr(-9.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.interdecileRangeBy(|x| x).isNone()) }", "4.8\n1.6\n3\ntrue")
    def test_vec_interdecile_range_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.interdecileRange().isSome()) }", "Vec.interdecileRange needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.interdecileRangeBy(|x| x > 1).isSome()) }", "Vec.interdecileRangeBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.interdecileRange(1).isSome()) }", "Vec.interdecileRange takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.interdecileRangeBy().isSome()) }", "Vec.interdecileRangeBy takes 1")
    def test_vec_quartile_dispersion(self):
        # (Q3-Q1)/(Q3+Q1), linear interpolation pos=q*(n-1); None when Q3+Q1==0
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [4, 1, 3, 2]\n println(xs.quartileDispersion().unwrapOr(-9.0))\n println(xs.get(0))\n val eq: Vec<i64> = [5, 5, 5]\n println(eq.quartileDispersion().unwrapOr(-9.0))\n val one: Vec<i64> = [7]\n println(one.quartileDispersion().unwrapOr(-9.0))\n val zero: Vec<i64> = [0]\n println(zero.quartileDispersion().isNone())\n val sym: Vec<f64> = [-10.0, 10.0]\n println(sym.quartileDispersion().isNone())\n val e: Vec<i64> = Vec.new()\n println(e.quartileDispersion().isNone()) }", "0.3\n4\n0.0\n0.0\ntrue\ntrue\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.quartileDispersion().unwrapOr(-9.0)) }", "0.4900990099")
    def test_vec_quartile_dispersion_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 5 })\n ps.push(P { name: \"ccc\", score: 8 })\n println(ps.quartileDispersionBy(|p| p.score).unwrapOr(-9.0))\n println(ps.quartileDispersionBy(|p| p.name.len()).unwrapOr(-9.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.quartileDispersionBy(|x| x).isNone()) }", "0.3\n0.25\n3\ntrue")
    def test_vec_quartile_dispersion_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.quartileDispersion().isSome()) }", "Vec.quartileDispersion needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.quartileDispersionBy(|x| x > 1).isSome()) }", "Vec.quartileDispersionBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.quartileDispersion(1).isSome()) }", "Vec.quartileDispersion takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.quartileDispersionBy().isSome()) }", "Vec.quartileDispersionBy takes 1")
    def test_vec_quartile_deviation(self):
        # (Q3-Q1)/2 semi-interquartile range, linear interpolation pos=q*(n-1)
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [4, 1, 3, 2]\n println(xs.quartileDeviation().unwrapOr(-9.0))\n println(xs.get(0))\n val eq: Vec<i64> = [5, 5, 5]\n println(eq.quartileDeviation().unwrapOr(-9.0))\n val one: Vec<i64> = [7]\n println(one.quartileDeviation().unwrapOr(-9.0))\n val sym: Vec<f64> = [-10.0, 10.0]\n println(sym.quartileDeviation().unwrapOr(-9.0))\n val e: Vec<i64> = Vec.new()\n println(e.quartileDeviation().isNone()) }", "0.75\n4\n0.0\n0.0\n5.0\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.quartileDeviation().unwrapOr(-9.0)) }", "24.75")
    def test_vec_quartile_deviation_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 5 })\n ps.push(P { name: \"ccc\", score: 8 })\n println(ps.quartileDeviationBy(|p| p.score).unwrapOr(-9.0))\n println(ps.quartileDeviationBy(|p| p.name.len()).unwrapOr(-9.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.quartileDeviationBy(|x| x).isNone()) }", "1.5\n0.5\n3\ntrue")
    def test_vec_quartile_deviation_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.quartileDeviation().isSome()) }", "Vec.quartileDeviation needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.quartileDeviationBy(|x| x > 1).isSome()) }", "Vec.quartileDeviationBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.quartileDeviation(1).isSome()) }", "Vec.quartileDeviation takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.quartileDeviationBy().isSome()) }", "Vec.quartileDeviationBy takes 1")
    def test_vec_decile_dispersion(self):
        # (P90-P10)/(P90+P10), linear interpolation pos=q*(n-1); None when P90+P10==0
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [4, 1, 3, 2]\n println(xs.decileDispersion().unwrapOr(-9.0))\n println(xs.get(0))\n val eq: Vec<i64> = [5, 5, 5]\n println(eq.decileDispersion().unwrapOr(-9.0))\n val one: Vec<i64> = [7]\n println(one.decileDispersion().unwrapOr(-9.0))\n val zero: Vec<i64> = [0]\n println(zero.decileDispersion().isNone())\n val sym: Vec<f64> = [-10.0, 10.0]\n println(sym.decileDispersion().isNone())\n val e: Vec<i64> = Vec.new()\n println(e.decileDispersion().isNone()) }", "0.48\n4\n0.0\n0.0\ntrue\ntrue\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.decileDispersion().unwrapOr(-9.0)) }", "0.7841584158")
    def test_vec_decile_dispersion_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 5 })\n ps.push(P { name: \"ccc\", score: 8 })\n println(ps.decileDispersionBy(|p| p.score).unwrapOr(-9.0))\n println(ps.decileDispersionBy(|p| p.name.len()).unwrapOr(-9.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.decileDispersionBy(|x| x).isNone()) }", "0.48\n0.4\n3\ntrue")
    def test_vec_decile_dispersion_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.decileDispersion().isSome()) }", "Vec.decileDispersion needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.decileDispersionBy(|x| x > 1).isSome()) }", "Vec.decileDispersionBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.decileDispersion(1).isSome()) }", "Vec.decileDispersion takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.decileDispersionBy().isSome()) }", "Vec.decileDispersionBy takes 1")
    def test_vec_decile_deviation(self):
        # (P90-P10)/2 semi-interdecile range, linear interpolation pos=q*(n-1)
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [4, 1, 3, 2]\n println(xs.decileDeviation().unwrapOr(-9.0))\n println(xs.get(0))\n val eq: Vec<i64> = [5, 5, 5]\n println(eq.decileDeviation().unwrapOr(-9.0))\n val one: Vec<i64> = [7]\n println(one.decileDeviation().unwrapOr(-9.0))\n val sym: Vec<f64> = [-10.0, 10.0]\n println(sym.decileDeviation().unwrapOr(-9.0))\n val e: Vec<i64> = Vec.new()\n println(e.decileDeviation().isNone()) }", "1.2\n4\n0.0\n0.0\n8.0\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.decileDeviation().unwrapOr(-9.0)) }", "39.6")
    def test_vec_decile_deviation_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 5 })\n ps.push(P { name: \"ccc\", score: 8 })\n println(ps.decileDeviationBy(|p| p.score).unwrapOr(-9.0))\n println(ps.decileDeviationBy(|p| p.name.len()).unwrapOr(-9.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.decileDeviationBy(|x| x).isNone()) }", "2.4\n0.8\n3\ntrue")
    def test_vec_decile_deviation_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.decileDeviation().isSome()) }", "Vec.decileDeviation needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.decileDeviationBy(|x| x > 1).isSome()) }", "Vec.decileDeviationBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.decileDeviation(1).isSome()) }", "Vec.decileDeviation takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.decileDeviationBy().isSome()) }", "Vec.decileDeviationBy takes 1")
    def test_vec_middecile(self):
        # (P10+P90)/2 middecile, linear interpolation pos=q*(n-1)
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [4, 1, 3, 2]\n println(xs.middecile().unwrapOr(-9.0))\n println(xs.get(0))\n val eq: Vec<i64> = [5, 5, 5]\n println(eq.middecile().unwrapOr(-9.0))\n val one: Vec<i64> = [7]\n println(one.middecile().unwrapOr(-9.0))\n val sym: Vec<f64> = [-10.0, 10.0]\n println(sym.middecile().unwrapOr(-9.0))\n val e: Vec<i64> = Vec.new()\n println(e.middecile().isNone()) }", "2.5\n4\n5.0\n7.0\n0.0\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.middecile().unwrapOr(-9.0)) }", "50.5")
    def test_vec_middecile_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 5 })\n ps.push(P { name: \"ccc\", score: 8 })\n println(ps.middecileBy(|p| p.score).unwrapOr(-9.0))\n println(ps.middecileBy(|p| p.name.len()).unwrapOr(-9.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.middecileBy(|x| x).isNone()) }", "5.0\n2.0\n3\ntrue")
    def test_vec_middecile_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.middecile().isSome()) }", "Vec.middecile needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.middecileBy(|x| x > 1).isSome()) }", "Vec.middecileBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.middecile(1).isSome()) }", "Vec.middecile takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.middecileBy().isSome()) }", "Vec.middecileBy takes 1")
    def test_vec_midquintile(self):
        # (P20+P80)/2 midquintile, linear interpolation pos=q*(n-1)
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [100, 1, 3, 2]\n println(xs.midquintile().unwrapOr(-9.0))\n println(xs.get(0))\n val eq: Vec<i64> = [5, 5, 5]\n println(eq.midquintile().unwrapOr(-9.0))\n val one: Vec<i64> = [7]\n println(one.midquintile().unwrapOr(-9.0))\n val sym: Vec<f64> = [-10.0, 10.0]\n println(sym.midquintile().unwrapOr(-9.0))\n val e: Vec<i64> = Vec.new()\n println(e.midquintile().isNone()) }", "21.7\n100\n5.0\n7.0\n0.0\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.midquintile().unwrapOr(-9.0)) }", "50.5")
    def test_vec_midquintile_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 5 })\n ps.push(P { name: \"ccc\", score: 8 })\n println(ps.midquintileBy(|p| p.score).unwrapOr(-9.0))\n println(ps.midquintileBy(|p| p.name.len()).unwrapOr(-9.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.midquintileBy(|x| x).isNone()) }", "5.0\n2.0\n3\ntrue")
    def test_vec_midquintile_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.midquintile().isSome()) }", "Vec.midquintile needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.midquintileBy(|x| x > 1).isSome()) }", "Vec.midquintileBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.midquintile(1).isSome()) }", "Vec.midquintile takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.midquintileBy().isSome()) }", "Vec.midquintileBy takes 1")
    def test_vec_quintile_deviation(self):
        # (P80-P20)/2 semi-interquintile range, pos=q*(n-1)
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [100, 1, 3, 2]\n println(xs.quintileDeviation().unwrapOr(-9.0))\n println(xs.get(0))\n val eq: Vec<i64> = [5, 5, 5]\n println(eq.quintileDeviation().unwrapOr(-9.0))\n val one: Vec<i64> = [7]\n println(one.quintileDeviation().unwrapOr(-9.0))\n val sym: Vec<f64> = [-10.0, 10.0]\n println(sym.quintileDeviation().unwrapOr(-9.0))\n val e: Vec<i64> = Vec.new()\n println(e.quintileDeviation().isNone()) }", "20.1\n100\n0.0\n0.0\n6.0\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.quintileDeviation().unwrapOr(-9.0)) }", "29.7")
    def test_vec_quintile_deviation_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 5 })\n ps.push(P { name: \"ccc\", score: 8 })\n println(ps.quintileDeviationBy(|p| p.score).unwrapOr(-9.0))\n println(ps.quintileDeviationBy(|p| p.name.len()).unwrapOr(-9.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.quintileDeviationBy(|x| x).isNone()) }", "1.8\n0.6\n3\ntrue")
    def test_vec_quintile_deviation_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.quintileDeviation().isSome()) }", "Vec.quintileDeviation needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.quintileDeviationBy(|x| x > 1).isSome()) }", "Vec.quintileDeviationBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.quintileDeviation(1).isSome()) }", "Vec.quintileDeviation takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.quintileDeviationBy().isSome()) }", "Vec.quintileDeviationBy takes 1")
    def test_vec_quintile_dispersion(self):
        # (P80-P20)/(P80+P20), pos=q*(n-1); P80+P20==0 is None
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [100, 1, 3, 2]\n println(xs.quintileDispersion().unwrapOr(-9.0))\n println(xs.get(0))\n val eq: Vec<i64> = [5, 5, 5]\n println(eq.quintileDispersion().unwrapOr(-9.0))\n val one: Vec<i64> = [7]\n println(one.quintileDispersion().unwrapOr(-9.0))\n val sym: Vec<f64> = [-10.0, 10.0]\n println(sym.quintileDispersion().unwrapOr(-9.0))\n val e: Vec<i64> = Vec.new()\n println(e.quintileDispersion().isNone()) }", "0.9262672811\n100\n0.0\n0.0\n-9.0\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.quintileDispersion().unwrapOr(-9.0)) }", "0.5881188119")
    def test_vec_quintile_dispersion_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 5 })\n ps.push(P { name: \"ccc\", score: 8 })\n println(ps.quintileDispersionBy(|p| p.score).unwrapOr(-9.0))\n println(ps.quintileDispersionBy(|p| p.name.len()).unwrapOr(-9.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.quintileDispersionBy(|x| x).isNone()) }", "0.36\n0.3\n3\ntrue")
    def test_vec_quintile_dispersion_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.quintileDispersion().isSome()) }", "Vec.quintileDispersion needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.quintileDispersionBy(|x| x > 1).isSome()) }", "Vec.quintileDispersionBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.quintileDispersion(1).isSome()) }", "Vec.quintileDispersion takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.quintileDispersionBy().isSome()) }", "Vec.quintileDispersionBy takes 1")
    def test_vec_interquintile_range(self):
        # P80-P20 full interquintile range, pos=q*(n-1)
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [100, 1, 3, 2]\n println(xs.interquintileRange().unwrapOr(-9.0))\n println(xs.get(0))\n val eq: Vec<i64> = [5, 5, 5]\n println(eq.interquintileRange().unwrapOr(-9.0))\n val one: Vec<i64> = [7]\n println(one.interquintileRange().unwrapOr(-9.0))\n val sym: Vec<f64> = [-10.0, 10.0]\n println(sym.interquintileRange().unwrapOr(-9.0))\n val e: Vec<i64> = Vec.new()\n println(e.interquintileRange().isNone()) }", "40.2\n100\n0.0\n0.0\n12.0\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.interquintileRange().unwrapOr(-9.0)) }", "59.4")
    def test_vec_interquintile_range_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 5 })\n ps.push(P { name: \"ccc\", score: 8 })\n println(ps.interquintileRangeBy(|p| p.score).unwrapOr(-9.0))\n println(ps.interquintileRangeBy(|p| p.name.len()).unwrapOr(-9.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.interquintileRangeBy(|x| x).isNone()) }", "3.6\n1.2\n3\ntrue")
    def test_vec_interquintile_range_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.interquintileRange().isSome()) }", "Vec.interquintileRange needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.interquintileRangeBy(|x| x > 1).isSome()) }", "Vec.interquintileRangeBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.interquintileRange(1).isSome()) }", "Vec.interquintileRange takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.interquintileRangeBy().isSome()) }", "Vec.interquintileRangeBy takes 1")
    def test_vec_interpercentile_range(self):
        # P95-P5 interpercentile range, pos=q*(n-1)
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [100, 1, 3, 2]\n println(xs.interpercentileRange().unwrapOr(-9.0))\n println(xs.get(0))\n val eq: Vec<i64> = [5, 5, 5]\n println(eq.interpercentileRange().unwrapOr(-9.0))\n val one: Vec<i64> = [7]\n println(one.interpercentileRange().unwrapOr(-9.0))\n val sym: Vec<f64> = [-10.0, 10.0]\n println(sym.interpercentileRange().unwrapOr(-9.0))\n val e: Vec<i64> = Vec.new()\n println(e.interpercentileRange().isNone()) }", "84.3\n100\n0.0\n0.0\n18.0\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.interpercentileRange().unwrapOr(-9.0)) }", "89.1")
    def test_vec_interpercentile_range_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 5 })\n ps.push(P { name: \"ccc\", score: 8 })\n println(ps.interpercentileRangeBy(|p| p.score).unwrapOr(-9.0))\n println(ps.interpercentileRangeBy(|p| p.name.len()).unwrapOr(-9.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.interpercentileRangeBy(|x| x).isNone()) }", "5.4\n1.8\n3\ntrue")
    def test_vec_interpercentile_range_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.interpercentileRange().isSome()) }", "Vec.interpercentileRange needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.interpercentileRangeBy(|x| x > 1).isSome()) }", "Vec.interpercentileRangeBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.interpercentileRange(1).isSome()) }", "Vec.interpercentileRange takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.interpercentileRangeBy().isSome()) }", "Vec.interpercentileRangeBy takes 1")
    def test_vec_percentile_deviation(self):
        # (P95-P5)/2 semi-interpercentile range, pos=q*(n-1)
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [100, 1, 3, 2]\n println(xs.percentileDeviation().unwrapOr(-9.0))\n println(xs.get(0))\n val eq: Vec<i64> = [5, 5, 5]\n println(eq.percentileDeviation().unwrapOr(-9.0))\n val one: Vec<i64> = [7]\n println(one.percentileDeviation().unwrapOr(-9.0))\n val sym: Vec<f64> = [-10.0, 10.0]\n println(sym.percentileDeviation().unwrapOr(-9.0))\n val e: Vec<i64> = Vec.new()\n println(e.percentileDeviation().isNone()) }", "42.15\n100\n0.0\n0.0\n9.0\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.percentileDeviation().unwrapOr(-9.0)) }", "44.55")
    def test_vec_percentile_deviation_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 5 })\n ps.push(P { name: \"ccc\", score: 8 })\n println(ps.percentileDeviationBy(|p| p.score).unwrapOr(-9.0))\n println(ps.percentileDeviationBy(|p| p.name.len()).unwrapOr(-9.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.percentileDeviationBy(|x| x).isNone()) }", "2.7\n0.9\n3\ntrue")
    def test_vec_percentile_deviation_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.percentileDeviation().isSome()) }", "Vec.percentileDeviation needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.percentileDeviationBy(|x| x > 1).isSome()) }", "Vec.percentileDeviationBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.percentileDeviation(1).isSome()) }", "Vec.percentileDeviation takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.percentileDeviationBy().isSome()) }", "Vec.percentileDeviationBy takes 1")
    def test_vec_percentile_dispersion(self):
        # (P95-P5)/(P95+P5) coefficient of percentile dispersion, pos=q*(n-1)
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [10, 0]\n println(xs.percentileDispersion().unwrapOr(-9.0))\n println(xs.get(0))\n val eq: Vec<i64> = [5, 5, 5]\n println(eq.percentileDispersion().unwrapOr(-9.0))\n val one: Vec<i64> = [7]\n println(one.percentileDispersion().unwrapOr(-9.0))\n val sym: Vec<f64> = [-10.0, 10.0]\n println(sym.percentileDispersion().isNone())\n val z: Vec<i64> = [0, 0]\n println(z.percentileDispersion().isNone())\n val e: Vec<i64> = Vec.new()\n println(e.percentileDispersion().isNone()) }", "0.9\n10\n0.0\n0.0\ntrue\ntrue\ntrue")
        self.ok("#nonstrict\nfn main() { val xs: Vec<i64> = [30, 0, 20, 10]\n println(xs.percentileDispersion().unwrapOr(-9.0)) }", "0.9")
    def test_vec_percentile_dispersion_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 5 })\n ps.push(P { name: \"ccc\", score: 8 })\n println(ps.percentileDispersionBy(|p| p.score).unwrapOr(-9.0))\n println(ps.percentileDispersionBy(|p| p.name.len()).unwrapOr(-9.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.percentileDispersionBy(|x| x).isNone()) }", "0.54\n0.45\n3\ntrue")
    def test_vec_percentile_dispersion_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.percentileDispersion().isSome()) }", "Vec.percentileDispersion needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.percentileDispersionBy(|x| x > 1).isSome()) }", "Vec.percentileDispersionBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.percentileDispersion(1).isSome()) }", "Vec.percentileDispersion takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.percentileDispersionBy().isSome()) }", "Vec.percentileDispersionBy takes 1")
    def test_vec_midpercentile(self):
        # midpercentile (P5+P95)/2, pos=q*(n-1); [1,2,3,100]: P5=1.15, P95=85.45
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [100, 1, 3, 2]\n println(xs.midpercentile().unwrapOr(-9.0))\n println(xs.get(0))\n val eq: Vec<i64> = [5, 5, 5]\n println(eq.midpercentile().unwrapOr(-9.0))\n val one: Vec<i64> = [7]\n println(one.midpercentile().unwrapOr(-9.0))\n val sym: Vec<f64> = [-10.0, 10.0]\n println(sym.midpercentile().unwrapOr(-9.0))\n val e: Vec<i64> = Vec.new()\n println(e.midpercentile().isNone()) }", "43.3\n100\n5.0\n7.0\n0.0\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.midpercentile().unwrapOr(-9.0)) }", "50.5")
    def test_vec_midpercentile_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 5 })\n ps.push(P { name: \"ccc\", score: 8 })\n println(ps.midpercentileBy(|p| p.score).unwrapOr(-9.0))\n println(ps.midpercentileBy(|p| p.name.len()).unwrapOr(-9.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.midpercentileBy(|x| x).isNone()) }", "5.0\n2.0\n3\ntrue")
    def test_vec_midpercentile_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.midpercentile().isSome()) }", "Vec.midpercentile needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.midpercentileBy(|x| x > 1).isSome()) }", "Vec.midpercentileBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.midpercentile(1).isSome()) }", "Vec.midpercentile takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.midpercentileBy().isSome()) }", "Vec.midpercentileBy takes 1")
    def test_vec_percentile_ratio(self):
        # P95/P5 value ratio, pos=q*(n-1); [1,2,3,4]: P5=1.15, P95=3.85
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [4, 1, 3, 2]\n println(xs.percentileRatio().unwrapOr(-9.0))\n println(xs.get(0))\n val eq: Vec<i64> = [5, 5, 5, 5]\n println(eq.percentileRatio().unwrapOr(-9.0))\n val conc: Vec<i64> = [0, 0, 0, 10]\n println(conc.percentileRatio().unwrapOr(-9.0))\n val z: Vec<i64> = [0, 0]\n println(z.percentileRatio().unwrapOr(-9.0))\n val one: Vec<i64> = [7]\n println(one.percentileRatio().unwrapOr(-9.0))\n val neg: Vec<f64> = [1.0, -1.0]\n println(neg.percentileRatio().unwrapOr(-9.0))\n val big: Vec<f64> = [1e308, 1e308]\n println(big.percentileRatio().unwrapOr(-9.0))\n val e: Vec<i64> = Vec.new()\n println(e.percentileRatio().isNone()) }", "3.347826087\n4\n1.0\ninf\n0.0\n1.0\n-nan\n1.0\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.percentileRatio().unwrapOr(-9.0)) }", "15.97478992")
    def test_vec_percentile_ratio_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 5 })\n ps.push(P { name: \"ccc\", score: 8 })\n println(ps.percentileRatioBy(|p| p.score).unwrapOr(-9.0))\n println(ps.percentileRatioBy(|p| p.name.len()).unwrapOr(-9.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.percentileRatioBy(|x| x).isNone()) }", "3.347826087\n2.636363636\n3\ntrue")
    def test_vec_percentile_ratio_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.percentileRatio().isSome()) }", "Vec.percentileRatio needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.percentileRatioBy(|x| x > 1).isSome()) }", "Vec.percentileRatioBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.percentileRatio(1).isSome()) }", "Vec.percentileRatio takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.percentileRatioBy().isSome()) }", "Vec.percentileRatioBy takes 1")
    def test_vec_octile_ratio(self):
        # P87.5/P12.5 value ratio, pos=q*(n-1); [1,2,3,4]: P12.5=1.375, P87.5=3.625
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [4, 1, 3, 2]\n println(xs.octileRatio().unwrapOr(-9.0))\n println(xs.get(0))\n val eq: Vec<i64> = [5, 5, 5, 5]\n println(eq.octileRatio().unwrapOr(-9.0))\n val conc: Vec<i64> = [0, 0, 0, 10]\n println(conc.octileRatio().unwrapOr(-9.0))\n val z: Vec<i64> = [0, 0]\n println(z.octileRatio().unwrapOr(-9.0))\n val one: Vec<i64> = [7]\n println(one.octileRatio().unwrapOr(-9.0))\n val neg: Vec<f64> = [1.0, -1.0]\n println(neg.octileRatio().unwrapOr(-9.0))\n val big: Vec<f64> = [1e308, 1e308]\n println(big.octileRatio().unwrapOr(-9.0))\n val e: Vec<i64> = Vec.new()\n println(e.octileRatio().isNone()) }", "2.636363636\n4\n1.0\ninf\n0.0\n1.0\n-nan\n1.0\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.octileRatio().unwrapOr(-9.0)) }", "6.551401869")
    def test_vec_octile_ratio_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 5 })\n ps.push(P { name: \"ccc\", score: 8 })\n println(ps.octileRatioBy(|p| p.score).unwrapOr(-9.0))\n println(ps.octileRatioBy(|p| p.name.len()).unwrapOr(-9.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.octileRatioBy(|x| x).isNone()) }", "2.636363636\n2.2\n3\ntrue")
    def test_vec_octile_ratio_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.octileRatio().isSome()) }", "Vec.octileRatio needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.octileRatioBy(|x| x > 1).isSome()) }", "Vec.octileRatioBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.octileRatio(1).isSome()) }", "Vec.octileRatio takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.octileRatioBy().isSome()) }", "Vec.octileRatioBy takes 1")
    def test_vec_sextile_ratio(self):
        # P83.333/P16.667 value ratio, pos=q*(n-1); [1,2,3,4]: P16.667=1.5, P83.333=3.5
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [4, 1, 3, 2]\n println(xs.sextileRatio().unwrapOr(-9.0))\n println(xs.get(0))\n val eq: Vec<i64> = [5, 5, 5, 5]\n println(eq.sextileRatio().unwrapOr(-9.0))\n val conc: Vec<i64> = [0, 0, 0, 10]\n println(conc.sextileRatio().unwrapOr(-9.0))\n val z: Vec<i64> = [0, 0]\n println(z.sextileRatio().unwrapOr(-9.0))\n val one: Vec<i64> = [7]\n println(one.sextileRatio().unwrapOr(-9.0))\n val neg: Vec<f64> = [1.0, -1.0]\n println(neg.sextileRatio().unwrapOr(-9.0))\n val big: Vec<f64> = [1e308, 1e308]\n println(big.sextileRatio().unwrapOr(-9.0))\n val e: Vec<i64> = Vec.new()\n println(e.sextileRatio().isNone()) }", "2.333333333\n4\n1.0\ninf\n0.0\n1.0\n-nan\n1.0\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.sextileRatio().unwrapOr(-9.0)) }", "4.771428571")
    def test_vec_sextile_ratio_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 5 })\n ps.push(P { name: \"ccc\", score: 8 })\n println(ps.sextileRatioBy(|p| p.score).unwrapOr(-9.0))\n println(ps.sextileRatioBy(|p| p.name.len()).unwrapOr(-9.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.sextileRatioBy(|x| x).isNone()) }", "2.333333333\n2.0\n3\ntrue")
    def test_vec_sextile_ratio_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.sextileRatio().isSome()) }", "Vec.sextileRatio needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.sextileRatioBy(|x| x > 1).isSome()) }", "Vec.sextileRatioBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.sextileRatio(1).isSome()) }", "Vec.sextileRatio takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.sextileRatioBy().isSome()) }", "Vec.sextileRatioBy takes 1")
    def test_vec_septile_ratio(self):
        # P83.333/P16.667 value ratio, pos=q*(n-1); [1,2,3,4]: P16.667=1.5, P83.333=3.5
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [4, 1, 3, 2]\n println(xs.septileRatio().unwrapOr(-9.0))\n println(xs.get(0))\n val eq: Vec<i64> = [5, 5, 5, 5]\n println(eq.septileRatio().unwrapOr(-9.0))\n val conc: Vec<i64> = [0, 0, 0, 10]\n println(conc.septileRatio().unwrapOr(-9.0))\n val z: Vec<i64> = [0, 0]\n println(z.septileRatio().unwrapOr(-9.0))\n val one: Vec<i64> = [7]\n println(one.septileRatio().unwrapOr(-9.0))\n val neg: Vec<f64> = [1.0, -1.0]\n println(neg.septileRatio().unwrapOr(-9.0))\n val big: Vec<f64> = [1e308, 1e308]\n println(big.septileRatio().unwrapOr(-9.0))\n val e: Vec<i64> = Vec.new()\n println(e.septileRatio().isNone()) }", "2.5\n4\n1.0\ninf\n0.0\n1.0\n-nan\n1.0\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.septileRatio().unwrapOr(-9.0)) }", "5.669811321")
    def test_vec_septile_ratio_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 5 })\n ps.push(P { name: \"ccc\", score: 8 })\n println(ps.septileRatioBy(|p| p.score).unwrapOr(-9.0))\n println(ps.septileRatioBy(|p| p.name.len()).unwrapOr(-9.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.septileRatioBy(|x| x).isNone()) }", "2.5\n2.111111111\n3\ntrue")
    def test_vec_septile_ratio_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.septileRatio().isSome()) }", "Vec.septileRatio needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.septileRatioBy(|x| x > 1).isSome()) }", "Vec.septileRatioBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.septileRatio(1).isSome()) }", "Vec.septileRatio takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.septileRatioBy().isSome()) }", "Vec.septileRatioBy takes 1")
    def test_vec_nonile_ratio(self):
        # P88.889/P11.111 value ratio, pos=q*(n-1); [1,2,3,4]: P11.111=1.333, P88.889=3.667
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [4, 1, 3, 2]\n println(xs.nonileRatio().unwrapOr(-9.0))\n println(xs.get(0))\n val eq: Vec<i64> = [5, 5, 5, 5]\n println(eq.nonileRatio().unwrapOr(-9.0))\n val conc: Vec<i64> = [0, 0, 0, 10]\n println(conc.nonileRatio().unwrapOr(-9.0))\n val z: Vec<i64> = [0, 0]\n println(z.nonileRatio().unwrapOr(-9.0))\n val one: Vec<i64> = [7]\n println(one.nonileRatio().unwrapOr(-9.0))\n val neg: Vec<f64> = [1.0, -1.0]\n println(neg.nonileRatio().unwrapOr(-9.0))\n val big: Vec<f64> = [1e308, 1e308]\n println(big.nonileRatio().unwrapOr(-9.0))\n val e: Vec<i64> = Vec.new()\n println(e.nonileRatio().isNone()) }", "2.75\n4\n1.0\ninf\n0.0\n1.0\n-nan\n1.0\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.nonileRatio().unwrapOr(-9.0)) }", "7.416666667")
    def test_vec_nonile_ratio_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 2 })\n ps.push(P { name: \"bb\", score: 5 })\n ps.push(P { name: \"ccc\", score: 8 })\n println(ps.nonileRatioBy(|p| p.score).unwrapOr(-9.0))\n println(ps.nonileRatioBy(|p| p.name.len()).unwrapOr(-9.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.nonileRatioBy(|x| x).isNone()) }", "2.75\n2.272727273\n3\ntrue")
    def test_vec_nonile_ratio_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.nonileRatio().isSome()) }", "Vec.nonileRatio needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.nonileRatioBy(|x| x > 1).isSome()) }", "Vec.nonileRatioBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.nonileRatio(1).isSome()) }", "Vec.nonileRatio takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.nonileRatioBy().isSome()) }", "Vec.nonileRatioBy takes 1")
    def test_vec_range(self):
        # range = max - min; empty None, singleton 0.0, receiver untouched
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [4, 1, 3, 2]\n println(xs.range().unwrapOr(-1.0))\n println(xs.get(0))\n val fs: Vec<f64> = [1.5, -2.5, 4.0]\n println(fs.range().unwrapOr(-1.0))\n val one: Vec<i64> = [7]\n println(one.range().unwrapOr(-1.0))\n val e: Vec<i64> = Vec.new()\n println(e.range().isNone()) }", "3.0\n4\n6.5\n0.0\ntrue")
        self.ok("#nonstrict\nfn main() { var xs: Vec<i64> = Vec.new()\n for i in 1..101 { xs.push(i) }\n println(xs.range().unwrapOr(-1.0)) }", "99.0")
    def test_vec_range_by(self):
        self.ok("#strict\nstruct P { name: str, score: i64 }\nfn main() { var ps: Vec<P> = Vec.new()\n ps.push(P { name: \"a\", score: 10 })\n ps.push(P { name: \"bb\", score: 3 })\n ps.push(P { name: \"ccc\", score: 25 })\n println(ps.rangeBy(|p| p.score).unwrapOr(-1.0))\n println(ps.rangeBy(|p| p.name.len()).unwrapOr(-1.0))\n println(ps.len())\n val e: Vec<i64> = Vec.new()\n println(e.rangeBy(|x| x).isNone()) }", "22.0\n2.0\n3\ntrue")
    def test_vec_range_errors(self):
        self.err("#strict\nfn main() { val ws: Vec<str> = [\"a\"]\n println(ws.range().isSome()) }", "Vec.range needs i64/f64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.rangeBy(|x| x > 1).isSome()) }", "Vec.rangeBy key must be i64/f64, got bool")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.range(1).isSome()) }", "Vec.range takes 0")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1, 2]\n println(xs.rangeBy().isSome()) }", "Vec.rangeBy takes 1")
    def test_vec_numeric_aggregate_dispatch(self):
        # Regression: the median/quantile codegen block was
        # dedented, swallowing avg/variance/stddev/sum/product/
        # min/max as unreachable Python and emitting calls to
        # nonexistent C helpers (E_ICE_CODEGEN). Exercise every
        # sibling dispatch in one program so none can vanish.
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [2, 4, 4, 4, 5, 5, 7, 9]\n println(xs.min().unwrapOr(-1))\n println(xs.max().unwrapOr(-1))\n println(xs.sum())\n println(xs.product())\n println(xs.avg().unwrapOr(-1.0))\n println(xs.variance().unwrapOr(-1.0))\n println(xs.stddev().unwrapOr(-1.0))\n println(xs.median().unwrapOr(-1.0))\n println(xs.quantile(0.25).unwrapOr(-1.0))\n println(xs.quantile(0.75).unwrapOr(-1.0)) }", "2\n9\n40\n201600\n5.0\n4.0\n2.0\n4.5\n4.0\n5.5")
    def test_vec_rposition(self):
        # last match index, scanning from the end; val receiver ok
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [1, 2, 3, 2, 1]\n println(xs.rposition(|x| x == 2).unwrapOr(-1))\n println(xs.position(|x| x == 2).unwrapOr(-1))\n println(xs.rposition(|x| x == 9).isNone())\n val e: Vec<i64> = Vec.new()\n println(e.rposition(|x| true).isNone())\n val one: Vec<i64> = [7]\n println(one.rposition(|x| x == 7).unwrapOr(-1)) }", "3\n1\ntrue\ntrue\n0")
        # short-circuits from the end: predicate sees 5 then 4 only
        src = "#strict\nfn main() {\n val xs: Vec<i64> = [1, 2, 3, 4, 5]\n println(xs.rposition(|x| { println(x); return x == 4 }).unwrapOr(-1))\n}"
        self.ok(src, "5\n4\n3")
        # owned elements lent &T (any element type, like position)
        self.ok("#strict\nstruct P { x: i64 }\nfn main() { var xs: Vec<P> = Vec.new()\n xs.push(P { x: 9 })\n xs.push(P { x: 1 })\n xs.push(P { x: 9 })\n println(xs.rposition(|p| p.x > 5).unwrapOr(-1))\n println(xs.len()) }", "2\n3")
        self.ok("#nonstrict\nfn main() { val xs: Vec<str> = [\"a\", \"bb\", \"c\", \"dd\"]\n println(xs.rposition(|s| s.len() > 1).unwrapOr(-1)) }", "3")
    def test_vec_rposition_errors(self):
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1]\n println(xs.rposition().isSome()) }", "Vec.rposition takes 1")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1]\n println(xs.rposition(|x| x).isSome()) }", "closure returns bool, got i64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1]\n println(xs.rposition(|x, y| true).isSome()) }", "cannot infer the type of closure parameter")
    def test_vec_partition_point(self):
        # first index predicate turns false (true...true false...false);
        # duplicates: < lands before the run, <= after it; val ok
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [1, 2, 2, 2, 5, 9]\n println(xs.partitionPoint(|x| x < 2))\n println(xs.partitionPoint(|x| x <= 2))\n println(xs.partitionPoint(|x| x < 1))\n println(xs.partitionPoint(|x| x < 99))\n val e: Vec<i64> = Vec.new()\n println(e.partitionPoint(|_x| true))\n val one: Vec<i64> = [7]\n println(one.partitionPoint(|x| x < 7))\n println(one.partitionPoint(|x| x <= 7)) }", "1\n4\n0\n6\n0\n0\n1")
        # binary search: 1000 elements, predicate sees ~log2 probes only
        src = "#strict\nfn main() {\n var xs: Vec<i64> = Vec.new()\n for i in 0..1000 { xs.push(i) }\n println(xs.partitionPoint(|x| { println(x); return x < 777 }))\n}"
        self.ok(src, "500\n750\n875\n813\n782\n766\n774\n778\n776\n777\n777")
        # owned elements lent &T (any element type, like position)
        self.ok("#strict\nstruct P { x: i64 }\nfn main() { var xs: Vec<P> = Vec.new()\n for i in 0..10 { xs.push(P { x: i * 10 }) }\n println(xs.partitionPoint(|p| p.x < 35))\n println(xs.len()) }", "4\n10")
        self.ok("#nonstrict\nfn main() { val ws: Vec<str> = [\"a\", \"bb\", \"ccc\", \"dddd\"]\n println(ws.partitionPoint(|s| s.len() < 3))\n println(ws.len()) }", "2\n4")
    def test_vec_partition_point_errors(self):
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1]\n println(xs.partitionPoint()) }", "Vec.partitionPoint takes 1")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1]\n println(xs.partitionPoint(|x| x)) }", "closure returns bool, got i64")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1]\n println(xs.partitionPoint(|x, y| true)) }", "cannot infer the type of closure parameter")
    def test_vec_rfind(self):
        # last matching element, scanning from the end; val ok
        self.ok("#strict\nfn main() { val xs: Vec<i64> = [1, 2, 3, 2, 1]\n println(xs.rfind(|x| x == 2).unwrapOr(-1))\n println(xs.rfind(|x| x > 1).unwrapOr(-1))\n println(xs.find(|x| x > 1).unwrapOr(-1))\n println(xs.rfind(|x| x == 9).isNone())\n val e: Vec<i64> = Vec.new()\n println(e.rfind(|x| true).isNone())\n val one: Vec<i64> = [7]\n println(one.rfind(|x| x == 7).unwrapOr(-1)) }", "2\n2\n2\ntrue\ntrue\n7")
        # short-circuits from the end: predicate sees 5 then 4 only
        src = "#strict\nfn main() {\n val xs: Vec<i64> = [1, 2, 3, 4, 5]\n println(xs.rfind(|x| { println(x); return x == 4 }).unwrapOr(-1))\n}"
        self.ok(src, "5\n4\n4")
        # str deep-copied out (outlives clear), last match wins
        self.ok("#strict\nfn main() { var ws: Vec<str> = [\"aa\", \"b\", \"cc\"]\n val hit = ws.rfind(|w| w.len() > 1)\n ws.clear()\n println(hit.unwrapOr(\"none\")) }", "cc")
        self.ok("#nonstrict\nfn main() { val xs: Vec<str> = [\"a\", \"bb\", \"c\", \"dd\"]\n println(xs.rfind(|s| s.len() > 1).unwrapOr(\"none\")) }", "dd")
    def test_vec_rfind_errors(self):
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1]\n println(xs.rfind().isSome()) }", "Vec.rfind takes 1")
        self.err("#strict\nfn main() { val xs: Vec<i64> = [1]\n println(xs.rfind(|x| x).isSome()) }", "closure returns bool, got i64")
        self.err("#strict\nstruct P { x: i64 }\nfn main() { var xs: Vec<P> = Vec.new()\n println(xs.rfind(|p| p.x > 0).isSome()) }", "Vec.rfind needs a copy or str")
    def test_two_closures_borrowed_temps(self):
        # Regression: expression-closure hoisted temps leaked into
        # live_temps, so the NEXT closure dropped undeclared vars
        # (E_ICE_CODEGEN). Vec and Map forms both hit it.
        self.ok("#strict\nfn main() { var xs: Vec<Vec<str>> = Vec.new()\n for i in 0..10 { val v: Vec<str> = [\"item-{i}\", \"x\"]\n xs.push(v) }\n println(xs.any(|v| v.get(0).len() > 100))\n println(xs.all(|v| v.len() == 2))\n var m: Map<str, Vec<str>> = Map.new()\n for i in 0..10 { val v: Vec<str> = [\"item-{i}\", \"x\"]\n m.set(\"key-{i}\", v) }\n println(m.any(|_k, v| v.get(0).len() > 100))\n println(m.all(|_k, v| v.len() == 2))\n println(m.count(|_k, v| v.get(1).len() == 1)) }", "false\ntrue\nfalse\ntrue\n10")
    def test_map_bad_key(self):
        self.err("#strict\nfn main() { var m: Map<f64, i64> = Map.new() println(m.len()) }", "Map key type must be")
    def test_vec_ref_elem_reject(self):
        self.err("#strict\nfn main() { var xs: Vec<&str> = Vec.new() println(xs.len()) }", "cannot hold references")
    def test_vec_mut_val_reject(self):
        self.err("#strict\nfn main() { val xs: Vec<i64> = Vec.new() xs.push(1) }", "val")
    def test_nonstrict_collections_gc(self):
        self.ok("#nonstrict\nfn main() { var xs: Vec<str> = Vec.new() for i in 0..100 { xs.push(\"item-{i}\") } println(xs.get(99)) var m: Map<str, str> = Map.new() m.set(\"k\", \"v\") println(m.get(\"k\")) }", "item-99\nv")
    def test_gc_pause_builtins(self):
        self.ok("#nonstrict\nfn main() { var s = \"x\" for i in 0..1000 { s = \"item-{i}\" } gcCollect() println(gcCollections() > 0) println(gcPauseMaxMs() >= 0.0) println(gcPauseAvgMs() >= 0.0) }", "true\ntrue\ntrue")
    def test_vec_of_vec(self):
        self.ok("#strict\nfn main() { var grid: Vec<Vec<i64>> = Vec.new() var row: Vec<i64> = Vec.new() row.push(42) grid.push(row) println(grid.get(0).len()) }", "1")
if __name__ == "__main__": unittest.main()
