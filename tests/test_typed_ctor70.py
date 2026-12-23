#!/usr/bin/env python3
"""Slice 70: typed constructors for the rest of the builtin
generic types.

Slice 69 gave Vec/Map/Chan `<...>.new()`; Mutex/RwLock/Option/
Result/Atomic still only had the lowercase/plain spellings
(mutex<T>(v), Some(v), atomicI64(v)) and Chan.new(cap) was
rejected. Now Mutex<T>.new(v), RwLock<T>.new(v),
Option<T>.Some(v) / Option<T>.None, Result<T, E>.Ok(v) /
.Err(e), AtomicI64.new(v) / AtomicBool.new(v) and
Chan<T>.new(cap) desugar to the exact nodes those forms build,
so both backends emit identical code. Untyped Option.Some(v)
infers like Some(v); Mutex.new(v) needs the type argument or an
annotation, like mutex<T>(v).
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = """fn takeOpt(o: Option<i64>) -> i64 { return o.unwrapOr(9) }
fn takeRes(r: Result<i64, str>) -> i64 {
    return match r { Ok(v) => v, Err(_) => -1 }
}
fn wrap<T: Send>(v: T) -> Mutex<T> { return Mutex<T>.new(v) }
fn run() {
    val m = Mutex<i64>.new(40)
    println(m.lock { d -> d + 2 })
    val w = wrap(7)
    println(w.lock { d -> d })
    var annotated: RwLock<str> = RwLock.new("hi")
    println(annotated.read { d -> d })
    val rw = RwLock<i64>.new(3)
    println(rw.write { d -> d * 2 })
    println(Option<i64>.Some(5).unwrap())
    println(Option<i64>.None.unwrapOr(6))
    println(takeOpt(Option<i64>.None))
    println(takeOpt(Option.Some(1)))
    println(takeRes(Result<i64, str>.Ok(8)))
    println(takeRes(Result<i64, str>.Err("bad")))
    val inferred = Option.Some("x")
    println(inferred.unwrap())
    val counter = AtomicI64.new(10)
    println(counter.add(5))
    val flag = AtomicBool.new(false)
    println(flag.swap(true))
    val ch = Chan<i64>.new(2)
    ch.send(11)
    ch.send(12)
    println(ch.recv() + ch.recv())
    var ch2: Chan<i64> = Chan.new(1)
    ch2.send(13)
    println(ch2.recv())
}
fn main() {
    run()
    println(allocLive())
}
"""
EXPECTED = "42\n7\nhi\n6\n5\n6\n9\n1\n8\n-1\nx\n15\nfalse\n23\n13\n0\n"

NONSTRICT = """fn main() {
    val m = Mutex<str>.new("a")
    println(m.lock { d -> d + "b" })
    println(Option<i64>.None.unwrapOr(4))
    println(Result<i64, str>.Err("e").isErr())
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


class TypedCtor70(unittest.TestCase):
    def test_both_backends(self):
        for target in (None, "llvm"):
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(PROG, target, td)
                self.assertEqual(r.returncode, 0,
                                 (target, r.stdout, r.stderr))
                self.assertEqual(r.stdout, EXPECTED, target)

    def test_nonstrict(self):
        for target in (None, "llvm"):
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(NONSTRICT, target, td,
                                  mode="#nonstrict")
                self.assertEqual(r.returncode, 0,
                                 (target, r.stdout, r.stderr))
                self.assertEqual(r.stdout, "ab\n4\ntrue\n",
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
            self.assertIn("Mutex<i64>.new(40)", r.stdout)
            self.assertIn("Option<i64>.None", r.stdout)
            self.assertIn("Chan<i64>.new(2)", r.stdout)

    def test_negatives(self):
        cases = [
            # (src, code, needle)
            ("fn main() { val m = Mutex.new(1) }",
             "E_GENERIC", "Mutex<i64>.new(0)"),
            ("fn main() { val m = Mutex<i64, str>.new(1) }",
             "E_GENERIC", "takes 1 type argument"),
            ("fn main() { val m = Mutex<i64>.make(1) }",
             "E_NAME", "has no constructor 'make'"),
            ("fn main() { val m = Mutex<i64>.new(\"x\") }",
             "E_TYPE", "mutex initial value is i64, got str"),
            ("fn main() { val o = Option<i64>.Some(\"x\") }",
             "E_TYPE", "Some payload is i64, got str"),
            ("fn main() { val o = Option<i64>.Foo(1) }",
             "E_NAME", "has no constructor 'Foo'"),
            ("fn main() { val r = Result<i64>.Ok(1) }",
             "E_GENERIC", "takes 2 type argument"),
            ("fn main() { val r = Result<i64, str>.Err(1) }",
             "E_TYPE", "Err payload is str, got i64"),
            ("fn main() { val a = AtomicI64<i64>.new(1) }",
             "E_GENERIC", "is not generic"),
            ("fn main() { val a = AtomicBool.new(1) }",
             "E_TYPE", "atomicBool"),
            ("fn main() { val c = Chan<i64>.new(\"x\") }",
             "E_TYPE", "Chan capacity is i64, got str"),
            ("fn main() { val c = Chan<i64>.new(1, 2) }",
             "E_NAME", "taking 2 argument"),
            ("fn main() { val v = Vec<i64>.new(4) }",
             "E_NAME", "reserve(capacity)"),
            ("fn main() { val o = Option<i64, str>.None }",
             "E_GENERIC", "Option takes 1 type argument"),
            ("fn main() { val o = Option<i64>.Some }",
             "E_NAME", "constructor, not a value"),
            ("fn main() { val m = Mutex<i64>.new }",
             "E_NAME", "constructor, not a value"),
            # Explicit type wins over annotation: mismatch is
            # still caught, never silently retyped.
            ("fn main() { val o: Option<str> = "
             "Option<i64>.Some(1) }",
             "E_TYPE", "Option<str>"),
            # A local named Mutex shadows the builtin type.
            ("fn main() { val Mutex = 1\n"
             "    println(Mutex) }",
             None, None),
        ]
        for src, code, needle in cases:
            with tempfile.TemporaryDirectory() as td:
                r = check(src + "\n", td)
                if code is None:
                    self.assertEqual(r.returncode, 0,
                                     (src, r.stderr))
                else:
                    self.assertNotEqual(r.returncode, 0, src)
                    self.assertIn(f"error[{code}]", r.stderr,
                                  (src, r.stderr))
                    self.assertIn(needle, r.stderr,
                                  (src, r.stderr))

    def test_comparison_still_comparison(self):
        # The bare-constructor parse must not swallow a < b > c.
        src = ("fn main() {\n"
               "    val a = 1\n"
               "    val b = 2\n"
               "    println(a < b)\n"
               "    println(b > a)\n"
               "}\n")
        with tempfile.TemporaryDirectory() as td:
            r = build_and_run(src, None, td)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout, "true\ntrue\n")


if __name__ == "__main__":
    unittest.main()
