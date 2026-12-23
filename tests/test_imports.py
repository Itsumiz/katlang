"""Multi-file programs: import "path.kat";

Paths are relative to the importing file, names are flat across files
(no namespaces yet), diamond imports are included once, cycles and
missing files are E_IMPORT at the import statement, the root file's
#strict/#nonstrict rules the program, and diagnostics (errors and
warnings) point at the file and local line they came from.
"""
import json, os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = os.path.join(ROOT, "katc.py")


class ImportCase(unittest.TestCase):
    def run_files(self, files, args=("run",), main="main.kat"):
        with tempfile.TemporaryDirectory() as d:
            for rel, text in files.items():
                p = os.path.join(d, rel)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "w") as f:
                    f.write(text)
            return subprocess.run(
                [sys.executable, KATC, *args,
                 os.path.join(d, main)],
                capture_output=True, text=True, timeout=60, cwd=d)


class TestImportBasics(ImportCase):
    def test_fn_struct_enum_across_files(self):
        r = self.run_files({
            "lib/shapes.kat": """
                struct Point { x: i64, y: i64 }
                enum Dir { North, South }
                fn manhattan(p: &Point) -> i64 { return p.x + p.y; }
            """,
            "main.kat": """
                #strict
                import "lib/shapes.kat";
                fn main() {
                    val p: Point = Point { x: 3, y: 4 };
                    println(manhattan(&p));
                    val d: Dir = Dir.North;
                    match d {
                        Dir.North => println("N");
                        Dir.South => println("S");
                    }
                }
            """,
        })
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split(), ["7", "N"])

    def test_nested_and_diamond_included_once(self):
        # math.kat is reached directly and via extra.kat; a second
        # inclusion would be a duplicate-fn error.
        r = self.run_files({
            "lib/math.kat": "fn double(x: i64) -> i64 { return x * 2; }\n",
            "lib/extra.kat": 'import "math.kat";\n'
                             "fn quad(x: i64) -> i64 "
                             "{ return double(double(x)); }\n",
            "main.kat": '#strict\nimport "lib/math.kat";\n'
                        'import "./lib/../lib/extra.kat";\n'
                        "fn main() { println(quad(21)); }\n",
        })
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "84")

    def test_import_after_fn_and_borrow_across_files(self):
        r = self.run_files({
            "greet.kat": 'fn greet(name: &str) { println("hi {name}"); }\n',
            "main.kat": '#strict\nfn main() {\n'
                        '    val who: str = "Kaity";\n'
                        "    greet(&who);\n"
                        "    println(who);\n}\n"
                        'import "greet.kat";\n',
        })
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split(), ["hi", "Kaity", "Kaity"])

    def test_nonstrict_root_lib_inherits(self):
        r = self.run_files({
            "lib.kat": 'fn shout(s: str) -> str { return s + "!"; }\n',
            "main.kat": '#nonstrict\nimport "lib.kat";\n'
                        'fn main() { var s = "hey"; '
                        "println(shout(s)); println(s); }\n",
        })
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split(), ["hey!", "hey"])


class TestImportErrors(ImportCase):
    def test_missing_file_pointed(self):
        r = self.run_files({
            "main.kat": '#strict\nimport "nope.kat";\nfn main() {}\n',
        }, args=("check", "--json"))
        self.assertEqual(r.returncode, 1)
        diag = json.loads(r.stdout)["diagnostics"][0]
        self.assertEqual(diag["code"], "E_IMPORT")
        self.assertTrue(diag["file"].endswith("main.kat"))
        self.assertEqual(diag["line"], 2)
        self.assertIn("relative to the importing file", diag["hint"])

    def test_cycle_and_self_import(self):
        r = self.run_files({
            "a.kat": 'import "b.kat";\nfn a() {}\n',
            "b.kat": 'import "a.kat";\nfn b() {}\n',
            "main.kat": '#strict\nimport "a.kat";\nfn main() {}\n',
        }, args=("check",))
        self.assertEqual(r.returncode, 1)
        self.assertIn("E_IMPORT", r.stderr)
        self.assertIn("import cycle", r.stderr)
        self.assertIn("a.kat -> b.kat -> a.kat", r.stderr)

        r = self.run_files({
            "main.kat": '#strict\nimport "main.kat";\nfn main() {}\n',
        }, args=("check",))
        self.assertEqual(r.returncode, 1)
        self.assertIn("import cycle", r.stderr)

    def test_directive_mismatch(self):
        r = self.run_files({
            "lib.kat": "#nonstrict\nfn f() {}\n",
            "main.kat": '#strict\nimport "lib.kat";\nfn main() {}\n',
        }, args=("check", "--json"))
        self.assertEqual(r.returncode, 1)
        diag = json.loads(r.stdout)["diagnostics"][0]
        self.assertEqual(diag["code"], "E_IMPORT")
        self.assertEqual((diag["expected"], diag["got"]),
                         ("#strict (or no directive)", "#nonstrict"))
        self.assertEqual(diag["line"], 2)

    def test_error_in_lib_points_at_lib(self):
        r = self.run_files({
            "lib/bad.kat": "fn broken() -> i64 {\n"
                           '    val n: i64 = "nope";\n'
                           "    return n;\n}\n",
            "main.kat": '#strict\nimport "lib/bad.kat";\n'
                        "fn main() { println(broken()); }\n",
        }, args=("check", "--json"))
        self.assertEqual(r.returncode, 1)
        diag = json.loads(r.stdout)["diagnostics"][0]
        self.assertEqual(diag["code"], "E_TYPE")
        self.assertTrue(diag["file"].endswith(
            os.path.join("lib", "bad.kat")), diag["file"])
        self.assertEqual(diag["line"], 2)
        self.assertIn('"nope"', diag["source_line"])

    def test_duplicate_across_files_points_at_second(self):
        r = self.run_files({
            "lib.kat": "fn helper() -> i64 { return 1; }\n",
            "main.kat": '#strict\nimport "lib.kat";\n'
                        "fn helper() -> i64 { return 2; }\n"
                        "fn main() { println(helper()); }\n",
        }, args=("check", "--json"))
        self.assertEqual(r.returncode, 1)
        diag = json.loads(r.stdout)["diagnostics"][0]
        self.assertIn("duplicate fn helper", diag["message"])
        self.assertTrue(diag["file"].endswith("main.kat"))
        self.assertEqual(diag["line"], 3)

    def test_warning_in_lib_points_at_lib(self):
        r = self.run_files({
            "lib.kat": "fn used() -> i64 { return 1; }\n"
                       "fn dead() -> i64 { return 2; }\n",
            "main.kat": '#strict\nimport "lib.kat";\n'
                        "fn main() { println(used()); }\n",
        }, args=("check", "--json"))
        self.assertEqual(r.returncode, 0, r.stderr)
        diags = json.loads(r.stdout)["diagnostics"]
        self.assertEqual(len(diags), 1)
        self.assertEqual(diags[0]["code"], "W_UNUSED_FN")
        self.assertTrue(diags[0]["file"].endswith("lib.kat"))
        self.assertEqual(diags[0]["line"], 2)

    def test_import_needs_string_and_is_keyword(self):
        r = self.run_files({
            "main.kat": "#strict\nimport lib;\nfn main() {}\n",
        }, args=("check",))
        self.assertEqual(r.returncode, 1)
        self.assertIn("E_IMPORT", r.stderr)
        self.assertIn("expected import path string", r.stderr)

        r = self.run_files({
            "main.kat": "#strict\nfn main() { var import = 1; "
                        "println(import); }\n",
        }, args=("check",))
        self.assertEqual(r.returncode, 1)
        self.assertIn("keyword", r.stderr)


class TestImportFmt(ImportCase):
    def test_fmt_keeps_import_and_needs_no_target(self):
        src = '#strict\nimport    "lib/gone.kat" ;\n' \
              "fn main() { println(1); }\n"
        r = self.run_files({"main.kat": src}, args=("fmt",))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('import "lib/gone.kat"\n', r.stdout)
        # Idempotent on its own output.
        r2 = self.run_files({"main.kat": r.stdout}, args=("fmt",))
        self.assertEqual(r2.stdout, r.stdout)


if __name__ == "__main__":
    unittest.main()
