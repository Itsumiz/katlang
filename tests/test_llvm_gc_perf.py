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


if __name__ == "__main__":
    unittest.main()
