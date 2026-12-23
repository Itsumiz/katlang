#!/usr/bin/env python3
"""Slice 102: temporary auto-borrow into &T parameters.

show(Point { x: 1, y: 2 }), show(makePoint()), show(mk().a),
show(41), area(Dot) were pointed E_TYPE ("bind it to a val
first") while a named val auto-borrowed and a str temporary
already worked; mk().a was worse -- is_place called a field
rooted in a temporary a place, so codegen took the address of
a C rvalue (E_ICE_CODEGEN). Now any temporary passed to a &T
parameter spills to a statement temp both backends drop at
the semicolon, generic inference binds T from a temporary,
and &mut temporaries get a pointed bind-first E_BORROW.

The same slice closes the escape hole the str case already
had: val q = id(makeStr()) bound a borrow of a statement
temp that dropped at the semicolon -- a silent #strict
use-after-free (ASan-verified). A synthetic temp lender with
depth one past the call site makes decl/assign/struct-field/
match-arm/return storage of such a borrow a pointed
E_BORROW; using it within the statement stays legal, and a
str literal (static storage) needs no lender.
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = r'''struct Point { x: i64, y: i64 }
struct Named { name: str, x: i64 }
struct Pair { a: Named, b: Named }
enum Shape { Dot, Circle(f64) }
fn show(p: &Point) -> i64 { return p.x + p.y }
fn showN(p: &Named) -> i64 { return p.x + p.name.len() }
fn area(s: &Shape) -> f64 {
    return match s { Dot => 0.0, Circle(r) => r * r }
}
fn derefI64(p: &i64) -> i64 { return p + 1 }
fn mk() -> Point { return Point { x: 5, y: 6 } }
fn mkPair() -> Pair {
    return Pair { a: Named { name: "aa", x: 1 },
                  b: Named { name: "bbb", x: 2 } }
}
fn mkv() -> Vec<Point> {
    var v: Vec<Point> = []
    v.push(Point { x: 5, y: 6 })
    return v
}
fn idPoint(p: &Point) -> &Point { return p }
fn idStr(s: &str) -> &str { return s }
fn genericShow<T>(p: &T) -> i64 { return 7 }
impl Point {
    fn plus(self, o: &Point) -> i64 { return self.x + o.x }
}
fn run() {
    println(show(Point { x: 1, y: 2 }))
    println(show(mk()))
    println(showN(Named { name: "abcd", x: 3 }))
    println(showN(mkPair().a))
    println(show(mkv()[0]))
    println(area(Dot))
    println(area(Shape.Dot))
    println(area(Circle(3.0)))
    println(derefI64(41))
    println(derefI64(20 + 21))
    println(idPoint(Point { x: 9, y: 9 }).x)
    println(idStr("a" + "bc"))
    println(genericShow(Point { x: 1, y: 1 }))
    println(genericShow(42))
    val f = |p: &Point| p.x * 2
    println(f(Point { x: 21, y: 0 }))
    val p = Point { x: 10, y: 0 }
    println(p.plus(Point { x: 5, y: 0 }))
    var i = 0
    var total = 0
    while i < 3 {
        total += show(Point { x: i, y: 1 })
        i += 1
    }
    println(total)
    if show(mk()) > 10 { println("big") } else { println("small") }
    println(show(if true { Point { x: 3, y: 4 } }
                 else { Point { x: 0, y: 0 } }))
    val q = idStr("hi")
    println(q)
}
fn main() {
    run()
    println(allocLive())
}
'''
EXPECTED = ("3\n11\n7\n3\n11\n0.0\n0.0\n9.0\n42\n42\n9\nabc\n"
            "7\n7\n42\n15\n6\nbig\n7\nhi\n0\n")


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


class TempBorrow102(unittest.TestCase):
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

    @unittest.skipUnless(shutil.which("gcc") or
                         shutil.which("cc"), "no C compiler")
    def test_asan_clean(self):
        with tempfile.TemporaryDirectory() as td:
            kat = os.path.join(td, "prog.kat")
            with open(kat, "w", encoding="utf-8") as f:
                f.write("#strict\n" + PROG)
            c = os.path.join(td, "prog.c")
            r = subprocess.run(
                KATC + ["build", kat, "--emit-c", c,
                        "-o", os.path.join(td, "prog")],
                capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            exe = os.path.join(td, "prog-asan")
            cc = shutil.which("gcc") or shutil.which("cc")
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
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout, EXPECTED)

    def test_temp_borrow_escape_rejected(self):
        bad = [
            ('fn id(s: &str) -> &str { return s }\n'
             'fn mk() -> str { return "x" + "y" }\n'
             'fn main() { val q = id(mk()); println(q) }\n',
             "borrow of a temporary cannot be stored in 'q'"),
            ('fn id(s: &str) -> &str { return s }\n'
             'fn mk() -> str { return "x" + "y" }\n'
             'fn main() { var q: &str = &"a"; q = id(mk()); '
             'println(q) }\n',
             "borrow of a temporary cannot be stored in 'q'"),
            ('fn id(s: &str) -> &str { return s }\n'
             'fn mk() -> str { return "x" + "y" }\n'
             'fn f() -> &str { return id(mk()) }\n'
             'fn main() { println(f()) }\n',
             "cannot return a borrow of a temporary"),
            ('struct Tag { name: &str }\n'
             'fn id(s: &str) -> &str { return s }\n'
             'fn mk() -> str { return "x" + "y" }\n'
             'fn main() { val t = Tag { name: id(mk()) }; '
             'println(t.name) }\n',
             "borrow of a temporary cannot be stored in 't'"),
            ('fn id(s: &str) -> &str { return s }\n'
             'fn mk() -> str { return "x" + "y" }\n'
             'fn main() { val q = match 1 { 1 => id(mk()), '
             '_ => "z" }; println(q) }\n',
             "borrow of a temporary cannot escape the match"),
            ('struct Point { x: i64 }\n'
             'fn id(p: &Point) -> &Point { return p }\n'
             'fn main() { val q = id(Point { x: 1 }); '
             'println(q.x) }\n',
             "borrow of a temporary cannot be stored in 'q'"),
            ('struct Point { x: i64 }\n'
             'fn bump(p: &mut Point) { p.x += 1 }\n'
             'fn main() { bump(Point { x: 1 }) }\n',
             "needs a place to mutate, not a temporary"),
            ('struct Point { x: i64 }\n'
             'fn show(p: &Point) -> i64 { return p.x }\n'
             'fn main() { println(show(&Point { x: 1 })) }\n',
             "can only borrow a place"),
        ]
        for src, needle in bad:
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "prog.kat")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write("#strict\n" + src)
                r = subprocess.run(KATC + ["check", path],
                                   capture_output=True, text=True,
                                   timeout=60, cwd=td)
                self.assertNotEqual(r.returncode, 0, src)
                self.assertIn("error[E_BORROW]", r.stderr, src)
                self.assertIn(needle, r.stderr, src)
                self.assertNotIn("Traceback", r.stderr, src)


if __name__ == "__main__":
    unittest.main()
