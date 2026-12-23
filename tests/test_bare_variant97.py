#!/usr/bin/env python3
"""Slice 97: bare None/Some/Ok/Err patterns on user enums.

The parser tags bare Some/None/Ok/Err as Option/Result patterns
(slice 58), so a user enum owning those variant names could not
be matched bare: `enum Shape { None, Dot }` + `None =>` was
E_MATCH "None is an Option pattern but the matched value is
Shape" -- even though bare construction (`val s: Shape = None`,
`Some(7)`) already resolved contextually and qualified
`Shape.None =>` worked. The scrutinee now decides: when it is a
user enum that owns the variant name, the pattern normalizes to
the qualified form (like slice 93) and both backends see
identical ASTs. Option/Result scrutinees are unchanged, and an
enum without the variant keeps the pointed wrong-family error.
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = r'''enum Shape { None, Dot, Box(i64) }
enum Wrap { Some(i64), Ok(str), Err(str), Empty }
fn shapeName(s: &Shape) -> str {
    return match s {
        None => "none",
        Dot => "dot",
        Box(n) if n > 10 => "big box",
        Shape.Box(n) => "box",
    }
}
fn wrapName(w: &Wrap) -> str {
    return match w {
        Some(n) => "some",
        Ok(msg) => "ok:" + msg,
        Err(msg) => msg + "!",
        Empty => "empty",
    }
}
fn main() {
    val none: Shape = None
    val dot: Shape = Dot
    val big: Shape = Box(20)
    val small = Shape.Box(3)
    println(shapeName(&none))
    println(shapeName(&dot))
    println(shapeName(&big))
    println(shapeName(&small))
    val some: Wrap = Some(7)
    val ok = Wrap.Ok("fine")
    val err = Wrap.Err("bad")
    val empty = Wrap.Empty
    println(wrapName(&some))
    println(wrapName(&ok))
    println(wrapName(&err))
    println(wrapName(&empty))
    match some {
        Some(_) | Empty => println("some-or-empty")
        _ => println("other")
    }
    if let Some(n) = some {
        println(n)
    } else {
        println("no payload")
    }
    if let None = dot {
        println("none?!")
    } else {
        println("not none")
    }
    val o: Option<i64> = None
    match o {
        Some(n) => println(n),
        None => println("option none"),
    }
    val r: Result<i64, str> = Err("nope")
    match r {
        Ok(n) => println(n),
        Err(e) => println(e),
    }
    println(allocLive())
}
'''
EXPECTED = ("none\ndot\nbig box\nbox\nsome\nok:fine\nbad!\nempty\n"
            "some-or-empty\n7\nnot none\noption none\nnope\n0\n")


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


class BareVariant97(unittest.TestCase):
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
        head = ("enum Shape { None, Dot }\n"
                "enum Wrap { Some(i64), Empty }\n")
        bad = [
            # unit user variant with a binding
            ("enum W { Some, Empty }\n"
             "fn main() { val w = W.Some\n"
             "    match w { Some(n) => println(n),\n"
             "              Empty => println(0), } }\n",
             "E_MATCH", "W.Some is a unit variant"),
            # enum does not own the name: wrong-family error stays
            (head + "fn main() { val s = Shape.Dot\n"
             "    match s { Ok(n) => println(n),\n"
             "              _ => println(0), } }\n",
             "E_MATCH",
             "Ok(n) is a Result pattern but the matched value "
             "is Shape"),
            # non-enum scrutinee unchanged
            ("fn main() { println(match 3 {\n"
             "    None => 1, _ => 0, }) }\n",
             "E_MATCH", "matched value is i64"),
            # duplicate: bare + qualified same variant
            (head + "fn main() { val s = Shape.None\n"
             "    match s { None => println(1),\n"
             "              Shape.None => println(2),\n"
             "              Dot => println(0), } }\n",
             "E_MATCH", "duplicate match pattern"),
            # non-exhaustive names the missing variants
            (head + "fn main() { val w = Wrap.Empty\n"
             "    match w { Some(n) => println(n), } }\n",
             "E_MATCH", "missing Wrap.Empty"),
            # Option scrutinee still rejects Result patterns
            ("fn main() { val o: Option<i64> = None\n"
             "    match o { Ok(n) => println(n),\n"
             "              _ => println(0), } }\n",
             "E_MATCH", "matched value is Option<i64>"),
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
