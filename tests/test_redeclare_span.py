#!/usr/bin/env python3
"""Redeclare diagnostics must underline the duplicate name itself
(exact line/column/end_column for humans and --json/AI), not point
at the start of the line. Covers val/var, fn params, closure params,
and the foreach index/element clash."""
import json, os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

def kat(src, *args):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as f: f.write(src)
        return subprocess.run(KATC + list(args) + [path],
                              capture_output=True, text=True), path

class RedeclareSpan(unittest.TestCase):
    def test_var_redeclare_points_at_second_name(self):
        r, path = kat("#strict\nfn main() { var x = 1; var x = 2; }\n",
                      "check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("error[E_REDECLARE]", r.stderr)
        self.assertIn(f"--> {path}:2:28", r.stderr)
        self.assertIn("hint: rename one of them", r.stderr)

    def test_var_redeclare_json_span(self):
        r, _ = kat("#strict\nfn main() { var x = 1; var x = 2; }\n",
                   "check", "--json")
        self.assertEqual(r.returncode, 1)
        d = json.loads(r.stdout)["diagnostics"][0]
        self.assertEqual(d["code"], "E_REDECLARE")
        self.assertEqual((d["line"], d["column"], d["end_column"]),
                         (2, 28, 29))
        self.assertIn("rename one of them", d["hint"])

    def test_fn_param_redeclare_underlines_name(self):
        r, _ = kat("#strict\n"
                   "fn g(alpha: i64, alpha: i64) -> i64 { return alpha; }\n"
                   "fn main() { println(g(1, 2)); }\n", "check")
        self.assertEqual(r.returncode, 1)
        self.assertIn(":2:18", r.stderr)
        self.assertIn("^^^^^", r.stderr)

    def test_closure_param_redeclare_underlines_name(self):
        r, _ = kat("#strict\n"
                   "fn main() { val f = |beta: i64, beta: i64| beta; "
                   "println(f(1, 2)); }\n", "check")
        self.assertEqual(r.returncode, 1)
        self.assertIn(":2:33", r.stderr)
        self.assertIn("^^^^", r.stderr)

    def test_foreach_index_element_clash_points_at_element(self):
        r, _ = kat("#strict\n"
                   "fn main() { var xs: Vec<i64> = Vec.new(); xs.push(1); "
                   "for item, item in xs { println(item); } }\n", "check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("error[E_REDECLARE]", r.stderr)
        self.assertIn(":2:65", r.stderr)
        self.assertIn("^^^^", r.stderr)

    def test_shadowing_in_inner_block_still_ok(self):
        r, _ = kat("#strict\n"
                   "fn main() { var x = 1; { var x = 2; println(x); } "
                   "println(x); }\n", "check")
        self.assertEqual(r.returncode, 0, r.stderr)

if __name__ == "__main__":
    unittest.main()
