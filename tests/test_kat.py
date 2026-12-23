#!/usr/bin/env python3
"""Kat test suite: python3 -m unittest discover -s tests -v"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

def run_src(src, cmd="run"):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as f: f.write(src)
        return subprocess.run(KATC + [cmd, path], capture_output=True, text=True)

def run_example(name):
    return subprocess.run(KATC + ["run", os.path.join(ROOT, "examples", name)],
                          capture_output=True, text=True)

class Examples(unittest.TestCase):
    def test_hello(self):
        r = run_example("hello.kat")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("hello Kaity", r.stdout)
        self.assertIn("sum 1..=10 = 55", r.stdout)
        self.assertIn("6.28318", r.stdout)
        self.assertIn("true", r.stdout)

    def test_fib(self):
        r = run_example("fib.kat")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("832040", r.stdout)

    def test_borrow(self):
        r = run_example("borrow.kat")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(),
                         ["Itsumiz!", "Itsumiz", "42", "42",
                          "consumed: moved value", "done"])

    def test_nonstrict_example(self):
        r = run_example("nonstrict.kat")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("still here", r.stdout)

    def test_structs(self):
        r = run_example("structs.kat")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("array sum = 150, len = 5", r.stdout)

    def test_fizzbuzz(self):
        r = run_example("fizzbuzz.kat")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines()[:5],
                         ["1", "2", "Fizz", "4", "Buzz"])

class StrictChecker(unittest.TestCase):
    def assert_strict_error(self, body, needle):
        r = run_src("#strict\n" + body, cmd="check")
        self.assertNotEqual(r.returncode, 0, f"expected error, got ok: {body}")
        self.assertIn(needle, r.stderr)

    def test_use_after_move(self):
        self.assert_strict_error(
            'fn eat(s: str) { println(s); }\n'
            'fn main() { val s: str = "x"; eat(s); println(s); }',
            "use of moved value")

    def test_move_while_borrowed(self):
        self.assert_strict_error(
            'fn eat(s: str) { println(s); }\n'
            'fn main() { var s: str = "x"; val r: &str = &s; eat(s); println(r); }',
            "cannot move")

    def test_use_while_mut_borrowed(self):
        self.assert_strict_error(
            'fn main() { var n: i64 = 1; val r: &mut i64 = &mut n;'
            ' println(n); println(r); }',
            "mutably borrowed")

    def test_double_mut_borrow(self):
        self.assert_strict_error(
            'fn main() { var n: i64 = 1; val a: &mut i64 = &mut n;'
            ' val b: &mut i64 = &mut n; println(a); println(b); }',
            "already mutably borrowed")

    def test_mut_borrow_of_val(self):
        self.assert_strict_error(
            'fn main() { val n: i64 = 1; val r: &mut i64 = &mut n; println(r); }',
            "&mut of val")

    def test_val_reassign(self):
        self.assert_strict_error(
            'fn main() { val n: i64 = 1; n = 2; println(n); }',
            "val (immutable)")

    def test_move_inside_loop(self):
        self.assert_strict_error(
            'fn eat(s: str) { println(s); }\n'
            'fn main() { val s: str = "x"; for i in 0..3 { eat(s); } }',
            "inside a loop")

    def test_borrow_param_auto_borrows(self):
        r = run_src('#strict\nfn show(s: &str) { println(s) }\n'
                    'fn main() { val s = "x"; show(s); println(s) }')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["x", "x"])

    def test_reinit_after_move_ok(self):
        r = run_src('#strict\nfn eat(s: str) { println(s); }\n'
                    'fn main() { var s: str = "a"; eat(s); s = "b"; println(s); }')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["a", "b"])

    def test_copy_types_dont_move(self):
        r = run_src('#strict\nfn main() { val a: i64 = 5; val b: i64 = a;'
                    ' println(a + b); }')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "10")

class Nonstrict(unittest.TestCase):
    def test_use_after_move_allowed(self):
        r = run_src('#nonstrict\nfn eat(s: str) { println(s); }\n'
                    'fn main() { val s: str = "x"; eat(s); println(s); }')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["x", "x"])

    def test_type_error_still_error(self):
        r = run_src('#nonstrict\nfn main() { val n: i64 = "nope"; println(n); }',
                    cmd="check")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("declared i64 but given str", r.stderr)

class Targets(unittest.TestCase):
    def test_emit_c(self):
        with tempfile.TemporaryDirectory() as td:
            out = os.path.join(td, "hello.c")
            r = subprocess.run(KATC + ["build",
                                        os.path.join(ROOT, "examples", "hello.kat"),
                                        "--target", "c", "-o", out],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("int main", open(out).read())

    @unittest.skipUnless(shutil.which("clang") and shutil.which("node"),
                         "needs clang + node")
    def test_wasm_runs(self):
        with tempfile.TemporaryDirectory() as td:
            wasm = os.path.join(td, "hello.wasm")
            r = subprocess.run(KATC + ["build",
                                        os.path.join(ROOT, "examples", "hello.kat"),
                                        "--target", "wasm", "-o", wasm],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run(["node",
                                os.path.join(ROOT, "examples", "run_wasm.mjs"),
                                wasm], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("hello Kaity", r.stdout)
            self.assertIn("sum 1..=10 = 55", r.stdout)

if __name__ == "__main__":
    unittest.main()

class GarbageCollector(unittest.TestCase):
    def test_gc_churn_bounded_and_roots_survive(self):
        r = run_example("gc.kat")
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = r.stdout.splitlines()
        self.assertEqual(lines[:4], ["item-199999-padding-padding-padding",
                                     "keep-12345", "keep-12345", "boxed-999"])
        freed, live, collections = (int(x) for x in lines[4:7])
        self.assertGreater(freed, 0)
        self.assertLess(live, 50)          # 600k orphans, handful tracked
        self.assertGreater(collections, 1) # automatic collections happened

    def test_gc_builtins_rejected_in_strict(self):
        r = run_src('#strict\nfn main() { println(gcLive()); }', cmd="check")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("E_GC", r.stderr)
        self.assertIn("#nonstrict", r.stderr)

    def test_gc_define_in_emitted_c(self):
        for directive, want in (("#nonstrict", "#define KAT_GC 1"),
                                ("#strict", "#define KAT_GC 0")):
            with tempfile.TemporaryDirectory() as td:
                src = os.path.join(td, "p.kat"); out = os.path.join(td, "p.c")
                open(src, "w").write(directive + "\nfn main() { println(1); }\n")
                r = subprocess.run(KATC + ["build", src, "--target", "c",
                                           "-o", out],
                                   capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn(want, open(out).read())

    def test_gc_alias_through_function(self):
        r = run_src('#nonstrict\n'
                    'fn make(n: i64) -> str { return "v-" + strOf(n); }\n'
                    'fn main() { var a: str = make(7); var b: str = a;\n'
                    '  for i in 0..50000 { var t: str = make(i) + "-junk-junk"; }\n'
                    '  println(a); println(b); println(gcCollect() >= 0); }')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["v-7", "v-7", "true"])

class Diagnostics(unittest.TestCase):
    def check_json(self, src):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "p.kat")
            open(path, "w").write(src)
            return subprocess.run(KATC + ["check", path, "--json"],
                                  capture_output=True, text=True)

    def test_json_diagnostic_shape(self):
        import json as jsonlib
        r = self.check_json('#strict\nfn main() { println(nope); }\n')
        self.assertNotEqual(r.returncode, 0)
        payload = jsonlib.loads(r.stdout)
        self.assertFalse(payload["ok"])
        d = payload["diagnostics"][0]
        self.assertEqual(d["code"], "E_NAME")
        self.assertEqual(d["line"], 2)
        self.assertGreater(d["column"], 1)
        self.assertTrue(d["hint"])

    def test_json_ok(self):
        import json as jsonlib
        r = self.check_json('#nonstrict\nfn main() { println(gcLive()); }\n')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(jsonlib.loads(r.stdout)["ok"])

    def test_human_diagnostic_has_snippet_and_hint(self):
        r = run_src('#strict\nfn eat(s: str) { println(s); }\n'
                    'fn main() { val s: str = "x"; eat(s); println(s); }',
                    cmd="check")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("error[E_MOVE]", r.stderr)
        self.assertIn("^", r.stderr)
        self.assertIn("hint:", r.stderr)

    def test_did_you_mean(self):
        r = run_src('#strict\nfn main() { val count: i64 = 1; println(cuont); }',
                    cmd="check")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("did you mean 'count'", r.stderr)

class Formatter(unittest.TestCase):
    def fmt(self, src, *opts):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "p.kat")
            open(path, "w").write(src)
            return subprocess.run(KATC + ["fmt", path] + list(opts),
                                  capture_output=True, text=True)

    def test_fmt_canonical_and_idempotent(self):
        messy = '#strict\nfn main(){val x:i64=1;if x>0{println(x);}}\n'
        r = self.fmt(messy)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("    val x: i64 = 1\n", r.stdout)
        r2 = self.fmt(r.stdout)
        self.assertEqual(r2.stdout, r.stdout)  # idempotent

    def test_fmt_check_exit_code(self):
        self.assertNotEqual(self.fmt('#strict\nfn main(){println(1);}\n',
                                     "--check").returncode, 0)
        good = self.fmt('#strict\nfn main(){println(1);}\n').stdout
        self.assertEqual(self.fmt(good, "--check").returncode, 0)

    def test_trailing_commas(self):
        r = run_src('#strict\nstruct P { x: i64, y: i64, }\n'
                    'fn add(a: i64, b: i64,) -> i64 { return a + b; }\n'
                    'fn main() { val p: P = P { x: 1, y: 2, };\n'
                    '  println(add(p.x, p.y,)); }')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "3")

class WasmGC(unittest.TestCase):
    @unittest.skipUnless(shutil.which("clang") and shutil.which("node"),
                         "needs clang + node")
    def test_gc_example_wasm(self):
        with tempfile.TemporaryDirectory() as td:
            wasm = os.path.join(td, "gc.wasm")
            r = subprocess.run(KATC + ["build",
                                       os.path.join(ROOT, "examples", "gc.kat"),
                                       "--target", "wasm", "-o", wasm],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run(["node",
                                os.path.join(ROOT, "examples", "run_wasm.mjs"),
                                wasm], capture_output=True, text=True,
                               timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            lines = r.stdout.splitlines()
            self.assertEqual(lines[:4],
                             ["item-199999-padding-padding-padding",
                              "keep-12345", "keep-12345", "boxed-999"])
            self.assertLess(int(lines[5]), 50)
