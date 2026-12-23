"""Binary buffers / fdPoll2 / fork / chr — tunnel-grade stdlib."""
import os, subprocess, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = ["python3", os.path.join(ROOT, "katc.py")]

SRC = r'''
#nonstrict
fn main() {
    val srv: i64 = tcpListen(0);
    val port: i64 = tcpPort(srv);
    val pid: i64 = fork();
    if pid == 0 {
        val c: i64 = tcpAccept(srv);
        val nb: bool = fdNb(c, true);
        val b: i64 = bufNew(65536);
        var total: i64 = 0;
        var go: bool = true;
        while go {
            val mask: i64 = fdPoll2(c, -1, 0, 5000);
            if mask == 0 { go = false; }
            val n: i64 = bufRecv(c, b);
            if n == 0 { go = false; } else if n > 0 {
                total += n;
                var off: i64 = 0;
                while off < n {
                    val sent: i64 = bufSendPart(c, b, off, n - off);
                    if sent > 0 { off += sent; }
                    if sent == -2 { sleepMs(1); }
                    if sent == -1 { off = n; go = false; }
                }
            }
        }
        println("echoed {total}");
        exit(0);
    }
    val fd: i64 = tcpConnect("127.0.0.1", port);
    val b: i64 = bufNew(65536);
    var i: i64 = 0;
    while i < 65536 { bufSet(b, i, i % 256); i += 1; }
    val ok: bool = bufSend(fd, b, 65536);
    var got: i64 = 0;
    var bad: i64 = 0;
    while got < 65536 {
        val n: i64 = bufRecv(fd, b);
        if n <= 0 { got = 999999; } else {
            var j: i64 = 0;
            while j < n {
                if bufGet(b, j) != (got + j) % 256 { bad += 1; }
                j += 1;
            }
            got += n;
        }
    }
    val ch: str = chr(65);
    val by: i64 = byteAt("Az", 1);
    val cp: i64 = bufCap(b);
    println("sent={ok} got={got} bad={bad} chr={ch} byte={by} cap={cp}");
    tcpClose(fd);
    val rc: i64 = waitPid(pid);
    val rp: bool = rssKb() > 0;
    println("rc={rc} rss_pos={rp}");
}
'''

class TunnelStdlib(unittest.TestCase):
    def test_binary_echo_fork_poll(self):
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "t.kat")
            exe = os.path.join(td, "t")
            with open(src, "w") as f:
                f.write(SRC)
            r = subprocess.run(KATC + ["build", src, "-o", exe],
                               capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run([exe], capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("echoed 65536", r.stdout)
            self.assertIn("sent=true got=65536 bad=0 chr=A byte=122 cap=65536",
                          r.stdout)
            self.assertIn("rc=0 rss_pos=true", r.stdout)

if __name__ == "__main__":
    unittest.main()
