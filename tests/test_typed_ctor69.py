#!/usr/bin/env python3
"""Slice 69: explicit type arguments on type-qualified calls.

`Vec<i64>.new()`, `Map<str, i64>.new()`, `Chan<i64>.new()` and
generic associated fns (`Pair<i64, str>.make(...)`) pin the type
arguments at the call site, so no annotation is needed in argument
or return position. Before, only `id<i64>(x)`, `Pair<i64,str> {...}`
and `vecNew<i64>()` accepted explicit type arguments; the
type-qualified form was a parse error, and the cannot-infer hint
still pointed at the pre-camelCase `vec_new<...>()` spelling.
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = """struct Pair<A, B> { a: A, b: B }
impl Pair<A, B> {
    fn empty() -> Vec<A> { return Vec<A>.new() }
    fn make(a: A, b: B) -> Pair<A, B> {
        return Pair { a: a, b: b }
    }
}
fn take(xs: Vec<i64>) -> i64 { return xs.len() }
fn main() {
    var v = Vec<i64>.new()
    v.push(3)
    v.push(4)
    println(v.get(0) + v.get(1))
    var m = Map<str, i64>.new()
    m.set("a", 7)
    println(m.get("a"))
    println(take(Vec<i64>.new()))
    val e = Pair<i64, str>.empty()
    println(e.len())
    val p = Pair<i64, str>.make(1, "x")
    println(p.b)
    var nested = Vec<Vec<i64>>.new()
    nested.push(v)
    println(nested.get(0).len())
}
"""
EXPECTED = "7\n7\n0\n0\nx\n2\n"


def build_and_run(src, target, td, extra=None):
    path = os.path.join(td, "prog.kat")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(src)
    if extra:
        for name, body in extra.items():
            with open(os.path.join(td, name), "w",
                      encoding="utf-8") as fh:
                fh.write(body)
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


def check(src, td, extra=None):
    path = os.path.join(td, "prog.kat")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(src)
    if extra:
        for name, body in extra.items():
            with open(os.path.join(td, name), "w",
                      encoding="utf-8") as fh:
                fh.write(body)
    return subprocess.run(KATC + ["check", path],
                          capture_output=True, text=True,
                          timeout=60, cwd=td)


class TypedCtor69(unittest.TestCase):
    def test_both_backends_modes(self):
        for mode in ("#strict", "#nonstrict"):
            for target in (None, "llvm"):
                with self.subTest(mode=mode,
                                  target=target or "c99"):
                    with tempfile.TemporaryDirectory() as td:
                        r = build_and_run(mode + "\n" + PROG,
                                          target, td)
                        self.assertEqual(r.returncode, 0, r.stderr)
                        self.assertEqual(r.stdout, EXPECTED)
                        self.assertEqual(r.stderr, "")

    def test_chan_typed_new(self):
        src = ("#nonstrict\nfn main() {\n"
               "    val c = Chan<i64>.new()\n"
               "    spawn { c.send(42) }\n"
               "    println(c.recv())\n}\n")
        for target in (None, "llvm"):
            with self.subTest(target=target or "c99"):
                with tempfile.TemporaryDirectory() as td:
                    r = build_and_run(src, target, td)
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertEqual(r.stdout, "42\n")

    def test_comparisons_still_parse(self):
        src = ("#strict\nfn main() {\n"
               "    val a = 1\n    val b = 2\n"
               "    println(a < b)\n    println(b > a)\n"
               "    var v = Vec<i64>.new()\n"
               "    println(v.len() < 1)\n}\n")
        with tempfile.TemporaryDirectory() as td:
            r = build_and_run(src, None, td)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout, "true\ntrue\ntrue\n")

    def test_negatives(self):
        cases = [
            ("var v = Vec<i64, str>.new()\n    println(v.len())",
             "error[E_GENERIC]: Vec takes 1 type argument(s), got 2"),
            ("var v = Map<str>.new()\n    println(v.len())",
             "error[E_GENERIC]: Map takes 2 type argument(s), got 1"),
            ("var v = Vec<Nope>.new()\n    println(v.len())",
             "unknown type 'Nope'"),
            ("var v = Vec<i64>.bogus()\n    println(1)",
             "error[E_NAME]: Vec has no constructor 'bogus'"),
            ("var v: Vec<str> = Vec<i64>.new()\n    println(v.len())",
             "declared Vec<str> but given Vec<i64>"),
            ("println(Foo<i64>.bar())",
             "unknown name 'Foo'"),
        ]
        for body, want in cases:
            with self.subTest(body=body):
                with tempfile.TemporaryDirectory() as td:
                    r = check("#strict\nfn main() {\n    "
                              + body + "\n}\n", td)
                    self.assertEqual(r.returncode, 1, r.stdout)
                    self.assertIn(want, r.stderr)

    def test_assoc_negatives(self):
        pre = ("#strict\n"
               "struct Pair<A, B> { a: A, b: B }\n"
               "impl Pair<A, B> {\n"
               "    fn make(a: A, b: B) -> Pair<A, B> {\n"
               "        return Pair { a: a, b: b }\n    }\n}\n"
               "struct Plain { x: i64 }\n"
               "impl Plain {\n"
               "    fn make() -> Plain { return Plain { x: 1 } }\n"
               "}\nfn main() {\n    ")
        cases = [
            ('val p = Pair<i64, str>.make("wrong", "x")\n'
             "    println(p.a)",
             "type parameter A is both i64 and str"),
            ("val p = Pair<i64>.make(1, \"x\")\n    println(p.a)",
             "Pair.make takes 2 type argument(s), got 1"),
            ("val p = Plain<i64>.make()\n    println(p.x)",
             "Plain.make is not generic"),
        ]
        for body, want in cases:
            with self.subTest(body=body):
                with tempfile.TemporaryDirectory() as td:
                    r = check(pre + body + "\n}\n", td)
                    self.assertEqual(r.returncode, 1, r.stdout)
                    self.assertIn(want, r.stderr)

    def test_cannot_infer_hint_is_camelcase(self):
        with tempfile.TemporaryDirectory() as td:
            r = check("#strict\nfn main() {\n"
                      "    println(Vec.new().len())\n}\n", td)
            self.assertEqual(r.returncode, 1)
            self.assertIn("Vec<i64>.new()", r.stderr)
            self.assertNotIn("vec_new", r.stderr)

    def test_private_type_arg_visibility(self):
        lib = ("#strict\nstruct Hidden { x: i64 }\n"
               "pub fn one() -> i64 { return 1 }\n")
        src = ('#strict\nimport "lib.kat"\nfn main() {\n'
               "    var v = Vec<Hidden>.new()\n"
               "    println(v.len())\n}\n")
        with tempfile.TemporaryDirectory() as td:
            r = check(src, td, extra={"lib.kat": lib})
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn("E_VIS", r.stderr)

    def test_asan_ubsan_strict(self):
        cc = shutil.which("gcc") or shutil.which("cc")
        if not cc:
            self.skipTest("no C compiler")
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "prog.kat")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("#strict\n" + PROG)
            c = os.path.join(td, "prog.c")
            r = subprocess.run(KATC + ["build", path,
                                       "--emit-c", c],
                               capture_output=True, text=True,
                               timeout=60, cwd=td)
            self.assertEqual(r.returncode, 0, r.stderr)
            exe = os.path.join(td, "prog")
            r = subprocess.run(
                [cc, "-std=c99", "-Wall", "-Wextra", "-Werror",
                 "-fsanitize=address,undefined",
                 "-fno-sanitize-recover=all", "-g", c,
                 "-o", exe, "-lm", "-lpthread", "-ldl"],
                capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            env = dict(os.environ, ASAN_OPTIONS="detect_leaks=1")
            r = subprocess.run([exe], capture_output=True,
                               text=True, timeout=60, env=env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(r.stdout, EXPECTED)


if __name__ == "__main__":
    unittest.main()
