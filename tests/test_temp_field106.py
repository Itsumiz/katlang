#!/usr/bin/env python3
"""Slice 106: method/index on a field of a temporary struct.

`mk().headers.len()` was E_ICE_CODEGEN on C99 (address of an
rvalue field) while LLVM ran it -- found by the stdlib loop via
HttpResponse...headers.len(). Receiver paths treated any
field/index node as a place; gen_lvalue now spills a fresh
temporary base to a statement temp (slice 95 pattern), so
(*temp).field is a real place and the whole base drops at
statement end, sibling fields included (allocLive proves it).
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = r'''struct Inner { items: Vec<i64> }
impl Inner {
    fn show(self) -> i64 { return self.items.len() }
}
struct R {
    headers: Vec<str>, tags: Map<str, i64>, inner: Inner,
    name: str, rows: [Vec<i64>; 2]
}
fn mk() -> R {
    return R {
        headers: ["a" + "1", "b" + "2"],
        tags: ["x": 7],
        inner: Inner { items: [1, 2, 3] },
        name: "ka" + "t",
        rows: [[1, 2], [3]]
    }
}
fn mkArr() -> [Vec<i64>; 2] { return [[9, 8], [7]] }
fn run() {
    println(mk().headers.len())
    println(mk().headers.contains("a1"))
    println(mk().headers[1])
    println(mk().headers.get(0))
    println(mk().headers.first())
    println(mk().headers.clone().len())
    println(mk().headers.map(|h| h.len()).len())
    println(mk().tags.len())
    println(mk().tags.has("x"))
    println(mk().tags["x"])
    println(mk().inner.items.len())
    println(mk().inner.show())
    println(mk().rows[0].len())
    println(mkArr()[1].len())
    mk().headers.push("c3")
    println("pushed")
    var i = 0
    while i < mk().headers.len() { i += 1 }
    println(i)
    for h in mk().headers { println(h) }
}
fn main() {
    run()
    println(allocLive())
}
'''
EXPECTED = ("2\ntrue\nb2\na1\na1\n2\n2\n1\ntrue\n7\n3\n3\n2\n1\n"
            "pushed\n2\na1\nb2\n0\n")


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


class TempField106(unittest.TestCase):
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

    def test_assign_into_temp_still_pointed(self):
        src = ("struct R { code: i64 }\n"
               "fn mk() -> R { return R { code: 1 } }\n"
               "fn main() {\n    mk().code = 5\n}\n")
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "prog.kat")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("#strict\n" + src)
            r = subprocess.run(KATC + ["check", path],
                               capture_output=True, text=True,
                               timeout=60, cwd=td)
            self.assertNotEqual(r.returncode, 0, src)
            self.assertIn("error[E_ASSIGN]", r.stderr)
            self.assertIn("bind it to a var first", r.stderr)


if __name__ == "__main__":
    unittest.main()
