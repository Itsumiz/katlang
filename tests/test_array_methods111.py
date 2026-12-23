#!/usr/bin/env python3
"""Slice 111: [T; N] read/search methods.

Fixed arrays had only len()/clone(); xs.contains(v) was a
pointed E_NAME while Vec had the whole read/search family.
Now isEmpty/first/last/get(i)/contains/indexOf/lastIndexOf/
countOf/count(v)/find/rfind/position/rposition work on
[T; N] with Vec semantics exactly: ==/Eq matching (NaN never
matches), probe borrowed (fresh drops at statement end, &T
accepted, receiver-then-probe evaluation order), first/last/
get copy for copy elements and &T view otherwise (borrow
escape is E_BORROW), get OOB panics located like indexing.
C99 scans .data[N] inline, LLVM scans array storage; no
allocation either way. Predicate forms stay Vec-only with a
pointed error. [T; 0] cannot be declared (E_LITERAL), so
isEmpty() is always false and first/last cannot hit empty.
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = r'''struct Point { x: i64, y: i64 }
impl Eq for Point {
    fn eq(self, other: &Point) -> bool {
        return self.x == other.x && self.y == other.y
    }
}
struct Named { name: str, score: i64 }
fn tap(n: i64) -> i64 {
    println(n)
    return n
}
fn mkArr() -> [str; 3] {
    println(99)
    return ["ana", "kaity", "ana"]
}
fn mkNamed() -> [Named; 2] {
    return [Named { name: "a" + "na", score: 7 }, Named { name: "lily", score: 9 }]
}
fn head(xs: &[i64; 4]) -> i64 {
    return xs.first() + xs.last()
}
fn run() {
    val xs: [i64; 5] = [10, 20, 30, 20, 40]
    println(xs.isEmpty())
    println(xs.first())
    println(xs.last())
    println(xs.get(2))
    println(xs.contains(20))
    println(xs.contains(99))
    println(xs.indexOf(20))
    println(xs.lastIndexOf(20))
    println(xs.indexOf(99))
    println(xs.countOf(20))
    println(xs.count(20))
    println(xs.find(30))
    println(xs.find(99))
    println(xs.rfind(20))
    println(xs.position(30))
    println(xs.rposition(20))
    println(xs.position(99))
    val words: [str; 3] = ["ana", "kaity", "ana"]
    println(words.first())
    println(words.last())
    println(words.get(1))
    println(words.contains("ka" + "ity"))
    println(words.countOf("ana"))
    println(words.find("ana"))
    println(words.rfind("ana"))
    val probe = "ana"
    println(words.contains(&probe))
    val pts: [Point; 3] = [Point { x: 1, y: 2 }, Point { x: 3, y: 4 }, Point { x: 1, y: 2 }]
    println(pts.contains(Point { x: 3, y: 4 }))
    println(pts.countOf(Point { x: 1, y: 2 }))
    println(pts.indexOf(Point { x: 9, y: 9 }))
    println(pts.first().x)
    println(pts.get(1).y)
    val named: [Named; 2] = [Named { name: "ana", score: 7 }, Named { name: "lily", score: 9 }]
    println(named.first().name)
    println(named.last().score)
    println(named.get(0).name)
    println(mkArr().contains("kaity"))
    println(mkArr().countOf("ana"))
    println(mkNamed().first().name)
    println(mkNamed().last().score)
    val four: [i64; 4] = [1, 2, 3, 4]
    println(head(&four))
    println(xs.get(tap(1)))
    println(xs.contains(tap(30)))
    val fs: [f64; 3] = [1.5, 0.0 / 0.0, 1.5]
    println(fs.countOf(1.5))
    println(fs.contains(0.0 / 0.0))
    println(fs.first())
    val bs: [bool; 3] = [true, false, true]
    println(bs.count(true))
    println(bs.position(false))
    var mutarr: [i64; 3] = [5, 6, 5]
    mutarr[0] = 6
    println(mutarr.countOf(6))
    println(mutarr)
}
fn main() {
    run()
    println(allocLive())
}
'''
EXPECTED = 'false\n10\n40\n30\ntrue\nfalse\n1\n3\n-1\n2\n2\nSome(30)\nNone\nSome(20)\nSome(2)\nSome(3)\nNone\nana\nana\nkaity\ntrue\n2\nSome("ana")\nSome("ana")\ntrue\ntrue\n2\n-1\n1\n4\nana\n9\nana\n99\ntrue\n99\n2\nana\n9\n5\n1\n20\n30\ntrue\n2\nfalse\n1.5\n2\nSome(1)\n2\n[6, 6, 5]\n0\n'

ORDER = r'''fn tap(n: i64) -> i64 {
    println(n)
    return n
}
fn mk() -> [str; 2] {
    println(1)
    return ["a", "b"]
}
fn probe() -> str {
    println(2)
    return "b"
}
fn main() {
    println(mk().contains(probe()))
    println(mk().get(tap(1)))
    println(allocLive())
}
'''
ORDER_EXPECTED = "1\n2\ntrue\n1\n1\nb\n0\n"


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


class ArrayMethods111(unittest.TestCase):
    def test_c_clang_gcc_llvm_agree(self):
        for target, cc in cases():
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(PROG, td, target=target, cc=cc)
                self.assertEqual(r.returncode, 0,
                                 (target, cc, r.stdout, r.stderr))
                self.assertEqual(r.stdout, EXPECTED, (target, cc))

    def test_eval_order_receiver_then_probe(self):
        # Fresh probe must not hoist above the receiver (C99
        # probe_value default did; array path spills in place).
        for target, cc in cases():
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(ORDER, td, target=target, cc=cc)
                self.assertEqual(r.returncode, 0,
                                 (target, cc, r.stdout, r.stderr))
                self.assertEqual(r.stdout, ORDER_EXPECTED,
                                 (target, cc))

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

    def test_get_oob_panic_located(self):
        src = ("fn main() {\n"
               "    val xs: [i64; 3] = [1, 2, 3]\n"
               "    println(xs.get(5))\n}\n")
        for target, cc in cases():
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(src, td, target=target, cc=cc)
                self.assertEqual(r.returncode, 101,
                                 (target, cc, r.stdout, r.stderr))
                self.assertIn(
                    "index 5 out of bounds for array of length 3",
                    r.stderr, (target, cc))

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
             "    println(xs.frobnicate())\n}\n",
             "E_NAME", "fixed array methods:"),
            ("fn main() {\n    val xs: [i64; 2] = [1, 2]\n"
             "    println(xs.contain(1))\n}\n",
             "E_NAME", "did you mean 'contains'?"),
            ("fn main() {\n    val xs: [i64; 2] = [1, 2]\n"
             "    println(xs.contains())\n}\n",
             "E_ARITY", "takes 1 argument(s), got 0"),
            ("fn main() {\n    val xs: [i64; 2] = [1, 2]\n"
             "    println(xs.contains(\"x\"))\n}\n",
             "E_TYPE", "argument 1 is i64, got str"),
            ("fn main() {\n    val xs: [i64; 2] = [1, 2]\n"
             "    println(xs.contains(|x| x > 1))\n}\n",
             "E_TYPE", "not a predicate"),
            ("fn main() {\n    val xs: [i64; 2] = [1, 2]\n"
             "    println(xs.get(\"x\"))\n}\n",
             "E_TYPE", "get argument 1 is i64, got str"),
            ("struct N { name: str }\n"
             "fn main() {\n    val xs: [N; 1] = [N { name: \"a\" }]\n"
             "    println(xs.find(N { name: \"a\" }))\n}\n",
             "E_TYPE", "a.position(value)"),
            ("struct N { name: str }\n"
             "fn main() {\n    var xs: [N; 1] = [N { name: \"a\" }]\n"
             "    val p = xs.first()\n"
             "    xs[0] = N { name: \"b\" }\n"
             "    println(p.name)\n}\n",
             "E_BORROW", "while it is borrowed"),
            ("fn main() {\n    val xs: [i64; 2] = [1, 2]\n"
             "    println(xs?.first())\n}\n",
             "E_TYPE", "?. needs an Option<T>"),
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


if __name__ == "__main__":
    unittest.main()
