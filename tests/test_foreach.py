"""Array iteration: `for x in xs` and `for i, x in xs`.

Semantics: the iterable is evaluated once; x is an immutable view of
each element (copy types copy, owned types are read-only views in
#strict -- moving x out would be a partial move of the array, and
the source array is borrowed for the loop so it cannot be mutated,
moved, or &mut-borrowed in the body). #nonstrict aliases freely.
Range loops (`for i in a..b`) are unchanged.
"""
import json, os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = os.path.join(ROOT, "katc.py")


def run_src(src, *args):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "prog.kat")
        with open(p, "w") as f:
            f.write(src)
        return subprocess.run([sys.executable, KATC, *args, p],
                              capture_output=True, text=True, timeout=60)


def run_prog(body, directive="#strict", pre=""):
    return run_src(f"{directive}\n{pre}\nfn main() {{\n{body}\n}}\n", "run")


def check_prog(body, directive="#strict", pre=""):
    return run_src(f"{directive}\n{pre}\nfn main() {{\n{body}\n}}\n", "check")


class TestForeachValues(unittest.TestCase):
    def test_basic_and_index_form(self):
        r = run_prog("""
            var xs: [i64; 4] = [10, 20, 30, 40];
            var total = 0;
            for x in xs { total += x; }
            println(total);
            for i, x in xs { println("{i}:{x}"); }
            println(xs[0]);
        """)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split(),
                         ["100", "0:10", "1:20", "2:30", "3:40", "10"])

    def test_literal_call_and_field_sources_evaluated_once(self):
        # make() prints once: the iterable is evaluated once, not
        # once per element.
        r = run_prog("""
            for s in ["a", "b"] { println(s); }
            for n in make() { println(n); }
            val b: Box = Box { xs: [7, 8] };
            for n in b.xs { println(n); }
            var grid: [[i64; 2]; 2] = [[1, 2], [3, 4]];
            for row in grid { for n in row { println(n); } }
        """, pre="""
            struct Box { xs: [i64; 2] }
            fn make() -> [i64; 3] { println("make"); return [5, 6, 7]; }
        """)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split(),
                         ["a", "b", "make", "5", "6", "7", "7", "8",
                          "1", "2", "3", "4"])

    def test_break_continue_and_borrow_source(self):
        r = run_prog("""
            var xs: [i64; 5] = [1, 2, 3, 4, 5];
            for x in &xs {
                if x == 2 { continue; }
                if x == 4 { break; }
                println(x);
            }
            val r: &[i64; 5] = &xs;
            var total = 0;
            for x in r { total += x; }
            println(total);
        """)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split(), ["1", "3", "15"])

    def test_owned_elements_are_readable_views(self):
        r = run_prog("""
            var names: [str; 2] = ["kaity", "itsumi"];
            for name in names { println(name + "!"); }
            println(names[1]);
            var pts: [Point; 2] = [Point { x: 1 }, Point { x: 2 }];
            for p in pts { println(p.x); }
            println(pts[0].x);
        """, pre="struct Point { x: i64 }")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split(),
                         ["kaity!", "itsumi!", "itsumi", "1", "2", "1"])

    def test_nonstrict_aliasing_and_gc_churn(self):
        r = run_prog("""
            var names: [str; 3] = ["a", "b", "c"];
            for name in names { println(eat(name)); }
            println(names[2]);
            var junk = "";
            for i in 0..50000 { junk = "junk-" + strOf(i); }
            for name in names { println(name); }
            gcCollect();
            println(gcLive() < 100);
        """, directive="#nonstrict",
            pre='fn eat(s: str) -> str { return s; }')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split(),
                         ["a", "b", "c", "c", "a", "b", "c", "true"])

    def test_range_loop_unchanged(self):
        r = run_prog("""
            var total = 0;
            for i in 1..=4 { total += i; }
            println(total);
        """)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split(), ["10"])


class TestForeachStrictRules(unittest.TestCase):
    def assert_rejected(self, body, code, pre=""):
        r = check_prog(body, pre=pre)
        self.assertNotEqual(r.returncode, 0, body)
        self.assertIn(f"error[{code}]", r.stderr, r.stderr)

    def test_moving_owned_element_is_partial_move(self):
        self.assert_rejected(
            'var xs: [str; 1] = ["a"]; for x in xs { println(eat(x)); }',
            "E_MOVE", pre='fn eat(s: str) -> str { return s; }')
        self.assert_rejected(
            'var xs: [str; 1] = ["a"]; for x in xs { val y = x; println(y); }',
            "E_MOVE")

    def test_source_cannot_change_during_loop(self):
        self.assert_rejected(
            "var xs: [i64; 2] = [1, 2]; for x in xs { xs[0] = 9; }",
            "E_BORROW")
        self.assert_rejected(
            "var xs: [i64; 2] = [1, 2]; for x in xs { eat(xs); }",
            "E_MOVE", pre="fn eat(a: [i64; 2]) { }")
        self.assert_rejected(
            "var xs: [i64; 2] = [1, 2]; for x in xs { bump(&mut xs); }",
            "E_BORROW", pre="fn bump(a: &mut [i64; 2]) { }")

    def test_loop_var_is_immutable(self):
        self.assert_rejected(
            "var xs: [i64; 1] = [1]; for x in xs { x = 2; }",
            "E_IMMUTABLE")
        self.assert_rejected(
            "var xs: [i64; 1] = [1]; for i, x in xs { i = 2; }",
            "E_IMMUTABLE")

    def test_non_array_iterable_is_pointed_type_error(self):
        src = "#strict\nfn main() {\n    for x in 10 { println(x); }\n}\n"
        r = run_src(src, "check", "--json")
        self.assertNotEqual(r.returncode, 0)
        diag = json.loads(r.stdout)["diagnostics"][0]
        self.assertEqual(diag["code"], "E_TYPE")
        self.assertEqual(diag["line"], 3)
        self.assertIn("array", diag["expected"])
        self.assertEqual(diag["got"], "i64")
        self.assertIn("0..10", diag["hint"])
        self.assert_rejected('for c in "ab" { println(c); }', "E_TYPE")

    def test_index_form_needs_array_and_distinct_names(self):
        self.assert_rejected("for i, x in 0..3 { println(x); }", "E_PARSE")
        self.assert_rejected(
            "var xs: [i64; 1] = [1]; for x, x in xs { println(x); }",
            "E_REDECLARE")

    def test_fmt_keeps_foreach(self):
        src = ("#strict\nfn main() {\n"
               "    var xs: [i64; 2] = [1, 2]\n"
               "    for i, x in xs {\n"
               "        println(x)\n"
               "    }\n"
               "}\n")
        r = run_src(src, "fmt", "--check")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
