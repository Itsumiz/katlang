#!/usr/bin/env python3
"""Slice 100: &"literal" borrows and &str literal defaults.

&"missing" was E_BORROW ("can only borrow a place"), forcing a
bound-var fallback dance for Map.getOr and keeping txPadLeft's
fill an owned `str = " "` default because a borrowed parameter
could not default at all (03:00 &str worker need #2). A plain
string literal is static storage, so &"..." is a sound &str with
no lender: it can be passed, stored in a &str field, returned,
and used as a getOr default (both backends spill a slot where
the borrowed-default helper wants an address). &GREETING on a
str const folds to the literal borrow. A &str parameter may now
default to a string literal (`fill: &str = " "`); every other
borrow default, &mut "x", and &interp / &temp stay pointed
E_BORROW. Formatter: `return &"x"` / `return -1` hug (the token
before & / - is a keyword, not a value, so it is not binary).
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = r'''const GREETING: str = "hi"
const FALLBACK: str = "none"
struct Tag { name: &str }
struct Named { name: &str = "anon" }
struct Box { x: i64 }
impl Box {
    fn tag(self, s: &str = "t") -> str { return s.clone() }
}
fn show(s: &str) { println(s) }
fn pad(s: &str, width: i64, fill: &str = " ") -> str {
    var out: str = s.clone()
    while len(out) < width { out = fill + out }
    return out
}
fn padZero(s: &str, width: i64, fill: &str = &"0") -> str {
    return pad(s, width, fill)
}
fn greet() -> &str { return &"yo" }
fn pick(flag: bool) -> &str {
    if flag { return &"yes" }
    return &"no"
}
fn run() {
    var m: Map<str, str> = [:]
    m.set("a", "1")
    println(m.getOr("b", &"missing"))
    println(m.getOr("a", &"missing"))
    println(m.getOr("b", &FALLBACK))
    show(&"hello")
    show(&GREETING)
    val t = Tag { name: &"kaity" }
    println(t.name)
    val anon = Named {}
    println(anon.name)
    var k = &"x"
    k = &"y"
    println(k)
    println(&"a" == &"a")
    val many = match 2 { 1 => &"one", _ => &"many" }
    println(many)
    println(pick(true))
    println(pick(false))
    println(greet())
    println("[" + pad("42", 5) + "]")
    println("[" + pad("42", 5, "0") + "]")
    println("[" + padZero("42", 5) + "]")
    val b = Box { x: 1 }
    println(b.tag())
    println(b.tag("u"))
}
fn main() {
    run()
    println(allocLive())
}
'''
EXPECTED = ("missing\n1\nnone\nhello\nhi\nkaity\nanon\ny\ntrue\nmany\n"
            "yes\nno\nyo\n[   42]\n[00042]\n[00042]\nt\nu\n0\n")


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


class StrLitBorrow100(unittest.TestCase):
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

    def test_fmt_hugs_literal_borrow(self):
        src = ("#strict\nfn f() -> i64 {\n    return -1\n}\n"
               "fn g() -> &str {\n    return &\"x\"\n}\n"
               "fn main() {\n    val a = 1 & 2\n"
               "    val b = 3 - 1\n    println(a + b)\n}\n")
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "prog.kat")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(src)
            r = subprocess.run(KATC + ["fmt", path],
                               capture_output=True, text=True,
                               timeout=60, cwd=td)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout, src)
            # Idempotent: formatting the formatted text is stable.
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(r.stdout)
            r2 = subprocess.run(KATC + ["fmt", "--check", path],
                                capture_output=True, text=True,
                                timeout=60, cwd=td)
            self.assertEqual(r2.returncode, 0, r2.stderr)

    def test_still_rejected(self):
        bad = [
            ('fn f(s: &mut str) { println(s) }\n'
             'fn main() { f(&mut "x") }\n',
             "cannot take &mut of a string literal"),
            ('fn main() { val n = 1; val r = &"{n}"; println(r) }\n',
             "can only borrow a place"),
            ("fn main() { val r = &42; println(r) }\n",
             "can only borrow a place"),
            ("const N: i64 = 3\n"
             "fn main() { val r = &N; println(r) }\n",
             "cannot borrow const N"),
            ("fn f(n: &i64 = 0) { println(n) }\n"
             "fn main() { f() }\n",
             "only &str may default"),
            ('fn f(s: &str = "a" + "b") { println(s) }\n'
             "fn main() { f() }\n",
             "only &str may default"),
            ('fn f(s: &mut str = "x") { println(s) }\n'
             "fn main() { f() }\n",
             "only &str may default"),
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
