#!/usr/bin/env python3
"""Slice 99: borrowed probe arguments accept &T reborrows.

Map has/get/getOr/remove, Vec contains/indexOf/lastIndexOf/
countOf/binarySearch, Vec.join's separator and fill/resize's
value only borrow their argument (a fresh owned one drops after
the statement, a bound one is untouched), yet a &str parameter
could not be passed on: `fn f(m: &Map<str, i64>, k: &str)
{ m.has(k) }` was E_TYPE "expected str, got &str", forcing
k.clone() at every such call site (packages/http httpParam,
examples/proof Registry). Index m[k] already accepted &str.
Probe positions now accept &T / &mut T; owning positions
(set/push/insert) still reject &T pointedly. C codegen needed
probe_value(): gen_value only derefs copy-scalar/enum/str
borrows, so &Point and a &Point parameter leaked a raw C
pointer into the collection helper (E_ICE_CODEGEN); LLVM
already read through.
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
enum Shape { Dot, Box(i64) }
fn mapProbe(m: &Map<str, i64>, k: &str, d: &i64) {
    println(m.has(k))
    println(m.getOr(k, d))
    if m.has(k) { println(m.get(k)) }
}
fn strDefault(m: &Map<i64, str>, k: &i64, fb: &str) -> str {
    return m.getOr(k, fb).clone()
}
fn vecProbe(xs: &Vec<str>, k: &str, sep: &str) {
    println(xs.contains(k))
    println(xs.indexOf(k))
    println(xs.lastIndexOf(k))
    println(xs.countOf(k))
    println(xs.join(sep))
}
fn hasPoint(pts: &Vec<Point>, p: &Point) -> bool {
    return pts.contains(p)
}
fn hasShape(xs: &Vec<Shape>, s: &Shape) -> bool {
    return xs.contains(s)
}
fn run() {
    var m: Map<str, i64> = [:]
    m["a"] = 7
    val d = 9
    mapProbe(&m, "a", &d)
    mapProbe(&m, "zz", &d)
    val key = "a"
    println(m.has(&key))
    println(key)
    println(m.remove(&key))
    println(m.has(&key))
    var im: Map<i64, str> = [:]
    im[5] = "five"
    val five = 5
    val fb = "none"
    println(strDefault(&im, &five, &fb))
    val six = 6
    println(strDefault(&im, &six, &fb))
    val xs: Vec<str> = ["a", "b", "a"]
    vecProbe(&xs, "a", "-")
    println(xs.join(&fb))
    println(xs.join("x" + "y"))
    var ys: Vec<str> = ["x", "y"]
    val f = "q"
    ys.fill(&f)
    println(ys.join(","))
    ys.resize(3, &f)
    println(ys.join("."))
    val zs: Vec<i64> = [1, 3, 5]
    val t = 3
    println(zs.binarySearch(&t) else -1)
    val pts: Vec<Point> = [Point { x: 1, y: 2 }]
    val p = Point { x: 1, y: 2 }
    println(hasPoint(&pts, &p))
    println(pts.contains(&p))
    val shapes: Vec<Shape> = [Shape.Dot, Shape.Box(3)]
    val s = Shape.Box(3)
    println(hasShape(&shapes, &s))
    println(shapes.contains(&s))
    println(m.has("a" + "b"))
}
fn main() {
    run()
    println(allocLive())
}
'''
EXPECTED = ("true\n7\n7\nfalse\n9\ntrue\na\ntrue\nfalse\n"
            "five\nnone\ntrue\n0\n2\n2\na-b-a\nanonebnonea\n"
            "axybxya\n" +
            "q,q\nq.q.q\n1\ntrue\ntrue\ntrue\ntrue\nfalse\n0\n")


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


class ProbeBorrow99(unittest.TestCase):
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

    def test_owning_positions_still_reject(self):
        bad = [
            ("fn main() { var m: Map<str, i64> = [:]\n"
             "    val k = \"a\"\n    m.set(&k, 1) }\n",
             "E_TYPE", "Map.set argument 1 is str, got &str"),
            ("fn main() { var xs: Vec<str> = []\n"
             "    val k = \"a\"\n    xs.push(&k) }\n",
             "E_TYPE", "Vec.push argument 1 is str, got &str"),
            ("fn main() { var m: Map<str, i64> = [:]\n"
             "    val n = 3\n    println(m.has(&n)) }\n",
             "E_TYPE", "Map.has argument 1 is str, got &i64"),
            ("fn mk() -> str { return \"a\" }\n"
             "fn main() { var m: Map<str, i64> = [:]\n"
             "    println(m.has(&mk())) }\n",
             "E_BORROW", "can only borrow a place"),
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
