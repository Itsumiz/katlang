"""GC roadmap regressions: large-chunk card overflow (old Vec
buffer >256KiB storing young strings), NO_SCAN scalar buffers,
interior pointers, KAT_GC_STRESS torture root precision."""
import os, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

LARGE_VEC = """
#nonstrict
fn main() {
    var live: Vec<str> = Vec.new()
    for i in 0..40000 { live.push(repeat("h", 200) + "{i}") }
    gcCollect()
    println(len(live))
    println(live[0])
    println(live[39999])
    println(gcLive() > 40000)
}
"""

SCALAR = """
#nonstrict
fn main() {
    var xs: Vec<i64> = Vec.new()
    var m: Map<i64, i64> = Map.new()
    for i in 0..50000 { xs.push(i * 3); m.set(i, i + 1) }
    var s = ""
    for i in 0..50000 { s = "churn-{i}-" + repeat("x", 40) }
    gcCollect()
    println(xs[49999])
    println(m.get(49999))
    println(len(s))
}
"""

STRESS = """
#nonstrict
struct Box { text: str, n: i64 }
fn main() {
    var boxes: Vec<Box> = Vec.new()
    for i in 0..300 {
        boxes.push(Box { text: "box-{i}-" + repeat("q", 30), n: i })
    }
    var total: i64 = 0
    for i in 0..300 { total += boxes[i].n + len(boxes[i].text) }
    println(total)
    println(boxes[299].text)
}
"""

class GcRoadmap(unittest.TestCase):
    def run_prog(self, prog, env_extra=None):
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "p.kat")
            exe = os.path.join(td, "p")
            with open(src, "w") as f:
                f.write(prog)
            subprocess.run(KATC + ["build", src, "-o", exe], check=True,
                           capture_output=True, text=True, timeout=120)
            env = dict(os.environ)
            if env_extra:
                env.update(env_extra)
            r = subprocess.run([exe], capture_output=True, text=True,
                               timeout=120, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            return r.stdout.strip().splitlines()

    def test_large_vec_buffer_old_young(self):
        out = self.run_prog(LARGE_VEC)
        self.assertEqual(out[0], "40000")
        self.assertTrue(out[1].startswith("hhh"))
        self.assertTrue(out[2].endswith("39999"))
        self.assertEqual(out[3], "true")

    def test_scalar_buffers_noscan(self):
        out = self.run_prog(SCALAR)
        self.assertEqual(out, ["149997", "50000", "52"])

    def test_gc_stress_torture(self):
        out = self.run_prog(STRESS, {"KAT_GC_STRESS": "1"})
        self.assertTrue(out[1].startswith("box-299-"))

if __name__ == "__main__":
    unittest.main()
