import os
import pathlib
import signal
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent


def big_source(path, n=20000):
    # fmt output far larger than a pipe buffer, so closing the read
    # end mid-write reliably breaks the pipe.
    lines = ["#strict"]
    lines += [f"fn f{i}() -> i64 {{ return {i} }}" for i in range(n)]
    lines.append("fn main() { println(f0()) }")
    path.write_text("\n".join(lines) + "\n")


def warn_source(path, n=3000):
    lines = ["#strict", "fn main() {"]
    lines += [f"  val unused{i}: i64 = {i}" for i in range(n)]
    lines.append("}")
    path.write_text("\n".join(lines) + "\n")


@unittest.skipUnless(hasattr(signal, "SIGPIPE"), "needs SIGPIPE")
class BrokenPipeTest(unittest.TestCase):
    # Regression: `katc fmt big.kat | head` died with a raw Python
    # BrokenPipeError traceback (rc 1, or 120 from the shutdown
    # flush) instead of dying quietly on SIGPIPE like other Unix
    # tools. Same for warnings on stderr and through the kat wrapper.

    def run_closed_pipe(self, argv, stream):
        kw = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE,
              "text": True}
        p = subprocess.Popen(argv, **kw)
        pipe = p.stdout if stream == "stdout" else p.stderr
        first = pipe.readline()
        self.assertTrue(first)
        pipe.close()
        other = p.stderr if stream == "stdout" else p.stdout
        rest = other.read()
        other.close()
        rc = p.wait(timeout=60)
        return rc, rest

    def test_fmt_stdout_broken_pipe(self):
        with tempfile.TemporaryDirectory() as td:
            src = pathlib.Path(td) / "big.kat"
            big_source(src)
            rc, err = self.run_closed_pipe(
                [sys.executable, str(ROOT / "katc.py"), "fmt", str(src)],
                "stdout")
            self.assertEqual(rc, -signal.SIGPIPE)
            self.assertNotIn("Traceback", err)
            self.assertNotIn("BrokenPipeError", err)

    def test_check_warnings_stderr_broken_pipe(self):
        with tempfile.TemporaryDirectory() as td:
            src = pathlib.Path(td) / "warn.kat"
            warn_source(src)
            rc, out = self.run_closed_pipe(
                [sys.executable, str(ROOT / "katc.py"), "check", str(src)],
                "stderr")
            self.assertEqual(rc, -signal.SIGPIPE)
            self.assertNotIn("Traceback", out)

    def test_kat_wrapper_broken_pipe(self):
        with tempfile.TemporaryDirectory() as td:
            src = pathlib.Path(td) / "big.kat"
            big_source(src)
            rc, err = self.run_closed_pipe(
                [sys.executable, str(ROOT / "kat"), "fmt", str(src)],
                "stdout")
            self.assertEqual(rc, -signal.SIGPIPE)
            self.assertNotIn("Traceback", err)


@unittest.skipUnless(os.name == "posix", "needs POSIX signals")
class SignalExitTest(unittest.TestCase):
    # Regression: a program killed by a signal under `katc run` /
    # `kat run` exited 256-N (SIGSEGV -> 245) because the child's
    # negative returncode went straight into sys.exit. The wrapper
    # must die by the same signal; plain exit codes pass through.

    SIG_SRC = ("#strict\n"
               "extern fn getpid() -> i64\n"
               "extern fn kill(pid: i64, sig: i64) -> i64\n"
               "fn main() {\n"
               "  val r = kill(getpid(), 11)\n"
               "  println(r)\n"
               "}\n")
    EXIT_SRC = ("#strict\n"
                'extern "exit" fn katExit(code: i64) -> i64\n'
                "fn main() {\n"
                "  val r = katExit(3)\n"
                "  println(r)\n"
                "}\n")

    def run_src(self, prog, src_text):
        with tempfile.TemporaryDirectory() as td:
            src = pathlib.Path(td) / "prog.kat"
            src.write_text(src_text)
            return subprocess.run(
                [sys.executable, str(ROOT / prog), "run", str(src)],
                capture_output=True, text=True, timeout=120)

    def test_katc_run_signal_death(self):
        r = self.run_src("katc.py", self.SIG_SRC)
        self.assertEqual(r.returncode, -signal.SIGSEGV)
        self.assertNotIn("Traceback", r.stderr)

    def test_kat_run_signal_death(self):
        r = self.run_src("kat", self.SIG_SRC)
        self.assertEqual(r.returncode, -signal.SIGSEGV)
        self.assertNotIn("Traceback", r.stderr)

    def test_plain_exit_code_passes_through(self):
        for prog in ("katc.py", "kat"):
            r = self.run_src(prog, self.EXIT_SRC)
            self.assertEqual(r.returncode, 3, prog)


if __name__ == "__main__":
    unittest.main()
