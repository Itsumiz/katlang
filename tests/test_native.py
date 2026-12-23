#!/usr/bin/env python3
"""Native stdlib tests: args/env/file/time/process/TCP, cross targets, WASM stubs.
python3 -m unittest tests.test_native -v  (from repo root)
"""
import os, socket, subprocess, sys, tempfile, threading, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

def build_src(src, td, target="native", extra=None):
    path = os.path.join(td, "prog.kat")
    with open(path, "w", encoding="utf-8") as f: f.write(src)
    out = os.path.join(td, "prog")
    cmd = KATC + ["build", path, "-o", out, "--target", target] + (extra or [])
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    return r, out

class NativeStdlib(unittest.TestCase):
    def test_native_example(self):
        with tempfile.TemporaryDirectory() as td:
            r = subprocess.run(
                KATC + ["run", os.path.join(ROOT, "examples", "native.kat"),
                        "--", "hello"],
                capture_output=True, text=True, timeout=60, cwd=td)
            self.assertEqual(r.returncode, 0, r.stderr)
            for needle in ("os = ", "args = 2", "arg1 = hello",
                           "write = true", "exists = true",
                           "contains Kat = true", "upper = KAT",
                           "delete = true", "slept = true", "parse = 43"):
                self.assertIn(needle, r.stdout)
            self.assertFalse(os.path.exists(
                os.path.join(td, "kat-native-demo.txt")))

    def test_args_env_exit_exec_readline(self):
        src = """#strict
fn main() {
    val set_ok: bool = envSet("KAT_TEST_VAR", "kat42");
    println(set_ok);
    println(envGet("KAT_TEST_VAR") else "missing");
    println(envHas("KAT_TEST_MISSING_XYZ"));
    val line: str = readLine();
    println(line);
    val rc: i64 = exec("true");
    println(rc);
    eprintln("to stderr");
    if argCount() > 1 {
        exit(parseI64(arg(1)));
    }
}
"""
        with tempfile.TemporaryDirectory() as td:
            r, exe = build_src(src, td)
            self.assertEqual(r.returncode, 0, r.stderr)
            run = subprocess.run([exe, "7"], input="hello stdin\n",
                                 capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 7)
            self.assertIn("kat42", run.stdout)
            self.assertIn("hello stdin", run.stdout)
            self.assertIn("to stderr", run.stderr)

    def test_string_helpers(self):
        src = """#strict
fn main() {
    println(startsWith("katlang", "kat"));
    println(endsWith("katlang", "lang"));
    println(substring("katlang", 3, 4));
    println(toLower("KAT"));
    println(parseF64("2.5") * 2.0);
    val r: i64 = randomI64(5, 5);
    println(r);
}
"""
        with tempfile.TemporaryDirectory() as td:
            r, exe = build_src(src, td)
            self.assertEqual(r.returncode, 0, r.stderr)
            run = subprocess.run([exe], capture_output=True, text=True, timeout=30)
            self.assertEqual(run.stdout.splitlines(),
                             ["true", "true", "lang", "kat", "5.0", "5"])

    def test_tcp_client_and_server(self):
        client = """#strict
fn main() {
    val fd: i64 = tcpConnect("127.0.0.1", parseI64(arg(1)));
    println(fd >= 0);
    val sent: bool = tcpSend(fd, "ping from kat");
    println(sent);
    println(tcpRecv(fd, 4096));
    tcpClose(fd);
}
"""
        server = """#strict
fn main() {
    val srv: i64 = tcpListen(0);
    println(tcpPort(srv));
    val c: i64 = tcpAccept(srv);
    eprintln(tcpRecv(c, 4096));
    val ok: bool = tcpSend(c, "pong from kat");
    println(ok);
    tcpClose(c);
    tcpClose(srv);
}
"""
        with tempfile.TemporaryDirectory() as td:
            r, exe = build_src(client, td)
            self.assertEqual(r.returncode, 0, r.stderr)
            srv = socket.socket(); srv.bind(("127.0.0.1", 0)); srv.listen(1)
            got = []
            def serve():
                c, _ = srv.accept()
                got.append(c.recv(4096).decode())
                c.sendall(b"pong from python"); c.close(); srv.close()
            t = threading.Thread(target=serve); t.start()
            run = subprocess.run([exe, str(srv.getsockname()[1])],
                                 capture_output=True, text=True, timeout=30)
            t.join(timeout=10)
            self.assertEqual(got, ["ping from kat"])
            self.assertEqual(run.stdout.splitlines(),
                             ["true", "true", "pong from python"])
            # Kat as server, Python as client
            r, exe = build_src(server, td)
            self.assertEqual(r.returncode, 0, r.stderr)
            proc = subprocess.Popen([exe], stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True)
            port = int(proc.stdout.readline().strip())
            with socket.create_connection(("127.0.0.1", port), timeout=10) as c:
                c.sendall(b"ping from python")
                self.assertEqual(c.recv(4096).decode(), "pong from kat")
            out, err = proc.communicate(timeout=10)
            self.assertIn("ping from python", err)
            self.assertEqual(proc.returncode, 0)

    def test_binary_has_no_python(self):
        with tempfile.TemporaryDirectory() as td:
            r, exe = build_src('#strict\nfn main() { println("hi"); }\n', td)
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(exe, "rb") as f: blob = f.read()
            self.assertNotIn(b"libpython", blob.lower())
            run = subprocess.run([exe], capture_output=True, text=True, timeout=30)
            self.assertEqual(run.stdout.strip(), "hi")

    def test_targets_list_and_unknown(self):
        r = subprocess.run(KATC + ["targets"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)
        for name in ("linux", "linux-arm64", "macos", "windows", "wasm"):
            self.assertIn(name, r.stdout)
        with tempfile.TemporaryDirectory() as td:
            r, _ = build_src('#strict\nfn main() { println(1); }\n', td,
                             target="plan9")
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("unknown target", r.stderr)

    def test_wasm_native_stubs_compile(self):
        with tempfile.TemporaryDirectory() as td:
            src_path = os.path.join(ROOT, "examples", "native.kat")
            out = os.path.join(td, "native.wasm")
            r = subprocess.run(KATC + ["build", src_path, "--target", "wasm",
                                       "-o", out],
                               capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(os.path.getsize(out) > 0)

    def test_udp_datagrams(self):
        # Slice 40: UDP bind/sendTo/recvFrom with last-sender
        # host/port, connected udpConnect, binary buf datagrams.
        src = """#strict
fn main() {
    val srv: i64 = udpBind(0);
    val port: i64 = tcpPort(srv);
    println(port > 0);
    val cli: i64 = udpBind(0);
    println(udpSendTo(cli, "127.0.0.1", port, "ping-udp"));
    println(udpRecvFrom(srv, 4096));
    println(udpFromHost());
    println(udpFromPort() == tcpPort(cli));
    println(udpSendTo(srv, udpFromHost(), udpFromPort(), "pong-udp"));
    println(udpRecvFrom(cli, 4096));
    val conn: i64 = udpConnect("127.0.0.1", port);
    println(tcpSend(conn, "via-connect"));
    println(udpRecvFrom(srv, 4096));
    println(udpBind(-1));
    fdClose(conn);
    fdClose(cli);
    fdClose(srv);
    println(allocLive());
}
"""
        with tempfile.TemporaryDirectory() as td:
            r, exe = build_src(src, td)
            self.assertEqual(r.returncode, 0, r.stderr)
            run = subprocess.run([exe], capture_output=True,
                                 text=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(
                run.stdout.splitlines(),
                ["true", "true", "ping-udp", "127.0.0.1", "true",
                 "true", "pong-udp", "true", "via-connect", "-1",
                 "0"])

    def test_bad_native_call_is_type_error(self):
        with tempfile.TemporaryDirectory() as td:
            r, _ = build_src('#strict\nfn main() { println(envGet(42)); }\n', td)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("envGet wants str", r.stderr)

if __name__ == "__main__":
    unittest.main()
