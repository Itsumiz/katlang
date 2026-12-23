"""FFI: extern fn declarations call C libraries directly.

extern fn puts(s: &str) -> i64;            -- symbol = Kat name
extern fn c_sqrt(x: f64) -> f64 = "sqrt";  -- aliased symbol
extern "sqrt" fn katSqrt(x: f64) -> f64;   -- prefix alias (canonical)
Link with katc build --link m (repeatable) or KAT_LINK=m,sqlite3.
Only C-ABI scalars cross: i64/f64/bool/str/&str in, + void out.
"""
import os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = os.path.join(ROOT, "katc.py")


class FfiCase(unittest.TestCase):
    def run_src(self, src, args=("run",), env=None):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "main.kat")
            with open(p, "w") as f:
                f.write(src)
            e = dict(os.environ, **(env or {}))
            return subprocess.run([sys.executable, KATC, *args, p],
                                  capture_output=True, text=True,
                                  timeout=60, cwd=d, env=e)


class TestFfi(FfiCase):
    def test_libc_puts_strlen(self):
        r = self.run_src("""
            #strict
            extern fn puts(s: &str) -> i64;
            extern fn strlen(s: &str) -> i64;
            fn main() {
                val hello: str = "ffi works";
                val _r: i64 = puts(&hello);
                println(strlen(&hello));
            }
        """)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["ffi works", "9"])

    def test_libm_alias_and_link_flag(self):
        r = self.run_src("""
            #strict
            extern fn c_sqrt(x: f64) -> f64 = "sqrt";
            extern fn c_pow(x: f64, y: f64) -> f64 = "pow";
            fn main() {
                println(c_sqrt(144.0));
                println(c_pow(2.0, 10.0));
            }
        """, args=("run", "--link", "m"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split(), ["12.0", "1024.0"])

    def test_prefix_alias_spelling(self):
        r = self.run_src("""
            #strict
            extern "sqrt" fn katSqrt(x: f64) -> f64;
            extern "pow" fn katPow(x: f64, y: f64) -> f64;
            fn main() {
                println(katSqrt(144.0));
                println(katPow(2.0, 10.0));
            }
        """, args=("run", "--link", "m"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split(), ["12.0", "1024.0"])

    def test_prefix_alias_bad_symbol_rejected(self):
        # Must be a pointed E_FFI at check time, never an ICE from
        # the C compiler rejecting the emitted __asm__ label.
        r = self.run_src("""
            #strict
            extern "not a symbol!" fn katSqrt(x: f64) -> f64;
            fn main() { println(katSqrt(16.0)); }
        """, args=("check",))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("E_FFI", r.stderr)
        self.assertIn("not a C identifier", r.stderr)
        self.assertNotIn("E_ICE", r.stderr)

    def test_double_alias_rejected(self):
        # Prefix + trailing alias used to silently bind the trailing
        # symbol (sqrt decl calling pow). Reject, pointed.
        r = self.run_src("""
            #strict
            extern "sqrt" fn katSqrt(x: f64) -> f64 = "pow";
            fn main() { println(katSqrt(16.0)); }
        """, args=("check",))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("E_FFI", r.stderr)
        self.assertIn("given twice", r.stderr)

    def test_kat_link_env(self):
        r = self.run_src("""
            #strict
            extern fn c_sqrt(x: f64) -> f64 = "sqrt";
            fn main() { println(c_sqrt(81.0)); }
        """, env={"KAT_LINK": "m"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "9.0")

    def test_struct_param_rejected(self):
        r = self.run_src("""
            #strict
            struct P { x: i64 }
            extern fn take(p: P) -> i64;
            fn main() { println(1); }
        """, args=("check",))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("E_FFI", r.stderr)

    def test_extern_main_rejected(self):
        r = self.run_src("""
            #strict
            extern fn main() -> i64;
        """, args=("check",))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("E_FFI", r.stderr)

    def test_no_unused_warnings_for_extern(self):
        r = self.run_src("""
            #strict
            extern fn puts(s: &str) -> i64;
            fn main() {
                val m: str = "x";
                val _r: i64 = puts(&m);
            }
        """, args=("check", "--deny-warnings"))
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
