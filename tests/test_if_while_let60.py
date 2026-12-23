#!/usr/bin/env python3
"""Slice 60: if let / while let pattern conditions.

Before: classifying an Option/Result/enum for one case needed a
full match (or isSome/unwrap chains). Now
`if let Some(x) = o { } else { }`,
`while let Some(v) = next() { }`, and the value form
`val n = if let Some(v) = o { v } else { 0 }` desugar to the
two-arm match, so binding views (owned payloads cannot move
out in #strict), guards, or-patterns, move/loan merging, defer,
labels and both backends are shared with match. `let` stays an
ordinary name elsewhere: `val let = true; if let { }` parses.
"""
import os, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

BODY = """enum Shape { Circle(f64), Rect(f64), None }
enum One { Only }
fn drain(o: &mut Option<i64>) -> Option<i64> {
    if let Some(v) = o {
        o = if v > 1 { Some(v - 1) } else { None }
        return Some(v)
    }
    return None
}
fn has<T>(o: Option<T>) -> bool {
    if let Some(_) = o { return true }
    return false
}
fn get(o: Option<i64>, d: i64) -> i64 {
    if let Some(v) = o { return v }
    return d
}
fn main() {
    var o: Option<i64> = Some(3)
    var total = 0
    while let Some(v) = drain(&mut o) {
        defer println("d{v}")
        if v == 2 { continue }
        total += v
    }
    println(total)
    val e: Option<str> = Some("x")
    println(has(e))
    val e2: Option<str> = None
    println(has(e2))
    println(get(Some(4), 0))
    println(get(None, 9))
    val s = Shape.Circle(2.5)
    if let Shape.Circle(r) = s if r > 2.0 {
        println("big {r}")
    } else {
        println("small")
    }
    if let Shape.Rect(_) | Shape.Circle(_) = s {
        println("shape")
    }
    val one = One.Only
    if let One.Only = one { println("one") } else { println("never") }
    val r: Result<i64, str> = Err("bad")
    val msg = if let Err(e) = r { e + "" } else { "ok" }
    println(msg)
    val n = 7
    if let 7 = n {
        println("seven")
    } else if let 8 = n {
        println("eight")
    } else {
        println("other")
    }
    val let = true
    if let { println("let var") }
    if let == true { println("let eq") }
    var i = 0
    o = Some(9)
    outer: while let Some(v) = o {
        i += v
        break outer
    }
    println(i)
    val base = allocLive()
    for _i in 0..50 {
        if let Some(t) = Some(toUpper("abc")) {
            if len(t) == 99 { println(t) }
        }
    }
    println(allocLive() == base)
}
"""
EXPECTED = ("d3\nd2\nd1\n4\ntrue\nfalse\n4\n9\nbig 2.5\nshape\none\nbad\n"
            "seven\nlet var\nlet eq\n9\ntrue\n")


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


class IfWhileLet60(unittest.TestCase):
    def test_strict_both_backends(self):
        for target in (None, "llvm"):
            with self.subTest(target=target or "c99"):
                r = build_and_run("#strict\n" + BODY, target)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                self.assertEqual(r.stdout, EXPECTED)
                self.assertNotIn("warning", r.stderr)

    def test_nonstrict_both_backends(self):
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
             "    if let _ = o { println(1) }",
             "E_MATCH", "always matches"),
            ("val o: Option<i64> = Some(1)\n"
             "    while let _ = o { break }",
             "E_MATCH", "always matches"),
            ("val o: Option<i64> = Some(1)\n"
             "    if let Some(x) o { println(x) }",
             "E_PARSE", "expected '=' after the if let pattern"),
            ("val o: Option<i64> = Some(1)\n"
             "    if let Ok(x) = o { println(x) }",
             "E_MATCH", "Some(x)/None"),
            ("val o: Option<str> = Some(\"a\" + \"\")\n"
             "    if let Some(s) = o { println(s + s) }\n"
             "    val t: str = if let Some(s) = o { s } "
             "else { \"x\" }",
             "E_MOVE", "partial move"),
            ("val o: Option<i64> = Some(1)\n"
             "    val x = if let Some(v) = o { v }",
             "E_PARSE", "needs an else branch"),
            ("val o: Option<i64> = Some(1)\n"
             "    while let Some(v) = o { println(v); break } "
             "else { println(0) }",
             "E_PARSE", "while let has no else branch"),
            ("var i = 0\n"
             "    while i < 1 { i += 1 } else { println(0) }",
             "E_PARSE", "while has no else branch"),
        ]
        for body, code, needle in cases:
            with self.subTest(code=code, body=body[:40]):
                src = ("#strict\nfn main() {\n    " + body +
                       "\n}\n")
                r = check(src)
                self.assertNotEqual(r.returncode, 0, r.stderr)
                self.assertIn(code, r.stderr)
                self.assertIn(needle, r.stderr)


    def test_break_only_label_emits_no_unused_c_label(self):
        # A labeled loop whose continue label is never targeted
        # must not emit it: -Werror C rejects unused labels.
        src = ("#strict\nfn main() {\n"
               "    var o: Option<i64> = Some(1)\n"
               "    outer: while let Some(v) = o {\n"
               "        println(v)\n"
               "        break outer\n"
               "    }\n}\n")
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "prog.kat")
            cpath = os.path.join(td, "prog.c")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(src)
            r = subprocess.run(
                KATC + ["build", path, "--emit-c", cpath,
                        "-o", os.path.join(td, "prog")],
                capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(cpath, encoding="utf-8") as fh:
                c_src = fh.read()
            self.assertIn("kat_break_", c_src)
            self.assertNotIn("kat_cont_", c_src)

    def test_fmt_round_trip(self):
        src = ("#strict\nfn main() {\n"
               "    val o: Option<i64> = Some(1)\n"
               "    if let Some(x) = o if x > 0 {\n"
               "        println(x)\n"
               "    } else {\n"
               "        println(0)\n"
               "    }\n"
               "    var p: Option<i64> = None\n"
               "    while let Some(v) = p {\n"
               "        println(v)\n"
               "        p = None\n"
               "    }\n}\n")
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "prog.kat")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(src)
            r = subprocess.run(KATC + ["fmt", path],
                               capture_output=True, text=True,
                               timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout, src)


if __name__ == "__main__":
    unittest.main()
