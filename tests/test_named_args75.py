#!/usr/bin/env python3
"""Slice 75: named arguments.

`f(b: 2, a: 1)` binds by parameter name on user functions,
methods, associated fns, trait methods and struct constructors
(`Point(y: 2, x: 1)`). The checker reorders the argument list
into parameter order before anything else sees the call, so
move/borrow checks and both backends handle an ordinary
positional call. Evaluation order between arguments is
unspecified (pre-existing for positional calls too: LLVM goes
left to right, the C compiler chooses -- gcc evaluates
right-to-left), so the tests pin no inter-argument order. Positional arguments come first and
fill from the left (the pipe value is positional argument 1, a
trailing lambda binds the last parameter); the supplied set
must be a prefix of the parameters, so trailing defaulted
parameters may be omitted but never skipped over. Builtins,
closure calls, builtin methods and variant payloads have no
parameter names in their contract and reject named arguments
pointedly instead of silently going positional.
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = """fn greet(name: str, punct: str = "!") {
    println("hi {name}{punct}")
}
fn add(a: i64, b: i64 = 10, c: i64 = 100) -> i64 {
    return a + b + c
}
fn side(tag: str, v: i64) -> i64 {
    println(tag)
    return v
}
fn run(times: i64, cb: fn(i64) -> i64) -> i64 {
    return cb(times)
}
struct Point { x: i64, y: i64 }
impl Point {
    fn scaled(self, factor: i64, offset: i64 = 0) -> i64 {
        return (self.x + self.y) * factor + offset
    }
    fn make(x: i64, y: i64 = 7) -> Point {
        return Point { x: x, y: y }
    }
}
fn pick<T>(x: T, fallback: i64 = 3) -> i64 { return fallback }
fn total(xs: Vec<i64>, scale: i64) -> i64 {
    var s = 0
    for v in xs { s += v }
    return s * scale
}
fn main() {
    greet(punct: "?", name: "kaity")
    greet(name: "kaity")
    println(add(c: 1, b: 2, a: 3))
    println(add(1, c: 5, b: 2))
    println(add(a: 1))
    println(1 |> add(b: 2))
    println(add(b: side("B", 2), a: 1))
    println(run(times: 21) { |x: i64| x * 2 })
    val p = Point(y: 4, x: 3)
    println(p.scaled(offset: 1, factor: 2))
    val q = Point.make(y: 1, x: 2)
    println(q.x + q.y)
    println(pick(fallback: 9, x: "s"))
    println(total(scale: 2, xs: [1, 2, 3]))
    println(allocLive())
}
"""
EXPECTED = ("hi kaity?\nhi kaity!\n6\n8\n111\n103\nB\n103\n42\n"
            "15\n3\n9\n12\n0\n")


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


class NamedArgs75(unittest.TestCase):
    def test_both_backends(self):
        for target in (None, "llvm"):
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(PROG, target, td)
                self.assertEqual(r.returncode, 0,
                                 (target, r.stdout, r.stderr))
                self.assertEqual(r.stdout, EXPECTED, target)

    def test_nonstrict_and_safecall_and_trait(self):
        src = ("struct Counter { n: i64 }\n"
               "impl Counter {\n"
               "    fn label(self, prefix: str = \"n=\")"
               " -> str {\n"
               "        return prefix + strOf(self.n)\n"
               "    }\n"
               "}\n"
               "trait Bump { fn bump(self, by: i64) -> i64 }\n"
               "struct P { x: i64 }\n"
               "impl Bump for P {\n"
               "    fn bump(self, by: i64) -> i64 {\n"
               "        return self.x + by\n"
               "    }\n"
               "}\n"
               "fn useBump<T: Bump>(v: T) -> i64 {\n"
               "    return v.bump(by: 5)\n"
               "}\n"
               "fn main() {\n"
               "    val g: Option<Counter> = "
               "Some(Counter { n: 1 })\n"
               "    println(g?.label(prefix: \"c:\")"
               " else \"none\")\n"
               "    println(useBump(P { x: 10 }))\n"
               "}\n")
        for mode in ("#strict", "#nonstrict"):
            for target in (None, "llvm"):
                with tempfile.TemporaryDirectory() as td:
                    r = build_and_run(src, target, td, mode=mode)
                    self.assertEqual(
                        r.returncode, 0,
                        (mode, target, r.stdout, r.stderr))
                    self.assertEqual(r.stdout, "c:1\n15\n",
                                     (mode, target))

    def test_import_qualified_named(self):
        lib = ("#strict\n"
               "pub fn go(x: i64, y: i64 = 10) -> i64 {\n"
               "    return x + y\n"
               "}\n")
        for target in (None, "llvm"):
            with tempfile.TemporaryDirectory() as td:
                with open(os.path.join(td, "lib.kat"), "w",
                          encoding="utf-8") as fh:
                    fh.write(lib)
                r = build_and_run(
                    'import "lib.kat" as lib\n'
                    "fn main() {\n"
                    "    println(go(y: 1, x: 2))\n"
                    "    println(lib.go(x: 3))\n"
                    "}\n", target, td)
                self.assertEqual(r.returncode, 0,
                                 (target, r.stdout, r.stderr))
                self.assertEqual(r.stdout, "3\n13\n", target)

    def test_fmt_round_trip(self):
        src = ("#strict\n"
               "fn greet(name: str, punct: str = \"!\") {\n"
               "    println(\"hi {name}{punct}\")\n"
               "}\n"
               "fn main() { greet(punct:\"?\",name:\"kaity\") }\n")
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "prog.kat")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(src)
            r = subprocess.run(KATC + ["fmt", path],
                               capture_output=True, text=True,
                               timeout=60, cwd=td)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('greet(punct: "?", name: "kaity")',
                          r.stdout)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(r.stdout)
            r2 = subprocess.run(KATC + ["fmt", path],
                                capture_output=True, text=True,
                                timeout=60, cwd=td)
            self.assertEqual(r2.stdout, r.stdout)

    def test_asan_ubsan_c99(self):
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
                capture_output=True, text=True, timeout=120,
                cwd=td)
            self.assertEqual(r.returncode, 0, r.stderr)
            exe = os.path.join(td, "prog-asan")
            r = subprocess.run(
                [gcc, "-std=c99", "-Wall", "-Wextra", "-Werror",
                 "-fsanitize=address,undefined",
                 "-fno-sanitize-recover=all", c_path, "-o", exe,
                 "-lm", "-pthread"],
                capture_output=True, text=True, timeout=180,
                cwd=td)
            self.assertEqual(r.returncode, 0, r.stderr)
            env = dict(os.environ, ASAN_OPTIONS="detect_leaks=0")
            r = subprocess.run([exe], capture_output=True,
                               text=True, timeout=30, cwd=td,
                               env=env, stdin=subprocess.DEVNULL)
            self.assertEqual(r.returncode, 0,
                             (r.stdout, r.stderr))
            self.assertEqual(r.stdout, EXPECTED)

    def test_negatives(self):
        cases = [
            ("fn f(a: i64, b: i64) -> i64 { return a + b }\n"
             "fn main() { println(f(a: 1, z: 2)) }",
             "E_NAME", "has no parameter 'z'"),
            ("fn f(a: i64, b: i64) -> i64 { return a + b }\n"
             "fn main() { println(f(1, a: 2)) }",
             "E_ARITY", "given twice"),
            ("fn f(a: i64, b: i64) -> i64 { return a + b }\n"
             "fn main() { println(f(a: 1, a: 2)) }",
             "E_ARITY", "given twice"),
            ("fn f(a: i64, b: i64) -> i64 { return a + b }\n"
             "fn main() { println(f(b: 2)) }",
             "E_ARITY", "argument 'a' is missing"),
            ("fn f(a: i64, b: i64 = 1, c: i64 = 2) -> i64 {\n"
             "    return a + b + c\n"
             "}\n"
             "fn main() { println(f(a: 1, c: 3)) }",
             "E_ARITY", "cannot skip defaulted parameter 'b'"),
            ("fn f(a: i64, b: i64) -> i64 { return a + b }\n"
             "fn main() { println(f(b: 2, 1)) }",
             "E_ARITY", "positional argument after a named"),
            ("fn f(a: i64) -> i64 { return a }\n"
             "fn main() { println(f(a: 1, b: 2)) }",
             "E_NAME", "has no parameter 'b'"),
            ("fn main() { println(x: 1) }",
             "E_ARITY", "builtin println takes positional"),
            ("fn main() {\n"
             "    val g = |x: i64| x + 1\n"
             "    println(g(x: 1))\n"
             "}",
             "E_ARITY", "closure call takes positional"),
            ("fn main() {\n"
             "    var xs: Vec<i64> = []\n"
             "    xs.push(v: 1)\n"
             "}",
             "E_ARITY", "builtin method push takes positional"),
            ("enum Shape { Circle(f64), Unit }\n"
             "fn main() { val s = Shape.Circle(r: 1.5) }",
             "E_ARITY", "one unnamed payload"),
            ("struct P { x: i64, y: i64 }\n"
             "fn main() { val p = P(x: 1, x: 2) }",
             "E_ARITY", "given twice"),
            ("struct P { x: i64, y: i64 }\n"
             "fn main() { val p = P(y: 2) }",
             "E_ARITY", "argument 'x' is missing"),
            # Move checking sees the reordered call: xs is
            # consumed by the named argument either way.
            ("fn total(xs: Vec<i64>, scale: i64) -> i64 {\n"
             "    return len(xs) * scale\n"
             "}\n"
             "fn main() {\n"
             "    var xs: Vec<i64> = [1]\n"
             "    println(total(scale: 2, xs: xs))\n"
             "    println(len(xs))\n"
             "}",
             "E_MOVE", "moved"),
        ]
        for src, code, frag in cases:
            with tempfile.TemporaryDirectory() as td:
                r = check(src, td)
                self.assertNotEqual(r.returncode, 0, src)
                self.assertIn(f"error[{code}]", r.stderr,
                              (src, r.stderr))
                self.assertIn(frag, r.stderr, (src, r.stderr))


if __name__ == "__main__":
    unittest.main()
