"""Bitwise/shift operators (& | ^ << >> ~, compound forms) and
borrow-expression-as-value codegen (&x + 1 used to leak a raw C error).
Semantics: i64 two's-complement, Go-style precedence, shift counts
outside 0..=63 panic (exit 101) instead of C UB."""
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


def run_prog(body, directive="#strict"):
    return run_src(f"{directive}\nfn main() {{\n{body}\n}}\n", "run")


class TestBitwiseValues(unittest.TestCase):
    def test_basic_ops(self):
        r = run_prog("""
            println(6 & 3);
            println(6 | 3);
            println(6 ^ 3);
            println(~5);
            println(~0);
            println(1 << 10);
            println(256 >> 4);
            println(-8 >> 2);
            println(-1 >> 63);
            println(1 << 62);
        """)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split(),
                         ["2", "7", "5", "-6", "-1", "1024", "16",
                          "-2", "-1", "4611686018427387904"])

    def test_precedence_go_style(self):
        # & binds tighter than + and == (unlike C); | ^ bind like +;
        # shifts bind tighter than +.
        r = run_prog("""
            println(1 + 2 & 3);
            println(1 << 2 + 1);
            println(6 & 3 == 2);
            println(1 | 2 ^ 3 & 1);
            println(2 * 3 << 1);
        """)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split(),
                         ["3", "5", "true", "2", "12"])

    def test_compound_assign(self):
        r = run_prog("""
            var x = 0xF0;
            x &= 0x3C; println(x);
            x |= 0x03; println(x);
            x ^= 0xFF; println(x);
            x <<= 4; println(x);
            x >>= 2; println(x);
            var xs: [i64; 2] = [8, 9];
            xs[0] >>= 3; println(xs[0]);
        """)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split(),
                         ["48", "51", "204", "3264", "816", "1"])

    def test_nonstrict_and_borrow_operand(self):
        r = run_prog("""
            val x = 6;
            println(&x & 3);
            println(&x + 1);
            println(~&x);
            var y = 1;
            y += &x;
            println(y);
            println(&x);
        """)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split(), ["2", "7", "-7", "7", "6"])

    def test_shift_count_panics(self):
        for expr in ("1 << 64", "1 << -1", "8 >> 100", "8 >> -2"):
            r = run_prog(f"println({expr});")
            self.assertEqual(r.returncode, 101, (expr, r.stdout, r.stderr))
            self.assertIn(": shift count", r.stderr)

    def test_compound_shift_panics(self):
        r = run_prog("var x = 1; x <<= 64; println(x);")
        self.assertEqual(r.returncode, 101, r.stderr)
        self.assertIn("shift count", r.stderr)

    def test_type_errors_pointed(self):
        for body in ("println(1.5 & 2);", "println(true | false);",
                     "println(\"a\" ^ \"b\");", "println(~1.5);",
                     "println(~true);", "var x = 1.5; x &= 2;",
                     "var x = 1; x <<= 1.5;"):
            r = run_src(f"#strict\nfn main() {{ {body} }}\n",
                        "check", "--json")
            self.assertNotEqual(r.returncode, 0, body)
            diag = json.loads(r.stdout)["diagnostics"][0]
            self.assertEqual(diag["code"], "E_TYPE", (body, diag))
            self.assertIn("i64", diag["message"] + str(diag["expected"]))

    def test_fmt_spacing_and_idempotent(self):
        src = ("#strict\nfn main() {\n"
               "    var x = 6 & 3 | 8 ^ 1 << 2 >> 1\n"
               "    x &= ~3\n"
               "    x <<= 2\n"
               "    val y = 5\n"
               "    println(&y + x)\n"
               "}\n")
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "prog.kat")
            with open(p, "w") as f:
                f.write(src)
            r = subprocess.run([sys.executable, KATC, "fmt", p],
                               capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout, src)


if __name__ == "__main__":
    unittest.main()
