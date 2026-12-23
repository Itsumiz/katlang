#!/usr/bin/env python3
"""Slice 95: fresh owned temporaries from match/if/else/? drop.

Found in slice 94: `println(match h.tag { Named(n) => n + "" })`
leaked one allocation on C99 (LLVM clean). The fresh-temp kind
list in temp_if_fresh / discarded statements / match scrutinees
only named call/bin/interp/struct/array/map/closure, so a
match/if expression, an `else` fallback and a `?` unwrap -- all
of which move or construct an owned result -- leaked wherever
they were borrowed, discarded, or matched on. Adversarial
siblings in the same family: str comparison operands were
excluded from the comparison spill (`mk() == mk()` leaked both
sides), and a field read off a fresh temporary
(`mkHolder().s`) never dropped the base. One
FRESH_OWNED_KINDS constant now names the family for every
site; places stay excluded (their owner drops them, and the
checker rejects moving a borrowed payload/field out).
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = r'''enum Tag { Named(str), Blank }
struct Holder { tag: Tag, s: str }
fn mk() -> str { val x = "ba"; return x + "se" }
fn maybe() -> Option<str> { return Some(mk()) }
fn maybeTag() -> Option<Tag> { return Some(Tag.Named(mk())) }
fn fallible(ok: bool) -> Result<str, str> {
    if ok { return Ok(mk()) }
    return Err("bad")
}
fn mkHolder() -> Holder {
    return Holder { tag: Tag.Named(mk()), s: mk() }
}
fn run() -> Result<i64, str> {
    val h = mkHolder()
    println(match h.tag { Tag.Named(n) => n + "", Tag.Blank => "?" })
    println(if mk().len() > 1 { mk() } else { "x" })
    println(maybe() else "none")
    println(fallible(true)?)
    println((match mk().len() { 4 => mk(), _ => "x" }) + (maybe() else "y"))
    println("{match mk().len() { 4 => mk(), _ => \"x\" }}")
    println(mk() == mk())
    println((match mk().len() { 4 => mk(), _ => "x" }) != mk())
    println(mkHolder().s)
    println((if mk().len() > 1 { mkHolder() } else { mkHolder() }).s)
    match mk().len() { 4 => mk(), _ => "x" }
    maybe() else "none"
    if mk().len() > 1 { mk() } else { "x" }
    println(match (maybeTag() else Tag.Blank) { Tag.Named(n) => n.len(), Tag.Blank => -1 })
    match (maybeTag() else Tag.Blank) { Tag.Named(n) => println(n.len()), Tag.Blank => println(-1) }
    var i = 0
    while i < 3 && (match mk().len() { 4 => mk(), _ => "x" }) == mk() {
        i += 1
    }
    println(i)
    return Ok(1)
}
fn runErr() -> Result<i64, str> {
    println(mk() + (fallible(false)?))
    return Ok(2)
}
fn main() {
    val r = run()
    println(r else -1)
    val e = runErr()
    println(match e { Ok(v) => strOf(v), Err(msg) => msg + "" })
    println(allocLive())
}
'''
EXPECTED = ("base\nbase\nbase\nbase\nbasebase\nbase\ntrue\nfalse\n"
            "base\nbase\n4\n4\n3\n1\nbad\n0\n")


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


class FreshTemp95(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
