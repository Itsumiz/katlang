#!/usr/bin/env python3
"""Slice 104: range-index syntax xs[lo..hi].

`xs[1..3]` was E_PARSE; only xs.slice(lo, hi) existed. The
parser now desugars xs[lo..hi] / xs[lo..] / xs[..hi] / xs[..]
to the Vec slice / drop / take / clone methods both backends
already implement, so clamping, fresh-owned-result and
cloneable-element rules are inherited exactly and the ASTs are
identical. Non-Vec receivers (str, fixed array, Map) are a
pointed E_TYPE naming the range spelling, never the desugared
method; ..= is a pointed E_PARSE (hi+1 would wrap at i64 max).
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = r'''fn tap(n: i64) -> i64 {
    println(n)
    return n
}
fn mk() -> Vec<i64> {
    return [7, 8, 9]
}
fn head(xs: &Vec<i64>) -> Vec<i64> {
    return xs[..2]
}
fn run() {
    var xs: Vec<i64> = [1, 2, 3, 4, 5]
    println(xs[1..3])
    println(xs[2..])
    println(xs[..2])
    println(xs[..])
    println(xs[-9..99])
    println(xs[3..1])
    println(xs[0..0])
    println(xs[tap(1)..tap(3)])
    println(xs[1..4][0..2])
    println(mk()[1..])
    println(head(&xs))
    xs.push(6)
    println(xs[4..])
    var words: Vec<str> = ["ana", "kaity", "lily"]
    var part = words[1..]
    part[0] = "changed"
    println(part)
    println(words)
    println(xs)
}
fn main() {
    run()
    println(allocLive())
}
'''
EXPECTED = ("[2, 3]\n[3, 4, 5]\n[1, 2]\n[1, 2, 3, 4, 5]\n"
            "[1, 2, 3, 4, 5]\n[]\n[]\n1\n3\n[2, 3]\n[2, 3]\n"
            "[8, 9]\n[1, 2]\n[5, 6]\n[\"changed\", \"lily\"]\n"
            "[\"ana\", \"kaity\", \"lily\"]\n[1, 2, 3, 4, 5, 6]\n0\n")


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


class RangeSlice104(unittest.TestCase):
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

    def test_pointed_errors(self):
        bad = [
            ("fn main() {\n    val s = \"hello\"\n"
             "    println(s[1..3])\n}\n",
             "E_TYPE", "substring(s, start, len)"),
            ("fn main() {\n    val xs = [1, 2, 3]\n"
             "    println(xs[0..2])\n}\n",
             "E_TYPE", "annotate the literal as a Vec"),
            ("fn main() {\n    var m = [\"a\": 1]\n"
             "    println(m[0..1])\n}\n",
             "E_TYPE", "m.keys()[lo..hi]"),
            ("fn main() {\n    var xs: Vec<i64> = [1, 2, 3]\n"
             "    println(xs[0..=1])\n}\n",
             "E_PARSE", "write xs[lo..hi + 1]"),
            ("fn main() {\n    var xs: Vec<i64> = [1, 2, 3]\n"
             "    xs[0..1] = [9]\n}\n",
             "E_ASSIGN", "fresh Vec value, not storage"),
            ("fn main() {\n    var xs: Vec<i64> = [1, 2, 3]\n"
             "    println(xs[\"a\"..2])\n}\n",
             "E_TYPE", "i64"),
            ("fn main() {\n    println(5[0..1])\n}\n",
             "E_TYPE", "range-index xs[lo..hi] needs a Vec<T>"),
        ]
        for src, code, needle in bad:
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "prog.kat")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write("#strict\n" + src)
                r = subprocess.run(KATC + ["check", path],
                                   capture_output=True, text=True,
                                   timeout=60, cwd=td)
                self.assertNotEqual(r.returncode, 0, src)
                self.assertIn(f"error[{code}]", r.stderr, src)
                self.assertIn(needle, r.stderr, src)

    def test_fmt_preserves_range_index(self):
        src = ("#strict\nfn main() {\n"
               "    var xs: Vec<i64> = [1, 2, 3]\n"
               "    println(xs[0..2])\n"
               "    println(xs[1..])\n"
               "    println(xs[..])\n}\n")
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "prog.kat")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(src)
            r = subprocess.run(KATC + ["fmt", path],
                               capture_output=True, text=True,
                               timeout=60, cwd=td)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout, src)


if __name__ == "__main__":
    unittest.main()
