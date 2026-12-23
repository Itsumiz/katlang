#!/usr/bin/env python3
"""Literal syntax parity (2026-12-22 loop): C++/Kotlin/Go-style numeric
literals (hex/binary/octal, digit-separating underscores, exponent
floats without a decimal point) and strict string escapes. Before this
round `0x10`, `1_000` and `1e20` were confusing parse errors and an
unknown escape like \\q was silently dropped to `q`.
python3 -m unittest tests.test_literals -v
"""
import os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]


def run_src(src, cmd="run"):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as f:
            f.write(src)
        return subprocess.run(KATC + [cmd, path], capture_output=True,
                              text=True, timeout=60)


class Literals(unittest.TestCase):
    def assert_run(self, src, expected):
        r = run_src(src)
        self.assertEqual(r.returncode, 0, f"{src}\n{r.stdout}\n{r.stderr}")
        self.assertEqual(r.stdout.strip(), expected)
        return r

    def assert_error(self, src, needle):
        r = run_src(src, cmd="check")
        self.assertNotEqual(r.returncode, 0, f"expected error: {src}")
        self.assertIn(needle, r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        return r

    # -- integer bases + underscores ------------------------------------
    def test_hex_binary_octal(self):
        self.assert_run(
            "#strict\nfn main() { println(0xFF); println(0X10);"
            " println(0b1010); println(0o17); }",
            "255\n16\n10\n15")

    def test_underscores_between_digits(self):
        self.assert_run(
            "#strict\nfn main() { println(1_000_000);"
            " println(0xFF_FF); println(0b1111_0000); }",
            "1000000\n65535\n240")

    def test_leading_zero_is_decimal_not_octal(self):
        # Kat has no legacy octal: 010 is ten, and codegen must not hand
        # C an octal literal (which would silently make it eight).
        self.assert_run("#strict\nfn main() { println(010); }", "10")

    def test_hex_int64_min_and_overflow(self):
        self.assert_run(
            "#strict\nfn main() { println(-0x8000_0000_0000_0000); }",
            "-9223372036854775808")
        self.assert_error(
            "#strict\nfn main() { println(0x8000_0000_0000_0000); }",
            "E_LITERAL")
        self.assert_error(
            "#strict\nfn main() { println(0xFFFF_FFFF_FFFF_FFFF); }",
            "E_LITERAL")

    def test_array_size_accepts_hex(self):
        self.assert_run(
            "#strict\nfn main() { var xs: [i64; 0x3] = [7, 8, 9];"
            " println(xs[2]); }",
            "9")

    def test_malformed_numbers_are_literal_errors(self):
        for bad in ("0x", "0xG", "0b2", "0o8", "1__000", "1_", "1e",
                    "1e+", "12abc", "0x_FF"):
            with self.subTest(bad=bad):
                self.assert_error(
                    f"#strict\nfn main() {{ println({bad}); }}",
                    "malformed")

    def test_range_still_lexes_after_int(self):
        # 1..=3 must not be swallowed as a float / malformed number.
        self.assert_run(
            "#strict\nfn main() { var s = 0;"
            " for i in 1..=3 { s += i; } println(s); }",
            "6")

    # -- floats ----------------------------------------------------------
    def test_exponent_float_without_decimal_point(self):
        self.assert_run(
            "#strict\nfn main() { println(1e3); println(1.5e-2);"
            " println(2E2); }",
            "1000.0\n0.015\n200.0")

    def test_float_underscores(self):
        self.assert_run(
            "#strict\nfn main() { println(1_000.5); println(1e1_0); }",
            "1000.5\n1e+10")

    def test_float_overflow_still_literal_error(self):
        self.assert_error("#strict\nfn main() { println(1e999); }",
                          "E_LITERAL")

    # -- string escapes --------------------------------------------------
    def test_unknown_escape_rejected(self):
        self.assert_error(
            '#strict\nfn main() { println("a\\qb"); }', "unknown escape")

    def test_hex_and_unicode_escapes(self):
        self.assert_run(
            '#strict\nfn main() { println("\\x41\\u0042\\u{1F380}"); }',
            "AB\U0001F380")

    def test_bad_hex_escape_rejected(self):
        self.assert_error(
            '#strict\nfn main() { println("\\xZZ"); }', "escape")
        self.assert_error(
            '#strict\nfn main() { println("\\u{110000}"); }', "escape")
        self.assert_error(
            '#strict\nfn main() { println("\\uD800"); }', "escape")

    def test_known_escapes_still_work(self):
        self.assert_run(
            '#strict\nfn main() { print("a\\tb\\nc\\\\d\\"e"); println(""); }',
            'a\tb\nc\\d"e')


if __name__ == "__main__":
    unittest.main()
