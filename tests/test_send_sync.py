#!/usr/bin/env python3
"""Send/Sync auto traits: derived from type shape, enforced at every
thread-crossing point (chan/mutex/rwlock creation, channel send/recv,
lock, spawn captures, parallel-for captures/elements) in BOTH modes,
and usable as generic bounds <T: Send> / <T: Sync>.
python3 -m unittest tests.test_send_sync -v
"""
import os, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

def run_src(src, cmd="check"):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as f:
            f.write(src)
        return subprocess.run(KATC + [cmd, path],
                              capture_output=True, timeout=60)

HOLDER = "struct Holder { p: &i64 }\n"

class T(unittest.TestCase):
    def ok(self, src, expected=None):
        r = run_src(src, "run" if expected is not None else "check")
        self.assertEqual(r.returncode, 0,
                         f"{src}\n{r.stdout!r}\n{r.stderr!r}")
        if expected is not None:
            self.assertEqual(r.stdout.decode().strip(), expected)

    def err(self, src, needle):
        r = run_src(src)
        self.assertNotEqual(r.returncode, 0, f"{src}\n{r.stdout!r}")
        self.assertIn(needle, r.stderr.decode())

    def test_bound_accepts_send_types(self):
        self.ok("#strict\nfn ship<T: Send>(v: T) -> T { return v }\n"
                "fn main() {\n println(ship(1))\n"
                " println(ship(\"x\"))\n"
                " val xs = [1, 2]\n println(ship(xs)[1])\n}\n",
                "1\nx\n2")

    def test_bound_rejects_borrow_holder(self):
        # A borrow is never Send (no lifetimes in Kat), so neither
        # is a struct holding one -- in either mode.
        for mode in ("#strict", "#nonstrict"):
            self.err(mode + "\n" + HOLDER +
                     "fn ship<T: Send>(v: T) -> T { return v }\n"
                     "fn main() {\n var n = 5\n"
                     " println(ship(Holder { p: &n }).p)\n}\n",
                     "Holder does not implement Send")

    def test_sync_bound(self):
        # &Vec is read-only (mutating methods need a var place),
        # so Vec<i64> is Sync like Rust; fn values are Send but
        # not Sync (concurrent calls would race the env).
        self.ok("#strict\nfn share<T: Sync>(v: T) -> T { return v }\n"
                "fn main() {\n var xs = vecNew<i64>()\n xs.push(1)\n"
                " println(share(xs)[0])\n}\n", "1")
        self.err("#strict\nfn share<T: Sync>(v: T) -> T { return v }\n"
                 "fn main() {\n val f = |x: i64| x + 1\n"
                 " println(share(f)(1))\n}\n",
                 "fn(i64)->i64 does not implement Sync")
        self.ok("#strict\nfn ship<T: Send>(v: T) -> T { return v }\n"
                "fn main() {\n val f = |x: i64| x + 1\n"
                " println(ship(f)(1))\n}\n", "2")

    def test_chan_elem_must_be_send_both_modes(self):
        for mode in ("#strict", "#nonstrict"):
            self.err(mode + "\n" + HOLDER +
                     "fn main() {\n val ch = chan<Holder>(1)\n"
                     " println(ch.len())\n}\n",
                     "chan element: Holder is not Send")

    def test_mutex_payload_must_be_send(self):
        self.err("#nonstrict\n" + HOLDER +
                 "fn main() {\n var n = 5\n"
                 " val m = mutex<Holder>(Holder { p: &n })\n"
                 " println(m.lock { d => d.p })\n}\n",
                 "mutex payload: Holder is not Send")

    def test_rwlock_payload_must_be_sync(self):
        # rwlock read lends &T to many threads, so the payload
        # must be Sync as well as Send: Vec<i64> is both, a fn
        # value is Send only.
        self.ok("#strict\nfn main() {\n"
                " val m = rwlock<Vec<i64>>([1, 2])\n"
                " println(m.read { d => d.len() })\n}\n", "2")
        self.err("#strict\nfn main() {\n"
                 " val m = rwlock<fn(i64) -> i64>(|x: i64| x)\n"
                 " println(m.read { d => d(1) })\n}\n",
                 "rwlock payload: fn(i64)->i64 is not Sync")

    def test_generic_chan_send_needs_bound(self):
        self.err("#strict\nfn drain<T>(c: Chan<T>) -> T {\n"
                 " return c.recv()\n}\n"
                 "fn main() {\n val c = chan<i64>(1)\n c.send(1)\n"
                 " println(drain(c))\n}\n",
                 "channel recv: T is not Send")
        self.ok("#strict\nfn drain<T: Send>(c: Chan<T>) -> T {\n"
                " return c.recv()\n}\n"
                "fn main() {\n val c = chan<i64>(1)\n c.send(7)\n"
                " println(drain(c))\n}\n", "7")

    def test_generic_mutex_needs_bound(self):
        self.err("#strict\nfn make<T>(v: T) -> Mutex<T> {\n"
                 " return mutex<T>(v)\n}\n"
                 "fn main() { println(make(1).lock { d => d }) }\n",
                 "mutex payload: T is not Send")
        self.ok("#strict\nfn make<T: Send>(v: T) -> Mutex<T> {\n"
                " return mutex<T>(v)\n}\n"
                "fn main() { println(make(9).lock { d => d }) }\n",
                "9")

    def test_spawn_capture_nonstrict_borrow(self):
        # Was strict-only: a borrow-holding struct captured into a
        # detached thread in #nonstrict now errors too.
        self.err("#nonstrict\n" + HOLDER +
                 "fn main() {\n var n = 5\n"
                 " val h = Holder { p: &n }\n"
                 " spawn { println(h.p) }\n println(\"x\")\n}\n",
                 "a borrow cannot cross into a detached thread")

    def test_parallel_capture_must_be_sync(self):
        # An fn capture is not Sync (workers would race its env),
        # in either mode.
        for mode in ("#strict", "#nonstrict"):
            self.err(mode + "\nfn main() {\n"
                     " val f = |x: i64| x + 1\n"
                     " parallel for x in [1, 2] { println(f(x)) }\n"
                     "}\n",
                     "parallel for body captures 'f' "
                     "(fn(i64)->i64): it is not Sync")

    def test_parallel_capture_handles_ok(self):
        self.ok("#strict\nfn main() {\n"
                " val out = chan<i64>(8)\n"
                " val total = mutex<i64>(0)\n"
                " parallel for x in [1, 2, 3] {\n"
                "  total.lock { d => d += x }\n  out.send(x)\n }\n"
                " out.close()\n var s = 0\n"
                " for v in out { s += v }\n"
                " println(s)\n println(total.lock { d => d })\n}\n",
                "6\n6")

    def test_parallel_shared_owned_captures(self):
        # Workers join before the statement ends, so owned Sync
        # captures (Vec/array/struct/str/Map) are shared
        # read-only borrows -- no move, lender usable (and
        # mutable) again after the join. Both modes.
        for mode in ("#strict", "#nonstrict"):
            self.ok(mode + "\n"
                    "struct Cfg { weights: Vec<i64>, name: str }\n"
                    "fn main() {\n"
                    " var cfg = Cfg { weights: [3, 4, 5],"
                    " name: \"w\" }\n"
                    " val out = chan<i64>(8)\n"
                    " parallel for x in [0, 1, 2] {\n"
                    "  out.send(cfg.weights[x] * 10"
                    " + len(cfg.name))\n }\n"
                    " out.close()\n var s = 0\n"
                    " for v in out { s += v }\n"
                    " println(s)\n"
                    " cfg.weights.push(6)\n"
                    " println(cfg.weights.len())\n}\n",
                    "123\n4")
        # Generic capture states the requirement as a bound.
        self.ok("#strict\n"
                "fn first<T: Sync>(v: Vec<T>) -> i64 {\n"
                " val out = chan<i64>(2)\n"
                " parallel for x in [1] { out.send(v.len()) }\n"
                " out.close()\n return out.recv()\n}\n"
                "fn main() {\n var v: Vec<i64> = [7, 8]\n"
                " println(first(v))\n}\n", "2")
        self.err("#strict\n"
                 "fn first<T>(v: Vec<T>) -> i64 {\n"
                 " val out = chan<i64>(2)\n"
                 " parallel for x in [1] { out.send(v.len()) }\n"
                 " out.close()\n return out.recv()\n}\n"
                 "fn main() {\n var v: Vec<i64> = [7, 8]\n"
                 " println(first(v))\n}\n",
                 "parallel for body captures 'v' (Vec<T>): "
                 "it is not Sync")

    def test_parallel_shared_capture_cannot_mutate_or_escape(self):
        # The shared binding is immutable + no-move: workers
        # cannot mutate it, send it away, or hand it to a
        # detached spawn (which would outlive the join).
        self.err("#strict\nfn main() {\n"
                 " var xs = vecNew<i64>()\n"
                 " parallel for x in [1] { xs.push(x) }\n}\n",
                 "cannot call push() on val 'xs'")
        self.err("#strict\nfn main() {\n"
                 " var xs = [1, 2]\n"
                 " parallel for x in [1] { xs[0] = x }\n}\n",
                 "'xs' is a val (immutable)")
        self.err("#strict\nfn main() {\n"
                 " val xs = [1, 2]\n"
                 " val out = chan<Vec<i64>>(2)\n"
                 " parallel for x in [1] { out.send(xs) }\n}\n",
                 "cannot move 'xs' out of a borrowed capture")
        self.err("#strict\nfn main() {\n"
                 " val xs = [1, 2]\n"
                 " parallel for x in [1] {\n"
                 "  spawn { println(xs[0]) }\n }\n"
                 " println(xs[1])\n}\n",
                 "cannot move 'xs' out of a borrowed capture")
        self.err("#strict\nfn main() {\n"
                 " var n = 5\n val p = &mut n\n"
                 " parallel for x in [1] { println(p) }\n}\n",
                 "parallel for body captures 'p' (&mut i64): "
                 "it is not Sync")

    def test_parallel_shared_capture_tsan(self):
        # 64 workers reading one shared Vec + struct while
        # accumulating through a Mutex: TSan must stay silent.
        import shutil
        if not shutil.which("gcc"):
            self.skipTest("gcc needed for TSan")
        src = ("#strict\n"
               "struct Cfg { weights: Vec<i64> }\n"
               "fn main() {\n"
               " var w = vecNew<i64>()\n"
               " for i in 0..64 { w.push(i) }\n"
               " val cfg = Cfg { weights: w }\n"
               " val total = mutex<i64>(0)\n"
               " var idx = vecNew<i64>()\n"
               " for i in 0..64 { idx.push(i) }\n"
               " parallel for x in idx {\n"
               "  total.lock { d => d += cfg.weights[x] }\n }\n"
               " println(total.lock { d => d })\n}\n")
        with tempfile.TemporaryDirectory() as td:
            kat = os.path.join(td, "s.kat")
            c = os.path.join(td, "s.c")
            exe = os.path.join(td, "s-tsan")
            with open(kat, "w", encoding="utf-8") as f:
                f.write(src)
            r = subprocess.run(KATC + ["build", kat, "--emit-c", c,
                                       "-o", os.path.join(td, "s")],
                               capture_output=True, text=True,
                               timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run(
                ["gcc", "-std=c99", "-Wall", "-Wextra", "-Werror",
                 "-fsanitize=thread", "-g", c, "-o", exe,
                 "-lm", "-lpthread", "-ldl"],
                capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            cmd = [exe]
            if shutil.which("setarch"):
                cmd = ["setarch", os.uname().machine, "-R", exe]
            r = subprocess.run(cmd, capture_output=True, text=True,
                               timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout.strip(), "2016")
            self.assertNotIn("ThreadSanitizer", r.stderr)

    def test_manual_impl_rejected(self):
        self.err("#strict\nstruct P { x: i64 }\n"
                 "impl Send for P {}\n"
                 "fn main() { println(1) }\n",
                 "Send is an auto trait")

    def test_struct_of_handles_is_send_sync(self):
        self.ok("#strict\nstruct Box { c: Chan<i64>, m: Mutex<i64> }\n"
                "fn ship<T: Send>(v: T) -> T { return v }\n"
                "fn share<T: Sync>(v: T) -> T { return v }\n"
                "fn main() {\n"
                " val b = Box { c: chan<i64>(1), m: mutex<i64>(4) }\n"
                " val b2 = share(ship(b))\n"
                " b2.c.send(5)\n println(b2.c.recv())\n"
                " println(b2.m.lock { d => d })\n}\n",
                "5\n4")

    def test_recursive_vec_struct_is_send(self):
        self.ok("#strict\nstruct Node { kids: Vec<Node>, v: i64 }\n"
                "fn ship<T: Send>(v: T) -> T { return v }\n"
                "fn main() {\n"
                " val n = Node { kids: vecNew<Node>(), v: 3 }\n"
                " println(ship(n).v)\n}\n", "3")

if __name__ == "__main__":
    unittest.main()
