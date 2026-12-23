#!/usr/bin/env python3
"""Slice 56: Map foreach `for k, v in m` on both backends.

Before: E_TYPE ("cannot iterate Map<...>"), so entry
iteration needed m.forEach(|k, v| { ... }) (no break/
continue/return) or m.keys() + m.get(k) (clones keys,
re-hashes). Now the loop scans hash slots in the same
order as keys()/forEach, k and v are read-only views in
#strict (owned k/v cannot move out), the map is loaned
for the loop (body cannot mutate it), a fresh temporary
map is owned and dropped at loop end, and break/continue/
labels/defer/return work. One name is a pointed E_TYPE.
Generic Map<K, V> foreach monomorphizes (key_type joins
the clone-substitution annotation lists).
"""
import os, shutil, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

BODY = """struct Bag { m: Map<str, i64> }
fn mk() -> Map<str, Vec<i64>> {
    var m: Map<str, Vec<i64>> = Map.new()
    m["x" + ""] = [1, 2]
    m["y" + ""] = [3]
    return m
}
fn count<K, V>(m: &Map<K, V>) -> i64 {
    var n = 0
    for _k, _v in m { n += 1 }
    return n
}
fn early(m: &Map<str, i64>) -> i64 {
    for k, v in m {
        defer println("d{k}")
        if v == 2 { return v }
    }
    return -1
}
fn main() {
    var m: Map<str, i64> = Map.new()
    m["a"] = 1
    m["b"] = 2
    m["c"] = 3
    var total = 0
    for k, v in m { println("{k}={v}"); total += v }
    println(total)
    val base = allocLive()
    var n = 0
    for k, v in mk() { n += len(v); println(k) }
    println(n)
    println(allocLive() == base)
    var big: Map<i64, str> = Map.new()
    for i in 0..50 { big[i] = "v{i}" }
    big.remove(7)
    big.remove(8)
    var seen = 0
    var chars = 0
    outer: for k, v in big {
        if k == 3 { continue outer }
        if seen > 100 { break outer }
        seen += 1
        chars += len(v)
    }
    println(seen)
    println(chars)
    for k, v in big { if k == 0 { println(v); break } }
    var b = Bag { m: Map.new() }
    b.m["a"] = 1
    b.m["b"] = 2
    println(count(&b.m))
    println(early(&b.m))
    for k, v in &b.m { println("{k}{v}") }
    val e: Map<str, i64> = Map.new()
    for k, v in e { println("never {k}{v}") }
    println("done")
}
"""
EXPECTED = ("c=3\nb=2\na=1\n6\nx\ny\n3\ntrue\n47\n134\nv0\n"
            "2\ndb\n2\nb2\na1\ndone\n")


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


class MapForeach56(unittest.TestCase):
    def test_foreach_strict(self):
        for target in (None, "llvm"):
            with self.subTest(target=target or "c99"):
                r = build_and_run("#strict\n" + BODY, target)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                self.assertEqual(r.stdout, EXPECTED)

    def test_foreach_nonstrict(self):
        for target in (None, "llvm"):
            with self.subTest(target=target or "c99"):
                r = build_and_run("#nonstrict\n" + BODY, target)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                # allocLive counts uncollected garbage in
                # #nonstrict; everything else is identical.
                self.assertEqual(
                    r.stdout.replace("false\n47\n", "true\n47\n"),
                    EXPECTED)

    def test_nonstrict_growth_during_scan(self):
        # cap/entries re-read per slot: growing the map
        # mid-scan cannot dangle, both backends agree.
        src = ("#nonstrict\nfn main() {\n"
               "    var m: Map<i64, i64> = Map.new()\n"
               "    for i in 0..5 { m[i] = i }\n"
               "    var seen = 0\n"
               "    for _k, _v in m {\n"
               "        seen += 1\n"
               "        if seen == 1 {\n"
               "            for i in 100..200 { m[i] = i }\n"
               "        }\n"
               "        if seen > 500 { break }\n"
               "    }\n"
               "    println(seen > 5)\n"
               "    println(len(m))\n}\n")
        for target in (None, "llvm"):
            with self.subTest(target=target or "c99"):
                r = build_and_run(src, target)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                self.assertEqual(r.stdout, "true\n105\n")

    def test_one_name_pointed(self):
        src = ("#strict\nfn main() {\n"
               "    var m: Map<str, i64> = Map.new()\n"
               "    for k in m { println(k) }\n}\n")
        r = check(src)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("E_TYPE", r.stderr)
        self.assertIn("for k, v in m", r.stderr)
        self.assertIn("m.keys()", r.stderr)

    def test_body_cannot_mutate_or_move(self):
        cases = [
            ("var m: Map<str, i64> = Map.new()\n"
             "    for k, v in m { m[\"x\"] = 1 }", "E_BORROW"),
            ("var m: Map<str, Vec<i64>> = Map.new()\n"
             "    m[\"a\"] = [1]\n"
             "    for k, v in m { val w = v; println(len(w)) }",
             "E_MOVE"),
            ("var m: Map<str, i64> = Map.new()\n"
             "    m[\"a\"] = 1\n"
             "    for k, v in m { val w = k; println(w) }",
             "E_MOVE"),
            ("var m: Map<str, i64> = Map.new()\n"
             "    for k, k in m { println(k) }", "E_REDECLARE"),
        ]
        for body, code in cases:
            with self.subTest(code=code, body=body[:40]):
                r = check("#strict\nfn main() {\n    "
                          + body + "\n}\n")
                self.assertNotEqual(r.returncode, 0)
                self.assertIn(code, r.stderr)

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
