#!/usr/bin/env python3
"""Slice 93: bare variant match patterns.

Option/Result patterns were already bare (Some(x)/None, slice
58); user enums still forced the qualified spelling in every
arm -- `Shape.Circle(r) =>` -- even though the scrutinee type
is right there. Now `Circle(r) =>` / `Dot =>` resolve against
the scrutinee enum (match statement, match expression,
if-let/while-let, or-patterns, guards), mixed freely with the
qualified spelling. A bare name that is a top-level const
stays a const pattern; a Capitalized name that is no variant
of the scrutinee is a pointed E_NAME with did-you-mean, never
a silent catch-all. The checker normalizes the pattern to the
qualified form, so both backends see identical ASTs.
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = r'''enum Shape { Circle(f64), Square(f64), Dot }
enum Tag { Named(str), Blank }
const LIMIT: i64 = 3
fn area(s: &Shape) -> f64 {
    return match s {
        Circle(r) => 3.0 * r * r,
        Square(w) if w > 10.0 => -1.0,
        Shape.Square(w) => w * w,
        Dot => 0.0,
    }
}
fn label(t: &Tag) -> str {
    return match t {
        Named(name) => name + "!",
        Blank => "(blank)",
    }
}
fn main() {
    val c = Shape.Circle(2.0)
    val big = Shape.Square(20.0)
    val small = Shape.Square(3.0)
    println(area(&c))
    println(area(&big))
    println(area(&small))
    val dot = Shape.Dot
    println(area(&dot))
    match c {
        Circle(_) | Square(_) => println("has size")
        Dot => println("dot")
    }
    if let Circle(r) = c {
        println(r)
    } else {
        println("no radius")
    }
    if let Dot = c {
        println("dot?!")
    } else {
        println("not dot")
    }
    var w = Shape.Circle(5.0)
    while let Circle(r) = w {
        println(r)
        w = Shape.Dot
    }
    val t = Tag.Named("kaity")
    println(label(&t))
    val blank = Tag.Blank
    println(label(&blank))
    println(match 3 {
        LIMIT => "limit",
        _ => "other",
    })
    println(allocLive())
}
'''
EXPECTED = ("12.0\n-1.0\n9.0\n0.0\nhas size\n2.0\nnot dot\n"
            "5.0\nkaity!\n(blank)\nlimit\n0\n")


def build_and_run(src, td, target=None, mode="#strict", cc=None):
    path = os.path.join(td, "prog.kat")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(mode + "\n" + src)
    exe = os.path.join(td, "prog")
    args = ["build", path, "-o", exe]
    if target:
        args += ["--target", target]
    env = dict(os.environ)
    env.pop("KAT_LINK", None)
    if cc:
        env["KAT_CC"] = cc
    r = subprocess.run(KATC + args, capture_output=True,
                       text=True, timeout=120, cwd=td, env=env)
    if r.returncode != 0:
        return r
    return subprocess.run([exe], capture_output=True, text=True,
                          timeout=30, cwd=td,
                          stdin=subprocess.DEVNULL)


def cases():
    out = [(None, None), ("llvm", None)]
    if shutil.which("gcc"):
        out.append((None, "gcc"))
    if shutil.which("clang"):
        out.append((None, "clang"))
    return out


class BareVariant93(unittest.TestCase):
    def test_c_clang_gcc_llvm_agree(self):
        for target, cc in cases():
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(PROG, td, target=target, cc=cc)
                self.assertEqual(r.returncode, 0,
                                 (target, cc, r.stdout, r.stderr))
                self.assertEqual(r.stdout, EXPECTED, (target, cc))

    def test_nonstrict(self):
        for target, cc in cases():
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(PROG, td, target=target,
                                  mode="#nonstrict", cc=cc)
                self.assertEqual(r.returncode, 0,
                                 (target, cc, r.stdout, r.stderr))
                # allocLive() counts GC-live objects under
                # #nonstrict, so only the strict run pins 0.
                self.assertTrue(
                    r.stdout.startswith(
                        EXPECTED.rsplit("0\n", 1)[0]),
                    (target, cc, r.stdout))

    def test_pointed_errors(self):
        head = ("enum Shape { Circle(f64), Square(f64), Dot }\n"
                "enum Color { Red, Green }\n")
        bad = [
            # typo'd variant: did-you-mean against scrutinee
            (head + "fn f(s: &Shape) -> f64 {\n"
             "    return match s {\n"
             "        Circl(r) => r,\n"
             "        _ => 0.0,\n    }\n}\n"
             "fn main() { println(f(&Shape.Dot)) }\n",
             "E_NAME", "did you mean 'Circle'?"),
            # variant of another enum
            (head + "fn f(s: &Shape) -> f64 {\n"
             "    return match s {\n"
             "        Red => 1.0,\n"
             "        _ => 0.0,\n    }\n}\n"
             "fn main() { println(f(&Shape.Dot)) }\n",
             "E_NAME", "has no variant 'Red'"),
            # bare variant pattern on a non-enum scrutinee
            (head + "fn main() {\n"
             "    println(match 3 {\n"
             "        Circle(r) => r,\n"
             "        _ => 0.0,\n    })\n}\n",
             "E_MATCH", "matched value is i64"),
            # unit variant with a binding
            (head + "fn f(s: &Shape) -> f64 {\n"
             "    return match s {\n"
             "        Dot(x) => x,\n"
             "        _ => 0.0,\n    }\n}\n"
             "fn main() { println(f(&Shape.Dot)) }\n",
             "E_MATCH", "unit variant"),
            # duplicate: bare + qualified same variant
            (head + "fn f(s: &Shape) -> f64 {\n"
             "    return match s {\n"
             "        Circle(r) => r,\n"
             "        Shape.Circle(r) => r,\n"
             "        _ => 0.0,\n    }\n}\n"
             "fn main() { println(f(&Shape.Dot)) }\n",
             "E_MATCH", "duplicate match pattern"),
            # non-exhaustive still names the missing variants
            (head + "fn f(s: &Shape) -> f64 {\n"
             "    return match s {\n"
             "        Circle(r) => r,\n    }\n}\n"
             "fn main() { println(f(&Shape.Dot)) }\n",
             "E_MATCH", "missing Shape.Square, Shape.Dot"),
            # bare name that is neither const nor variant
            (head + "fn f(s: &Shape) -> f64 {\n"
             "    return match s {\n"
             "        Whatever => 1.0,\n"
             "        _ => 0.0,\n    }\n}\n"
             "fn main() { println(f(&Shape.Dot)) }\n",
             "E_NAME", "has no variant 'Whatever'"),
        ]
        for src, code, needle in bad:
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "prog.kat")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write("#strict\n" + src)
                r = subprocess.run(KATC + ["check", path],
                                   capture_output=True, text=True,
                                   timeout=60, cwd=td)
                self.assertNotEqual(r.returncode, 0, src)
                self.assertIn(f"error[{code}]", r.stderr, src)
                self.assertIn(needle, r.stderr, src)


if __name__ == "__main__":
    unittest.main()
