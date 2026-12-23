#!/usr/bin/env python3
"""GC bench: string churn in #nonstrict (mark-sweep GC) vs #strict
(ownership, no GC — allocations are never collected in the prototype,
so RSS grows). Reports wall time and peak RSS via wait4/ru_maxrss."""
import os, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]
CHURN = """
fn main() {
    var s: str = "";
    for i in 0..300000 {
        s = "item-" + strOf(i) + "-padding-padding-padding-padding";
    }
    println(s);
}
"""

def build_and_measure(directive, td):
    src = os.path.join(td, directive[1:] + ".kat")
    exe = os.path.join(td, directive[1:])
    with open(src, "w") as f: f.write(directive + "\n" + CHURN)
    subprocess.run(KATC + ["build", src, "-o", exe], check=True,
                   capture_output=True, text=True)
    best, rss_kb, out = None, 0, ""
    for _ in range(3):
        t0 = time.perf_counter()
        pid = os.fork()
        if pid == 0:
            devnull = os.open(os.devnull, os.O_WRONLY)
            os.dup2(devnull, 1)
            os.execv(exe, [exe])
        _, status, ru = os.wait4(pid, 0)
        dt = time.perf_counter() - t0
        assert os.WEXITSTATUS(status) == 0
        best = dt if best is None else min(best, dt)
        rss_kb = max(rss_kb, ru.ru_maxrss)  # KiB on Linux
    out = subprocess.run([exe], capture_output=True, text=True).stdout.strip()
    return best * 1000, rss_kb / 1024, out

if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as td:
        for directive, label in (("#nonstrict", "nonstrict (GC)"),
                                 ("#strict", "strict (no GC)")):
            ms, mb, out = build_and_measure(directive, td)
            print(f"{label:16} {ms:8.1f} ms   peak RSS {mb:7.1f} MiB   {out}")
