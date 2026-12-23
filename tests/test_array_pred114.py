#!/usr/bin/env python3
"""Slice 114: [T; N] predicate forms any/all/forEach and
count/find/rfind/position/rposition(|x| ...).

Aggregates landed in slice 113 but predicate forms were a
pointed E_NAME / "not a predicate" while Vec had them. Now
they work on [T; N] with exact Vec semantics on both
backends: copy elements by value, owned lent &T, any/all/
find/position short-circuit, rfind/rposition scan from the
end, find/rfind return copy/str only (str deep-copied so it
outlives a fresh array), fn-typed values keep predicate
meaning beside the slice-111 value forms.
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = r'''struct Pt { pub x: i64, pub name: str }
fn big(x: i64) -> bool { return x > 2 }
fn mkWords() -> [str; 3] {
    println(99)
    return ["pear" + "", "fig" + "", "plum" + ""]
}
fn pick() -> str {
    val m = mkWords().find(|w| w.len() == 3) else "none"
    return m
}
fn run() {
    val xs: [i64; 5] = [10, -3, 30, -3, 40]
    println(xs.any(|x| x > 35))
    println(xs.any(|x| x > 100))
    println(xs.all(|x| x > -10))
    println(xs.all(|x| x > 0))
    println(xs.count(|x| x % 2 == 0))
    println(xs.count(-3))
    println(xs.find(|x| x < 0))
    println(xs.rfind(|x| x < 0))
    println(xs.position(|x| x == 30))
    println(xs.rposition(|x| x == -3))
    println(xs.find(|x| x > 100))
    println(xs.position(|x| x > 100))
    println(xs.any(big))
    val p: fn(i64) -> bool = big
    println(xs.count(p))
    println(xs.find(p))
    println(xs.rposition(p))
    xs.forEach(|x| { print("{x},") })
    println("")
    val lim = 25
    println(xs.count(|x| x > lim))
    println(xs.any(|x| { println(x); return x == 30 }))
    println(xs.all(|x| { println(x); return x < 30 }))
    println(xs.rfind(|x| { println(x); return x < 0 }))
    val pts: [Pt; 3] = [Pt { x: 1, name: "a" },
                        Pt { x: 9, name: "bb" },
                        Pt { x: 5, name: "ccc" }]
    println(pts.any(|pt| pt.x > 8))
    println(pts.count(|pt| pt.name.len() > 1))
    println(pts.position(|pt| pt.x == 5))
    println(pts.all(|pt| pt.x > 0))
    pts.forEach(|pt| { print(pt.name) })
    println("")
    val words: [str; 3] = ["pear", "fig", "plum"]
    println(words.find(|w| w.len() == 3))
    println(words.rfind(|w| w.len() == 4))
    println(words.count(|w| w.startsWith("p")))
    println(pick())
    println((&xs).any(|x| x == 40))
    var mutarr: [i64; 3] = [5, 6, 5]
    mutarr[0] = 1
    println(mutarr.count(|x| x == 5))
    mutarr.forEach(|x| { print("{x} ") })
    println("")
}
fn main() {
    run()
    println(allocLive())
}
'''
EXPECTED = ('true\nfalse\ntrue\nfalse\n3\n2\nSome(-3)\n'
            'Some(-3)\nSome(2)\nSome(3)\nNone\nNone\n'
            'true\n3\nSome(10)\nSome(4)\n10,-3,30,-3,40,\n2\n'
            '10\n-3\n30\ntrue\n10\n-3\n30\nfalse\n'
            '40\n-3\nSome(-3)\n'
            'true\n2\nSome(2)\ntrue\nabbccc\n'
            'Some("fig")\nSome("plum")\n2\n99\nfig\n'
            'true\n1\n1 6 5 \n0\n')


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


class ArrayPred114(unittest.TestCase):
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
            ("fn main() {\n    val xs: [i64; 2] = [1, 2]\n"
             "    println(xs.any(|x| x))\n}\n",
             "E_TYPE", "closure returns bool, got i64"),
            ("fn main() {\n    val xs: [i64; 2] = [1, 2]\n"
             "    println(xs.any())\n}\n",
             "E_ARITY", "takes 1 argument(s), got 0"),
            ("fn main() {\n    val xs: [i64; 2] = [1, 2]\n"
             "    xs.forEach(|x| x + 1)\n}\n",
             "E_TYPE", "forEach closure must return void"),
            ("struct N { score: i64 }\n"
             "fn main() {\n"
             "    val xs: [N; 1] = [N { score: 1 }]\n"
             "    println(xs.find(|n| n.score > 0))\n}\n",
             "E_TYPE", "needs a copy or str element type"),
            ("fn main() {\n    val xs: [i64; 2] = [1, 2]\n"
             "    println(xs.count(|x, y| true))\n}\n",
             "E_TYPE", "cannot infer"),
            ("fn main() {\n    val xs: [i64; 2] = [1, 2]\n"
             "    println(xs.frobnicate())\n}\n",
             "E_NAME", "any/all/forEach"),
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
