import json, os, subprocess, sys, tempfile, textwrap, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]
def run(src, env=None):
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "main.kat")
        open(p, "w").write(textwrap.dedent(src))
        e = dict(os.environ); e.update(env or {})
        return subprocess.run(KATC + ["run", p], capture_output=True,
                              text=True, timeout=60, env=e)
class Round3(unittest.TestCase):
    def test_optional_surface_and_own_and_anyerror(self):
        r = run("""
        #strict
        fn find(x: i64) -> str? {
            if x > 0 { return Some("pos") }
            return None
        }
        fn Bot(token: own str) -> str { return token }
        fn main() ! AnyError {
            val a = find(1) else "none"
            val b = find(0) else "none"
            val c = Bot("tok")
            println("{a} {b} {c}")
        }
        """)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("pos none tok", r.stdout)
    def test_else_err_binding(self):
        r = run("""
        #strict
        fn readCfg(ok: bool) -> str ! str {
            if ok { return "cfg" }
            return Err("missing file")
        }
        fn main() {
            val a = readCfg(false) else err -> { println("err: {err}"); "default" }
            val b = readCfg(true) else err -> "fallback {err}"
            println("{a} {b}")
        }
        """)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("err: missing file", r.stdout)
        self.assertIn("default cfg", r.stdout)
    def test_try_crossing_points_at_else_fail(self):
        r = run("""
        #strict
        fn find() -> str? { return None }
        fn main() ! AnyError {
            val x = find()?
            println(x)
        }
        """)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("E_TRY", r.stderr)
        self.assertIn("else fail", r.stderr)
    def test_selective_import(self):
        with tempfile.TemporaryDirectory() as td:
            open(os.path.join(td, "lib.kat"), "w").write(
                "#strict\npub fn greet() -> str { return \"hi\" }\n"
                "pub fn secret() -> str { return \"shh\" }\n")
            open(os.path.join(td, "main.kat"), "w").write(
                "#strict\nimport \"lib.kat\": greet\n"
                "fn main() { println(greet()) }\n")
            r = subprocess.run(KATC + ["run", os.path.join(td, "main.kat")],
                               capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("hi", r.stdout)
    def test_explain_and_json_schema(self):
        r = subprocess.run(KATC + ["explain", "E_MOVE"],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("own", r.stdout)
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "main.kat")
            open(p, "w").write("#strict\nfn main() { val x: i64 = \"s\" }\n")
            r = subprocess.run(KATC + ["check", "--json", p],
                               capture_output=True, text=True, timeout=30)
            d = json.loads(r.stdout or r.stderr)
            d = d["diagnostics"][0]
            self.assertIn("primarySpan", d)
            self.assertIn("secondarySpans", d)
            self.assertIn("fixes", d)
if __name__ == "__main__":
    unittest.main()
