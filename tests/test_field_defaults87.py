#!/usr/bin/env python3
"""Slice 87: struct field defaults, struct P { x: i64 = 5 }.

Kaity's locked clean target includes field defaults; until now
the declaration was E_PARSE. A literal may omit a defaulted
field (P {} when all fields default). Each default is a
synthetic zero-arg fn in the defining file's scope, evaluated
fresh per construction: private helpers/consts work, caller
locals never leak in, owned defaults are never shared, and the
default is checked even when every literal supplies the field.
Borrow fields take no default (no lender). Generic structs
default non-parameter fields; a default does not pin a type
parameter. The formatter keeps `= value` and formats P {}
inline (empty braces used to mangle the rest of the file).
"""
import os, shutil, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

BODY = """fn secret() -> i64 { return 42 }
struct Cfg { port: i64 = secret(), host: str = "localhost",
             tags: Vec<str> = ["a"] }
struct Wrap<T> { v: T, n: i64 = 0 }
struct Inner { a: i64 = 3 }
struct Outer { inner: Inner = Inner {}, label: str = "o" }
fn main() {
    val a = Cfg {}
    val b = Cfg { port: 80 }
    var c = Cfg {}
    c.tags.push("b")
    val d = Cfg {}
    println("{a.host}:{a.port} {a.tags.len()}")
    println("{b.host}:{b.port}")
    println("{c.tags.len()} {d.tags.len()}")
    val w = Wrap { v: 7 }
    println("{w.v} {w.n}")
    val o = Outer {}
    println("{o.inner.a} {o.label}")
    println(Cfg(port: 81).host)
    println(Cfg(82).host)
    println(Cfg().port)
    println("done")
}
"""
EXPECTED = ("localhost:42 1\nlocalhost:80\n2 1\n7 0\n3 o\n"
            "localhost\nlocalhost\n42\ndone\n")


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


class FieldDefaults87(unittest.TestCase):
    def test_defaults_both_modes_backends(self):
        for mode in ("strict", "nonstrict"):
            for target in (None, "llvm"):
                with self.subTest(mode=mode,
                                  target=target or "c99"):
                    r = build_and_run("#" + mode + "\n" + BODY,
                                      target)
                    self.assertEqual(r.returncode, 0,
                                     r.stdout + r.stderr)
                    self.assertEqual(r.stdout, EXPECTED)

    def test_cross_file_private_helper_default(self):
        with tempfile.TemporaryDirectory() as td:
            with open(os.path.join(td, "lib.kat"), "w") as fh:
                fh.write("#strict\n"
                         "fn secret() -> i64 { return 42 }\n"
                         "pub struct Cfg { pub port: i64 = "
                         "secret(), pub host: str = "
                         "\"localhost\" }\n")
            main = os.path.join(td, "main.kat")
            with open(main, "w") as fh:
                fh.write("#strict\nimport \"lib.kat\"\n"
                         "fn main() { val c = Cfg {}; "
                         "println(\"{c.host}:{c.port}\") }\n")
            exe = os.path.join(td, "main")
            r = subprocess.run(KATC + ["build", main, "-o", exe],
                               capture_output=True, text=True,
                               timeout=120, cwd=td)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            r = subprocess.run([exe], capture_output=True,
                               text=True, timeout=60, cwd=td)
            self.assertEqual(r.stdout, "localhost:42\n")

    def test_strict_asan_leak_clean(self):
        cc = shutil.which("cc") or shutil.which("clang") \
            or shutil.which("gcc")
        if not cc:
            self.skipTest("no C compiler for sanitizer gate")
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "prog.kat")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("#strict\n" + BODY)
            c = os.path.join(td, "prog.c")
            r = subprocess.run(
                KATC + ["build", path, "-o",
                        os.path.join(td, "prog"),
                        "--emit-c", c],
                capture_output=True, text=True, timeout=120,
                cwd=td)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            exe = os.path.join(td, "prog-asan")
            r = subprocess.run(
                [cc, "-std=c99", "-Wall", "-Wextra", "-Werror",
                 "-fsanitize=address,undefined",
                 "-fno-sanitize-recover=all", "-g", c,
                 "-o", exe, "-lm"],
                capture_output=True, text=True, timeout=120,
                cwd=td)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            env = dict(os.environ, ASAN_OPTIONS="detect_leaks=1")
            r = subprocess.run([exe], capture_output=True,
                               text=True, timeout=60, cwd=td,
                               env=env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(r.stdout, EXPECTED)

    def test_negatives_pointed(self):
        cases = [
            # Caller locals never leak into a default.
            ("struct P { x: i64 = y }\n"
             "fn main() { val y = 3; println(P {}.x) }",
             "E_NAME", "unknown name 'y'"),
            # Checked even when every literal supplies the field,
            # and the diagnostic names the field, not the
            # synthetic fn.
            ("struct P { x: i64 = \"s\" }\n"
             "fn main() { println(P { x: 1 }.x) }",
             "E_TYPE", "P.x default returns i64, got str"),
            # Borrow field: no lender for a default.
            ("struct P { x: &i64 = 5 }\nfn main() { println(1) }",
             "E_BORROW", "cannot have a default"),
            # Bare missing field still errors, naming only it.
            ("struct P { x: i64, y: i64 = 2 }\n"
             "fn main() { println(P { y: 1 }.x) }",
             "E_STRUCT", "missing field(s): x"),
        ]
        for body, code, frag in cases:
            with self.subTest(body=body):
                r = katc("check", "#strict\n" + body + "\n")
                self.assertNotEqual(r.returncode, 0, r.stderr)
                self.assertIn(code, r.stderr)
                self.assertIn(frag, r.stderr)
                self.assertNotIn("__kat_field_default", r.stderr)

    def test_fmt_keeps_defaults_and_empty_literal(self):
        r = katc("fmt", "#strict\n" + BODY)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("port: i64 = secret()", r.stdout)
        self.assertIn("val a = Cfg {}", r.stdout)
        # Idempotent, and the formatted source still checks.
        r2 = katc("fmt", r.stdout)
        self.assertEqual(r2.stdout, r.stdout)
        r3 = katc("check", r.stdout)
        self.assertEqual(r3.returncode, 0, r3.stdout + r3.stderr)


if __name__ == "__main__":
    unittest.main()
