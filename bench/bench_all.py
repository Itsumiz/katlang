#!/usr/bin/env python3
"""Kat vs C vs C++ vs Rust vs Go: fib / loop / alloc, honestly.

Methodology (see bench/BENCHMARKS.md for the audit this came from):
- Every source in bench/ uses i64/int64_t/int64 everywhere; no i32 anywhere.
- Backends are explicit columns, never silently picked: Kat is built with
  BOTH gcc and clang when available (KAT_CC), C with both, C++ with
  whichever of g++/clang++ exists (labelled), because fib/loop results
  differ ~2x / ~500x by C backend alone. A single "kat" number without a
  backend name is meaningless.
- Flags: C/C++/Kat-backend `-O3 -march=native -flto -s
  -ffunction-sections -Wl,--gc-sections` (Kat via katc.py's own default
  native flags, which are exactly that plus -std=gnu99 -Wall -Wextra
  -fdata-sections -lm -pthread). Rust `-O -C overflow-checks=off
  -C target-cpu=native -C lto=fat -C strip=symbols` (overflow-checks is
  spelled out even though `-O` already implies it: the fib binary is
  byte-identical with and without the flag). Go `go build -trimpath
  -ldflags="-s -w"` so its size column is stripped like everyone else's.
- Timing: 1 warmup round, then BENCH_ROUNDS (default 11) rounds with the
  column order rotated every round (interleaved, so a load spike during
  one column's block cannot bias that column). Reports best AND median
  wall time (process spawn + run + print), binary size, peak RSS
  (wait4 ru_maxrss). Every run's first stdout line is checked against
  the known-correct result; any mismatch aborts.
- Prints toolchain versions, CPU, load average before/after, and every
  build command, so a published table can be reproduced or refuted.
Skips toolchains that are not installed, and says so.
"""
import os, platform, shutil, statistics, subprocess, sys, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BENCH = os.path.join(ROOT, "bench")
OUT = os.path.join(BENCH, "out")
os.makedirs(OUT, exist_ok=True)
BENCHES = ["fib", "loop", "alloc"]
EXPECTED = {"fib": "9227465", "loop": "1884806713", "alloc": "2088890"}
ROUNDS = int(os.environ.get("BENCH_ROUNDS", "11"))
C_FLAGS = ["-O3", "-march=native", "-flto", "-s",
           "-ffunction-sections", "-Wl,--gc-sections"]
RUST_FLAGS = ["-O", "-C", "overflow-checks=off", "-C", "target-cpu=native",
              "-C", "lto=fat", "-C", "strip=symbols"]


def find(*names):
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    return None


def version(cmd):
    try:
        r = subprocess.run(cmd + ["--version"], capture_output=True, text=True)
        return (r.stdout or r.stderr).strip().splitlines()[0]
    except Exception:
        return "?"


def build(cmd, env=None):
    print("  $", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True, capture_output=True, text=True, env=env)


def build_all():
    bins = {}  # (bench, label) -> path
    gcc, clang = find("gcc"), find("clang")
    cxx = find("g++", "clang++")
    rustc = find("rustc") or (os.path.expanduser("~/.cargo/bin/rustc")
                              if os.path.exists(os.path.expanduser("~/.cargo/bin/rustc")) else None)
    go = find("go") or next((p for p in ("/tmp/gotc/go/bin/go",
                                         "/usr/local/go/bin/go",
                                         os.path.expanduser(
                                             "~/workspace/tools/"
                                             "go-toolchain/bin/go"))
                             if os.path.exists(p)), None)
    print("toolchains:")
    for name, path in [("gcc", gcc), ("clang", clang), ("c++", cxx),
                       ("rustc", rustc), ("go", go)]:
        if path:
            v = subprocess.run([path, "version"], capture_output=True, text=True).stdout.strip() \
                if name == "go" else version([path])
            print(f"  {name}: {path}  {v}")
        else:
            print(f"  {name}: NOT FOUND (column skipped)")
    print("builds:")
    for b in BENCHES:
        for cc_name, cc in [("gcc", gcc), ("clang", clang)]:
            if not cc:
                continue
            p = os.path.join(OUT, f"{b}_kat-{cc_name}")
            build([sys.executable, f"{ROOT}/katc.py", "build",
                   f"{BENCH}/{b}.kat", "-o", p],
                  env={**os.environ, "KAT_CC": cc_name})
            bins[(b, f"kat-{cc_name}")] = p
            p = os.path.join(OUT, f"{b}_c-{cc_name}")
            build([cc] + C_FLAGS + [f"{BENCH}/{b}.c", "-o", p])
            bins[(b, f"c-{cc_name}")] = p
        if clang:
            # Perf loop 2026-12-23: the LLVM backend is a named
            # column too (it was missing; its numbers were only
            # ever measured by hand). katc's LLVM link now uses
            # the same -O3 -march=native -flto --gc-sections
            # flags as the C path.
            p = os.path.join(OUT, f"{b}_kat-llvm")
            build([sys.executable, f"{ROOT}/katc.py", "build",
                   f"{BENCH}/{b}.kat", "--target", "llvm",
                   "-o", p],
                  env={**os.environ, "KAT_CC": "clang"})
            bins[(b, "kat-llvm")] = p
        if cxx:
            label = "cpp-" + os.path.basename(cxx)
            p = os.path.join(OUT, f"{b}_{label}")
            build([cxx] + C_FLAGS + [f"{BENCH}/{b}.cpp", "-o", p])
            bins[(b, label)] = p
        if rustc:
            p = os.path.join(OUT, f"{b}_rust")
            build([rustc] + RUST_FLAGS + [f"{BENCH}/{b}.rs", "-o", p])
            bins[(b, "rust")] = p
        if go:
            p = os.path.join(OUT, f"{b}_go")
            build([go, "build", "-trimpath", "-ldflags=-s -w",
                   "-o", p, f"{BENCH}/{b}.go"])
            bins[(b, "go")] = p
    for cc_name, cc in [("gcc", gcc), ("clang", clang)]:
        if not cc:
            continue
        p = os.path.join(OUT, f"alloc_kat-gc-{cc_name}")
        build([sys.executable, f"{ROOT}/katc.py", "build",
               f"{BENCH}/alloc_nonstrict.kat", "-o", p],
              env={**os.environ, "KAT_CC": cc_name})
        bins[("alloc", f"kat-gc-{cc_name}")] = p
    if clang:
        p = os.path.join(OUT, "alloc_kat-gc-llvm")
        build([sys.executable, f"{ROOT}/katc.py", "build",
               f"{BENCH}/alloc_nonstrict.kat", "--target",
               "llvm", "-o", p],
              env={**os.environ, "KAT_CC": "clang"})
        bins[("alloc", "kat-gc-llvm")] = p
    return bins


def run_once(path):
    """Returns (seconds, peak_rss_kb, stdout)."""
    rfd, wfd = os.pipe()
    t = time.perf_counter()
    pid = os.fork()
    if pid == 0:
        os.dup2(wfd, 1)
        os.close(rfd); os.close(wfd)
        os.execv(path, [path])
    os.close(wfd)
    out = b""
    while True:
        chunk = os.read(rfd, 4096)
        if not chunk:
            break
        out += chunk
    os.close(rfd)
    _, status, ru = os.wait4(pid, 0)
    dt = time.perf_counter() - t
    assert os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0, path
    return dt, ru.ru_maxrss, out.decode().strip()


def cpu_model():
    try:
        for line in open("/proc/cpuinfo"):
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or "?"


def main():
    print(f"machine: {cpu_model()} | {os.cpu_count()} cpus | "
          f"{platform.system()} {platform.release()} {platform.machine()}")
    print(f"loadavg before: {os.getloadavg()}")
    bins = build_all()
    order = ["kat-gcc", "kat-clang", "kat-llvm", "kat-gc-gcc",
             "kat-gc-clang", "kat-gc-llvm",
             "c-gcc", "c-clang", "cpp-g++", "cpp-clang++", "rust", "go"]
    for b in BENCHES:
        labels = [l for l in order if (b, l) in bins]
        times = {l: [] for l in labels}
        rss = {l: 0 for l in labels}
        for rnd in range(ROUNDS + 1):  # round 0 = warmup, discarded
            rotated = labels[rnd % len(labels):] + labels[:rnd % len(labels)]
            for label in rotated:
                dt, peak, out = run_once(bins[(b, label)])
                got = out.splitlines()[0] if out else ""
                assert got == EXPECTED[b], \
                    f"{b}/{label}: result {got!r} != expected {EXPECTED[b]!r}"
                if rnd:
                    times[label].append(dt * 1000)
                    rss[label] = max(rss[label], peak)
        print(f"\n== {b} ==  (best/median of {ROUNDS} interleaved rounds, "
              f"result {EXPECTED[b]} verified every run)")
        print(f"{'lang':14} {'best ms':>9} {'median ms':>10} "
              f"{'size KiB':>9} {'peakRSS KiB':>12}")
        for label in labels:
            ts = times[label]
            print(f"{label:14} {min(ts):9.2f} {statistics.median(ts):10.2f} "
                  f"{os.path.getsize(bins[(b, label)]) / 1024:9.1f} "
                  f"{rss[label]:12d}")
    print(f"\nloadavg after: {os.getloadavg()}")


if __name__ == "__main__":
    main()
