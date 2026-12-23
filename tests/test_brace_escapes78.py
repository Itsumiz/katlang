#!/usr/bin/env python3
"""Slice 78: escaped braces are literal, never interpolation.

The parser used to decode_string() first and scan for {expr}
afterwards, so provenance was lost: "\\x7b" and "\\u007b" decoded
to "{" and then failed with E_PARSE unclosed interpolation --
JSON text needed a chr(123) workaround. Interpolation is now
scanned on the raw literal body: \\{, \\}, \\x7b, \\u007b and
\\u{7b} are literal braces, {{ }} still collapse, real {expr}
still interpolates (including beside escaped braces), and a
nested string inside {expr} keeps its own escapes/interpolation
without closing the outer one. Empty {} and unclosed { get
pointed hints naming the literal-brace spellings.
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = r'''const OPEN: str = "\x7b"
fn shout(s: str) -> str { return s + "!" }
fn greet(punct: str = "\{") -> str { return punct }
fn main() {
    val hits = 3
    println("\x7b")
    println("\u007b\u007d")
    println("\u{7b}x\u{7d}")
    println("a\{b\}c")
    println("\{\"hits\": {hits}\}")
    println("{{hits}} {hits}")
    println("\{{hits}")
    println(OPEN + greet())
    println("{shout(\"a\\{b\\}c\")}")
    println("{shout(\"\\x7b\\n\")}")
    println("{shout(\"hi {hits}\")}")
    val s = "\x7b"
    match s {
        "\{" => println("brace pattern")
        _ => println("other")
    }
    match "\x7d" {
        "\}" => println("close pattern")
        _ => println("other")
    }
}
'''
EXPECTED = ("{\n{}\n{x}\na{b}c\n{\"hits\": 3}\n{hits} 3\n{3\n"
            "{{\na{b}c!\n{\n!\nhi 3!\nbrace pattern\n"
            "close pattern\n")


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


class BraceEscapes78(unittest.TestCase):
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
                self.assertEqual(r.stdout, EXPECTED, (target, cc))

    def test_pointed_errors(self):
        bad = [
            (r'println("{}")', "empty {} in string interpolation",
             r"{{}} or \{\}"),
            (r'println("{")', "unclosed { in string interpolation",
             r"{{ or \{"),
            (r'println("{x")', "unclosed { in string interpolation",
             r"{{ or \{"),
            (r'println("{x y}")', "bad interpolation {x y}",
             "single expression"),
            (r'println("\q")', "unknown escape", "{ } xHH"),
        ]
        for stmt, needle, hint in bad:
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "prog.kat")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write("#nonstrict\nfn main() {\n"
                             "    val x = 1\n    " + stmt + "\n}\n")
                r = subprocess.run(KATC + ["check", path],
                                   capture_output=True, text=True,
                                   timeout=60, cwd=td)
                self.assertNotEqual(r.returncode, 0, stmt)
                self.assertIn("error[E_PARSE]", r.stderr, stmt)
                self.assertIn(needle, r.stderr, stmt)
                self.assertIn(hint, r.stderr, stmt)
                # The caret lands on the offending brace/escape,
                # not the start of the statement.
                self.assertIn(":4:", r.stderr, (stmt, r.stderr))

    def test_asan_ubsan_gcc(self):
        gcc = shutil.which("gcc")
        if not gcc:
            self.skipTest("gcc unavailable")
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "prog.kat")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("#strict\n" + PROG)
            c_path = os.path.join(td, "prog.c")
            r = subprocess.run(
                KATC + ["build", path, "--target", "c",
                        "-o", c_path],
                capture_output=True, text=True, timeout=120, cwd=td)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            exe = os.path.join(td, "prog_asan")
            r = subprocess.run(
                [gcc, "-std=c99", "-Wall", "-Wextra", "-Werror",
                 "-fsanitize=address,undefined", "-g",
                 c_path, "-o", exe, "-lm", "-lpthread", "-ldl"],
                capture_output=True, text=True, timeout=180, cwd=td)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            r = subprocess.run([exe], capture_output=True,
                               text=True, timeout=30, cwd=td,
                               stdin=subprocess.DEVNULL)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(r.stdout, EXPECTED)


if __name__ == "__main__":
    unittest.main()
