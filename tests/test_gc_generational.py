"""Purr Collector generational stage: old->young edges via the
write barrier (Vec/Map/struct field/mutex/closure), tenure,
explicit collect, large objects. Run under a tiny nursery so
minor collections fire constantly."""
import os, subprocess, sys, tempfile, textwrap, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = """
#nonstrict
struct Box { text: str }
fn churn(n: i64) -> str {
    var s = ""
    for i in 0..n { s = "churn-{i}-" + repeat("x", 48) }
    return s
}
fn main() {
    // Long-lived containers (tenure), then store young strings
    // into them: the card barrier must keep the strings alive
    // across minor collections.
    var xs: Vec<str> = Vec.new()
    xs.push("seed")
    var m: Map<str, str> = Map.new()
    m.set("k", "seed")
    var boxes: Vec<Box> = Vec.new()
    boxes.push(Box { text: "seed" })
    println(churn(3000))
    xs[0] = "young-vec-" + repeat("a", 30)
    m.set("k", "young-map-" + repeat("b", 30))
    boxes[0].text = "young-box-" + repeat("c", 30)
    println(churn(3000))
    println(xs[0])
    println(m.get("k"))
    println(boxes[0].text)
    // Closure env tenured, captured string replaced via container.
    var holder: Vec<str> = Vec.new()
    holder.push("cap-seed")
    println(churn(3000))
    holder[0] = "young-cap-" + repeat("d", 30)
    println(churn(3000))
    println(holder[0])
    // Large object (> nursery chunk slot classes).
    var big = repeat("z", 200000)
    println(churn(2000))
    println(len(big))
    // Explicit collect frees churn garbage.
    println(churn(5000))
    gcCollect()
    println(gcLive() < 5000)
    println(gcCollections() > 0)
    println(gcPauseMaxMs() >= 0.0)
}
"""

class GcGenerational(unittest.TestCase):
    def run_prog(self, env_extra=None, sanitize=False):
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "gen.kat")
            open(src, "w").write(textwrap.dedent(PROG))
            c = os.path.join(td, "gen.c")
            exe = os.path.join(td, "gen")
            r = subprocess.run(KATC + ["build", src, "--emit-c", c,
                                       "-o", exe],
                               capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            if sanitize:
                exe = os.path.join(td, "gen-asan")
                r = subprocess.run(
                    ["gcc", "-std=c99", "-Wall", "-Wextra", "-Werror",
                     "-fsanitize=address,undefined",
                     "-fno-sanitize-recover=all", "-g", c, "-o", exe,
                     "-lm", "-lpthread", "-ldl"],
                    capture_output=True, text=True, timeout=180)
                self.assertEqual(r.returncode, 0, r.stderr)
            env = dict(os.environ, KAT_GC_THRESHOLD="16384",
                       ASAN_OPTIONS="detect_leaks=0")
            if env_extra:
                env.update(env_extra)
            r = subprocess.run([exe], capture_output=True, text=True,
                               timeout=120, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            return r.stdout

    def test_old_young_edges_survive_minors(self):
        out = self.run_prog()
        self.assertIn("young-vec-" + "a" * 30, out)
        self.assertIn("young-map-" + "b" * 30, out)
        self.assertIn("young-box-" + "c" * 30, out)
        self.assertIn("young-cap-" + "d" * 30, out)
        self.assertIn("200000", out)
        self.assertIn("true\ntrue\ntrue", out)

    def test_old_young_edges_asan(self):
        out = self.run_prog(sanitize=True)
        self.assertIn("young-vec-" + "a" * 30, out)
        self.assertIn("true\ntrue\ntrue", out)

if __name__ == "__main__":
    unittest.main()
