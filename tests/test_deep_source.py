#!/usr/bin/env python3
"""Deep/long source + lexer diagnostic tests.

A flat 2000-term sum is not "nesting" — generated/AI-written code hits
this easily, and katc used to reject it with E_PARSE because the Python
recursion limit was the real ceiling. Genuinely absurd nesting must
still fail as a diagnostic, never a traceback or crash. Unterminated
strings/comments and a bare `return;` in a value fn must point at the
exact spot with a stable code, expected/got and a hint."""
import json, os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

def kat(src, *args):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as f: f.write(src)
        return subprocess.run(KATC + list(args) + [path],
                              capture_output=True, text=True, timeout=120)

class DeepSource(unittest.TestCase):
    def test_long_flat_chain_runs(self):
        src = ("#strict\nfn main() { println("
               + "+".join(["1"] * 2000) + "); }\n")
        r = kat(src, "run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "2000")

    def test_long_variable_chain_runs(self):
        # Not constant-foldable: codegen must not emit 2000 nested
        # kat_add_i64 calls (clang itself crashes on that).
        src = ("#strict\nfn main() {\n    var x = 1;\n    println("
               + " + ".join(["x"] * 2000) + ");\n}\n")
        r = kat(src, "run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "2000")

    def test_long_logic_float_string_chains_run(self):
        # Nested C for these crashed clang too; codegen flattens them
        # (str concat becomes one kat_cat_many allocation).
        cases = [
            ("var x = true;\n    println("
             + " && ".join(["x"] * 2000) + ");", "true"),
            ("var x = 1.5;\n    println("
             + " + ".join(["x"] * 2000) + ");", "3000.0"),
            ("var x = \"a\";\n    println(len("
             + " + ".join(["x"] * 2000) + "));", "2000"),
            ("var x = true;\n    println("
             + " == ".join(["x"] * 2000) + ");", "true"),
        ]
        for body, want in cases:
            src = "#nonstrict\nfn main() {\n    " + body + "\n}\n"
            r = kat(src, "run")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout.strip(), want)

    def test_long_chain_checks_and_formats(self):
        src = ("#strict\nfn main() {\n    println("
               + " + ".join(["1"] * 2000) + ")\n}\n")
        self.assertEqual(kat(src, "check").returncode, 0)
        self.assertEqual(kat(src, "fmt", "--check").returncode, 0)

    def test_deep_parentheses_run(self):
        src = ("#strict\nfn main() { println(" + "(" * 1000 + "42"
               + ")" * 1000 + "); }\n")
        r = kat(src, "run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "42")

    def test_deep_block_nesting_checks(self):
        depth = 300
        src = ("#strict\nfn main() {\n" + "if true {\n" * depth
               + "println(1);\n" + "}\n" * depth + "}\n")
        r = kat(src, "check")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_absurd_nesting_is_diagnostic_not_crash(self):
        src = ("#strict\nfn main() { println(" + "(" * 100000 + "1"
               + ")" * 100000 + "); }\n")
        r = kat(src, "check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("error[E_PARSE]", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

class LexerDiagnostics(unittest.TestCase):
    def test_unclosed_block_comment_points_at_opener(self):
        r = kat("#strict\nfn main() { println(1); }\n/* never closed\n",
                "check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("error[E_PARSE]", r.stderr)
        self.assertIn("unclosed /* comment", r.stderr)
        self.assertIn(":3:1", r.stderr)
        self.assertIn("hint:", r.stderr)

    def test_unclosed_string_points_at_quote(self):
        r = kat('#strict\nfn main() { println("hi); }\n', "check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("error[E_PARSE]", r.stderr)
        self.assertIn("unclosed string", r.stderr)
        self.assertIn(":2:21", r.stderr)
        self.assertIn("hint:", r.stderr)

    def test_unclosed_string_json(self):
        r = kat('#strict\nfn main() { println("hi); }\n', "check", "--json")
        self.assertEqual(r.returncode, 1)
        diag = json.loads(r.stdout)["diagnostics"][0]
        self.assertEqual(diag["code"], "E_PARSE")
        self.assertEqual((diag["line"], diag["column"]), (2, 21))

    def test_char_literal_hints_double_quotes(self):
        r = kat("#strict\nfn main() { val c = 'a'; println(c); }\n",
                "check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("error[E_PARSE]", r.stderr)
        self.assertIn("double quotes", r.stderr)

    def test_bare_return_in_value_fn(self):
        r = kat("#strict\nfn f() -> i64 { return; }\n"
                "fn main() { println(f()); }\n", "check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("error[E_RETURN]", r.stderr)
        self.assertIn("expected: i64", r.stderr)
        self.assertIn("got:      void", r.stderr)
        self.assertIn("hint:", r.stderr)

if __name__ == "__main__":
    unittest.main()
