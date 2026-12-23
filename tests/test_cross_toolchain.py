import importlib.util
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
HELLO = "examples/hello.kat"

spec = importlib.util.spec_from_file_location("katc", ROOT / "katc.py")
katc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(katc)


def run(*args, env=None):
    return subprocess.run([sys.executable, str(ROOT / "katc.py"), *args],
                          cwd=ROOT, capture_output=True, text=True,
                          timeout=60, env={**os.environ, **(env or {})})


class CrossToolchainTest(unittest.TestCase):
    # Regression: a cross target without its sysroot/SDK (the normal
    # case on a plain Linux box) died in clang on the first system
    # header and katc reported E_ICE_CODEGEN -- "katc bug, report
    # it" -- for a missing toolchain piece. It must be E_TOOLCHAIN
    # naming the target/triple and the sysroot fix.

    def test_classifier_sysroot_signs(self):
        cases = [
            ("main.c:80:10: fatal error: 'stdio.h' file not found",
             "windows"),
            ("fatal error: 'bits/libc-header-start.h' file not found",
             "linux-arm64"),
            ("ld.lld: error: cannot find crt1.o", "macos-arm64"),
            ("clang: error: unable to find command: ld.lld",
             "windows-arm64"),
        ]
        for detail, target in cases:
            e = katc._classify_cc_failure(detail, target, "out")
            self.assertIsNotNone(e, detail)
            self.assertEqual(e.code, "E_TOOLCHAIN", detail)
            self.assertIn(target, str(e))
            self.assertIn("sysroot", e.hint)

    def test_classifier_keeps_real_ice(self):
        # A genuine codegen rejection on a native build stays ICE
        # (classifier returns None), and sysroot-looking text on a
        # native build is not relabeled cross-toolchain.
        self.assertIsNone(katc._classify_cc_failure(
            "main.c:5: error: expected ';'", "native", "out"))
        self.assertIsNone(katc._classify_cc_failure(
            "fatal error: 'stdio.h' file not found", "native", "out"))

    def test_cross_build_without_sysroot_is_toolchain_not_ice(self):
        with tempfile.TemporaryDirectory() as td:
            out = str(pathlib.Path(td) / "hi.exe")
            r = run("build", HELLO, "--target", "windows", "-o", out)
            if r.returncode == 0:
                self.skipTest("windows sysroot present; build works")
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("error[E_TOOLCHAIN]", r.stderr)
            self.assertIn("x86_64-pc-windows-gnu", r.stderr)
            self.assertNotIn("E_ICE_CODEGEN", r.stderr)
            self.assertNotIn("Traceback", r.stderr)

    def test_gcc_cross_and_wasm_need_clang_pointed(self):
        if not any(pathlib.Path(p, "gcc").exists()
                   for p in os.environ.get("PATH", "").split(":")):
            self.skipTest("no gcc")
        with tempfile.TemporaryDirectory() as td:
            out = str(pathlib.Path(td) / "hi.exe")
            for target in ("windows", "wasm"):
                r = run("build", HELLO, "--target", target, "-o", out,
                        env={"KAT_CC": "gcc"})
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn("error[E_TOOLCHAIN]", r.stderr)
                self.assertIn("needs clang", r.stderr)


if __name__ == "__main__":
    unittest.main()
