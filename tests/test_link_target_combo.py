# Regression: --link / KAT_LINK / --static with --target c|wasm were
# silently dropped (exit 0, artifact built without the requested
# library / not static). They only reach the native linker, so the
# combination is now a pointed E_TOOLCHAIN and nothing is written.
import json, os, pathlib, shutil, subprocess, sys, tempfile, unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
KATC = [sys.executable, str(ROOT / "katc.py")]
SRC = 'fn main() {\n    println("hi");\n}\n'

class LinkTargetCombo(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        pathlib.Path(self.dir, "a.kat").write_text(SRC)

    def run_katc(self, args, **env):
        e = dict(os.environ)
        e.pop("KAT_LINK", None)
        e.update(env)
        return subprocess.run(KATC + args, cwd=self.dir, env=e,
                              capture_output=True, text=True)

    def assert_refused(self, args, needle, **env):
        r = self.run_katc(args, **env)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("E_TOOLCHAIN", r.stderr)
        self.assertIn(needle, r.stderr)
        self.assertIn("silently dropped", r.stderr)
        return r

    def test_wasm_link_refused_nothing_written(self):
        self.assert_refused(
            ["build", "a.kat", "--target", "wasm",
             "--link", "sqlite3", "-o", "a.wasm"], "--link sqlite3")
        self.assertFalse(os.path.exists(os.path.join(self.dir, "a.wasm")))

    def test_c_link_and_static_refused(self):
        self.assert_refused(
            ["build", "a.kat", "--target", "c",
             "--link", "m", "-o", "a.c"], "--link m")
        self.assert_refused(
            ["build", "a.kat", "--target", "c",
             "--static", "-o", "a.c"], "--static")
        self.assertFalse(os.path.exists(os.path.join(self.dir, "a.c")))

    def test_wasm_static_and_kat_link_env_refused(self):
        self.assert_refused(
            ["build", "a.kat", "--target", "wasm",
             "--static", "-o", "a.wasm"], "--static")
        self.assert_refused(
            ["build", "a.kat", "--target", "wasm", "-o", "a.wasm"],
            "KAT_LINK=sqlite3", KAT_LINK="sqlite3")

    def test_json_diagnostic(self):
        r = self.run_katc(["build", "a.kat", "--target", "wasm",
                           "--link", "m", "-o", "a.wasm", "--json"])
        self.assertNotEqual(r.returncode, 0)
        diag = json.loads(r.stdout)["diagnostics"][0]
        self.assertEqual(diag["code"], "E_TOOLCHAIN")
        self.assertIn("--link m", diag["message"])

    def test_plain_wasm_and_c_still_build(self):
        for target, out in (("wasm", "a.wasm"), ("c", "a.c")):
            r = self.run_katc(["build", "a.kat", "--target", target,
                               "-o", out])
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(os.path.exists(os.path.join(self.dir, out)))

    def test_native_link_still_builds(self):
        r = self.run_katc(["build", "a.kat", "--link", "m", "-o", "a"])
        self.assertEqual(r.returncode, 0, r.stderr)
        out = subprocess.run([os.path.join(self.dir, "a")],
                             capture_output=True, text=True)
        self.assertEqual(out.stdout.strip(), "hi")

if __name__ == "__main__":
    unittest.main()
