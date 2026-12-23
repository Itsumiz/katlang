#!/usr/bin/env python3
"""Slice 117: Map index-store borrowed-key hole (stdlib-found).

m[&key] = v was accepted even though index-store is an owning
position (m[k] = v moves the key in, like set(k, v), which
rejects &T pointedly): the index checker deref()ed the key
type and codegen stored the borrow itself, so a groupBy loop
held dangling garbage keys once the lender dropped. Now &K /
&mut K index-store keys are pointed E_TYPE in both modes,
matching set/push. Borrowed probe keys (has/get/index read/
nested out[&key].push) and the m[&key] += 1 counter still
borrow, per slices 55/99.
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = r'''struct P { x: i64 }
impl Hash for P { fn hash(self) -> i64 { return self.x } }
impl Eq for P { fn eq(self, other: &P) -> bool { return self.x == other.x } }
fn getKey(rows: &Vec<Vec<str>>, i: i64) -> str {
    return rows[i][0].clone()
}
fn run() {
    val rows: Vec<Vec<str>> = [["kat", "kaity"], ["moon", "luna"], ["kat", "ww"]]
    var out: Map<str, Vec<str>> = [:]
    var i: i64 = 0
    while i < rows.len() {
        val key: str = getKey(&rows, i)
        if !out.has(&key) {
            out[key.clone()] = []
        }
        out[&key].push(rows[i][1].clone())
        i += 1
    }
    println(out.len())
    println(out.has("kat"))
    println(out["kat"])
    println(out["moon"])
    var counts: Map<str, i64> = [:]
    val w: str = "kat".clone()
    counts[&w] += 1
    counts[&w] += 1
    println(counts[&w])
    println(w)
    var byP: Map<P, i64> = [:]
    val p = P { x: 7 }
    byP[p.clone()] = 3
    println(byP.has(&p))
    println(byP[&p])
    var byI: Map<i64, str> = [:]
    val ik: i64 = 42
    byI[ik] = "x"
    println(byI[&ik])
}
fn main() {
    run()
    println(allocLive())
}
'''
EXPECTED = ('2\ntrue\n["kaity", "ww"]\n["luna"]\n2\n'
            'kat\ntrue\n3\nx\n0\n')

def build_and_run(src, td, target=None, mode="#strict", cc=None,
                  env_extra=None):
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
    if env_extra:
        env.update(env_extra)
    r = subprocess.run(KATC + args, capture_output=True,
                       text=True, timeout=120, cwd=td, env=env)
    if r.returncode != 0:
        return r
    return subprocess.run([exe], capture_output=True, text=True,
                          timeout=30, cwd=td, env=env,
                          stdin=subprocess.DEVNULL)


def cases():
    out = [(None, None), ("llvm", None)]
    if shutil.which("gcc"):
        out.append((None, "gcc"))
    if shutil.which("clang"):
        out.append((None, "clang"))
    return out


class MapKey117(unittest.TestCase):
    def test_c_clang_gcc_llvm_agree(self):
        for target, cc in cases():
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(PROG, td, target=target, cc=cc)
                self.assertEqual(r.returncode, 0,
                                 (target, cc, r.stdout, r.stderr))
                self.assertEqual(r.stdout, EXPECTED, (target, cc))

    def test_nonstrict_gc_stress(self):
        for target, cc in cases():
            with tempfile.TemporaryDirectory() as td:
                r = build_and_run(
                    PROG, td, target=target, mode="#nonstrict",
                    cc=cc, env_extra={"KAT_GC_STRESS": "1"})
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

    def test_pointed_errors(self):
        frag = "Map index-store key is"
        bad = [
            ("#strict",
             "fn main() {\n"
             "    var out: Map<str, Vec<str>> = [:]\n"
             "    val key: str = \"kat\".clone()\n"
             "    out[&key] = []\n}\n"),
            ("#strict",
             "fn main() {\n"
             "    var out: Map<str, i64> = [:]\n"
             "    var key: str = \"kat\".clone()\n"
             "    out[&mut key] = 1\n}\n"),
            ("#strict",
             "fn main() {\n"
             "    var out: Map<str, i64> = [:]\n"
             "    val key: str = \"kat\".clone()\n"
             "    val kr: &str = &key\n"
             "    out[kr] = 1\n}\n"),
            ("#strict",
             "fn main() {\n"
             "    var out: Map<i64, str> = [:]\n"
             "    val ik: i64 = 42\n"
             "    out[&ik] = \"x\"\n}\n"),
            ("#strict",
             "struct P { x: i64 }\n"
             "impl Hash for P { fn hash(self) -> i64 "
             "{ return self.x } }\n"
             "impl Eq for P { fn eq(self, other: &P) -> bool "
             "{ return self.x == other.x } }\n"
             "fn main() {\n"
             "    var out: Map<P, i64> = [:]\n"
             "    val p = P { x: 7 }\n"
             "    out[&p] = 1\n}\n"),
            ("#nonstrict",
             "fn main() {\n"
             "    var out: Map<str, i64> = [:]\n"
             "    val key: str = \"kat\".clone()\n"
             "    out[&key] = 1\n}\n"),
        ]
        for mode, src in bad:
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "bad.kat")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(mode + "\n" + src)
                r = subprocess.run(
                    KATC + ["check", path], capture_output=True,
                    text=True, timeout=60, cwd=td)
                self.assertNotEqual(r.returncode, 0, src)
                self.assertIn("E_TYPE", r.stderr, src)
                self.assertIn(frag, r.stderr, src)
                self.assertIn("k.clone()", r.stderr, src)


if __name__ == "__main__":
    unittest.main()
