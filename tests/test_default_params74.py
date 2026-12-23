#!/usr/bin/env python3
"""Slice 74: default parameter values.

`fn greet(name: str, punct: str = "!")` may be called
`greet("kaity")`. Defaults are trailing only, evaluated fresh on
every call in the defining file's scope (a chain of synthetic
wrapper fns, one per omitted arity), so a default may use earlier
parameters -- including earlier defaulted ones -- private helpers
and consts of its own module, and an owned default (Vec/str/
struct/closure) is a new value per call, never shared. Methods,
associated fns, generic fns and fallible fns all take defaults;
defaults are checked even when every call supplies the argument.
Borrow parameters, extern fns, trait signatures and `self` take
no default (pointed errors). A fn used as a value keeps its full
arity. Both backends emit the wrappers unchanged.
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = """fn greet(name: str, punct: str = "!") {
    println("hi {name}{punct}")
}
fn add(a: i64, b: i64 = a + 1, c: i64 = b + 1) -> i64 {
    return a + b + c
}
fn side() -> i64 {
    println("side")
    return 9
}
fn f(a: i64, b: i64 = side()) -> i64 { return a + b }
fn fresh(xs: Vec<i64> = [1, 2]) -> i64 {
    var ys = xs
    ys.push(3)
    return len(ys)
}
struct Counter { n: i64 }
impl Counter {
    fn bump(&mut self, by: i64 = 1) { self.n += by }
    fn label(self, prefix: str = "n=") -> str {
        return prefix + strOf(self.n)
    }
    fn make(start: i64 = 41) -> Counter {
        return Counter { n: start }
    }
}
fn pick<T>(x: T, fallback: Vec<T> = []) -> i64 {
    return len(fallback)
}
fn load(path: str, retries: i64 = 2) -> i64 ! str {
    if retries < 0 { return Err("bad") }
    return len(path) + retries
}
fn apply(g: fn(i64) -> i64 = |x: i64| x * 2, v: i64 = 21) -> i64 {
    return g(v)
}
fn maybe(o: Option<i64> = None) -> i64 { return o else 7 }
fn main() {
    greet("kaity")
    greet("kaity", "?")
    println(add(10))
    println(add(10, 20))
    println(add(10, 20, 30))
    println(f(1, 2))
    println(f(1))
    println(fresh())
    println(fresh())
    var c = Counter.make()
    c.bump()
    c.bump(10)
    println(c.label())
    println(c.label("count:"))
    println(pick("x"))
    println(pick(7, [1, 2, 3]))
    println(load("abc") else -1)
    println(load("abc", 5) else -1)
    println(apply())
    println(apply(|x: i64| x + 1))
    println(maybe())
    println(maybe(Some(3)))
    defer println(f(100))
    println("body")
    println(allocLive())
}
"""
EXPECTED = ("hi kaity!\nhi kaity?\n33\n51\n60\n3\nside\n10\n3\n3\n"
            "n=52\ncount:52\n0\n3\n5\n8\n42\n22\n7\n3\nbody\n"
            "0\nside\n109\n")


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


class DefaultParams74(unittest.TestCase):
    def test_both_backends(self):
        for target in (None, "llvm"):
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(PROG, target, td)
                self.assertEqual(r.returncode, 0,
                                 (target, r.stdout, r.stderr))
                self.assertEqual(r.stdout, EXPECTED, target)

    def test_safecall_default_method(self):
        src = ("struct Counter { n: i64 }\n"
               "impl Counter {\n"
               "    fn label(self, prefix: str = \"n=\")"
               " -> str {\n"
               "        return prefix + strOf(self.n)\n"
               "    }\n"
               "}\n"
               "fn main() {\n"
               "    val g: Option<Counter> = "
               "Some(Counter { n: 1 })\n"
               "    println(g?.label() else \"none\")\n"
               "}\n")
        for target in (None, "llvm"):
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(src, target, td)
                self.assertEqual(r.returncode, 0,
                                 (target, r.stdout, r.stderr))
                self.assertEqual(r.stdout, "n=1\n", target)

    def test_nonstrict(self):
        src = ("fn greet(name: str, punct: str = \"!\") {\n"
               "    println(\"hi {name}{punct}\")\n"
               "}\n"
               "fn main() { greet(\"kaity\") }\n")
        for target in (None, "llvm"):
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(src, target, td,
                                  mode="#nonstrict")
                self.assertEqual(r.returncode, 0,
                                 (target, r.stdout, r.stderr))
                self.assertEqual(r.stdout, "hi kaity!\n", target)

    def test_import_private_default(self):
        # The default evaluates in the defining file: it may use
        # that file's private helper and const, invisible here.
        lib = ("#strict\n"
               "const STEP: i64 = 5\n"
               "fn helper() -> i64 { return STEP * 2 }\n"
               "pub fn go(x: i64, y: i64 = helper()) -> i64 {\n"
               "    return x + y\n"
               "}\n")
        for target in (None, "llvm"):
            with tempfile.TemporaryDirectory() as td:
                with open(os.path.join(td, "lib.kat"), "w",
                          encoding="utf-8") as fh:
                    fh.write(lib)
                r = build_and_run(
                    'import "lib.kat"\n'
                    "fn main() {\n"
                    "    println(go(1))\n"
                    "    println(go(1, 2))\n"
                    "}\n", target, td)
                self.assertEqual(r.returncode, 0,
                                 (target, r.stdout, r.stderr))
                self.assertEqual(r.stdout, "11\n3\n", target)

    def test_fmt_round_trip(self):
        src = ("#strict\n"
               "fn greet(name: str,punct: str=\"!\") {\n"
               "    println(\"hi {name}{punct}\")\n"
               "}\n"
               "fn main() { greet(\"kaity\") }\n")
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "prog.kat")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(src)
            r = subprocess.run(KATC + ["fmt", path],
                               capture_output=True, text=True,
                               timeout=60, cwd=td)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('fn greet(name: str, punct: str = "!")',
                          r.stdout)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(r.stdout)
            r2 = subprocess.run(KATC + ["fmt", path],
                                capture_output=True, text=True,
                                timeout=60, cwd=td)
            self.assertEqual(r2.stdout, r.stdout)  # idempotent

    def test_negatives(self):
        cases = [
            ("fn f(a: i64 = 1, b: i64) -> i64 { return a + b }\n"
             "fn main() { println(f()) }",
             "E_PARSE", "defaults are trailing"),
            ("fn f(a: &i64 = 1) -> i64 { return a }\n"
             "fn main() { println(f()) }",
             "E_BORROW", "cannot have a default"),
            ("fn f(a: &mut i64 = 1) -> i64 { return a }\n"
             "fn main() { println(f()) }",
             "E_BORROW", "cannot have a default"),
            # Checked even though the only call supplies it.
            ("fn f(a: i64, b: i64 = \"x\") -> i64 {\n"
             "    return a + b\n"
             "}\n"
             "fn main() { println(f(1, 2)) }",
             "E_TYPE", "f parameter 'b' is i64, got str"),
            ("fn f(a: i64 = missing()) -> i64 { return a }\n"
             "fn main() { println(f(1)) }",
             "E_NAME", "unknown function 'missing'"),
            ("fn f(a: i64, b: i64 = c) -> i64 { return a + b }\n"
             "fn main() { println(f(1)) }",
             "E_NAME", "unknown name 'c'"),
            ("fn f(a: i64, b: i64 = 2) -> i64 { return a + b }\n"
             "fn main() { println(f()) }",
             "E_ARITY", "f takes 1..2 argument(s)"),
            ("fn f(a: i64, b: i64 = 2) -> i64 { return a + b }\n"
             "fn main() { println(f(1, 2, 3)) }",
             "E_ARITY", "f takes 1..2 argument(s)"),
            ("struct S { n: i64 }\n"
             "impl S {\n"
             "    fn m(self, x: i64 = 1) -> i64 { return x }\n"
             "}\n"
             "fn main() {\n"
             "    val s = S { n: 1 }\n"
             "    println(s.m(1, 2))\n"
             "}",
             "E_ARITY", "S.m takes 0..1 argument(s)"),
            ("struct S { n: i64 }\n"
             "impl S {\n"
             "    fn m(self, x: i64 = \"s\", y: i64 = 2)"
             " -> i64 { return x + y }\n"
             "}\n"
             "fn main() {\n"
             "    val s = S { n: 1 }\n"
             "    println(s.m())\n"
             "}",
             "E_TYPE", "S.m parameter 'x' is i64, got str"),
            ("extern fn puts(s: &str = \"x\") -> i64\n"
             "fn main() { println(1) }",
             "E_FFI", "extern fn parameters take no default"),
            ("trait T { fn m(self, x: i64 = 1) -> i64 }\n"
             "fn main() { println(1) }",
             "E_TRAIT", "trait method parameters take no default"),
            ("struct S { n: i64 }\n"
             "impl S { fn m(self = 1) -> i64 { return 1 } }\n"
             "fn main() { println(1) }",
             "E_PARSE", "self takes no default value"),
            # A fn value keeps its full arity.
            ("fn greet(name: str, punct: str = \"!\") {\n"
             "    println(name + punct)\n"
             "}\n"
             "fn main() {\n"
             "    val g = greet\n"
             "    g(\"kaity\")\n"
             "}",
             "E_ARITY", "closure takes 2 argument(s), got 1"),
        ]
        for src, code, needle in cases:
            with tempfile.TemporaryDirectory() as td:
                r = check(src, td)
                self.assertNotEqual(r.returncode, 0, src)
                self.assertIn(f"error[{code}]", r.stderr, src)
                self.assertIn(needle, r.stderr, src)
                self.assertNotIn("__kat_default", r.stderr, src)

    def test_asan_ubsan(self):
        gcc = shutil.which("gcc")
        if not gcc:
            self.skipTest("gcc unavailable")
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "prog.kat")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("#strict\n" + PROG)
            c_path = os.path.join(td, "prog.c")
            r = subprocess.run(
                KATC + ["build", path, "--target", "c",
                        "-o", c_path],
                capture_output=True, text=True, timeout=120, cwd=td)
            self.assertEqual(r.returncode, 0, r.stderr)
            exe = os.path.join(td, "prog-asan")
            r = subprocess.run(
                [gcc, "-std=c99", "-Wall", "-Wextra", "-Werror",
                 "-fsanitize=address,undefined",
                 "-fno-sanitize-recover=all", c_path, "-o", exe,
                 "-lm", "-pthread"],
                capture_output=True, text=True, timeout=180, cwd=td)
            self.assertEqual(r.returncode, 0, r.stderr)
            env = dict(os.environ, ASAN_OPTIONS="detect_leaks=0")
            r = subprocess.run([exe], capture_output=True,
                               text=True, timeout=30, cwd=td,
                               env=env, stdin=subprocess.DEVNULL)
            self.assertEqual(r.returncode, 0,
                             (r.stdout, r.stderr))
            self.assertEqual(r.stdout, EXPECTED)


if __name__ == "__main__":
    unittest.main()
