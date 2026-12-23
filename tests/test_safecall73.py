#!/usr/bin/env python3
"""Slice 73: safe access `?.` (Kotlin steal).

`e?.a.b(c)` runs the whole member chain only when `e` is Some --
arguments included -- and yields `Option<chain type>`; on None the
chain (and its argument side effects) never runs. It desugars in
the parser to `e.map(|v| v.a.b(c))`, so move/drop/codegen are the
map rules on both backends, except a chain ending in `Option<V>`
flattens to `Option<V>` (lowered to andThen) so `a?.b?.c` chains
through nullable fields; plain `.map` keeps nesting. `?.` is
Option-only: on Result or a plain value it is a pointed E_TYPE at
the `?.`, and a void chain is E_TYPE (no Option<void>). An owned
field still cannot move out (`p?.name` is the partial-move error;
`p?.name.clone()` is the spelling). `(x?).field` stays
try-then-field.
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = """struct Inner { n: i64 }
struct P { inner: Inner, name: str, x: i64, tag: i64? }
impl P {
    fn greet(self) -> str { return "hi " + self.name }
    fn add(self, k: i64) -> i64 { return self.x + k }
}
fn side() -> i64 {
    println("side ran")
    return 3
}
fn getX(p: P?) -> i64? {
    return p?.x
}
fn peek(p: &P?) -> i64? {
    return p?.x
}
fn run() {
    val p: P? = Some(P { inner: Inner { n: 5 }, name: "kaity",
                          x: 7, tag: Some(1) })
    println(p?.x)
    val q: P? = Some(P { inner: Inner { n: 6 }, name: "mason",
                          x: 1, tag: None })
    println(q?.inner.n)
    val r: P? = None
    println(r?.x else 0 - 1)
    val r2: P? = None
    println(r2?.add(side()))
    val s: P? = Some(P { inner: Inner { n: 1 }, name: "kat",
                          x: 2, tag: Some(9) })
    println(s?.greet())
    val t: P? = Some(P { inner: Inner { n: 1 }, name: "kat",
                          x: 10, tag: None })
    println(t?.add(5))
    val u: P? = Some(P { inner: Inner { n: 1 }, name: "kat",
                          x: 0, tag: Some(3) })
    println(u?.tag)
    val v: P? = Some(P { inner: Inner { n: 1 }, name: "kat",
                          x: 0, tag: None })
    println(v?.tag)
    val w: P? = Some(P { inner: Inner { n: 1 }, name: "kat",
                          x: 0, tag: Some(3) })
    println(w.map(|p| p.tag))
    val a: P? = Some(P { inner: Inner { n: 1 }, name: "clone",
                          x: 0, tag: None })
    println(a?.name.clone())
    val xs: Vec<i64>? = Some([10, 20, 30])
    println(xs?.len())
    val ys: Vec<i64>? = Some([3, 1, 2])
    println(ys?.map { |n| n * 2 })
    println(getX(Some(P { inner: Inner { n: 0 }, name: "g",
                           x: 4, tag: None })))
    val held: P? = Some(P { inner: Inner { n: 0 }, name: "h",
                             x: 8, tag: None })
    println(peek(&held))
    println(held?.x)
}
fn main() {
    run()
    println(allocLive())
}
"""
EXPECTED = ("Some(7)\nSome(6)\n-1\nNone\nSome(\"hi kat\")\n"
            "Some(15)\nSome(3)\nNone\nSome(Some(3))\n"
            "Some(\"clone\")\nSome(3)\nSome([6, 2, 4])\n"
            "Some(4)\nSome(8)\nSome(8)\n0\n")

NONSTRICT = """struct P { name: str, x: i64 }
fn main() {
    val p: P? = Some(P { name: "kaity", x: 7 })
    println(p?.name)
    println(p?.x)
    val q: P? = None
    println(q?.name else "none")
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


class Safecall73(unittest.TestCase):
    def test_both_backends(self):
        for target in (None, "llvm"):
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(PROG, target, td)
                self.assertEqual(r.returncode, 0,
                                 (target, r.stdout, r.stderr))
                self.assertEqual(r.stdout, EXPECTED, target)
                self.assertNotIn("side ran", r.stdout)

    def test_nonstrict(self):
        for target in (None, "llvm"):
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(NONSTRICT, target, td,
                                  mode="#nonstrict")
                self.assertEqual(r.returncode, 0,
                                 (target, r.stdout, r.stderr))
                self.assertEqual(
                    r.stdout, "Some(\"kaity\")\nSome(7)\nnone\n",
                    target)

    @unittest.skipUnless(shutil.which("gcc")
                         or shutil.which("cc"),
                         "no C compiler for sanitizer gate")
    def test_body_asan_ubsan_c99(self):
        with tempfile.TemporaryDirectory() as td:
            kat = os.path.join(td, "prog.kat")
            with open(kat, "w", encoding="utf-8") as fh:
                fh.write("#strict\n" + PROG)
            c = os.path.join(td, "prog.c")
            r = subprocess.run(
                KATC + ["build", kat, "--emit-c", c,
                        "-o", os.path.join(td, "prog")],
                capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            exe = os.path.join(td, "prog-asan")
            cc = shutil.which("gcc") or shutil.which("cc")
            r = subprocess.run(
                [cc, "-std=c99", "-Wall", "-Wextra",
                 "-Werror", "-fsanitize=address,undefined",
                 "-fno-sanitize-recover=all", "-g", c,
                 "-o", exe, "-lm", "-lpthread", "-ldl"],
                capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            env = dict(os.environ, ASAN_OPTIONS="detect_leaks=1")
            r = subprocess.run([exe], capture_output=True,
                               text=True, timeout=120, env=env)
            self.assertEqual(r.returncode, 0,
                             r.stdout + r.stderr)
            self.assertEqual(r.stdout, EXPECTED)

    def test_negative_exact_codes_and_spans(self):
        cases = [
            # ?. on a plain value: E_TYPE at the ?.
            ("fn main() {\n"
             "    val p = 5\n"
             "    println(p?.x)\n"
             "}\n", "E_TYPE", "prog.kat:4:14",
             "?. needs an Option<T>"),
            # ?. on Result would lose the error.
            ("fn main() {\n"
             "    val r: Result<i64, str> = Ok(1)\n"
             "    println(r?.x)\n"
             "}\n", "E_TYPE", "prog.kat:4:14",
             "Result has no ?."),
            # Void chain: no Option<void>.
            ("struct P { x: i64 }\n"
             "impl P {\n"
             "    fn notify(self) { println(\"n\") }\n"
             "}\n"
             "fn main() {\n"
             "    val p: P? = Some(P { x: 1 })\n"
             "    println(p?.notify())\n"
             "}\n", "E_TYPE", "prog.kat:8:14",
             "?. chain returns void"),
            # Owned field cannot move out of the payload.
            ("struct P { name: str }\n"
             "fn main() {\n"
             "    val p: P? = Some(P { name: \"x\" })\n"
             "    println(p?.name)\n"
             "}\n", "E_MOVE", "prog.kat:5:16",
             "partial move"),
            # The receiver moves in #strict, like map.
            ("struct P { name: str, x: i64 }\n"
             "fn main() {\n"
             "    val p: P? = Some(P { name: \"x\", x: 1 })\n"
             "    println(p?.x)\n"
             "    println(p?.x)\n"
             "}\n", "E_MOVE", None, None),
            # ?. with nothing after it.
            ("fn main() {\n"
             "    val p: i64? = Some(1)\n"
             "    println(p?.)\n"
             "}\n", "E_PARSE", None,
             "?. needs a field or method"),
            # Unknown field names the payload type, not Option.
            ("struct P { x: i64 }\n"
             "fn main() {\n"
             "    val p: P? = Some(P { x: 1 })\n"
             "    println(p?.y)\n"
             "}\n", "E_NAME", None, None),
        ]
        for src, code, span, needle in cases:
            with tempfile.TemporaryDirectory() as td:
                r = check(src, td)
                self.assertNotEqual(r.returncode, 0, src)
                self.assertIn(f"error[{code}]", r.stderr, src)
                if span:
                    self.assertIn(span, r.stderr, src)
                if needle:
                    self.assertIn(needle, r.stderr, src)

    def test_try_after_safecall_and_paren_try(self):
        # (p?.x)? propagates None; (p?).x is try-then-field.
        src = ("struct P { x: i64 }\n"
               "fn a(p: P?) -> i64? {\n"
               "    val n = (p?.x)?\n"
               "    return Some(n + 1)\n"
               "}\n"
               "fn b(p: P?) -> i64? {\n"
               "    return Some((p?).x)\n"
               "}\n"
               "fn main() {\n"
               "    println(a(Some(P { x: 1 })))\n"
               "    println(a(None))\n"
               "    println(b(Some(P { x: 2 })))\n"
               "    println(b(None))\n"
               "}\n")
        for target in (None, "llvm"):
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(src, target, td)
                self.assertEqual(r.returncode, 0,
                                 (target, r.stdout, r.stderr))
                self.assertEqual(
                    r.stdout, "Some(2)\nNone\nSome(2)\nNone\n",
                    target)

    def test_fmt_round_trip(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "prog.kat")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("#strict\n" + PROG)
            r = subprocess.run(KATC + ["fmt", path],
                               capture_output=True, text=True,
                               timeout=60, cwd=td)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("println(p?.x)\n", r.stdout)
            self.assertIn("println(q?.inner.n)\n", r.stdout)
            self.assertIn("println(r2?.add(side()))\n", r.stdout)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(r.stdout)
            r2 = subprocess.run(KATC + ["fmt", path],
                                capture_output=True, text=True,
                                timeout=60, cwd=td)
            self.assertEqual(r2.returncode, 0, r2.stderr)
            self.assertEqual(r2.stdout, r.stdout)


if __name__ == "__main__":
    unittest.main()
