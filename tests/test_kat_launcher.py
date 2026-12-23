"""kat launcher: katc loaded as a module (bytecode-cached).

Before: `kat check hello.kat` spawned `python3 katc.py`, which
recompiles ~1MB of Python on every invocation (~300ms). Loading
katc as a module reuses __pycache__ (~60ms, mostly Python startup)
with identical exit codes/output. KAT_LAUNCHER=subprocess is the
opt-out; a missing katc is a pointed error, not a traceback.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def run(args, cwd=ROOT, env=None, inp=None):
    e = dict(os.environ)
    e.setdefault("KAT_DAEMON", "0")  # hermetic unless a test opts in
    e.update(env or {})
    return subprocess.run(args, capture_output=True, text=True,
                          cwd=cwd, env=e, input=inp, timeout=120)


class KatLauncher(unittest.TestCase):
    def test_check_and_version_match_katc(self):
        for args in (["--version"],
                     ["check", "examples/hello.kat"],
                     ["check", "examples/gc.kat"]):
            a = run([sys.executable, os.path.join(ROOT, "kat"), *args])
            b = run([sys.executable, os.path.join(ROOT, "katc.py"),
                     *args])
            self.assertEqual(a.returncode, b.returncode, args)
            self.assertEqual(a.stdout, b.stdout, args)
            self.assertEqual(a.stderr, b.stderr, args)

    def test_error_json_and_stdin_match_katc(self):
        bad = "#strict\nfn main() { println(nope) }\n"
        for args, inp in ((["check", "-", "--json"], bad),
                          (["check", "-"], "#strict\nfn main() {}\n")):
            a = run([sys.executable, os.path.join(ROOT, "kat"), *args],
                    inp=inp)
            b = run([sys.executable, os.path.join(ROOT, "katc.py"),
                     *args], inp=inp)
            self.assertEqual(a.returncode, b.returncode, args)
            self.assertEqual(a.stdout, b.stdout, args)
            self.assertEqual(a.stderr, b.stderr, args)
            self.assertNotIn("Traceback", a.stderr)

    def test_bytecode_cache_written_and_reused(self):
        # Copied layout (kat + katc.py, no __pycache__): first run
        # writes the cache, second run still works off it.
        with tempfile.TemporaryDirectory() as td:
            for name in ("kat", "katc.py"):
                shutil.copy(os.path.join(ROOT, name),
                            os.path.join(td, name))
            src = os.path.join(td, "h.kat")
            with open(src, "w") as f:
                f.write('#strict\nfn main() { println("hi") }\n')
            kat = os.path.join(td, "kat")
            r = run([sys.executable, kat, "check", src], cwd=td)
            self.assertEqual(r.returncode, 0, r.stderr)
            cache = os.path.join(td, "__pycache__")
            self.assertTrue(os.path.isdir(cache))
            self.assertTrue(any(n.startswith("katc")
                                for n in os.listdir(cache)))
            r = run([sys.executable, kat, "run", src], cwd=td)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("hi", r.stdout)

    def test_subprocess_opt_out(self):
        r = run([sys.executable, os.path.join(ROOT, "kat"),
                 "check", "examples/hello.kat"],
                env={"KAT_LAUNCHER": "subprocess"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ok (strict)", r.stdout)

    def test_missing_katc_is_pointed(self):
        with tempfile.TemporaryDirectory() as td:
            shutil.copy(os.path.join(ROOT, "kat"),
                        os.path.join(td, "kat"))
            r = run([sys.executable, os.path.join(td, "kat"),
                     "check", "x.kat"], cwd=td)
            self.assertEqual(r.returncode, 2)
            self.assertIn("katc not found beside kat", r.stderr)
            self.assertNotIn("Traceback", r.stderr)




class KatCheckDaemon(unittest.TestCase):
    """Warm daemon: katc stays loaded, `kat check` answers over a
    Unix socket. First (cold) check spawns it and answers
    in-process; warm checks must match katc.py exactly."""

    def _env(self, td):
        return {"XDG_RUNTIME_DIR": td, "KAT_DAEMON": "1",
                "KAT_DAEMON_IDLE": "3"}

    def _socks(self, td):
        d = os.path.join(td, "kat-daemon")
        return [os.path.join(d, n) for n in os.listdir(d)] \
            if os.path.isdir(d) else []

    def _warm(self, td, args):
        # Cold check spawns the daemon; poll until a socket is
        # accepting by running checks until one is warm-fast is
        # flaky, so just wait for the socket file + a settle run.
        import time
        env = self._env(td)
        r = run([sys.executable, os.path.join(ROOT, "kat"), *args],
                env=env)
        deadline = time.monotonic() + 15
        while not self._socks(td) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(self._socks(td), "daemon socket never appeared")
        time.sleep(0.3)  # daemon binds before listen; settle
        return run([sys.executable, os.path.join(ROOT, "kat"), *args],
                   env=env)

    def test_warm_check_matches_katc(self):
        with tempfile.TemporaryDirectory() as td:
            for args in (["check", "examples/hello.kat"],
                         ["check", "examples/hello.kat", "--json"],
                         ["check", "examples/gc.kat"],
                         ["check", "nope.kat"]):
                a = self._warm(td, args)
                b = run([sys.executable,
                         os.path.join(ROOT, "katc.py"), *args])
                self.assertEqual(a.returncode, b.returncode, args)
                self.assertEqual(a.stdout, b.stdout, args)
                self.assertEqual(a.stderr, b.stderr, args)

    def test_daemon_rereads_edited_file(self):
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "x.kat")
            with open(src, "w") as f:
                f.write("#strict\nfn main() { println(nope) }\n")
            a = self._warm(td, ["check", src])
            self.assertEqual(a.returncode, 1, a.stdout)
            with open(src, "w") as f:
                f.write("#strict\nfn main() { println(1) }\n")
            a = run([sys.executable, os.path.join(ROOT, "kat"),
                     "check", src], env=self._env(td))
            self.assertEqual(a.returncode, 0, a.stderr)

    def test_opt_out_spawns_no_daemon(self):
        with tempfile.TemporaryDirectory() as td:
            r = run([sys.executable, os.path.join(ROOT, "kat"),
                     "check", "examples/hello.kat"],
                    env={"XDG_RUNTIME_DIR": td, "KAT_DAEMON": "0"})
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(self._socks(td), [])

    def test_stale_socket_recovers(self):
        # A leftover socket file with no daemon behind it: the
        # spawned daemon must clear it and serve, not wedge.
        with tempfile.TemporaryDirectory() as td:
            import socket as _s
            d = os.path.join(td, "kat-daemon")
            os.makedirs(d)
            # Plant stale files under every plausible name by
            # first learning the real name from a warm run in a
            # sibling dir is overkill; instead bind+close here
            # using the name the client will compute via a probe
            # run with the daemon disabled is impossible, so use
            # the warm-then-kill path: warm, wait out idle, the
            # socket file is unlinked on clean exit; recreate it
            # as a dead socket file and check again.
            a = self._warm(td, ["check", "examples/hello.kat"])
            self.assertEqual(a.returncode, 0, a.stderr)
            sock = self._socks(td)[0]
            import time
            deadline = time.monotonic() + 15
            while os.path.exists(sock) and time.monotonic() < deadline:
                time.sleep(0.2)
            self.assertFalse(os.path.exists(sock),
                             "daemon did not idle-exit")
            dead = _s.socket(_s.AF_UNIX, _s.SOCK_STREAM)
            dead.bind(sock)
            dead.close()  # file remains, nobody listening
            a = self._warm(td, ["check", "examples/hello.kat"])
            self.assertEqual(a.returncode, 0, a.stderr)
            self.assertIn("ok (strict)", a.stdout)

if __name__ == "__main__":
    unittest.main()
