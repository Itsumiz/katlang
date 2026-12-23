#!/usr/bin/env python3
"""Slice 77: binary operands and interp pieces evaluate left
to right on C99 too.

C leaves operand order unspecified and gcc evaluates right to
left, so before this slice `trace(1) + trace(2)` printed 2,1
under KAT_CC=gcc and 1,2 under clang/LLVM; same for string
interpolation pieces (nested kat_cat arguments). The C backend
now spills both operands into temps in source order whenever
either side may have an observable effect (call, panicking
div/mod/shift/index, ?/else/match); pure operands stay inline.
&&/|| already sequence in C. Flat >32-operand chains sequence
the same way. Panic order follows source order too: the left
panicking operand reports first on every backend.
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = """fn trace(n: i64) -> i64 { println(n); return n }
fn traceF(n: i64) -> f64 { println(n); return 1.5 }
fn traceS(n: i64) -> str { println(n); return "s" }
struct P { x: i64 }
fn mkP(n: i64) -> P { println(n); return P { x: n } }
fn mkVec(n: i64) -> Vec<i64> {
    println(n)
    var v = Vec<i64>.new()
    v.push(40)
    return v
}
fn main() {
    println(trace(1) + trace(2))
    println(trace(3) * trace(4) - trace(5))
    println(trace(6) < trace(7))
    println(trace(8) == trace(9))
    println(trace(10) & trace(11))
    println(trace(12) % trace(13))
    println(trace(14) << trace(15) - 15)
    println(traceF(16) + traceF(17))
    println(traceS(18) + traceS(19))
    println(traceS(20) < traceS(21))
    println(mkP(22) == mkP(22))
    println(mkVec(23)[0] + trace(24))
    println("{trace(25)}-{trace(26)}-{trace(27)}")
    println(trace(28) > 0 && trace(29) > 0)
    println(trace(30) < 0 || trace(31) > 0)
    val x = 5
    println(x + trace(32))
}
"""
EXPECTED = ("1\n2\n3\n3\n4\n5\n7\n6\n7\ntrue\n8\n9\nfalse\n"
            "10\n11\n10\n12\n13\n12\n14\n15\n458737\n16\n17\n3.0\n"
            "18\n19\nss\n20\n21\nfalse\n22\n22\ntrue\n23\n24\n64\n"
            "25\n26\n27\n25-26-27\n28\n29\ntrue\n30\n31\ntrue\n"
            "32\n37\n")

# >32 operands take the flat-chain path on both backends.
FLAT_N = 40
FLAT = ("fn trace(n: i64) -> i64 { println(n); return n }\n"
        "fn main() {\n    println(" +
        " + ".join(f"trace({i})" for i in range(1, FLAT_N + 1)) +
        ")\n}\n")
FLAT_EXPECTED = "".join(f"{i}\n" for i in range(1, FLAT_N + 1)) + \
    f"{FLAT_N * (FLAT_N + 1) // 2}\n"

PANIC_LEFT = """fn main() {
    val a = [1, 2, 3]
    val z = 0
    println(a[9] + 10 / z)
}
"""
PANIC_RIGHT = """fn main() {
    val a = [1, 2, 3]
    val z = 0
    println(10 / z + a[9])
}
"""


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


class BinOrder77(unittest.TestCase):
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
                self.assertEqual(r.stdout, EXPECTED, (target, cc))

    def test_located_builtins(self):
        # Slice 76 sequenced the file,line loc pair as one
        # temp, emitting invalid C: repeat/padStart/replace
        # ICE'd on the C backend. Loc args now ride unspilled.
        prog = """fn trace(n: i64) -> i64 { println(n); return n }
fn traceS(n: i64) -> str { println(n); return "ab" }
fn main() {
    println(repeat(traceS(1), trace(2)))
    println(padStart(traceS(3), trace(4), "x"))
    println(replace(traceS(5), "a", traceS(6)))
}
"""
        expected = "1\n2\nabab\n3\n4\nxxab\n5\n6\nabb\n"
        for target, cc in cases():
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(prog, td, target=target, cc=cc)
                self.assertEqual(r.returncode, 0,
                                 (target, cc, r.stdout, r.stderr))
                self.assertEqual(r.stdout, expected, (target, cc))

    def test_flat_chain(self):
        for target, cc in cases():
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(FLAT, td, target=target, cc=cc)
                self.assertEqual(r.returncode, 0,
                                 (target, cc, r.stdout, r.stderr))
                self.assertEqual(r.stdout, FLAT_EXPECTED,
                                 (target, cc))

    def test_panic_order(self):
        for src, needle in ((PANIC_LEFT, "index 9 out of bounds"),
                            (PANIC_RIGHT, "division by zero")):
            for target, cc in cases():
                with tempfile.TemporaryDirectory() as td:
                    r = build_and_run(src, td, target=target, cc=cc)
                    self.assertEqual(r.returncode, 101,
                                     (target, cc, r.stdout,
                                      r.stderr))
                    self.assertIn(needle, r.stderr,
                                  (target, cc, r.stderr))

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
                capture_output=True, text=True, timeout=120, cwd=td)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            exe = os.path.join(td, "prog_asan")
            r = subprocess.run(
                [gcc, "-std=c99", "-Wall", "-Wextra", "-Werror",
                 "-fsanitize=address,undefined", "-g",
                 c_path, "-o", exe, "-lm", "-lpthread", "-ldl"],
                capture_output=True, text=True, timeout=180, cwd=td)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            r = subprocess.run([exe], capture_output=True,
                               text=True, timeout=30, cwd=td,
                               stdin=subprocess.DEVNULL)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(r.stdout, EXPECTED)


if __name__ == "__main__":
    unittest.main()
