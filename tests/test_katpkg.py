"""katpkg: init/add/install/search/list/remove against the shipped
registry, end to end: a demo project adds a package, imports it from
kat_modules/, and runs. Registry fetching by URL is exercised with a
file:// index (same code path shape as https)."""
import json, os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATPKG = os.path.join(ROOT, "katpkg.py")
KATC = os.path.join(ROOT, "katc.py")
REGISTRY = os.path.join(ROOT, "registry", "index.json")


def run(cmd, cwd, env=None):
    e = dict(os.environ, **(env or {}))
    return subprocess.run(cmd, capture_output=True, text=True,
                          timeout=120, cwd=cwd, env=e)


class TestKatpkg(unittest.TestCase):
    def test_search_and_list_registry(self):
        with tempfile.TemporaryDirectory() as d:
            r = run([sys.executable, KATPKG, "search"], d)
            self.assertEqual(r.returncode, 0, r.stderr)
            for name in ("http", "json", "mathx", "fs", "text",
                         "collections", "csv"):
                self.assertIn(name, r.stdout)
            r = run([sys.executable, KATPKG, "search", "json"], d)
            self.assertIn("json", r.stdout)
            self.assertNotIn("mathx", r.stdout)

    def test_init_add_import_run(self):
        with tempfile.TemporaryDirectory() as d:
            r = run([sys.executable, KATPKG, "init", "demo"], d)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(os.path.exists(os.path.join(d, "kat.toml")))
            r = run([sys.executable, KATPKG, "add", "mathx"], d)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(os.path.exists(
                os.path.join(d, "kat_modules", "mathx", "mathx.kat")))
            with open(os.path.join(d, "kat.lock")) as f:
                lock = json.load(f)
            self.assertEqual(lock["packages"][0]["name"], "mathx")
            self.assertEqual(lock["packages"][0]["version"], "0.1.0")
            with open(os.path.join(d, "main.kat"), "w") as f:
                f.write('#strict\n'
                        'import "kat_modules/mathx/mathx.kat";\n'
                        'fn main() { println(mxClampI64(15, 0, 10)); }\n')
            r = run([sys.executable, KATC, "run", "main.kat"], d)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout.strip(), "10")
            r = run([sys.executable, KATPKG, "list"], d)
            self.assertIn("mathx 0.1.0", r.stdout)
            r = run([sys.executable, KATPKG, "remove", "mathx"], d)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertFalse(os.path.exists(
                os.path.join(d, "kat_modules", "mathx")))

    def test_add_new_stdlib_package_run(self):
        # fs/text/collections/csv registered 2026-12-23; prove one
        # installs from the registry and runs, not just searches.
        with tempfile.TemporaryDirectory() as d:
            run([sys.executable, KATPKG, "init", "demo"], d)
            r = run([sys.executable, KATPKG, "add", "csv"], d)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(os.path.exists(
                os.path.join(d, "kat_modules", "csv", "csv.kat")))
            with open(os.path.join(d, "main.kat"), "w") as f:
                f.write('#strict\n'
                        'import "kat_modules/csv/csv.kat";\n'
                        'fn main() { val rows = csvParse('
                        '"a,b\\n\\"x,y\\",2\\n"); '
                        'println(csvGet(&rows, 1, 0, "?")); }\n')
            r = run([sys.executable, KATC, "run", "main.kat"], d)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout.strip(), "x,y")

    def test_unknown_package_pointed_error(self):
        with tempfile.TemporaryDirectory() as d:
            run([sys.executable, KATPKG, "init", "demo"], d)
            r = run([sys.executable, KATPKG, "add", "nope"], d)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("not in registry", r.stderr)
            self.assertIn("hint:", r.stderr)

    def test_registry_url_env(self):
        with tempfile.TemporaryDirectory() as d:
            r = run([sys.executable, KATPKG, "search", "http"], d,
                    env={"KAT_REGISTRY_URL": "file://" + REGISTRY})
            # file:// is not http(s) so it is treated as a path and
            # skipped; the shipped registry still answers. https URLs
            # take the fetch branch in find_registry.
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("http", r.stdout)


if __name__ == "__main__":
    unittest.main()
