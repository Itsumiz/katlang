#!/usr/bin/env python3
"""Slice 85: bare `var xs = []` / `var scores = [:]` infer from
later uses in the same block.

Kaity's clean target needs no annotation ceremony: xs.push(1)
fixes Vec<i64>, scores["kaity"] = 3 fixes Map<str, i64>. The
first element-fixing use (push/insert/set/fill/resize/extend/
contains..., map set/getOr/index-store, whole assignment)
determines the type; the real check of every use then enforces
it, so a conflicting later push is the usual pointed mismatch.
No fixing use keeps the pointed E_GENERIC (hint now names the
push/store form). Pushes inside closures do not count, and a
nested redeclaration shadows. Both backends, both modes.
"""
import os, shutil, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

BODY = """fn main() {
    var xs = []
    xs.push(1)
    val y = 2
    xs.push(y)
    if xs.len() > 0 { xs.push(3) }
    for i in 4..6 { xs.push(i) }
    println(xs.len())
    println(xs.get(4))
    var scores = [:]
    scores["kaity"] = 3
    scores["kaity"] += 1
    scores.set("lily", 2)
    println(scores.get("kaity"))
    println(scores.len())
    var names = []
    val s = "hi" + ""
    names.push(s)
    names.push("yo")
    println(names.len())
    var opts = []
    opts.push(None)
    opts.push(Some(7))
    println(opts.get(1).unwrapOr(0))
    var big = []
    big.extend([10, 20])
    big.insert(0, 5)
    println(big.get(0))
    println(big.len())
    var whole = []
    whole = [5, 6, 7]
    println(whole.len())
    var shadowed = []
    { var shadowed = ["a"]; println(shadowed.len()) }
    shadowed.push(9)
    println(shadowed.get(0))
    var counts = [:]
    for w in ["a", "b", "a"] { counts[w] += 1 }
    println(counts["a"])
    println("done")
}
"""
EXPECTED = "5\n5\n4\n2\n2\n7\n5\n3\n3\n1\n9\n2\ndone\n"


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


class UseInfer85(unittest.TestCase):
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

    def test_negatives_pointed(self):
        cases = [
            ("var xs = []\n    println(xs.len())",
             "E_GENERIC", "cannot infer the element type of []"),
            ("var m = [:]\n    println(m.len())",
             "E_GENERIC", "cannot infer the key/value types"),
            ('var xs = []\n    xs.push(1)\n    xs.push("a")',
             "E_TYPE", "Vec.push argument 1 is i64, got str"),
            ('var m = [:]\n    m["a"] = 1\n    m["b"] = "x"',
             "E_TYPE", "i64"),
            ("val xs = []\n    xs.push(1)",
             "E_IMMUTABLE", "val"),
            ("var xs = []\n    val f = || xs.push(1)\n"
             "    println(xs.len())",
             "E_GENERIC", "cannot infer the element type of []"),
        ]
        for body, code, frag in cases:
            with self.subTest(body=body):
                src = "#strict\nfn main() {\n    " + body + "\n}\n"
                r = check(src)
                self.assertNotEqual(r.returncode, 0, r.stderr)
                self.assertIn(code, r.stderr)
                self.assertIn(frag, r.stderr)

    def test_move_still_checked_once(self):
        # The inference pre-check must roll back: pushing a moved
        # owned value is fine exactly once, using it after is
        # E_MOVE at the use, not at the push.
        src = ("#strict\nfn main() {\n"
               "    var names = []\n"
               "    val s = \"hi\" + \"\"\n"
               "    names.push(s)\n"
               "    println(s)\n"
               "    println(names.len())\n}\n")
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
