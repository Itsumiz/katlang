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
