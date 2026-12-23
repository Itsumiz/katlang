#!/usr/bin/env python3
"""Slice 59: expected-type propagation + sibling inference.

Before: `val o: Option<i64> = if c { None } else { Some(1) }`
was E_GENERIC "cannot infer the Option type of None" -- the
expected type never reached match/if arms, and arms/elements
could not infer from each other either (`[None, Some(1)]`,
`if c { Ok(1) } else { Err("x") }`, bare enum variants in
arms, `val xs: Vec<i64> = []` all failed).

Now the expected type (annotation, parameter, return, field,
assignment target) propagates into every arm; without one, an
arm/element that cannot infer alone (None, Ok/Err, bare
variant, []) is deferred and rechecked against the sibling
type, with Ok/Err partial types completing each other.
Wrong-family expectations are pointed E_TYPE.
"""
import os, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

BODY = """enum Color { Red, Blue, Green }
struct P { o: Option<i64>, xs: Vec<str> }
fn pick(c: bool) -> Option<str> {
    return if c { None } else { Some("s" + "") }
}
fn res(c: bool) -> Result<i64, str> {
    return match c { true => Err("e" + ""), false => Ok(4) }
}
fn id<T>(x: T) -> T { return x }
fn main() {
    val a: Option<i64> = if true { None } else { Some(3) }
    println(a.unwrapOr(7))
    val b = if false { None } else { Some(3) }
    println(b.unwrapOr(7))
    val c = match 2 { 1 => Some(1), 2 => None, _ => Some(9) }
    println(c.unwrapOr(7))
    val d: Result<i64, str> =
        if true { Err("x" + "") } else { Ok(3) }
    println(d.unwrapOr(7))
    val e = if false { Ok(3) } else { Err("y" + "") }
    println(e.unwrapOr(7))
    println(pick(true).unwrapOr("d"))
    println(pick(false).unwrapOr("d"))
    println(res(true).unwrapOr(7))
    println(res(false).unwrapOr(7))
    var o: Option<i64> = Some(1)
    o = if true { None } else { Some(2) }
    println(o.unwrapOr(0))
    val p = P { o: if true { None } else { Some(2) }, xs: [] }
    println(p.o.unwrapOr(0))
    println(len(p.xs))
    val v1 = [None, Some(1), Some(2)]
    println(len(v1))
    println(v1[1].unwrapOr(0))
    val v2: Vec<Option<str>> = [Some("a" + ""), None]
    println(v2[0].unwrapOr("z"))
    println(v2[1].unwrapOr("z"))
    val nested: Option<Option<i64>> =
        if true { Some(None) } else { None }
    println(nested.isSome())
    val nested2 = if true { Some(None) } else { Some(Some(5)) }
    println(nested2.unwrapOr(None).unwrapOr(0))
    val col: Color = if true { Red } else { Blue }
    println(col)
    val col2 = if false { Red } else { Color.Green }
    println(col2)
    val cols = [Red, Color.Blue, Green]
    println(len(cols))
    println(cols[2])
    val empty: Vec<i64> = []
    println(len(empty))
    val empty2 = if true { [] } else { empty }
    println(len(empty2))
    val viaId = id(if true { None } else { Some(8) })
    println(viaId.unwrapOr(0))
    val shape: Option<Color> =
        if true { Some(Red) } else { None }
    println(shape.isSome())
    val partial = if true { Some(Ok(1)) } else { Some(Err("e")) }
    println(partial.isSome())
    val arrRes = [Ok(1), Err("e" + "")]
    println(len(arrRes))
    var total = 0
    val base = allocLive()
    for i in 0..50 {
        val s: Option<str> =
            if i % 2 == 0 { None } else { Some(toUpper("ab")) }
        total += len(s.unwrapOr(""))
    }
    println(total)
    println(allocLive() == base)
}
"""
EXPECTED = ("7\n3\n7\n7\n7\nd\ns\n7\n4\n0\n0\n0\n3\n1\na\nz\n"
            "true\n0\nRed\nGreen\n3\nGreen\n0\n0\n0\ntrue\n"
            "true\n2\n50\ntrue\n")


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


class ExpectedInference59(unittest.TestCase):
    def test_strict(self):
        for target in (None, "llvm"):
            with self.subTest(target=target or "c99"):
                r = build_and_run("#strict\n" + BODY, target)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                self.assertEqual(r.stdout, EXPECTED)
                self.assertNotIn("warning", r.stderr)

    def test_nonstrict(self):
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
            ("val x: i64 = if true { None } else { 3 }",
             "E_TYPE", "None builds Option<T>, but i64"),
            ("val x = if true { None } else { None }",
             "E_GENERIC", "cannot infer the Option type"),
            ("val x = if true { Ok(1) } else { Ok(2) }",
             "E_GENERIC", "cannot infer the other type of Ok"),
            ("val x = []",
             "E_GENERIC", "cannot infer the element type of []"),
            ("val x: i64 = []",
             "E_TYPE", "[] builds an empty Vec<T>, but i64"),
            ("val s = \"x\" + \"\"\n"
             "    val o = if true { Err(s) } else { Ok(1) }\n"
             "    println(s)",
             "E_MOVE", "use of moved value 's'"),
            ("val s = \"x\" + \"\"\n"
             "    val o = if true { Some(s) } else { None }\n"
             "    println(s)",
             "E_MOVE", "use of moved value 's'"),
        ]
        for body, code, needle in cases:
            with self.subTest(code=code, body=body[:40]):
                src = ("#strict\nfn main() {\n    " + body +
                       "\n}\n")
                r = check(src)
                self.assertNotEqual(r.returncode, 0, r.stderr)
                self.assertIn(code, r.stderr)
                self.assertIn(needle, r.stderr)

    def test_enum_variant_errors(self):
        src = ("#strict\nenum Color { Red, Blue }\n"
               "fn main() {\n"
               "    val c = if true { Gren } "
               "else { Color.Red }\n"
               "    println(c)\n}\n")
        r = check(src)
        self.assertNotEqual(r.returncode, 0, r.stderr)
        self.assertIn("E_NAME", r.stderr)
        self.assertIn("unknown name 'Gren'", r.stderr)


if __name__ == "__main__":
    unittest.main()
