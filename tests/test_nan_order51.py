#!/usr/bin/env python3
"""Slice 51: f64 ordering is total -- NaN sorts last.

Before: the f64 comparator was (x>y)-(x<y), so NaN compared
"equal to everything". C99's shell sort and LLVM's libc qsort
then placed NaN differently ([3,NaN,1,2] sorted to
[1,NaN,2,3] vs [1,2,3,NaN]), neither result was actually
sorted, isSorted() said true for [1,NaN,2], and sortBy with
NaN keys left the Vec unsorted around the NaN (differently
per backend). Now derived ordering (Vec.sort/isSorted/
binarySearch, sortBy f64 keys, enum/Option payload order)
uses a total order: NaN greatest (after +inf), NaN keys
equal each other (sortBy stays stable), -0.0 == 0.0. Direct
< on f64 and == stay IEEE (NaN comparisons false), and
min/max/minBy/maxBy keep first-wins/NaN-never-replaces.
Byte-identical on C99/LLVM x #strict/#nonstrict; NaN is
asserted via x != x, never its printed spelling.
"""
import os, shutil, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

BODY = """enum E { A(f64), B }
fn show(xs: &Vec<f64>) {
    for i in 0..xs.len() {
        val v = xs.get(i)
        if v != v { print("N ") } else { print("{v} ") }
    }
    println("")
}
fn main() {
    var a: Vec<f64> = [3.0, 0.0 / 0.0, 1.0, 2.0]
    a.sort()
    show(&a)
    println(a.isSorted())
    var b: Vec<f64> = [0.0 / 0.0, 3.0, 1.0]
    b.sort()
    show(&b)
    var d: Vec<f64> = [5.0, 4.0, 3.0, 2.0, 1.0, 0.0 / 0.0,
                       0.0, -1.0, 1.0 / 0.0, -1.0 / 0.0]
    d.sort()
    show(&d)
    var e: Vec<f64> = [1.0, 0.0 / 0.0, 2.0]
    println(e.isSorted())
    var f: Vec<f64> = [1.0, 2.0, 0.0 / 0.0]
    println(f.isSorted())
    println(f.binarySearch(2.0).unwrapOr(-9))
    println(f.binarySearch(0.0 / 0.0).isNone())
    println(f.binarySearch(9.0).isNone())
    var g: Vec<f64> = [3.0, 0.0 / 0.0, 1.0, 2.0]
    g.sortBy(|x| x)
    show(&g)
    var h: Vec<i64> = [3, 1, 2]
    h.sortBy(|x| if x == 1 { 0.0 / 0.0 } else { toF64(x) })
    println(h.get(0))
    println(h.get(1))
    println(h.get(2))
    var s: Vec<i64> = [30, 10, 20]
    s.sortBy(|x| toF64(x) / 0.0)
    println(s.get(0))
    println(s.get(1))
    println(s.get(2))
    val x: Option<f64> = Some(0.0 / 0.0)
    val y: Option<f64> = Some(1.0)
    println(x > y)
    println(x < y)
    println(x <= x)
    val n: Option<f64> = None
    println(x < n)
    println(E.A(0.0 / 0.0) > E.A(1.0))
    println(E.A(1.0) < E.A(0.0 / 0.0))
    println(0.0 / 0.0 > 1.0)
    println(0.0 / 0.0 == 0.0 / 0.0)
    var big: Vec<f64> = Vec.new()
    for i in 0..200 {
        if i % 17 == 0 { big.push(0.0 / 0.0) }
        else if i % 23 == 0 { big.push(1.0 / 0.0) }
        else if i % 29 == 0 { big.push(-1.0 / 0.0) }
        else { big.push(toF64((i * 37) % 101) - 50.0) }
    }
    big.sort()
    println(big.isSorted())
    println(big.get(0))
    println(big.get(199) != big.get(199))
    var nans = 0
    for i in 0..big.len() {
        if big.get(i) != big.get(i) { nans += 1 }
    }
    println(nans)
    println("done")
}
"""
EXPECTED = ("1.0 2.0 3.0 N \n"
            "true\n"
            "1.0 3.0 N \n"
            "-inf -1.0 0.0 1.0 2.0 3.0 4.0 5.0 inf N \n"
            "false\n"
            "true\n"
            "1\n"
            "true\n"
            "true\n"
            "1.0 2.0 3.0 N \n"
            "2\n3\n1\n"
            "30\n10\n20\n"
            "true\nfalse\ntrue\ntrue\ntrue\ntrue\n"
            "false\nfalse\n"
            "true\n-inf\ntrue\n12\n"
            "done\n")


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


class NanOrder51(unittest.TestCase):
    def test_nan_order_matches(self):
        for mode in ("#strict", "#nonstrict"):
            for target in (None, "llvm"):
                with self.subTest(mode=mode,
                                  target=target or "c99"):
                    r = build_and_run(mode + "\n" + BODY,
                                      target)
                    self.assertEqual(r.returncode, 0,
                                     r.stdout + r.stderr)
                    self.assertEqual(r.stdout, EXPECTED)

    def test_wasm_vec_builds_and_sorts(self):
        # Slice 51 also: the WASM runtime shim lacked
        # memmove, so any Vec program (insert/remove/
        # extend emit it) was E_ICE_CODEGEN on --target
        # wasm. Build must succeed; run under node when
        # available.
        src = ("#strict\nfn main() {\n"
               "    var xs: Vec<f64> = [3.0, 0.0 / 0.0, 1.0]\n"
               "    xs.sort()\n"
               "    xs.insert(1, 2.0)\n"
               "    xs.remove(0)\n"
               "    println(xs.get(0))\n"
               "    println(xs.isSorted())\n}\n")
        with tempfile.TemporaryDirectory() as td:
            kat = os.path.join(td, "prog.kat")
            with open(kat, "w", encoding="utf-8") as fh:
                fh.write(src)
            wasm = os.path.join(td, "prog.wasm")
            r = subprocess.run(
                KATC + ["build", kat, "--target", "wasm",
                        "-o", wasm],
                capture_output=True, text=True, timeout=120)
            if r.returncode != 0 and "E_TOOLCHAIN" in r.stderr:
                self.skipTest("no wasm clang on this box")
            self.assertEqual(r.returncode, 0, r.stderr)
            node = shutil.which("node")
            if not node:
                return
            runner = os.path.join(td, "run.js")
            with open(runner, "w", encoding="utf-8") as fh:
                fh.write(
                    "const fs=require('fs');\n"
                    "(async()=>{let mem;\n"
                    "const {instance}=await "
                    "WebAssembly.instantiate("
                    "fs.readFileSync(process.argv[2]),"
                    "{env:{kat_write:(p,l)=>{"
                    "process.stdout.write(new TextDecoder()"
                    ".decode(new Uint8Array(mem.buffer,p,l)))"
                    "}}});\n"
                    "mem=instance.exports.memory;\n"
                    "instance.exports.main();})();\n")
            r = subprocess.run([node, runner, wasm],
                               capture_output=True, text=True,
                               timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout, "2.0\ntrue\n")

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
                               text=True, timeout=120, env=env)
            self.assertEqual(r.returncode, 0,
                             r.stdout + r.stderr)
            self.assertEqual(r.stdout, EXPECTED)


if __name__ == "__main__":
    unittest.main()
