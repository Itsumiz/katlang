#!/usr/bin/env python3
"""Slice 84: map literals [:] and [k: v, ...].

Kaity's clean target `var scores = [:]` was E_PARSE and every
map needed Map.new() + set ceremony. Now [k: v, ...] infers
Map<K, V> from its entries (expected type guides each side,
like Vec literals), [:] takes its type from context like [],
entries insert left to right (key then value, duplicate keys
keep the last -- plain set semantics), and bare [:] / mixed
key or value types / non-Hash+Eq key types are pointed
errors. Both backends, both modes. Also fixed en route: the
unused/must-use/same-call-borrow walkers did not recurse into
tuple-held nodes, so calls and reads inside map entries (and
structlit fields) looked unused.
"""
import os, shutil, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

BODY = """fn log(x: i64) -> i64 { println(x); return x }
fn take(m: Map<str, i64>) -> i64 { return m.len() }
fn main() {
    var scores = ["kaity": 3, "lily": 1]
    scores["ww"] = 2
    println(scores.get("kaity"))
    println(scores.len())
    var empty: Map<str, i64> = [:]
    empty["a"] = 1
    println(empty.len())
    println(take([:]))
    println(take(["a": 1, "b": 2]))
    var dup = [1: "x", 1: "y"]
    println(dup.get(1))
    println(dup.len())
    var nested: Map<str, Vec<i64>> =
        ["xs": [1, 2, 3], "ys": [4]]
    println(nested.get("xs").len())
    println(["k": 9].get("k"))
    var ordered = [log(1): log(2), log(3): log(4)]
    println(ordered.get(3))
    var opts = ["a": None, "b": Some(7)]
    println(opts.get("b").unwrapOr(0))
    var counts: Map<str, i64> = [:]
    for w in ["a", "b", "a"] { counts[w] += 1 }
    println(counts["a"])
    println("done")
}
"""
EXPECTED = ("3\n3\n1\n0\n2\ny\n1\n3\n9\n1\n2\n3\n4\n4\n7\n"
            "2\ndone\n")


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


def check(src):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(src)
        return subprocess.run(KATC + ["check", path],
                              capture_output=True, text=True,
                              timeout=60)


class MapLit84(unittest.TestCase):
    def test_body_both_modes_backends(self):
        for mode in ("strict", "nonstrict"):
            for target in (None, "llvm"):
                with self.subTest(mode=mode,
                                  target=target or "c99"):
                    r = build_and_run("#" + mode + "\n" + BODY,
                                      target)
                    self.assertEqual(r.returncode, 0,
                                     r.stdout + r.stderr)
                    self.assertEqual(r.stdout, EXPECTED)
                    self.assertNotIn("W_UNUSED_FN", r.stderr)

    def test_negatives_pointed(self):
        cases = [
            ("var s = [:]", "E_GENERIC",
             "cannot infer the key/value types of [:]"),
            ("var s: Vec<i64> = [:]", "E_TYPE",
             "[:] builds an empty Map"),
            ('var s = ["a": 1, 2: 3]', "map keys must match",
             "str vs i64"),
            ('var s = ["a": 1, "b": "x"]',
             "map values must match", "i64 vs str"),
            ("val s = [1.5: 2]", "E_GENERIC",
             "Map key type must be i64, str, bool"),
            ('var s = ["a": 1, "b"]', "E_PARSE",
             "map literal entries are key: value pairs"),
            ('var s: Map<str, i64> = ["a": "x"]',
             "map values must match", "i64 vs str"),
        ]
        for decl, code, frag in cases:
            with self.subTest(decl=decl):
                src = ("#strict\nfn main() {\n    " + decl +
                       "\n    println(1)\n}\n")
                r = check(src)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn(code, r.stderr)
                self.assertIn(frag, r.stderr)

    def test_move_out_of_key_still_checked(self):
        src = ("#strict\nfn main() {\n"
               "    var name = \"kaity\" + \"\"\n"
               "    var m = [name: 1]\n"
               "    println(name)\n"
               "    println(m.len())\n}\n")
        r = check(src)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("E_MOVE", r.stderr)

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
                               text=True, timeout=60, env=env,
                               stdin=subprocess.DEVNULL)
            self.assertEqual(r.returncode, 0,
                             r.stdout + r.stderr)
            self.assertEqual(r.stdout, EXPECTED)


if __name__ == "__main__":
    unittest.main()
