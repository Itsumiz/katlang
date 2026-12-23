#!/usr/bin/env python3
"""Slice 119: owned str keys in minBy/maxBy/sortBy drop.

Slice 118 found Vec.minBy(|w| w + "!") leaked every key
(allocLive 3 for 3 elements, both backends; the array form
mirrored it, sortBy leaked its key buffer contents too).
An owned str key is the caller's to drop: loser keys drop
immediately, the old best drops on replace, the final best
drops at the end, sortBy drops all keys before freeing the
key buffer. &str keys alias elements and are never dropped;
literal keys are registry-safe. No semantics change.
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = r'''struct Pt { pub name: str, pub x: i64 }
fn keyOf(w: &str) -> str { return w + "!" }
fn run() {
    val v: Vec<str> = ["pear", "fig", "plum"]
    println(v.minBy(|w| w + "!"))
    println(v.maxBy(|w| w + "!"))
    println(v.minBy(keyOf))
    println(v.minBy(|w| w.clone()))
    println(v.minBy(|w| "zz"))
    println(v.minBy(|w| w))
    println(v)
    val empty: Vec<str> = []
    println(empty.minBy(|w| w + "!"))
    var s: Vec<str> = ["pear", "fig", "plum"]
    s.sortBy(|w| w + "!")
    println(s)
    var sorted: Vec<str> = ["fig", "pear", "plum"]
    sorted.sortBy(keyOf)
    println(sorted)
    var desc: Vec<str> = ["plum", "pear", "fig"]
    desc.sortBy(|w| w + "!")
    println(desc)
    var one: Vec<str> = ["only"]
    one.sortBy(|w| w + "!")
    println(one)
    var t: Vec<str> = ["pear", "fig"]
    t.sortBy(|w| w)
    println(t)
    var pts: Vec<Pt> = [Pt { name: "pear", x: 1 },
                        Pt { name: "fig", x: 2 }]
    pts.sortBy(|p| p.name + "!")
    println(pts[0].name)
    println(pts[1].name)
    val a: [str; 3] = ["pear", "fig", "plum"]
    println(a.minBy(|w| w + "!"))
    println(a.maxBy(keyOf))
    println(a.minBy(|w| w))
    println(a)
}
fn main() { run(); println(allocLive()) }
'''
EXPECTED = ('Some("fig")\nSome("plum")\nSome("fig")\n'
            'Some("fig")\nSome("pear")\nSome("fig")\n'
            '["pear", "fig", "plum"]\nNone\n'
            '["fig", "pear", "plum"]\n'
            '["fig", "pear", "plum"]\n'
            '["fig", "pear", "plum"]\n["only"]\n'
            '["fig", "pear"]\nfig\npear\n'
            'Some("fig")\nSome("plum")\nSome("fig")\n'
            '["pear", "fig", "plum"]\n0\n')


def build_and_run(src, td, target=None, mode="#strict", cc=None,
                  env_extra=None):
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
    if env_extra:
        env.update(env_extra)
    r = subprocess.run(KATC + args, capture_output=True,
                       text=True, timeout=120, cwd=td, env=env)
    if r.returncode != 0:
        return r
    return subprocess.run([exe], capture_output=True, text=True,
                          timeout=30, cwd=td, env=env,
                          stdin=subprocess.DEVNULL)


def cases():
    out = [(None, None), ("llvm", None)]
    if shutil.which("gcc"):
        out.append((None, "gcc"))
    if shutil.which("clang"):
        out.append((None, "clang"))
    return out


class OwnedKey119(unittest.TestCase):
    def test_c_clang_gcc_llvm_agree(self):
        for target, cc in cases():
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(PROG, td, target=target, cc=cc)
                self.assertEqual(r.returncode, 0,
                                 (target, cc, r.stdout, r.stderr))
                self.assertEqual(r.stdout, EXPECTED, (target, cc))

    def test_nonstrict_gc_stress(self):
        for target, cc in cases():
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(
                    PROG, td, target=target, mode="#nonstrict",
                    cc=cc, env_extra={"KAT_GC_STRESS": "1"})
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
            ("struct Pt { pub name: str }\n"
             "fn main() {\n"
             "    val v: Vec<Pt> = [Pt { name: \"a\" }]\n"
             "    println(v.minBy(|p| p.name))\n}\n",
             "E_MOVE", "partial move"),
            ("fn main() {\n"
             "    val v: Vec<str> = [\"a\"]\n"
             "    println(v.minBy(|w| [w]))\n}\n",
             "E_TYPE", "minBy key must be i64/f64/bool/str"),
            ("fn main() {\n"
             "    var v: Vec<str> = [\"a\", \"b\"]\n"
             "    v.sortBy(|w| [w])\n}\n",
             "E_TYPE", "sortBy key must be i64/f64/bool/str"),
        ]
        for src, code, frag in bad:
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "bad.kat")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write("#strict\n" + src)
                r = subprocess.run(
                    KATC + ["check", path], capture_output=True,
                    text=True, timeout=60, cwd=td)
                self.assertNotEqual(r.returncode, 0, src)
                self.assertIn(code, r.stderr, src)
                self.assertIn(frag, r.stderr, src)


if __name__ == "__main__":
    unittest.main()
