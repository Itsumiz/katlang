#!/usr/bin/env python3
"""Slice 58: Option/Result match patterns, both backends.

Before: `match o { Some(x) => ..., None => ... }` was
E_MATCH (bare name is not a pattern) -- classifying an
Option/Result needed isSome/unwrap chains or else-err.
Now Some(x)/None/Ok(x)/Err(e) (qualified Option.Some(x)
too) work in statement and expression match, with guards,
or-patterns without bindings, nested Option, &Option
scrutinees, generic Option<T>, and pointed errors for the
wrong family / None(x) / missing or duplicate arms.
Bindings are views like enum payloads: owned payloads
cannot move out in #strict (E_MOVE), fresh scrutinees drop
at statement end (allocLive flat).

Also fixed en route: generic-clone substitution treated a
pattern's plain-name `variant` as a constructor tuple and
ICE'd on any match inside a generic fn.
"""
import os, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

BODY = """enum Shape { Circle(f64), None }
fn show(o: Option<str>) -> str {
    return match o {
        Some(s) if len(s) > 2 => "long {s}",
        Some(s) => "short {s}",
        None => "none",
    }
}
fn code(r: &Result<i64, str>) -> i64 {
    return match r { Ok(v) => v, Err(e) => 0 - len(e) }
}
fn has<T>(o: Option<T>) -> bool {
    match o { Some(_) => return true, None => return false }
}
fn shapeName<T>(s: Shape, _x: T) -> str {
    return match s {
        Shape.Circle(r) => "circle {r}",
        Shape.None => "none",
    }
}
fn main() {
    println(show(Some("hello" + "")))
    println(show(Some("hi" + "")))
    println(show(None))
    val ok: Result<i64, str> = Ok(41)
    val bad: Result<i64, str> = Err("bad!" + "")
    println(code(&ok))
    println(code(&bad))
    val o1: Option<str> = Some("x" + "")
    println(has(o1))
    val o2: Option<str> = None
    println(has(o2))
    println(shapeName(Shape.Circle(2.0), 1))
    val nested: Option<Option<i64>> = Some(Some(3))
    match nested {
        Some(inner) => match inner {
            Some(v) => println(v), None => println(1) },
        None => println(0),
    }
    val q: Option<i64> = Some(9)
    match q {
        Option.Some(x) => println(x),
        Option.None => println(0),
    }
    match q { Some | None => println("either") }
    var total = 0
    for i in 0..6 {
        var o: Option<i64> = None
        if i % 2 == 0 { o = Some(i) }
        match o {
            Some(v) => total += v,
            None => total += 100,
        }
    }
    println(total)
    val base = allocLive()
    for _i in 0..50 {
        val o: Option<str> = Some(toUpper("abc"))
        match o {
            Some(s) => println(len(s)),
            None => println(0),
        }
        val r: Result<str, str> = Err(toUpper("no"))
        println(match r {
            Ok(v) => len(v), Err(e) => len(e) })
    }
    println(allocLive() == base)
}
"""
EXPECTED = ("long hello\nshort hi\nnone\n41\n-4\ntrue\nfalse\n"
            "circle 2.0\n3\n9\neither\n306\n"
            + "3\n2\n" * 50 + "true\n")


def build_and_run(src, target):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(src)
        exe = os.path.join(td, "prog")
        args = ["build", path, "-o", exe]
        if target:
            args += ["--target", target]
        r = subprocess.run(KATC + args, capture_output=True,
                           text=True, timeout=120, cwd=td)
        if r.returncode != 0:
            return r
        return subprocess.run([exe], capture_output=True,
                              text=True, timeout=60, cwd=td,
                              stdin=subprocess.DEVNULL)


def check(src):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(src)
        return subprocess.run(KATC + ["check", path],
                              capture_output=True, text=True,
                              timeout=60)


class OptionResultMatch58(unittest.TestCase):
    def test_match_strict(self):
        for target in (None, "llvm"):
            with self.subTest(target=target or "c99"):
                r = build_and_run("#strict\n" + BODY, target)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                self.assertEqual(r.stdout, EXPECTED)
                self.assertNotIn("warning", r.stderr)

    def test_match_nonstrict(self):
        for target in (None, "llvm"):
            with self.subTest(target=target or "c99"):
                r = build_and_run("#nonstrict\n" + BODY, target)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                # allocLive counts uncollected garbage in
                # #nonstrict; everything else is identical.
                self.assertEqual(
                    r.stdout.rsplit("\n", 2)[0],
                    EXPECTED.rsplit("\n", 2)[0])

    def test_errors_pointed(self):
        cases = [
            ("val o: Option<i64> = Some(1)\n"
             "    match o { Some(x) => println(x) }",
             "E_MATCH", "missing None"),
            ("val r: Result<i64, str> = Ok(1)\n"
             "    match r { Ok(v) => println(v) }",
             "E_MATCH", "missing Err"),
            ("val o: Option<i64> = Some(1)\n"
             "    match o { Ok(x) => println(x), "
             "_ => println(0) }",
             "E_MATCH", "Some(x)/None"),
            ("val r: Result<i64, str> = Ok(1)\n"
             "    match r { Some(x) => println(x), "
             "_ => println(0) }",
             "E_MATCH", "Ok(x)/Err(e)"),
            ("val o: Option<i64> = None\n"
             "    match o { None(x) => println(x), "
             "Some(y) => println(y) }",
             "E_MATCH", "unit variant"),
            ("val o: Option<i64> = Some(1)\n"
             "    match o { Some(x) => println(x), "
             "Some(y) => println(y), None => println(0) }",
             "E_MATCH", "duplicate match pattern"),
            ("match 1 { Some(x) => println(x), "
             "_ => println(0) }",
             "E_MATCH", "matched value is i64"),
            ("val o: Option<i64> = Some(1)\n"
             "    match o { Option.Ok(x) => println(x), "
             "_ => println(0) }",
             "E_NAME", "Option has no variant 'Ok'"),
            ("val r: Result<str, str> = Err(\"e\" + \"\")\n"
             "    println(match r { Ok(v) => v, "
             "Err(e) => e })",
             "E_MOVE", "partial move"),
        ]
        for body, code, needle in cases:
            with self.subTest(code=code, body=body[:40]):
                src = ("#strict\nfn main() {\n    " + body +
                       "\n}\n")
                r = check(src)
                self.assertNotEqual(r.returncode, 0, r.stderr)
                self.assertIn(code, r.stderr)
                self.assertIn(needle, r.stderr)

    def test_fmt_preserves_patterns(self):
        src = ("#strict\nfn main() {\n"
               "    val o: Option<i64> = Some(1)\n"
               "    match o {\n"
               "        Some(x) if x > 0 => println(x),\n"
               "        Some(x) => println(0),\n"
               "        None => println(-1),\n"
               "    }\n}\n")
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "prog.kat")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(src)
            r = subprocess.run(KATC + ["fmt", path],
                               capture_output=True, text=True,
                               timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("Some(x) if x > 0 =>", r.stdout)
            self.assertIn("None => println(-1)", r.stdout)


if __name__ == "__main__":
    unittest.main()
