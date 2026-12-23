#!/usr/bin/env python3
"""Slice 71: type aliases.

`type Scores = Map<str, i64>` / `type PairOf<T> = Pair<T, T>` is
another name for exactly the target type: no new type, no runtime
cost. Aliases expand in the checker before any declaration
registers, so C99 and LLVM see only the target type and cannot
disagree. An alias works everywhere its target does: annotations,
params/returns, struct fields, enum payloads, generic arguments,
borrows, arrays, fn types, trait bounds, and as a constructor /
variant / pattern head (Scores.new(), Colour.Red, PairOf { ... },
Maybe.Some(v)). `pub type` crosses modules like any pub decl;
private aliases stay private. Cycles, unknown targets, wrong
arity, duplicates and impl-on-alias are pointed errors. `type`
stays contextual, so it remains usable as an ordinary name.
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = """type Scores = Map<str, i64>
type Ints = Vec<i64>
type PairOf<T> = Pair<T, T>
type Maybe<T> = Option<T>
type Count = i64
type Handler = fn(i64) -> i64
struct Pair<A, B> { a: A, b: B }
enum Color { Red, Green }
type Colour = Color
struct Holder { xs: Ints, f: Handler }
fn total(s: Scores) -> Count {
    return s.getOr("a", 0) + s.getOr("b", 0)
}
fn first(xs: &Ints) -> i64 { return xs[0] }
fn shadow<Ints>(x: Ints) -> Ints { return x }
type Show = Display
fn show<T: Show>(x: T) -> str { return strOf(x) }
fn run() {
    var s: Scores = Scores.new()
    s["a"] = 40
    s["b"] = 2
    println(total(s))
    val p: PairOf<i64> = PairOf { a: 3, b: 4 }
    println(p.a + p.b)
    val m: Maybe<i64> = Maybe.Some(9)
    println(m.unwrapOr(0))
    val n: Maybe<i64> = Maybe.None
    println(n.unwrapOr(7))
    val c: Colour = Colour.Red
    match c {
        Colour.Red => println("red"),
        Colour.Green => println("green")
    }
    val h: Holder = Holder {
        xs: [5, 6],
        f: |x: i64| -> i64 { return x * 2 }
    }
    println(first(&h.xs))
    println(h.f(21))
    println(shadow("s"))
    println(show(1))
    println("{Ints.new().len()}")
}
fn main() {
    run()
    println(allocLive())
}
"""
EXPECTED = "42\n7\n9\n7\nred\n5\n42\ns\n1\n0\n0\n"

NONSTRICT = """type Ints = Vec<i64>
type Shared = Mutex<i64>
fn main() {
    var xs: Ints = [1, 2]
    xs.push(3)
    val m: Shared = Shared.new(5)
    println(m.lock { v => v + 1 })
    println(xs.len())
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


class TypeAlias71(unittest.TestCase):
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
                self.assertEqual(r.stdout, "6\n3\n", target)

    def test_imports_and_visibility(self):
        lib = ("#strict\n"
               "pub type Scores = Map<str, i64>\n"
               "type Secret = Vec<i64>\n"
               "pub fn make() -> Scores {\n"
               "    var s: Scores = Scores.new()\n"
               "    s[\"x\"] = 3\n"
               "    return s\n"
               "}\n")
        cases = [
            ('import "lib.kat"\n'
             'fn main() { val s: Scores = make()\n'
             '    println(s.getOr("x", 0)) }\n', 0, "3\n"),
            ('import "lib.kat" as lib\n'
             'fn main() { val s: lib.Scores = lib.make()\n'
             '    println(s.getOr("x", 0)) }\n', 0, "3\n"),
            ('import "lib.kat"\n'
             'fn main() { var s: Secret = Secret.new()\n'
             '    println(s.len()) }\n', 1, "E_VIS"),
            ('import "lib.kat" as lib\n'
             'fn main() { var s: lib.Secret = lib.Secret.new()\n'
             '    println(s.len()) }\n', 1, "E_VIS"),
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
            self.assertIn("type Scores = Map<str, i64>\n", r.stdout)
            self.assertIn("type PairOf<T> = Pair<T, T>\n", r.stdout)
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

    def test_negatives(self):
        cases = [
            ("type A = B\ntype B = Vec<A>\n"
             "fn main() { println(1) }",
             "E_TYPE", "type alias cycle: A -> B -> A"),
            ("type A = Vec<A>\nfn main() { println(1) }",
             "E_TYPE", "type alias cycle: A -> A"),
            ("type A = Nope\nfn main() { println(1) }",
             "E_NAME", "unknown type 'Nope' in type alias A"),
            ("type A<T> = Vec<T>\n"
             "fn main() { val x: A = A.new(); println(1) }",
             "E_GENERIC", "takes 1 type argument"),
            ("type A = i64\n"
             "fn main() { val x: A<i64> = 1; println(x) }",
             "E_GENERIC", "is not generic"),
            ("struct A { x: i64 }\ntype A = i64\n"
             "fn main() { println(1) }",
             "E_REDECLARE", "duplicate type alias A"),
            ("type A = i64\ntype A = str\n"
             "fn main() { println(1) }",
             "E_REDECLARE", "duplicate type alias A"),
            ("type Vec = i64\nfn main() { println(1) }",
             "E_REDECLARE", "reserved name"),
            ("struct P { x: i64 }\ntype Q = P\n"
             "impl Q { fn get(self) -> i64 { return self.x } }\n"
             "fn main() { println(1) }",
             "E_IMPL", "cannot impl methods on type alias Q"),
            ("type A<T: Display> = Vec<T>\n"
             "fn main() { println(1) }",
             "E_PARSE", "parameters take no bounds"),
            # The alias is the target type: a mismatch names the
            # target, never a silent retype.
            ("type A = Vec<i64>\n"
             "fn main() { val x: A = \"hi\"; println(1) }",
             "E_TYPE", "declared Vec<i64> but given str"),
            ("type A = Vec<i64>\n"
             "fn main() { val x = A { }; println(1) }",
             "E_GENERIC", "not a struct literal"),
            ("type A = i64\n"
             "fn main() { val x = A { }; println(1) }",
             "E_TYPE", "not a struct"),
            # `type` stays contextual: an ordinary name still works.
            ("fn main() { val type = 41\n"
             "    println(type + 1) }",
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
