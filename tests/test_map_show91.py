#!/usr/bin/env python3
"""Slice 91: sorted-key Map rendering.

Slice 88 left Map a pointed error (hash-slot order is not a
rendering). Now println/print/strOf/interpolation render a
Map sorted by key in the map-literal spelling:
["ana": 7, "kaity": 15], [:] when empty. Key order is
natural for i64/bool/str, impl Ord cmp when the key has one,
else by rendered key text (entry index breaks ties), so C99
and LLVM print byte-identical output regardless of hash
slots or insertion order. Keys render once; a Display impl
on key/value wins, including generic impls nested inside
the Map (LLVM mono scan learned show_type -- Vec<Wrap<i64>>
had the same hole since slice 88). Unrenderable key/value
stays a pointed error naming the part. Rendered strings are
owned and dropped: allocLive() returns to 0 in #strict.
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = """struct P { x: i64 }
impl Hash for P { fn hash(self) -> i64 { return self.x } }
impl Eq for P { fn eq(self, other: &P) -> bool { return self.x == other.x } }
impl Ord for P { fn cmp(self, other: &P) -> i64 { return self.x - other.x } }
struct Money { cents: i64 }
impl Display for Money {
    fn display(self) -> str { return "$" + strOf(self.cents) }
}
struct Wrap<A> { v: A }
impl Display for Wrap<A> {
    fn display(self) -> str { return "W(" + strOf(self.v) + ")" }
}
struct Board { scores: Map<str, Vec<i64>> }
enum E { M(Map<str, i64>), N }
fn run() {
    var scores = [:]
    scores["lily"] = 3
    scores["kaity"] = 15
    scores["ana"] = 7
    println(scores)
    println("scores={scores}")
    val empty: Map<str, i64> = Map.new()
    println(empty)
    val nums: Map<i64, str> = [10: "ten", 2: "two", 1: "one"]
    println(nums)
    val flags: Map<bool, i64> = [true: 1, false: 0]
    println(flags)
    var byP: Map<P, Money> = Map.new()
    byP.set(P { x: 10 }, Money { cents: 50 })
    byP.set(P { x: 2 }, Money { cents: 5 })
    println(byP)
    var wrapped: Map<str, Wrap<i64>> = Map.new()
    wrapped.set("b", Wrap { v: 2 })
    wrapped.set("a", Wrap { v: 1 })
    println(wrapped)
    val xs: Vec<Wrap<i64>> = [Wrap { v: 9 }]
    println(xs)
    val board = Board { scores: ["kaity": [1, 2], "ana": [3]] }
    println(board)
    println(E.M(["z": 26, "a": 1]))
    val o: Option<Map<str, i64>> = Some(["k": 9])
    println(o)
    val nested: Map<str, Map<str, i64>> =
        ["outer": ["b": 2, "a": 1]]
    println(nested)
    scores.remove("ana")
    println(scores)
    var i = 0
    while i < 100 {
        println(scores)
        i = i + 1
    }
}
fn main() {
    run()
    println(allocLive())
}
"""
EXPECTED_HEAD = (
    '["ana": 7, "kaity": 15, "lily": 3]\n'
    'scores=["ana": 7, "kaity": 15, "lily": 3]\n'
    "[:]\n"
    '[1: "one", 2: "two", 10: "ten"]\n'
    "[false: 0, true: 1]\n"
    "[P { x: 2 }: $5, P { x: 10 }: $50]\n"
    '["a": W(1), "b": W(2)]\n'
    "[W(9)]\n"
    'Board { scores: ["ana": [3], "kaity": [1, 2]] }\n'
    'M(["a": 1, "z": 26])\n'
    'Some(["k": 9])\n'
    '["outer": ["a": 1, "b": 2]]\n'
    '["kaity": 15, "lily": 3]\n')
EXPECTED_TAIL = '["kaity": 15, "lily": 3]\n0\n'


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


class MapShow91(unittest.TestCase):
    def test_render_both_backends(self):
        cases = [(None, None), ("llvm", None)]
        if shutil.which("gcc"):
            cases.append((None, "gcc"))
        if shutil.which("clang"):
            cases.append((None, "clang"))
        for target, cc in cases:
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(PROG, td, target, cc=cc)
                self.assertEqual(r.returncode, 0,
                                 (target, cc, r.stderr))
                self.assertTrue(
                    r.stdout.startswith(EXPECTED_HEAD),
                    (target, cc, r.stdout[:500]))
                self.assertTrue(
                    r.stdout.endswith(EXPECTED_TAIL),
                    (target, cc, r.stdout[-100:]))
                self.assertNotIn("warning", r.stderr)

    def test_render_nonstrict(self):
        for target in (None, "llvm"):
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(PROG, td, target,
                                  mode="#nonstrict")
                self.assertEqual(r.returncode, 0,
                                 (target, r.stderr))
                self.assertTrue(
                    r.stdout.startswith(EXPECTED_HEAD),
                    (target, r.stdout[:500]))

    def test_unrenderable_value_pointed(self):
        src = ("fn main() {\n"
               "    val m: Map<str, fn(i64) -> i64> = Map.new()\n"
               "    println(m)\n}\n")
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "prog.kat")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("#strict\n" + src)
            r = subprocess.run(KATC + ["check", path],
                               capture_output=True, text=True,
                               timeout=60, cwd=td)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("value fn(i64)->i64 has no native "
                          "rendering", r.stderr)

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
                capture_output=True, text=True, timeout=120,
                cwd=td)
            self.assertEqual(r.returncode, 0,
                             r.stdout + r.stderr)
            exe = os.path.join(td, "prog_asan")
            r = subprocess.run(
                [gcc, "-std=c99", "-Wall", "-Wextra", "-Werror",
                 "-fsanitize=address,undefined", "-g",
                 c_path, "-o", exe, "-lm", "-lpthread", "-ldl"],
                capture_output=True, text=True, timeout=180,
                cwd=td)
            self.assertEqual(r.returncode, 0,
                             r.stdout + r.stderr)
            r = subprocess.run([exe], capture_output=True,
                               text=True, timeout=30, cwd=td,
                               stdin=subprocess.DEVNULL)
            self.assertEqual(r.returncode, 0,
                             r.stdout + r.stderr)
            self.assertTrue(r.stdout.startswith(EXPECTED_HEAD))
            self.assertTrue(r.stdout.endswith(EXPECTED_TAIL))


if __name__ == "__main__":
    unittest.main()
