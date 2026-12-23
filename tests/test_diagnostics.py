#!/usr/bin/env python3
"""Diagnostics + formatter tests: exact spans, expected/got/hint,
--json for AI/editors, katc fmt (idempotent, comment-preserving)."""
import json, os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

def kat(src, *args):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as f: f.write(src)
        return subprocess.run(KATC + list(args) + [path],
                              capture_output=True, text=True), path

class HumanDiagnostics(unittest.TestCase):
    def test_type_mismatch_points_at_initializer(self):
        r, path = kat('#strict\nfn main() {\n    val n: i64 = "nope";\n}\n', "check")
        self.assertEqual(r.returncode, 1)
        self.assertIn(f"--> {path}:3:18", r.stderr)
        self.assertIn('    val n: i64 = "nope";', r.stderr)
        self.assertIn("^^^^^^", r.stderr)  # whole string literal underlined
        self.assertIn("expected: i64", r.stderr)
        self.assertIn("got:      str", r.stderr)
        self.assertIn("hint:", r.stderr)
        self.assertIn("error[E_TYPE]", r.stderr)

    def test_parse_error_expected_got(self):
        # Semicolons are optional now; use a genuinely missing token.
        r, _ = kat('#strict\nfn main() {\n    val n: i64 = ;\n}\n', "check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("expected: an expression", r.stderr)
        self.assertIn("got:      ;", r.stderr)
        self.assertIn(":3:18", r.stderr)

    def test_unknown_name_suggests(self):
        r, _ = kat('#strict\nfn main() {\n    val count: i64 = 1;\n    println(cuont);\n}\n', "check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("unknown name 'cuont'", r.stderr)
        self.assertIn("did you mean 'count'?", r.stderr)
        self.assertIn("^^^^^", r.stderr)

    def test_use_after_move_span_and_hint(self):
        r, _ = kat('#strict\nfn eat(s: str) { println(s); }\n'
                   'fn main() { val s: str = "x"; eat(s); println(s); }\n', "check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("error[E_MOVE]", r.stderr)
        self.assertIn("use of moved value 's'", r.stderr)
        self.assertIn("hint:", r.stderr)
        self.assertIn(":3:", r.stderr)

    def test_condition_must_be_bool(self):
        r, _ = kat('#strict\nfn main() { if 1 { println("x"); } }\n', "check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("expected: bool", r.stderr)
        self.assertIn("got:      i64", r.stderr)

    def test_missing_file(self):
        r = subprocess.run(KATC + ["check", "/nonexistent/nope.kat"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("E_IO", r.stderr)
        self.assertIn("hint:", r.stderr)

class JsonDiagnostics(unittest.TestCase):
    def test_json_error_schema(self):
        r, path = kat('#strict\nfn main() {\n    val n: i64 = "nope";\n}\n',
                      "check", "--json")
        self.assertEqual(r.returncode, 1)
        payload = json.loads(r.stdout)
        self.assertFalse(payload["ok"])
        d = payload["diagnostics"][0]
        self.assertEqual(d["code"], "E_TYPE")
        self.assertEqual((d["line"], d["column"], d["end_column"]), (3, 18, 24))
        self.assertEqual(d["expected"], "i64")
        self.assertEqual(d["got"], "str")
        self.assertTrue(d["hint"])
        self.assertIn('"nope"', d["source_line"])
        self.assertEqual(d["file"], path)

    def test_json_ok(self):
        r, _ = kat('#strict\nfn main() { println("hi"); }\n', "check", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        payload = json.loads(r.stdout)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["strict"])
        self.assertEqual(payload["diagnostics"], [])

    def test_json_build_error(self):
        r, _ = kat('#strict\nfn main() { println(nope); }\n', "build", "--json")
        self.assertEqual(r.returncode, 1)
        self.assertFalse(json.loads(r.stdout)["ok"])

class Formatter(unittest.TestCase):
    MESSY = ('#strict\nfn main( ){var x =1+2*3;if x>5{println("big {x}");}'
             'else{println( "small" );}// keep me\n'
             'var s: str="a"+"b";println(s);}\n')

    def test_fmt_messy(self):
        r, _ = kat(self.MESSY, "fmt")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("    var x = 1 + 2 * 3\n", r.stdout)
        self.assertIn("    } else {", r.stdout)
        self.assertIn("// keep me", r.stdout)
        self.assertTrue(r.stdout.endswith("}\n"))

    def test_fmt_idempotent_and_runs(self):
        r1, _ = kat(self.MESSY, "fmt")
        r2, _ = kat(r1.stdout, "fmt")
        self.assertEqual(r1.stdout, r2.stdout)
        r3, _ = kat(r1.stdout, "run")
        self.assertEqual(r3.returncode, 0, r3.stderr)
        self.assertIn("big 7", r3.stdout)

    def test_fmt_check_and_write(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "prog.kat")
            with open(path, "w") as f: f.write(self.MESSY)
            r = subprocess.run(KATC + ["fmt", path, "--check"],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 1)
            self.assertIn("would reformat", r.stdout)
            r = subprocess.run(KATC + ["fmt", path, "--write", "--json"],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(json.loads(r.stdout)["changed"])
            r = subprocess.run(KATC + ["fmt", path, "--check"],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout)

    def test_fmt_refuses_unparseable(self):
        r, _ = kat('#strict\nfn main( {\n', "fmt")
        self.assertEqual(r.returncode, 1)
        self.assertIn("error[", r.stderr)

    def test_examples_are_formatted(self):
        ex = os.path.join(ROOT, "examples")
        for name in sorted(os.listdir(ex)):
            if name.endswith(".kat"):
                r = subprocess.run(KATC + ["fmt", os.path.join(ex, name), "--check"],
                                   capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, f"{name}: {r.stdout}{r.stderr}")

class Install(unittest.TestCase):
    def test_install_script(self):
        with tempfile.TemporaryDirectory() as td:
            env = dict(os.environ, HOME=td)
            r = subprocess.run(["sh", os.path.join(ROOT, "install.sh")],
                               capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            katc = os.path.join(td, ".local", "bin", "katc")
            self.assertTrue(os.access(katc, os.X_OK))
            r = subprocess.run([katc, "check",
                                os.path.join(ROOT, "examples", "hello.kat")],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)

if __name__ == "__main__":
    unittest.main()
