#!/usr/bin/env python3
"""Slice 62: LLVM constant string folding parity with C99.

C99 folds a literal concat ("boom" + "", "a" + "b" + "c", a
500-term literal chain) to one string constant via const_str;
the LLVM backend allocated a fresh string per concat, so
allocLive() diverged number-for-number (Vec<Result<i64, str>>
with a literal Err counted 1 on C99, 2 on LLVM) even though
runtime strings matched exactly. LLVM now mirrors const_str in
gen_bin/gen_interp. Runtime concat still allocates on both.
"""
import os, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

CHAIN = " + ".join(['"x"'] * 500)
BODY = """fn mk(s: str) -> str { return s + "!" }
fn main() {
    val a = "boom" + ""
    println(allocLive())
    val b = "a" + "b" + "c"
    println(b)
    println(allocLive())
    var v: Vec<Result<i64, str>> = []
    v.push(Err("boom" + ""))
    v.push(Ok(3))
    println(allocLive())
    var w: Vec<str> = []
    w.push("x" + "")
    w.push("y" + "z")
    println(allocLive())
    println(w[0] + w[1])
    println(allocLive())
    val chain = CHAIN_HERE
    println(len(chain))
    println(allocLive())
    val r = mk("boom")
    println(r)
    println(allocLive())
    println(a)
}
""".replace("CHAIN_HERE", CHAIN)
# a/b/chain are literals (0), v buffer 1, w buffer 2, the
# w[0]+w[1] temp drops at statement end, r is one runtime alloc.
EXPECTED = "0\nabc\n0\n1\n2\nxyz\n2\n500\n2\nboom!\n3\nboom\n"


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


class ConstStrFold62(unittest.TestCase):
    def test_strict_both_backends(self):
        for target in (None, "llvm"):
            with self.subTest(target=target or "c99"):
                r = build_and_run("#strict\n" + BODY, target)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                self.assertEqual(r.stdout, EXPECTED)
                self.assertNotIn("warning", r.stderr)

    def test_nonstrict_values_both_backends(self):
        # allocLive granularity differs under the GC (documented);
        # the values must not.
        want = [ln for ln in EXPECTED.splitlines()
                if not ln.isdigit() or ln == "500"]
        for target in (None, "llvm"):
            with self.subTest(target=target or "c99"):
                r = build_and_run("#nonstrict\n" + BODY, target)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                got = [ln for ln in r.stdout.splitlines()
                       if not ln.isdigit() or ln == "500"]
                self.assertEqual(got, want)

    def test_llvm_ir_has_no_concat_for_literals(self):
        src = ('#strict\nfn main() { val s = "a" + "b" + "c"\n'
               '    println(s) }\n')
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "prog.kat")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(src)
            ll = os.path.join(td, "prog.ll")
            r = subprocess.run(
                KATC + ["build", path, "--target", "llvm",
                        "--emit-llvm", ll, "-o",
                        os.path.join(td, "prog")],
                capture_output=True, text=True, timeout=120, cwd=td)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            with open(ll, encoding="utf-8") as fh:
                ir = fh.read()
            # The runtime defines kat_llvm_concat; main must
            # not call it for a literal concat.
            main_ir = ir.split("define void @kat_fn_main", 1)[1]
            self.assertNotIn("call ptr @kat_llvm_concat", main_ir)
            self.assertIn("abc", ir)


if __name__ == "__main__":
    unittest.main()
