#!/usr/bin/env python3
"""Slice 103: unique-owner bare variant construction.

Slice 94 resolved bare `Circle(2.0)` only where a Shape was
expected; `val d = Dot`, `val b = Box(3)`, `println(Dot)` and
`[Dot, Box(2)]` were E_NAME (the unit form's hint did not even
name the owner). Now a bare unit or payload variant resolves
with no expectation when exactly one visible enum owns the
name. Locals, fns, structs and builtins still win; an expected
enum still wins over ambiguity; several visible owners are a
pointed E_NAME listing the qualified spellings, never a guess.
Payload construction normalizes to the qualified node, so both
backends see identical ASTs.
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = r'''enum Shape { Dot, Box(i64) }
enum Tag { Named(str), Blank }
fn area(s: Shape) -> i64 {
    return match s { Dot => 1, Box(n) => n }
}
fn run() {
    val d = Dot
    println(area(d))
    val b = Box(3)
    println(area(b))
    println(Dot)
    val xs = [Dot, Box(2)]
    println(xs.len())
    println(area(xs[1]))
    val t = Named("a" + "b")
    println(match t { Named(n) => n.len(), Blank => -1 })
    val m = ["k": Box(9)]
    println(area(m["k"]))
    var cur = Dot
    cur = Box(5)
    println(area(cur))
    val Dot2 = 7
    println(Dot2)
}
fn main() {
    run()
    println(allocLive())
}
'''
EXPECTED = "1\n3\nDot\n2\n2\n2\n9\n5\n7\n0\n"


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


class BareVariant103(unittest.TestCase):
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
        bad = [
            # ambiguous unit / payload: never a guess
            ("enum A { Dot }\nenum B { Dot }\n"
             "fn main() {\n    val d = Dot\n"
             "    println(1)\n}\n",
             "E_NAME", "'Dot' is ambiguous: it is a variant of "
             "A and B"),
            ("enum A { Box(i64) }\nenum B { Box(i64) }\n"
             "fn main() {\n    val d = Box(1)\n"
             "    println(1)\n}\n",
             "E_NAME", "write the qualified form: A.Box or B.Box"),
            # wrong expectation: resolves, then the type error
            # names both sides
            ("enum Shape { Dot, Box(i64) }\n"
             "fn main() {\n    val s: i64 = Box(2)\n"
             "    println(s)\n}\n",
             "E_TYPE", "'s' declared i64 but given Shape"),
            # payload variant spelled bare / unit called
            ("enum Shape { Dot, Box(i64) }\n"
             "fn main() {\n    val s = Box\n"
             "    println(1)\n}\n",
             "E_ENUM", "Shape.Box carries a payload"),
            ("enum Shape { Dot, Box(i64) }\n"
             "fn main() {\n    val s = Dot()\n"
             "    println(1)\n}\n",
             "E_ENUM", "Shape.Dot is a unit variant"),
            # assignment target is not construction
            ("enum Shape { Dot, Box(i64) }\n"
             "fn main() {\n    Dot = Box(1)\n}\n",
             "E_NAME", "unknown name 'Dot'"),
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

    def test_local_and_fn_win(self):
        src = ("enum Shape { Dot }\n"
               "fn main() {\n    val Dot = 5\n"
               "    println(Dot)\n}\n")
        with tempfile.TemporaryDirectory() as td:
            r = build_and_run(src, td)
            self.assertEqual(r.returncode, 0, (r.stdout, r.stderr))
            self.assertEqual(r.stdout, "5\n")


if __name__ == "__main__":
    unittest.main()
