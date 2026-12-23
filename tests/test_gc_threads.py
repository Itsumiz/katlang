"""Purr Collector thread-safety: #nonstrict spawn/parallel/chan
under allocation pressure, ASan+UBSan (+TSan when setarch works)."""
import os, shutil, subprocess, sys, tempfile, textwrap, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]
STRESS = """
#nonstrict
fn worker(id: i64, out: Chan<str>) {
    var acc = ""
    for i in 0..2000 {
        var xs: Vec<str> = Vec.new()
        xs.push("w{id}-{i}-" + repeat("x", 40))
        xs.push(acc)
        var m: Map<str, i64> = Map.new()
        m.set(xs[0], i)
        acc = xs[0]
        if i % 500 == 499 { out.send(acc) }
    }
    out.send("done{id}")
}
fn main() {
    val out = chan<str>(64)
    for id in 0..8 {
        spawn worker(id, out)
    }
    var dones = 0
    var msgs = 0
    while dones < 8 {
        val msg = out.recv()
        msgs += 1
        if startsWith(msg, "done") { dones += 1 }
    }
    parallel for i in [1, 2, 3, 4, 5, 6, 7, 8] {
        var s = ""
        for j in 0..1000 { s = "p{i}-{j}-" + repeat("y", 30) }
        println(len(s))
    }
    println("msgs {msgs} dones {dones}")
    println(gcCollections())
    println(gcPauseMaxMs())
}
"""
class GcThreads(unittest.TestCase):
    def build_c(self, td):
        src = os.path.join(td, "stress.kat")
        open(src, "w").write(textwrap.dedent(STRESS))
        c = os.path.join(td, "stress.c")
        r = subprocess.run(KATC + ["build", src, "--emit-c", c,
                                   "-o", os.path.join(td, "prog")],
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        return c
    def test_nonstrict_spawn_stress_asan(self):
        with tempfile.TemporaryDirectory() as td:
            c = self.build_c(td)
            exe = os.path.join(td, "prog-asan")
            r = subprocess.run(
                ["gcc", "-std=c99", "-Wall", "-Wextra", "-Werror",
                 "-fsanitize=address,undefined",
                 "-fno-sanitize-recover=all", "-g", c, "-o", exe,
                 "-lm", "-lpthread", "-ldl"],
                capture_output=True, text=True, timeout=180)
            self.assertEqual(r.returncode, 0, r.stderr)
            env = dict(os.environ, ASAN_OPTIONS="detect_leaks=0:detect_stack_use_after_return=0",
                       KAT_GC_THRESHOLD="65536")
            r = subprocess.run([exe], capture_output=True, text=True,
                               timeout=180, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("dones 8", r.stdout)
    def test_nonstrict_spawn_stress_tsan(self):
        if not shutil.which("setarch"):
            self.skipTest("setarch unavailable for TSan ASLR workaround")
        with tempfile.TemporaryDirectory() as td:
            c = self.build_c(td)
            exe = os.path.join(td, "prog-tsan")
            r = subprocess.run(
                ["gcc", "-std=c99", "-Wall", "-Wextra", "-Werror",
                 "-fsanitize=thread", "-g", c, "-o", exe,
                 "-lm", "-lpthread", "-ldl"],
                capture_output=True, text=True, timeout=180)
            if r.returncode != 0:
                self.skipTest(f"TSan build unavailable: {r.stderr[:200]}")
            env = dict(os.environ, KAT_GC_THRESHOLD="65536")
            r = subprocess.run(
                ["setarch", os.uname().machine, "-R", exe],
                capture_output=True, text=True, timeout=180, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("dones 8", r.stdout)
            self.assertNotIn("WARNING: ThreadSanitizer", r.stderr)
if __name__ == "__main__":
    unittest.main()
