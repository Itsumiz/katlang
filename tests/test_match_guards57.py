#!/usr/bin/env python3
"""Slice 57: match guards `pat if <bool> => ...` both backends.

Before: E_PARSE/E_MATCH -- classifying by payload needed
nested ifs inside every arm. Now the guard sees the payload
binding, runs only when the pattern matches (short-circuit
&& inside it included), and may repeat a pattern after a
guarded arm. A guarded arm never counts toward
exhaustiveness (its guard can fail), duplicates after an
unguarded arm stay E_MATCH, the guard must be bool and
cannot move owned values (later arms would read the
moved-from value). Copy-payload bindings are copies in
LLVM too now (they aliased the scrutinee slot, so mutating
the scrutinee in a guard/body changed the binding; C
already copied).
"""
import os, shutil, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

BODY = """enum Shape { Circle(f64), Rect(f64), None }
enum Msg { Text(str), Num(i64), Empty }
enum E { T(i64), N }
fn describe(s: &Shape) -> str {
    return match s {
        Shape.Circle(r) if r > 10.0 => "big circle",
        Shape.Circle(r) => "circle {r}",
        Shape.Rect(w) if w == 0.0 => "degenerate",
        Shape.Rect(w) => "rect {w}",
        Shape.None => "none",
    }
}
fn probe(tag: str, ok: bool) -> bool {
    println("guard {tag}")
    return ok
}
fn reset(e: mut E) -> bool { e = E.N; return true }
fn main() {
    val shapes: Vec<Shape> = [Shape.Circle(20.0),
        Shape.Circle(2.0), Shape.Rect(0.0), Shape.Rect(3.0),
        Shape.None]
    for s in shapes { println(describe(&s)) }
    val n = 7
    match n {
        0 => println("zero"),
        _ if n > 5 => println("big"),
        _ => println("small"),
    }
    println(match n { 7 if n > 100 => 1, 7 => 2, _ => 3 })
    println(match "go" {
        "go" if n == 7 => "yes", "go" => "no", _ => "?" })
    println(match true {
        true if n == 8 => 1, true => 2, false => 3 })
    println(match n { _ if n == 7 => "wild guard", _ => "wild" })
    println(match n {
        1 | 7 if n > 3 => "or guard", _ => "other" })
    val msgs: Vec<Msg> = [Msg.Text("hello"), Msg.Text("hi"),
        Msg.Num(3), Msg.Empty]
    for m in msgs {
        match m {
            Msg.Text(t) if len(t) > 3 && probe("text", true) =>
                println("long {t}"),
            Msg.Text(t) => println("short {t}"),
            Msg.Num(v) if probe("num", v > 10) =>
                println("big {v}"),
            Msg.Num(v) => println("small {v}"),
            Msg.Empty => println("empty"),
        }
    }
    val base = allocLive()
    for i in 0..50 {
        val s = match i {
            1 if contains(toUpper("abc"), "B") => "one",
            _ if contains(toUpper("xyz"), "Q") => "never",
            _ => "other",
        }
        if i == 1 { println(s) }
    }
    println(allocLive() == base)
    val f = |x: i64| match x {
        1 if x > 0 => "pos one", _ => "other" }
    println(f(1))
    println(f(2))
    var total = 0
    for i in 0..10 {
        match i {
            3 if i > 1 => { defer println("defer3"); total += 100 },
            5 => break,
            _ => total += 1,
        }
    }
    println(total)
    var e = E.T(5)
    match e {
        E.T(t) if reset(&mut e) => println(t),
        _ => println("other"),
    }
    println(e)
    var e2 = E.T(9)
    match e2 {
        E.T(t) => { e2 = E.N; println(t) },
        _ => println("other"),
    }
}
"""
EXPECTED = ("big circle\ncircle 2.0\ndegenerate\nrect 3.0\nnone\n"
            "big\n2\nyes\n2\nwild guard\nor guard\n"
            "guard text\nlong hello\nshort hi\n"
            "guard num\nsmall 3\nempty\none\ntrue\n"
            "pos one\nother\ndefer3\n104\n5\nN\n9\n")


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


class MatchGuards57(unittest.TestCase):
    def test_guards_strict(self):
        for target in (None, "llvm"):
            with self.subTest(target=target or "c99"):
                r = build_and_run("#strict\n" + BODY, target)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                self.assertEqual(r.stdout, EXPECTED)
                self.assertNotIn("warning", r.stderr)

    def test_guards_nonstrict(self):
        for target in (None, "llvm"):
            with self.subTest(target=target or "c99"):
                r = build_and_run("#nonstrict\n" + BODY, target)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                # allocLive counts uncollected garbage in
                # #nonstrict; everything else is identical.
                self.assertEqual(
                    r.stdout.replace("false\npos one",
                                     "true\npos one"),
                    EXPECTED)

    def test_guard_errors_pointed(self):
        cases = [
            ("enum E { A, B }\nfn main() { val e = E.A\n"
             "    match e { E.A if true => println(1), "
             "E.B => println(2) } }",
             "E_MATCH", "guarded arm does not count"),
            ("fn main() { match 1 { 1 => println(1), "
             "1 if true => println(2), _ => println(3) } }",
             "E_MATCH", "duplicate match pattern"),
            ("fn main() { match 1 { _ => println(1), "
             "1 if true => println(2) } }",
             "E_MATCH", "unreachable match arm"),
            ("fn main() { println(match 1 { "
             "1 if 2 => 1, _ => 0 }) }",
             "E_TYPE", "match guard must be bool"),
            ("fn take(s: str) -> bool { return len(s) > 0 }\n"
             "fn main() { val s = \"hi\" + \"\"\n"
             "    match 1 { 1 if take(s) => println(s), "
             "_ => println(0) } }",
             "E_MOVE", "guard cannot move"),
            ("enum E { T(str), N }\n"
             "fn reset(e: mut E) -> bool { e = E.N; return true }\n"
             "fn main() { var e = E.T(\"hi\" + \"\")\n"
             "    match e { E.T(t) if reset(&mut e) => println(t), "
             "_ => println(0) } }",
             "E_BORROW", None),
            ("fn main() { match 1 { _ if x > 0 => println(1), "
             "_ => println(0) } }",
             "E_NAME", None),
        ]
        for body, code, needle in cases:
            with self.subTest(code=code, body=body[:40]):
                r = check("#strict\n" + body + "\n")
                self.assertNotEqual(r.returncode, 0, r.stderr)
                self.assertIn(code, r.stderr)
                if needle:
                    self.assertIn(needle, r.stderr)

    def test_fmt_preserves_guard(self):
        src = ("#strict\nenum Shape { Circle(f64), None }\n"
               "fn main() {\n"
               "    val s = Shape.Circle(2.0)\n"
               "    match s {\n"
               "        Shape.Circle(r) if r > 1.0 => println(r),\n"
               "        Shape.Circle(r) => println(0.0),\n"
               "        Shape.None => println(-1.0),\n"
               "    }\n}\n")
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "prog.kat")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(src)
            r = subprocess.run(KATC + ["fmt", path],
                               capture_output=True, text=True,
                               timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("Shape.Circle(r) if r > 1.0 =>",
                          r.stdout)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(r.stdout)
            r2 = subprocess.run(KATC + ["fmt", path],
                                capture_output=True, text=True,
                                timeout=60)
            self.assertEqual(r2.stdout, r.stdout)  # idempotent

    @unittest.skipUnless(shutil.which("gcc")
                         or shutil.which("cc"),
                         "no C compiler for sanitizer gate")
    def test_guards_asan_ubsan_c99(self):
        with tempfile.TemporaryDirectory() as td:
            kat = os.path.join(td, "prog.kat")
            with open(kat, "w", encoding="utf-8") as fh:
                fh.write("#strict\n" + BODY)
            c = os.path.join(td, "prog.c")
            r = subprocess.run(
                KATC + ["build", kat, "--emit-c", c,
                        "-o", os.path.join(td, "prog")],
                capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            exe = os.path.join(td, "prog-asan")
            cc = shutil.which("gcc") or shutil.which("cc")
            r = subprocess.run(
                [cc, "-std=c99", "-Wall", "-Wextra",
                 "-Werror", "-fsanitize=address,undefined",
                 "-fno-sanitize-recover=all", "-g", c,
                 "-o", exe, "-lm", "-lpthread", "-ldl"],
                capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            env = dict(os.environ, ASAN_OPTIONS="detect_leaks=1")
            r = subprocess.run([exe], capture_output=True,
                               text=True, timeout=60, env=env,
                               stdin=subprocess.DEVNULL)
            self.assertEqual(r.returncode, 0,
                             r.stdout + r.stderr)
            self.assertEqual(r.stdout, EXPECTED)


if __name__ == "__main__":
    unittest.main()
