#!/usr/bin/env python3
"""spawn + Chan<T> + select + parallel for + batteries API.
python3 -m unittest tests.test_threads_api -v
"""
import os, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]
def run_src(src, cmd="run"):
    for kw in ("parallel ", "select {", "spawn ", "println(", "val ", "var ", "for ", "xs.", "m.", "ch.", "p.", "c.", "total", "s +=", "select {", "parallel ", "out.", "d = ", "e = ", "v.", "grid.", "row.", "bump(" ):
        src = src.replace(" " + kw, "\n" + kw)
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as f: f.write(src)
        return subprocess.run(KATC + [cmd, path], capture_output=True, timeout=60)
class T(unittest.TestCase):
    def ok(self, src, expected):
        r = run_src(src)
        self.assertEqual(r.returncode, 0, f"{src}\n{r.stdout!r}\n{r.stderr!r}")
        self.assertEqual(r.stdout.decode().strip(), expected)
    def err(self, src, needle):
        r = run_src(src)
        self.assertNotEqual(r.returncode, 0, f"{src}\n{r.stdout!r}")
        self.assertIn(needle, r.stderr.decode())
    def test_spawn_pingpong(self):
        self.ok("#strict\nfn worker(ch: Chan<i64>, n: i64) { ch.send(n * n) }\nfn main() { val ch = chan<i64>() spawn worker(ch, 7) println(ch.recv()) }", "49")
    def test_fanout_sum(self):
        self.ok("#strict\nfn worker(ch: Chan<i64>, n: i64) { ch.send(n) }\nfn main() { val ch = chan<i64>(16) for i in 1..=10 { spawn worker(ch, i) } var s = 0 for _i in 0..10 { s += ch.recv() } println(s) }", "55")
    def test_buffered_close_iterate(self):
        self.ok("#strict\nfn main() { val ch = chan<str>(4) spawn { ch.send(\"a\") ch.send(\"b\") ch.close() } for m in ch { println(m) } }", "a\nb")
    def test_select_timeout(self):
        self.ok("#strict\nfn main() { val ch = chan<i64>() select { v = ch.recv() => println(v), _ = timeout(30) => println(\"timed out\"), } }", "timed out")
    def test_select_recv(self):
        self.ok("#strict\nfn main() { val ch = chan<i64>(1) ch.send(42) select { v = ch.recv() => println(v), _ = timeout(1000) => println(\"timed out\"), } }", "42")
    def test_parallel_for(self):
        self.ok("#strict\nfn main() { var xs: Vec<i64> = Vec.new() xs.push(1) xs.push(2) xs.push(3) val out = chan<i64>(8) parallel for x in xs { out.send(x * x) } out.close() var s = 0 for v in out { s += v } println(s) }", "14")
    def test_atomic(self):
        self.ok("#strict\nfn main() { val c = atomicI64(40) println(c.add(2)) println(c.get()) c.set(1) println(c.sub(1)) }", "42\n42\n0")
    def test_atomic_threads(self):
        self.ok("#strict\nfn main() { val c = atomicI64(0) val done = chan<bool>(8) for _i in 0..4 { spawn { for _j in 0..250 { c.add(1) } done.send(true) } } for _i in 0..4 { println(done.recv()) } println(c.get()) }", "true\ntrue\ntrue\ntrue\n1000")
    def test_split_join_pad(self):
        self.ok("#strict\nfn main() { val p = split(\"a,b,c\", \",\") println(p.len()) println(join(p, \"-\")) println(padStart(\"7\", 3, \"0\")) println(padEnd(\"hi\", 4, \".\")) }", "3\na-b-c\n007\nhi..")
    def test_math_consts_date(self):
        self.ok("#strict\nfn main() { println(pi() > 3.14) println(tau() > 6.28) println(len(dateStr(0))) }", "true\ntrue\n10")
    def test_atomic_bool_swap(self):
        self.ok("#strict\nfn main() { val f = atomicBool(false) println(f.get()) println(f.swap(true)) println(f.get()); f.set(false) println(f.swap(false)) }", "false\nfalse\ntrue\nfalse")
    def test_atomic_i64_swap(self):
        self.ok("#strict\nfn main() { val c = atomicI64(7) println(c.swap(9)) println(c.get()) }", "7\n9")
    def test_atomic_bool_claim_once(self):
        # swap is test-and-set: exactly one of 8 racers sees false
        self.ok("#strict\nfn main() { val f = atomicBool(false) val wins = atomicI64(0) val done = chan<bool>(8) for _i in 0..8 { spawn { if !f.swap(true) { wins.add(1) } done.send(true) } } for _i in 0..8 { done.recv() } println(wins.get()) println(f.get()) }", "1\ntrue")
    def test_atomic_bool_bad(self):
        self.err("#strict\nfn main() { val f = atomicBool(1) println(f.get()) }", "atomicBool wants bool")
        self.err("#strict\nfn main() { val f = atomicBool(false) println(f.add(1)) }", "AtomicBool methods: get/set/swap")
        self.err("#strict\nfn main() { val f = atomicBool(false) println(f.swap(1)) }", "AtomicBool.swap takes bool")
    def test_foreach_chan_iter_once(self):
        # Regression (slice 12): for v in mk() re-evaluated
        # mk() on every recv in the C backend (fresh channel
        # each iteration, never drained). Exactly once now.
        self.ok("#strict\nfn mk(n: Mutex<i64>) -> Chan<i64> {\n n.lock { d => d += 1 }\n println(n.lock { d => d })\n val c = chan<i64>(2)\n c.send(7)\n c.close()\n return c\n}\nfn main() {\n val n = mutex<i64>(0)\n for v in mk(n) {\n  println(v)\n }\n println(n.lock { d => d })\n}", "1\n7\n1")
    def test_foreach_chan_index_and_len(self):
        # Regression (slice 12): index+value over a Chan and
        # len(chan) both ICE'd in the C backend.
        self.ok("#strict\nfn main() {\n val c = chan<i64>(2)\n c.send(7)\n c.send(8)\n println(len(c))\n c.close()\n for i, v in c {\n  println(i)\n  println(v)\n }\n}", "2\n0\n7\n1\n8")
    def test_ref_chan_receiver(self):
        # Regression (slice 12): &Chan method/foreach/select
        # receivers ICE'd in the C backend.
        self.ok("#strict\nfn useIt(ch: &Chan<i64>) -> i64 {\n ch.send(5)\n val got = ch.recv()\n return got + ch.len()\n}\nfn main() {\n val ch = chan<i64>(2)\n println(useIt(&ch))\n val dd = chan<i64>(2)\n dd.send(7)\n dd.close()\n for v in &dd {\n  println(v)\n }\n val ee = chan<i64>(1)\n ee.send(9)\n select {\n  v = (&ee).recv() => println(v),\n }\n}", "5\n7\n9")
    def test_generic_chan_spawn_capture(self):
        # Regression (slice 12): capturing Chan<T> in spawn
        # inside a generic fn was rejected as a borrow.
        self.ok("#strict\nfn closer<T>(c: Chan<T>) {\n spawn { c.close() }\n}\nfn main() {\n val c = chan<i64>(2)\n c.send(1)\n c.send(2)\n closer(c)\n var s = 0\n for v in c {\n  s += v\n }\n println(s)\n}", "3")
    def test_chan_bad_elem(self):
        self.err("#strict\nfn main() { val ch = chan<&str>() println(ch.len()) }", "cannot hold references")
if __name__ == "__main__": unittest.main()
