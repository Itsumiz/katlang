#!/usr/bin/env python3
"""Runtime-safety regressions: integer div/mod by zero and INT64_MIN/-1
panic cleanly (exit 101, message on stderr) instead of SIGFPE/UB, array
indexing is bounds-checked, i64 arithmetic wraps deterministically
instead of signed-overflow UB, oversized literals are compile errors
with spans, and #strict rejects partial moves out of fields/elements.
python3 -m unittest tests.test_runtime_safety -v
"""
import os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]
MAX = "9223372036854775807"
MIN = "-9223372036854775808"


def run_src(src, cmd="run"):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as f:
            f.write(src)
        return subprocess.run(KATC + [cmd, path], capture_output=True,
                              text=True, timeout=60)


class Safety(unittest.TestCase):
    def assert_panic(self, src, needle):
        r = run_src(src)
        self.assertEqual(r.returncode, 101, f"{src}\n{r.stdout}\n{r.stderr}")
        self.assertIn("kat: panic:", r.stderr)
        self.assertIn(needle, r.stderr)
        return r

    def assert_run(self, src, expected):
        r = run_src(src)
        self.assertEqual(r.returncode, 0, f"{src}\n{r.stdout}\n{r.stderr}")
        self.assertEqual(r.stdout.strip(), expected)
        return r

    def assert_check_error(self, src, needle):
        r = run_src(src, cmd="check")
        self.assertNotEqual(r.returncode, 0, f"expected error: {src}")
        self.assertIn(needle, r.stderr)
        return r

    def test_div_mod_by_zero_panic(self):
        self.assert_panic(
            "#strict\nfn main() { println(1); var z = 0; println(1 / z); }",
            "division by zero")
        self.assert_panic(
            "#nonstrict\nfn main() { var z = 0; println(1 % z); }",
            "modulo by zero")
        self.assert_panic(
            "#strict\nfn main() { var x = 10; var z = 0; x /= z; }",
            "division by zero")
        self.assert_panic(
            "#strict\nfn main() { var x = 10; var z = 0; x %= z; }",
            "modulo by zero")

    def test_int_min_div_neg_one_panics(self):
        self.assert_panic(
            f"#strict\nfn main() {{ var x = {MIN}; var y = 0 - 1;"
            " println(x / y); }", "overflow")
        self.assert_panic(
            f"#strict\nfn main() {{ var x = {MIN}; var y = 0 - 1;"
            " println(x % y); }", "overflow")

    def test_normal_div_mod_and_float_div_zero(self):
        self.assert_run(
            "#strict\nfn main() { println(7 / 2); println(7 % 2);"
            " println(0 - 7 / 2); }", "3\n1\n-3")
        r = run_src("#strict\nfn main() { var z = 0.0; println(1.0 / z); }")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("inf", r.stdout)

    def test_array_bounds_checked(self):
        self.assert_panic(
            "#strict\nfn main() { var xs: [i64; 3] = [1, 2, 3];"
            " var i = 3; println(xs[i]); }", "index 3 out of bounds")
        self.assert_panic(
            "#strict\nfn main() { var xs: [i64; 3] = [1, 2, 3];"
            " var i = 0 - 1; println(xs[i]); }", "index -1 out of bounds")
        self.assert_panic(
            "#strict\nfn main() { var xs: [i64; 3] = [1, 2, 3];"
            " var i = 9; xs[i] = 7; }", "index 9 out of bounds")
        self.assert_run(
            "#strict\nfn main() { var xs: [i64; 3] = [1, 2, 3];"
            " xs[1] += 10; println(xs[0] + xs[1] + xs[2]); }", "16")

    def test_i64_arithmetic_wraps_not_ub(self):
        self.assert_run(
            f"#strict\nfn main() {{ var x = {MAX}; println(x + 1); }}",
            MIN)
        self.assert_run(
            f"#strict\nfn main() {{ var x = {MIN}; println(0 - x);"
            " println(-x); x -= 1; println(x); }",
            f"{MIN}\n{MIN}\n{MAX}")
        self.assert_run(
            f"#strict\nfn main() {{ var x = {MAX}; x *= 2; println(x); }}",
            "-2")

    def test_for_inclusive_at_int_max_terminates(self):
        self.assert_run(
            f"#strict\nfn main() {{ var n = 0;"
            f" for i in {MAX} - 1..={MAX} {{ n += 1; }}"
            " println(n); }", "2")

    def test_oversized_literals_are_compile_errors(self):
        r = self.assert_check_error(
            "#strict\nfn main() { println(9223372036854775808); }",
            "out of range for i64")
        self.assertIn("E_LITERAL", r.stderr)
        self.assert_check_error(
            "#strict\nfn main() { println(99999999999999999999999999); }",
            "out of range for i64")
        self.assert_check_error(
            "#strict\nfn main() { println(1.0e999); }",
            "out of range for f64")
        self.assert_check_error(
            "#strict\nfn main() { var xs: [i64; 0] = [1]; }",
            "array size")
        self.assert_check_error(
            "#strict\nfn main() { var xs: [i64; 99999999999999999999]"
            " = [1]; }", "array size")

    def test_int_min_literal_ok(self):
        self.assert_run(f"#strict\nfn main() {{ println({MIN}); }}", MIN)
        self.assert_run(f"#strict\nfn main() {{ println({MAX}); }}", MAX)

    def test_partial_move_rejected_in_strict(self):
        self.assert_check_error(
            "#strict\nstruct P { name: str, n: i64 }\n"
            "fn eat(s: str) { println(s); }\n"
            "fn main() { var p = P { name: \"hi\", n: 1 };"
            " eat(p.name); eat(p.name); }", "partial move")
        self.assert_check_error(
            "#strict\nfn eat(s: str) { println(s); }\n"
            "fn main() { var xs: [str; 2] = [\"a\", \"b\"];"
            " eat(xs[0]); }", "partial move")
        # Copy fields and reading (not moving) a field stay legal.
        self.assert_run(
            "#strict\nstruct P { name: str, n: i64 }\n"
            "fn main() { var p = P { name: \"hi\", n: 41 };"
            " println(p.name); println(p.name);"
            " println(p.n + 1); }", "hi\nhi\n42")

    def test_partial_move_allowed_in_nonstrict(self):
        self.assert_run(
            "#nonstrict\nstruct P { name: str, n: i64 }\n"
            "fn eat(s: str) { println(s); }\n"
            "fn main() { var p = P { name: \"hi\", n: 1 };"
            " eat(p.name); eat(p.name); }", "hi\nhi")

    def test_compound_assign_type_narrowing_rejected(self):
        self.assert_check_error(
            "#strict\nfn main() { var x = 1; x += 1.5; println(x); }",
            "cannot assign f64 to i64")
        self.assert_run(
            "#strict\nfn main() { var x = 1.5; x += 1; println(x); }",
            "2.5")

    def test_stdlib_bounds_and_overflow(self):
        self.assert_run(
            "#strict\nfn main() { println(byteAt(\"abc\", 99));"
            " println(byteAt(\"abc\", 1));"
            " println(substring(\"abc\", 1, 9223372036854775807)); }",
            "0\n98\nbc")
        self.assert_run(
            "#strict\nfn main() {"
            " println(parseI64(\"99999999999999999999999\"));"
            " println(parseI64(\"-99999999999999999999999\")); }",
            f"{MAX}\n{MIN}")
        r = run_src(
            f"#strict\nfn main() {{ var v = randomI64({MIN}, {MAX});"
            " println(\"ok\"); }")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "ok")


if __name__ == "__main__":
    unittest.main()
