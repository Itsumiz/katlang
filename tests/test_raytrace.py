#!/usr/bin/env python3
"""Raytracer example: native PPM checksum + WASM pixel-identical."""
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]
SRC = os.path.join(ROOT, "examples", "raytrace.kat")
# 160x120 AA1, md5 of the ASCII PPM (deterministic scene, no RNG).
EXPECTED_MD5 = "e26f142af47d6fc848fd4d55b4167597"


class Raytrace(unittest.TestCase):
    def test_native_checksum(self):
        with tempfile.TemporaryDirectory() as td:
            exe = os.path.join(td, "raytrace")
            r = subprocess.run(KATC + ["build", SRC, "-o", exe],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run([exe, "160", "120", "1"],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(r.stdout.startswith("P3\n160 120\n255\n"))
            self.assertEqual(
                hashlib.md5(r.stdout.encode()).hexdigest(), EXPECTED_MD5)

    @unittest.skipUnless(shutil.which("clang") and shutil.which("node"),
                         "needs clang + node")
    def test_wasm_matches_native(self):
        # WASM has no CLI args (stubbed), so build a copy whose
        # defaults are the test size.
        with open(SRC, encoding="utf-8") as f:
            src = f.read()
        src = (src.replace("var width: i64 = 480", "var width: i64 = 160")
                  .replace("var height: i64 = 360", "var height: i64 = 120")
                  .replace("var aa: i64 = 2", "var aa: i64 = 1"))
        with tempfile.TemporaryDirectory() as td:
            kat = os.path.join(td, "raytrace.kat")
            wasm = os.path.join(td, "raytrace.wasm")
            with open(kat, "w", encoding="utf-8") as f:
                f.write(src)
            r = subprocess.run(
                KATC + ["build", kat, "--target", "wasm", "-o", wasm],
                capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run(
                ["node", os.path.join(ROOT, "examples", "run_wasm.mjs"), wasm],
                capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            # eprintln lands on stdout under WASM; strip timing line.
            ppm = r.stdout[:r.stdout.rindex("\nkat raytrace") + 1]
            self.assertEqual(
                hashlib.md5(ppm.encode()).hexdigest(), EXPECTED_MD5)


if __name__ == "__main__":
    unittest.main()
