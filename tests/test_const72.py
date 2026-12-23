#!/usr/bin/env python3
"""Slice 72: top-level const items.

`const LIMIT: i64 = 10` / `pub const GREETING: str = "hi"` is a
compile-time i64/f64/bool/str value, evaluated in the checker and
folded to a literal at every use site (expressions, array sizes
`[i64; LIMIT]`, match patterns), so C99 and LLVM only ever see the
literal and cannot disagree; there is no runtime storage. Const
initializers use literals, other consts (forward references fine),
unary -/!/~, binary arithmetic/comparison/logical/bitwise ops with
Kat semantics, string concatenation, and interpolation of consts.
Unlike runtime arithmetic (i64 wraps, f64 is IEEE), overflow,
division by zero, out-of-range shifts, and non-finite f64 results
are pointed compile errors. `pub const` crosses modules like any
pub decl; private consts stay private. A local binding shadows a
const; `const` stays contextual, usable as an ordinary name.
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = """type Count = i64
const LIMIT: i64 = 10
const DOUBLE: i64 = LIMIT * 2
const FWD: i64 = LATER + 1
const LATER: Count = 41
const GREETING: str = "hi" + " there"
const LABEL: str = "{GREETING} x{LIMIT}"
const PI2: f64 = 3.25 * 2.0
const WHOLE: f64 = 1
const FLAG: bool = LIMIT > 5 && !false
const SHORT: bool = false && (1 / 0 == 0)
const MINV: i64 = -9223372036854775808
const NEG: i64 = -5
const BITS: i64 = (5 & 3) | (1 << 4)
const NULS: str = "a\0b" + "c"
struct Buf { xs: [i64; 3] }
fn shadow(LIMIT: i64) -> i64 { return LIMIT + 1 }
fn run() {
    println(LIMIT)
    println(DOUBLE)
    println(FWD)
    println(GREETING)
    println(LABEL)
    println(PI2)
    println(WHOLE)
    println(FLAG)
    println(SHORT)
    println(MINV)
    println(BITS)
    val xs: [i64; LIMIT] = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
    println(xs.len() + xs[9])
    val b: Buf = Buf { xs: [7, 8, 9] }
    println(b.xs[2])
    val x = DOUBLE
    match x {
        LIMIT => println("limit"),
        DOUBLE => println("double"),
        _ => println("other")
    }
    val y = 5
    match y {
        NEG => println("neg"),
        -NEG => println("pos"),
        _ => println("other")
    }
    match GREETING {
        GREETING => println("greet"),
        _ => println("other")
    }
    println(shadow(1))
    val LIMIT = 41
    println(LIMIT + 1)
    println(GREETING.len())
    println(NULS)
    println(len(NULS))
}
fn main() {
    run()
    println(allocLive())
}
"""
EXPECTED = ("10\n20\n42\nhi there\nhi there x10\n6.5\n1.0\n"
            "true\nfalse\n-9223372036854775808\n17\n20\n9\n"
            "double\npos\ngreet\n2\n42\n8\nac\n2\n0\n")

NONSTRICT = """const STEP: i64 = 3
const WORD: str = "kat"
fn main() {
    var total = 0
    for i in 0..STEP {
        total += i
    }
    println(total)
    println(WORD + "!")
}
"""


def build_and_run(src, target, td, mode="#strict"):
    path = os.path.join(td, "prog.kat")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(mode + "\n" + src)
    exe = os.path.join(td, "prog")
    args = ["build", path, "-o", exe]
    if target:
        args += ["--target", target]
    r = subprocess.run(KATC + args, capture_output=True,
                       text=True, timeout=120, cwd=td)
    if r.returncode != 0:
        return r
    return subprocess.run([exe], capture_output=True, text=True,
                          timeout=30, cwd=td,
                          stdin=subprocess.DEVNULL)


def check(src, td, mode="#strict"):
    path = os.path.join(td, "prog.kat")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(mode + "\n" + src)
    return subprocess.run(KATC + ["check", path],
                          capture_output=True, text=True,
                          timeout=60, cwd=td)


class Const72(unittest.TestCase):
    def test_both_backends(self):
        for target in (None, "llvm"):
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(PROG, target, td)
                self.assertEqual(r.returncode, 0,
                                 (target, r.stdout, r.stderr))
                self.assertEqual(r.stdout, EXPECTED, target)

    def test_nonstrict(self):
        for target in (None, "llvm"):
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(NONSTRICT, target, td,
                                  mode="#nonstrict")
                self.assertEqual(r.returncode, 0,
                                 (target, r.stdout, r.stderr))
                self.assertEqual(r.stdout, "3\nkat!\n", target)

    def test_imports_and_visibility(self):
        lib = ("#strict\n"
               "pub const LIMIT: i64 = 7\n"
               "const SECRET: i64 = 9\n"
               "pub fn get() -> i64 { return SECRET }\n")
        cases = [
            ('import "lib.kat"\n'
             'fn main() { println(LIMIT + get()) }\n',
             0, "16\n"),
            ('import "lib.kat" as lib\n'
             'fn main() {\n'
             '    val xs: [i64; lib.LIMIT] = '
             '[1, 2, 3, 4, 5, 6, 7]\n'
             '    println(lib.LIMIT + xs.len())\n'
             '    match (lib.LIMIT) {\n'
             '        lib.LIMIT => println("seven"),\n'
             '        _ => println("other")\n'
             '    }\n'
             '}\n', 0, "14\nseven\n"),
            ('import "lib.kat"\n'
             'fn main() { println(SECRET) }\n', 1, "E_VIS"),
            ('import "lib.kat" as lib\n'
             'fn main() { println(lib.SECRET) }\n', 1, "E_VIS"),
            ('import "lib.kat" as lib\n'
             'fn main() { lib.LIMIT = 1\n'
             '    println(lib.LIMIT) }\n', 1, "E_IMMUTABLE"),
        ]
        for src, rc, needle in cases:
            with tempfile.TemporaryDirectory() as td:
                with open(os.path.join(td, "lib.kat"), "w",
                          encoding="utf-8") as fh:
                    fh.write(lib)
                r = build_and_run(src, None, td)
                if rc == 0:
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertEqual(r.stdout, needle)
                else:
                    self.assertNotEqual(r.returncode, 0, src)
                    self.assertIn(f"error[{needle}]", r.stderr)

    def test_fmt_round_trip(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "prog.kat")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("#strict\n" + PROG)
            r = subprocess.run(KATC + ["fmt", path],
                               capture_output=True, text=True,
                               timeout=60, cwd=td)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("const LIMIT: i64 = 10\n", r.stdout)
            self.assertIn('const GREETING: str = "hi" + " there"\n',
                          r.stdout)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(r.stdout)
            r2 = subprocess.run(KATC + ["fmt", path],
                                capture_output=True, text=True,
                                timeout=60, cwd=td)
            self.assertEqual(r2.stdout, r.stdout)  # idempotent
            r3 = subprocess.run(KATC + ["check", path],
                                capture_output=True, text=True,
                                timeout=60, cwd=td)
            self.assertEqual(r3.returncode, 0, r3.stderr)

    def test_json_diagnostic(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "prog.kat")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("#strict\nconst A: i64 = 1 / 0\n"
                         "fn main() { println(A) }\n")
            r = subprocess.run(KATC + ["check", path, "--json"],
                               capture_output=True, text=True,
                               timeout=60, cwd=td)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn('"code": "E_CONST"', r.stdout)
            self.assertIn('"line": 2', r.stdout)

    def test_negatives(self):
        cases = [
            ("const A: i64 = 1\nconst A: i64 = 2\n"
             "fn main() { println(A) }",
             "E_REDECLARE", "duplicate const A"),
            ("const f: i64 = 1\nfn f() -> i64 { return 2 }\n"
             "fn main() { println(f) }",
             "E_REDECLARE", "duplicate const f"),
            ("struct P { x: i64 }\nconst P: i64 = 1\n"
             "fn main() { println(P) }",
             "E_REDECLARE", "duplicate const P"),
            ("type A = i64\nconst A: i64 = 1\n"
             "fn main() { println(A) }",
             "E_REDECLARE", "duplicate type alias A"),
            ("const Vec: i64 = 1\nfn main() { println(1) }",
             "E_REDECLARE", "reserved name"),
            ("const println: i64 = 1\nfn main() { println(1) }",
             "E_REDECLARE", "reserved name"),
            ("const fn: i64 = 1\nfn main() { println(1) }",
             "E_PARSE", "is a keyword"),
            ("const A: i64 = NOPE + 1\n"
             "fn main() { println(A) }",
             "E_NAME", "unknown name 'NOPE' in const initializer"),
            ("const A: i64 = B + 1\nconst B: i64 = A + 1\n"
             "fn main() { println(A) }",
             "E_CONST", "const cycle: A -> B -> A"),
            ("const A: i64 = \"hi\"\nfn main() { println(A) }",
             "E_TYPE", "const A declared i64 but given str"),
            ("fn f() -> i64 { return 1 }\nconst A: i64 = f()\n"
             "fn main() { println(A) }",
             "E_CONST", "not constant: a function call"),
            ("const A: Vec<i64> = [1]\nfn main() { println(1) }",
             "E_CONST", "consts are i64, f64, bool, or str only"),
            ("const A: i64 = 9223372036854775807 + 1\n"
             "fn main() { println(A) }",
             "E_CONST", "overflows i64"),
            ("const A: i64 = 1 / 0\nfn main() { println(A) }",
             "E_CONST", "const division by zero"),
            ("const A: i64 = 1 << 64\nfn main() { println(A) }",
             "E_CONST", "shift count 64 out of range"),
            ("const A: f64 = 1.0 / 0.0\n"
             "fn main() { println(A) }",
             "E_CONST", "not a finite f64"),
            ("const A: i64 = 1\n"
             "fn main() { A = 2\n println(A) }",
             "E_IMMUTABLE", "cannot assign to const A"),
            ("const A: i64 = 1\n"
             "fn main() { A++\n println(A) }",
             "E_IMMUTABLE", "cannot assign to const A"),
            ("const A: i64 = 1\n"
             "fn f(x: &i64) -> i64 { return x }\n"
             "fn main() { println(f(&A)) }",
             "E_BORROW", "cannot borrow const A"),
            ("const A = 1\nfn main() { println(A) }",
             "E_PARSE", "needs a type annotation"),
            ("fn main() { val x = 1\n"
             "    match x { y => println(y), "
             "_ => println(0) } }",
             "E_MATCH", "bare name 'y' is not a match pattern"),
            ("const A: f64 = 1.5\nfn main() { val x = 1\n"
             "    match x { A => println(1), "
             "_ => println(0) } }",
             "E_MATCH", "match patterns are"),
            ("const A: str = \"x\"\n"
             "fn main() { val xs: [i64; A] = [1]\n"
             "    println(xs[0]) }",
             "E_CONST", "array size const A is str, not i64"),
            ("fn main() { val xs: [i64; NOPE] = [1]\n"
             "    println(xs[0]) }",
             "E_NAME", "unknown const 'NOPE' as array size"),
            # Validated even when unused, like slice-71 aliases.
            ("const A: i64 = 1 / 0\nfn main() { println(1) }",
             "E_CONST", "const division by zero"),
            # `const` stays contextual: an ordinary name works.
            ("fn main() { val const = 41\n"
             "    println(const + 1) }",
             None, None),
        ]
        for src, code, needle in cases:
            with tempfile.TemporaryDirectory() as td:
                r = check(src + "\n", td)
                if code is None:
                    self.assertEqual(r.returncode, 0,
                                     (src, r.stderr))
                else:
                    self.assertNotEqual(r.returncode, 0, src)
                    self.assertIn(f"error[{code}]", r.stderr,
                                  (src, r.stderr))
                    self.assertIn(needle, r.stderr,
                                  (src, r.stderr))

    def test_asan_ubsan(self):
        cc = shutil.which("gcc") or shutil.which("clang")
        if not cc:
            self.skipTest("no C compiler for sanitizer run")
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "prog.kat")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("#strict\n" + PROG)
            c = os.path.join(td, "prog.c")
            exe = os.path.join(td, "prog")
            r = subprocess.run(
                KATC + ["build", path, "-o", exe,
                        "--emit-c", c],
                capture_output=True, text=True, timeout=120,
                cwd=td)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run(
                [cc, "-std=c99", "-Wall", "-Wextra", "-Werror",
                 "-fsanitize=address,undefined",
                 "-fno-sanitize-recover=all", "-g", c,
                 "-o", exe, "-lm", "-lpthread", "-ldl"],
                capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            env = dict(os.environ, ASAN_OPTIONS="detect_leaks=0")
            r = subprocess.run([exe], capture_output=True,
                               text=True, timeout=60, env=env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(r.stdout, EXPECTED)


if __name__ == "__main__":
    unittest.main()
