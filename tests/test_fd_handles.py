#!/usr/bin/env python3
"""Slice 42: validated socket/fd handles, both backends.

A socket handle is a raw i64 fd. Before this slice every
fd-taking builtin trusted it: tcpClose(1) closed stdout,
tcpSend(1, ...) wrote to it, fdShutdown(0, ...) shut down
stdin, and a double-close could close an unrelated fd the OS
had since reused the number for. Now only sockets Kat itself
created (tcpConnect/tcpListen/tcpAccept/udpBind/udpConnect)
are operable; bogus, stdio and already-closed handles are
no-ops with default returns, and close untracks first so
exactly one close reaches the OS. Real loopback TCP/UDP must
keep working byte-identically on C99/LLVM x #strict/#nonstrict.
"""
import os, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

BOGUS = """fn main() {
    println(tcpSend(1, "INJECTED\\n"))
    println(tcpSend(2, "INJECTED\\n"))
    println(len(tcpRecv(0, 16)))
    println(tcpPort(0))
    println(tcpPort(1))
    println(tcpAccept(0))
    println(udpSendTo(1, "127.0.0.1", 9, "x"))
    println(len(udpRecvFrom(0, 16)))
    println(udpFromPort())
    val b = bufNew(16)
    println(bufRecv(0, b))
    println(bufSend(1, b, 1))
    println(bufSendPart(1, b, 0, 1))
    println(bufUdpRecv(0, b))
    println(bufUdpSendTo(1, b, 1, "127.0.0.1", 9))
    bufFree(b)
    println(fdPoll(0, 1, 0))
    println(fdPoll2(0, 2, 3, 0))
    println(fdNb(0, true))
    println(fdNodelay(1))
    println(fdShutdown(0, 2))
    println(fdShutdown(12345, 2))
    fdClose(0)
    fdClose(1)
    tcpClose(2)
    tcpClose(-1)
    fdClose(12345)
    println("stdio-survived")
}
"""
BOGUS_EXPECTED = ("false\nfalse\n0\n-1\n-1\n-1\nfalse\n0\n-1\n"
                  "-1\nfalse\n-1\n-1\nfalse\n0\n0\nfalse\nfalse\n"
                  "false\nfalse\nstdio-survived\n")

# Real sockets still work; double-close is a no-op and the
# closed handle reads dead afterwards; a fresh socket after
# the double-close is unaffected.
REAL = """fn main() {
    val listener = tcpListen(0)
    println(listener >= 0)
    val port = tcpPort(listener)
    println(port > 0)
    val client = tcpConnect("127.0.0.1", port)
    println(client >= 0)
    val server = tcpAccept(listener)
    println(server >= 0)
    println(tcpSend(client, "ping"))
    println(tcpRecv(server, 16))
    println(fdPoll(server, -1, 0))
    println(fdNodelay(client))
    println(fdNb(server, false))
    tcpClose(client)
    tcpClose(client)
    fdClose(client)
    println(tcpSend(client, "again"))
    println(tcpPort(client))
    println(len(tcpRecv(client, 16)))
    println(fdShutdown(client, 2))
    val u1 = udpBind(0)
    val uport = tcpPort(u1)
    println(uport > 0)
    val u2 = udpConnect("127.0.0.1", uport)
    println(udpSendTo(u2, "127.0.0.1", uport, "datagram"))
    println(udpRecvFrom(u1, 64))
    println(udpFromPort() > 0)
    fdClose(u1)
    fdClose(u1)
    println(len(udpRecvFrom(u1, 64)))
    println(udpFromPort())
    tcpClose(server)
    tcpClose(listener)
    fdClose(u2)
    println("done")
}
"""
REAL_EXPECTED = ("true\ntrue\ntrue\ntrue\ntrue\nping\n0\ntrue\n"
                 "true\nfalse\n-1\n0\nfalse\ntrue\ntrue\ndatagram\n"
                 "true\n0\n-1\ndone\n")

# Many live sockets: registry growth + tombstone reuse.
CHURN = """fn main() {
    var fds: Vec<i64> = Vec.new()
    for _i in 0..200 { fds.push(udpBind(0)) }
    var ok = 0
    for f in fds { if tcpPort(f) > 0 { ok += 1 } }
    println(ok)
    for f in fds { fdClose(f) }
    for f in fds { fdClose(f) }
    var dead = 0
    for f in fds { if tcpPort(f) == -1 { dead += 1 } }
    println(dead)
    fds.clear()
    for _i in 0..200 { fds.push(udpBind(0)) }
    var ok2 = 0
    for f in fds { if tcpPort(f) > 0 { ok2 += 1 } }
    println(ok2)
    for f in fds { fdClose(f) }
    println("churn-done")
}
"""
CHURN_EXPECTED = "200\n200\n200\nchurn-done\n"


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


class FdHandles(unittest.TestCase):
    def run_all(self, body, expected):
        for mode in ("#strict", "#nonstrict"):
            for target in (None, "llvm"):
                with self.subTest(mode=mode, target=target or "c99"):
                    r = build_and_run(mode + "\n" + body, target)
                    self.assertEqual(r.returncode, 0,
                                     r.stdout + r.stderr)
                    self.assertEqual(r.stdout, expected)

    def test_bogus_and_stdio_handles(self):
        self.run_all(BOGUS, BOGUS_EXPECTED)

    def test_real_sockets_and_double_close(self):
        self.run_all(REAL, REAL_EXPECTED)

    def test_registry_churn(self):
        self.run_all(CHURN, CHURN_EXPECTED)


if __name__ == "__main__":
    unittest.main()
