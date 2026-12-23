#!/usr/bin/env python3
"""Perf loop 2026-12-23: LLVM GC/registry hot-path speedups.

1. Single-thread lock fast path: tracked alloc/drop skip the
   registry pthread_mutex until the first spawn flips
   kat_gc_multi (parent side, before pthread_create); after
   that every hot path locks exactly as before.
2. Collector root/heap scan: words outside the tracked heap
   range skip the binary search, exact payload bases are
   found via the registry hash in O(1), interior pointers
   still fall through to the binary search; sorted/work
   scratch buffers are cached across cycles.
3. Capped size-class freelist recycles small dead chunks
   (strict drop / bufFree / sweep) instead of glibc bin
   work; kat_gc_malloc/kat_gc_free are LTO-inlinable (the
   collector entry points stay noinline, so roots still
   spill across the collect call).
4. Registry insert takes the first tombstone on its probe
   chain immediately (a fresh/freelist chunk can never
   already be registered, so the duplicate-check probe to
   an empty slot was pure waste after a sweep left the
   table half tombstones).
5. Collector live-set sort is lazy (only an exact-miss word
   inside the heap range -- an interior-pointer candidate --
   forces it) and, at >=4096 live objects, a 4-pass radix
   sort instead of qsort's indirect comparator calls.
6. The first 8 exact-miss words per cycle answer by linear
   containment scan over the unsorted live array instead of
   sorting at all (measured: 3 miss words/collect forced a
   qsort of ~1025 objects every cycle on the GC alloc
   bench); only the 9th miss sorts. Registry hash is
   fibonacci high-bits (low bits clustered on sequential
   freelist chunk addresses).
7. Epoch marking: the mark word holds the cycle number, so
   no cycle writes mark=0 into every live header or clears
   survivors in the sweep; the interior-miss linear scan
   reads a parallel sizes[] cache (filled by the slot walk)
   instead of dereferencing scattered headers per miss.
9. Vec push inlines the len<cap check (grow call only when
   full) and Map<str, _> probing compares keys with an
   inline byte-eq loop instead of a strcmp call per step.
10. Adaptive collection threshold floor is 512 objects, not
    1024 (halved cycle footprint/reuse distance beats the
    doubled fixed cycle cost on small-live churn; live sets
    above 256 are unchanged at 2x live).
12. Header is 16 bytes (size/mark): the write-only magic
    word is gone and the optional destructor (closure envs,
    chan handles only) moved to a side hash table keyed by
    payload, taken on release/free_buf, removed by the
    sweep, moved by a moving realloc -- a recycled address
    never inherits a stale destructor.
11. Heap trimming: a cycle freeing >=4 MiB with live bytes
    under a quarter of that shrinks the registry toward the
    live set, frees collector scratch, drains the freelist
    to 256 KiB and malloc_trims (weak symbol, glibc), so a
    finished burst returns RSS instead of pinning the peak
    (and post-burst cycles stop walking a peak-sized
    registry). Steady churn never reaches the gate.
8. kat_gc_realloc resizes in place when the chunk already
   has room (bucket capacity / modest shrink; a shrink to
   half or less still frees so shrinkToFit returns pages)
   and grows large #strict buffers through glibc realloc
   (mremap, no copy/refault) under the registry lock.
   #nonstrict large grows keep alloc+copy: an alias header
   may still point at the old buffer.
13. Map<str, V> with an 8-byte V caches the key hash in the
    entry's tail padding ({ptr, V, i1, i1} was already 24
    bytes): one i64 state word (0 empty, 1 tombstone,
    hash|top-bit used), probing compares the cached hash
    before chasing the key string, and grow reinserts by
    cached hash instead of re-running serial FNV-1a over
    every key. Same hash/probing, so slot order is
    unchanged; other key/value shapes keep the old entry.
14. Drop paths unregister through the slot the lookup
    already found (lookup_slot/remove_at) instead of
    rehashing and re-walking the same probe chain in a
    separate remove: #strict release, bufFree and the
    strict large-buffer realloc each save one hash+probe
    walk per freed object. Same tombstone/accounting.
15. Vec.sortBy was a stable insertion sort, O(n^2), where
    the C backend shell-sorts. LLVM now scans for an
    already-sorted key sequence first (breaks at the first
    descent), keeps insertion below 64 elements, and
    shell-sorts indices by (key, index) above -- C's exact
    tie-break, so the final order is byte-identical to the
    old stable sort and to C, NaN/bool/str keys included.

16. Dead slots are zeroed (slice 90 LLVM half): Vec
    clear/pop/remove/swapRemove/dedup/retain/truncate and
    Map remove left stale element copies in the GC-scanned
    buffer/table, retaining everything removed (measured:
    100 cleared strings stayed live). Truncate memsets the
    tail and clear/retain/dedup/resize-shrink route through
    it; pop/remove/swapRemove zero the vacated slot; Map
    remove zeroes key/value keeping the tombstone state.
17. Slab/bump young allocation: freelist misses carve
    small chunks from 64 KiB slabs (8 MiB budget, malloc
    fallback past it) instead of calling malloc per
    object. Hot paths do no slab work; membership is
    tested only where a chunk would be free()d (slab
    chunks are abandoned, never free()d interior), and a
    slab recycles whole only after an audit proves no
    live/freelist chunk points into it.

18. Vec<i64/f64/bool>.sort() sorts inlined in IR
    (presorted scan, insertion below 64, bottom-up merge
    ping-pong above; shell measured slower than glibc
    qsort on large random input) instead of libc qsort
    with an indirect comparator call per compare. Same
    total order: f64 NaN greatest, bool false < true.
    str/Ord keep qsort, where strcmp / user cmp dominates.
19. Vec<i64/f64>.sort() at len >= 1024 is an 11-bit LSD
    radix sort (6 stable passes, order-preserving u64 key:
    i64 sign-flip; f64 NaN canonicalized greatest, -0 == +0)
    instead of the merge; below that presorted/insertion/
    merge are unchanged.
20. Vec.sortBy with i64/f64 keys at len >= 1024 LSD-radixes
    the indices (keys rewritten in place as order-preserving
    u64s, stable scatter) and bool keys counting-partition,
    instead of shell-sorting indices; str keys keep shell.
    Equal keys keep input order in every path.
21. Vec<str>.sort() scans adjacent pairs first (glibc qsort
    has no run detection; inline merge measured slower than
    qsort on random strings): already-sorted is O(n),
    non-increasing reverses in place, insertion below 64,
    qsort otherwise.
22. Vec.sortBy scans for strictly-descending keys too and
    reverses the indices in O(n) (strict, so no equal keys
    exist and stability cannot break; descending with
    duplicates takes the real sort), and str keys at
    len >= 64 stable-merge the indices instead of shell
    sort (measured 2-3x slower in a C micro).
23. Vec.sortBy frees its keys/indices scratch and the old
    buffer (they leaked: allocLive +3 per call in #strict,
    C frees all three); an already-sorted scan hit skips
    the identity permute and a strictly-descending hit
    reverses the elements in place, both storing cap=len
    so capacity() still matches C.
24. Vec.sortBy permutes in place by cycle-following the
    indices, but only in the measured window (24-32 byte
    elements, len >= 1024): the cycle is a serial
    dependency chain and loses at 8/16/64-byte elements
    and small n, where the fresh-buffer permute stays.
    Gross over-reserve (cap >= 4*len) shrinks for real
    on the in-place paths instead of pinning spare pages.
25. Nursery registry-skip: small #nonstrict payloads
    (<=48 bytes) bump/pop fixed 64-byte slots in a bounded
    4096-slot region and skip the freelist + hash-registry
    insert while young; the collector finds them by slot
    arithmetic (exact/interior/one-past-end), dead slots
    recycle, survivors promote in place into the registry.
    bufFree/is_live/set_drop/realloc resolve young slots;
    #strict never allocates there.
26. #strict alloc entry specialization: generated #strict
    IR calls kat_gc_malloc_strict (mode constant at LTO,
    no nursery/collect code in strict callers, collector
    gc-sectioned out of strict binaries); #nonstrict keeps
    the generic kat_gc_malloc (a _gc twin measured ~10%
    slower). The assembly rename touches generated text
    only, never user string literals.

These tests pin the semantics the speedups must not break:
allocation before AND after spawn (both lock regimes),
concurrent allocation from spawned threads under GC
pressure, and a large live pointer-dense heap surviving
repeated collections with contents intact.
"""
import os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

SPAWN_ALLOC = """fn worker(id: i64, out: Chan<i64>) {
    var total: i64 = 0
    for i in 0..3000 {
        val s: str = "w{id}-item-{i}"
        total += len(s)
    }
    out.send(total)
}
fn main() {
    var before: i64 = 0
    for i in 0..3000 {
        val s: str = "main-item-{i}"
        before += len(s)
    }
    val out = chan<i64>(16)
    for id in 0..6 {
        spawn worker(id, out)
    }
    var after: i64 = 0
    for i in 0..3000 {
        val s: str = "main-item-{i}"
        after += len(s)
    }
    var got: i64 = 0
    var n: i64 = 0
    while n < 6 {
        got += out.recv()
        n += 1
    }
    println(before == after)
    println(got > 0)
    println(n)
}
"""

BIG_LIVE = """#nonstrict
fn main() {
    var v: Vec<str> = []
    for i in 0..20000 {
        v.push("item-{i}-padding-padding")
    }
    for _k in 0..5 {
        gcCollect()
    }
    println(len(v))
    println(v[0])
    println(v[19999])
    var total: i64 = 0
    for s in v {
        total += len(s)
    }
    println(total)
}
"""


def build_and_run(src, env_extra=None):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(src)
        exe = os.path.join(td, "prog")
        r = subprocess.run(KATC + ["build", path, "--target", "llvm",
                                   "-o", exe],
                           capture_output=True, text=True,
                           timeout=120, cwd=td)
        if r.returncode != 0:
            return r
        env = dict(os.environ, **(env_extra or {}))
        return subprocess.run([exe], capture_output=True, text=True,
                              timeout=120, cwd=td, env=env,
                              stdin=subprocess.DEVNULL)


class LlvmGcPerf(unittest.TestCase):
    def test_spawn_alloc_both_lock_regimes_nonstrict(self):
        r = build_and_run("#nonstrict\n" + SPAWN_ALLOC)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout, "true\ntrue\n6\n")

    def test_spawn_alloc_both_lock_regimes_strict(self):
        r = build_and_run("#strict\n" + SPAWN_ALLOC)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout, "true\ntrue\n6\n")

    def test_spawn_alloc_gc_stress(self):
        # Collect at every allocation while spawned threads
        # allocate: the collector must still stop/scan them
        # and the registry must stay consistent under the
        # real mutex (multi-thread regime).
        r = build_and_run("#nonstrict\n" + SPAWN_ALLOC,
                          {"KAT_GC_STRESS": "1"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout, "true\ntrue\n6\n")

    def test_radix_sort_path_with_garbage_churn(self):
        # >4096 live objects takes the radix-sort path when an
        # interior candidate forces the lazy sort; garbage
        # churned between collects must be swept while every
        # live string survives byte-exact.
        src = """#nonstrict
fn main() {
    var v: Vec<str> = []
    for i in 0..20000 {
        v.push("live-{i}-padding-padding")
    }
    for round in 0..3 {
        var junk: i64 = 0
        for i in 0..20000 {
            val s: str = "junk-{round}-{i}-padding"
            junk += len(s)
        }
        gcCollect()
        println(junk > 0)
    }
    println(len(v))
    println(v[0])
    println(v[19999])
    var total: i64 = 0
    for s in v {
        total += len(s)
    }
    println(total)
}
"""
        r = build_and_run(src)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        lines = r.stdout.splitlines()
        self.assertEqual(lines[:6], ["true", "true", "true",
                                     "20000",
                                     "live-0-padding-padding",
                                     "live-19999-padding-padding"])
        self.assertGreater(int(lines[6]), 400000)

    def test_freelist_reuse_varying_sizes(self):
        # Churn strings whose payloads cross every small
        # size bucket (concat drops the previous buffer in
        # #strict, the collector sweeps it in #nonstrict),
        # then a >1024-byte string that must bypass the
        # freelist. Contents/lengths must stay exact: a
        # same-bucket reuse that under-allocated capacity
        # would corrupt the longer strings.
        body = """fn main() {
    var total: i64 = 0
    for i in 0..5000 {
        var s: str = "x"
        for _j in 0..(i % 50) {
            s = s + "y"
        }
        total += len(s)
    }
    var big: str = ""
    for _j in 0..2000 {
        big = big + "z"
    }
    println(total)
    println(len(big))
    println(big.startsWith("zzzz"))
    println(big.endsWith("zzzz"))
}
"""
        for mode in ("#strict\n", "#nonstrict\n"):
            r = build_and_run(mode + body)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(r.stdout, "127500\n2000\ntrue\ntrue\n")

    def test_big_live_heap_survives_collects(self):
        r = build_and_run(BIG_LIVE)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        lines = r.stdout.splitlines()
        self.assertEqual(lines[:3], ["20000", "item-0-padding-padding",
                                     "item-19999-padding-padding"])
        # total length is deterministic; just require it ran
        # the full scan over the surviving heap.
        self.assertGreater(int(lines[3]), 400000)

    def test_tombstone_reuse_keeps_survivors_findable(self):
        # Insert now stops at the first tombstone instead of
        # probing to an empty slot. Survivors registered
        # before heavy churn (strict: drop tombstones;
        # nonstrict: sweep tombstones) must still be found
        # by lookup/marking afterwards, byte-exact, and new
        # allocations landing in tombstone slots must not
        # shadow them.
        body = """fn main() {
    var keep: Vec<str> = []
    for i in 0..500 {
        keep.push("keep-{i}-padding")
    }
    var total: i64 = 0
    for round in 0..20 {
        for i in 0..5000 {
            val s: str = "temp-{round}-{i}"
            total += len(s)
        }
        total += len(keep[round])
    }
    println(total > 0)
    println(len(keep))
    println(keep[0])
    println(keep[499])
    var ksum: i64 = 0
    for s in keep {
        ksum += len(s)
    }
    println(ksum)
}
"""
        for mode in ("#strict\n", "#nonstrict\n"):
            r = build_and_run(mode + body)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(
                r.stdout,
                "true\n500\nkeep-0-padding\n"
                "keep-499-padding\n7890\n")

    def test_linear_miss_scan_keeps_survivors(self):
        # Small/medium live set + churn + explicit collects:
        # stack words landing in the heap span are exact-miss
        # interior candidates, answered by the linear scan
        # (first 8) or the sort (9th+) -- either way every
        # survivor must stay byte-exact and garbage must not
        # resurrect into the live set. Nested Vec<Vec<str>>
        # adds heap-to-heap exact-base marking on top.
        src = """#nonstrict
fn main() {
    var keep: Vec<str> = []
    for i in 0..300 {
        keep.push("keep-{i}-padding-padding")
    }
    var nest: Vec<Vec<str>> = []
    for i in 0..50 {
        var row: Vec<str> = []
        for j in 0..20 {
            row.push("n{i}-{j}-padding")
        }
        nest.push(row)
    }
    for round in 0..10 {
        var junk: i64 = 0
        for i in 0..5000 {
            val s: str = "junk-{round}-{i}-padding"
            junk += len(s)
        }
        gcCollect()
        println(junk > 0)
    }
    println(len(keep))
    println(keep[0])
    println(keep[299])
    println(nest[49][19])
    var ksum: i64 = 0
    for s in keep {
        ksum += len(s)
    }
    println(ksum)
}
"""
        r = build_and_run(src)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        lines = r.stdout.splitlines()
        self.assertEqual(lines[:10], ["true"] * 10)
        self.assertEqual(lines[10:14],
                         ["300", "keep-0-padding-padding",
                          "keep-299-padding-padding",
                          "n49-19-padding"])
        self.assertGreater(int(lines[14]), 6000)

    def test_epoch_marks_many_cycles(self):
        # Epoch marking: an object marked in cycle k carries
        # mark=k, not a boolean anyone clears. Across many
        # cycles survivors must stay byte-exact while junk
        # churns through the freelist, and fresh allocations
        # after those cycles (recycled chunks whose headers
        # carry stale epoch marks) must read back exact.
        # Note: no gcLive-falls assertion -- conservative
        # stack scanning legitimately retains the dropped
        # Vec buffer (and through it every string) via stale
        # stack words; verified identical pre-epoch.
        src = """#nonstrict
fn main() {
    var keep: Vec<str> = []
    for i in 0..2000 {
        keep.push("epoch-{i}-padding-padding")
    }
    for round in 0..25 {
        var junk: i64 = 0
        for i in 0..4000 {
            val s: str = "junk-{round}-{i}-padding"
            junk += len(s)
        }
        gcCollect()
        println(junk > 0)
    }
    println(len(keep))
    println(keep[0])
    println(keep[1999])
    println(gcLive() > 2000)
    var ksum: i64 = 0
    for s in keep {
        ksum += len(s)
    }
    println(ksum)
    var again: Vec<str> = []
    for i in 0..100 {
        again.push("again-{i}")
    }
    gcCollect()
    println(again[99])
    println(keep[1234])
    println(gcCollections() > 25)
}
"""
        r = build_and_run(src)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        lines = r.stdout.splitlines()
        self.assertEqual(lines[:25], ["true"] * 25)
        self.assertEqual(
            lines[25:29],
            ["2000", "epoch-0-padding-padding",
             "epoch-1999-padding-padding", "true"])
        self.assertGreater(int(lines[29]), 40000)
        self.assertEqual(
            lines[30:],
            ["again-99", "epoch-1234-padding-padding",
             "true"])

    def test_realloc_inplace_and_large_grow(self):
        # Realloc paths: large Vec grow (glibc realloc in
        # #strict, alloc+copy in #nonstrict), shrink to
        # <=half (frees), modest shrink (in place), regrow
        # over the retained capacity, Vec<str> contents
        # byte-exact throughout. Same expected output both
        # modes; #nonstrict also under collect-at-every-
        # alloc on a smaller variant (stress is O(n^2) in
        # live size, so the big probe stays unstressed).
        body = """fn main() {
    var xs: Vec<i64> = []
    for i in 0..300000 {
        xs.push(i * 3)
    }
    println(xs[0] + xs[299999])
    xs.truncate(1000)
    xs.shrinkToFit()
    println(len(xs))
    println(xs[999])
    for i in 0..300000 {
        xs.push(i)
    }
    println(xs[300999])
    var ys: Vec<str> = []
    for i in 0..50000 {
        ys.push("row-{i}")
    }
    ys.truncate(40000)
    ys.shrinkToFit()
    println(ys[39999])
    println(allocLive() > 0)
}
"""
        want = "899997\n1000\n2997\n299999\nrow-39999\ntrue\n"
        for mode in ("#strict\n", "#nonstrict\n"):
            r = build_and_run(mode + body)
            self.assertEqual(r.returncode, 0,
                             r.stdout + r.stderr)
            self.assertEqual(r.stdout, want)
        small = """#nonstrict
fn main() {
    var xs: Vec<i64> = []
    for i in 0..5000 {
        xs.push(i * 7)
    }
    xs.truncate(100)
    xs.shrinkToFit()
    for i in 0..5000 {
        xs.push(i)
    }
    println(xs[99] + xs[5099])
    gcCollect()
    println(xs[0] + xs[100])
}
"""
        r = build_and_run(small, {"KAT_GC_STRESS": "1"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout, "5692\n0\n")


    def test_vec_push_fast_path_and_map_str_eq(self):
        # Push across reserve/full/shrink boundaries (the
        # inline len<cap path and the grow call must agree)
        # and Map<str, _> probing with prefix/empty keys,
        # overwrite, tombstone remove + reinsert (the inline
        # byte-eq loop must match strcmp equality exactly).
        body = """fn main() {
    var xs: Vec<i64> = []
    xs.reserve(4)
    for i in 0..10000 {
        xs.push(i)
    }
    xs.truncate(3)
    xs.shrinkToFit()
    for i in 0..100 {
        xs.push(i * 2)
    }
    println(len(xs))
    println(xs[2] + xs[102])
    var m: Map<str, i64> = Map.new()
    m.set("", 1)
    m.set("key", 2)
    m.set("key-1", 3)
    m.set("key-12", 4)
    m.set("key", 20)
    for i in 0..5000 {
        m.set("k{i}", i)
    }
    println(m.get("") + m.get("key") + m.get("key-1")
        + m.get("key-12") + m.get("k4999"))
    println(m.remove("key-1"))
    println(m.has("key-1"))
    println(m.getOr("key-1", 77))
    m.set("key-1", 33)
    println(m.get("key-1"))
    println(m.len())
}
"""
        want = "103\n200\n5027\ntrue\nfalse\n77\n33\n5004\n"
        for mode in ("#strict\n", "#nonstrict\n"):
            r = build_and_run(mode + body)
            self.assertEqual(r.returncode, 0,
                             r.stdout + r.stderr)
            self.assertEqual(r.stdout, want)


    def test_map_str_cached_hash_layout(self):
        # Cached-hash entries (Map<str, i64/str/Vec>) across
        # grow, tombstone remove + reinsert, keys() slot
        # order (pinned: identical to the pre-cache layout),
        # foreach/count/retain/clone/clear, plus the plain
        # layout (Map<str, bool>) in the same program.
        body = """fn main() {
    var m: Map<str, i64> = [:]
    for i in 0..2000 {
        m.set("k{i}", i)
    }
    var removed: i64 = 0
    for i in 0..2000 {
        if i % 2 == 0 && m.remove("k{i}") {
            removed += 1
        }
    }
    println(removed)
    println(len(m))
    println(m.getOr("k0", 0 - 1))
    println(m.get("k1999"))
    for i in 0..2000 {
        if i % 2 == 0 {
            m.set("k{i}", i * 10)
        }
    }
    println(len(m))
    println(m.get("k100") + m.get("k101"))
    val ks = m.keys()
    println(len(ks))
    println(ks[0])
    println(ks[1])
    println(ks[1999])
    var total: i64 = 0
    for k, v in m {
        total += v + len(k)
    }
    println(total)
    println(m.count(|_k, v| v > 1000))
    m.retain(|_k, v| v % 3 == 0)
    println(len(m))
    val c = m.clone()
    println(len(c))
    println(c.getOr("k3", 0 - 1))
    m.clear()
    println(len(m))
    println(m.getOr("k3", 0 - 1))
    m.set("after-clear", 42)
    println(m.get("after-clear"))
    var s: Map<str, str> = [:]
    for i in 0..500 {
        s.set("s{i}", "v{i}")
    }
    println(s.get("s499"))
    println(s.remove("s0"))
    val gone: str = "gone"
    println(s.getOr("s0", &gone))
    var b: Map<str, bool> = [:]
    for i in 0..500 {
        b.set("b{i}", i % 2 == 0)
    }
    println(b.get("b10"))
    println(b.remove("b10"))
    println(b.getOr("b10", true))
    var n: Map<str, Vec<i64>> = [:]
    val xs: Vec<i64> = [1, 2, 3]
    n.set("xs", xs)
    println(len(n.get("xs")))
}
"""
        want = ("1000\n1000\n-1\n1999\n2000\n1101\n2000\nk171\nk218\nk96\n10998890\n1449\n667\n667\n3\n0\n-1\n42\nv499\ntrue\ngone\ntrue\ntrue\ntrue\n3\n")
        for mode in ("#strict\n", "#nonstrict\n"):
            r = build_and_run(mode + body)
            self.assertEqual(r.returncode, 0,
                             r.stdout + r.stderr)
            self.assertEqual(r.stdout, want)

    def test_threshold_floor_512(self):
        # 20k small-string churn at ~0 live: floor 512 gives
        # ~39 automatic collections, the old 1024 floor ~19.
        # >30 pins the floor without asserting an exact count
        # (conservative retention may raise live slightly).
        src = """#nonstrict
fn main() {
    var total: i64 = 0
    for i in 0..20000 {
        val s: str = "item-" + strOf(i)
        total += len(s)
    }
    println(total)
    println(gcCollections() > 30)
}
"""
        r = build_and_run(src)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        lines = r.stdout.splitlines()
        self.assertGreater(int(lines[0]), 100000)
        self.assertEqual(lines[1], "true")

    def test_heap_trim_returns_rss_and_regrows(self):
        # Burst built in a spawned thread (its stack is gone
        # after exit, so no stale conservative roots retain
        # the Vec): 100k strings, drop, collect. Trim must
        # return a real chunk of RSS vs the burst peak, and
        # the heap must regrow correctly afterwards (registry
        # shrunk, scratch freed, freelist drained).
        src = """#nonstrict
fn build(out: Chan<i64>) {
    var v: Vec<str> = []
    for i in 0..100000 {
        v.push("item-{i}-padding-padding-padding")
    }
    var total: i64 = 0
    for s in v {
        total += len(s)
    }
    println(rssKb())
    out.send(total)
}
fn main() {
    val out = chan<i64>(1)
    spawn build(out)
    println(out.recv())
    gcCollect()
    println(rssKb())
    println(gcLive() < 100)
    var again: Vec<str> = []
    for i in 0..20000 {
        again.push("again-{i}-padding")
    }
    gcCollect()
    println(len(again))
    println(again[0])
    println(again[19999])
    var total: i64 = 0
    for i in 0..200000 {
        val s: str = "item-" + strOf(i)
        total += len(s)
    }
    println(total)
}
"""
        r = build_and_run(src)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        lines = r.stdout.splitlines()
        peak_rss, post_rss = int(lines[0]), int(lines[2])
        self.assertEqual(lines[1], "3388890")
        # Measured 20244 -> 12084 KiB median on the dev VM;
        # assert a conservative 4 MiB return, not the exact
        # allocator layout.
        self.assertLess(post_rss, peak_rss - 4096)
        self.assertEqual(lines[3:], ["true", "20000",
                                      "again-0-padding",
                                      "again-19999-padding",
                                      "2088890"])


    def test_destructor_side_table_envs_chans_reuse(self):
        # 500 envs grow the side table past its first rehash
        # and leave tombstones; copies retain (destructor
        # runs once, at the last drop); 200 chans register
        # handle destructors. allocLive must return to
        # baseline in #strict -- a lost entry leaks the
        # capture, a stale entry double-drops on reuse.
        strict = """#strict
fn main() {
    val base = allocLive()
    var total: i64 = 0
    for i in 0..500 {
        val s = "hi" + strOf(i)
        val f = || s.len()
        val g = f
        total += f() + g()
    }
    println(total)
    println(allocLive() == base)
    for i in 0..200 {
        val c = chan<i64>(1)
        c.send(i)
        total += c.recv()
    }
    println(total)
    println(allocLive() == base)
}
"""
        r = build_and_run(strict)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout, "4780\ntrue\n24680\ntrue\n")
        # #nonstrict: envs/chans die by sweep (entry removed,
        # not run), churn reuses the addresses, then fresh
        # envs/chans must still destruct/work correctly.
        nonstrict = """#nonstrict
fn main() {
    var total: i64 = 0
    for i in 0..500 {
        val s = "hi" + strOf(i)
        val f = || s.len()
        total += f()
        val c = chan<i64>(1)
        c.send(i)
        total += c.recv()
    }
    gcCollect()
    for i in 0..20000 {
        val s: str = "item-" + strOf(i)
        total += len(s)
    }
    gcCollect()
    val s2 = "again" + strOf(1)
    val f2 = move || s2.len()
    println(f2())
    val c2 = chan<i64>(1)
    c2.send(42)
    println(c2.recv())
    println(total > 0)
}
"""
        r = build_and_run(nonstrict)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout, "6\n42\ntrue\n")

    def test_drop_fused_remove_accounting(self):
        # Fused lookup+remove (item 14): survivors stay
        # findable through tombstone chains left by 50k
        # strict drops, bufFree really unregisters (double
        # free + bogus handles no-op), a large Vec grow
        # through the realloc remove/insert keeps contents,
        # and allocLive stays above baseline only for the
        # retained Vec buffers -- a wrong slot would
        # unregister a survivor or corrupt the count.
        strict = """#strict
fn main() {
    val base = allocLive()
    var keep: Vec<str> = []
    for i in 0..5000 {
        keep.push("keep-{i}")
    }
    var total: i64 = 0
    for i in 0..50000 {
        val s: str = "item-" + strOf(i)
        total += len(s)
    }
    println(total)
    println(keep[0])
    println(keep[4999])
    val b = bufNew(64)
    bufSet(b, 0, 65)
    println(bufGet(b, 0))
    bufFree(b)
    bufFree(b)
    bufFree(12345)
    println(bufCap(b))
    var xs: Vec<i64> = []
    for i in 0..200000 {
        xs.push(i * 3)
    }
    println(xs[0] + xs[199999])
    xs.clear()
    keep.clear()
    println(allocLive() > base)
}
"""
        r = build_and_run(strict)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(
            r.stdout,
            "488890\nkeep-0\nkeep-4999\n65\n0\n599997\ntrue\n")
        # #nonstrict: bufFree is the fused path there too
        # (release is a no-op); freed handle reads dead,
        # survivors survive a collect after the churn.
        nonstrict = """#nonstrict
fn main() {
    var keep: Vec<str> = []
    for i in 0..5000 {
        keep.push("keep-{i}")
    }
    for i in 0..20000 {
        val s: str = "item-" + strOf(i)
        if len(s) == 0 { println("never") }
    }
    val b = bufNew(64)
    bufSet(b, 0, 66)
    println(bufGet(b, 0))
    bufFree(b)
    bufFree(b)
    println(bufCap(b))
    gcCollect()
    println(keep[0])
    println(keep[4999])
}
"""
        r = build_and_run(nonstrict)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout, "66\n0\nkeep-0\nkeep-4999\n")


    def test_sortby_shell_stable_all_key_types(self):
        # Item 15: shell-sort path (>=64) must keep the
        # stable order insertion sort and C produce, for
        # every key type -- many ties on i64/str keys,
        # NaN f64 keys greatest and equal to each other,
        # bool false < true (i1 signed compare would
        # invert it), plus presorted/reverse/small/empty.
        # Expected output is the C backend's on this probe.
        probe = """#strict
struct P { name: str, score: i64, idx: i64 }
fn main() {
    var xs: Vec<P> = []
    var s: i64 = 987654321
    for i in 0..5000 {
        s = s * 6364136223846793005 + 1442695040888963407
        xs.push(P { name: "k{(s >> 33) % 50}",
                    score: (s >> 40) % 10, idx: i })
    }
    xs.sortBy(|p| p.score)
    var ok: bool = true
    for i in 1..5000 {
        if xs[i - 1].score > xs[i].score { ok = false }
        if xs[i - 1].score == xs[i].score &&
            xs[i - 1].idx > xs[i].idx { ok = false }
    }
    println(ok)
    println(xs[0].score)
    println(xs[4999].score)
    xs.sortBy(|p| &p.name)
    ok = true
    for i in 1..5000 {
        if xs[i - 1].name > xs[i].name { ok = false }
    }
    println(ok)
    println(xs[0].name)
    var fs: Vec<f64> = []
    for i in 0..1000 {
        if i % 97 == 0 {
            fs.push(0.0 / 0.0)
        } else {
            fs.push(toF64((i * 37) % 500) - 250.0)
        }
    }
    fs.push(0.0)
    fs.push(-0.0)
    fs.sortBy(|x| x)
    var fok: bool = true
    var nans: i64 = 0
    for i in 0..1002 {
        if fs[i] != fs[i] { nans += 1 }
        if i > 0 && fs[i - 1] == fs[i - 1] &&
            fs[i] == fs[i] && fs[i - 1] > fs[i] {
            fok = false
        }
        if i > 0 && fs[i - 1] != fs[i - 1] &&
            fs[i] == fs[i] { fok = false }
    }
    println(fok)
    println(nans)
    println(fs[0])
    var bs: Vec<bool> = []
    for i in 0..500 {
        bs.push(i % 3 == 0)
    }
    bs.sortBy(|b| b)
    println(bs[0])
    println(bs[499])
    var rev: Vec<i64> = []
    for i in 0..300 {
        rev.push(300 - i)
    }
    rev.sortBy(|x| x)
    println(rev[0] + rev[299])
    rev.sortBy(|x| x)
    println(rev[0] + rev[299])
    var small: Vec<i64> = [5, -1, 3, -4, 3]
    small.sortBy(|x| x)
    println(small[0] + small[4] * 10)
    var empty: Vec<i64> = []
    empty.sortBy(|x| x)
    println(empty.isEmpty())
}
"""
        want = ("true\n-9\n9\ntrue\nk-1\ntrue\n11\n"
                "-250.0\nfalse\ntrue\n301\n301\n46\n"
                "true\n")
        for src in (probe,
                    probe.replace("#strict", "#nonstrict", 1)):
            r = build_and_run(src)
            self.assertEqual(r.returncode, 0,
                             r.stdout + r.stderr)
            self.assertEqual(r.stdout, want)


    def test_vec_sort_scalar_inline_all_types(self):
        # Item 18: Vec<i64/f64/bool>.sort() shell-sorts
        # inlined instead of libc qsort + indirect
        # comparator. Order must match the comparator:
        # f64 NaN greatest, bool false < true, plus
        # presorted/reverse/small/empty and a checksum
        # proving no element is lost or duplicated.
        probe = """#strict
fn main() {
    var xs: Vec<i64> = []
    var s: i64 = 987654321
    var sum: i64 = 0
    for i in 0..5000 {
        s = s * 6364136223846793005 + 1442695040888963407
        val v: i64 = (s >> 40) % 100
        xs.push(v)
        sum += v
    }
    xs.sort()
    var ok: bool = true
    var sum2: i64 = 0
    for i in 0..5000 {
        sum2 += xs[i]
        if i > 0 && xs[i - 1] > xs[i] { ok = false }
    }
    println(ok)
    println(sum == sum2)
    println(xs[0])
    println(xs[4999])
    xs.sort()
    println(xs[0] + xs[4999])
    var fs: Vec<f64> = []
    for i in 0..1000 {
        if i % 97 == 0 {
            fs.push(0.0 / 0.0)
        } else {
            fs.push(toF64((i * 37) % 500) - 250.0)
        }
    }
    fs.push(0.0)
    fs.push(-0.0)
    fs.sort()
    var fok: bool = true
    var nans: i64 = 0
    for i in 0..1002 {
        if fs[i] != fs[i] { nans += 1 }
        if i > 0 && fs[i - 1] == fs[i - 1] &&
            fs[i] == fs[i] && fs[i - 1] > fs[i] {
            fok = false
        }
        if i > 0 && fs[i - 1] != fs[i - 1] &&
            fs[i] == fs[i] { fok = false }
    }
    println(fok)
    println(nans)
    println(fs[0])
    var bs: Vec<bool> = []
    for i in 0..500 {
        bs.push(i % 3 == 0)
    }
    bs.sort()
    println(bs[0])
    println(bs[499])
    var rev: Vec<i64> = []
    for i in 0..300 {
        rev.push(300 - i)
    }
    rev.sort()
    println(rev[0] + rev[299])
    var small: Vec<i64> = [5, -1, 3, -4, 3]
    small.sort()
    println(small[0] + small[4] * 10)
    var empty: Vec<i64> = []
    empty.sort()
    println(empty.isEmpty())
    var one: Vec<f64> = [1.5]
    one.sort()
    println(one[0])
}
"""
        want = ("true\ntrue\n-99\n99\n0\ntrue\n11\n-250.0\n"
                "false\ntrue\n301\n46\ntrue\n1.5\n")
        for src in (probe,
                    probe.replace("#strict", "#nonstrict", 1)):
            r = build_and_run(src)
            self.assertEqual(r.returncode, 0,
                             r.stdout + r.stderr)
            self.assertEqual(r.stdout, want)

    def test_dead_slots_zeroed_gc_releases(self):
        # Slice 90 LLVM half: each op in its own process;
        # gcLive must drop by ~all 100 strings (before the
        # fix clear/pop/retain/truncate dropped ~1 and Map
        # remove dropped none of 200).
        vec = """#nonstrict
fn main() {
    var v: Vec<str> = []
    for i in 0..100 { v.push("item-{i}-padding-padding") }
    gcCollect()
    println(gcLive())
    %s
    gcCollect()
    println(gcLive())
    println(v.len())
}
"""
        ops = {
            "clear": (vec % "v.clear()", 90),
            "pop": (vec % "for _i in 0..100 { val _x = v.pop() }", 90),
            "swapRemove": (vec % "for _i in 0..100 { val _x = v.swapRemove(0) }", 90),
            "retain": (vec % "v.retain(|_x| false)", 90),
            "truncate": (vec % "v.truncate(0)", 90),
            "map-remove": ("""#nonstrict
fn main() {
    var m: Map<str, str> = [:]
    for i in 0..100 { m.set("key-{i}-padding", "val-{i}-padding-padding") }
    gcCollect()
    println(gcLive())
    for i in 0..100 { m.remove("key-{i}-padding") }
    gcCollect()
    println(gcLive())
    println(m.len())
}
""", 180),
        }
        for name, (src, min_drop) in ops.items():
            r = build_and_run(src)
            self.assertEqual(r.returncode, 0,
                             name + r.stdout + r.stderr)
            before, after, ln = (int(x) for x in r.stdout.split())
            self.assertEqual(ln, 0, name)
            self.assertGreaterEqual(before - after, min_drop,
                                    f"{name}: {before} -> {after}")
        # Strict semantics intact: returned values, kept
        # elements, tombstone reinsertion (cached-hash and
        # plain entry shapes).
        probe = """#strict
fn main() {
    var v: Vec<str> = ["a1", "b2", "b2", "c3", "d4"]
    println(v.pop())
    println(v.remove(0))
    println(v.swapRemove(0))
    v.dedup()
    println(v.join(","))
    v.push("e5")
    v.push("f6")
    v.retain(|x| x != "e5")
    println(v.join(","))
    v.truncate(1)
    println(v.join(","))
    v.clear()
    println(v.len())
    v.push("g7")
    println(v[0])
    var m: Map<str, i64> = [:]
    m.set("kaity", 3)
    m.set("itsumiz", 4)
    println(m.remove("kaity"))
    println(m.has("kaity"))
    m.set("kaity", 9)
    println(m.getOr("kaity", 0) + m.getOr("itsumiz", 0))
    var plain: Map<str, bool> = [:]
    plain.set("x", true)
    println(plain.remove("x"))
    plain.set("x", false)
    println(plain.getOr("x", true))
}
"""
        want = ("d4\na1\nb2\nc3,b2\nc3,b2,f6\nc3\n0\ng7\n"
                "true\nfalse\n13\ntrue\nfalse\n")
        for src in (probe,
                    probe.replace("#strict", "#nonstrict", 1)):
            r = build_and_run(src)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(r.stdout, want)

    def test_slab_carve_budget_drop_rebuild(self):
        # 300k live strings at a 48-byte bucket is ~14 MiB
        # of chunks: past the 8 MiB slab budget, so the
        # malloc fallback and the audit/recycle path both
        # run. Contents must survive, accounting must
        # return to baseline after drop/collect, and a
        # second build of a different size class must see
        # clean memory (no double-handed slab chunk).
        body = """fn build(tag: str, n: i64) -> i64 {
    var v: Vec<str> = []
    for i in 0..n {
        v.push(tag + strOf(i) + "-padding-padding")
    }
    var total: i64 = 0
    for s in v {
        total += len(s)
    }
    println(v[0])
    println(v[n - 1])
    return total
}
fn main() {
    println(build("item-", 300000))
    println(build("x", 300000))
    var total: i64 = 0
    for i in 0..200000 {
        val s: str = "item-" + strOf(i)
        total += len(s)
    }
    println(total)
    println(allocLive() < 100)
}
"""
        r = build_and_run(body)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(
            r.stdout,
            "item-0-padding-padding\n"
            "item-299999-padding-padding\n"
            "7988890\n"
            "x0-padding-padding\n"
            "x299999-padding-padding\n"
            "6788890\n"
            "2088890\n"
            "true\n")
        # #nonstrict: build in a spawned thread (its stack
        # is gone after exit, so no stale conservative root
        # retains the Vec), then collect: gcLive must fall
        # to baseline through slab-carved chunks, and a
        # rebuild must see clean memory.
        gc = """#nonstrict
fn build(out: Chan<i64>, tag: str, n: i64) {
    var v: Vec<str> = []
    for i in 0..n {
        v.push(tag + strOf(i) + "-padding-padding")
    }
    var total: i64 = 0
    for s in v {
        total += len(s)
    }
    println(v[0])
    println(v[n - 1])
    out.send(total)
}
fn main() {
    val out = chan<i64>(1)
    spawn build(out, "item-", 300000)
    println(out.recv())
    gcCollect()
    println(gcLive() < 100)
    spawn build(out, "x", 300000)
    println(out.recv())
    gcCollect()
    println(gcLive() < 100)
    var total: i64 = 0
    for i in 0..200000 {
        val s: str = "item-" + strOf(i)
        total += len(s)
    }
    println(total)
}
"""
        r = build_and_run(gc)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(
            r.stdout,
            "item-0-padding-padding\n"
            "item-299999-padding-padding\n"
            "7988890\ntrue\n"
            "x0-padding-padding\n"
            "x299999-padding-padding\n"
            "6788890\ntrue\n"
            "2088890\n")
        # GC stress: collect before every allocation while
        # slabs are carved, swept and recycled (small n:
        # stress collects per allocation).
        stress = """#nonstrict
fn main() {
    var v: Vec<str> = []
    for i in 0..20000 {
        v.push("item-" + strOf(i) + "-padding-padding")
    }
    var total: i64 = 0
    for s in v {
        total += len(s)
    }
    println(total)
    println(v[19999])
}
"""
        r = build_and_run(stress, {"KAT_GC_STRESS": "1"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(
            r.stdout,
            "508890\nitem-19999-padding-padding\n")


    def test_vec_sort_radix_large_i64_f64(self):
        # Item 19: radix path (len >= 1024) must keep the
        # exact total order at the extremes and across the
        # threshold, lose/duplicate nothing, and keep equal
        # keys stable (-0.0/+0.0 input order preserved).
        probe = """#strict
fn check(n: i64) {
    var xs: Vec<i64> = []
    var s: i64 = 424242 + n
    var sum: i64 = 0
    for _i in 0..n {
        s = s * 6364136223846793005 + 1442695040888963407
        xs.push(s)
        sum += s % 1000003
    }
    xs.sort()
    var ok: bool = true
    var sum2: i64 = 0
    for i in 0..n {
        sum2 += xs[i] % 1000003
        if i > 0 && xs[i - 1] > xs[i] { ok = false }
    }
    println(ok)
    println(sum == sum2)
}
fn main() {
    check(1023)
    check(1024)
    check(1025)
    var xs: Vec<i64> = []
    var s: i64 = 7
    for _i in 0..3000 {
        s = s * 6364136223846793005 + 1442695040888963407
        xs.push(s)
    }
    xs.push(0 - 9223372036854775807 - 1)
    xs.push(9223372036854775807)
    xs.sort()
    println(xs[0])
    println(xs[xs.len() - 1])
    var fs: Vec<f64> = []
    for i in 0..3000 {
        if i % 101 == 0 { fs.push(0.0 / 0.0) }
        else if i % 103 == 0 { fs.push(1.0 / 0.0) }
        else if i % 107 == 0 { fs.push(-1.0 / 0.0) }
        else if i % 10 == 0 { fs.push(-0.0) }
        else if i % 10 == 5 { fs.push(0.0) }
        else { fs.push(toF64((i * 37) % 201) - 100.0) }
    }
    fs.sort()
    println(fs.isSorted())
    println(fs[0])
    var nans: i64 = 0
    var zseq: str = ""
    for i in 0..fs.len() {
        if fs[i] != fs[i] { nans += 1 }
        else if fs[i] == 0.0 && zseq.len() < 12 {
            if 1.0 / fs[i] > 0.0 { zseq += "+" }
            else { zseq += "-" }
        }
    }
    println(nans)
    println(zseq)
    println(fs[fs.len() - 1] != fs[fs.len() - 1])
}
"""
        want = ("true\ntrue\n" * 3 +
                "-9223372036854775808\n"
                "9223372036854775807\n"
                "true\n-inf\n30\n+-++-+-+-+-+\ntrue\n")
        for src in (probe,
                    probe.replace("#strict", "#nonstrict", 1)):
            r = build_and_run(src)
            self.assertEqual(r.returncode, 0,
                             r.stdout + r.stderr)
            self.assertEqual(r.stdout, want)


    def test_sortby_radix_counting_large_keys(self):
        # Item 20: radix (i64/f64) and counting (bool)
        # sortBy paths at len >= 1024 must keep the stable
        # order shell/C produce -- ties by original index,
        # i64 extremes, f64 NaN greatest with -0/+0 equal
        # and stable -- across the 1023/1024/1025 edge.
        probe = """#strict
struct P { score: i64, idx: i64 }
struct F { score: f64, idx: i64 }
struct B { flag: bool, idx: i64 }
fn checkI(n: i64) {
    var xs: Vec<P> = []
    var s: i64 = 424242 + n
    for i in 0..n {
        s = s * 6364136223846793005 + 1442695040888963407
        xs.push(P { score: (s >> 40) % 17 - 8, idx: i })
    }
    xs.sortBy(|p| p.score)
    var ok: bool = true
    for i in 1..n {
        if xs[i - 1].score > xs[i].score { ok = false }
        if xs[i - 1].score == xs[i].score &&
            xs[i - 1].idx > xs[i].idx { ok = false }
    }
    println(ok)
}
fn main() {
    checkI(1023)
    checkI(1024)
    checkI(1025)
    var xs: Vec<P> = []
    for i in 0..2000 {
        xs.push(P { score: 2000 - i, idx: i })
    }
    xs.push(P { score: 0 - 9223372036854775807 - 1,
                idx: 2000 })
    xs.push(P { score: 9223372036854775807, idx: 2001 })
    xs.sortBy(|p| p.score)
    println(xs[0].idx)
    println(xs[xs.len() - 1].idx)
    var fs: Vec<F> = []
    for i in 0..3000 {
        if i % 101 == 0 {
            fs.push(F { score: 0.0 / 0.0, idx: i })
        } else if i % 10 == 0 {
            fs.push(F { score: -0.0, idx: i })
        } else if i % 10 == 5 {
            fs.push(F { score: 0.0, idx: i })
        } else {
            fs.push(F { score: toF64((i * 37) % 201)
                        - 100.0, idx: i })
        }
    }
    fs.sortBy(|f| f.score)
    var fok: bool = true
    var nans: i64 = 0
    var zidx: str = ""
    for i in 0..3000 {
        if fs[i].score != fs[i].score { nans += 1 }
        if i > 0 && fs[i - 1].score == fs[i].score &&
            fs[i - 1].idx > fs[i].idx { fok = false }
        if i > 0 && fs[i - 1].score != fs[i - 1].score &&
            fs[i].score == fs[i].score { fok = false }
        if fs[i].score == 0.0 && zidx.len() < 20 {
            zidx += "{fs[i].idx},"
        }
    }
    println(fok)
    println(nans)
    println(zidx)
    var bs: Vec<B> = []
    for i in 0..3000 {
        bs.push(B { flag: i % 3 == 0, idx: i })
    }
    bs.sortBy(|b| b.flag)
    var bok: bool = true
    for i in 1..3000 {
        if bs[i - 1].flag && !bs[i].flag { bok = false }
        if bs[i - 1].flag == bs[i].flag &&
            bs[i - 1].idx > bs[i].idx { bok = false }
    }
    println(bok)
    println(bs[0].idx)
    println(bs[2999].idx)
}
"""
        want = ("true\n" * 3 + "2000\n2001\ntrue\n30\n"
                "5,10,15,19,20,25,30,\ntrue\n1\n2997\n")
        for src in (probe,
                    probe.replace("#strict", "#nonstrict", 1)):
            r = build_and_run(src)
            self.assertEqual(r.returncode, 0,
                             r.stdout + r.stderr)
            self.assertEqual(r.stdout, want)


    def test_vec_str_sort_scan_reverse_insertion_qsort(self):
        # Item 21: every path -- insertion (small random,
        # empty-string/prefix/duplicate order), descending
        # with duplicates (reverse), already sorted, the
        # 63/64/65 threshold, and large random (qsort).
        probe = """#strict
fn main() {
    var a: Vec<str> = ["pear", "apple", "", "app", "apple",
                       "banana"]
    a.sort()
    println(a.join(","))
    var d: Vec<str> = ["c", "b", "b", "a"]
    d.sort()
    println(d.join(","))
    var s: Vec<str> = ["a", "b", "c"]
    s.sort()
    println(s.join(","))
    var e: Vec<str> = []
    e.sort()
    println(e.isEmpty())
    var one: Vec<str> = ["only"]
    one.sort()
    println(one[0])
    var small: Vec<str> = []
    for i in 0..63 {
        small.push("k{(i * 37) % 63}")
    }
    small.sort()
    var ok: bool = true
    for i in 1..63 {
        if small[i - 1] > small[i] { ok = false }
    }
    println(ok)
    println(small.len())
    var edge: Vec<str> = []
    for i in 0..64 {
        edge.push("k{10000 + (63 - i)}")
    }
    edge.sort()
    println(edge[0])
    println(edge[63])
    var asc: Vec<str> = []
    for i in 0..65 {
        asc.push("k{10000 + i}")
    }
    asc.sort()
    println(asc[0])
    println(asc[64])
    var big: Vec<str> = []
    var seed: i64 = 987654321
    for _i in 0..5000 {
        seed = seed * 6364136223846793005 +
            1442695040888963407
        big.push("key{((seed >> 33) & 2147483647) % 100000}")
    }
    big.sort()
    var bok: bool = true
    var lens: i64 = 0
    for i in 0..5000 {
        lens += len(big[i])
        if i > 0 && big[i - 1] > big[i] { bok = false }
    }
    println(bok)
    println(lens > 0)
}
"""
        want = (",app,apple,apple,banana,pear\n"
                "a,b,b,c\na,b,c\ntrue\nonly\n"
                "true\n63\nk10000\nk10063\n"
                "k10000\nk10064\ntrue\ntrue\n")
        for src in (probe,
                    probe.replace("#strict", "#nonstrict", 1)):
            r = build_and_run(src)
            self.assertEqual(r.returncode, 0,
                             r.stdout + r.stderr)
            self.assertEqual(r.stdout, want)



    def test_sortby_descending_reverse_and_str_merge(self):
        # Item 22: strictly-descending keys reverse in
        # O(n); descending WITH duplicates must not (equal
        # keys keep input order); str keys >= 64 merge.
        # f64 NaN-greatest / -0 == +0 order preserved.
        probe = """#strict
struct P { name: str, idx: i64 }
struct Q { score: f64, idx: i64 }
fn main() {
    var a: Vec<P> = []
    for i in 0..200 {
        a.push(P { name: "k{1000 + (199 - i) / 3}",
                   idx: i })
    }
    a.sortBy(|p| &p.name)
    var ok: bool = true
    for i in 1..200 {
        if a[i - 1].name > a[i].name { ok = false }
        if a[i - 1].name == a[i].name &&
            a[i - 1].idx > a[i].idx { ok = false }
    }
    println(ok)
    println(a[0].idx)
    println(a[199].idx)
    var b: Vec<P> = []
    var seed: i64 = 12345
    for i in 0..5000 {
        seed = seed * 6364136223846793005 +
            1442695040888963407
        b.push(P { name: "k{(seed >> 33) % 97}",
                   idx: i })
    }
    b.sortBy(|p| &p.name)
    var ok2: bool = true
    for i in 1..5000 {
        if b[i - 1].name > b[i].name { ok2 = false }
        if b[i - 1].name == b[i].name &&
            b[i - 1].idx > b[i].idx { ok2 = false }
    }
    println(ok2)
    var d: Vec<P> = []
    for i in 0..100 {
        d.push(P { name: "k{1000 + (99 - i)}", idx: i })
    }
    d.sortBy(|p| &p.name)
    println(d[0].idx)
    println(d[99].idx)
    var c: Vec<Q> = [Q { score: 0.0 / 0.0, idx: 0 },
                     Q { score: 2.0, idx: 1 },
                     Q { score: -0.0, idx: 2 },
                     Q { score: 0.0, idx: 3 }]
    c.sortBy(|q| q.score)
    println(c[0].idx)
    println(c[1].idx)
    println(c[3].idx)
}
"""
        want = "true\n197\n1\ntrue\n99\n0\n2\n3\n0\n"
        for src in (probe,
                    probe.replace("#strict", "#nonstrict", 1)):
            r = build_and_run(src)
            self.assertEqual(r.returncode, 0,
                             r.stdout + r.stderr)
            self.assertEqual(r.stdout, want)

    def test_sortby_scratch_freed_sorted_desc_inplace(self):
        # Item 23: sortBy leaked keys+idxs+old buffer
        # (allocLive +3/call strict; C exact). Sorted and
        # strictly-descending hits now skip the permute
        # buffer but still store cap=len (capacity()
        # observable, C parity), and push after either
        # still grows correctly. #nonstrict allocLive
        # counts uncollected scratch (collector owns it),
        # so only its contents/capacity lines are pinned
        # to the strict values via the second want.
        probe = """#strict
struct P { name: str, idx: i64 }
fn main() {
    println(allocLive())
    var xs: Vec<i64> = [3, 1, 2]
    xs.sortBy(|x| x)
    println(xs[0])
    println(xs.capacity())
    println(allocLive())
    var ys: Vec<i64> = [1, 2, 3]
    ys.reserve(100)
    println(ys.capacity())
    ys.sortBy(|x| x)
    println(ys.capacity())
    println(allocLive())
    ys.push(4)
    println(ys[3])
    println(len(ys))
    var zs: Vec<P> = []
    for i in 0..50 {
        zs.push(P { name: "k{1000 + (49 - i)}", idx: i })
    }
    zs.reserve(200)
    zs.sortBy(|p| &p.name)
    println(zs[0].idx)
    println(zs[49].idx)
    println(zs.capacity())
    zs.push(P { name: "k2000", idx: 50 })
    println(zs[50].idx)
    var ws: Vec<P> = []
    for i in 0..50 {
        ws.push(P { name: "k{1000 + i}", idx: i })
    }
    ws.sortBy(|p| &p.name)
    println(ws[0].idx)
    println(ws[49].idx)
    println(ws.capacity())
}
"""
        want_strict = ("0\n1\n3\n1\n128\n3\n2\n4\n4\n49\n"
                       "0\n50\n50\n0\n49\n50\n")
        want_nonstrict = ("0\n1\n3\n4\n128\n3\n8\n4\n4\n49\n"
                          "0\n50\n50\n0\n49\n50\n")
        for src, want in (
                (probe, want_strict),
                (probe.replace("#strict", "#nonstrict", 1),
                 want_nonstrict)):
            r = build_and_run(src)
            self.assertEqual(r.returncode, 0,
                             r.stdout + r.stderr)
            self.assertEqual(r.stdout, want)


    def test_sortby_cycle_permute_window(self):
        # Item 24: 24/32-byte elements at len >= 1024
        # permute in place by cycle-following (gross
        # reserve shrinks, cap=len, push-after works,
        # stability + payload integrity checked in-probe);
        # small n keeps the fresh-buffer path. Strict
        # output matches the C backend exactly; #nonstrict
        # allocLive counts uncollected scratch/shrink
        # buffers, contents/capacity pinned to strict.
        probe = """#strict
struct P { score: i64, idx: i64, a: i64, c: i64 }
struct Q { name: str, score: i64, idx: i64 }
fn main() {
    println(allocLive())
    var xs: Vec<P> = []
    xs.reserve(100000)
    var seed: i64 = 999
    for i in 0..2000 {
        seed = seed * 6364136223846793005 + 1442695040888963407
        xs.push(P { score: (seed >> 33) % 500, idx: i, a: i * 3, c: i * 7 })
    }
    xs.sortBy(|p| p.score)
    var bad: i64 = 0
    var sum: i64 = 0
    for i in 0..2000 {
        if xs[i].a != xs[i].idx * 3 || xs[i].c != xs[i].idx * 7 { bad += 1 }
        if i > 0 && xs[i - 1].score > xs[i].score { bad += 1 }
        if i > 0 && xs[i - 1].score == xs[i].score && xs[i - 1].idx > xs[i].idx { bad += 1 }
        sum += xs[i].idx
    }
    println(bad)
    println(sum)
    println(xs.capacity())
    println(allocLive())
    xs.push(P { score: 9999, idx: 2000, a: 6000, c: 14000 })
    println(xs[2000].idx)
    var qs: Vec<Q> = []
    for i in 0..1500 {
        qs.push(Q { name: "n{i}", score: (1499 - i) % 97, idx: i })
    }
    qs.sortBy(|q| q.score)
    var qbad: i64 = 0
    for i in 0..1500 {
        if qs[i].name != "n{qs[i].idx}" { qbad += 1 }
        if i > 0 && qs[i - 1].score > qs[i].score { qbad += 1 }
    }
    println(qbad)
    println(qs.capacity())
    var sm: Vec<P> = []
    for i in 0..40 {
        sm.push(P { score: 39 - i, idx: i, a: i * 3, c: i * 7 })
    }
    sm.sortBy(|p| p.score)
    println(sm[0].idx)
    println(sm[39].idx)
    println(sm.capacity())
}
"""
        want_strict = ("0\n0\n1999000\n2000\n1\n2000\n"
                       "0\n1500\n39\n0\n40\n")
        want_nonstrict = ("0\n0\n1999000\n2000\n5\n2000\n"
                          "0\n1500\n39\n0\n40\n")
        for src, want in (
                (probe, want_strict),
                (probe.replace("#strict", "#nonstrict", 1),
                 want_nonstrict)):
            r = build_and_run(src)
            self.assertEqual(r.returncode, 0,
                             r.stdout + r.stderr)
            self.assertEqual(r.stdout, want)

    def test_nursery_registry_skip_promotion_and_buf(self):
        # Young small objects skip the registry; survivors
        # promote in place, dead slots recycle, a young
        # bufNew(32) frees through the slot path, a Vec
        # buffer grows out of its slot, and a closure env
        # (set_drop on a young slot) survives collects.
        # Keep-set 6000 > 4096 slots, so the region fills
        # with old survivors and later allocs fall back to
        # the registry path mid-build.
        src = """#nonstrict
fn main() {
    var keep: Vec<str> = []
    for i in 0..6000 {
        keep.push("keep-{i}")
    }
    var total: i64 = 0
    for i in 0..200000 {
        val s: str = "item-" + strOf(i)
        total += len(s)
    }
    println(total)
    gcCollect()
    println(keep[0])
    println(keep[4095])
    println(keep[5999])
    println(gcLive() < 7000)
    val b = bufNew(32)
    bufSet(b, 0, 65)
    bufSet(b, 31, 66)
    println(bufGet(b, 0) + bufGet(b, 31))
    println(bufCap(b))
    bufFree(b)
    bufFree(b)
    println(bufCap(b))
    var xs: Vec<i64> = []
    for i in 0..10000 {
        xs.push(i)
    }
    var sum: i64 = 0
    for x in xs { sum += x }
    println(sum)
    val msg = "captured-{len(keep)}"
    val f = |x: i64| x + len(msg)
    gcCollect()
    println(f(1))
    println(keep[1234])
}
"""
        r = build_and_run(src)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(
            r.stdout,
            "2088890\nkeep-0\nkeep-4095\nkeep-5999\ntrue\n"
            "131\n32\n0\n49995000\n14\nkeep-1234\n")
        # GC stress: collect before every allocation while
        # young slots promote/recycle under a live Vec.
        stress = """#nonstrict
fn main() {
    var v: Vec<str> = []
    for i in 0..5000 {
        v.push("item-{i}")
    }
    var total: i64 = 0
    for s in v { total += len(s) }
    println(total)
    println(v[0])
    println(v[4999])
}
"""
        r = build_and_run(stress, {"KAT_GC_STRESS": "1"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(
            r.stdout, "43890\nitem-0\nitem-4999\n")
        # Spawned threads allocate through the nursery
        # under the real mutex once multi flips.
        r = build_and_run("#nonstrict\n" + SPAWN_ALLOC)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout, "true\ntrue\n6\n")

    def test_strict_alloc_entry_specialized(self):
        # #strict IR must call only the strict entry (the
        # literal "@kat_gc_malloc(" in user text survives
        # the assembly rename byte-for-byte), #nonstrict
        # keeps the generic entry, and both run exact.
        for mode, want, ban in (
                ("#strict", "@kat_gc_malloc_strict(",
                 "call ptr @kat_gc_malloc("),
                ("#nonstrict", "call ptr @kat_gc_malloc(",
                 "@kat_gc_malloc_strict(")):
            src = (mode + "\nfn main() {\n"
                   "    val s: str = \"item-\" + strOf(7)\n"
                   "    println(s)\n"
                   "    println(\"@kat_gc_malloc(i64 1)\")\n"
                   "}\n")
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "prog.kat")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(src)
                exe = os.path.join(td, "prog")
                ll = os.path.join(td, "prog.ll")
                r = subprocess.run(
                    KATC + ["build", path, "--target", "llvm",
                            "--emit-llvm", ll, "-o", exe],
                    capture_output=True, text=True,
                    timeout=120, cwd=td)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                with open(ll, encoding="utf-8") as fh:
                    ir = fh.read()
                self.assertIn(want, ir)
                self.assertNotIn(ban, ir)
                r = subprocess.run([exe], capture_output=True,
                                   text=True, timeout=120,
                                   cwd=td,
                                   stdin=subprocess.DEVNULL)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                self.assertEqual(
                    r.stdout,
                    "item-7\n@kat_gc_malloc(i64 1)\n")

    def test_mode_specialized_release_entries(self):
        # Perf 2026-12-24: #strict drop/retain/free/set_drop
        # rename to mode-constant _strict entries; #nonstrict
        # drop/retain/free calls are deleted (pure no-ops,
        # collector owns everything) while set_drop stays.
        # User literals naming the symbols survive both.
        body = (
            "fn main() {\n"
            "    var xs: Vec<str> = []\n"
            "    for i in 0..100 { xs.push(\"item-{i}\") }\n"
            "    val word = \"0123456789012345678901234567890123456789\"\n"
            "    val f = |x: i64| x + len(word)\n"
            "    val g = f\n"
            "    println(f(1) + g(2))\n"
            "    println(xs[99])\n"
            "    val ch = chan<i64>(1)\n"
            "    ch.send(5)\n"
            "    println(ch.recv())\n"
            "    println(\"@kat_gc_free(ptr %x)\")\n"
            "}\n")
        for mode in ("#strict", "#nonstrict"):
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "prog.kat")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(mode + "\n" + body)
                exe = os.path.join(td, "prog")
                ll = os.path.join(td, "prog.ll")
                r = subprocess.run(
                    KATC + ["build", path, "--target", "llvm",
                            "--emit-llvm", ll, "-o", exe],
                    capture_output=True, text=True,
                    timeout=120, cwd=td)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                with open(ll, encoding="utf-8") as fh:
                    ir = fh.read()
                if mode == "#strict":
                    for sym in ("kat_llvm_drop_ptr_strict",
                                "kat_llvm_retain_ptr_strict",
                                "kat_llvm_set_drop_strict",
                                "kat_gc_free_strict"):
                        self.assertIn(f"call void @{sym}(", ir)
                    for sym in ("kat_llvm_drop_ptr",
                                "kat_llvm_retain_ptr",
                                "kat_llvm_set_drop",
                                "kat_gc_free"):
                        self.assertNotIn(
                            f"call void @{sym}(", ir)
                else:
                    self.assertIn(
                        "call void @kat_llvm_set_drop(", ir)
                    for sym in ("kat_llvm_drop_ptr",
                                "kat_llvm_retain_ptr",
                                "kat_gc_free"):
                        self.assertNotIn(
                            f"call void @{sym}(", ir)
                for env in ({}, {"KAT_GC_STRESS": "1"}):
                    r = subprocess.run(
                        [exe], capture_output=True, text=True,
                        timeout=120, cwd=td,
                        stdin=subprocess.DEVNULL,
                        env={**os.environ, **env})
                    self.assertEqual(r.returncode, 0,
                                     r.stdout + r.stderr)
                    self.assertEqual(
                        r.stdout,
                        "83\nitem-99\n5\n@kat_gc_free(ptr %x)\n")

    def test_recursive_inline_clone(self):
        # Small self-recursive fns get an internal
        # alwaysinline clone (original self-calls -> clone,
        # clone self-calls -> original) so LLVM inlines one
        # recursion level; mutual recursion and main do not.
        # Defer/drop order, fn-value references and exact
        # results must be unchanged in both modes.
        body = (
            "fn walk(n: i64) -> i64 {\n"
            "    val s = \"level-{n}-padding\"\n"
            "    defer println(\"leave {n} {len(s)}\")\n"
            "    if n == 0 { return len(s) }\n"
            "    return walk(n - 1) + len(s)\n"
            "}\n"
            "fn even(n: i64) -> bool {\n"
            "    if n == 0 { return true }\n"
            "    return odd(n - 1)\n"
            "}\n"
            "fn odd(n: i64) -> bool {\n"
            "    if n == 0 { return false }\n"
            "    return even(n - 1)\n"
            "}\n"
            "fn fib(n: i64) -> i64 {\n"
            "    if n < 2 { return n }\n"
            "    return fib(n - 1) + fib(n - 2)\n"
            "}\n"
            "fn main() {\n"
            "    println(walk(3))\n"
            "    println(even(10))\n"
            "    val f = fib\n"
            "    println(f(15))\n"
            "    println(fib(20))\n"
            "}\n")
        want = ("leave 0 15\nleave 1 15\nleave 2 15\n"
                "leave 3 15\n60\ntrue\n610\n6765\n")
        for mode in ("#strict", "#nonstrict"):
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "prog.kat")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(mode + "\n" + body)
                exe = os.path.join(td, "prog")
                ll = os.path.join(td, "prog.ll")
                r = subprocess.run(
                    KATC + ["build", path, "--target", "llvm",
                            "--emit-llvm", ll, "-o", exe],
                    capture_output=True, text=True,
                    timeout=120, cwd=td)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                with open(ll, encoding="utf-8") as fh:
                    ir = fh.read()
                self.assertIn(
                    "define internal i64 @kat_fn_fib.inl("
                    "i64 %arg.n) alwaysinline {", ir)
                self.assertIn("@kat_fn_walk.inl(", ir)
                self.assertNotIn("@kat_fn_even.inl", ir)
                self.assertNotIn("@kat_fn_main.inl", ir)
                env = dict(os.environ)
                if mode == "#nonstrict":
                    env["KAT_GC_STRESS"] = "1"
                r = subprocess.run(
                    [exe], capture_output=True, text=True,
                    timeout=120, cwd=td, env=env,
                    stdin=subprocess.DEVNULL)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                self.assertEqual(r.stdout, want)

    def test_interp_fused_single_alloc(self):
        # Multi-piece interpolation builds in one malloc
        # (text lens constant, str strlen, i64 digits via
        # stack tmp) instead of a concat alloc+drop per
        # piece. Bytes, piece order, INT64_MIN, fresh-str
        # pieces and allocLive must match the old chain in
        # both modes (GC under stress: owned pieces are
        # roots across the malloc).
        body = (
            "fn shout(s: str) -> str { return s + \"!\" }\n"
            "fn main() {\n"
            "    val name: str = \"kaity\"\n"
            "    val empty: str = \"\"\n"
            "    val bob: str = \"bob\"\n"
            "    val neg: i64 = 0 - 9223372036854775807 - 1\n"
            "    println(\"hi {name} n={neg} z={0} "
            "b={true} f={1.5} e={empty} x\")\n"
            "    println(\"{shout(bob)}-{42}-"
            "{name}\")\n"
            "    var total: i64 = 0\n"
            "    for i in 0..1000 {\n"
            "        val s: str = \"item-{i}-{i * 2}\"\n"
            "        total += len(s)\n"
            "    }\n"
            "    println(total)\n"
            "    println(allocLive())\n"
            "}\n")
        want = ("hi kaity n=-9223372036854775808 z=0 "
                "b=true f=1.5 e= x\n"
                "bob!-42-kaity\n12335\n")
        for mode in ("#strict", "#nonstrict"):
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "prog.kat")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(mode + "\n" + body)
                exe = os.path.join(td, "prog")
                ll = os.path.join(td, "prog.ll")
                r = subprocess.run(
                    KATC + ["build", path, "--target", "llvm",
                            "--emit-llvm", ll, "-o", exe],
                    capture_output=True, text=True,
                    timeout=120, cwd=td)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                with open(ll, encoding="utf-8") as fh:
                    ir = fh.read()
                main_ir = ir.split(
                    "define void @kat_fn_main()", 1)[1]
                main_ir = main_ir.split("\n}\n", 1)[0]
                self.assertIn("%interp.tmp.", main_ir)
                self.assertNotIn("@kat_llvm_concat(",
                                 main_ir)
                self.assertNotIn("@kat_llvm_concat_i64(",
                                 main_ir)
                env = dict(os.environ)
                if mode == "#nonstrict":
                    env["KAT_GC_STRESS"] = "1"
                r = subprocess.run(
                    [exe], capture_output=True, text=True,
                    timeout=120, cwd=td, env=env,
                    stdin=subprocess.DEVNULL)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                if mode == "#strict":
                    self.assertEqual(r.stdout, want + "0\n")
                else:
                    self.assertTrue(
                        r.stdout.startswith(want), r.stdout)


    def test_concat_chain_fused_single_alloc(self):
        # 3+-operand str concat chains build in one malloc
        # (literal lens constant, strOf(i64) digits via stack
        # tmp, other operands strlen) instead of a concat
        # alloc+drop per +. Bytes, operand order, INT64_MIN,
        # fresh-str operands and allocLive must match the
        # old chain in both modes (GC under stress: owned
        # operands are roots across the malloc). 2-operand
        # concat keeps the kat_llvm_concat/_i64 paths.
        body = (
            "fn shout(s: str) -> str { return s + \"!\" }\n"
            "fn main() {\n"
            "    val name: str = \"kaity\"\n"
            "    val empty: str = \"\"\n"
            "    val neg: i64 = 0 - 9223372036854775807 - 1\n"
            "    println(\"hi \" + name + \" n=\" + "
            "strOf(neg) + \" z=\" + strOf(0) + empty + "
            "\" x\")\n"
            "    println(shout(\"bob\") + \"-\" + "
            "strOf(42) + \"-\" + name)\n"
            "    println(strOf(1) + strOf(2) + strOf(3) + "
            "strOf(4))\n"
            "    println((\"a\" + \"b\") + (name + \"c\"))\n"
            "    var total: i64 = 0\n"
            "    for i in 0..1000 {\n"
            "        val s: str = \"item-\" + strOf(i) + "
            "\"-\" + strOf(i * 2)\n"
            "        total += len(s)\n"
            "    }\n"
            "    println(total)\n"
            "    println(allocLive())\n"
            "}\n")
        want = ("hi kaity n=-9223372036854775808 z=0 x\n"
                "bob!-42-kaity\n1234\nabkaityc\n12335\n")
        for mode in ("#strict", "#nonstrict"):
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "prog.kat")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(mode + "\n" + body)
                exe = os.path.join(td, "prog")
                ll = os.path.join(td, "prog.ll")
                r = subprocess.run(
                    KATC + ["build", path, "--target", "llvm",
                            "--emit-llvm", ll, "-o", exe],
                    capture_output=True, text=True,
                    timeout=120, cwd=td)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                with open(ll, encoding="utf-8") as fh:
                    ir = fh.read()
                main_ir = ir.split(
                    "define void @kat_fn_main()", 1)[1]
                main_ir = main_ir.split("\n}\n", 1)[0]
                self.assertIn("%concat.tmp.", main_ir)
                self.assertNotIn("@kat_llvm_concat(",
                                 main_ir)
                self.assertNotIn("@kat_llvm_concat_i64(",
                                 main_ir)
                env = dict(os.environ)
                if mode == "#nonstrict":
                    env["KAT_GC_STRESS"] = "1"
                r = subprocess.run(
                    [exe], capture_output=True, text=True,
                    timeout=120, cwd=td, env=env,
                    stdin=subprocess.DEVNULL)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                if mode == "#strict":
                    self.assertEqual(r.stdout, want + "0\n")
                else:
                    self.assertTrue(
                        r.stdout.startswith(want), r.stdout)


    def test_split_lines_single_pass(self):
        # split/lines used to call count + part(i), and
        # part(i) rescanned from the start (plus substring
        # strlen of the tail) per piece -- O(n^2). The
        # single-pass helpers must return byte-identical
        # pieces: empty text/sep, adjacent/trailing seps,
        # overlapping sep, UTF-8 empty-sep snapping, fresh
        # owned arg, CRLF/lone-CR/no-final-newline lines,
        # allocLive 0 in #strict, GC-stress clean.
        body = (
            "fn show(xs: Vec<str>) {\n"
            "    print(len(xs))\n"
            "    print(\":\")\n"
            "    for x in xs {\n"
            "        print(\"[\")\n"
            "        print(x)\n"
            "        print(\"]\")\n"
            "    }\n"
            "    println(\"\")\n"
            "}\n"
            "fn mk() -> str { return \"x,y,z\" }\n"
            "fn main() {\n"
            "    show(split(\"\", \",\"))\n"
            "    show(split(\"a,,b,\", \",\"))\n"
            "    show(split(\"aaa\", \"aa\"))\n"
            "    show(split(\"abc\", \"\"))\n"
            "    show(split(\"\", \"\"))\n"
            "    show(split(\"h\u00e9llo\", \"\"))\n"
            "    show(split(\"a::b::::c\", \"::\"))\n"
            "    show(split(mk(), \",\"))\n"
            "    show(lines(\"\"))\n"
            "    show(lines(\"\\n\"))\n"
            "    show(lines(\"a\\r\\nb\\nc\"))\n"
            "    show(lines(\"a\\r\"))\n"
            "    show(lines(\"a\\n\\n\"))\n"
            "    show(lines(\"\\r\\n\"))\n"
            "    show(lines(\"no newline\"))\n"
            "    println(allocLive())\n"
            "}\n")
        want = ("1:[]\n4:[a][][b][]\n2:[][a]\n"
                "4:[a][b][c][]\n1:[]\n"
                "7:[h][][][l][l][o][]\n4:[a][b][][c]\n"
                "3:[x][y][z]\n0:\n1:[]\n3:[a][b][c]\n"
                "1:[a\n]\n2:[a][]\n1:[]\n"  # lone CR, LF via text mode
                "1:[no newline]\n")
        for mode in ("#strict", "#nonstrict"):
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "prog.kat")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(mode + "\n" + body)
                exe = os.path.join(td, "prog")
                ll = os.path.join(td, "prog.ll")
                r = subprocess.run(
                    KATC + ["build", path, "--target", "llvm",
                            "--emit-llvm", ll, "-o", exe],
                    capture_output=True, text=True,
                    timeout=120, cwd=td)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                with open(ll, encoding="utf-8") as fh:
                    ir = fh.read()
                main_ir = ir.split(
                    "define void @kat_fn_main()", 1)[1]
                main_ir = main_ir.split("\n}\n", 1)[0]
                self.assertIn("@kat_llvm_split_into(",
                              main_ir)
                self.assertIn("@kat_llvm_lines_into(",
                              main_ir)
                self.assertNotIn("@kat_llvm_split_part(",
                                 main_ir)
                self.assertNotIn("@kat_llvm_lines_part(",
                                 main_ir)
                env = dict(os.environ)
                if mode == "#nonstrict":
                    env["KAT_GC_STRESS"] = "1"
                r = subprocess.run(
                    [exe], capture_output=True, text=True,
                    timeout=120, cwd=td, env=env,
                    stdin=subprocess.DEVNULL)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                if mode == "#strict":
                    self.assertEqual(r.stdout, want + "0\n")
                else:
                    self.assertTrue(
                        r.stdout.startswith(want), r.stdout)


    def test_replace_strstr_adaptive_density(self):
        # replace count/fill used to strncmp at every byte
        # offset and copy non-match bytes one by one. Both
        # phases now jump hit-to-hit with strstr and memcpy
        # spans; dense hits (avg gap < 16, checked at
        # power-of-two hit counts) restart on the byte loop
        # because strstr call overhead dominates there
        # (measured 9 -> 87 ms on "ab" x60k without it).
        # Semantics unchanged: non-overlapping left-to-right,
        # empty/overlong/no-match copies, allocLive 0 strict.
        body = (
            "fn run() {\n"
            "    println(replace(\"aaa\", \"aa\", \"b\"))\n"
            "    println(replace(\"abc\", \"\", \"x\"))\n"
            "    println(replace(\"abc\", \"abcd\", \"x\"))\n"
            "    println(replace(\"abc\", \"z\", \"x\"))\n"
            "    println(replace(\"\", \"a\", \"b\"))\n"
            "    println(replace(\"aXbXc\", \"X\", \"\"))\n"
            "    println(replace(\"hello\", \"l\", \"LL\"))\n"
            "    println(replace(repeat(\"ab\", 20),"
            " \"ab\", \"x\"))\n"
            "    println(len(replace(repeat(\"ab\", 5000),"
            " \"ab\", \"xyz\")))\n"
            "    println(len(replace("
            "repeat(\"the fox runs; \", 1000),"
            " \"fox\", \"wolf\")))\n"
            "    val mixed: str = repeat(\"z\", 3000)"
            " + repeat(\"ab\", 3000)\n"
            "    println(len(replace(mixed, \"ab\", \"q\")))\n"
            "}\n"
            "fn main() {\n"
            "    run()\n"
            "    println(allocLive())\n"
            "}\n")
        want = ("ba\nabc\nabc\nabc\n\nabc\nheLLLLo\n"
                + "x" * 20 + "\n15000\n15000\n6000\n")
        for mode in ("#strict", "#nonstrict"):
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "prog.kat")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(mode + "\n" + body)
                exe = os.path.join(td, "prog")
                r = subprocess.run(
                    KATC + ["build", path, "--target", "llvm",
                            "-o", exe],
                    capture_output=True, text=True,
                    timeout=120, cwd=td)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                env = dict(os.environ)
                if mode == "#nonstrict":
                    env["KAT_GC_STRESS"] = "1"
                r = subprocess.run(
                    [exe], capture_output=True, text=True,
                    timeout=120, cwd=td, env=env,
                    stdin=subprocess.DEVNULL)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                if mode == "#strict":
                    self.assertEqual(r.stdout, want + "0\n")
                else:
                    self.assertTrue(
                        r.stdout.startswith(want), r.stdout)


    def test_repeat_pad_doubling_memcpy(self):
        # padStart/padEnd filled byte-by-byte with an srem
        # per byte; repeat memcpy'd once per copy. Both now
        # seed one pattern copy and double with memcpy from
        # the filled prefix (log copies). Semantics pinned:
        # pad phase shift on excess trim (padStart keeps the
        # tail of the generated pad run), empty/negative
        # repeat, allocLive 0 strict.
        body = (
            "fn run() {\n"
            "    println(repeat(\"ab\", 0) + \"|\")\n"
            "    println(repeat(\"ab\", -3) + \"|\")\n"
            "    println(repeat(\"\", 5) + \"|\")\n"
            "    println(repeat(\"a\", 1))\n"
            "    println(repeat(\"abc\", 3))\n"
            "    println(repeat(\"ab\", 7))\n"
            "    println(padStart(\"hi\", 8, \"ab\"))\n"
            "    println(padEnd(\"hi\", 8, \"ab\"))\n"
            "    println(padStart(\"hi\", 7, \"xyz\"))\n"
            "    println(padEnd(\"hi\", 7, \"xyz\"))\n"
            "    println(padStart(\"hello\", 3, \"ab\"))\n"
            "    println(padStart(\"hi\", 10, \"\"))\n"
            "    println(padStart(\"\", 5, \"ab\"))\n"
            "    println(padEnd(\"\", 5, \"ab\"))\n"
            "    println(len(padStart(\"hi\", 100001,"
            " \"abc\")))\n"
            "    println(len(padEnd(\"hi\", 100001,"
            " \"abc\")))\n"
            "    println(len(repeat(\"abcd\", 25001)))\n"
            "    println(len(repeat(\"x\", 100003)))\n"
            "}\n"
            "fn main() {\n"
            "    run()\n"
            "    println(allocLive())\n"
            "}\n")
        want = ("|\n|\n|\na\nabcabcabc\n"
                "ababababababab\nabababhi\nhiababab\n"
                "yzxyzhi\nhixyzxy\nhello\nhi\nbabab\n"
                "ababa\n100001\n100001\n100004\n100003\n")
        for mode in ("#strict", "#nonstrict"):
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "prog.kat")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(mode + "\n" + body)
                exe = os.path.join(td, "prog")
                r = subprocess.run(
                    KATC + ["build", path, "--target", "llvm",
                            "-o", exe],
                    capture_output=True, text=True,
                    timeout=120, cwd=td)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                env = dict(os.environ)
                if mode == "#nonstrict":
                    env["KAT_GC_STRESS"] = "1"
                r = subprocess.run(
                    [exe], capture_output=True, text=True,
                    timeout=120, cwd=td, env=env,
                    stdin=subprocess.DEVNULL)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                if mode == "#strict":
                    self.assertEqual(r.stdout, want + "0\n")
                else:
                    self.assertTrue(
                        r.stdout.startswith(want), r.stdout)


    def test_case_ascii_swar_fast_path(self):
        # toUpper/toLower called utf8_decode + case_map per
        # codepoint even for plain ASCII. kat_llvm_case now
        # flips 8 ASCII bytes at a time (SWAR range mask),
        # scalar-flips the tail, and hands any byte >= 128
        # to the existing decode/map/encode path, re-entering
        # the fast loop after it. Semantics pinned: ASCII
        # boundaries, Latin/Greek/Cyrillic maps, sharp-s and
        # division/multiplication signs unchanged, unicode
        # at every offset mod 8, allocLive 0 strict.
        body = (
            "fn run() {\n"
            "    println(toUpper(\"\") + \"|\")\n"
            "    println(toUpper(\"@az[`AZ{{09 !~\"))\n"
            "    println(toLower(\"@AZ[`az{{09 !~\"))\n"
            "    println(toUpper(\"\u00e0\u00e9\u00ff\u00e7\u00f8\u00f7\"))\n"
            "    println(toLower(\"\u00c0\u00c9\u0178\u00c7\u00d8\u00d7\"))\n"
            "    println(toUpper(\"\u03b1\u03b2\u03c2\u03c3\u03c9\"))\n"
            "    println(toLower(\"\u0391\u0392\u03a3\u03a9\"))\n"
            "    println(toUpper(\"\u0430\u0431\u044f\u0451\"))\n"
            "    println(toLower(\"\u0410\u0411\u042f\u0401\"))\n"
            "    println(toUpper(\"a\u00e9B\u00dfc\"))\n"
            "    println(toLower(\"A\u00c9B\u00dfC\"))\n"
            "    for k in 0..10 {\n"
            "        println(toUpper(repeat(\"a\", k)"
            " + \"\u00e9bcdefghij\"))\n"
            "        println(toLower(repeat(\"A\", k)"
            " + \"\u00c9BCDEFGHIJ\"))\n"
            "    }\n"
            "    println(len(toUpper(repeat(\"aBcDeF \","
            " 10000))))\n"
            "    println(substring(toLower(repeat("
            "\"AbCdEf \", 10000)), 69990, 70000))\n"
            "}\n"
            "fn main() {\n"
            "    run()\n"
            "    println(allocLive())\n"
            "}\n")
        want = ("|\n@AZ[`AZ{09 !~\n@az[`az{09 !~\n"
                "\u00c0\u00c9\u0178\u00c7\u00d8\u00f7\n"
                "\u00e0\u00e9\u00ff\u00e7\u00f8\u00d7\n"
                "\u0391\u0392\u03a3\u03a3\u03a9\n"
                "\u03b1\u03b2\u03c3\u03c9\n"
                "\u0410\u0411\u042f\u0401\n"
                "\u0430\u0431\u044f\u0451\n"
                "A\u00c9B\u00dfC\na\u00e9b\u00dfc\n")
        for k in range(10):
            want += "A" * k + "\u00c9BCDEFGHIJ\n"
            want += "a" * k + "\u00e9bcdefghij\n"
        want += "70000\nef abcdef \n"
        for mode in ("#strict", "#nonstrict"):
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "prog.kat")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(mode + "\n" + body)
                exe = os.path.join(td, "prog")
                r = subprocess.run(
                    KATC + ["build", path, "--target", "llvm",
                            "-o", exe],
                    capture_output=True, text=True,
                    timeout=120, cwd=td)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                env = dict(os.environ)
                if mode == "#nonstrict":
                    env["KAT_GC_STRESS"] = "1"
                r = subprocess.run(
                    [exe], capture_output=True, text=True,
                    timeout=120, cwd=td, env=env,
                    stdin=subprocess.DEVNULL)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                if mode == "#strict":
                    self.assertEqual(r.stdout, want + "0\n")
                else:
                    self.assertTrue(
                        r.stdout.startswith(want), r.stdout)



    def test_vec_join_stpcpy_copy(self):
        # vec_join strlen'd every element twice (measure +
        # copy) plus two memcpy per element. The copy phase
        # now stpcpy's each element (returns the end ptr)
        # after a known-length separator memcpy: one strlen
        # + one scan-copy per element, same single alloc.
        # Semantics pinned: empty vec/elems/separator,
        # unicode, long separator, fresh receiver, free-fn
        # join, allocLive 0 strict.
        body = (
            "fn run() {\n"
            "    var e: Vec<str> = Vec.new()\n"
            "    println(\"[\" + e.join(\",\") + \"]\")\n"
            "    var one: Vec<str> = Vec.new()\n"
            "    one.push(\"solo\")\n"
            "    println(one.join(\"--\"))\n"
            "    var xs: Vec<str> = Vec.new()\n"
            "    xs.push(\"\")\n"
            "    xs.push(\"a\")\n"
            "    xs.push(\"\")\n"
            "    xs.push(\"\\u00e9\\u732b\")\n"
            "    xs.push(\"\")\n"
            "    println(\"[\" + xs.join(\"|\") + \"]\")\n"
            "    println(\"[\" + xs.join(\"\") + \"]\")\n"
            "    println(xs.join(\" <==> \"))\n"
            "    println(join(xs, \"+\"))\n"
            "    var big: Vec<str> = Vec.new()\n"
            "    for i in 0..1000 { big.push(\"x\" + strOf(i)) }\n"
            "    println(len(big.join(\",\")))\n"
            "    println(substring(big.join(\",\"), 0, 12))\n"
            "}\n"
            "fn main() {\n"
            "    run()\n"
            "    println(allocLive())\n"
            "}\n")
        want = ("[]\nsolo\n[|a||\u00e9\u732b|]\n[a\u00e9\u732b]\n"
                " <==> a <==>  <==> \u00e9\u732b <==> \n"
                "+a++\u00e9\u732b+\n")
        joined = ",".join("x%d" % i for i in range(1000))
        want += "%d\n%s\n" % (len(joined), joined[:12])
        for mode in ("#strict", "#nonstrict"):
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "prog.kat")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(mode + "\n" + body)
                exe = os.path.join(td, "prog")
                r = subprocess.run(
                    KATC + ["build", path, "--target", "llvm",
                            "-o", exe],
                    capture_output=True, text=True,
                    timeout=120, cwd=td)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                env = dict(os.environ)
                if mode == "#nonstrict":
                    env["KAT_GC_STRESS"] = "1"
                r = subprocess.run(
                    [exe], capture_output=True, text=True,
                    timeout=120, cwd=td, env=env,
                    stdin=subprocess.DEVNULL)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                if mode == "#strict":
                    self.assertEqual(r.stdout, want + "0\n")
                else:
                    self.assertTrue(
                        r.stdout.startswith(want), r.stdout)

    def test_substring_bounded_strnlen(self):
        # substring(big, 0, 12) strlen'd the whole string.
        # With len >= 0 and no start+len overflow risk the
        # length scan is now strnlen(s, end + 1), which
        # decides every clamp/snap identically. Negative
        # len and INT64_MAX start/len keep full strlen.
        body = (
            "fn run() {\n"
            "    println(\"[\" + substring(\"hello\", 0, 5) + \"]\")\n"
            "    println(\"[\" + substring(\"hello\", -2, 99) + \"]\")\n"
            "    println(\"[\" + substring(\"hello\", 3, -1) + \"]\")\n"
            "    println(\"[\" + substring(\"hello\", 99, 5) + \"]\")\n"
            "    println(\"[\" + substring(\"hello\", 5, 5) + \"]\")\n"
            "    println(\"[\" + substring(\"hello\", 4, 99) + \"]\")\n"
            "    println(\"[\" + substring(\"\", 0, 5) + \"]\")\n"
            "    println(\"[\" + substring(\"hello\", 0, 0) + \"]\")\n"
            "    println(\"[\" + substring(\"hello\", 1,"
            " 9223372036854775807) + \"]\")\n"
            "    println(\"[\" + substring(\"hello\","
            " 9223372036854775807, 5) + \"]\")\n"
            "    println(len(substring(\"🎀x🎀y\","
            " 1, 6)))\n"
            "    println(\"[\" + substring(\"🎀x🎀y\","
            " 0, 4) + \"]\")\n"
            "    println(\"[\" + substring(\"🎀x🎀y\","
            " 0, 5) + \"]\")\n"
            "    var big = repeat(\"abcdefghij\", 60000)\n"
            "    println(substring(big, 0, 12))\n"
            "    println(substring(big, 300000, 12))\n"
            "    println(substring(big, 599988, 12))\n"
            "    println(\"[\" + trim(\"  hi  \") + \"]\")\n"
            "}\n"
            "fn main() {\n"
            "    run()\n"
            "    println(allocLive())\n"
            "}\n")
        want = ("[hello]\n[hello]\n[lo]\n[]\n[]\n[o]\n[]\n[]\n"
                "[ello]\n[]\n1\n[\U0001F380]\n[\U0001F380x]\n"
                "abcdefghijab\nabcdefghijab\nijabcdefghij\n[hi]\n")
        for mode in ("#strict", "#nonstrict"):
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "prog.kat")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(mode + "\n" + body)
                exe = os.path.join(td, "prog")
                r = subprocess.run(
                    KATC + ["build", path, "--target", "llvm",
                            "-o", exe],
                    capture_output=True, text=True,
                    timeout=120, cwd=td)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                env = dict(os.environ)
                if mode == "#nonstrict":
                    env["KAT_GC_STRESS"] = "1"
                r = subprocess.run(
                    [exe], capture_output=True, text=True,
                    timeout=120, cwd=td, env=env,
                    stdin=subprocess.DEVNULL)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                if mode == "#strict":
                    self.assertEqual(r.stdout, want + "0\n")
                else:
                    self.assertTrue(
                        r.stdout.startswith(want), r.stdout)


    def test_char_count_swar_wide_and_scalar(self):
        # charCount: scalar wrapper under 32 bytes, four-word
        # SWAR + one-word + scalar tail above. Continuation
        # bytes (10xxxxxx) are the only bytes not counted.
        body = (
            "fn run() {\n"
            "    println(charCount(\"\"))\n"
            "    println(charCount(\"a\"))\n"
            "    println(charCount(\"hello\"))\n"
            "    println(charCount(\"\U0001F380x\U0001F380y\"))\n"
            "    println(charCount(repeat(\"\u00e9\", 9)))\n"
            "    println(charCount(\"abcdefg\U0001F380\"))\n"
            "    println(charCount(\"\U0001F380abcdefg\"))\n"
            "    println(charCount(\"12345678\"))\n"
            "    println(charCount(\"123456789\"))\n"
            "    println(charCount(repeat(\"a\", 31)))\n"
            "    println(charCount(repeat(\"a\", 32)))\n"
            "    println(charCount(repeat(\"a\", 33)))\n"
            "    println(charCount(repeat(\"\u03b1\", 20)))\n"
            "    var big = repeat(\"\U0001F380x\u00e9\", 1000)\n"
            "    println(charCount(big))\n"
            "    println(len(big))\n"
            "}\n"
            "fn main() {\n"
            "    run()\n"
            "    println(allocLive())\n"
            "}\n")
        want = "0\n1\n5\n4\n9\n8\n8\n8\n9\n31\n32\n33\n20\n3000\n7000\n"
        for mode in ("#strict", "#nonstrict"):
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "prog.kat")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(mode + "\n" + body)
                exe = os.path.join(td, "prog")
                r = subprocess.run(
                    KATC + ["build", path, "--target", "llvm",
                            "-o", exe],
                    capture_output=True, text=True,
                    timeout=120, cwd=td)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                env = dict(os.environ)
                if mode == "#nonstrict":
                    env["KAT_GC_STRESS"] = "1"
                r = subprocess.run(
                    [exe], capture_output=True, text=True,
                    timeout=120, cwd=td, env=env,
                    stdin=subprocess.DEVNULL)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                if mode == "#strict":
                    self.assertEqual(r.stdout, want + "0\n")
                else:
                    self.assertTrue(
                        r.stdout.startswith(want), r.stdout)

    def test_byteat_codepointat_bounded_strnlen(self):
        # byteAt/codepointAt strlen'd the whole string for
        # one index. Fixed 4096 strnlen bound for small i
        # (varying bound cannot hoist out of caller loops),
        # full strlen for large i / INT64_MAX, negative i
        # unscanned. Semantics identical.
        body = (
            "fn run() {\n"
            "    println(byteAt(\"hello\", 0))\n"
            "    println(byteAt(\"hello\", 4))\n"
            "    println(byteAt(\"hello\", 5))\n"
            "    println(byteAt(\"hello\", -1))\n"
            "    println(byteAt(\"\", 0))\n"
            "    println(byteAt(\"hello\","
            " 9223372036854775807))\n"
            "    println(byteAt(\"\U0001F380x\", 0))\n"
            "    println(byteAt(\"\U0001F380x\", 3))\n"
            "    println(byteAt(\"\U0001F380x\", 4))\n"
            "    println(codepointAt(\"hello\", 0))\n"
            "    println(codepointAt(\"hello\", 4))\n"
            "    println(codepointAt(\"hello\", 5))\n"
            "    println(codepointAt(\"hello\", -1))\n"
            "    println(codepointAt(\"\", 0))\n"
            "    println(codepointAt(\"hello\","
            " 9223372036854775807))\n"
            "    println(codepointAt(\"\U0001F380x\", 0))\n"
            "    println(codepointAt(\"\U0001F380x\", 1))\n"
            "    println(codepointAt(\"\U0001F380x\", 4))\n"
            "    println(codepointAt(\"\u00e9\", 0))\n"
            "    println(codepointAt(\"\u00e9\", 1))\n"
            "    println(codepointAt(\"\u03b1\u03b2\", 2))\n"
            "    val big = repeat(\"abcdefghij\", 60000)\n"
            "    println(byteAt(big, 4095))\n"
            "    println(byteAt(big, 4096))\n"
            "    println(byteAt(big, 599999))\n"
            "    println(byteAt(big, 600000))\n"
            "    println(codepointAt(big, 4092))\n"
            "    println(codepointAt(big, 4093))\n"
            "    println(codepointAt(big, 599999))\n"
            "    println(codepointAt(big, 600000))\n"
            "    val tail = repeat(\"a\", 100) +"
            " \"\U0001F380\"\n"
            "    println(codepointAt(tail, 100))\n"
            "    println(codepointAt(tail, 103))\n"
            "}\n"
            "fn main() {\n"
            "    run()\n"
            "    println(allocLive())\n"
            "}\n")
        want = ("104\n111\n0\n0\n0\n0\n240\n128\n120\n"
                "104\n111\n-1\n-1\n-1\n-1\n127872\n-1\n"
                "120\n233\n-1\n946\n"
                "102\n103\n106\n0\n99\n100\n106\n-1\n"
                "127872\n-1\n")
        for mode in ("#strict", "#nonstrict"):
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "prog.kat")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(mode + "\n" + body)
                exe = os.path.join(td, "prog")
                r = subprocess.run(
                    KATC + ["build", path, "--target", "llvm",
                            "-o", exe],
                    capture_output=True, text=True,
                    timeout=120, cwd=td)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                env = dict(os.environ)
                if mode == "#nonstrict":
                    env["KAT_GC_STRESS"] = "1"
                r = subprocess.run(
                    [exe], capture_output=True, text=True,
                    timeout=120, cwd=td, env=env,
                    stdin=subprocess.DEVNULL)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                if mode == "#strict":
                    self.assertEqual(r.stdout, want + "0\n")
                else:
                    self.assertTrue(
                        r.stdout.startswith(want), r.stdout)


    def test_parse_i64_digit_check(self):
        # parseI64 digit check is sub+ule; the saturation
        # udiv-by-10 stays (constant divisor = magic
        # multiply; a fixed-threshold compare measured
        # slower on long inputs). Saturation edges exact.
        cases = [
            "0", "-0", "+0", "  42", "\t-42xyz", "+123",
            "007", "9223372036854775807",
            "9223372036854775808", "9223372036854775806",
            "-9223372036854775808", "-9223372036854775809",
            "-9223372036854775807",
            "99999999999999999999999",
            "-99999999999999999999999",
            "92233720368547758070", "-92233720368547758080",
            "", " ", "-", "+", "abc", "  - 5", "12a34",
            "18446744073709551615", "0009223372036854775807",
            "0009223372036854775808", "-0009223372036854775808",
            "9223372036854775799", "9223372036854775800",
            "-9223372036854775800", "/5", ":5",
        ]
        body = "fn main() {\n" + "".join(
            f'    println(parseI64("{c}"))\n'
            for c in cases) + (
            "    println(allocLive())\n}\n")
        want = ("0\n0\n0\n42\n-42\n123\n7\n"
                "9223372036854775807\n9223372036854775807\n"
                "9223372036854775806\n-9223372036854775808\n"
                "-9223372036854775808\n-9223372036854775807\n"
                "9223372036854775807\n-9223372036854775808\n"
                "9223372036854775807\n-9223372036854775808\n"
                "0\n0\n0\n0\n0\n0\n12\n"
                "9223372036854775807\n9223372036854775807\n"
                "9223372036854775807\n-9223372036854775808\n"
                "9223372036854775799\n9223372036854775800\n"
                "-9223372036854775800\n0\n0\n")
        for mode in ("#strict", "#nonstrict"):
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "prog.kat")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(mode + "\n" + body)
                exe = os.path.join(td, "prog")
                r = subprocess.run(
                    KATC + ["build", path, "--target", "llvm",
                            "-o", exe],
                    capture_output=True, text=True,
                    timeout=120, cwd=td)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                env = dict(os.environ)
                if mode == "#nonstrict":
                    env["KAT_GC_STRESS"] = "1"
                r = subprocess.run(
                    [exe], capture_output=True, text=True,
                    timeout=120, cwd=td, env=env,
                    stdin=subprocess.DEVNULL)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                if mode == "#strict":
                    self.assertEqual(r.stdout, want + "0\n")
                else:
                    self.assertTrue(
                        r.stdout.startswith(want), r.stdout)


    def test_trim_swar_word_skip_and_direct_copy(self):
        # trim: scalar wrapper under 32 bytes, wide half
        # skips all-whitespace 8-byte words (SWAR mask for
        # 9..13 and 32, >= 0x80 aliases excluded), direct
        # alloc+memcpy instead of substring's rescan.
        body = (
            "fn run() {\n"
            "    println(\"[\" + trim(\"\") + \"]\")\n"
            "    println(\"[\" + trim(\"   \") + \"]\")\n"
            "    println(\"[\" + trim(\"\\t\\n\\r\\u000b\\u000c \")"
            " + \"]\")\n"
            "    println(\"[\" + trim(\"hi\") + \"]\")\n"
            "    println(\"[\" + trim(\"  hi  \") + \"]\")\n"
            "    println(\"[\" + trim(\"\\t\\n hello world \\r\\n\")"
            " + \"]\")\n"
            "    println(\"[\" + trim(\" a b \") + \"]\")\n"
            "    println(len(trim(\"  \" + chr(137) + \"  \")))\n"
            "    println(len(trim(\"  \" + chr(141) + \"  \")))\n"
            "    println(\"[\" + trim(repeat(\" \", 31) + \"x\""
            " + repeat(\" \", 31)) + \"]\")\n"
            "    println(\"[\" + trim(repeat(\" \", 32) + \"x\""
            " + repeat(\"\\t\", 32)) + \"]\")\n"
            "    println(\"[\" + trim(repeat(\" \", 33) + \"x\""
            " + repeat(\" \", 33)) + \"]\")\n"
            "    println(\"[\" + trim(repeat(\"\\t\\n\\r\\u000b"
            "\\u000c \\t\\n\", 20) + \"mid\""
            " + repeat(\" \\n\\t\\r\", 40)) + \"]\")\n"
            "    println(len(trim(repeat(\" \", 100000))))\n"
            "    println(\"[\" + trim(repeat(\" \", 50000) + \"mid\""
            " + repeat(\"\\t\", 50000)) + \"]\")\n"
            "    println(len(trim(repeat(\"\\t \", 40000) + \"x\""
            " + repeat(\" \\n\", 40000))))\n"
            "    var s = \"   padded   \"\n"
            "    println(\"[\" + trim(s) + \"]\")\n"
            "    println(\"[\" + s + \"]\")\n"
            "}\n"
            "fn main() {\n"
            "    run()\n"
            "    println(allocLive())\n"
            "}\n")
        want = ("[]\n[]\n[]\n[hi]\n[hi]\n[hello world]\n[a b]\n"
                "2\n2\n[x]\n[x]\n[x]\n[mid]\n0\n[mid]\n1\n"
                "[padded]\n[   padded   ]\n")
        for mode in ("#strict", "#nonstrict"):
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "prog.kat")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(mode + "\n" + body)
                exe = os.path.join(td, "prog")
                r = subprocess.run(
                    KATC + ["build", path, "--target", "llvm",
                            "-o", exe],
                    capture_output=True, text=True,
                    timeout=120, cwd=td)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                env = dict(os.environ)
                if mode == "#nonstrict":
                    env["KAT_GC_STRESS"] = "1"
                r = subprocess.run(
                    [exe], capture_output=True, text=True,
                    timeout=120, cwd=td, env=env,
                    stdin=subprocess.DEVNULL)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                if mode == "#strict":
                    self.assertEqual(r.stdout, want + "0\n")
                else:
                    self.assertTrue(
                        r.stdout.startswith(want), r.stdout)

    def test_starts_with_first_byte_gate(self):
        # startsWith: first-byte gate (empty prefix true,
        # byte-0 mismatch false without strlen'ing the
        # whole prefix), then the old strlen+strncmp.
        # Semantics must stay exact at every boundary:
        # empty s/pre, equal, pre longer, mismatch at
        # byte 0 / inside, long prefixes, UTF-8.
        body = (
            "fn show(s: str, p: str) {\n"
            "    print(startsWith(s, p))\n"
            "    print(\" \")\n"
            "}\n"
            "fn main() {\n"
            "    show(\"\", \"\")\n"
            "    show(\"a\", \"\")\n"
            "    show(\"\", \"a\")\n"
            "    show(\"abc\", \"abc\")\n"
            "    show(\"abc\", \"abcd\")\n"
            "    show(\"abcd\", \"abc\")\n"
            "    show(\"abc\", \"abd\")\n"
            "    show(\"abc\", \"zbc\")\n"
            "    show(repeat(\"a\", 5000) + \"tail\","
            " repeat(\"a\", 5000))\n"
            "    show(repeat(\"a\", 5000),"
            " repeat(\"a\", 5000) + \"x\")\n"
            "    show(repeat(\"a\", 4096) + \"b\","
            " repeat(\"a\", 4096))\n"
            "    show(repeat(\"a\", 4097),"
            " repeat(\"a\", 4096) + \"b\")\n"
            "    show(\"h\\u00e9llo\", \"h\\u00e9\")\n"
            "    show(\"h\\u00e9llo\", \"h\\u00e8\")\n"
            "    println(\"\")\n"
            "    println(allocLive())\n"
            "}\n")
        want = ("true true false true false true false "
                "false true false true false true false \n")
        for mode in ("#strict", "#nonstrict"):
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "prog.kat")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(mode + "\n" + body)
                exe = os.path.join(td, "prog")
                r = subprocess.run(
                    KATC + ["build", path, "--target", "llvm",
                            "-o", exe],
                    capture_output=True, text=True,
                    timeout=120, cwd=td)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                env = dict(os.environ)
                if mode == "#nonstrict":
                    env["KAT_GC_STRESS"] = "1"
                r = subprocess.run(
                    [exe], capture_output=True, text=True,
                    timeout=120, cwd=td, env=env,
                    stdin=subprocess.DEVNULL)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                if mode == "#strict":
                    self.assertEqual(r.stdout, want + "0\n")
                else:
                    self.assertTrue(
                        r.stdout.startswith(want), r.stdout)

    def test_ends_with_bounded_suffix_scan(self):
        # endsWith: empty-suffix gate (true without
        # strlen'ing s), strnlen(suf, ls + 1) caps the
        # suffix scan (capped lf = ls + 1 proves lf > ls),
        # strncmp with known lf replaces strcmp.
        # Semantics must stay exact at every boundary:
        # empty s/suf, equal, suf longer, mismatch at
        # tail start / inside, long suffixes, UTF-8.
        body = (
            "fn show(s: str, p: str) {\n"
            "    print(endsWith(s, p))\n"
            "    print(\" \")\n"
            "}\n"
            "fn main() {\n"
            "    show(\"\", \"\")\n"
            "    show(\"a\", \"\")\n"
            "    show(\"\", \"a\")\n"
            "    show(\"abc\", \"abc\")\n"
            "    show(\"abc\", \"abcd\")\n"
            "    show(\"abcd\", \"abc\")\n"
            "    show(\"abcd\", \"bcd\")\n"
            "    show(\"abc\", \"abd\")\n"
            "    show(\"abc\", \"zbc\")\n"
            "    show(repeat(\"a\", 5000) + \"tail\","
            " repeat(\"a\", 5000))\n"
            "    show(repeat(\"a\", 5000),"
            " repeat(\"a\", 5000) + \"x\")\n"
            "    show(\"tail\" + repeat(\"a\", 5000),"
            " repeat(\"a\", 5000))\n"
            "    show(repeat(\"a\", 4096) + \"b\","
            " repeat(\"a\", 4096))\n"
            "    show(repeat(\"a\", 4097),"
            " repeat(\"a\", 4096) + \"b\")\n"
            "    show(\"h\\u00e9llo\", \"llo\")\n"
            "    show(\"h\\u00e9llo\", \"\\u00e9llo\")\n"
            "    show(\"h\\u00e9llo\", \"\\u00e8llo\")\n"
            "    println(\"\")\n"
            "    println(allocLive())\n"
            "}\n")
        want = ("true true false true false false true "
                "false false false false true false false "
                "true true false \n")
        for mode in ("#strict", "#nonstrict"):
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "prog.kat")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(mode + "\n" + body)
                exe = os.path.join(td, "prog")
                r = subprocess.run(
                    KATC + ["build", path, "--target", "llvm",
                            "-o", exe],
                    capture_output=True, text=True,
                    timeout=120, cwd=td)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                env = dict(os.environ)
                if mode == "#nonstrict":
                    env["KAT_GC_STRESS"] = "1"
                r = subprocess.run(
                    [exe], capture_output=True, text=True,
                    timeout=120, cwd=td, env=env,
                    stdin=subprocess.DEVNULL)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                if mode == "#strict":
                    self.assertEqual(r.stdout, want + "0\n")
                else:
                    self.assertTrue(
                        r.stdout.startswith(want), r.stdout)


    def test_map_str_key_eq_strcmp_handoff(self):
        # Map<str, _> probe eq: inline byte loop for the
        # first 16 bytes, vectorized strcmp after 16 equal
        # bytes. Keys at/around the handoff boundary and
        # long keys differing only at the tail must resolve
        # exactly; contains/indexOf empty/single-char
        # semantics pinned too (strchr variant measured
        # slower and rejected 2026-12-24, strstr stays).
        body = (
            "fn main() {\n"
            "    var m: Map<str, i64> = [:]\n"
            "    m[\"\"] = 1\n"
            "    m[\"a\"] = 2\n"
            "    m[repeat(\"a\", 15)] = 3\n"
            "    m[repeat(\"a\", 16)] = 4\n"
            "    m[repeat(\"a\", 17)] = 5\n"
            "    m[repeat(\"a\", 2000) + \"x\"] = 6\n"
            "    m[repeat(\"a\", 2000) + \"y\"] = 7\n"
            "    m[\"h\\u00e9llo\"] = 8\n"
            "    println(m.getOr(\"\", -1))\n"
            "    println(m.getOr(\"a\", -1))\n"
            "    println(m.getOr(repeat(\"a\", 15), -1))\n"
            "    println(m.getOr(repeat(\"a\", 16), -1))\n"
            "    println(m.getOr(repeat(\"a\", 17), -1))\n"
            "    println(m.getOr(repeat(\"a\", 2000)"
            " + \"x\", -1))\n"
            "    println(m.getOr(repeat(\"a\", 2000)"
            " + \"y\", -1))\n"
            "    println(m.getOr(repeat(\"a\", 2000)"
            " + \"z\", -1))\n"
            "    println(m.getOr(repeat(\"a\", 1999)"
            " + \"x\", -1))\n"
            "    println(m.getOr(\"h\\u00e9llo\", -1))\n"
            "    println(m.getOr(\"h\\u00e8llo\", -1))\n"
            "    println(m.len())\n"
            "    println(contains(\"abc\", \"\"))\n"
            "    println(indexOf(\"abc\", \"\"))\n"
            "    println(contains(\"abc\", \"b\"))\n"
            "    println(indexOf(\"abc\", \"z\"))\n"
            "    println(allocLive())\n"
            "}\n")
        want = ("1\n2\n3\n4\n5\n6\n7\n-1\n-1\n8\n-1\n"
                "8\ntrue\n0\ntrue\n-1\n")
        for mode in ("#strict", "#nonstrict"):
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "prog.kat")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(mode + "\n" + body)
                exe = os.path.join(td, "prog")
                r = subprocess.run(
                    KATC + ["build", path, "--target", "llvm",
                            "-o", exe],
                    capture_output=True, text=True,
                    timeout=120, cwd=td)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                env = dict(os.environ)
                if mode == "#nonstrict":
                    env["KAT_GC_STRESS"] = "1"
                r = subprocess.run(
                    [exe], capture_output=True, text=True,
                    timeout=120, cwd=td, env=env,
                    stdin=subprocess.DEVNULL)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                self.assertTrue(
                    r.stdout.startswith(want), r.stdout)


    def test_vec_reverse_rotate_word_and_memmove_paths(self):
        # reverse: 8/16-byte load/store swap loops (16-byte
        # Pair was three runtime-size memcpy per pair);
        # rotate: small-side (<=64 KiB) memmove with stack
        # or heap tmp, large-k triple reversal unchanged.
        # Covers heap-tmp rotate (2000 i64), str rotate,
        # Pair/Triple reverse+rotate, empty/singleton.
        body = (
            "struct Pair { a: i64, b: str }\n"
            "struct Triple { a: i64, b: i64, c: i64 }\n"
            "fn main() {\n"
            "    var v: Vec<i64> = []\n"
            "    for i in 0..5000 { v.push(i) }\n"
            "    v.rotateLeft(2000)\n"
            "    println(v[0])\n"
            "    println(v[2999])\n"
            "    println(v[3000])\n"
            "    println(v[4999])\n"
            "    v.rotateRight(2000)\n"
            "    println(v[0])\n"
            "    println(v[4999])\n"
            "    v.rotateLeft(4999)\n"
            "    println(v[0])\n"
            "    v.rotateRight(4999)\n"
            "    println(v[0])\n"
            "    var s: Vec<str> = []\n"
            "    for i in 0..3000 { s.push(\"s{i}\") }\n"
            "    s.rotateLeft(1500)\n"
            "    println(s[0])\n"
            "    println(s[1499])\n"
            "    println(s[1500])\n"
            "    println(s[2999])\n"
            "    var p: Vec<Pair> = []\n"
            "    for i in 0..100 { p.push(Pair { a: i, b: \"p{i}\" }) }\n"
            "    p.reverse()\n"
            "    println(p[0].a)\n"
            "    println(p[0].b)\n"
            "    println(p[99].a)\n"
            "    p.rotateLeft(1)\n"
            "    println(p[0].a)\n"
            "    println(p[99].a)\n"
            "    println(p[99].b)\n"
            "    var t: Vec<Triple> = []\n"
            "    for i in 0..100 { t.push(Triple { a: i, b: i + 1, c: i + 2 }) }\n"
            "    t.reverse()\n"
            "    t.rotateRight(30)\n"
            "    println(t[0].a)\n"
            "    println(t[99].a)\n"
            "    var e: Vec<i64> = []\n"
            "    e.reverse()\n"
            "    e.rotateLeft(5)\n"
            "    println(e.len())\n"
            "    var one: Vec<i64> = [7]\n"
            "    one.rotateLeft(3)\n"
            "    println(one[0])\n"
            "    println(allocLive())\n"
            "}\n"
            )
        want = ("2000\n4999\n0\n1999\n0\n4999\n4999\n0\n"
                "s1500\ns2999\ns0\ns1499\n99\np99\n0\n"
                "98\n99\np99\n29\n30\n0\n7\n")
        for mode in ("#strict", "#nonstrict"):
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "prog.kat")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(mode + "\n" + body)
                exe = os.path.join(td, "prog")
                r = subprocess.run(
                    KATC + ["build", path, "--target", "llvm",
                            "-o", exe],
                    capture_output=True, text=True,
                    timeout=120, cwd=td)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                env = dict(os.environ)
                if mode == "#nonstrict":
                    env["KAT_GC_STRESS"] = "1"
                r = subprocess.run(
                    [exe], capture_output=True, text=True,
                    timeout=120, cwd=td, env=env,
                    stdin=subprocess.DEVNULL)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                self.assertTrue(
                    r.stdout.startswith(want), r.stdout)



    def test_shuffle_random_single_draw_bounded(self):
        # shuffle/randomI64: span <= 2^31 takes one rand()
        # multiply-high draw, larger spans 2 draws + mulhu.
        # Range/permutation/distribution must stay exact:
        # swapped bounds, negative and full i64 ranges,
        # shuffle is a permutation for i64/Pair/str/bool.
        body = (
            "struct Pair { a: i64, b: str }\n"
            "fn main() {\n"
            "    println(randomI64(5, 5))\n"
            "    println(randomI64(-7, -7))\n"
            "    var ok = true\n"
            "    for i in 0..100000 {\n"
            "        val r = randomI64(10, 1)\n"
            "        if r < 1 || r > 10 { ok = false }\n"
            "        val n = randomI64(-50, -10)\n"
            "        if n < -50 || n > -10 { ok = false }\n"
            "        val big = randomI64(0,"
            " 9223372036854775807)\n"
            "        if big < 0 { ok = false }\n"
            "        val neg = randomI64("
            "-9223372036854775808, -1)\n"
            "        if neg >= 0 { ok = false }\n"
            "        val full = randomI64("
            "-9223372036854775808,"
            " 9223372036854775807)\n"
            "        if full == 12345 && i == -1"
            " { ok = false }\n"
            "    }\n"
            "    println(ok)\n"
            "    var counts: Vec<i64> ="
            " [0, 0, 0, 0, 0, 0]\n"
            "    for i in 0..600000 {\n"
            "        counts[randomI64(0, 5)] += 1\n"
            "    }\n"
            "    var dist = true\n"
            "    for c in counts {\n"
            "        if c < 80000 || c > 120000"
            " { dist = false }\n"
            "    }\n"
            "    println(dist)\n"
            "    println(counts.sum())\n"
            "    var e: Vec<i64> = []\n"
            "    e.shuffle()\n"
            "    println(e.len())\n"
            "    var one: Vec<i64> = [42]\n"
            "    one.shuffle()\n"
            "    println(one[0])\n"
            "    var v: Vec<i64> = []\n"
            "    for i in 0..1000 { v.push(i) }\n"
            "    v.shuffle()\n"
            "    v.sort()\n"
            "    println(v[0])\n"
            "    println(v[999])\n"
            "    println(v.sum())\n"
            "    var ps: Vec<Pair> = []\n"
            "    for i in 0..100 {\n"
            "        ps.push(Pair { a: i,"
            " b: \"x\" + strOf(i) })\n"
            "    }\n"
            "    ps.shuffle()\n"
            "    var total = 0\n"
            "    for p in ps { total += p.a + p.b.len() }\n"
            "    println(total)\n"
            "    var ss: Vec<str> ="
            " [\"a\", \"bb\", \"ccc\", \"dddd\"]\n"
            "    ss.shuffle()\n"
            "    ss.sort()\n"
            "    println(ss)\n"
            "    var bs: Vec<bool> ="
            " [true, false, true, false, true]\n"
            "    bs.shuffle()\n"
            "    println(bs.count(true))\n"
            "    println(allocLive())\n"
            "}\n")
        want = ("5\n-7\ntrue\ntrue\n600000\n0\n42\n0\n"
                "999\n499500\n5240\n"
                "[\"a\", \"bb\", \"ccc\", \"dddd\"]\n3\n")
        for mode in ("#strict", "#nonstrict"):
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "prog.kat")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(mode + "\n" + body)
                exe = os.path.join(td, "prog")
                r = subprocess.run(
                    KATC + ["build", path, "--target", "llvm",
                            "-o", exe],
                    capture_output=True, text=True,
                    timeout=120, cwd=td)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                env = dict(os.environ)
                if mode == "#nonstrict":
                    env["KAT_GC_STRESS"] = "1"
                r = subprocess.run(
                    [exe], capture_output=True, text=True,
                    timeout=120, cwd=td, env=env,
                    stdin=subprocess.DEVNULL)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                self.assertTrue(
                    r.stdout.startswith(want), r.stdout)


if __name__ == "__main__":
    unittest.main()
