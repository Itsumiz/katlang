# Regression: KAT_PORTABLE=0 / KAT_DEBUG_ICE=0 still counted as ON
# (any non-empty string was truthy), so explicitly disabling portable
# mode silently kept the slower, non-native binary. Boolean env
# switches now parse 0/false/no/off as off, 1/true/yes/on as on, and
# reject anything else with a pointed E_TOOLCHAIN.
import os, pathlib, shutil, subprocess, sys, tempfile, unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
KATC = [sys.executable, str(ROOT / "katc.py")]
SRC = 'fn main() {\n    println("hi");\n}\n'

class EnvFlags(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        pathlib.Path(self.dir, "a.kat").write_text(SRC)
        # Wrapper "compiler" that logs its argv, then delegates.
        real = shutil.which("clang") or shutil.which("gcc") or shutil.which("cc")
        self.log = os.path.join(self.dir, "cc.log")
        wrap = pathlib.Path(self.dir, "wrapcc")
        wrap.write_text(f'#!/bin/sh\necho "$@" >> {self.log}\nexec {real} "$@"\n')
        wrap.chmod(0o755)
        self.wrap = str(wrap)

    def build(self, **env):
        e = dict(os.environ, KAT_CC=self.wrap)
        e.pop("KAT_PORTABLE", None); e.pop("KAT_DEBUG_ICE", None)
        e.update(env)
        if os.path.exists(self.log): os.remove(self.log)
        r = subprocess.run(KATC + ["build", "a.kat", "-o", "a"],
                           cwd=self.dir, env=e, capture_output=True, text=True)
        log = pathlib.Path(self.log).read_text() if os.path.exists(self.log) else ""
        return r, log

    def test_portable_off_values_keep_native(self):
        for v in ("0", "false", "no", "off", "FALSE", ""):
            r, log = self.build(KAT_PORTABLE=v)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("-march=native", log, f"KAT_PORTABLE={v!r}")

    def test_portable_on_values_drop_native(self):
        for v in ("1", "true", "yes", "on"):
            r, log = self.build(KAT_PORTABLE=v)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertNotIn("-march=native", log, f"KAT_PORTABLE={v!r}")

    def test_bad_value_is_pointed_error(self):
        r, log = self.build(KAT_PORTABLE="maybe")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("E_TOOLCHAIN", r.stderr)
        self.assertIn("KAT_PORTABLE='maybe'", r.stderr)
        self.assertEqual(log, "")  # nothing compiled on a guess

    def test_debug_ice_bad_value_is_pointed_error(self):
        # Only consulted when cc fails; force failure via bad --link.
        e = dict(os.environ, KAT_DEBUG_ICE="2")
        r = subprocess.run(KATC + ["build", "a.kat", "-o", "a",
                                   "--link", "nosuchlibxyz"],
                           cwd=self.dir, env=e, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("E_TOOLCHAIN", r.stderr)
        self.assertIn("KAT_DEBUG_ICE='2'", r.stderr)

if __name__ == "__main__":
    unittest.main()
