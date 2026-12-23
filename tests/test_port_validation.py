#!/usr/bin/env python3
"""Slice 44: validated ports, both backends.

Ports are i64 in Kat but 16-bit on the wire. Before this slice
only udpBind range-checked: tcpListen(65536) silently bound an
ephemeral port, tcpListen(-1) bound 65535, and
tcpConnect(host, realPort + 65536) wrapped and connected to
realPort -- a program could reach a different service than the
one it named. Now every port-taking builtin (tcpConnect,
tcpListen, udpBind, udpConnect, udpSendTo, bufUdpSendTo)
rejects ports outside 0..65535 with its default failure value
(-1 / false) before any syscall or DNS lookup; port 0 stays
legal (ephemeral bind). Real loopback must keep working
byte-identically on C99/LLVM x #strict/#nonstrict.
"""
import os, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

BODY = """fn main() {
    val listener = tcpListen(0)
    println(listener >= 0)
    val port = tcpPort(listener)
    println(port > 0)
    println(tcpListen(65536))
    println(tcpListen(-1))
    println(tcpListen(0 - 65536))
    println(tcpListen(9223372036854775807))
    println(tcpConnect("127.0.0.1", port + 65536))
    println(tcpConnect("127.0.0.1", port - 65536))
    println(tcpConnect("127.0.0.1", -1))
    println(tcpConnect("127.0.0.1", 65536))
    val client = tcpConnect("127.0.0.1", port)
    println(client >= 0)
    val server = tcpAccept(listener)
    println(tcpSend(client, "ping"))
    println(tcpRecv(server, 16))
    println(udpBind(65536))
    println(udpBind(-1))
    val u1 = udpBind(0)
    val uport = tcpPort(u1)
    println(uport > 0)
    println(udpConnect("127.0.0.1", uport + 65536))
    println(udpConnect("127.0.0.1", -1))
    val u2 = udpConnect("127.0.0.1", uport)
    println(u2 >= 0)
    println(udpSendTo(u2, "127.0.0.1", uport + 65536, "wrapped"))
    println(udpSendTo(u2, "127.0.0.1", -1, "wrapped"))
    val b = bufNew(16)
    bufSet(b, 0, 65)
    println(bufUdpSendTo(u2, b, 1, "127.0.0.1", uport + 65536))
    println(bufUdpSendTo(u2, b, 1, "127.0.0.1", -1))
    println(udpSendTo(u2, "127.0.0.1", uport, "datagram"))
    println(udpRecvFrom(u1, 64))
    bufFree(b)
    tcpClose(client)
    tcpClose(server)
    tcpClose(listener)
    fdClose(u1)
    fdClose(u2)
    println("done")
}
"""
EXPECTED = ("true\ntrue\n-1\n-1\n-1\n-1\n-1\n-1\n-1\n-1\n"
            "true\ntrue\nping\n-1\n-1\ntrue\n-1\n-1\ntrue\n"
            "false\nfalse\nfalse\nfalse\ntrue\ndatagram\ndone\n")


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


class PortValidation(unittest.TestCase):
    def test_wrapped_ports_rejected_real_ports_work(self):
        for mode in ("#strict", "#nonstrict"):
            for target in (None, "llvm"):
                with self.subTest(mode=mode, target=target or "c99"):
                    r = build_and_run(mode + "\n" + BODY, target)
                    self.assertEqual(r.returncode, 0,
                                     r.stdout + r.stderr)
                    self.assertEqual(r.stdout, EXPECTED)


if __name__ == "__main__":
    unittest.main()
