#!/usr/bin/env python3
"""Slice 45: validated timeouts / recv sizes / misc ranges.

Timeouts and recv sizes are i64 in Kat but int/size_t at the OS
edge. Before this slice fdPoll(fd, -1, 4294967295) truncated
the timeout to -1 -- an infinite wait -- and a timeout of
2^32+1 truncated to 1ms; tcpRecv(fd, i64max) overflowed the
max+1 allocation (OOM panic on C99, segfault on LLVM) before
even checking the fd. Now poll timeouts saturate at INT_MAX
(negative still means wait-forever), recv max caps at 64MiB
with the fd checked before allocating, fdShutdown rejects
how outside 0..2 instead of falling through to SHUT_RDWR,
guiOpen rejects dims outside 1..32767 instead of wrapping to
unsigned, and dateStr/timeStr check localtime failure instead
of reading an uninitialized tm. Real loopback must keep
working byte-identically on C99/LLVM x #strict/#nonstrict.
"""
import os, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

BODY = """fn main() {
    val listener = tcpListen(0)
    val port = tcpPort(listener)
    spawn {
        sleepMs(80)
        val c = tcpConnect("127.0.0.1", port)
        tcpSend(c, "late")
        tcpClose(c)
    }
    println(fdPoll(listener, -1, 4294967297))
    val server = tcpAccept(listener)
    println(tcpRecv(server, 9223372036854775807))
    println(len(tcpRecv(-1, 9223372036854775807)))
    println(len(udpRecvFrom(-1, 9223372036854775807)))
    println(fdPoll(listener, -1, 0))
    println(fdShutdown(server, 99))
    println(fdShutdown(server, -1))
    println(fdShutdown(server, 3))
    println(fdShutdown(server, 2))
    println(guiOpen(0, 100, "x"))
    println(guiOpen(-1, 100, "x"))
    println(guiOpen(100, 32768, "x"))
    println(guiOpen(4294967296, 100, "x"))
    println(len(dateStr(0)))
    println(len(timeStr(0)))
    println(len(dateStr(9223372036854775807)) > 0)
    sleepMs(-5)
    tcpClose(server)
    tcpClose(listener)
    println("done")
}
"""
EXPECTED = ("1\nlate\n0\n0\n0\nfalse\nfalse\nfalse\ntrue\n"
            "false\nfalse\nfalse\nfalse\n10\n8\ntrue\ndone\n")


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


class NumericRanges(unittest.TestCase):
    def test_ranges_validated_real_io_works(self):
        for mode in ("#strict", "#nonstrict"):
            for target in (None, "llvm"):
                with self.subTest(mode=mode, target=target or "c99"):
                    r = build_and_run(mode + "\n" + BODY, target)
                    self.assertEqual(r.returncode, 0,
                                     r.stdout + r.stderr)
                    self.assertEqual(r.stdout, EXPECTED)


if __name__ == "__main__":
    unittest.main()
