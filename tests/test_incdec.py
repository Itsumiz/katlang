#!/usr/bin/env python3
"""++/-- statements (Go-style: postfix only, no value). Desugar to
+= 1 / -= 1, so borrow rules, val immutability, &mut write-through,
defer, and codegen are the compound-assignment ones; diagnostics
name ++/-- themselves. Expression position and prefix form are
pointed parse errors.
python3 -m unittest tests.test_incdec -v
"""
import os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]


def run_src(src, cmd="run"):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as f:
            f.write(src)
        return subprocess.run(KATC + [cmd, path],
                              capture_output=True, timeout=60)


class IncDec(unittest.TestCase):
    def assert_run(self, src, expected):
        r = run_src(src)
        self.assertEqual(r.returncode, 0,
                         f"{src}\n{r.stdout!r}\n{r.stderr!r}")
        self.assertEqual(r.stdout.decode("utf-8").strip(), expected)

    def assert_err(self, src, needle):
        r = run_src(src)
        self.assertNotEqual(r.returncode, 0, f"{src}\n{r.stdout!r}")
        self.assertIn(needle, r.stderr.decode("utf-8"))

    def test_basic_i64(self):
        self.assert_run(
            "#strict\nfn main() { var i = 0; i++; i++; i--; "
            "println(i); }", "1")

    def test_f64_steps_by_one(self):
        self.assert_run(
            "#strict\nfn main() { var x: f64 = 1.5; x++; println(x); "
            "x--; x--; println(x); }", "2.5\n0.5")

    def test_field_and_index_targets(self):
        self.assert_run(
            "#strict\nstruct P { x: i64 }\n"
            "fn main() { var p = P{x: 1}; p.x++; "
            "var a = [10, 20]; a[1]--; println(p.x); "
            "println(a[1]); }", "2\n19")

    def test_while_loop_counter(self):
        self.assert_run(
            "#strict\nfn main() { var i = 0; var s = 0; "
            "while i < 5 { s += i; i++; } println(s); }", "10")

    def test_mut_ref_write_through(self):
        self.assert_run(
            "#strict\nfn bump(r: &mut i64) { r++; }\n"
            "fn main() { var i = 41; bump(&mut i); println(i); }",
            "42")

    def test_defer_incdec(self):
        self.assert_run(
            "#strict\nfn main() { var i = 0; "
            "{ defer i++; println(i); } println(i); }", "0\n1")

    def test_match_arm_statement(self):
        self.assert_run(
            "#strict\nfn main() { var i = 0; "
            "match i { 0 => i++; _ => i--; } println(i); }", "1")

    def test_nonstrict(self):
        self.assert_run(
            "#nonstrict\nfn main() { var i = 0; i++; println(i); }",
            "1")

    def test_val_is_immutable(self):
        self.assert_err(
            "#strict\nfn main() { val x = 1; x++; println(x); }",
            "val (immutable)")

    def test_bool_and_str_rejected_by_name(self):
        self.assert_err(
            "#strict\nfn main() { var b = true; b++; println(b); }",
            "'++' needs a number, got bool")
        self.assert_err(
            '#strict\nfn main() { var s: str = "a"; s--; '
            "println(s); }",
            "'--' needs a number, got str")

    def test_expression_position_rejected(self):
        self.assert_err(
            "#strict\nfn main() { var i = 0; println(i++); }",
            "'++' is a statement, not an expression")
        self.assert_err(
            "#strict\nfn main() { var i = 0; var j = i++ + 1; "
            "println(j); }",
            "'++' is a statement, not an expression")

    def test_prefix_rejected(self):
        self.assert_err(
            "#strict\nfn main() { var i = 0; ++i; println(i); }",
            "prefix '++' does not exist in Kat")

    def test_borrowed_owner_rejected(self):
        # Same rule as i += 1 while borrowed: the desugar inherits it.
        self.assert_err(
            "#strict\nfn show(r: &i64) { println(r); }\n"
            "fn main() { var i = 0; val r = &i; i++; show(r); }",
            "while it is borrowed")

    def test_fmt_keeps_incdec_tight(self):
        r = run_src("#strict\nfn main() {\nvar i = 0;\ni ++ ;\n"
                    "println(i);\n}\n", cmd="fmt")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("i++\n", r.stdout.decode("utf-8"))


if __name__ == "__main__":
    unittest.main()
