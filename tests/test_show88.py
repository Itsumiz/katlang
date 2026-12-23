#!/usr/bin/env python3
"""Slice 88: native aggregate rendering.

println/print/strOf/interpolation render Vec/array/struct
recursively instead of E_TYPE: [1, 2], ["a", "b"] (str quoted
nested, bare at top level), P { x: 1, name: "kaity" }, nested
aggregates, Option/Result/enum payloads for real (Some([1, 2])
instead of Some(...); unrenderable payloads like fn keep
Name(...)). A Display impl anywhere nested wins over the
structural rendering. Map was a pointed error here
(hash-slot order is not a rendering); slice 91 renders it
sorted by key. A struct with an unrenderable field stays a
pointed error (hint names it).
C99 renders through recursive kat_show_* helpers (recursive
structs included); LLVM inlines per type, so recursive types
are a pointed E_TOOLCHAIN there. Rendered strings are owned
and dropped: allocLive() returns to 0 in #strict.
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = """struct P { x: i64, name: str }
struct Outer { inner: P, tags: Vec<str>, maybe: Option<i64> }
struct Money { cents: i64 }
impl Display for Money {
    fn display(self) -> str { return "$" + strOf(self.cents) }
}
struct Wallet { cash: Money, coins: Vec<Money> }
struct Pair<A, B> { a: A, b: B }
struct Empty {}
fn make() -> Vec<i64> { return [7, 8] }
fn peek(xs: &Vec<i64>) { println(xs) }
fn showAll<T: Display>(xs: Vec<T>) { println(xs) }
fn run() {
    var xs: Vec<i64> = Vec.new()
    xs.push(1)
    xs.push(2)
    println(xs)
    println([1, 2, 3])
    println(P { x: 1, name: "kaity" })
    val o = Outer { inner: P { x: 2, name: "n" },
                    tags: ["a", "b"], maybe: Some(5) }
    println(o)
    println("xs={xs}")
    println(strOf(xs))
    println(make())
    println("fresh {make()}")
    peek(&xs)
    val e: Option<Vec<str>> = Some(["x", "y"])
    println(e)
    val r: Result<Vec<i64>, str> = Ok([3, 4])
    println(r)
    val empty: Vec<str> = Vec.new()
    println(empty)
    println(Wallet { cash: Money { cents: 50 },
                     coins: [Money { cents: 1 }] })
    println(Pair { a: 1, b: "x" })
    println(Empty {})
    println([[1, 2], [3, 4]])
    showAll([Money { cents: 9 }])
    var i = 0
    while i < 200 {
        println(xs)
        i = i + 1
    }
}
fn main() {
    run()
    println(allocLive())
}
"""
EXPECTED_TAIL = "[1, 2]\n0\n"
EXPECTED_HEAD = (
    "[1, 2]\n[1, 2, 3]\n"
    'P { x: 1, name: "kaity" }\n'
    'Outer { inner: P { x: 2, name: "n" }, '
    'tags: ["a", "b"], maybe: Some(5) }\n'
    "xs=[1, 2]\n[1, 2]\n[7, 8]\nfresh [7, 8]\n[1, 2]\n"
    'Some(["x", "y"])\nOk([3, 4])\n[]\n'
    "Wallet { cash: $50, coins: [$1] }\n"
    'Pair<i64,str> { a: 1, b: "x" }\n'
    "Empty {}\n[[1, 2], [3, 4]]\n[$9]\n")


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


def check(src, td, mode="#strict"):
    path = os.path.join(td, "prog.kat")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(mode + "\n" + src)
    return subprocess.run(KATC + ["check", path],
                          capture_output=True, text=True,
                          timeout=60, cwd=td)


class Show88(unittest.TestCase):
    def test_render_both_backends(self):
        cases = [(None, None), ("llvm", None)]
        if shutil.which("gcc"):
            cases.append((None, "gcc"))
        if shutil.which("clang"):
            cases.append((None, "clang"))
        for target, cc in cases:
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(PROG, td, target, cc=cc)
                self.assertEqual(r.returncode, 0,
                                 (target, cc, r.stderr))
                self.assertTrue(
                    r.stdout.startswith(EXPECTED_HEAD),
                    (target, cc, r.stdout[:400]))
                self.assertTrue(
                    r.stdout.endswith(EXPECTED_TAIL),
                    (target, cc, r.stdout[-100:]))
                self.assertNotIn("warning", r.stderr)

    def test_render_nonstrict(self):
        with tempfile.TemporaryDirectory() as td:
            r = build_and_run(PROG, td, mode="#nonstrict")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(r.stdout.startswith(EXPECTED_HEAD))

    def test_recursive_struct_c99(self):
        src = ("struct Node { v: i64, kids: Vec<Node> }\n"
               "fn main() {\n"
               "    println(Node { v: 1, kids: "
               "[Node { v: 2, kids: [] }] })\n}\n")
        with tempfile.TemporaryDirectory() as td:
            r = build_and_run(src, td)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(
                r.stdout,
                "Node { v: 1, kids: "
                "[Node { v: 2, kids: [] }] }\n")
            # LLVM inlines rendering per type: pointed, not ICE.
            r = build_and_run(src, td, target="llvm")
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("recursive type Node", r.stderr)

    def test_map_and_fn_field_pointed(self):
        with tempfile.TemporaryDirectory() as td:
            # Slice 91: Map renders sorted by key now.
            r = check("fn main() {\n"
                      "    var m: Map<str, i64> = Map.new()\n"
                      "    println(m)\n}\n", td)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = check("struct S { f: fn(i64) -> i64 }\n"
                      "fn inc(x: i64) -> i64 { return x + 1 }\n"
                      "fn main() { println(S { f: inc }) }\n", td)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("field f:", r.stderr)

    def test_unrenderable_payload_keeps_dots(self):
        src = ("fn inc(x: i64) -> i64 { return x + 1 }\n"
               "fn main() {\n"
               "    val o: Option<fn(i64) -> i64> = Some(inc)\n"
               "    println(o)\n}\n")
        for target in (None, "llvm"):
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(src, td, target)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(r.stdout, "Some(...)\n")


if __name__ == "__main__":
    unittest.main()
