#!/usr/bin/env python3
"""Slice 86: expression bodies, fn add(a: i64, b: i64) -> i64 => a + b.

Kaity's locked clean target includes `fn =>`; until now it was
E_PARSE "expected '{', got '=>'". An expression body desugars in
the parser to a block whose only statement returns the
expression, so checking, borrow rules, drops, and both backends
are exactly the block-body ones. Works for plain fns, impl
methods (self / &mut self / associated), trait impl methods,
generics, defaults, and fallible `! E` returns. A void fn takes
a void expression; a value from a void fn is the usual pointed
E_TYPE at the expression. The formatter keeps the `=>` form.
"""
import os, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

BODY = """fn add(a: i64, b: i64) -> i64 => a + b
fn hi() => println("hi")
fn id<T>(x: T) -> T => x
fn greet(name: str, punct: str = "!") -> str => "hi " + name + punct
fn half(x: i64) -> i64 ! str => if x % 2 == 0 { Ok(x / 2) } else { Err("odd") }
struct P { x: i64 }
impl P {
    fn double(self) -> i64 => self.x * 2
    fn bump(&mut self) => self.x += 1
    fn make(x: i64) -> P => P { x: x }
}
trait Named { fn label(self) -> str }
impl Named for P {
    fn label(self) -> str => "p=" + strOf(self.x)
}
fn main() {
    hi()
    println(add(1, 2))
    println(id(7))
    println(greet("kaity"))
    println(half(8).unwrapOr(-1))
    println(half(7).unwrapOr(-1))
    var p = P.make(21)
    println(p.double())
    p.bump()
    println(p.label())
    println("done")
}
"""
EXPECTED = "hi\n3\n7\nhi kaity!\n4\n-1\n42\np=22\ndone\n"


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


def katc(cmd, src):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(src)
        return subprocess.run(KATC + [cmd, path],
                              capture_output=True, text=True,
                              timeout=60)


class ExprBody86(unittest.TestCase):
    def test_body_both_modes_backends(self):
        for mode in ("strict", "nonstrict"):
            for target in (None, "llvm"):
                with self.subTest(mode=mode,
                                  target=target or "c99"):
                    r = build_and_run("#" + mode + "\n" + BODY,
                                      target)
                    self.assertEqual(r.returncode, 0,
                                     r.stdout + r.stderr)
                    self.assertEqual(r.stdout, EXPECTED)

    def test_main_expr_body(self):
        # Void main is C int main: returning a void expression
        # (or a bare return) used to ICE the C99 backend.
        for src, out in (
                ('fn main() => println("ok")\n', "ok\n"),
                ('fn main() { return println("ok") }\n', "ok\n"),
                ('fn main() { defer println("bye")\n'
                 '    return println("ok") }\n', "ok\nbye\n"),
                ('fn main() { return }\n', "")):
            for mode in ("strict", "nonstrict"):
                with self.subTest(src=src, mode=mode):
                    r = build_and_run("#" + mode + "\n" + src,
                                      None)
                    self.assertEqual(r.returncode, 0,
                                     r.stdout + r.stderr)
                    self.assertEqual(r.stdout, out)

    def test_negatives_pointed(self):
        cases = [
            # Value returned from a void fn: pointed at the expr.
            ("fn bad() => 42\nfn main() { bad() }",
             "E_TYPE", "fn bad returns void, got i64"),
            ("fn bad() -> str => 42\nfn main() { println(bad()) }",
             "E_TYPE", "fn bad returns str, got i64"),
            # Borrow rules are the block-body ones: no returning a
            # borrow of a parameter the caller may not keep alive
            # past a move, and no use after move inside the expr.
            ("fn take(s: str) -> str => s + s\n"
             "fn main() {\n"
             "    val s = \"hi\" + \"\"\n"
             "    println(take(s))\n"
             "    println(s)\n}",
             "E_MOVE", ""),
            # Assignment body on a value-returning fn.
            ("struct P { x: i64 }\n"
             "impl P { fn bad(&mut self) -> i64 => self.x += 1 }\n"
             "fn main() { var p = P { x: 1 }; println(p.bad()) }",
             "E_RETURN", "may finish without returning i64"),
            # Same-line second declaration still needs a separator.
            ("fn a() -> i64 => 1 fn b() -> i64 => 2\n"
             "fn main() { println(a() + b()) }",
             "E_PARSE", "newline or ';'"),
        ]
        for body, code, frag in cases:
            with self.subTest(body=body):
                r = katc("check", "#strict\n" + body + "\n")
                self.assertNotEqual(r.returncode, 0, r.stderr)
                self.assertIn(code, r.stderr)
                if frag:
                    self.assertIn(frag, r.stderr)

    def test_fmt_keeps_arrow(self):
        r = katc("fmt", "#strict\n" + BODY)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("fn add(a: i64, b: i64) -> i64 => a + b",
                      r.stdout)
        self.assertIn("fn double(self) -> i64 => self.x * 2",
                      r.stdout)


if __name__ == "__main__":
    unittest.main()
