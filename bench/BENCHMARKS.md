# Benchmarks — audit and corrected numbers (2026-12-22)

This file exists because the published table (site: fib(35) Kat 22.1 ms,
C++ 23.0, Rust 96.4, Go 104.5; "clang gives 97.3 ms") did not survive
inspection. Rust is **not** 4x slower than C++ on naive recursion, and
Kat/clang is not 97 ms. Below: what was wrong, the exact methodology
now in `bench/bench_all.py`, and corrected numbers — including the
ones where Kat looks worse.

## What was wrong

1. **Mixed, undisclosed backends.** Kat compiles through C, and the C
   backend changes fib by ~2x (gcc 22 ms vs clang 43 ms, see below).
   The old `bench_all.py` silently preferred clang for Kat and C,
   fell back to g++ for C++ (no clang++ here), and printed neither the
   backend nor the commands. The site's Kat number (22.1) is the gcc
   backend; its C++ number is g++; neither was labelled.
2. **Sequential, non-interleaved timing on a contended shared VM.**
   Old script ran all 7 runs of one column, then the next column.
   This box (4 vCPUs) runs other work; load average during the audit
   ranged 1.0–4.6. A load burst during the Rust/Go block inflates
   exactly those columns. That is the whole "Rust 96.4" anomaly:
   reproduced under contention (best-of-11 interleaved during a burst:
   kat-clang 111, rust 169), gone with interleaving + more rounds
   (rust 42.8, kat-clang 43.4 — same as hand C/clang 42.5).
3. **Not overflow checks, not types, not `--release`.** Every source
   in `bench/` already uses i64/int64_t/int64 everywhere. Rust was
   built with `rustc -O`; adding `-C overflow-checks=off` produces a
   **byte-identical** fib binary (md5-checked), and
   `-C opt-level=3 -C codegen-units=1 -C panic=abort` times the same
   (43.2 vs 43.4 best). The flags now spell `overflow-checks=off`
   out anyway so nobody has to take this on faith.
4. **Docstring said best-of-5, code did best-of-7, README said
   best-of-5, site said best-of-7.** Now: 1 warmup + 11 interleaved
   rounds by default (`BENCH_ROUNDS`), best **and** median reported.
5. **Go size was unstripped** (2081 KiB) against stripped everything
   else. Build now uses `-ldflags="-s -w"`.
6. `bench.py` built hand C with plain `-O3` while Kat got
   `-O3 -march=native -flto`. Same backend/flags now, backend named.

## Why gcc fib is 2x clang/Rust (and why that's not a language result)

gcc/g++ partially unroll the recursion (fib inlined into itself one
level, one branch turned into a loop — visible in `objdump -d` of
`fib_cpp-g++`); clang and rustc emit straightforward recursion.
Scaling check (fib 30/35/38, best ms): gcc 2.9/21.5/91.0,
clang 4.5/43.2/174.4, rust 4.8/42.3/175.2 — exponential in all three,
so no closed-form/constant-folding cheat; gcc just generates better
code for this shape. Kat inherits whichever backend you pick, exactly
like hand-written C does (kat-gcc 22.1 ≈ c-gcc 21.5 ≈ cpp-g++ 21.3;
kat-clang 43.4 ≈ c-clang 42.5 ≈ rust 42.8). The honest claim is
"no overhead beyond the C backend", not "faster than Rust".

## Methodology (bench/bench_all.py)

- Sources: the published `bench/{fib,loop,alloc}.{kat,c,cpp,rs,go}`
  unchanged, i64 everywhere; `alloc_nonstrict.kat` for Kat-GC.
  Every run's output is asserted: fib `9227465`, loop `1884806713`,
  alloc `2088890` (kat-gc prints a second line, collection count).
- Exact build commands (script prints them all, with versions):
  - Kat: `KAT_CC=<gcc|clang> python3 katc.py build bench/<b>.kat -o out/<b>_kat-<cc>`
    (katc native defaults: `-O3 -std=gnu99 -Wall -Wextra
    -ffunction-sections -fdata-sections -march=native -flto -s
    -Wl,--gc-sections -lm -pthread`)
  - C/C++: `<gcc|clang|g++> -O3 -march=native -flto -s
    -ffunction-sections -Wl,--gc-sections bench/<b>.{c,cpp} -o ...`
  - Rust: `rustc -O -C overflow-checks=off -C target-cpu=native
    -C lto=fat -C strip=symbols bench/<b>.rs -o ...`
  - Go: `go build -trimpath -ldflags="-s -w" -o ... bench/<b>.go`
- Timing: wall clock per process (spawn + run + print), 1 warmup
  round, then interleaved rounds with rotating column order.
  Best-of-N estimates the uncontended time on this shared box;
  medians are shown so the contention is visible, not hidden.
- Machine: AMD EPYC 9D25, 4 vCPUs, Linux 7.0.0-58-generic x86_64.
  gcc/g++ 13.3.0 (Ubuntu), clang 23.1.8, rustc 1.100.1.
  **Go toolchain was absent at audit time** (`/tmp/gotc` gone, no
  `go` on PATH): Go numbers below are from the prebuilt go1.23.4
  binaries already in `bench/out/` (plain `go build`, unstripped),
  timed the same way. Re-run `bench_all.py` where Go exists before
  publishing a Go column.
- Kat binaries were built 2026-12-22 ~02:22 UTC; `katc.py` was being
  edited concurrently by the improvement loop, so re-run before
  quoting Kat numbers against a newer compiler.
- Peak RSS via wait4 `ru_maxrss` came out 9960–9976 KiB for *every*
  binary including Rust — not a credible differentiator at this
  size, so it is printed by the script but not published here.

## Corrected numbers (best / median ms, interleaved)

fib(35) recursive, best/median of 31 rounds:

| kat-gcc | kat-clang | c-gcc | c-clang | cpp-g++ | rust | go (prebuilt) |
|---|---|---|---|---|---|---|
| 22.1 / 27.3 | 43.4 / 88.3 | 21.5 / 49.7 | 42.5 / 75.9 | 21.3 / 33.6 | 42.8 / 88.0 | 102.2 / 150.2 |

Go fib best ranged 79–124 ms across audit runs depending on load
(runtime threads); treat the Go column as ±30% until re-run clean.

alloc: 200k × `"item-" + i`, best/median of 31 rounds:

| kat-gcc | kat-clang | kat-gc-gcc | kat-gc-clang | c-gcc | c-clang | cpp-g++ | rust | go (prebuilt) |
|---|---|---|---|---|---|---|---|---|
| 8.9 / 10.8 | 8.5 / 9.4 | 14.8 / 21.9 | 14.2 / 21.4 | 14.9 / 17.1 | 15.3 / 18.3 | 7.6 / 9.6 | 10.5 / 13.0 | 29.6 / 84.3 |

Caveats, because this bench is not equal work: C++ `std::string`
SSO means **zero heap allocations** here (max length 11 ≤ 15), Kat
does 1 allocation + strict-registry hash insert/delete + free
(`"lit" + strOf(i)` fused into one alloc), Rust `format!` 1 alloc +
free, C `snprintf`+malloc+`strlen`+free, Go `fmt.Sprintf`
(reflection). It measures idiomatic string formatting, not raw
allocator speed. C++ still wins; Kat-GC is ~1.7x slower than Kat
strict here. Both facts stay.

loop: 200M × LCG `x = (x*1103515245+12345) % 2147483648`:

| kat-clang | c-clang | rust | kat-gcc | c-gcc | cpp-g++ | go (prebuilt) |
|---|---|---|---|---|---|---|
| 2.0 | 1.9 | 22.9 | 1339.8 | 1318.5 | 1407.5 | ~1640–2180 |

This bench measures compiler modulo optimisation, not languages:
clang closed-forms/masks the loop away (~2 ms = startup), Rust
masks `% 2^31` but still iterates (22.9 ms), gcc/g++/Go emit an
i64 division per iteration (~1.3–1.6 s). Kat inherits its backend
exactly. Do not publish loop as a language comparison; if a loop
number is needed, use a recurrence no backend can closed-form.

Binary size (fib): kat 14.1 KiB (gcc) / 14.2 (clang), c 14.1/14.2,
cpp-g++ 14.1, rust 286.2, go 2081 (prebuilt, unstripped — stripped
size unmeasured, toolchain absent).

## Recommended replacement for the site/README table

fib(35): Kat 22 ms (gcc backend) / 43 ms (clang backend), C++ 21,
Rust 43, Go ~80–105. Strings: Kat 8.5, C++ 7.6, Rust 10.5, Go ~30.
Sizes: Kat/C/C++ ~14 KiB, Rust 286 KiB, Go ~2 MiB unstripped.
Note under the table: backend named, best of 31 interleaved rounds,
shared 4-vCPU box, i64 everywhere, Rust overflow-checks off.

## GC suite (Purr Collector)

- `bench/gc_stress.kat` — 8 threads x 50k Vec/Map/string churn.
  Roadmap round interleaved vs previous collector on this VM:
  wall ~1.2-1.5s vs 2.6-2.9s, pause avg ~0.8-1.0ms vs
  1.34-1.42ms; forced 64KiB nursery pause avg ~0.50-0.55ms.
  Pause maxima are park-wait/scheduler dominated on the shared
  VM in both collectors; do not quote max as collector work.
- `bench/gc_alloc.kat` — 2M small string allocs: ~0.59s wall,
  pause avg ~0.53ms (single run, shared VM).
- `bench/gc_mutation.kat` — 4-thread shared-graph mutation storm,
  deterministic checksum 9747200.
- `bench/gc_frag.kat` — phase-shift fragmentation: RSS ~36MiB
  after small-object phase, ~42MiB after larger phase (single
  run; committed/live ratio not yet instrumented).
- `bench/gc_huge.kat` — ~130k live 1KiB strings (RSS ~143MiB
  measured) + 200k churn: pause avg ~0.69-1.55ms across runs
  under varying VM load. This is a scaled huge-live test, NOT
  a 1-10GiB claim; the VM cannot hold that honestly.
- Purity: all-`#strict` hello ~14KiB, zero `kat_gc` symbols
  (nm-verified); GC stress binary ~52KiB stripped.

## Perf loop 2026-12-23: LLVM link parity + strOf(i64) fusion

`bench_all.py` gained `kat-llvm` / `kat-gc-llvm` columns (the
LLVM backend was previously only measured by hand) and finds Go
at `~/workspace/tools/go-toolchain/bin/go`. Two changes:

1. **LLVM link flags**: `_link_llvm` was plain `clang -O3
   -march=native -s`; the ~214-define runtime shipped whole in
   every binary (91.0 KiB fib). Now `-ffunction-sections
   -fdata-sections` always, plus `-flto -Wl,--gc-sections`
   (host, non-portable) like the C path. LTO internalization is
   what lets the loop bench close-form (22.6 -> 2.1 ms,
   kat-clang parity); gc-sections alone only shrank it.
2. **strOf(i64) fusion**: `"lit" + strOf(i)`, `strOf(i) + s`
   and `"item-{i}"` allocated the digit string via snprintf
   into 32 bytes, then allocated again to concat. Now manual
   digits, one exact allocation (`kat_llvm_concat_i64` /
   `kat_llvm_i64_concat`, mirroring C's `kat_cat_lit_i64`);
   bare `strOf(i64)` is manual digits too. GC alloc collections
   halved (390 -> 195) because the intermediate alloc is gone.

Before/after, 15 interleaved rounds, result verified every
run, shared VM loadavg ~1.4-3.2 (best is the uncontended
estimate; medians show contention). clang 23.1.8, gcc 13.3.0,
Go from go-toolchain, `-ldflags="-s -w"`:

| bench | kat-llvm before | kat-llvm after | kat-gcc | kat-clang | go |
|---|---|---|---|---|---|
| fib best/median ms | 46.2 / 74.1 | 43.1 / 73.1 | 20.3 / 21.0 | 98.9 / 109.1 | 103.8 / 112.4 |
| loop best/median ms | 22.6 / 23.3 | 2.1 / 2.5 | 1319.8 / 1387.4 | 2.1 / 2.6 | 1617.7 / 1683.0 |
| alloc best/median ms | 26.9 / 59.9 | 11.6 / 12.3 | 18.8 / 20.0 | 20.3 / 25.9 | 27.6 / 29.6 |
| alloc GC best/median ms | 66.3 / 85.0 | 23.8 / 27.6 | — | — | — |
| size KiB (fib/loop/alloc) | 91.0 / 91.0 / 91.0 | 14.2 / 14.2 / 18.4 | 14.1 | 14.2 | 1472-1484 |

Honest caveats: fib kat-llvm still ~2x kat-gcc (gcc recursion
unroll, same as hand C/clang — see above; kat-clang fib here
ran hot under contention). Alloc kat-llvm now beats kat-gcc
on this bench because fusion + LTO inlining of the registry
path; that is this idiom, not a general allocator claim. The
loop number is still a modulo-optimisation artefact, not a
language comparison.

## Perf loop 2026-12-23 22:54: registry lock + collector scan

Attack (2)/(4) follow-up. Three changes in `llvm_gc.c`
(embedded IR regenerated, `regen_llvm_gc.py --check` clean;
`realloc` added to its DROP_DECL):

1. **Single-thread lock fast path.** Every tracked
   alloc/drop paid a pthread mutex pair (~8-11 ns measured
   standalone) even in programs that never spawn. The
   parent flips `kat_gc_multi` in `kat_gc_thread_enter`
   before `pthread_create`; until then hot paths skip the
   mutex, after that they lock exactly as before. A fork
   child resets the flag (only the forking thread
   survives). Collector/atfork still take the mutex
   directly.
2. **Collector scan.** Words outside the tracked heap
   range skip the mark binary search; exact payload bases
   (the common Vec/Map/struct-field pointer) are found via
   the registry hash in O(1); interior pointers still fall
   through to the binary search.
3. **Scratch reuse.** The collector's sorted/work arrays
   are cached across cycles instead of malloc/free per
   collection.

Before/after, interleaved rounds on the shared VM
(loadavg ~1.1-2.4), result verified every run, kat-llvm
`-O3 -march=native -flto --gc-sections` via katc defaults:

| bench | before best/median ms | after best/median ms |
|---|---|---|
| alloc #strict (41 rounds) | 11.24 / 11.76 | 9.39 / 9.89 |
| alloc GC #nonstrict (41 rounds) | 22.57 / 23.84 | 21.76 / 23.13 |
| 100k live Vec<str> + 30x gcCollect (15 rounds) | 1288 / 1345 | 807 / 837 |

The big-live row is where the scan change pays: ~35 ms per
collection at 100k live objects before, ~23 ms after
(derived, includes the 100k pushes). The GC alloc bench
barely moves because its live set is ~1k; the strict alloc
gain is the two mutex pairs per string. Raising
`KAT_GC_THRESHOLD` was measured and rejected: 4096/8192/1M
thresholds made GC alloc 45/52/62 ms best (heap and
registry growth, cold malloc) vs 23 ms at the default --
frequent collection is doing real work here; a nursery,
not a bigger threshold, is the remaining GC lever.

## LLVM GC collector sort (2026-12-23, perf loop)

The collector qsort-ed the whole live set by address every
cycle before scanning, even though exact payload bases (the
common pointer word) are found via the registry hash and
never need order. Now the sort is lazy -- only an exact-miss
word inside the tracked heap range (an interior-pointer
candidate, e.g. a code pointer that happens to land in the
heap span) forces it -- and at >=4096 live objects it is a
4-pass 16-bit LSD radix sort instead of glibc qsort, whose
indirect comparator calls were the dominant share of a
large-live cycle. Same objects marked either way; OOM on the
radix aux buffer falls back to qsort.

Before/after, interleaved rounds on the shared VM (loadavg
~1.7-3.0, other loops running), result verified every run,
kat-llvm `-O3 -march=native -flto --gc-sections`:

| bench | before best/median ms | after best/median ms |
|---|---|---|
| 100k live Vec<str> + 30x gcCollect (15 rounds) | 896 / 942 | 308 / 326 |
| alloc GC #nonstrict (31 rounds) | 22.3 / 31.4 | 22.0 / 23.6 |

The alloc bench's live set is ~1k, below the radix cutoff;
it only sees the lazy sort. The big-live row drops from
~23 ms to ~6 ms per collection (derived; includes the 100k
pushes). Remaining GC lever is still a nursery/bump young
generation, not threshold tuning.

## LLVM size-class freelist + inlinable alloc (2026-12-23, perf loop)

Profiling the GC alloc gap: GC 21.6/22.8 ms vs strict
9.6/9.9, and pinning `KAT_GC_THRESHOLD` huge made GC
*worse* (30.3/31.5) -- collections help by returning chunks
for reuse; the per-object cost is glibc malloc/free bin
work (tcache holds only 7 chunks per bin, so a
1024-object sweep overflows into fastbin/arena paths) plus
the registry insert. Small tracked chunks (<=1024 bytes
total) now recycle through capped per-16-byte-bucket
freelists in `llvm_gc.c`: strict drop, bufFree and the GC
sweep push, `kat_gc_malloc` pops before calling malloc,
chunks are allocated at full bucket capacity so same-bucket
reuse always fits, and a 1 MiB byte cap bounds retained RSS
(past it chunks really free). `kat_gc_malloc`/`kat_gc_free`
are also no longer forced `noinline` in the embedded IR, so
LTO can inline the freelist fast path; the collector entry
points stay `noinline`, so live roots still spill across
the collect call inside an inlined malloc. Registry/live-set
semantics unchanged (a chunk is listed only after
unregistering and, in #strict, after its destructor ran).

Before/after, 41 interleaved rounds, shared VM (loadavg
~1.6-1.8), result verified every run, kat-llvm
`-O3 -march=native -flto --gc-sections`:

| bench | before best/median ms | after best/median ms |
|---|---|---|
| alloc #strict | 9.47 / 10.15 | 8.05 / 8.58 |
| alloc GC #nonstrict | 21.47 / 22.93 | 18.37 / 19.53 |

Binary size unchanged (22.9 KiB). Remaining GC-vs-strict gap
is the registry insert + collection cycles themselves; a
nursery/bump young generation is still the next lever.

## LLVM registry tombstone insert (2026-12-23, perf loop)

Profiling the GC alloc gap (18.4 vs strict 8.1 ms): raising
`KAT_GC_THRESHOLD` made it worse (2048: 24.5, 8192: 19.2,
32768: 24.2 best) -- the gap is footprint/cache and registry
probing, not collection count. Registry insert probed past
every tombstone to an empty slot only to rule out the chunk
already being registered, which is impossible for a fresh or
freelist chunk (freelist chunks were unregistered before
recycling). Insert now takes the first tombstone on its own
probe chain; lookup chains through it are unchanged. A
sweep-side registry compaction (memset + reinsert survivors
when tombstones outnumber live) was measured and rejected:
17.7/19.5 vs 17.2/18.6 ms -- the streaming memset costs more
than the probes it saves now that insert stops early.

Interleaved, output verified every run, kat-llvm
`-O3 -march=native -flto --gc-sections`:

| bench | before | after |
|---|---|---|
| alloc #strict best/median ms (41 rounds, loadavg ~1.3) | 8.12 / 8.71 | 7.70 / 8.39 |
| alloc GC #nonstrict best/median ms (41 rounds, loadavg ~1.3) | 17.97 / 19.82 | 17.35 / 18.66 |

A VM restart mid-slice raised absolute times for both sides
(loadavg ~3.0); three further interleaved sets kept the same
gap (GC best 23.9-24.1 -> 23.2-23.4, strict 9.5 -> 9.4).
Collections unchanged (195); binary size unchanged (22.9 KiB).

## LLVM collector interior-miss linear scan + registry hash (2026-12-23, perf loop)

Instrumenting the GC alloc bench showed why it still trailed
#strict ~2.4x after the freelist/tombstone slices: per
collection there are only ~2 exact-base hits and 3 exact-miss
words inside the heap span (stack words that land in the
range), live ~1025, registry cap 2048 -- and those 3 misses
forced `kat_gc_sort_live` (glibc qsort below the 4096 radix
cutoff) every cycle, to answer 3 containment queries. The
first 8 exact-miss words per cycle now answer by linear
containment scan over the unsorted live array (bounded 8n
extra work worst case); only the 9th miss pays the sort +
binary search. Same objects marked: containment is
`base <= w <= base+size`, the binary search's own predicate,
and tracked payloads never overlap.

The registry hash also changed: the old xor-shift/multiply/
xor-shift mix fed the table mask the product's low bits,
which barely move for the sequential chunk addresses the
freelist hands out, so probe chains clustered (worst in the
collector's exact-base lookups over a large live set). Now
one fibonacci multiply, top 32 bits.

Before/after, interleaved rounds on the shared VM (loadavg
~2.2, other loops running; this host is slower than the one
behind the tables above, so only the before/after gap is
comparable), result verified every run, kat-llvm
`-O3 -march=native -flto --gc-sections`:

| bench | before best/median ms | after best/median ms |
|---|---|---|
| alloc GC #nonstrict (41 rounds) | 23.13 / 26.06 | 11.09 / 12.59 |
| alloc #strict (41 rounds) | 9.49 / 10.35 | 9.49 / 10.95 |
| 100k live Vec<str> + 30x gcCollect (15 rounds) | 431.95 / 497.32 | 364.52 / 405.53 |

GC alloc halves and lands within ~17% of #strict on this
bench; binary size unchanged (22.9 KiB), collections
unchanged (195). Remaining GC-vs-strict gap is chunk/registry
footprint (~1025 live chunks vs 1 hot chunk); a nursery/bump
young generation is still the next lever.

## LLVM collector epoch marks + parallel size cache (2026-12-23, perf loop)

The collector no longer clears marks. The header mark word
holds the cycle number that last reached the object (epoch
marking; fresh allocations carry 0, the epoch pre-increments),
so neither the slot walk nor the sweep writes into every live
header per cycle. The interior-miss linear scan also reads a
parallel `sizes[]` scratch array (filled by the slot walk
while it touches each header anyway) instead of dereferencing
~n scattered headers per miss word; `sizes[]` pairs with the
live array only until the lazy sort reorders it, which is
exactly when the linear path stops being used. A partial-OOM
hazard in the scratch realloc chain (a later failure could
leave a static pointing at a block an earlier realloc moved)
is fixed in passing. Same objects marked and freed.

Before/after, interleaved rounds, result verified every run,
kat-llvm `-O3 -march=native -flto --gc-sections`, two sets
(loadavg ~1.0-1.9, other loops running):

| bench | before best/median ms | after best/median ms |
|---|---|---|
| 100k live Vec<str> + 30x gcCollect (15 rounds) | 343.56 / 400.16 | 321.37 / 387.89 |
| 100k live Vec<str> + 30x gcCollect (15 rounds, set 2) | 241.84 / 274.22 | 233.49 / 253.01 |
| alloc GC #nonstrict (41 rounds) | 10.68 / 11.12 | 10.63 / 11.25 |
| alloc #strict (41 rounds) | 9.07 / 9.46 | 9.06 / 9.46 |

Large-live collection gains ~3-8%; the alloc bench is neutral
(its ~1025 headers stay cache-hot, so the removed writes were
already cheap there). Raising the collection threshold floor
was re-tested now that the per-cycle qsort is gone and still
loses (KAT_GC_THRESHOLD 2048/4096/8192: best 11.16/11.86/12.89
vs default 10.81) -- live-set footprint, not cycle count, is
the alloc gap. Binary size unchanged (22.9 KiB), collections
unchanged (195). Remaining GC-vs-strict alloc gap (~15%) is
footprint; a nursery/bump young generation is still the next
lever.

## LLVM realloc: in-place resize + glibc realloc grow (2026-12-23, perf loop)

`kat_gc_realloc` (Vec grow/shrink) always allocated a fresh
buffer, memcpy'd, and freed the old one. Vec push doubling
to 5M `i64` spent most of its time faulting in each fresh
buffer and copying into it. Now: a resize that fits the
chunk's existing capacity (small chunks are allocated at
full 16-byte-bucket capacity; a modest shrink) resizes in
place with no copy and no registry churn -- except a
shrink to half or less, which still alloc+copy+frees so
`shrinkToFit()` returns the spare pages. Large `#strict`
buffers grow through glibc `realloc` under the registry
lock (mmap-backed chunks mremap with no copy and no
refault); `#nonstrict` large grows keep alloc+copy because
an alias header may still point at the old buffer.

Before/after, interleaved rounds, result verified every
run, kat-llvm `-O3 -march=native -flto --gc-sections`,
loadavg ~0.9:

| bench | before best/median ms | after best/median ms |
|---|---|---|
| Vec<i64> push 5M + index sum (15 rounds) | 157.51 / 189.67 | 50.10 / 81.25 |
| 200x (push 100k, truncate+shrinkToFit, push 100k) (15 rounds) | 1222.60 / 1291.53 | 43.60 / 66.07 |
| alloc #strict (41 rounds) | 9.14 / 9.53 | 9.20 / 10.39 |
| alloc GC #nonstrict (41 rounds) | 10.61 / 11.40 | 10.74 / 11.40 |

Alloc is neutral (best unchanged; median wobble is host
noise). Binary sizes unchanged. Also re-checked this
slice: fib kat-llvm 51.2/52.8 vs clang-C 50.8/51.5 ms
(parity) vs gcc-C 28.8/29.4 -- gcc's edge is recursion-tree
unrolling; `-funroll-loops`, `-inline-threshold`,
partial inlining, and `nounwind inlinehint` all produce
byte-identical LLVM binaries, so there is no flag/IR win
left there. Known-length concat likewise gains nothing
(LTO already folds `strlen` of the literal), and raw
malloc/free is slower than the freelist+registry
(827 vs 807 ms best on a 20M-iteration alloc probe).

## LLVM Vec push fast path + Map<str> inline key eq (2026-12-24, perf loop)

`vec_push_val` now emits the `len < cap` check inline at the
push site and calls `kat_llvm_vec_grow` only when full, and
`Map<str, _>` probing compares keys with an inline byte-eq
loop instead of a `strcmp` call per probe step. Honest
result: under the LLVM backend's always-on `-flto`, LTO had
already inlined the grow call, so push is neutral — the
reserve+push+sum bench is page-fault-bound on the 40 MB
buffer and Kat is already at C parity there. The inline
check still removes the call in functions large enough that
the inliner declines, at zero size cost. Map str-eq gains
~1.5%; the remaining Map<str> gap vs Go is key-string
allocation/drop, the serial FNV-1a hash (bit-identical to C
for slot order), cache misses on a 24-byte-entry table, and
rehash-on-grow (no `Map.reserve` exists yet — main-loop API
decision). `Map<i64, i64>` is already at Go parity.

Before/after, interleaved rounds, result verified every
run, kat-llvm `-O3 -march=native -flto --gc-sections`,
loadavg ~0.8-1.4:

| bench | before best/median ms | after best/median ms |
|---|---|---|
| Vec reserve 5M + push + index sum (30 rounds) | 45.08 / 47.16 | 45.06 / 46.47 |
| same, clang-C reference | 43.26 / 46.13 | — |
| same, gcc-C reference | 43.73 / 45.51 | — |
| Map<str,i64> 200k set + 200k get (25 rounds) | 214.02 / 224.42 | 211.09 / 220.51 |
| same, Go reference (15 rounds) | 97.94 / 107.05 | — |
| Map<i64,i64> 1M set + 1M get (25 rounds) | 273.49 / 286.86 | 274.23 / 284.47 |
| same, Go reference (15 rounds) | 282.63 / 294.33 | — |
| alloc #strict (25 rounds) | 9.47 / 9.82 | 9.14 / 9.59 |

Binary sizes unchanged (push bench 22,928 B; map bench
27,032 -> 27,024 B). `MADV_HUGEPAGE` on the 40 MB buffer
was also probed in C and gained nothing on this host
(THP mode `madvise`, no hugepages materialized).

## LLVM GC threshold floor 512 (2026-12-24, perf loop)

Decomposed the remaining GC-vs-strict alloc gap first:
pinning `KAT_GC_THRESHOLD` huge (no collections) is much
worse (18.14/19.33 ms) — collections help by returning
chunks to the freelist — and threshold 64 is worse than
512 (15.30/16.23 vs 10.54/11.10), putting fixed cycle cost
at ~1.7 µs. Between those, 512 beat the old 1024 floor:
the halved cycle footprint halves freelist reuse distance
and the registry cap the collector walks. The adaptive
floor is now `max(512 objects, 2x live)` (live sets above
256 objects unchanged; small-live programs also get
shorter pauses / lower retained heap). A
sweep-over-live-array variant (slot indices recorded by
the fill walk, skipping the second registry-cap walk) was
built and rejected: random tombstone writes plus extra
scratch arrays ran ~5-10% slower than the streaming slot
scan.

Interleaved rounds, result verified every run, kat-llvm
`-O3 -march=native -flto --gc-sections`, loadavg ~1.3-2.2:

| bench | before best/median ms | after best/median ms |
|---|---|---|
| alloc GC #nonstrict (61 rounds) | 10.92 / 11.50 | 10.54 / 11.10 (threshold probe); rebuilt binary 10.93 / 13.39 vs 11.27 / 13.48 same-session under rising load |
| alloc #strict (guard) | 9.53 / 10.10 | 9.68 / 11.24 (same load; strict path untouched) |

Collections on the GC alloc bench: 195 -> 390, as
expected. Binary size unchanged (22,944 B).

## LLVM GC heap trimming / return-to-OS (2026-12-24, perf loop)

A burst that ended pinned RSS at its peak forever: registry
cap, collector scratch (sorted/work/sizes/sort_aux), the
1 MiB freelist and the glibc arena top all stayed peak-sized,
and every later collection walked the peak-sized registry
twice. Now a cycle that frees >=4 MiB while live bytes are
under a quarter of that trims: scratch freed, registry
shrunk toward the live set (cap >=16k and live < cap/8),
freelist drained to 256 KiB, weak-symbol `malloc_trim(0)`
(glibc returns the arena top; other libcs skip it). Steady
churn never reaches the gate, so the alloc bench pays
nothing; a sawtooth must free 4 MiB per trim to re-pay the
regrowth.

Probe: 100k strings (~34 B) built in a spawned thread (stack
gone after exit, so no stale conservative roots), dropped,
`gcCollect()` (gcLive 3), then the 200k alloc churn.
Interleaved 9 rounds, verified every run, kat-llvm
`-O3 -march=native -flto --gc-sections`, loadavg ~1.5:

| measure | before | after |
|---|---|---|
| RSS at burst peak (median) | 20,204 KiB | 20,208 KiB |
| RSS after drop + collect (best/median) | 23,628 / 23,724 KiB | 11,928 / 12,084 KiB |
| whole probe wall (best/median) | 244.2 / 256.8 ms | 120.1 / 125.4 ms |
| alloc GC guard (41 rounds) | 10.54 / 11.10 ms (prev slice) | 10.65 / 11.14 ms |
| alloc #strict guard (41 rounds) | 9.53 / 10.10 ms (prev slice) | 9.16 / 9.34 ms |

Post-collect RSS was *above* peak before (scratch allocated
during the collect itself); trimming returns ~11.6 MiB.
The probe wall halving is mostly the registry shrink:
390 churn collections no longer walk a 262k-slot table
twice each. Remaining ~10 MiB above the 1.9 MiB baseline
is glibc arena fragmentation / non-main-arena retention
(`malloc_trim` only trims the main arena) — a nursery or
precise roots would be needed to go further, honestly.
Cost: GC binaries +4 KiB (one page; trim probe
31,248 -> 35,344 B), strict unchanged.

## LLVM GC header 32 -> 16 bytes (2026-12-24, perf loop)

The tracked-allocation header was `{drop_fn, size, mark,
magic}`. The magic word was write-only (registry lookup is
pointer-compare; nothing read it) and `drop_fn` is non-NULL
only for closure envs and channel handles, yet every object
paid 32 bytes: the alloc bench's ~12-byte strings landed in
48-byte freelist buckets. The header is now `{size, mark}`
(16 bytes, payload alignment unchanged) and the destructor
lives in a side hash table keyed by payload pointer — empty
in programs without envs/chans (one predictable count check
on the hot paths), taken on release/`bufFree`, removed (not
run) by the sweep, moved by a moving realloc, so a recycled
address never inherits a stale destructor. Dead chunks keep
the freelist next pointer in the size word.

Interleaved rounds, result verified every run, kat-llvm
`-O3 -march=native -flto --gc-sections`, loadavg ~0.7-0.9:

| bench | before best/median ms | after best/median ms |
|---|---|---|
| alloc #strict churn 200k (61 rounds) | 7.48 / 7.66 | 7.41 / 7.68 (neutral: same chunk recycled) |
| alloc GC #nonstrict churn 200k (61 rounds) | 8.92 / 9.57 | 8.76 / 9.30 |
| live Vec<str> 200k build+sum #strict (31 rounds) | 38.56 / 40.78 | 33.60 / 35.72 |
| live Vec<str> 200k build+sum #nonstrict (31 rounds) | 41.46 / 44.32 | 38.57 / 40.30 |

Live-set RSS (median): #strict 20,200 -> 17,064 KiB,
#nonstrict 23,820 -> 20,736 KiB — 200k objects x 16 bytes
returned, as expected. Binary sizes unchanged. The churn
bench is neutral in #strict because it recycles one chunk;
the win is footprint wherever objects are actually live,
plus ~3% on GC churn (smaller reuse distance per cycle).

## LLVM Map<str, _> cached hash (2026-12-24, perf loop)

`Map<str, V>` with an 8-byte value (`i64`/`f64`/`str`/`Vec`/
`Map`/handle) now caches the key hash in the entry itself.
The entry `{ptr, V, i1, i1}` was already 24 bytes with 6
bytes of tail padding, so replacing the used/tomb `i1` pair
with one `i64` state word (0 empty, 1 tombstone,
`hash|top-bit` used) costs no space. Probing compares the
cached hash before chasing the key string (collision steps
no longer dereference a scattered key allocation), and grow
reinserts by cached hash instead of re-running serial
FNV-1a over every key — the two costs the previous slice
named in the Map<str> gap vs Go. Same hash and probing, so
slot order (`keys()`/`values()`) is byte-identical to the
old layout (verified against a pre-change build); other
key/value shapes keep the old entry. `slot` returns
`{index, state}` so `set` stores the hash it already
computed instead of hashing twice.

Interleaved rounds (alternating order), result verified
every run, kat-llvm `-O3 -march=native -flto
--gc-sections`, loadavg ~0.3-1.0, two sessions agreeing:

| bench | before best/median ms | after best/median ms |
|---|---|---|
| Map<str,i64> 200k set + 200k get, fresh keys (25 rounds) | 121.60 / 129.63 | 81.43 / 87.36 |
| same, second session | 126.60 / 140.37 | 83.87 / 93.54 |
| Map<str,i64> 200k set + 200k get, prebuilt keys #nonstrict (25 rounds) | 189.40 / 204.16 | 158.04 / 165.35 |
| Map<i64,i64> 1M set + 1M get guard (25 rounds) | 196.24 / 202.50 | 195.81 / 201.43 (neutral) |

Binary size unchanged (27,016 B). Remaining Map<str> cost
is key-string allocation/drop and the first FNV-1a per
probe; a `Map.reserve` API (main-loop decision) would still
cut grow copying. Nursery/bump young gen remains the GC
churn lever.

## LLVM drop path: fused registry lookup+remove (2026-12-24, perf loop)

`#strict` drop (`kat_gc_release`), `bufFree`, and the strict
large-buffer `kat_gc_realloc` each did `kat_gc_lookup(p)`
followed by `kat_gc_remove(h)` — two hash+probe walks of the
same registry slot per freed object, so alloc churn paid
insert + lookup + remove (three probes) for every string.
The drop paths now unregister through the slot the lookup
already found (`kat_gc_lookup_slot` / `kat_gc_remove_at`,
lock held across both, same tombstone and accounting);
embedded IR regenerated. Semantics unchanged: bogus/literal
pointers still no-op by pointer comparison, never
dereferenced.

Interleaved rounds (alternating order), result verified
every run, kat-llvm `-O3 -march=native -flto --gc-sections`:

| bench | before best/median ms | after best/median ms |
|---|---|---|
| alloc #strict churn 200k (61 rounds) | 7.47 / 7.79 | 7.37 / 7.63 |
| live Vec<str> 200k build+sum #strict (31 rounds) | 33.21 / 36.56 | 33.51 / 36.12 (neutral: build-bound) |
| alloc GC #nonstrict churn 200k guard (41 rounds) | 8.85 / 9.59 | 8.89 / 9.53 (neutral: release is a no-op there) |

Binary sizes unchanged. Honest size: ~1-2% on strict churn
(the probe chain is short and cache-hot at this registry
cap; the saving grows with probe length). Nursery/bump
young gen remains the GC churn lever; `Map.reserve` remains
a main-loop API need.

## LLVM Vec.sortBy: insertion O(n^2) -> shell sort (2026-12-24, perf loop)

`Vec.sortBy` in the LLVM backend was a stable insertion sort
over indices, while the C backend shell-sorts by (key, index).
At 30k elements that is ~450M inner steps. LLVM now matches
C: a presorted scan that breaks at the first descent (sorted
input skips the sort in O(n); random input pays a couple of
compares), insertion sort kept below 64 elements, and shell
sort (gap = len/2 halving) above, comparing (key, index) so
equal keys keep their original order -- the final order is
identical to the old stable insertion sort and to C for
i64/f64 (NaN greatest, NaN == NaN)/bool/str keys. The probe
caught one real bug before landing: bool keys compared as
signed i1 put true (-1) before false; they widen to i64 like
the old compare did.

Interleaved rounds (alternating order), output verified every
run and byte-identical before/after, kat-llvm
`-O3 -march=native -flto --gc-sections`, loadavg ~0.8:

| bench | before best/median ms | after best/median ms |
|---|---|---|
| sortBy i64, 30k random keys (11 rounds) | 160.92 / 173.61 | 8.89 / 9.39 |
| sortBy str key, 20k structs (11 rounds) | 1057.29 / 1089.54 | 19.58 / 20.31 |
| sortBy already-sorted 20k x50 guard | 17.29 / 18.45 | 17.29 / 18.96 (neutral) |
| sortBy small n=40 x20k guard | 48.12 / 49.22 | 47.67 / 49.53 (neutral) |

Binary sizes unchanged. Remaining sortBy cost is key
computation + the permute copy; a true O(n log n) merge sort
would shave the shell sort's constant but needs an aux index
buffer and ping-pong permute -- noted, not done. Nursery/bump
young gen remains the GC churn lever; `Map.reserve` remains
a main-loop API need.

## LLVM dead-slot zeroing: removed elements actually freed (2026-12-24, perf loop)

Slice 90's LLVM half (core loop proved it on C): Vec
clear/pop/remove/swapRemove/dedup/retain/truncate and Map
remove left stale element copies in the GC-scanned
buffer/table, so the collector retained everything removed.
Map clear already memset the table and Map retain already
zeroed its entries; the rest did not. Now truncate memsets
the dead tail (clear/retain/dedup/resize-shrink route
through it), pop/remove/swapRemove zero the vacated slot,
and Map remove zeroes key/value while keeping the tombstone
state for probing.

Per-op probe, one process per op, 100 heap strings, gcLive
before -> after op + gcCollect (kat-llvm
`-O3 -march=native -flto --gc-sections`):

| op | before | after |
|---|---|---|
| Vec clear / pop / swapRemove / retain / truncate / resize(0) | 103 -> ~102 | 103 -> 3 |
| Vec dedup (50 dup pairs) | 104 -> 81 | 104 -> 58 (50 kept) |
| Vec remove(0) x100 | 103 -> 13 | 103 -> 12 (memmove already overwrote most; rest is stack spill) |
| Map remove x100 (100 key+value pairs) | 202 -> 204 | 202 -> 6 |
| Map retain control (already zeroed) | 202 -> 4 | 202 -> 4 |

Guard benches interleaved 31 rounds, output verified,
loadavg ~2.1 (other loops running): clear/push +
map set/remove churn 34.41/59.53 -> 33.84/39.83 ms
best/median (median gap is partly load noise; best is
neutral, so zeroing costs nothing measurable), GC alloc
churn 9.05/9.38 -> 8.91/9.31 neutral. Binary sizes
unchanged. Nursery/bump young gen remains the GC churn
lever; `Map.reserve` remains a main-loop API need.

## LLVM slab/bump young allocation (2026-12-24, perf loop)

The freelist only recycles dead chunks, so a live-set build
paid glibc malloc per object (C micro: 9.0 ms malloc+touch
vs 4.5 bump+touch per 200k 32-byte chunks, page faults
common to both). Freelist misses now carve the bucket chunk
from a 64 KiB slab by bumping an offset (8 MiB slab budget,
malloc fallback past it; embedded IR regenerated). Hot
paths do no slab work — death pushes the freelist under the
same byte cap as a malloc chunk and pops are unchanged,
after per-chunk slab accounting measured +3-8% on churn and
pure bump churn +6-10% (cold fresh chunk vs cache-hot
reuse). Slab membership is tested only where a chunk would
be `free()`d (slab chunks are abandoned, never freed
interior), and a slab recycles whole only after a cold
audit (budget spent, or heap trimming) proves no live
registry entry and no freelist chunk points into it.
Trimming returns dead slabs past a 256 KiB retained floor.

Interleaved rounds (rotated order), output verified every
run, kat-llvm `-O3 -march=native -flto --gc-sections`,
loadavg ~1.7-2.8 (other loops running; best is the cleaner
signal), two sessions agreeing:

| bench | before best/median ms | after best/median ms |
|---|---|---|
| live Vec<str> 200k build+sum #strict (31 rounds) | 34.66 / 42.31 | 32.25 / 36.55 |
| live Vec<str> 200k build+sum #nonstrict (31 rounds) | 40.07 / 43.14 | 33.96 / 36.57 |
| alloc GC churn 200k guard (31 rounds) | 9.51 / 10.03 | 8.77 / 9.35 |
| alloc #strict churn 200k guard (31 rounds) | 7.50 / 8.14 | 7.58 / 7.95 (neutral) |

Binary sizes +16 B. Remaining live-build cost is registry
insert probing over a growing table plus page faults; a
young generation that also skips registry insert for slab
objects (mark by slab range) is the next lever there, and
`Map.reserve` remains a main-loop API need.

## LLVM Vec.sort scalar: qsort callback -> inline merge (2026-12-24, perf loop)

`Vec<i64/f64/bool>.sort()` called libc qsort with an
indirect comparator per compare. It now sorts inlined in
IR: a presorted scan that breaks at the first descent,
insertion sort below 64 elements, and a bottom-up merge
sort (ping-pong aux buffer, freed after, stable) above.
Shell sort was tried first and honestly rejected for the
large path: on 100k random i64 it measured 363.43/378.44
-> 410.74/420.40 ms best/median -- glibc qsort is a
sequential mergesort, so removing the callback was not
enough; the inline merge keeps that shape without it.
Same total order as the comparator (f64 NaN greatest,
bool false < true); `Vec<str>`/Ord keep qsort, where
strcmp / user cmp dominates the call.

Interleaved rounds (alternating order), output verified
every run and identical before/after, kat-llvm
`-O3 -march=native -flto --gc-sections`, loadavg
~1.3-1.9 (other loops running; best is the cleaner
signal). Each bench includes building the Vec:

| bench | before best/median ms | after best/median ms |
|---|---|---|
| sort i64, 20 x 100k random | 368.18 / 510.04 | 277.61 / 363.86 |
| sort f64, 20 x 100k random | 463.54 / 472.76 | 333.73 / 339.78 |
| sort i64 already-sorted, 200 x 100k | 692.49 / 708.66 | 12.92 / 13.46 |
| sort i64 small, 200k x 40 random | 477.05 / 489.79 | 193.32 / 197.05 |

Binary size +4 KiB on the i64 probe (27,024 -> 31,120 B,
one page: the merge loops). Remaining sort cost is the
merge passes themselves; a radix sort for i64/f64 keys
is the next lever there. Nursery/bump young gen remains
the GC churn lever; `Map.reserve` remains a main-loop
API need.

## LLVM Vec.sort radix for large i64/f64 (2026-12-24, perf loop)

`Vec<i64/f64>.sort()` at len >= 1024 is now an 11-bit LSD
radix sort emitted in IR (6 stable passes, aux + 2048 i64
counts in one allocation, freed after) instead of the
bottom-up merge. Order-preserving u64 key: i64 flips the
sign bit; f64 canonicalizes NaN to greatest and -0.0 == +0.0
(slice 51 total order, equal keys keep input order), else
sign ? ~bits : bits|sign. Below 1024 presorted/insertion/
merge are unchanged; bool/str/Ord unchanged. Digit width
from a C micro first (100k random: 8-bit 2.27, 11-bit 1.97,
13-bit 1.90, 16-bit 2.05 ms vs qsort 19.96; 11-bit also won
at n=1024/4096/16384, 13-bit only at 100k).

Interleaved rounds (alternating order), output verified
identical every run, kat-llvm `-O3 -march=native -flto
--gc-sections`, loadavg ~1.1-1.7. Each bench includes
building the Vec:

| bench | before best/median ms | after best/median ms |
|---|---|---|
| sort i64, 20 x 100k random | 279.11 / 281.67 | 25.67 / 26.34 |
| sort f64, 20 x 100k random | 335.13 / 343.83 | 59.59 / 60.20 |
| sort i64 already-sorted, 200 x 100k (guard) | 12.70 / 12.86 | 12.73 / 12.83 |
| sort i64 small, 200k x 40 random (guard) | 195.78 / 198.37 | 194.56 / 197.55 |

Binary size +4 KiB on the i64 probe (31,120 -> 35,216 B,
one page: the radix loops). Correctness probe vs C backend
identical except -0.0/+0.0 order (radix stable like the
merge; C qsort is not), zero-sign sequence verified equal
to input order. Remaining: sortBy merge/radix constant,
nursery registry-skip; `Map.reserve` remains a main-loop
API need.

## LLVM Vec.sortBy radix/counting for large keys (2026-12-24, perf loop)

`Vec.sortBy` with i64/f64 keys at len >= 1024 now LSD-radixes
the indices (11-bit digits, 6 stable passes) instead of
shell-sorting them with (key, index) compares; keys are first
rewritten in place as order-preserving u64s (i64 sign flip;
f64 NaN greatest, -0 == +0, slice 51), so passes just load
`keys[idx]`. Bool keys at >= 1024 stable counting-partition
(falses then trues, input order kept). Str keys keep shell
(strcmp dominates); below 1024 presorted scan / insertion /
shell are unchanged. Equal keys keep input order everywhere,
identical to the old stable sort and to C.

Interleaved rounds (alternating order), output verified
identical every run (sorted + stable asserted inside each
probe), kat-llvm `-O3 -march=native -flto --gc-sections`,
loadavg ~1.3-1.6. Each bench includes building the Vec:

| bench | before best/median ms | after best/median ms |
|---|---|---|
| sortBy i64 key, 20 x 100k structs | 654.34 / 676.51 | 90.22 / 96.67 |
| sortBy f64 key, 20 x 100k structs | 804.53 / 841.75 | 108.44 / 113.78 |
| sortBy bool key, 50 x 100k structs | 1373.43 / 1459.67 | 117.92 / 126.73 |
| sortBy small n=40 x200k (guard) | 534.44 / 617.08 | 536.57 / 616.76 |
| sortBy already-sorted 200 x 100k (guard) | 468.34 / 905.21 | 450.18 / 778.34 |
| sortBy str key 20 x 20k (guard) | 340.19 / 359.50 | 339.66 / 355.30 |

Binary size +8 KiB on the i64/f64-key probes (31,128 ->
39,320 B: transform + radix passes), unchanged for bool/str
keys. Remaining: nursery registry-skip; `Map.reserve`
remains a main-loop API need.

## LLVM Vec<str>.sort scan/reverse hybrid (2026-12-24, perf loop)

`Vec<str>.sort()` was plain libc qsort on the unmeasured
assumption that strcmp dominates the comparator callback.
C micro first (100k `key%08u` strings, clang -O3
-march=native): inline bottom-up merge 48.4 ms and
top-down merge 38.5 both lose to glibc qsort 33.8 on
random input, so no merge. But glibc qsort has no run
detection: already-sorted 100k costs it 5.33 ms and
descending 6.02, where one adjacent scan (stops as soon
as both orders die, ~2 compares on random data) plus an
in-place reverse for the non-increasing case costs
0.35/0.39. LLVM now emits that hybrid: scan, reverse if
descending, insertion sort below 64, qsort otherwise.
Ord elements keep plain qsort.

Interleaved rounds (alternating order, 15 rounds),
output verified identical every run, kat-llvm
`-O3 -march=native -flto --gc-sections`, loadavg ~0.9.
Sorted/descending probes sort one 100k Vec 50 times
(descending re-reverses before each sort); random
shuffles one 50k Vec in place before each of 30 sorts;
small builds+sorts 50k Vecs of 40:

| bench | before best/median ms | after best/median ms |
|---|---|---|
| sort str already-sorted, 50 x 100k | 291.55 / 296.00 | 35.71 / 39.26 |
| sort str descending, 50 x 100k | 333.43 / 349.25 | 36.96 / 39.07 |
| sort str random, 30 x 50k (guard) | 561.17 / 588.54 | 563.35 / 582.69 |
| sort str small, 50k x 40 (guard) | 246.46 / 255.45 | 241.72 / 255.62 |

Binary size unchanged (31,144 B on every probe).
Remaining: nursery registry-skip; sortBy str keys still
shell-sort indices (a descending-key reverse there must
respect stability, unlike Vec<str>); `Map.reserve`
remains a main-loop API need.

## LLVM Vec.sortBy descending reverse + str-key merge (2026-12-24, perf loop)

`Vec.sortBy`'s presorted scan now also tracks
strictly-descending keys and reverses the indices in O(n)
for every key type. Strictness is the stability guard:
a strictly-descending sequence has no equal keys, while
descending-with-duplicates falls through to the real sort
(equal keys keep input order, asserted in tests). Str keys
at len >= 64 now stable-merge the indices instead of
shell-sorting them: C micro (keys `k%lu` %5000, shell vs
merge) measured 13.70 vs 6.39 ms at 20k and 291.28 vs
95.19 at 100k; `qsort_r` was faster still (6.38/40.97)
but needs a per-key-type context comparator in IR, so
merge (same `(key, index)` total order) is what landed.

Interleaved rounds (alternating order, 15 rounds), output
verified identical every run, kat-llvm
`-O3 -march=native -flto --gc-sections`, loadavg ~1.3-1.7.
Probes include Vec build + sortedness check:

| bench | before best/median ms | after best/median ms |
|---|---|---|
| sortBy str key descending, 20 x 20k | 79.64 / 90.79 | 28.78 / 31.75 |
| sortBy i64 key descending, 50 x 100k | 274.70 / 289.36 | 122.53 / 136.38 |
| sortBy str key random, 20 x 20k | 337.46 / 348.54 | 193.83 / 207.82 |
| sortBy already-sorted (guard) | 447.34 / 725.97 | 473.93 / 736.03 |
| sortBy small n=40 (guard) | 534.89 / 587.93 | 553.20 / 578.79 |

Sizes unchanged except the sorted-i64 probe +4 KiB page
(35,216 -> 39,312; scan/reverse code crosses a page).
Remaining: nursery registry-skip; `Map.reserve` remains
a main-loop API need.

## LLVM Vec.sortBy str keys: qsort_r measured, rejected (2026-12-24, perf loop)

The str-key merge slice's C micro had glibc `qsort_r` at
40.97 vs merge 95.19 ms (100k), deferred for want of a
context comparator. This slice emitted one — a module-level
(key, index) total-order comparator, GNU `qsort_r` on linux
triples, merge as fallback — and measured it in the real
Kat shape. It is neutral: the sort is a minority of
build + key extraction + permute + check, and the inlined
merge compare beats the C micro's naive merge. Interleaved
15 rounds, output verified identical (sorted + stable
asserted in-probe), kat-llvm `-O3 -march=native -flto
--gc-sections`, child CPU time (box contended, loadavg
1.8-5.9, wall unreliable):

| bench | merge best/median cpu ms | qsort_r best/median cpu ms |
|---|---|---|
| sortBy str, 30 x 100k pooled keys (#nonstrict) | 1177.7 / 1216.9 | 1191.9 / 1250.0 |
| sortBy str, 10 x 100k built keys | 841.5 / 928.7 | 821.7 / 888.9 |
| sortBy str, 20 x 20k built keys | 211.2 / 239.9 | 210.0 / 233.7 |
| sortBy str small n=40 x200k (guard) | 1983.0 / 2048.3 | 2009.2 / 2069.0 |

Reverted rather than keep a neutral GNU-specific path;
merge stays for all triples. Lesson: C-micro sort wins do
not transfer when Kat's surrounding work dominates — the
remaining sortBy cost is key extraction/permute, not the
sort algorithm. Remaining: nursery registry-skip;
`Map.reserve` remains a main-loop API need.

## LLVM Vec.sortBy scratch leak + sorted/descending in place (2026-12-24, perf loop)

LLVM `sortBy` never freed its keys buffer, indices buffer,
or the old element buffer: `allocLive()` grew +3 per call in
`#strict` (C frees all three and stays exact), and the
registry/RSS grew with every call. Now all three are released
(`kat_gc_free`: strict release, `#nonstrict` no-op for the
collector). An already-sorted scan hit also skips the
identity permute (malloc + full copy) and a strictly-
descending hit reverses elements in place via the
`Vec.reverse` helper instead of index-reverse + permute;
both still store `cap = len`, so `capacity()` matches C
(128 -> 3 after a sorted sortBy, verified), and push-after
growth is unchanged. Interleaved 15 rounds, output verified
identical, kat-llvm `-O3 -march=native -flto --gc-sections`,
loadavg ~1.2-1.9, struct `{score, idx}` probes including
Vec build each round:

| bench | before best/median ms | after best/median ms |
|---|---|---|
| sortBy sorted, 100 x 100k | 250.08 / 266.89 | 32.36 / 35.32 |
| sortBy descending, 100 x 100k | 243.65 / 261.43 | 43.19 / 45.69 |
| sortBy small n=40 x200k | 610.06 / 634.28 | 255.00 / 264.20 |
| sortBy random, 20 x 100k (guard) | 88.95 / 93.40 | 94.09 / 96.98 |

The sorted/descending/small wins are mostly the leak: leaked
buffers faulted fresh pages and bloated the registry hash
every round. Random pays ~6% for the now-mandatory frees
(munmap/refault of scratch + old buffer; C pays the same) —
an in-place cycle permute would remove the fresh-buffer
alloc/free pair there and is the next sortBy candidate.
Binary sizes unchanged. Remaining: nursery registry-skip;
`Map.reserve` remains a main-loop API need.

## LLVM Vec.sortBy in-place cycle permute, gated (2026-12-24, perf loop)

The random-sortBy permute malloc'd a fresh exact buffer,
copied sequentially, and freed the old buffer. Following
the index permutation in place (one element temp, visited
slots marked in the scratch) removes that alloc/free pair,
but the cycle is a serial dependency chain -- each step
loads `idxs[j]` to find the next -- so it only wins where
the fresh buffer dominates. Measured window: 24-32 byte
elements at len >= 1024, outlined in
`@kat_llvm_vec_permute` (referencing the helper from a
16-byte-element sortBy regressed its already-sorted guard
32 -> 40 ms by caller code layout, so non-window types
emit the original inline fresh-buffer permute and never
reference it; the static size estimate only gates speed,
the helper re-checks the real size and length). Gross
over-reserve (`cap >= 4*len`) on the in-place paths now
shrinks for real instead of pinning spare pages; `cap =
len` / `capacity()` still matches C.

Interleaved 15 rounds, output verified identical,
kat-llvm `-O3 -march=native -flto --gc-sections`, probes
include Vec build + sortedness/stability check each round:

| bench | before best/median ms | after best/median ms |
|---|---|---|
| sortBy random 24B elem, 20 x 100k | 115.41 / 117.87 | 98.74 / 101.35 |
| sortBy random 32B elem, 20 x 100k | 133.44 / 134.23 | 99.92 / 102.84 |
| sortBy random 8B elem, 20 x 100k (guard) | 76.32 / 77.79 | 76.40 / 78.39 |
| sortBy random 16B elem, 20 x 100k (guard) | 94.66 / 97.44 | 94.67 / 97.69 |
| sortBy random 64B elem, 20 x 100k (guard) | 75.65 / 82.98 | 73.14 / 80.83 |
| sortBy small n=40 x200k (guard) | 259.45 / 263.95 | 256.50 / 261.55 |
| sortBy already-sorted, 100 x 100k (guard) | 32.49 / 33.11 | 32.90 / 35.85 |
| sortBy str key, 20 x 20k (guard) | 192.89 / 198.05 | 193.26 / 197.69 |

Ungated cycle permute for comparison (rejected): 8B
76.7 -> 110.5, 16B 95.0 -> 127.2, 64B 73.7 -> 104.5,
n=40 260.9 -> 288.9 ms best. The 24/32B win persists
over 200 rounds in one process (32B 1300.7 -> 936.9,
24B 1103.6 -> 868.9 best), so it is not a first-touch
mmap artifact. Binary sizes unchanged on every probe.
Remaining: nursery registry-skip.

## LLVM GC nursery registry-skip (2026-12-24, perf loop)

Small `#nonstrict` payloads (<=48 bytes: most strings,
closure envs, small Vec/Map buffers) no longer pay a
freelist pop plus a hash-registry insert per allocation.
They bump/pop fixed 64-byte slots in a bounded nursery
region (4096 slots, 256 KiB virtual, pages touched only
to the bump high-water) and skip the registry while
young. The collector resolves nursery words by slot
arithmetic -- exact, interior and one-past-the-end --
dead young slots recycle through a free stack, and
survivors promote in place into the registry (no moving;
conservative roots unchanged). A region full of old
survivors falls back to the freelist/registry path (a
full-flag keeps live-set builds from paying a doomed
nursery call per alloc), heap trimming returns an empty
region, and `bufFree`/`is_live`/`set_drop`/`realloc`
resolve young slots. `#strict` never allocates there.
Accounting is unchanged (`gcLive`/`allocLive` count young
objects from allocation; collections on the GC alloc
bench stay 390).

Interleaved rounds (alternating order), output verified
every run, kat-llvm `-O3 -march=native -flto
--gc-sections`, loadavg ~3 (parallel loops):

| bench | before best/median ms | after best/median ms |
|---|---|---|
| alloc GC #nonstrict, 200k strings (41 rounds) | 8.60 / 9.07 | 7.65 / 7.91 |
| alloc #strict guard (41 rounds) | 7.39 / 7.55 | 7.65 / 7.85 |
| live Vec<str> 200k build guard (15 rounds) | 91.18 / 93.26 | 92.94 / 96.04 |
| churn 200k x ~74B strings guard (25 rounds) | 18.25 / 19.17 | 17.09 / 18.45 |

GC churn lands at strict speed (the registry insert was
the remaining GC-vs-strict gap); the strict and live-build
guards pay ~3-4% (runtime text +~1 KiB, hot-path layout;
inlining the nursery alloc instead measured GC 7.43 but
strict +5%, so it stays a cold out-of-line helper).
Binary size unchanged on the alloc probe (23,120 B).
Remaining: precise GC roots/statepoints; nursery slot
size-class split (64B slots waste on 12B strings).

## LLVM #strict alloc entry specialization (2026-12-24, perf loop)

Generated `#strict` IR now calls `kat_gc_malloc_strict`,
which LTO inlines with the mode constant: strict callers
carry no nursery/collect code (the nursery branch was
predicted taken in their layout) and `--gc-sections`
drops the collector from strict binaries. The assembly
rename touches generated text only -- user string
literals are untouched. A symmetric `_gc` entry for
`#nonstrict` measured ~10% slower on the GC alloc bench
(8.49/8.81 vs 7.71/7.90 best/median ms, 41 interleaved
rounds: the full nursery/collect/slab impl force-inlined
into every caller), so `#nonstrict` keeps the generic
`kat_gc_malloc`.

Interleaved rounds (alternating order, two sessions,
output verified, kat-llvm `-O3 -march=native -flto
--gc-sections`, loadavg ~1.1-1.6):

| bench | before best/median ms | after best/median ms |
|---|---|---|
| alloc #strict, 200k strings (41x2) | 7.65-7.68 / 7.90-7.93 | 7.31-7.33 / 7.56-7.63 |
| alloc GC #nonstrict guard (41x2) | 7.67-7.70 / 7.89-7.93 | 7.67 / 7.84-7.94 |
| live Vec<str> 200k guard (21x2) | 94.71-95.01 / 98.41-99.61 | 95.57-95.70 / 98.08-98.11 |
| churn 200k x ~74B guard (31x2) | 17.08-17.19 / 17.62-17.73 | 17.05 / 17.48-17.52 |

Strict alloc ~4-5% faster (recovers the nursery guard
regression and more); strict alloc binary 23,088 ->
18,872 B (-4.2 KiB, collector sectioned out). Guards
neutral. Remaining: precise GC roots/statepoints;
nursery slot size-class split.

## LLVM one-level recursive inlining (2026-12-24, perf loop)

LLVM's inliner will not inline a function into itself --
`inlinehint`, `alwaysinline` on the recursive fn, and
`-mllvm -inline-threshold=10000` all left standalone fib at
42-44 ms where gcc's recursive inlining gets ~21 ms. So the
backend now emits, for a small self-recursive fn (<=160 IR
lines, <=64 allocas, 1-8 self-calls, never `main`), an
internal `alwaysinline` clone: the original's self-calls go
to the clone, the clone's self-calls go back to the
original, and the inliner splices exactly one recursion
level into every frame. Branching recursion halves its call
count, and duplicate subcalls LLVM can prove pure get CSE'd
(fib's two fib(n-3) subtrees become one). Inlining preserves
semantics for impure bodies -- drops/defers/panics in the
clone run once per recursive call, exactly as the call did;
fn-value references keep naming the original; mutual
recursion is untouched. Binary size unchanged on the fib
probe (14,728 B, page granularity).

Interleaved rounds (alternating order, output verified every
run, kat-llvm `-O3 -march=native -flto --gc-sections`,
loadavg ~1.0-1.7):

| bench | before best/median ms | after best/median ms |
|---|---|---|
| fib(35), constant arg (21 rounds) | 42.41 / 44.53 | 2.89 / 3.23 |
| fib runtime args, 200 x fib(24+i%5) (15) | 135.21 / 139.10 | 13.86 / 14.52 |
| ack(3,9) (21) | 29.64 / 30.79 | 27.58 / 28.04 |
| allocating recursion build(12) x20k (21) | 9.13 / 9.46 | 8.34 / 8.76 |
| deep linear recursion depth(200k) guard (21) | 0.90 / 1.00 | 0.93 / 1.04 |
| alloc #strict guard (41) | 7.36 / 7.56 | 7.33 / 7.51 |
| alloc GC #nonstrict guard (41) | 7.67 / 7.91 | 7.69 / 7.91 |
| loop guard (21) | 1.81 / 1.90 | 1.81 / 1.91 |
| live Vec<str> 200k guard (15) | 93.84 / 100.01 | 94.28 / 96.49 |

Honest note: fib(35)'s 15x is partly the constant argument
plus purity CSE, not raw call overhead -- the runtime-arg
row (9.7x) is the defensible number, and even that is
mostly duplicate-subcall elimination, which only pure
branching recursion gets. Ackermann (no duplicate
subcalls) gains ~7%, allocating recursion ~8%. The old
"fib kat-llvm 42.3 vs kat-gcc 19.8" gap is closed and
reversed on this shape; gcc C fib(35) measured 21.16 ms
best in the same session.

Also measured and rejected this run: 32-byte nursery slots
(payload <=16) -- alloc GC neutral (7.68/8.01 -> 7.73/8.04,
41 rounds; the 512-slot cycle footprint is not the
bottleneck) and mid-size ~30B churn +25% (13.19/13.74 ->
16.52/17.48) because 17-48B payloads lose registry-skip.
A two-class nursery would keep the mid path but buy ~0 on
the small path, so it is not worth its collector scan cost.
Remaining: precise GC roots/statepoints; mutual-recursion
inlining (SCC clone) if a bench ever shows it mattering.

## LLVM mode-specialized release entries (2026-12-24, perf loop)

Same shape as the strict alloc entry, release side:
generated `#strict` IR renames drop/retain/free/set_drop
calls to mode-constant `_strict` entries in `llvm_gc.c`
(no `kat_gc_strict` load/branch per scope exit; set_drop
skips the nursery probe strict never uses). Deliberately
not `always_inline` -- force-inlining release into every
drop-glue loop bloated the vec_strict probe +4 KiB for no
measured gain; LTO inlines where it pays. `#nonstrict`
drop/retain/free were pure no-ops (user glue was already
gated off; only runtime helpers -- map rehash, vec
shrink/permute, pad, https, spawn entry -- still called
them), so those call lines are now deleted at assembly;
set_drop and `kat_gc_free_buf` stay. Semantics identical
by construction: the deleted callees early-returned.

Interleaved rounds (alternating order, output verified,
kat-llvm `-O3 -march=native -flto --gc-sections`,
loadavg ~1.3-1.5):

| bench | before best/median ms | after best/median ms |
|---|---|---|
| alloc #strict 200k (31) | 7.33 / 7.58 | 7.28 / 7.53 |
| closure churn #strict 200k (31) | 2.43 / 2.72 | 2.36 / 2.52 |
| vec churn #strict 200k x Vec<str>8 (11) | 140.57 / 143.13 | 140.03 / 141.15 |
| map churn GC 100k x Map8 (11) | 22.45 / 23.36 | 21.08 / 21.76 |
| alloc GC guard (31) | 7.71 / 7.88 | 7.67 / 7.91 |
| vec churn GC guard (11) | 152.36 / 154.31 | 153.21 / 154.88 |
| live Vec<str> 200k guard (11) | 95.46 / 98.46 | 94.08 / 98.62 |

Small but real where drop/set_drop/rehash-free density is
high (closure, map); binary sizes unchanged. Remaining:
precise GC roots/statepoints; mutual-recursion SCC clone.

## LLVM fused interpolation builder (2026-12-24, perf loop)

Multi-piece string interpolation on the LLVM backend used
to chain concatenations -- `"item-{i}-{j}"` was
`concat_i64` + `concat` + `concat_i64`, three allocations
and three drops per string. Decomposing the vec churn
probe showed the Vec around it was nearly free
(Vec<i64> push x8: 3.58 ms; Vec<str> of literals: 6.56;
reserve(8) neutral) while the interpolation alone cost
146 ms per 1.6M strings. `gen_interp` now evaluates
pieces strictly left to right (text lengths constant, str
pieces `strlen`, i64 digits rendered into a stack tmp --
no `strOf` allocation), then fills ONE malloc with a
`memcpy`/`i64_copy` per piece. Owned str pieces are
tracked and dropped at statement end exactly as before,
spilled so a collecting malloc sees them as roots;
`allocLive()` after is unchanged (0 in #strict, matching
C99 byte-for-byte on the check probe incl. INT64_MIN).

Interleaved rounds (alternating order, output verified
every run, kat-llvm `-O3 -march=native -flto
--gc-sections`, loadavg ~0.8-1.3):

| bench | before best/median ms | after best/median ms |
|---|---|---|
| `"item-{i}-{j}"` x1.6M #strict (15) | 147.06 / 148.29 | 52.34 / 53.29 |
| vec churn #strict 200k x Vec<str>8 (15) | 138.75 / 141.31 | 46.40 / 48.14 |
| `"item-{i}-{j}"` x1.6M GC (15) | 157.13 / 161.74 | 56.09 / 57.22 |
| vec churn GC 200k x Vec<str>8 (15) | 144.52 / 150.17 | 54.18 / 55.37 |
| `"hi {name} {i}"` x200k #strict (21) | 18.05 / 19.41 | 7.68 / 8.21 |
| `"item-{i}"` x200k guard (21) | 7.52 / 8.06 | 7.43 / 7.96 |
| alloc #strict guard (21) | 7.25 / 7.57 | 7.28 / 7.56 |
| loop guard (21) | 15.80 / 16.02 | 15.97 / 16.13 |
| fib runtime guard (21) | 14.02 / 14.55 | 13.83 / 14.93 |

~2.8-3x wherever interpolation has 3+ pieces; the
2-piece shape was already one allocation and is
unchanged. Binary size: strs probe 22,976 -> 18,872 B
(concat helpers sectioned out), vec probe unchanged.
Also measured this run: mutual-recursion SCC cloning is
unneeded -- LLVM already inlines mutual pairs one level
(mutual fib runtime args 13.84/14.06 vs self-recursive
clone 13.70/14.07 ms; mutual ack 27.37/28.71; non-tail
mutual count loop-converted, 1.02/1.22 vs self
1.00/1.27). Remaining: precise GC roots/statepoints;
concat chains (`a + b + c`) still allocate per `+`.

## LLVM fused concat chains (2026-12-24, perf loop)

`a + b + c` on the LLVM backend allocated per `+` --
`"item-" + strOf(i) + "-" + strOf(j)` was `concat_i64` +
`concat` + `concat_i64`, three allocations and three drops
per string, the same shape fused interpolation removed.
`gen_bin` now flattens a 3+-operand str chain, evaluates
operands strictly left to right (literal lengths constant,
`strOf(i64)` digits into a stack tmp, other operands
`strlen`), then fills ONE malloc via the shared
`_emit_fused_str` builder. Fresh owned operands are tracked
and dropped at statement end exactly as before, spilled so
a collecting malloc sees them as roots; 2-operand concat
keeps the `kat_llvm_concat`/`_i64` paths. `#strict`
`allocLive()` still ends at 0; C99 still allocates per `+`.

Interleaved rounds (alternating order, output verified
every run, kat-llvm `-O3 -march=native -flto
--gc-sections`, loadavg ~0.8-1.2, 21 rounds):

| bench | before best/median ms | after best/median ms |
|---|---|---|
| `"item-"+strOf(i)+"-"+strOf(2i)` x400k #strict | 38.22 / 39.24 | 19.87 / 20.25 |
| `a+b+c+d` runtime strs x400k #strict | 35.47 / 36.93 | 19.34 / 20.05 |
| `"item-"+strOf(i)+"-"+strOf(2i)` x400k GC | 43.86 / 46.31 | 20.31 / 21.16 |
| alloc #strict guard (`"item-"+strOf(i)` x200k) | 7.31 / 7.61 | 7.39 / 7.63 |
| interp `"hi {name} {i}"` x200k guard | 7.45 / 7.80 | 7.58 / 7.85 |
| loop guard | 15.88 / 16.39 | 15.98 / 16.47 |
| fib runtime guard | 14.05 / 14.29 | 13.90 / 14.56 |

~1.9x #strict, ~2.2x GC on 4-operand chains; guards
neutral. Binary size: strict chain probe 22,976 -> 18,872 B
(concat helpers sectioned out), vars probe 27,072 ->
22,976 B, GC probe unchanged. Remaining: precise GC
roots/statepoints.

## LLVM single-pass split/lines (2026-12-24, perf loop)

`split`/`lines` codegen called `count` then `part(i)` per
piece, and `part(i)` rescanned from the start of the text
-- plus `substring` strlen of the whole remaining tail --
so splitting real CSV/log text was O(n^2): 20k fields took
15 s, 20k lines 38 s. `kat_llvm_split_into` /
`kat_llvm_lines_into` now walk once (`strstr` per separator,
`strchr` per line), copying each piece with a bounded
`kat_llvm_part_copy` that replicates `substring(start, 0, n)`
UTF-8 snapping exactly without the tail strlen. Vec growth
and len-incremental push match the old loop, so capacity,
`allocLive()` (0 after drop in #strict) and GC-visible
state are unchanged; pieces are byte-identical to C99 on
the edge probe (empty text/sep, adjacent/trailing/overlapping
seps, UTF-8 empty-sep snapping, CRLF, lone CR, no final
newline). C99 still rescans per piece.

Interleaved rounds (alternating order, output verified,
kat-llvm `-O3 -march=native -flto --gc-sections`,
loadavg ~2.2):

| bench | before best/median ms | after best/median ms |
|---|---|---|
| split 2k fields x20 #strict (15) | 151.26 / 154.77 | 2.16 / 2.75 |
| lines 2k lines x20 #strict (15) | 315.46 / 318.20 | 2.37 / 2.88 |
| split 2k fields x20 GC (11) | 162.78 / 165.90 | 6.13 / 7.00 |
| `"item-"+strOf(i)` x200k guard (21) | 7.25 / 7.46 | 7.22 / 7.42 |

Single-run large probes (same flags): split 20k fields
x20 15,057 -> 13.0 ms; lines 20k lines x20 38,221 ->
17.9 ms. Binary size 27,200 -> 27,208 B. Remaining:
precise GC roots/statepoints.

## LLVM strstr replace, adaptive density (2026-12-24, perf loop)

`kat_llvm_replace` count and fill loops `strncmp`'d at every
byte offset and copied non-match bytes one by one. Both
phases now jump hit-to-hit with glibc `strstr` (vectorized
search); fill `memcpy`s the span between hits plus the
replacement. Pure strstr regressed dense text badly
(`"ab"` x60k: 9 -> 87 ms -- call overhead per 2-byte hit),
so density is checked at power-of-two hit counts (>= 16,
window since last check): average gap under 16 bytes
restarts counting on the old byte loop and fills byte-wise;
a sparse head turning dense is caught at the next power of
two. All allocas moved to the entry block -- non-entry
allocas alone cost the dense path ~18%. Semantics
unchanged: non-overlapping left-to-right, empty/overlong/
no-match copies, 256 MiB ceiling, one allocation;
byte-identical to C99 on the edge probe (overlap, empty
from, dense, sparse-head/dense-tail, UTF-8 needle). C99
replace still byte-loops.

Interleaved rounds (alternating order, output verified,
kat-llvm `-O3 -march=native -flto --gc-sections`,
loadavg ~1.8):

| bench | before best/median ms | after best/median ms |
|---|---|---|
| replace sparse fox->wolf, 180KB x50 #strict (25) | 21.01 / 21.64 | 9.08 / 9.27 |
| replace dense ab->xyz, 120KB x50 #strict (25) | 8.99 / 9.24 | 8.43 / 8.64 |
| replace no-match zebra, 180KB x50 #strict (25) | 42.13 / 47.64 | 2.04 / 2.32 |
| replace sparse GC (15) | 24.66 / 51.76 | 11.38 / 11.85 |
| `"item-"+strOf(i)` x200k guard (21) | 7.27 / 7.48 | 7.30 / 7.44 |

Binary size 18,896 -> 18,904 B. Remaining: precise GC
roots/statepoints; C99 replace/split/lines still byte-loop/
rescan (core owns katc.py).

## LLVM repeat/pad doubling memcpy (2026-12-24, perf loop)

`kat_llvm_pad` filled the pad run byte-by-byte with an
`srem` per byte; `kat_llvm_repeat` memcpy'd once per copy.
Both now seed one pattern copy and double with `memcpy`
from the already-filled prefix (log2 copies), allocas in
the entry block. Semantics unchanged, including padStart's
phase shift when the excess pad is trimmed from the left,
empty/negative repeat, 256 MiB ceilings, one allocation;
edge probe byte-identical before/after and vs C99.

Interleaved rounds (alternating order, output verified,
kat-llvm `-O3 -march=native -flto --gc-sections`,
loadavg ~0.9, two bench passes agreeing):

| bench | before best/median ms | after best/median ms |
|---|---|---|
| padStart+padEnd 120KB x50 #strict (25) | 44.05 / 44.86 | 5.82 / 6.21 |
| repeat "ab" x60k, 120KB x50 #strict (25) | 1.15 / 1.30 | 1.21 / 1.30 |
| repeat "x" x120k x50 #strict (25) | 1.14 / 1.25 | 1.17 / 1.27 |
| repeat 45B chunk x2700 guard (25) | 1.23 / 1.54 | 1.21 / 1.49 |

Repeat was already memcpy-bound and stays neutral (the
win is pad, ~7.5x); doubling keeps repeat at log copies
for tiny patterns. Pad binary 22,976 -> 18,880 B.
Remaining: precise GC roots/statepoints; C99 pad/replace/
split/lines still byte-loop/rescan (core owns katc.py).

## LLVM toUpper/toLower ASCII SWAR (2026-12-24, perf loop)

`kat_llvm_case` called `kat_llvm_utf8_decode` +
`kat_llvm_case_map` per codepoint even for plain ASCII.
It now flips 8 ASCII bytes at a time with a SWAR range
mask (branchless `(w|0x8080..)-base` high-bit test,
formula verified over 400k random words), scalar-flips
the <8 tail, and hands any byte >= 128 to the existing
decode/map/encode path, re-entering the fast loop after
each multi-byte codepoint. Semantics unchanged
(Latin/Greek/Cyrillic maps, ß/÷/× unchanged, invalid
UTF-8 skipped one byte, one allocation); edge probe
byte-identical before/after and vs C99.

Interleaved rounds (alternating order, output verified,
kat-llvm `-O3 -march=native -flto --gc-sections`,
loadavg ~2.6, two bench passes agreeing):

| bench | before best/median ms | after best/median ms |
|---|---|---|
| toUpper+toLower 120KB ASCII x50 #strict (25) | 28.76 / 29.52 | 4.33 / 4.66 |
| toUpper+toLower mixed Unicode 152KB x50 #strict (25) | 50.69 / 51.84 | 43.54 / 44.92 |
| `"item-"+strOf(i)` x200k guard (25) | 7.28 / 7.60 | 7.29 / 7.68 |

Scalar-only ASCII loop measured 14.9/15.2 ms on the
first bench; SWAR takes it to ~4.4. Mixed text stays
bound by the per-codepoint Unicode path. Binary size
unchanged (22,984 B). Remaining: precise GC
roots/statepoints; C99 case/replace/pad still
per-codepoint/byte-loop (core owns katc.py).

## LLVM vec_join single-strlen / stpcpy copy (2026-12-24, perf loop)

`kat_llvm_vec_join` strlen'd every element twice (measure
pass + copy pass) and memcpy'd separator and element
separately. The copy phase now memcpy's the separator
(known length) and `stpcpy`'s each element, which returns
the end pointer: one strlen + one scan-copy per element,
same single allocation, alloc count/GC state unchanged.
`stpcpy` is POSIX; the LLVM backend is linux-only
(pthread/ucontext already assumed). Semantics unchanged
(empty vec/elems/separator, unicode); edge probe
byte-identical vs C99. GC `gcLive()` probe moved 20003 ->
20004 pre-collect (conservative-scan layout, same effect
as the replace slice).

Interleaved rounds (alternating order, output verified,
kat-llvm `-O3 -march=native -flto --gc-sections`,
loadavg ~1.9):

| bench | before best/median ms | after best/median ms |
|---|---|---|
| 20k short elems join x50 #strict (25) | 12.79 / 14.34 | 9.68 / 11.97 |
| 200x600B elems join x1000 #strict (25) | 9.82 / 10.08 | 8.36 / 8.64 |
| 4 elems join x200k guard #strict (25) | 11.35 / 13.63 | 9.04 / 9.85 |
| 20k short elems join x50 #nonstrict (25) | 21.47 / 25.04 | 17.99 / 19.83 |

Binary 27,208 -> 27,216 B. Remaining: precise GC
roots/statepoints; C99 join may still double-strlen
(core owns katc.py, unverified here).

## LLVM substring bounded strnlen (2026-12-24, perf loop)

`kat_llvm_substring` strlen'd the whole string even for
`substring(big, 0, 12)`. When `len >= 0` and
`clampedStart + len + 1` cannot overflow, the scan is now
`strnlen(s, end + 1)`: exact when the real length is at most
`end`, and when the string is longer the capped length
`end + 1` leaves every clamp and the UTF-8 snap-end byte
check deciding identically. Negative `len` ("to the end")
and overflow-risk start/len keep the full `strlen`.
Semantics unchanged (clamps, snap, one allocation); edge
probe byte-identical before/after and vs C99, including
`INT64_MAX` start/len and negative len.

Interleaved rounds (alternating order, output verified,
kat-llvm `-O3 -march=native -flto --gc-sections`,
loadavg ~1.6, two passes agreeing):

| bench | before best/median ms | after best/median ms |
|---|---|---|
| substring(600KB, 0, 12) x2000 #strict (25) | 14.41 / 14.97 | 1.44 / 1.70 |
| substring(600KB, 300000, 12) x2000 #strict (25) | 14.63 / 15.23 | 8.35 / 8.64 |
| substring(600KB, 599988, 12) x2000 guard #strict (25) | 14.68 / 15.34 | 15.07 / 15.75 |
| substring(600KB, 0, 12) x2000 #nonstrict (25) | 15.03 / 15.45 | 1.99 / 2.18 |

Tail slices pay ~3%: glibc `strnlen` is slightly slower
than `strlen` when the bound covers the whole string.
Binary 18,888 -> 18,896 B. Remaining: precise GC
roots/statepoints; C99 substring may still full-strlen
(core owns katc.py, unverified here).

## LLVM charCount SWAR wide half (2026-12-24, perf loop)

`kat_llvm_char_count` called `kat_llvm_utf8_cont` per byte.
LLVM auto-vectorized that loop, so a plain 8-byte SWAR loop
measured 2.3x slower (43.3 vs 18.5 ms on the bench below) and
was not kept. The landed form: a small scalar wrapper for
strings under 32 bytes (stays inlinable; the fused SWAR body
stopped inlining and small-string calls regressed ~60%), and
a wide half processing four independent 8-byte words per
iteration -- continuation mask `w & ~(w << 1) & 0x8080..`,
chars = 32 - popcount of the four masks -- then one word,
then a scalar tail. Semantics unchanged (non-continuation
bytes count, invalid UTF-8 included, no allocation); edge
probe byte-identical before/after and vs C99.

Interleaved rounds (alternating order, output verified,
kat-llvm `-O3 -march=native -flto --gc-sections`, loadavg
~2-3; raw benches index a Vec of 64 distinct ~600 KB strings
so the call cannot hoist, setup included in both sides):

| bench | before best/median ms | after best/median ms |
|---|---|---|
| charCount 600 KB ascii x2000 #strict (11) | 135.89 / 143.31 | 128.80 / 139.08 |
| charCount 700 KB unicode x2000 #strict (11) | 162.19 / 172.65 | 150.18 / 156.91 |
| charCount 600 KB ascii x2000 #nonstrict (11) | 137.34 / 141.55 | 107.96 / 112.73 |
| charCount 16 B x200k guard #strict (25) | 1.07 / 1.32 | 1.07 / 1.54 |

Side effect, honestly separate from raw speed: the inlinable
wrapper lets LLVM prove repeated `charCount(sameString)` pure
and hoist it out of a loop (500x charCount of one 600 KB
string: 19.2/20.8 -> 1.8/2.2 ms, which is hoisting, not
counting). Binary size unchanged (27,200 B raw bench).
Remaining: precise GC roots/statepoints; C99 charCount is
core's katc.py.

## LLVM byteAt/codepointAt bounded strnlen (2026-12-24)

`byteAt`/`codepointAt` strlen'd the whole string for one
index. Negative i now returns unscanned; small i
(byteAt < 4096, codepointAt <= 4092) uses
`strnlen(s, 4096)` -- exact below 4096, capped above it
where the gate/truncation decisions are identical
(decode needs ls only for i + n <= ls, n <= 4); larger i
keeps full strlen. The bound is FIXED, not i + 1 / i + 4:
a varying bound cannot hoist out of a caller loop and
measured a tail-index loop at 1.6 -> 275 ms, while the
fixed bound and strlen are both loop-invariant and hoist
exactly as the old strlen did (head/tail same-string
loops neutral below).

Interleaved 25 rounds, output verified, kat-llvm
`-O3 -march=native -flto --gc-sections`, loadavg ~1.3-1.6.
Distinct bench indexes a Vec of 64 distinct ~600 KB
strings (setup included both sides, dominates the after
number); head/tail reuse one string (hoisting case):

| bench | before best/median ms | after best/median ms |
|---|---|---|
| byteAt+codepointAt distinct 600 KB head x2000 #strict | 59.94 / 68.16 | 31.02 / 33.06 |
| same #nonstrict | 64.50 / 72.32 | 34.23 / 35.75 |
| same-string head x20000 guard | 1.51 / 2.04 | 1.50 / 2.07 |
| same-string tail x20000 guard | 1.46 / 1.73 | 1.46 / 1.65 |

Edge probe byte-identical before/after (negatives, empty,
INT64_MAX, UTF-8 leads/continuations, 4092/4093/4095/4096
boundary in the regression test, tail codepoint).
Sizes unchanged on benches; edge +8 B. Remaining:
precise GC roots/statepoints; parse_i64 per-digit udiv
overflow check candidate; C99 byteAt/codepointAt may
still full-strlen (core owns katc.py).

## LLVM parseI64 digit check (2026-12-24)

`kat_llvm_parse_i64` tested each digit with two signed
compares and an `and`; now one `sub 48` + `icmp ule 9`
(the subtracted digit feeds the accumulator). The
saturation `udiv` by constant 10 stays: the optimizer
already lowers it to a magic multiply, and a
fixed-threshold compare (`v > 922337203685477580`, or
equal with digit above the MAX/MIN remainder 7/8)
measured 12.26/12.55 -> 14.67/14.91 ms on the long bench
below and was rejected.

Interleaved 25 rounds, output verified, kat-llvm
`-O3 -march=native -flto --gc-sections`, loadavg ~1.4.
Benches index a Vec of 64 distinct numeric strings
(no hoisting), `total += parseI64(v[i % 64]) & 1023`:

| bench | before best/median ms | after best/median ms |
|---|---|---|
| 18-digit x300000 #strict | 12.72 / 13.47 | 11.05 / 11.78 |
| 18-digit x300000 #nonstrict | 12.59 / 13.36 | 11.08 / 11.61 |
| 4-digit x1000000 #strict | 11.74 / 12.29 | 9.76 / 10.45 |

Edge probe (saturation at MAX/MIN +/-1, leading zeros,
sign/space/junk, empty, `/`/`:` digit neighbours)
byte-identical before/after and vs C99. Sizes unchanged.
Remaining: precise GC roots/statepoints.

## LLVM trim SWAR word skip + direct copy (2026-12-24)

`kat_llvm_trim` strlen'd, scalar-scanned front/back calling
`kat_llvm_is_space` per byte, then called `kat_llvm_substring`,
which rescanned (bounded `strnlen`) before copying -- three
passes over padded input. Now: inline space test (`c == 32` or
`c - 9 ule 4`), phi loops, direct alloc+memcpy of the trimmed
span (both boundaries sit next to ASCII space bytes or the
string ends, so substring's UTF-8 snap was always a no-op
here). Strings >= 32 bytes go to a wide half that skips
all-whitespace 8-byte words, four at a time, with a SWAR mask
(eq-32 haszero mask OR 9..13 range mask; `>= 0x80` aliases
137..141 excluded via `~w`). Formula verified exhaustively per
position/byte/fill plus 2M biased random words. Semantics
unchanged (same six space bytes, one allocation, input
untouched); edge probe byte-identical before/after and vs C99.

Interleaved 25 rounds, output verified, kat-llvm
`-O3 -march=native -flto --gc-sections`, loadavg ~1.0-1.3.
Benches index a Vec of 64 distinct strings (setup included):

| bench | before best/median ms | after best/median ms |
|---|---|---|
| trim 60 KB spaces + abN + 60 KB tabs x2000 #strict | 164.46 / 169.89 | 24.96 / 25.93 |
| trim 120 KB all spaces x2000 #strict | 155.57 / 162.09 | 24.91 / 25.65 |
| trim 60 KB pad x2000 #nonstrict | 154.84 / 158.52 | 30.83 / 31.67 |
| trim 120 KB content guard x500 #strict | 10.81 / 11.73 | 10.12 / 10.96 |
| trim small x200000 guard #strict | 7.17 / 7.50 | 6.62 / 6.87 |

Binary 27,208 -> 27,200 B. Remaining: precise GC
roots/statepoints; C99 trim may still scalar-scan + substring
(core owns katc.py, unverified here).

## LLVM startsWith first-byte gate (2026-12-24)

`kat_llvm_starts_with` strlen'd the whole prefix before
`strncmp` could look at byte 0, so a 600 KB prefix
differing at the first byte cost a 600 KB scan to answer
false. A loop-free first-byte gate now answers the empty
prefix and byte-0 mismatch inline; everything else keeps
the old `strlen`+`strncmp` exactly. Scalar-head (16/128 B)
and chunked `strnlen`/`strncmp` variants were measured
and rejected: the head loop blocked inlining/LICM (+18%
long match, +31%..3x on a 100-byte prefix), chunking was
+31% on long match and ~2x on 100-byte prefixes.

Interleaved 25 rounds, output verified, kat-llvm
`-O3 -march=native -flto --gc-sections`, loadavg ~1.7-2.9.
Long benches index Vecs of 64 distinct ~600 KB strings
(setup included both sides, dominates the after number
on mismatch):

| bench | before best/median ms | after best/median ms |
|---|---|---|
| startsWith 600 KB prefix, mismatch byte 0, x2000 #strict | 93.39 / 98.71 | 62.65 / 66.03 |
| same #nonstrict | 109.70 / 115.88 | 74.17 / 79.73 |
| mismatch byte 100 guard x2000 #strict | 94.44 / 101.30 | 97.82 / 103.51 |
| distinct 600 KB prefix match guard x2000 #strict | 180.08 / 200.14 | 167.64 / 203.63 |
| short prefixes (match/mismatch) x200000 guard | 3.81 / 3.97 | 2.99 / 3.23 |
| 100 B prefix match x200000 guard | 3.02 / 3.20 | 3.00 / 3.24 |

Honest cost: with one loop-invariant 600 KB matching
prefix reused for every call, the gate makes the
`strlen` conditional so it no longer hoists out of the
caller loop (84.49/88.21 -> 97.92/102.24 ms); distinct
prefixes (above) are neutral, and short/medium prefixes
are neutral-to-faster. Edge probe byte-identical
before/after and vs C99; binary sizes unchanged.
Remaining: precise GC roots/statepoints; C99 startsWith
is core's katc.py.

## LLVM endsWith bounded suffix scan (2026-12-24)

`kat_llvm_ends_with` strlen'd both strings then
`strcmp`'d the tail, so `endsWith(short, hugeSuffix)`
scanned the whole suffix to answer false and
`endsWith(huge, "")` scanned the whole string to answer
true. A first-byte gate now answers the empty suffix
inline, `strnlen(suf, ls + 1)` caps the suffix scan (a
capped `lf = ls + 1` still proves `lf > ls`; `lf <= ls`
is exact), and `strncmp(tail, suf, lf)` replaces
`strcmp` since the length is already known.

Interleaved 25 rounds, output verified, kat-llvm
`-O3 -march=native -flto --gc-sections`, loadavg ~1.9.
Benches index Vecs of 64 distinct strings (setup
included both sides):

| bench | before best/median ms | after best/median ms |
|---|---|---|
| endsWith short s, 60 KB suffix, x20000 #strict | 30.07 / 31.03 | 4.21 / 4.58 |
| same #nonstrict | 33.75 / 35.23 | 6.29 / 6.79 |
| endsWith 60 KB s, empty suffix, x20000 #strict | 29.67 / 31.23 | 4.05 / 4.45 |
| short suffixes (match/mismatch) x200000 guard | 4.41 / 4.59 | 4.22 / 4.48 |
| distinct 30 KB suffix match guard x2000 | 10.66 / 11.34 | 10.84 / 11.51 |
| 100 B suffix match x200000 guard | 4.60 / 4.88 | 4.57 / 4.84 |
| loop-invariant 30 KB match guard x2000 | 1.09 / 1.27 | 1.11 / 1.25 |

Edge probe byte-identical before/after and vs C99;
short-bench binary size unchanged 27,208 B (edge
+8 B). Remaining: precise GC roots/statepoints; C99
endsWith is core's katc.py.

## LLVM contains/indexOf strchr: measured, rejected (2026-12-24)

Empty-needle gate + single-byte `strchr` instead of
`strstr` in `kat_llvm_contains`/`kat_llvm_index_of`:
glibc `strstr` already special-cases both (C micro:
empty 0.00 ms; 1-char late hit strstr 26.9 vs strchr
27.4-41.4 ms). Kat interleaved 25, verified, kat-llvm
`-O3 -march=native -flto --gc-sections`: 1-char late
6.32/6.63 -> 8.23/8.67 ms, 1-char miss 6.47/7.50 ->
8.21/9.03, short 2.07/2.31 -> 2.81/3.44, two-char
guard 7.51/8.11 -> 10.26/11.60, empty/long neutral.
Reverted; plain `strstr` stays. Do not retry without
a different libc.

## LLVM Map<str> key eq strcmp handoff (2026-12-24)

Map probe equality was an inline byte loop for the
whole key (short keys avoid a `strcmp` PLT call), so
long keys compared byte-by-byte. The loop now hands
off to vectorized `strcmp` after 16 equal bytes (it
rescans those 16, trivial); mismatch/NUL inside the
head never pays the call. Semantics identical.

Interleaved 25 rounds, output verified, kat-llvm
`-O3 -march=native -flto --gc-sections`, loadavg
~1.9-2.2. Benches index Vecs of 64 distinct query
strings (setup included both sides):

| bench | before best/median ms | after best/median ms |
|---|---|---|
| Map getOr 2000 B keys hit x20000 #strict | 111.16 / 112.94 | 89.94 / 91.18 |
| same #nonstrict | 112.23 / 124.70 | 90.18 / 90.92 |
| Map getOr 60 B keys hit x100000 #strict | 18.91 / 19.19 | 14.86 / 15.14 |
| Map getOr 2000 B keys miss guard x20000 | 87.37 / 88.73 | 87.64 / 88.13 |
| Map getOr short keys guard x200000 | 4.02 / 4.18 | 3.65 / 3.82 |

Miss stays hash-bound (FNV-1a over the long key is
the remaining cost; changing it would break C99
slot-order parity). Edge probe (keys at 15/16/17 B
handoff boundary, 2000 B tail-differing, UTF-8)
byte-identical before/after and vs C99; short-bench
binary +8 B. Remaining: precise GC roots/statepoints.

## LLVM Vec reverse word swaps + small-side rotate memmove (2026-12-24)

`reverse()` swapped through three runtime-size `memcpy`
calls per pair; 8-byte elements already folded to a
vectorized loop via the call-site constant size, but
16-byte elements did not. A shared reversal-range helper
now has index loops with 8/16-byte load/store swaps
(generic memcpy loop for other sizes; a pointer-induction
8-byte loop measured 2x slower). `rotateLeft/Right`
triple-reverses (~len swaps, both-ends access); when the
smaller side is <= 64 KiB it now branches to an
out-of-line memmove path (stack tmp <= 8 KiB, registered
heap tmp above, freed before return). The branch-only
dispatcher matters: inlining the memmove paths into
`vec_rotate` stopped it inlining into callers, `%size`
stopped being a call-site constant, and large-k triple
reversal regressed 6.8 -> 17.1 ms; an out-of-line
reversal loop with runtime bounds does not vectorize
either, and a 400 KiB heap-tmp rotate-by-half measured
8.5 ms (alloc/page faults) vs 6.9 inlined triple.

Interleaved 25 rounds, output verified, kat-llvm
`-O3 -march=native -flto --gc-sections`, loadavg ~0.8:

| bench | before best/median ms | after best/median ms |
|---|---|---|
| rotateLeft/Right(1) pair, 100k i64, x100 #strict | 9.52 / 9.86 | 4.54 / 4.95 |
| rotateLeft/Right(100) pair, 100k i64, x100 | 6.43 / 6.84 | 4.64 / 4.87 |
| rotateLeft/Right(1) pair, 100k Pair(16B), x100 | 26.40 / 27.12 | 8.19 / 8.60 |
| reverse 100k Pair(16B) x200 #strict | 14.36 / 14.77 | 10.47 / 10.90 |
| reverse 100k i64 x200 guard | 4.26 / 4.47 | 4.28 / 4.49 |
| reverse 100k i64 x200 #nonstrict guard | 4.97 / 5.31 | 5.04 / 5.23 |
| rotateLeft(50000) 100k i64 x200 guard | 6.98 / 7.36 | 6.93 / 7.31 |
| reverse 100k Triple(24B) x200 guard | 25.83 / 26.86 | 25.64 / 26.64 |
| reverse 100k bool x200 / 16 i64 x200000 guards | 1.48 / 0.98 | 1.46 / 0.97 |

Edge probes (empty/singleton, str/Pair/Triple
reverse+rotate, heap-tmp rotate of 2000 i64, allocLive)
byte-identical before/after and vs C99, #nonstrict under
KAT_GC_STRESS; rotate bench binary +8 B. Remaining:
precise GC roots/statepoints.

## LLVM shuffle/randomI64 single-draw bounded random (2026-12-24)

`vec.shuffle()` called the generic `randomI64(0, i)` per
step: 2x glibc `rand()` plus a 64-bit `urem`. Measured
decomposition: inlining the draw alone was neutral (LTO
already inlined it) and replacing `urem` with Lemire
multiply-high alone was ~1% -- glibc `rand()` itself
(~25 ns/call, locked) is the cost. Span <= 2^31 now takes
one `rand()` with `j = (r1 * span) >> 31` (high bits,
bias < span / 2^31); larger spans keep two draws with
`mulhu(r << 1, span)` (`r << 1` because `rand()` is
31-bit, so `r < 2^63`). `randomI64` uses the identical
draw, so shuffle stays Fisher-Yates via the same bounded
random; the seed is still time^pid and no deterministic
sequence is promised (C99 keeps 2x `rand()` + modulo --
observable semantics, bounds and distribution, match).
Seed check hoisted before the shuffle loop, only when
len > 1 (empty/singleton still never seed).

Interleaved 15 rounds, output verified (permutation sums
/ in-range counts / distribution buckets), kat-llvm
`-O3 -march=native -flto --gc-sections`, loadavg ~1.1-1.5
(parallel loops building; medians noisy, bests stable):

| bench | before best/median ms | after best/median ms |
|---|---|---|
| shuffle 100k i64 x50 #strict | 356.73 / 387.15 | 167.61 / 197.87 |
| same #nonstrict | 362.86 / 390.39 | 194.24 / 199.32 |
| shuffle 100k Pair(16B) x50 | 357.78 / 398.80 | 196.44 / 200.83 |
| shuffle 100k Triple(24B) x50 | 390.19 / 393.99 | 198.65 / 203.04 |
| shuffle 16 i64 x200000 | 316.47 / 331.80 | 127.77 / 188.06 |
| shuffle 10k str x200 | 138.24 / 215.02 | 84.46 / 111.72 |
| randomI64(0,99999) x5M | 273.81 / 278.25 | 140.52 / 141.76 |
| randomI64(0,5) x600k buckets | 34.53 / 36.87 | 17.79 / 18.51 |

Edge probes (empty/singleton, i64/Pair/str/bool
permutation, swapped/negative/full-range randomI64,
600k-draw distribution buckets) identical before/after
and vs C99 on deterministic lines, #nonstrict under
KAT_GC_STRESS; binary size unchanged 27,232 B. Remaining:
precise GC roots/statepoints; a private PRNG would go
faster still but changes RNG design/threading -- not a
perf-loop call.
