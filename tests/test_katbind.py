"""katbind: Kat uses real C++ libraries via a generated extern "C"
shim. Demo spec wraps std::vector/std::string/std::unordered_map."""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATBIND = os.path.join(ROOT, "katbind.py")
SPEC = os.path.join(ROOT, "examples", "cpp", "stdcxx.purr")
MAIN = os.path.join(ROOT, "examples", "cpp", "main.kat")


@unittest.skipUnless(shutil.which("g++") or shutil.which("clang++"),
                     "needs a C++ compiler")
class TestKatbind(unittest.TestCase):
    def test_stdcxx_demo_end_to_end(self):
        with tempfile.TemporaryDirectory() as d:
            # Copy demo into tmp so generated files don't dirty repo.
            spec = os.path.join(d, "stdcxx.purr")
            main = os.path.join(d, "main.kat")
            shutil.copy(SPEC, spec)
            shutil.copy(MAIN, main)
            out = os.path.join(d, "cpp-demo")
            r = subprocess.run(
                [sys.executable, KATBIND, "build", spec, main, "-o", out],
                capture_output=True, text=True, timeout=180, cwd=d)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            r = subprocess.run([out], capture_output=True, text=True,
                               timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("std::vector squares sum = 55", r.stdout)
            self.assertIn("hello from std::string, via Kat", r.stdout)
            self.assertIn("std::unordered_map[kaity] = 100", r.stdout)
            self.assertIn("std::hypot(3, 4) = 5.0", r.stdout)

    def test_exception_does_not_cross_boundary(self):
        with tempfile.TemporaryDirectory() as d:
            spec = os.path.join(d, "stdcxx.purr")
            shutil.copy(SPEC, spec)
            main = os.path.join(d, "main.kat")
            with open(main, "w") as f:
                f.write('#strict\nimport "stdcxx.kat";\n'
                        'fn main() {\n'
                        '    val v: i64 = intVecNew();\n'
                        '    defer intVecFree(v);\n'
                        '    println(intVecGet(v, 99));\n'
                        '    println("survived");\n}\n')
            out = os.path.join(d, "demo")
            r = subprocess.run(
                [sys.executable, KATBIND, "build", spec, main, "-o", out],
                capture_output=True, text=True, timeout=180, cwd=d)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            r = subprocess.run([out], capture_output=True, text=True,
                               timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("survived", r.stdout)
            self.assertIn("katbind: C++ exception", r.stderr)

    def test_bad_spec_pointed_error(self):
        with tempfile.TemporaryDirectory() as d:
            spec = os.path.join(d, "bad.purr")
            with open(spec, "w") as f:
                f.write("lib bad\nclass X = std::vector<int64_t>\n"
                        "  ctor new()\n")  # no dtor
            r = subprocess.run(
                [sys.executable, KATBIND, "gen", spec, "--out", d],
                capture_output=True, text=True, timeout=30, cwd=d)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("needs both ctor and dtor", r.stderr)


if __name__ == "__main__":
    unittest.main()
