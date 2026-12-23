#!/usr/bin/env python3
"""Slice 61: generic call argument inference from constructors.

Before: has(Some("x")) for fn has<T>(o: Option<T>) failed with
"Some payload is T, got str" -- the unbound parameter was passed
as the expected type verbatim; unwrapOr(Err("e"), 9) bound T to
the literal type T, and has(None) leaked an unknown type 'T'.
Now unbound parameters become "?" wildcards in the expected type,
arguments that cannot infer yet (None, Err, []) defer and
recheck once a sibling argument (or the expected return type)
pins the parameter, and generic struct fields infer the same
way. Truly uninferrable calls (has(None), first([])) are a
pointed E_GENERIC naming the parameter.
"""
import os, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

BODY = """fn has<T>(o: Option<T>) -> bool { return o.isSome() }
fn unwrapOr<T>(r: Result<T, str>, d: T) -> T {
    match r { Ok(v) => return v.clone(), Err(_) => return d }
}
fn first<T>(xs: Vec<T>) -> Option<T> {
    if xs.isEmpty() { return None }
    return Some(xs[0].clone())
}
fn pick<T>(o: Option<T>, d: T) -> T {
    match o { Some(v) => return v.clone(), None => return d }
}
fn nest<T>(o: Option<Option<T>>) -> bool { return o.isSome() }
fn two<A, B>(r: Result<A, B>, _d: A, _e: B) -> str { return "two" }
fn apply<T, U>(x: T, f: fn(T) -> U) -> U { return f(x) }
fn outer<T>(x: T) -> bool { return has(Some(x)) }
fn borrowHas<T>(o: &Option<T>) -> bool { return o.isSome() }
struct Pair<A, B> { a: A, b: B }
struct Box<T> { a: Option<T>, b: T }
fn showPair<T>(p: Pair<Option<T>, T>) -> bool {
    return p.a.isSome()
}
struct Holder { v: i64 }
impl Holder {
    fn pick<T>(self, o: Option<T>, d: T) -> T {
        match o { Some(v) => return v.clone(), None => return d }
    }
}
fn main() {
    println(has(Some("x")))
    println(unwrapOr(Ok(3), 9))
    println(unwrapOr(Err("e"), 9))
    println(first([1, 2]).unwrapOr(0))
    println(pick(None, 42))
    println(pick(Some("s"), "d"))
    println(nest(Some(Some(1))))
    println(two(Err("x"), 1, "y"))
    println(two(Ok(1), 2, "y"))
    println(apply(Some(3), |o| o.unwrapOr(0)))
    println(outer("hi"))
    val o = Some(1)
    println(borrowHas(o))
    println(borrowHas(&o))
    println(showPair(Pair { a: None, b: 5 }))
    val p = Box { a: None, b: 5 }
    println(p.b)
    val h = Holder { v: 1 }
    println(h.pick(None, 42))
    println(h.pick(Some("s"), "d"))
    val empty: Option<i64> = first([])
    println(empty.unwrapOr(7))
    val base = allocLive()
    var total = 0
    for _i in 0..200 {
        if has(Some("x" + "y")) { total += 1 }
        if unwrapOr(Err("e" + ""), 1) == 1 { total += 1 }
    }
    println(total)
    println(allocLive() == base)
}
"""
EXPECTED = ("true\n3\n9\n1\n42\ns\ntrue\ntwo\ntwo\n3\ntrue\ntrue\n"
            "true\nfalse\n5\n42\ns\n7\n400\ntrue\n")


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


PRELUDE = """fn has<T>(o: Option<T>) -> bool { return o.isSome() }
fn pick<T>(o: Option<T>, d: T) -> T {
    match o { Some(v) => return v.clone(), None => return d }
}
fn first<T>(xs: Vec<T>) -> Option<T> {
    if xs.isEmpty() { return None }
    return Some(xs[0].clone())
}
"""


class GenericArgInfer61(unittest.TestCase):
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

    def test_uninferrable_is_pointed(self):
        cases = [
            ("println(has(None))",
             "cannot infer type parameter(s) T of has"),
            ("println(first([]).unwrapOr(0))",
             "cannot infer type parameter(s) T of first"),
            ("println(pick(Some(1), \"s\"))",
             "type parameter T is both i64 and str"),
            ("println(pick(None, None))",
             "cannot infer type parameter(s) T of pick"),
        ]
        for body, needle in cases:
            with self.subTest(body=body):
                src = ("#strict\n" + PRELUDE + "fn main() { " +
                       body + " }\n")
                r = check(src)
                self.assertNotEqual(r.returncode, 0, r.stderr)
                self.assertIn("E_GENERIC", r.stderr)
                self.assertIn(needle, r.stderr)


if __name__ == "__main__":
    unittest.main()
