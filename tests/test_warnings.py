#!/usr/bin/env python3
"""Warning diagnostics: W_UNUSED / W_UNREACHABLE / W_UNUSED_FN are
non-fatal, pointed (exact span + hint), ride in --json with severity
"warning" and ok=true, and fail only under --deny-warnings (CI)."""
import json, os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

def kat(src, *args):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as f: f.write(src)
        return subprocess.run(KATC + list(args) + [path],
                              capture_output=True, text=True), path

def diags(src, *args):
    r, _ = kat(src, "check", "--json", *args)
    return r, json.loads(r.stdout)

class Unused(unittest.TestCase):
    def test_unused_var_warns_but_passes(self):
        r, path = kat("#strict\nfn main() {\n    var dead = 1;\n"
                      "    println(2);\n}\n", "check")
        self.assertEqual(r.returncode, 0)
        self.assertIn("ok (strict)", r.stdout)
        self.assertIn("warning[W_UNUSED]: unused variable 'dead'", r.stderr)
        self.assertIn(f"--> {path}:3:9", r.stderr)
        self.assertIn("^^^^", r.stderr)
        self.assertIn("'_dead'", r.stderr)

    def test_underscore_prefix_is_exempt(self):
        r, payload = diags("#strict\nfn f(_a: i64) -> i64 { return 1; }\n"
                           "fn main() { var _x = f(1); println(2); }\n")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(payload["diagnostics"], [])

    def test_unused_param_and_loop_index(self):
        _, payload = diags(
            "#strict\nfn f(a: i64, b: i64) -> i64 { return a; }\n"
            "fn main() { var xs = [1, 2];\n"
            "    for i, x in xs { println(x); }\n"
            "    println(f(1, 2)); }\n")
        msgs = [d["message"] for d in payload["diagnostics"]]
        self.assertIn("unused parameter 'b': never read", msgs)
        self.assertIn("unused loop index 'i': never read", msgs)
        self.assertTrue(all(d["severity"] == "warning"
                            for d in payload["diagnostics"]))
        self.assertTrue(payload["ok"])

    def test_only_ever_assigned_is_dead(self):
        _, payload = diags("#strict\nfn main() { var x = 1; x = 2; "
                           "println(3); }\n")
        self.assertEqual([d["code"] for d in payload["diagnostics"]],
                         ["W_UNUSED"])

    def test_compound_assign_and_field_write_count_as_uses(self):
        _, payload = diags(
            "#strict\nstruct P { x: i64 }\n"
            "fn main() { var n = 1; n += 2; var p = P { x: 1 }; "
            "p.x = n; println(3); }\n")
        self.assertEqual(payload["diagnostics"], [])

    def test_shadowed_outer_still_warns(self):
        _, payload = diags(
            "#strict\nfn main() { var x = 1; { var x = 2; println(x); } "
            "println(3); }\n")
        # outer x unused; inner x read but never mutated
        self.assertEqual(sorted(d["code"] for d in payload["diagnostics"]),
                         ["W_UNNECESSARY_VAR", "W_UNUSED"])

    def test_interp_and_borrow_count_as_reads(self):
        _, payload = diags(
            '#strict\nfn show(s: &str) { println(s); }\n'
            'fn main() { val who = "Kaity"; show(&who); '
            'println("hi {who}"); }\n')
        self.assertEqual(payload["diagnostics"], [])

class UnreachableAndDeadFn(unittest.TestCase):
    def test_after_return_once_per_dead_run(self):
        _, payload = diags(
            "#strict\nfn f() -> i64 { return 1; println(2); println(3); }\n"
            "fn main() { println(f()); }\n")
        self.assertEqual([d["code"] for d in payload["diagnostics"]],
                         ["W_UNREACHABLE"])
        self.assertIn("after return", payload["diagnostics"][0]["message"])

    def test_after_break_and_continue(self):
        _, payload = diags(
            "#strict\nfn main() { var i = 0; while i < 3 { i += 1; "
            "continue; println(i); } println(i); }\n")
        self.assertEqual([d["code"] for d in payload["diagnostics"]],
                         ["W_UNREACHABLE"])

    def test_dead_fn_reachability_not_just_called(self):
        # orphan calls itself; helper is only called by orphan: both dead.
        _, payload = diags(
            "#strict\nfn helper() { println(1); }\n"
            "fn orphan() { helper(); orphan(); }\n"
            "fn main() { println(2); }\n")
        msgs = [d["message"] for d in payload["diagnostics"]]
        self.assertEqual(len(msgs), 2)
        self.assertTrue(all("W_UNUSED_FN" == d["code"]
                            for d in payload["diagnostics"]))

class DenyWarnings(unittest.TestCase):
    SRC = "#strict\nfn main() { var dead = 1; println(2); }\n"

    def test_check_deny_fails(self):
        r, _ = kat(self.SRC, "check", "--deny-warnings")
        self.assertEqual(r.returncode, 1)
        self.assertIn("warning[W_UNUSED]", r.stderr)

    def test_check_deny_json_ok_false(self):
        r, payload = diags(self.SRC, "--deny-warnings")
        self.assertEqual(r.returncode, 1)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["diagnostics"][0]["severity"], "warning")

    def test_clean_code_deny_passes(self):
        r, _ = kat("#strict\nfn main() { println(1); }\n",
                   "check", "--deny-warnings")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stderr, "")

    def test_examples_and_kattunnel_are_warning_clean(self):
        targets = [os.path.join(ROOT, "examples", f)
                   for f in sorted(os.listdir(os.path.join(ROOT, "examples")))
                   if f.endswith(".kat")]
        tunnel = os.path.join(ROOT, "..", "kat-tunnel", "kattunnel.kat")
        if os.path.exists(tunnel): targets.append(tunnel)
        for path in targets:
            r = subprocess.run(KATC + ["check", "--deny-warnings", path],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f"{path}: {r.stderr}")
            self.assertEqual(r.stderr, "", path)

if __name__ == "__main__":
    unittest.main()

class UnnecessaryVar(unittest.TestCase):
    def codes(self, src):
        r, payload = diags(src)
        self.assertEqual(r.returncode, 0, payload)
        return [d["code"] for d in payload["diagnostics"]]

    def test_never_mutated_var_warns_pointed(self):
        r, payload = diags("#strict\nfn main() {\n    var x = 1;\n"
                           "    println(x);\n}\n")
        self.assertEqual([d["code"] for d in payload["diagnostics"]],
                         ["W_UNNECESSARY_VAR"])
        d = payload["diagnostics"][0]
        self.assertEqual((d["line"], d["column"]), (3, 9))
        self.assertIn("val x", d["hint"])
        self.assertTrue(payload["ok"])

    def test_mutations_silence_it(self):
        for src in (
            "#strict\nfn main() { var x = 1; x = 2; println(x); }\n",
            "#strict\nfn main() { var x = 1; x += 2; println(x); }\n",
            "#strict\nfn main() { var x = 1; x++; println(x); }\n",
            "#strict\nstruct P { x: i64 }\n"
            "fn main() { var p = P { x: 1 }; p.x = 2; println(p.x); }\n",
            "#strict\nfn main() { var xs: Vec<i64> = Vec.new();"
            " xs.push(1); println(xs.len()); }\n",
            "#strict\nfn bump(s: &mut str) { s += \"!\"; }\n"
            "fn main() { var s: str = \"a\"; bump(&mut s);"
            " println(s); }\n",
            "#strict\nfn main() { var a = 1; var b = 2;"
            " swap(a, b); println(a + b); }\n",
        ):
            self.assertEqual(self.codes(src), [], src)

    def test_read_only_method_still_warns(self):
        self.assertEqual(
            self.codes("#strict\nfn main() { var xs: Vec<i64> ="
                       " Vec.new(); println(xs.len()); }\n"),
            ["W_UNNECESSARY_VAR"])

    def test_no_cascade_and_exemptions(self):
        # unused var: W_UNUSED only; _-prefix and val: silent;
        # shadowed inner mutation does not excuse the outer var.
        self.assertEqual(
            self.codes("#strict\nfn main() { var x = 1; println(2); }\n"),
            ["W_UNUSED"])
        self.assertEqual(
            self.codes("#strict\nfn main() { var _x = 1;"
                       " println(_x); }\n"), [])
        self.assertEqual(
            self.codes("#strict\nfn main() { val x = 1;"
                       " println(x); }\n"), [])
        self.assertEqual(
            self.codes("#strict\nfn main() { var x = 1;"
                       " { var x = 2; x = 3; println(x); }"
                       " println(x); }\n"),
            ["W_UNNECESSARY_VAR"])

    def test_nonstrict_and_deny_warnings(self):
        self.assertEqual(
            self.codes("#nonstrict\nfn main() { var x = 1;"
                       " println(x); }\n"),
            ["W_UNNECESSARY_VAR"])
        r, _ = kat("#strict\nfn main() { var x = 1; println(x); }\n",
                   "check", "--deny-warnings")
        self.assertEqual(r.returncode, 1)
        self.assertIn("warning[W_UNNECESSARY_VAR]", r.stderr)
