#!/usr/bin/env python3
"""Slice 94: bare payload-variant construction under expectation.

Slice 59 made bare unit variants resolve under an expected enum
type and slice 93 made bare patterns resolve against the
scrutinee, but construction still forced the qualified spelling:
`val s: Shape = Circle(2.0)` was E_NAME unknown function. Now a
bare `Variant(payload)` resolves wherever the expected type is
that enum (annotation, parameter, return, assignment, struct
field, Vec element/push, if/match arm, nested payload), and the
checker normalizes it to the qualified node so both backends see
identical ASTs. A local/fn of the same name wins; with no (or a
wrong) expectation the error is pointed E_NAME naming the owner
enum and the qualified spelling.

Note: the Tag payload is read via n.len(); n + "" leaked one
allocation on C99 when this landed (owned-temp family, fixed
in slice 95, tests/test_fresh_temp95.py).
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = r'''enum Shape { Circle(f64), Dot }
enum Wrap { Inner(Shape), Empty }
enum Tag { Named(str), Blank }
struct Holder { shape: Shape, tag: Tag }
fn show(s: Shape) -> f64 {
    return match s { Circle(r) => r, Dot => 0.0 }
}
fn make() -> Shape { return Circle(3.0) }
fn run() {
    val s: Shape = Circle(2.0)
    println(show(s))
    println(show(Circle(6.0)))
    println(show(make()))
    var t: Shape = Dot
    t = Circle(1.0)
    println(show(t))
    val w: Wrap = Inner(Circle(5.0))
    println(match w { Inner(x) => show(x), Empty => -1.0 })
    val h = Holder { shape: Circle(7.0), tag: Named("hi") }
    println(show(h.shape))
    println(match h.tag { Named(n) => n.len(), Blank => -1 })
    var xs: Vec<Shape> = [Circle(1.0), Dot, Circle(3.0)]
    xs.push(Circle(4.0))
    println(xs.len())
    println(show(xs[3]))
    val pick: Shape = if xs.len() > 2 { Circle(9.0) } else { Dot }
    println(show(pick))
    val o: Option<Shape> = Some(Circle(2.5))
    println(match o { Some(x) => show(x), None => -1.0 })
}
fn main() {
    run()
    println(allocLive())
}
'''
EXPECTED = "2.0\n6.0\n3.0\n1.0\n5.0\n7.0\n2\n4\n4.0\n9.0\n2.5\n0\n"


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


class BareCtor94(unittest.TestCase):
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
                self.assertTrue(
                    r.stdout.startswith(
                        EXPECTED.rsplit("0\n", 1)[0]),
                    (target, cc, r.stdout))

    def test_pointed_errors(self):
        head = "enum Shape { Circle(f64), Dot }\n"
        bad = [
            # no expectation resolves since slice 103 (unique
            # owner); wrong expectation resolves then mismatches
            (head + "fn main() {\n    val s: i64 = Circle(2.0)\n"
             "    println(s)\n}\n",
             "E_TYPE", "'s' declared i64 but given Shape"),
            # payload type / arity / unit-with-payload reuse the
            # qualified checks exactly
            (head + "fn main() {\n"
             "    val s: Shape = Circle(\"x\")\n"
             "    println(1)\n}\n",
             "E_TYPE", "Shape.Circle payload is f64, got str"),
            (head + "fn main() {\n    val s: Shape = Circle()\n"
             "    println(1)\n}\n",
             "E_ARITY", "Shape.Circle takes 1 payload argument"),
            (head + "fn main() {\n"
             "    val s: Shape = Circle(1.0, 2.0)\n"
             "    println(1)\n}\n",
             "E_ARITY", "got 2"),
            (head + "fn main() {\n    val s: Shape = Dot(1.0)\n"
             "    println(1)\n}\n",
             "E_ENUM", "unit variant"),
            # a fn of the same name wins over the variant
            (head + "fn Circle(x: f64) -> f64 { return x }\n"
             "fn main() {\n    val s: Shape = Circle(2.0)\n"
             "    println(1)\n}\n",
             "E_TYPE", "declared Shape but given f64"),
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
