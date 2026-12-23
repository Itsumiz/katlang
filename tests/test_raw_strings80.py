#!/usr/bin/env python3
"""Slice 80: raw strings r"..." / r#"..."# (Kaity's pick).

Normal strings keep always-on interpolation ("hi {name}", {{ }}
for literal braces). Raw strings are the no-magic form: no
escapes decoded, no interpolation, contents exactly as written
-- JSON, regexes and Windows paths read plain. Add #s to embed
a quote (r#"..."#) or a quote plus fewer #s (r##"..."##).
Unclosed raw strings are a pointed E_PARSE at the opener.
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = r'''const JSON: str = r#"{"hits": 3}"#
fn shout(s: str) -> str { return s + "!" }
fn greet(punct: str = r"}") -> str { return punct }
fn main() {
    val n = 3
    println(JSON)
    println(r#"{\"hits\": {n}}"#)
    println(r"C:\Users\kaity\file.txt")
    println(r#"{n} "quoted" \n"#)
    println(r##"a "# b"##)
    println(r"")
    println(r"\d+\s*{x}")
    println("interp still {n}")
    println("{shout(r#\"{x}\"#)}")
    println(greet())
    println(len(r"a\nb"))
    println(r"ab" + r#"c"d"#)
    println(r"{}" == "{{}}")
    val multi = r#"line1
line2 {not interp}"#
    println(multi)
    var r = 41
    r += 1
    println(r)
    match JSON {
        r#"{"hits": 3}"# => println("match raw")
        _ => println("other")
    }
}
'''
EXPECTED = ('{"hits": 3}\n{\\"hits\\": {n}}\nC:\\Users\\kaity\\file.txt\n'
            '{n} "quoted" \\n\na "# b\n\n\\d+\\s*{x}\ninterp still 3\n'
            '{x}!\n}\n4\nabc"d\ntrue\nline1\nline2 {not interp}\n'
            '42\nmatch raw\n')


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


class RawStrings80(unittest.TestCase):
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

    def test_unclosed_pointed(self):
        bad = [
            ('println(r#"unclosed)', '"#'),
            ('println(r"unclosed)', '"'),
            ('println(r##"a "# b)', '"##'),
        ]
        for stmt, closer in bad:
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "prog.kat")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write("#nonstrict\nfn main() {\n    "
                             + stmt + "\n}\n")
                r = subprocess.run(KATC + ["check", path],
                                   capture_output=True, text=True,
                                   timeout=60, cwd=td)
                self.assertNotEqual(r.returncode, 0, stmt)
                self.assertIn("error[E_PARSE]", r.stderr, stmt)
                self.assertIn("unclosed raw string", r.stderr, stmt)
                self.assertIn("expected: " + closer, r.stderr, stmt)
                self.assertIn(":3:", r.stderr, (stmt, r.stderr))

    def test_fmt_preserves_and_idempotent(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "prog.kat")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("#strict\n" + PROG)
            r1 = subprocess.run(KATC + ["fmt", path],
                                capture_output=True, text=True,
                                timeout=60, cwd=td)
            self.assertEqual(r1.returncode, 0, r1.stderr)
            self.assertIn(r'r#"{"hits": 3}"#', r1.stdout)
            self.assertIn(r'r"C:\Users\kaity\file.txt"', r1.stdout)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(r1.stdout)
            r2 = subprocess.run(KATC + ["fmt", path],
                                capture_output=True, text=True,
                                timeout=60, cwd=td)
            self.assertEqual(r2.returncode, 0, r2.stderr)
            self.assertEqual(r1.stdout, r2.stdout)
            # Formatted output still compiles to the same program.
            r = build_and_run(r1.stdout.split("\n", 1)[1], td)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(r.stdout, EXPECTED)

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
