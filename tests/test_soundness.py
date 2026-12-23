#!/usr/bin/env python3
"""Soundness regressions (2026-12-22 loop): programs the checker used to
accept and then crash the compiler, leak a raw C error, or read
uninitialized memory. Recursive-by-value structs, forward struct/array
fields (C emission order), void in value positions, Kat/C keyword and
runtime-symbol names, borrowing a temporary, mutating a field/element
while immutably borrowed, duplicate struct-literal fields, declarations
without an initializer, and pathological nesting depth.
python3 -m unittest tests.test_soundness -v
"""
import os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]


def run_src(src, cmd="run"):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as f:
            f.write(src)
        return subprocess.run(KATC + [cmd, path], capture_output=True,
                              text=True, timeout=60)


class Soundness(unittest.TestCase):
    def assert_run(self, src, expected):
        r = run_src(src)
        self.assertEqual(r.returncode, 0, f"{src}\n{r.stdout}\n{r.stderr}")
        self.assertEqual(r.stdout.strip(), expected)
        return r

    def assert_error(self, src, needle):
        r = run_src(src, cmd="check")
        self.assertNotEqual(r.returncode, 0, f"expected error: {src}")
        self.assertIn(needle, r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        return r

    # -- struct layout: cycles rejected, forward refs ordered ----------
    def test_recursive_struct_by_value_rejected(self):
        self.assert_error(
            "#strict\nstruct N { next: N, v: i64 }\nfn main() { println(1); }",
            "recursive")
        self.assert_error(
            "#strict\nstruct A { b: B }\nstruct B { a: A }\n"
            "fn main() { println(1); }", "recursive")
        self.assert_error(
            "#strict\nstruct N { kids: [N; 2] }\nfn main() { println(1); }",
            "recursive")

    def test_forward_struct_and_array_fields_run(self):
        self.assert_run(
            "#strict\nstruct A { b: B }\nstruct B { x: i64 }\n"
            "fn main() { val a: A = A { b: B { x: 7 } }; println(a.b.x); }",
            "7")
        self.assert_run(
            "#strict\nstruct P { xs: [i64; 3] }\n"
            "fn main() { val p: P = P { xs: [1, 2, 3] }; println(p.xs[1]); }",
            "2")
        self.assert_run(
            "#strict\nstruct A { bs: [B; 2] }\nstruct B { x: i64 }\n"
            "fn main() { val a: A = A { bs: [B { x: 1 }, B { x: 2 }] };"
            " println(a.bs[1].x); }", "2")

    def test_empty_struct_runs(self):
        self.assert_run(
            "#strict\nstruct P { }\nfn main() { val p: P = P { };"
            " println(1); }", "1")

    # -- void is only a return type -------------------------------------
    def test_void_in_value_positions_rejected(self):
        for src in (
            "#strict\nfn f(a: void) { println(1); }\nfn main() { println(1); }",
            "#strict\nstruct P { x: void }\nfn main() { println(1); }",
            "#strict\nfn main() { var xs: [void; 2] = [1, 2]; println(1); }",
            "#strict\nfn f() -> &void { return 1; }\nfn main() { println(1); }",
        ):
            self.assert_error(src, "void")

    # -- names: Kat keywords reserved, C names mangled ------------------
    def test_kat_keywords_cannot_be_names(self):
        for src in (
            "#strict\nfn main() { val if = 1; println(if); }",
            "#strict\nfn if() { }\nfn main() { println(1); }",
            "#strict\nstruct P { if: i64 }\nfn main() { println(1); }",
            "#strict\nfn main() { var if = 1; println(1); }",
        ):
            self.assert_error(src, "keyword")

    def test_c_keyword_and_runtime_names_run(self):
        # C keywords / runtime symbols are legal Kat names; codegen must
        # mangle them instead of emitting invalid or colliding C.
        self.assert_run(
            "#strict\nstruct P { int: i64, static: str }\n"
            "fn main() { val int = 1; val static = 2;"
            " val kat_argc = 5;"
            " val p: P = P { int: 3, static: \"x\" };"
            " println(int + static + kat_argc + p.int); println(p.static); }",
            "11\nx")

    # -- borrow checker holes -------------------------------------------
    def test_borrow_temporary_is_diagnostic_not_traceback(self):
        # Slice 100: &"hi" is a sound &str (static storage);
        # temporaries and &mut literals stay diagnostics.
        self.assert_run(
            '#strict\nfn f(s: &str) { println(s); }\n'
            'fn main() { f(&"hi"); }', "hi")
        self.assert_error(
            '#strict\nfn f(s: &mut str) { println(s); }\n'
            'fn main() { f(&mut "hi"); }',
            "cannot take &mut of a string literal")
        self.assert_error(
            "#strict\nfn f(s: &mut i64) { println(s); }\n"
            "fn main() { var n = 1; f(&mut (n + 1)); }",
            "can only borrow a place")

    def test_mutating_field_or_element_while_borrowed_rejected(self):
        self.assert_error(
            "#strict\nstruct P { x: i64 }\n"
            "fn main() { var p: P = P { x: 1 }; val r: &P = &p;"
            " p.x = 2; println(r.x); }", "while it is borrowed")
        self.assert_error(
            "#strict\nstruct P { x: i64 }\n"
            "fn main() { var p: P = P { x: 1 }; val r: &P = &p;"
            " p.x += 2; println(r.x); }", "while it is borrowed")
        self.assert_error(
            "#strict\nfn main() { var xs: [i64; 2] = [1, 2];"
            " val r: &[i64; 2] = &xs; xs[0] = 9; println(r[0]); }",
            "while it is borrowed")

    def test_mutating_through_immutable_borrow_rejected(self):
        self.assert_error(
            "#strict\nstruct P { x: i64 }\n"
            "fn main() { var p: P = P { x: 1 }; var r: &P = &p;"
            " r.x = 9; println(p.x); }", "&mut")
        self.assert_error(
            "#strict\nfn main() { var xs: [i64; 2] = [1, 2];"
            " var r: &[i64; 2] = &xs; r[0] = 9; println(xs[0]); }", "&mut")
        # ...while &mut still mutates, val binding or not.
        self.assert_run(
            "#strict\nstruct P { x: i64 }\n"
            "fn main() { var p: P = P { x: 1 }; val r: &mut P = &mut p;"
            " r.x = 9; println(r.x); }", "9")

    # -- literals / declarations -----------------------------------------
    def test_duplicate_struct_literal_field_rejected(self):
        self.assert_error(
            "#strict\nstruct P { x: i64 }\n"
            "fn main() { val p: P = P { x: 1, x: 2 }; println(p.x); }",
            "duplicate")

    def test_declaration_without_initializer_rejected(self):
        # Used to emit an uninitialized C local: var s: str; crashed.
        for src in (
            "#strict\nfn main() { var x: i64; println(x); }",
            "#strict\nfn main() { var s: str; println(s); }",
            "#nonstrict\nfn main() { var xs: [i64; 3]; println(xs[0]); }",
            "#strict\nfn main() { val x: i64; println(x); }",
        ):
            self.assert_error(src, "initializer")

    # -- pathological nesting: diagnostic, never a traceback -------------
    def test_deep_nesting_is_diagnostic_not_traceback(self):
        # 500-deep used to hit Python's recursion limit; katc now
        # compiles on a big stack, so only absurd nesting errors.
        src = ("#strict\nfn main() { println(" + "(" * 500 + "1"
               + ")" * 500 + "); }")
        self.assertEqual(run_src(src, cmd="check").returncode, 0)
        src = ("#strict\nfn main() { println(" + "(" * 100000 + "1"
               + ")" * 100000 + "); }")
        r = run_src(src, cmd="check")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("too deep", r.stderr)
        self.assertNotIn("Traceback", r.stderr)


    def test_borrowed_str_call_not_dropped_as_temp(self):
        # println/interp/concat of a &str-returning call (Vec.get)
        # must not drop the borrowed element: the Vec still owns
        # it, and a later allocation reusing the freed block used
        # to corrupt the element (111 printed as the next string).
        self.assert_run(
            "#strict\nfn main() { var ws: Vec<str> = Vec.new();"
            " ws.push(strOf(111)); ws.push(strOf(222));"
            " println(ws.get(0)); val t = strOf(333); println(t);"
            " println(ws.get(0)); println(ws.first());"
            " println(\"{ws.last()}\"); println(ws.get(1) + \"!\");"
            " println(ws.get(1)); }",
            "111\n333\n111\n111\n222\n222!\n222")


if __name__ == "__main__":
    unittest.main()
