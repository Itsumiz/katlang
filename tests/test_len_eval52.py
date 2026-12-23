#!/usr/bin/env python3
"""Slice 52: len() evaluates its argument exactly once.

Before: C99 len(fresh Vec/Map) in #strict called the producer
twice (gen_call spilled it to a statement temp, then the len
branch regenerated it via receiver_addr), C99 len(fresh array)
in #nonstrict dropped the call entirely (compile-time N, arg
expression discarded), and LLVM len(fresh array) in #strict
leaked the elements (gen_place without track_fresh). Also
a.len() did not exist for fixed arrays and the unknown-method
hint suggested `impl [i64; 2]`, which does not parse. Now:
exactly-once on both backends x both modes, fresh owned args
drop at statement end in #strict, a.len() is sugar for len(a),
and the array hint names the real options.
"""
import os, shutil, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

BODY = """fn mkv() -> Vec<str> {
    println("mkv")
    return ["a" + "b", "c" + "d"]
}
fn mkm() -> Map<str, str> {
    println("mkm")
    var m: Map<str, str> = Map.new()
    m["k" + "1"] = "v" + "1"
    return m
}
fn mka() -> [str; 2] {
    println("mka")
    return ["a" + "b", "c" + "d"]
}
fn main() {
    val base = allocLive()
    println(len(mkv()))
    println(allocLive() == base)
    println(len(mkm()))
    println(allocLive() == base)
    println(len(mka()))
    println(allocLive() == base)
    println(mka().len())
    println(allocLive() == base)
    var a: [str; 3] = ["x" + "y", "z" + "w", "p" + "q"]
    println(a.len())
    println(len(a))
    println(a[0])
    var v: Vec<i64> = [1, 2]
    println(len(v))
    println(v.len())
    println("done")
}
"""
# #nonstrict allocLive counts uncollected garbage, so the
# flat-alloc assertions are #strict-only; side-effect counts
# (each producer printed exactly once) hold in both modes.
EXPECTED_STRICT = ("mkv\n2\ntrue\n"
                   "mkm\n1\ntrue\n"
                   "mka\n2\ntrue\n"
                   "mka\n2\ntrue\n"
                   "3\n3\nxy\n2\n2\ndone\n")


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


class LenEval52(unittest.TestCase):
    def test_len_evaluates_once_strict(self):
        for target in (None, "llvm"):
            with self.subTest(target=target or "c99"):
                r = build_and_run("#strict\n" + BODY, target)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                self.assertEqual(r.stdout, EXPECTED_STRICT)

    def test_len_evaluates_once_nonstrict(self):
        for target in (None, "llvm"):
            with self.subTest(target=target or "c99"):
                r = build_and_run("#nonstrict\n" + BODY, target)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                for name in ("mkv", "mkm"):
                    self.assertEqual(
                        r.stdout.count(name + "\n"), 1, r.stdout)
                self.assertEqual(
                    r.stdout.count("mka\n"), 2, r.stdout)
                self.assertTrue(
                    r.stdout.endswith("3\n3\nxy\n2\n2\ndone\n"),
                    r.stdout)

    def test_array_unknown_method_hint(self):
        src = ("#nonstrict\nfn main() {\n"
               "    var a: [i64; 2] = [1, 2]\n"
               "    println(a.frobnicate())\n}\n")
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "prog.kat")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(src)
            r = subprocess.run(KATC + ["check", path],
                               capture_output=True, text=True,
                               timeout=60)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("E_NAME", r.stderr)
            self.assertIn("fixed array methods: len/clone/",
                          r.stderr)
            self.assertNotIn("impl [i64;2]", r.stderr)

    def test_array_len_arity(self):
        src = ("#nonstrict\nfn main() {\n"
               "    var a: [i64; 2] = [1, 2]\n"
               "    println(a.len(1))\n}\n")
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "prog.kat")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(src)
            r = subprocess.run(KATC + ["check", path],
                               capture_output=True, text=True,
                               timeout=60)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("E_ARITY", r.stderr)

    @unittest.skipUnless(shutil.which("gcc")
                         or shutil.which("cc"),
                         "no C compiler for sanitizer gate")
    def test_body_asan_ubsan_c99(self):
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
            env = dict(os.environ,
                       ASAN_OPTIONS="detect_leaks=1")
            r = subprocess.run([exe], capture_output=True,
                               text=True, timeout=120, env=env)
            self.assertEqual(r.returncode, 0,
                             r.stdout + r.stderr)
            self.assertEqual(r.stdout, EXPECTED_STRICT)


if __name__ == "__main__":
    unittest.main()
