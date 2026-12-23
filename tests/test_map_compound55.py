#!/usr/bin/env python3
"""Slice 55: Map index compound assignment m[k] op= v.

Before: rejected E_ASSIGN ("cannot write through a Map
index"), so the counter idiom needed
counts[w] = counts.getOr(w, 0) + 1 -- which itself fails in
#strict when w is borrowed from the iterated Vec, because
index-assign moves the key in. Now: receiver, key, and RHS
evaluate exactly once in that order; the key is only
borrowed; a present value updates in place; a missing key
inserts clone(key) starting from the zero value (0 / 0.0 /
""), so counts[w] += 1 just works. Non-cloneable key types
are a pointed E_TYPE. Also fixed en route: LLVM leaked a
fresh RHS string of str += on any place (s += "y" + ""),
one alloc per iteration; C already dropped it.
"""
import os, shutil, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

BODY = """fn side(i: i64) -> i64 { println("side {i}"); return i }
fn key() -> str { println("key"); return "k" + "" }
struct P { x: i64 }
impl Hash for P { fn hash(self) -> i64 { return self.x } }
impl Eq for P {
    fn eq(self, other: &P) -> bool { return self.x == other.x }
}
fn addTo<K>(m: &mut Map<K, i64>, k: K) { m[k] += 1 }
fn main() {
    var counts: Map<str, i64> = Map.new()
    val words: Vec<str> = ["a" + "", "b" + "", "a" + "", "a" + ""]
    for w in words { counts[w] += 1 }
    println(counts["a"])
    println(counts["b"])
    counts["a"]++
    counts["b"]--
    println(counts["a"])
    println(counts["b"])
    counts[key()] += side(5)
    counts[key()] += side(2)
    println(counts["k"])
    var s: Map<str, str> = Map.new()
    s["x"] += "hi" + ""
    s["x"] += "!"
    val suffix = "?" + ""
    s["x"] += suffix
    println(s["x"])
    println(suffix)
    var f: Map<i64, f64> = Map.new()
    f[1] += 2
    f[1] *= 1.5
    f[2] -= 0.5
    println(f[1])
    println(f[2])
    var bits: Map<str, i64> = Map.new()
    bits["b"] |= 6
    bits["b"] &= 3
    bits["b"] <<= 4
    bits["b"] %= 7
    println(bits["b"])
    var pm: Map<P, i64> = Map.new()
    val p = P { x: 7 }
    pm[p] += 3
    pm[p] += 4
    println(pm[p])
    println(p.x)
    addTo(&mut counts, "z" + "")
    addTo(&mut counts, "z" + "")
    println(counts["z"])
    val base = allocLive()
    for i in 0..200 { counts["a" + ""] += 1 }
    println(counts["a"])
    var t = "" + ""
    for i in 0..100 { t += "y" + "" }
    println(len(t))
    println(allocLive() == base + 1)
    println("done")
}
"""
EXPECTED = ("3\n1\n4\n0\nkey\nside 5\nkey\nside 2\n7\n"
            "hi!?\n?\n3.0\n-0.5\n4\n7\n7\n2\n204\n100\n"
            "true\ndone\n")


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


class MapCompound55(unittest.TestCase):
    def test_compound_strict(self):
        for target in (None, "llvm"):
            with self.subTest(target=target or "c99"):
                r = build_and_run("#strict\n" + BODY, target)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                self.assertEqual(r.stdout, EXPECTED)

    def test_compound_nonstrict(self):
        for target in (None, "llvm"):
            with self.subTest(target=target or "c99"):
                r = build_and_run("#nonstrict\n" + BODY, target)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                # allocLive counts uncollected garbage in
                # #nonstrict; everything else is identical.
                self.assertEqual(
                    r.stdout.replace("false\ndone\n",
                                     "true\ndone\n"), EXPECTED)

    def test_noncloneable_key_pointed(self):
        src = ("#strict\n"
               "struct P { name: str, n: i64 }\n"
               "impl Hash for P {\n"
               "    fn hash(self) -> i64 { return self.n }\n}\n"
               "impl Eq for P {\n"
               "    fn eq(self, other: &P) -> bool {\n"
               "        return self.n == other.n\n    }\n}\n"
               "fn main() {\n"
               "    var m: Map<P, i64> = Map.new()\n"
               "    val p = P { name: \"x\" + \"\", n: 7 }\n"
               "    m[p] += 3\n}\n")
        r = check(src)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("E_TYPE", r.stderr)
        self.assertIn("cloneable key type", r.stderr)
        self.assertIn("impl Clone for P", r.stderr)

    def test_val_map_rejected(self):
        src = ("#strict\nfn main() {\n"
               "    val m: Map<str, i64> = Map.new()\n"
               "    m[\"a\"] += 1\n}\n")
        r = check(src)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("val (immutable)", r.stderr)

    def test_div_zero_missing_panics(self):
        src = ("#MODE\nfn main() {\n"
               "    var m: Map<str, i64> = Map.new()\n"
               "    m[\"a\"] /= 0\n"
               "    println(\"after\")\n}\n")
        for mode in ("strict", "nonstrict"):
            for target in (None, "llvm"):
                with self.subTest(mode=mode,
                                  target=target or "c99"):
                    r = build_and_run(
                        src.replace("#MODE", "#" + mode), target)
                    self.assertEqual(r.returncode, 101,
                                     r.stdout + r.stderr)
                    self.assertIn("division by zero",
                                  r.stdout + r.stderr)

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
