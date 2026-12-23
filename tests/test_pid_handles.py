#!/usr/bin/env python3
"""Slice 43: validated child-pid handles, both backends.

A pid handle is a raw i64. Before this slice killPid trusted
it: killPid(-1, 9) signalled every process the user owns,
killPid(0, sig) the whole process group, killPid(1, sig)
init, killPid(pid(), sig) the program itself, and a pid above
2^32 truncated onto a real one (killPid(4294967297, 0) probed
pid 1). waitPid(-1) reaped whichever child exited first, and
after a wait/reap the stale pid could be reused by an
unrelated process a later killPid then signalled. Now only
children Kat itself created (fork/spawn) are operable;
waitPid/reap untrack what they reap, the fork child clears
the inherited set (siblings are not its children), and the
signal number is range-checked before truncation. Real
fork/spawn/wait/kill/reap must keep working byte-identically
on C99/LLVM x #strict/#nonstrict.
"""
import os, shutil, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

# Nothing here is a Kat-created child: every probe must read
# dead and no syscall may reach the OS. Sig 0 is the existence
# probe, so even these "harmless" calls returned true before.
# The sigIgnore values truncate to SIGTERM (15) if the range
# check is missing -- the spawned shell would then inherit
# ignored TERM and exit 0 instead of dying by the signal.
# TERM, not HUP: a nohup'd test runner ignores SIGHUP and
# children inherit that, which made this test read exit 0
# under `nohup make gate` (slice 48 gate rerun).
BOGUS = """fn main() {
    println(killPid(1, 0))
    println(killPid(-1, 0))
    println(killPid(0, 0))
    println(killPid(pid(), 0))
    println(killPid(4294967297, 0))
    println(killPid(999999, 9))
    println(waitPid(-1))
    println(waitPid(0))
    println(waitPid(1))
    println(waitPid(pid()))
    println(waitPid(4294967297))
    sigIgnore(4294967311)
    sigIgnore(-4294967281)
    sigIgnore(0)
    val sh = spawn("kill -TERM $$")
    println(waitPid(sh))
    println("survived")
}
"""
BOGUS_EXPECTED = "false\n" * 6 + "-1\n" * 6 + "survived\n"

# Real children: waitPid(-1) must not steal a live child,
# out-of-range/truncating signals must not reach it, kill +
# wait works, and the reaped pid reads dead afterwards.
REAL = """fn main() {
    val sp = spawn("exit 3")
    println(sp > 0)
    println(waitPid(sp))
    println(waitPid(sp))
    println(killPid(sp, 0))
    val sl = spawn("sleep 5")
    println(sl > 0)
    println(waitPid(-1))
    println(waitPid(0))
    println(killPid(sl, 4294967297))
    println(killPid(sl, -1))
    println(killPid(sl, 65))
    println(killPid(sl, 0))
    println(killPid(sl, 9))
    println(waitPid(sl))
    println(waitPid(sl))
    println(killPid(sl, 9))
    println("done")
}
"""
REAL_EXPECTED = ("true\n3\n-1\nfalse\ntrue\n-1\n-1\nfalse\nfalse\n"
                 "false\ntrue\ntrue\n-1\n-1\nfalse\ndone\n")

# reap() untracks what it reaps: the pid reads dead after.
REAP = """fn main() {
    val sp = spawn("exit 0")
    var n = 0
    var tries = 0
    while n == 0 && tries < 200 {
        n = reap()
        if n == 0 { sleepMs(10) }
        tries += 1
    }
    println(n)
    println(waitPid(sp))
    println(killPid(sp, 0))
    println(reap())
}
"""
REAP_EXPECTED = "1\n-1\nfalse\n0\n"

# The fork child inherits the registry copy but its siblings
# are not its children: killPid/waitPid on the sibling must
# read dead in the child (exit 7), while the parent still
# owns both. The child also allocates (#nonstrict GC/atfork)
# before exiting.
FORK_CHILD = """fn main() {
    val sib = spawn("sleep 5")
    val kid = fork()
    if kid == 0 {
        var s = ""
        for i in 0..100 { s = s + "x" }
        if killPid(sib, 0) { exit(3) }
        if waitPid(sib) != -1 { exit(4) }
        if len(s) != 100 { exit(5) }
        exit(7)
    }
    println(kid > 0)
    println(waitPid(kid))
    println(killPid(sib, 0))
    println(killPid(sib, 9))
    println(waitPid(sib))
    println("fork-done")
}
"""
FORK_CHILD_EXPECTED = "true\n7\ntrue\ntrue\n-1\nfork-done\n"

# Registry growth + tombstone reuse: many short-lived children.
CHURN = """fn main() {
    var ok = 0
    for _i in 0..100 {
        val sp = spawn("exit 0")
        if waitPid(sp) == 0 { ok += 1 }
        if killPid(sp, 0) { ok += 1000 }
    }
    println(ok)
    var pids: Vec<i64> = Vec.new()
    for _i in 0..50 { pids.push(spawn("sleep 5")) }
    var alive = 0
    for p in pids { if killPid(p, 0) { alive += 1 } }
    println(alive)
    for p in pids { killPid(p, 9) }
    var waited = 0
    for p in pids { if waitPid(p) == -1 { waited += 1 } }
    println(waited)
    println("churn-done")
}
"""
CHURN_EXPECTED = "100\n50\n50\nchurn-done\n"


def build_and_run(src, target):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as f:
            f.write(src)
        exe = os.path.join(td, "prog")
        args = ["build", path, "-o", exe]
        if target:
            args += ["--target", target]
        r = subprocess.run(KATC + args, capture_output=True,
                           text=True, timeout=120, cwd=td)
        if r.returncode != 0:
            return r
        return subprocess.run([exe], capture_output=True, text=True,
                              timeout=60, cwd=td,
                              stdin=subprocess.DEVNULL)


class PidHandles(unittest.TestCase):
    def run_all(self, body, expected):
        for mode in ("#strict", "#nonstrict"):
            for target in (None, "llvm"):
                with self.subTest(mode=mode, target=target or "c99"):
                    r = build_and_run(mode + "\n" + body, target)
                    self.assertEqual(r.returncode, 0,
                                     r.stdout + r.stderr)
                    self.assertEqual(r.stdout, expected)

    def test_bogus_and_foreign_pids(self):
        self.run_all(BOGUS, BOGUS_EXPECTED)

    def test_real_children_and_stale_pid(self):
        self.run_all(REAL, REAL_EXPECTED)

    def test_reap_untracks(self):
        self.run_all(REAP, REAP_EXPECTED)

    def test_fork_child_clears_siblings(self):
        self.run_all(FORK_CHILD, FORK_CHILD_EXPECTED)

    def test_registry_churn(self):
        self.run_all(CHURN, CHURN_EXPECTED)

    @unittest.skipUnless(shutil.which("gcc") or shutil.which("cc"),
                         "no C compiler for sanitizer gate")
    def test_asan_ubsan_leak_clean(self):
        # The fork child frees the inherited registry table;
        # orphaning it leaked and LeakSanitizer rewrote the
        # child's exit(7) to 1.
        for body, expected in ((REAL, REAL_EXPECTED),
                               (FORK_CHILD, FORK_CHILD_EXPECTED)):
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "prog.kat")
                with open(path, "w", encoding="utf-8") as f:
                    f.write("#strict\n" + body)
                c = os.path.join(td, "prog.c")
                r = subprocess.run(
                    KATC + ["build", path, "--emit-c", c,
                            "-o", os.path.join(td, "prog")],
                    capture_output=True, text=True, timeout=120)
                self.assertEqual(r.returncode, 0, r.stderr)
                exe = os.path.join(td, "prog-asan")
                cc = shutil.which("gcc") or shutil.which("cc")
                r = subprocess.run(
                    [cc, "-std=c99", "-Wall", "-Wextra", "-Werror",
                     "-fsanitize=address,undefined",
                     "-fno-sanitize-recover=all",
                     "-g", c, "-o", exe, "-lm", "-lpthread", "-ldl"],
                    capture_output=True, text=True, timeout=120)
                self.assertEqual(r.returncode, 0, r.stderr)
                env = dict(os.environ, ASAN_OPTIONS="detect_leaks=1")
                r = subprocess.run([exe], capture_output=True,
                                   text=True, timeout=60, env=env,
                                   stdin=subprocess.DEVNULL)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertEqual(r.stdout, expected)
                self.assertEqual(r.stderr, "")


if __name__ == "__main__":
    unittest.main()
