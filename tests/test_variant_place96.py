#!/usr/bin/env python3
"""Slice 96: a unit-variant construction is not a place.

`area(Shape.Dot)` / `area(Dot)` / `f(None)` where the parameter is
`&Shape` / `&Option<i64>` passed `kat check` and then died with
E_ICE_CODEGEN: the variant node is an ident/field node, so
is_place() was true, auto-borrow was set, and codegen took the
address of a temporary. Payload variants, struct literals and call
temps already got the pointed E_TYPE. Also `&Shape.Dot` / `&Dot` /
`&None` gave E_NAME "unknown name" (did-you-mean itself) instead of
E_BORROW bind-first, and an &mut method on a variant temp slipped
the mutable-place check.

Fix: is_place() excludes variant construction; borrow-of-variant is
a pointed E_BORROW. Places (including a local shadowing a variant
name) still auto-borrow, and a borrow-self method on a variant temp
still works.

Slice 102 supersedes the &T-parameter rejection: a temporary
(variant, struct literal, call result) now auto-borrows into &T
via a statement temp, so area(Shape.Dot) / peek(Shape.Dot) run;
explicit &Shape.Dot and &mut-self on a variant temp stay pointed.
See tests/test_temp_borrow102.py.
"""
import os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PRE = ("enum Shape { Dot, Circle(f64) }\n"
       "fn area(s: &Shape) -> f64 {\n"
       "    match s { Dot => return 0.0\n"
       "              Circle(r) => return r }\n"
       "}\n")


def run_src(src, mode="#strict"):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(mode + "\n" + src)
        return subprocess.run(KATC + ["run", path],
                              capture_output=True, text=True,
                              timeout=120, cwd=td)


class VariantPlace96(unittest.TestCase):
    def err(self, src, code, *needles, mode="#strict"):
        r = run_src(src, mode)
        out = r.stdout + r.stderr
        self.assertNotEqual(r.returncode, 0, out)
        self.assertIn(f"error[{code}]", out)
        self.assertNotIn("E_ICE", out)
        for n in needles:
            self.assertIn(n, out)

    def ok(self, src, expected, mode="#strict"):
        r = run_src(src, mode)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout, expected)

    def test_unit_variant_to_ref_param_auto_borrows(self):
        # Slice 102: temporary auto-borrow (was pointed E_TYPE).
        for mode in ("#strict", "#nonstrict"):
            self.ok(PRE + "fn main() { println(area(Shape.Dot)) }",
                    "0.0\n", mode=mode)
            self.ok(PRE + "fn main() { println(area(Dot)) }",
                    "0.0\n", mode=mode)
        self.ok("fn f(o: &Option<i64>) -> i64 "
                "{ return o.unwrapOr(0) }\n"
                "fn main() { println(f(None)) }", "0\n")

    def test_borrow_of_variant_is_pointed(self):
        self.err(PRE + "fn main() { println(area(&Shape.Dot)) }",
                 "E_BORROW", "cannot borrow Shape.Dot",
                 "bind it first: val s = Shape.Dot")
        self.err(PRE + "fn main() { println(area(&Dot)) }",
                 "E_BORROW", "cannot borrow Dot")
        self.err("fn f(o: &Option<i64>) -> i64 "
                 "{ return o.unwrapOr(0) }\n"
                 "fn main() { println(f(&None)) }",
                 "E_BORROW", "cannot borrow None")

    def test_sibling_call_sites(self):
        # Slice 102: generic inference and method args also
        # auto-borrow a variant temporary.
        self.ok(PRE + "fn peek<T>(x: &T) -> i64 { return 1 }\n"
                "fn main() { println(peek(Shape.Dot)) }", "1\n")
        self.ok(PRE + "struct H { n: i64 }\n"
                "impl H { fn take(self, s: &Shape) -> i64 "
                "{ return self.n } }\n"
                "fn main() {\n val h = H { n: 4 }\n"
                " println(h.take(Shape.Dot))\n}", "4\n")
        self.err(PRE + "impl Shape { fn bump(&mut self) { } }\n"
                 "fn main() { Shape.Dot.bump() }",
                 "E_BORROW", "needs &mut self")

    def test_places_and_temps_that_work_still_work(self):
        self.ok(PRE + "fn main() {\n"
                " val s = Shape.Circle(3.0)\n"
                " println(area(s))\n"
                " println(area(&s))\n"
                " val d = Shape.Dot\n"
                " println(area(d))\n"
                " val Dot = Shape.Circle(2.0)\n"
                " println(area(Dot))\n"
                "}\n", "3.0\n3.0\n0.0\n2.0\n")
        self.ok(PRE + "impl Shape { fn tag(self) -> i64 {\n"
                " match self { Dot => return 0\n"
                "              Circle(_) => return 1 } } }\n"
                "fn main() { println(Shape.Dot.tag()) }\n", "0\n")


if __name__ == "__main__":
    unittest.main()
