#!/usr/bin/env python3
"""fib(35): Kat vs hand-written C vs Python.

Kat and C are built with the SAME backend and the same optimisation
flags (-O3 -march=native -flto -s --gc-sections; katc.py's native
defaults) — the backend is named in the output because gcc and clang
differ ~2x on this bench. Runs are interleaved, best of 7 after a
warmup, and every result is checked. See bench/BENCHMARKS.md.
"""
import os, shutil, subprocess, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FLAGS = ["-O3", "-march=native", "-flto", "-s",
         "-ffunction-sections", "-Wl,--gc-sections"]
cc = os.environ.get("KAT_CC") or ("clang" if shutil.which("clang") else "gcc")
subprocess.run([sys.executable, f"{ROOT}/katc.py", "build", f"{ROOT}/bench/fib.kat",
                "-o", f"{ROOT}/bench/fib_kat"], check=True, capture_output=True,
               env={**os.environ, "KAT_CC": cc})
subprocess.run([cc] + FLAGS + [f"{ROOT}/bench/fib.c", "-o", f"{ROOT}/bench/fib_c"],
               check=True)
cmds = [(f"kat  (via {cc} -O3)", [f"{ROOT}/bench/fib_kat"]),
        (f"C    (hand, {cc} -O3)", [f"{ROOT}/bench/fib_c"]),
        ("python3", [sys.executable, f"{ROOT}/bench/fib.py"])]
best = {name: None for name, _ in cmds}
for rnd in range(8):  # round 0 warmup; python only timed once (slow)
    for name, cmd in cmds:
        if "python" in name and rnd not in (0, 1):
            continue
        t = time.perf_counter()
        r = subprocess.run(cmd, capture_output=True, text=True)
        dt = time.perf_counter() - t
        assert r.stdout.strip() == "9227465", (name, r.stdout)
        if rnd:
            best[name] = dt if best[name] is None else min(best[name], dt)
for name, _ in cmds:
    print(f"{name}: {best[name]*1000:9.1f} ms   result=9227465")
