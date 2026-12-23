#!/usr/bin/env python3
"""Vec contains/indexOf/insert/remove/first/last + generic-close
lexing (Vec<i64>=... with no space)."""
import os, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

def run_src(src, cmd="run"):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as f:
            f.write(src)
        return subprocess.run(KATC + [cmd, path],
                              capture_output=True, text=True, timeout=60)

class T(unittest.TestCase):
    def ok(self, src, expected):
        r = run_src(src)
        self.assertEqual(r.returncode, 0, f"{src}\n{r.stdout}\n{r.stderr}")
        self.assertEqual(r.stdout.strip(), expected)

    def err(self, src, needle):
        r = run_src(src)
        self.assertNotEqual(r.returncode, 0, f"{src}\n{r.stdout}")
        self.assertIn(needle, r.stdout + r.stderr)

    def test_generic_close_no_space(self):
        # `>=` must split in type context, like `>>` already did.
        self.ok("#strict\nfn main() { var xs:Vec<i64>=Vec.new();"
                " xs.push(7); println(xs.get(0)); }", "7")
        self.ok("#strict\nfn main() { var m:Map<str,i64>=Map.new();"
                " m.set(\"a\", 1); println(m.get(\"a\")); }", "1")
        self.ok("#strict\nfn main() {"
                " var g:Vec<Vec<i64>>=Vec.new();"
                " var row:Vec<i64>=Vec.new(); row.push(3);"
                " g.push(row); println(g.get(0).get(0)); }", "3")
        # Real comparisons / compound shift still lex as operators.
        self.ok("fn main() { var x: i64 = 8; x >>= 1;"
                " println(x >= 4); println(x); }", "true\n4")

    def test_contains_index_of(self):
        self.ok("#strict\nfn main() { var xs: Vec<i64> = Vec.new();"
                " xs.push(10); xs.push(20);"
                " println(xs.contains(20)); println(xs.contains(99));"
                " println(xs.indexOf(20)); println(xs.indexOf(99)); }",
                "true\nfalse\n1\n-1")
        self.ok("#strict\nfn main() { var xs: Vec<str> = Vec.new();"
                " xs.push(\"a\"); xs.push(\"b\");"
                " println(xs.contains(\"b\"));"
                " println(xs.indexOf(\"a\")); }", "true\n0")
        # NaN never contains itself (eq, not cmp == 0).
        self.ok("#strict\nfn main() { var xs: Vec<f64> = Vec.new();"
                " xs.push(0.0 / 0.0);"
                " println(xs.contains(0.0 / 0.0)); }", "false")

    def test_contains_struct_elem(self):
        # Slice 32: equatable/Eq struct elements work; a
        # non-equatable element (fn field, no Eq impl) rejects.
        self.ok("#strict\nstruct P { x: i64 }\nfn main() {"
                " var xs: Vec<P> = Vec.new(); xs.push(P { x: 1 });"
                " println(xs.contains(P { x: 1 }));"
                " println(xs.contains(P { x: 2 })); }",
                "true\nfalse")
        self.err("#strict\nstruct P { f: fn(i64) -> i64 }\n"
                 "fn main() { var xs: Vec<P> = Vec.new();"
                 " println(xs.contains(P { f: |x| x })); }",
                 "Vec.contains needs")

    def test_insert_remove(self):
        self.ok("#strict\nfn main() { var xs: Vec<i64> = Vec.new();"
                " xs.push(1); xs.push(3); xs.insert(1, 2);"
                " xs.insert(0, 0); xs.insert(4, 4);"
                " for x in xs { println(x); }"
                " println(xs.remove(0)); println(xs.remove(3));"
                " println(xs.len()); println(xs.get(0)); }",
                "0\n1\n2\n3\n4\n0\n4\n3\n1")
        self.ok("#strict\nfn main() { var xs: Vec<str> = Vec.new();"
                " xs.push(\"b\"); xs.insert(0, \"a\");"
                " println(xs.remove(1)); println(xs.get(0)); }",
                "b\na")

    def test_insert_remove_bounds_panic(self):
        r = run_src("#strict\nfn main() { var xs: Vec<i64> = Vec.new();"
                    " xs.insert(1, 9); }")
        self.assertEqual(r.returncode, 101)
        self.assertIn("insert index out of bounds", r.stderr)
        r = run_src("#strict\nfn main() { var xs: Vec<i64> = Vec.new();"
                    " xs.push(1); println(xs.remove(5)); }")
        self.assertEqual(r.returncode, 101)
        self.assertIn("out of bounds", r.stderr)

    def test_insert_on_val_rejected(self):
        self.err("#strict\nfn main() { val xs: Vec<i64> = Vec.new();"
                 " xs.insert(0, 1); }", "val")

    def test_first_last(self):
        self.ok("#strict\nfn main() { var xs: Vec<i64> = Vec.new();"
                " xs.push(5); xs.push(6); xs.push(7);"
                " println(xs.first()); println(xs.last()); }", "5\n7")
        self.ok("#strict\nfn main() { var xs: Vec<str> = Vec.new();"
                " xs.push(\"a\"); xs.push(\"z\");"
                " println(xs.first()); println(xs.last()); }", "a\nz")

    def test_first_last_empty_panic(self):
        for m in ("first", "last"):
            r = run_src("#strict\nfn main() {"
                        " var xs: Vec<i64> = Vec.new();"
                        f" println(xs.{m}()); }}")
            self.assertEqual(r.returncode, 101, m)
            self.assertIn(f"{m} of empty Vec", r.stderr)

    def test_nonstrict_new_methods(self):
        self.ok("#nonstrict\nfn main() { var xs: Vec<str> = Vec.new();"
                " for i in 0..50 { xs.push(\"item-{i}\"); }"
                " xs.insert(0, \"head\");"
                " println(xs.first()); println(xs.last());"
                " println(xs.contains(\"item-49\"));"
                " println(xs.remove(0)); }",
                "head\nitem-49\ntrue\nhead")

if __name__ == "__main__":
    unittest.main()
