"""Math/conversion builtins: floor/ceil/round/trunc, toI64/toF64,
min/max. round is half-away-from-zero on every target (not WASM
f64.nearest banker's), toI64 saturates (NaN -> 0, clamp to i64
range, truncate toward zero), min/max propagate NaN."""
import os, shutil, subprocess, sys, tempfile, unittest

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


class TestRounding(unittest.TestCase):
    def test_floor_ceil_trunc(self):
        r = run_prog("""
            println(floor(1.7)); println(floor(-1.2));
            println(ceil(1.2)); println(ceil(-1.7));
            println(trunc(1.9)); println(trunc(-1.9));
            println(floor(5)); println(ceil(-3));
        """)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split(),
                         ["1.0", "-2.0", "2.0", "-1.0",
                          "1.0", "-1.0", "5.0", "-3.0"])

    def test_round_half_away_from_zero(self):
        r = run_prog("""
            println(round(2.5)); println(round(-2.5));
            println(round(2.4)); println(round(-2.6));
            println(round(0.5)); println(round(-0.5));
            println(round(1e20));
        """)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split(),
                         ["3.0", "-3.0", "2.0", "-3.0",
                          "1.0", "-1.0", "1e+20"])


class TestConversion(unittest.TestCase):
    def test_to_i64_truncates_and_saturates(self):
        r = run_prog("""
            println(toI64(3.99)); println(toI64(-3.99));
            println(toI64(1e30)); println(toI64(-1e30));
            println(toI64(0.0 / 0.0));
            println(toI64(9223372036854775807.0));
            println(toI64(-9223372036854775808.0));
            println(toI64(42));
        """)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split(),
                         ["3", "-3",
                          "9223372036854775807", "-9223372036854775808",
                          "0",
                          "9223372036854775807", "-9223372036854775808",
                          "42"])

    def test_to_f64(self):
        r = run_prog("""
            println(toF64(7) / 2.0);
            println(toF64(2.5));
            val n: i64 = toI64(floor(9.9));
            println(n + 1);
        """)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split(), ["3.5", "2.5", "10"])


class TestMinMax(unittest.TestCase):
    def test_min_max(self):
        r = run_prog("""
            println(min(3, 9)); println(max(3, 9));
            println(min(2.5, 2)); println(max(2, 2.5));
            println(min(-1.5, -2.5)); println(max(-1, -2));
            println(min(0.0 / 0.0, 1.0));
            println(max(1.0, 0.0 / 0.0));
        """)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split(),
                         ["3", "9", "2.0", "2.5",
                          "-2.5", "-1", "nan", "nan"])

    def test_borrowed_arg_and_interpolation(self):
        r = run_prog("""
            var x: f64 = 4.6;
            println(round(&x));
            println("{floor(9.9)} {min(1, 2)}");
        """)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split(), ["5.0", "9.0", "1"])


class TestMathErrors(unittest.TestCase):
    def test_type_errors_pointed(self):
        for src, frag in [
                ('println(floor("x"));', "floor needs a number, got str"),
                ('println(toI64(true));', "toI64 needs a number, got bool"),
                ('println(min(1, "x"));', "min needs numbers, got str"),
                ('println(max(1));', "max takes 2 arguments"),
                ('println(ceil(1.0, 2.0));', "ceil takes 1 argument")]:
            r = run_prog(src)
            self.assertNotEqual(r.returncode, 0, src)
            self.assertIn(frag, r.stderr, src)

    def test_nonstrict_too(self):
        r = run_prog("println(toI64(2.9) + max(1, 5));", "#nonstrict")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split(), ["7"])


@unittest.skipUnless(shutil.which("node") and shutil.which("clang"),
                     "needs node + clang for wasm")
class TestMathWasm(unittest.TestCase):
    def test_wasm_matches_native(self):
        src = ("#strict\nfn main() {\n"
               "    println(round(2.5)); println(round(-2.5));\n"
               "    println(floor(-1.2)); println(ceil(1.2));\n"
               "    println(toI64(1e30)); println(toI64(0.0 / 0.0));\n"
               "    println(min(2.5, 2)); println(max(3, 9));\n}\n")
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "prog.kat")
            w = os.path.join(d, "prog.wasm")
            with open(p, "w") as f:
                f.write(src)
            r = subprocess.run([sys.executable, KATC, "build", p,
                                "--target", "wasm", "-o", w],
                               capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            harness = os.path.join(ROOT, "examples", "run_wasm.mjs")
            r = subprocess.run(["node", harness, w],
                               capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout.split(),
                             ["3.0", "-3.0", "-2.0", "2.0",
                              "9223372036854775807", "0", "2.0", "9"])


if __name__ == "__main__":
    unittest.main()
