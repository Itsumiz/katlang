/* Conservative mark-sweep GC for the LLVM backend (slice 19,
 * thread-safe stop-the-world collection in slice 23, hash
 * registry in slice 24).
 *
 * Every heap allocation the LLVM runtime/codegen makes goes
 * through kat_gc_malloc (16-byte header: size/mark; the
 * optional destructor lives in a side table, perf below),
 * so gcCollect/gcLive/gcCollections/gcPauseMaxMs/gcPauseAvgMs
 * (#nonstrict) and allocLive (both modes) report real tracked
 * allocations -- never stub zeros.
 *
 * Roots are conservative, NOT precise statepoints (those stay on
 * the roadmap): every registered thread's stack words plus its
 * general-purpose registers, then the contents of every marked
 * heap object, word by word. Interior pointers (and
 * one-past-the-end) keep their object alive. A stale stack word
 * or an integer that happens to look like a heap address
 * retains garbage until the next cycle; nothing reachable is
 * freed. Kat has no user globals and the runtime globals hold
 * no Kat heap pointers (argv/dlopen handles are untracked), so
 * no global root set is needed.
 *
 * Threads (slice 23): collection is stop-the-world. Every
 * spawned thread registers a slot before it runs user code
 * (the parent creates the slot PENDING before pthread_create,
 * the child fills in tid/stack bounds and flips it RUNNING;
 * the main thread registers in kat_gc_init). The collector
 * takes the collect/gc/registry locks -- so no thread it is
 * about to stop can be holding one of them -- then sends
 * SIGUSR1 (reserved by this backend in #nonstrict; sigIgnore
 * of it is a no-op) to every other registered thread. The
 * handler copies the interrupted register set out of the
 * ucontext, records the stack pointer, acks, and parks on a
 * semaphore; the collector scans each parked stack (from
 * SP-128, covering the x86_64 red zone, to the stack top)
 * plus the saved registers, sweeps, and releases everyone.
 * SA_RESTART means a thread stopped inside read/recv/sleep
 * resumes its syscall afterwards instead of seeing EINTR.
 * A thread that itself wants to collect while a cycle is
 * running self-parks instead: it snapshots its registers
 * with setjmp, marks its slot PARKED_SELF, and waits on a
 * condvar, so the collector scans it without a signal.
 * Threads still PENDING (created, not yet registered) make
 * the collector release its locks and wait for registration
 * rather than scan past a thread whose env pointer only it
 * holds. A thread exiting during a cycle waits for the cycle
 * to end before unlinking its slot, so the collector never
 * signals a dead tid; a tid that died without the exit path
 * (pthread_exit) answers ESRCH and is unlinked unscanned --
 * its stack is gone, so its roots are garbage by definition.
 * fork() gets pthread_atfork handlers: prepare waits out any
 * running cycle, the child keeps only the forking thread's
 * slot and reinitializes the locks, so gcCollect in the child
 * cannot hang on a dead thread's mutex.
 * Threads created outside Kat spawn (FFI) are not registered
 * and not scanned -- the same documented limit as any
 * conservative collector without their cooperation; a
 * gcCollect from such a thread still stops every registered
 * thread and scans its own stack.
 * On architectures without a ucontext register layout below
 * (not x86_64/aarch64 Linux) collection keeps the slice-19
 * behaviour: it defers while a spawned thread is alive.
 *
 * #strict: no collection ever (ownership mode; slice 20 drop
 * glue frees owned locals/params at scope exit through
 * kat_llvm_drop_ptr below, so allocLive returns to baseline
 * like C for bound values -- unbound temporaries still leak,
 * documented in llvm_backend.py). Slice 25: the header's
 * mark word doubles as the #strict refcount (retain on copy
 * of a plain fn value, drop decrements -- the C registry's
 * refs) and an optional destructor (closure envs: drop
 * owned captures when the last copy dies) is registered per
 * allocation. Both are inert in #nonstrict, where mark is
 * the collector's and the sweep frees env and captures as
 * separate tracked objects.
 *
 * Perf (2026-12-24): the header is 16 bytes (size/mark), not
 * 32. The old magic word was write-only -- nothing ever read
 * it (lookup is pointer-compare in the registry) -- and the
 * destructor word was non-NULL only for closure envs and
 * channel handles, yet every ~12-byte string in the alloc
 * bench paid a 48-byte bucket (32 header + payload). The
 * destructor now lives in a side hash table keyed by
 * payload pointer (kat_gc_drops below): empty in programs
 * without envs/chans, so the hot alloc/drop paths pay one
 * predictable count check, and env/chan programs pay a hash
 * probe on set_drop/release instead of 16 bytes on every
 * object. Entries are taken on release/free_buf, removed
 * (not run) by the sweep, and moved by a moving realloc, so
 * a recycled address can never inherit a stale destructor.
 * Payload alignment is unchanged (malloc 16-aligned + 16).
 *
 * Registry (slice 24): tracked headers live in an
 * open-addressing hash table keyed by header address (the
 * C backend's kat_alloc registry shape), not a linked list.
 * Insert/lookup/remove are O(1) amortized, so a #strict drop
 * no longer costs O(live) -- dropping 60k live strings was
 * quadratic (~5s vs C's ~25ms) before this slice. The sweep
 * iterates table slots (O(cap), cap ~1.43x peak live; the
 * table never shrinks, like C's). Lookup compares pointers
 * only and never dereferences the candidate, so drop/free of
 * a literal, an FFI pointer, a bogus bufFree handle or an
 * already-dropped pointer is a no-op -- first drop wins.
 * Explicit kat_gc_free/kat_gc_realloc really free in #strict;
 * in #nonstrict free is a no-op and realloc leaves the old
 * buffer for the collector, because an alias header may still
 * point at it (the C GC behaves the same way).
 *
 * Automatic collection (#nonstrict): before an allocation when
 * allocations/bytes since the last cycle cross an adaptive
 * threshold (max(512 objects, 2x live) / max(256 KiB, 2x live
 * bytes), capped). KAT_GC_STRESS=1 collects before every
 * allocation (torture mode, like the C runtime) and
 * KAT_GC_THRESHOLD=<objects> pins the object threshold.
 * Heap trimming (perf 2026-12-24): a cycle that frees >=4 MiB
 * while live bytes are under a quarter of that returns memory
 * to the OS -- collector scratch freed, registry shrunk toward
 * the live set, freelist drained to 256 KiB, malloc_trim --
 * instead of pinning RSS at the burst peak forever. Small or
 * steady-state cycles never trim, so churn benches pay nothing.
 *
 * This file is compiled to a cached bitcode object by the
 * user's clang at link time (llvm_backend.runtime_objects);
 * _RUNTIME only declares its symbols. No pre-generated IR
 * is embedded anymore -- the old embedding used Clang-23
 * f0x hex floats (clang <= 22 rejects them) and baked the
 * dev machine's glibc layouts into every binary.
 * regen_llvm_gc.py --check guards against re-embedding.
 * kat_gc_init/collect/collect_impl/realloc/thread_register
 * keep __attribute__((noinline)): inlining the collector
 * (or kat_fn_main into @main, which codegen marks
 * noinline) would put roots above the scanned stack range.
 * kat_gc_malloc/free/drop_ptr/retain_ptr/set_drop are
 * deliberately inlinable so the -flto link folds the
 * freelist fast path into callers; root safety does not
 * need them out of line -- any live root must be spilled
 * to a callee-saved register or stack slot across the
 * collect call inside an inlined malloc, exactly as
 * across a malloc call; the scan covers both.
 *
 * Sanitizer note: a conservative stack scan cannot see roots
 * ASan moves to its fake stack, so ASan builds of programs
 * using this collector can report false use-after-free (the
 * same limitation Boehm GC has); clang's ASan runtime is also
 * absent on the dev VM. Verify with KAT_GC_STRESS=1 instead.
 */
#define _GNU_SOURCE
#include <stdint.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>
#include <setjmp.h>
#include <time.h>
#include <pthread.h>
#include <signal.h>
#include <semaphore.h>
#include <sched.h>
#include <errno.h>
#if defined(__x86_64__) || defined(__aarch64__)
#include <ucontext.h>
#define KAT_GC_STW 1
#else
#define KAT_GC_STW 0
#endif

#define KAT_GC_HDR 16
#define KAT_GC_SIGNAL SIGUSR1

typedef struct KatGcHdr {
    int64_t size; /* dead chunks: freelist next pointer */
    int64_t mark; /* GC epoch mark; #strict refcount (25) */
} KatGcHdr;

/* Thread registry slot. One per Kat thread (main + spawned),
 * created PENDING by the parent before pthread_create so the
 * collector can never miss a thread that holds the only
 * pointer to its spawn env. */
enum {
    KAT_GC_PENDING = 0,   /* created, child not registered yet */
    KAT_GC_RUNNING = 1,
    KAT_GC_PARKED_SELF = 2, /* contender snapshot, condvar wait */
    KAT_GC_EXITING = 3,   /* body done, waiting out a cycle */
    KAT_GC_COLLECTOR = 4
};
typedef struct KatGcThread {
    struct KatGcThread *next;
    pthread_t tid;
    _Atomic int state; /* read by the STW signal handler */
    int parked; /* atomic: handler is parked on release sem */
    void *stack_top;
    void *park_sp; /* interrupted SP (handler) / snapshot SP */
    unsigned char regs[1024]; /* ucontext GPRs, handler-copied */
    jmp_buf jb;               /* self-park register snapshot */
    sem_t ack;
    sem_t release;
} KatGcThread;

static KatGcHdr **kat_gc_slots; /* hash registry, slice 24 */
static int64_t kat_gc_cap;
static int64_t kat_gc_tombs;
static int64_t kat_gc_live_n;
static int64_t kat_gc_live_bytes;
static int64_t kat_gc_since_n;
static int64_t kat_gc_since_bytes;
static int64_t kat_gc_thresh_n = 512;
static int64_t kat_gc_thresh_bytes = 256 * 1024;
static int64_t kat_gc_thresh_fixed; /* KAT_GC_THRESHOLD */
static int64_t kat_gc_collections_n;
/* Perf (2026-12-23): epoch marking. The mark word holds the
 * cycle number that last reached the object instead of a
 * boolean, so a cycle never writes mark=0 into every live
 * header before scanning nor clears survivors in the sweep
 * -- two scattered header writes per object per cycle gone.
 * Fresh allocations get mark=0, which no cycle uses (the
 * epoch pre-increments from 0), and int64 cannot wrap in
 * practice. #strict never collects, so its refcount use of
 * the same word is untouched. Only the collector (under
 * collect_mu) reads/writes the epoch. */
static int64_t kat_gc_epoch;
static double kat_gc_pause_max;
static double kat_gc_pause_total;
int64_t kat_gc_strict;  /* external: _RUNTIME loads it */
static int64_t kat_gc_stress;
/* _Atomic: read by the STW signal handler, written by the
 * collector; a plain int64 was a data race (Gemini review
 * 2026-12-24). Lock-free on every supported target. */
static _Atomic int64_t kat_gc_collecting;
static void *kat_gc_stack_top;
static KatGcThread *kat_gc_threads_list;
static KatGcThread kat_gc_main_thread;
static pthread_key_t kat_gc_tls_key;
static int kat_gc_tls_ready;
static pthread_mutex_t kat_gc_mu = PTHREAD_MUTEX_INITIALIZER;
static pthread_mutex_t kat_gc_reg_mu = PTHREAD_MUTEX_INITIALIZER;
static pthread_mutex_t kat_gc_collect_mu =
    PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t kat_gc_reg_cond = PTHREAD_COND_INITIALIZER;

/* Perf (2026-12-23): single-thread lock fast path. Every
 * tracked allocation/drop paid a pthread_mutex lock/unlock
 * pair (~8-11 ns measured) even in programs that never
 * spawn -- 400k pairs in the strict alloc bench, roughly a
 * third of its runtime. kat_gc_multi flips to 1 in
 * kat_gc_thread_enter, which the parent calls before
 * pthread_create, and never flips back (except in a fork
 * child, where only the forking thread survives). While it
 * is 0 the calling thread is the only Kat thread, so the
 * registry needs no lock; the flag cannot flip mid-critical-
 * section because the only thread that could flip it is the
 * one inside the section. Once 1, every hot path takes the
 * real mutex exactly as before. Collector/atfork keep taking
 * the mutex directly (cold paths). Threads created outside
 * Kat spawn were already unregistered/unscanned (SPEC). */
static int kat_gc_multi;
static void kat_gc_lock(void) {
    if (__atomic_load_n(&kat_gc_multi, __ATOMIC_RELAXED))
        pthread_mutex_lock(&kat_gc_mu);
}
static void kat_gc_unlock(void) {
    if (__atomic_load_n(&kat_gc_multi, __ATOMIC_RELAXED))
        pthread_mutex_unlock(&kat_gc_mu);
}

static KatGcThread *kat_gc_my_slot(void) {
    if (!kat_gc_tls_ready) return NULL;
    return (KatGcThread *)pthread_getspecific(kat_gc_tls_key);
}
/* Handler-side slot cache. pthread_getspecific is not on the
 * POSIX async-signal-safe list, so the STW handler must not
 * call it (Gemini review 2026-12-24). An initial-exec TLS
 * pointer is a plain offset load from the thread pointer --
 * no call, no lock, no lazy allocation -- and Kat binaries
 * are executables, where initial-exec is always available.
 * Kept in sync with the pthread key at every setspecific. */
static __thread KatGcThread *kat_gc_tls_slot
    __attribute__((tls_model("initial-exec")));

/* Hash registry (slice 24). All helpers assume kat_gc_mu is
 * held (the collector holds it for the whole cycle, so the
 * sweep's slot iteration cannot race an insert/remove/grow).
 * Tombstone is (KatGcHdr *)1. */
#define KAT_GC_TOMB ((KatGcHdr *)(uintptr_t)1)
/* Perf (2026-12-23): fibonacci hashing, high bits. The old
 * mix (xor-shift, multiply, xor-shift) fed the table mask
 * the product's LOW bits, which barely move for the
 * sequential chunk addresses the freelist hands out --
 * probe chains clustered, worst in the collector's exact-
 * base lookups over a large live set. One multiply and the
 * top 32 bits spread sequential addresses evenly and drop
 * two xor-shifts from every insert/lookup/remove. */
static size_t kat_gc_hash(const KatGcHdr *h) {
    uintptr_t x = (uintptr_t)h >> 4;
    x *= 0x9E3779B97F4A7C15ULL;
    return (size_t)(x >> 32);
}
/* Rehash into a fresh table of nc slots (nc a power of
 * two >= live count). Returns 0 on OOM, keeping the old
 * table usable. Shared by growth and heap-trim shrink. */
static int kat_gc_rehash_to(int64_t nc) {
    KatGcHdr **ns =
        (KatGcHdr **)calloc((size_t)nc, sizeof(KatGcHdr *));
    if (!ns) return 0;
    for (int64_t i = 0; i < kat_gc_cap; i++) {
        KatGcHdr *h = kat_gc_slots[i];
        if (!h || h == KAT_GC_TOMB) continue;
        size_t j = kat_gc_hash(h) & (size_t)(nc - 1);
        while (ns[j]) j = (j + 1) & (size_t)(nc - 1);
        ns[j] = h;
    }
    free(kat_gc_slots);
    kat_gc_slots = ns;
    kat_gc_cap = nc;
    kat_gc_tombs = 0;
    return 1;
}
/* Grow: double, or same size when the live set is small
 * and only tombstones force it. */
static int kat_gc_rehash(void) {
    int64_t nc = kat_gc_cap ? kat_gc_cap * 2 : 1024;
    if (kat_gc_cap && kat_gc_live_n * 10 <= kat_gc_cap * 3)
        nc = kat_gc_cap;
    return kat_gc_rehash_to(nc);
}
/* Insert h. Returns 0 only when the table is completely
 * full and rehashing ran out of memory -- the caller then
 * fails the allocation instead of losing track of it. */
static int kat_gc_insert(KatGcHdr *h) {
    if ((kat_gc_live_n + kat_gc_tombs + 1) * 10 >
        kat_gc_cap * 7)
        kat_gc_rehash();
    if (!kat_gc_cap) return 0;
    size_t mask = (size_t)(kat_gc_cap - 1);
    size_t j = kat_gc_hash(h) & mask;
    /* Perf (2026-12-23): take the first tombstone on the
     * probe chain immediately instead of probing on to an
     * empty slot. The long probe only existed to rule out
     * h already being registered, but insert is only ever
     * called from kat_gc_malloc on a fresh or freelist
     * chunk, and freelist chunks were unregistered before
     * recycling -- a live chunk cannot be handed out again,
     * so q == h is impossible. Lookup correctness holds:
     * the tombstone lies on h's own probe chain, so a later
     * lookup for h reaches it before any empty slot, and
     * chains for other keys that passed through the
     * tombstone still pass through (now occupied). After a
     * sweep the table is ~half tombstones, so this cuts
     * the common insert probe from a tombstone-cluster walk
     * to the first dead slot. */
    for (int64_t k = 0; k < kat_gc_cap; k++) {
        KatGcHdr *q = kat_gc_slots[j];
        if (!q || q == KAT_GC_TOMB) {
            if (q == KAT_GC_TOMB) kat_gc_tombs--;
            kat_gc_slots[j] = h;
            return 1;
        }
        j = (j + 1) & mask;
    }
    return 0;
}
/* Find the tracked header for payload p, or NULL. Pointer
 * comparison only: p is never dereferenced, so literals,
 * FFI pointers and bogus handles are safe to ask about.
 * Perf (2026-12-24): the slot-index form exists so the
 * drop paths (release, bufFree, strict large realloc)
 * unregister through the slot the lookup already found
 * instead of rehashing and re-walking the same probe
 * chain in a separate remove -- that was two hash+probe
 * walks per freed object on the #strict hot path (alloc
 * churn pays insert + lookup + remove for every string).
 * Same tombstone and accounting as the old remove. */
static KatGcHdr *kat_gc_lookup_slot(const void *p,
                                    size_t *slot_out) {
    if (!p || !kat_gc_cap) return NULL;
    KatGcHdr *want =
        (KatGcHdr *)((const char *)p - KAT_GC_HDR);
    size_t mask = (size_t)(kat_gc_cap - 1);
    size_t j = kat_gc_hash(want) & mask;
    for (int64_t k = 0; k < kat_gc_cap; k++) {
        KatGcHdr *q = kat_gc_slots[j];
        if (!q) return NULL;
        if (q == want) {
            *slot_out = j;
            return q;
        }
        j = (j + 1) & mask;
    }
    return NULL;
}
static KatGcHdr *kat_gc_lookup(const void *p) {
    size_t slot;
    return kat_gc_lookup_slot(p, &slot);
}
/* Unregister the header at a slot found by
 * kat_gc_lookup_slot and account it out. Caller holds
 * kat_gc_mu (or the single-thread fast path), so the
 * slot cannot have moved between lookup and remove. */
static void kat_gc_remove_at(size_t slot, KatGcHdr *h) {
    kat_gc_slots[slot] = KAT_GC_TOMB;
    kat_gc_tombs++;
    kat_gc_live_n--;
    kat_gc_live_bytes -= h->size;
}

/* Destructor side table (perf 2026-12-24, see header
 * comment). Open addressing keyed by payload pointer;
 * tombstone is (void *)1. All helpers assume kat_gc_mu is
 * held (or the single-thread fast path). The collector
 * never scans this table, so keys do not retain objects.
 * OOM while growing drops the registration: the object's
 * captures/handle then leak instead of destructing -- a
 * leak under OOM, never a dangling or double drop. */
typedef struct KatGcDrop {
    void *p;
    void (*fn)(void *);
} KatGcDrop;
#define KAT_GC_DROP_TOMB ((void *)(uintptr_t)1)
static KatGcDrop *kat_gc_drops;
static int64_t kat_gc_drops_cap;
static int64_t kat_gc_drops_n;
static int64_t kat_gc_drops_tombs;
static size_t kat_gc_drop_hash(const void *p) {
    uintptr_t x = (uintptr_t)p >> 4;
    x *= 0x9E3779B97F4A7C15ULL;
    return (size_t)(x >> 32);
}
static int kat_gc_drop_grow(void) {
    int64_t nc = kat_gc_drops_cap ? kat_gc_drops_cap * 2
                                  : 64;
    if (kat_gc_drops_cap &&
        kat_gc_drops_n * 10 <= kat_gc_drops_cap * 3)
        nc = kat_gc_drops_cap;
    KatGcDrop *ns =
        (KatGcDrop *)calloc((size_t)nc, sizeof(KatGcDrop));
    if (!ns) return 0;
    for (int64_t i = 0; i < kat_gc_drops_cap; i++) {
        void *p = kat_gc_drops[i].p;
        if (!p || p == KAT_GC_DROP_TOMB) continue;
        size_t j = kat_gc_drop_hash(p) & (size_t)(nc - 1);
        while (ns[j].p) j = (j + 1) & (size_t)(nc - 1);
        ns[j] = kat_gc_drops[i];
    }
    free(kat_gc_drops);
    kat_gc_drops = ns;
    kat_gc_drops_cap = nc;
    kat_gc_drops_tombs = 0;
    return 1;
}
static void kat_gc_drop_put(void *p, void (*fn)(void *)) {
    if ((kat_gc_drops_n + kat_gc_drops_tombs + 1) * 10 >
        kat_gc_drops_cap * 7)
        kat_gc_drop_grow();
    if (!kat_gc_drops_cap) return; /* OOM: leak, see above */
    size_t mask = (size_t)(kat_gc_drops_cap - 1);
    size_t j = kat_gc_drop_hash(p) & mask;
    /* Probe the WHOLE chain before reusing a tombstone: p may
     * already be registered past it (set_drop twice, or the
     * realloc move path), and inserting a second entry at the
     * tombstone would let kat_gc_drop_take hand the destructor
     * out twice (double drop). Gemini review 2026-12-24,
     * reproduced in a harness before this fix. */
    int64_t tomb = -1;
    for (int64_t k = 0; k < kat_gc_drops_cap; k++) {
        void *q = kat_gc_drops[j].p;
        if (q == p) { kat_gc_drops[j].fn = fn; return; }
        if (!q) {
            size_t at = tomb >= 0 ? (size_t)tomb : j;
            if (tomb >= 0) kat_gc_drops_tombs--;
            kat_gc_drops_n++;
            kat_gc_drops[at].p = p;
            kat_gc_drops[at].fn = fn;
            return;
        }
        if (q == KAT_GC_DROP_TOMB && tomb < 0)
            tomb = (int64_t)j;
        j = (j + 1) & mask;
    }
    if (tomb >= 0) { /* full table, only tombstones free */
        kat_gc_drops_tombs--;
        kat_gc_drops_n++;
        kat_gc_drops[tomb].p = p;
        kat_gc_drops[tomb].fn = fn;
    }
}
/* Remove and return p's destructor, or NULL. */
static void (*kat_gc_drop_take(void *p))(void *) {
    if (!kat_gc_drops_n) return NULL;
    size_t mask = (size_t)(kat_gc_drops_cap - 1);
    size_t j = kat_gc_drop_hash(p) & mask;
    for (int64_t k = 0; k < kat_gc_drops_cap; k++) {
        void *q = kat_gc_drops[j].p;
        if (!q) return NULL;
        if (q == p) {
            void (*fn)(void *) = kat_gc_drops[j].fn;
            kat_gc_drops[j].p = KAT_GC_DROP_TOMB;
            kat_gc_drops[j].fn = NULL;
            kat_gc_drops_n--;
            kat_gc_drops_tombs++;
            return fn;
        }
        j = (j + 1) & mask;
    }
    return NULL;
}

/* Perf (2026-12-23): capped size-class freelist for small
 * tracked chunks. The alloc bench showed GC mode at
 * 21.6 ms vs strict 9.6, and pinning the collection
 * threshold huge made it worse (30.3) -- collections help
 * because they return chunks for reuse; the cost is
 * glibc malloc/free bin work per object (tcache holds
 * only 7 chunks per bin, a 1024-object sweep overflows
 * it into fastbin/arena paths) plus the registry insert.
 * Dead small chunks (strict drop, bufFree, GC sweep) now
 * recycle through per-16-byte-bucket lists, and
 * kat_gc_malloc pops before it calls malloc. Chunks are
 * allocated at full bucket capacity so any same-bucket
 * reuse fits. The byte cap bounds retained RSS (past it,
 * chunks really free, returning memory to the OS via
 * glibc as before); large chunks bypass entirely.
 * Semantics unchanged: a chunk enters the list only after
 * unregistering (and, in #strict, after its destructor
 * ran), so lookup/is_live/collect see exactly the same
 * live set; reuse rewrites the whole header. All list
 * access is under kat_gc_mu (the sweep already holds it;
 * the single-thread fast path makes it free when no
 * spawn has happened). */
#define KAT_GC_FL_MAX_TOTAL 1024
#define KAT_GC_FL_BUCKETS (KAT_GC_FL_MAX_TOTAL / 16)
#define KAT_GC_FL_CAP_BYTES (1024 * 1024)
static KatGcHdr *kat_gc_fl[KAT_GC_FL_BUCKETS];
static int64_t kat_gc_fl_bytes;
static int kat_gc_fl_bucket(int64_t n) {
    int64_t total = KAT_GC_HDR + (n > 0 ? n : 1);
    if (total > KAT_GC_FL_MAX_TOTAL) return -1;
    return (int)((total - 1) / 16);
}
static int64_t kat_gc_fl_chunk(int b) {
    return (int64_t)(b + 1) * 16;
}
/* Perf (2026-12-24): slab/bump young allocation for small
 * chunks. The freelist only recycles DEAD chunks, so a
 * live-set build (200k strings into a Vec) paid glibc
 * malloc per object -- measured 9.0 ms/200k malloc+touch
 * vs 4.5 bump+touch in a C micro (page faults common to
 * both), ~13% of the live Vec<str> bench. When the
 * freelist misses, kat_gc_malloc now carves the bucket
 * chunk from a 64 KiB slab by bumping an offset instead
 * of calling malloc. Total slab bytes are budget-capped
 * (8 MiB); past the budget, or if a slab/descriptor
 * allocation fails, allocation falls back to the old
 * malloc path.
 *
 * A slab chunk is registered, marked, swept and dropped
 * exactly like a malloc chunk -- conservative roots,
 * interior pointers and registry semantics are untouched;
 * only where its bytes come from differs. The hot paths
 * do no slab work at all (per-chunk live/freelist counts
 * measured +3-8% on the churn benches, and pure bump
 * churn +6-10% from touching a cold fresh chunk instead
 * of reusing a cache-hot freelist chunk): death pushes
 * the chunk on the freelist under the same byte cap as a
 * malloc chunk, and a freelist pop is unchanged. Slab
 * membership is only tested on cold paths where a chunk
 * would otherwise be free()d -- a slab chunk is never
 * free()d interior, it is abandoned to its slab.
 *
 * A slab recycles whole (bump reset) only after an audit
 * proves no live registry entry and no freelist chunk
 * points into it, so no chunk is ever handed out twice.
 * Audits are cold: they run when the slab budget is spent
 * and a carve needs a slab, or from heap trimming, never
 * per allocation. If an audit finds nothing recyclable,
 * kat_gc_slab_no_recycle suppresses re-audits until a
 * collection frees something or a chunk is abandoned
 * past the freelist cap (either can empty a slab). Heap
 * trimming audits and returns dead slabs past a 256 KiB
 * retained floor, so a burst does not pin its slabs.
 * All slab state is under kat_gc_mu (or the single-thread
 * fast path), like the freelist. A fork child inherits
 * descriptors and slabs as-is; chunks held by dead
 * threads keep their slab marked in audits, so it simply
 * never recycles and the budget fallback covers
 * allocation -- a leak bound, never corruption. */
#define KAT_GC_SLAB_SIZE (64 * 1024)
#define KAT_GC_SLAB_BUDGET (8 * 1024 * 1024)
typedef struct KatGcSlab {
    char *base;
    int64_t bump;
    int64_t dead; /* audit-proved: no live/fl chunk inside */
} KatGcSlab;
static KatGcSlab *kat_gc_slabs;
static int64_t kat_gc_slabs_n;
static int64_t kat_gc_slabs_cap;
static int64_t kat_gc_slab_bytes;
static int64_t kat_gc_slab_cur = -1;
static int64_t kat_gc_slab_no_recycle;
/* Slab index containing h, or -1. Cold paths only.
 * Caller holds kat_gc_mu. */
static int64_t kat_gc_slab_find(const KatGcHdr *h) {
    uintptr_t p = (uintptr_t)h;
    for (int64_t i = 0; i < kat_gc_slabs_n; i++) {
        uintptr_t base = (uintptr_t)kat_gc_slabs[i].base;
        if (p - base < KAT_GC_SLAB_SIZE) return i;
    }
    return -1;
}
/* Audit: mark each slab dead iff no live registry entry
 * and no freelist chunk points into it. O(registry cap +
 * freelist) range checks; cold (budget spent / trim).
 * Caller holds kat_gc_mu. */
static void kat_gc_slab_audit(void) {
    for (int64_t i = 0; i < kat_gc_slabs_n; i++)
        kat_gc_slabs[i].dead = 1;
    for (int64_t s = 0; s < kat_gc_cap; s++) {
        KatGcHdr *h = kat_gc_slots[s];
        if (!h || h == KAT_GC_TOMB) continue;
        int64_t i = kat_gc_slab_find(h);
        if (i >= 0) kat_gc_slabs[i].dead = 0;
    }
    for (int b = 0; b < KAT_GC_FL_BUCKETS; b++) {
        for (KatGcHdr *h = kat_gc_fl[b]; h;
             h = (KatGcHdr *)(uintptr_t)h->size) {
            int64_t i = kat_gc_slab_find(h);
            if (i >= 0) kat_gc_slabs[i].dead = 0;
        }
    }
}
/* Carve one chunk of `chunk` bytes (a freelist bucket
 * size, multiple of 16, <= KAT_GC_FL_MAX_TOTAL) from the
 * current slab, an audit-dead slab, or a fresh slab
 * within budget. NULL means fall back to malloc. Caller
 * holds kat_gc_mu; the rare slab/descriptor allocation
 * happens under it (once per 64 KiB carved, and malloc
 * never calls back into the collector). */
static KatGcHdr *kat_gc_slab_carve(int64_t chunk) {
    int64_t idx = kat_gc_slab_cur;
    if (idx < 0 || idx >= kat_gc_slabs_n ||
        kat_gc_slabs[idx].bump + chunk > KAT_GC_SLAB_SIZE) {
        idx = -1;
        for (int pass = 0; pass < 2 && idx < 0; pass++) {
            for (int64_t i = 0; i < kat_gc_slabs_n; i++) {
                if (kat_gc_slabs[i].dead) {
                    kat_gc_slabs[i].dead = 0;
                    kat_gc_slabs[i].bump = 0;
                    idx = i;
                    break;
                }
            }
            if (idx >= 0) break;
            /* No known-dead slab: audit only when the
             * budget cannot simply grow, and only if
             * something may have emptied since the last
             * audit found nothing. */
            if (kat_gc_slab_bytes + KAT_GC_SLAB_SIZE <=
                    KAT_GC_SLAB_BUDGET ||
                kat_gc_slab_no_recycle)
                break;
            kat_gc_slab_audit();
            kat_gc_slab_no_recycle = 1;
        }
        if (idx < 0) {
            if (kat_gc_slab_bytes + KAT_GC_SLAB_SIZE >
                KAT_GC_SLAB_BUDGET)
                return NULL;
            if (kat_gc_slabs_n == kat_gc_slabs_cap) {
                int64_t nc = kat_gc_slabs_cap
                                 ? kat_gc_slabs_cap * 2
                                 : 16;
                KatGcSlab *ns = (KatGcSlab *)realloc(
                    kat_gc_slabs,
                    sizeof(KatGcSlab) * (size_t)nc);
                if (!ns) return NULL;
                kat_gc_slabs = ns;
                kat_gc_slabs_cap = nc;
            }
            char *base = (char *)malloc(KAT_GC_SLAB_SIZE);
            if (!base) return NULL;
            idx = kat_gc_slabs_n++;
            kat_gc_slabs[idx].base = base;
            kat_gc_slabs[idx].bump = 0;
            kat_gc_slabs[idx].dead = 0;
            kat_gc_slab_bytes += KAT_GC_SLAB_SIZE;
        }
        kat_gc_slab_cur = idx;
    }
    KatGcSlab *s = &kat_gc_slabs[idx];
    KatGcHdr *h = (KatGcHdr *)(s->base + s->bump);
    s->bump += chunk;
    return h;
}
/* Perf (2026-12-24): nursery registry-skip for small
 * #nonstrict allocations. Every young object used to pay a
 * freelist pop plus a hash-registry insert (hash, probe,
 * tombstone accounting) and the collector then walked a
 * registry cap sized for the churn peak. Small payloads
 * (<=48 bytes: most strings, envs, small Vec/Map buffers)
 * now bump/pop fixed 64-byte slots in one bounded region
 * (4096 slots, 256 KiB virtual, pages touched only up to
 * the bump high-water) and skip the registry entirely
 * while young. The collector finds a young object by slot
 * arithmetic -- (w - base) >> 6 -- for exact, interior and
 * one-past-the-end words alike, so marking needs no hash
 * lookup and no sorted-array search for nursery pointers.
 * At the sweep, dead young slots recycle through a free
 * stack and survivors promote IN PLACE into the registry
 * (state YOUNG -> OLD; conservative roots forbid moving).
 * Old slots stay in the region until they die, when the
 * registry sweep recycles the slot through
 * kat_gc_fl_push_locked below; a region full of old slots
 * simply falls back to the freelist/registry path, and
 * heap trimming returns an empty region to the OS.
 * #strict never allocates here (drop glue needs registry
 * lookup), so its hot paths pay one predictable NULL
 * check. Accounting is unchanged: live_n/live_bytes count
 * young objects from allocation, so gcLive/allocLive match
 * the C backend exactly. All state is under kat_gc_mu
 * (or the single-thread fast path); a fork child inherits
 * the region as-is, like the slabs. */
#define KAT_GC_NURSERY_SLOT 64
#define KAT_GC_NURSERY_MAX_PAYLOAD \
    (KAT_GC_NURSERY_SLOT - KAT_GC_HDR)
#define KAT_GC_NURSERY_SLOTS 4096
enum {
    KAT_GC_SLOT_FREE = 0,
    KAT_GC_SLOT_YOUNG = 1, /* live, not in the registry */
    KAT_GC_SLOT_OLD = 2    /* live, promoted to registry */
};
static char *kat_gc_nursery;     /* 64-aligned slot base */
static char *kat_gc_nursery_raw; /* malloc'd block */
static unsigned char *kat_gc_nursery_state;
static int32_t *kat_gc_nursery_free;
static int64_t kat_gc_nursery_free_n;
static int64_t kat_gc_nursery_bump; /* high-water slot */
static int64_t kat_gc_nursery_live; /* young + old slots */
/* Set when no slot can be handed out (region full of
 * survivors): kat_gc_malloc checks it inline so a
 * live-set build does not pay a doomed nursery call per
 * allocation once the region fills. Cleared by any slot
 * recycle. */
static int64_t kat_gc_nursery_full;
/* Lazily reserve the region. Caller holds kat_gc_mu.
 * Returns 0 on OOM; allocation falls back to the
 * freelist/registry path. */
static int kat_gc_nursery_ensure(void) {
    if (kat_gc_nursery) return 1;
    char *raw = (char *)malloc(
        (size_t)KAT_GC_NURSERY_SLOTS * KAT_GC_NURSERY_SLOT +
        KAT_GC_NURSERY_SLOT);
    unsigned char *state = (unsigned char *)calloc(
        KAT_GC_NURSERY_SLOTS, 1);
    int32_t *free_stack = (int32_t *)malloc(
        sizeof(int32_t) * KAT_GC_NURSERY_SLOTS);
    if (!raw || !state || !free_stack) {
        free(raw);
        free(state);
        free(free_stack);
        return 0;
    }
    kat_gc_nursery_raw = raw;
    kat_gc_nursery = (char *)(((uintptr_t)raw +
                                KAT_GC_NURSERY_SLOT - 1) &
                               ~(uintptr_t)(KAT_GC_NURSERY_SLOT - 1));
    kat_gc_nursery_state = state;
    kat_gc_nursery_free = free_stack;
    kat_gc_nursery_free_n = 0;
    kat_gc_nursery_bump = 0;
    kat_gc_nursery_live = 0;
    return 1;
}
/* Exact-payload slot index for p, or -1. Pointer
 * arithmetic only: p is never dereferenced, so literals
 * and bogus handles are safe to ask about. */
static int64_t kat_gc_nursery_slot_of(const void *p) {
    if (!kat_gc_nursery) return -1;
    uintptr_t off = (uintptr_t)p - KAT_GC_HDR -
                    (uintptr_t)kat_gc_nursery;
    if (off >= (uintptr_t)kat_gc_nursery_bump *
                   KAT_GC_NURSERY_SLOT ||
        (off & (KAT_GC_NURSERY_SLOT - 1)))
        return -1;
    return (int64_t)(off / KAT_GC_NURSERY_SLOT);
}
static KatGcHdr *kat_gc_nursery_hdr(int64_t slot) {
    return (KatGcHdr *)(kat_gc_nursery +
                        slot * KAT_GC_NURSERY_SLOT);
}
/* Recycle a slot whose object is already accounted out
 * (live_n/live_bytes adjusted by the caller). Caller
 * holds kat_gc_mu. */
static void kat_gc_nursery_recycle(int64_t slot) {
    kat_gc_nursery_state[slot] = KAT_GC_SLOT_FREE;
    kat_gc_nursery_hdr(slot)->size = -1;
    kat_gc_nursery_free[kat_gc_nursery_free_n++] =
        (int32_t)slot;
    kat_gc_nursery_live--;
    kat_gc_nursery_full = 0;
}

/* Caller holds kat_gc_mu (or is the only thread).
 * nursery_possible is a compile-time constant at every
 * call site: only the sweep and bufFree can hand over a
 * promoted nursery slot, so the #strict drop path (the
 * alloc-churn hot path) inlines without the range check
 * -- measured +5% on the strict alloc bench with the
 * check unconditional, from caller code bloat alone. */
static void kat_gc_fl_push_locked2(KatGcHdr *h,
                                   int nursery_possible) {
    /* A dead promoted nursery slot recycles as a slot,
     * never as a freelist chunk (its bytes are interior
     * to the nursery region). */
    if (nursery_possible && kat_gc_nursery) {
        uintptr_t off =
            (uintptr_t)h - (uintptr_t)kat_gc_nursery;
        if (off < (uintptr_t)kat_gc_nursery_bump *
                      KAT_GC_NURSERY_SLOT &&
            !(off & (KAT_GC_NURSERY_SLOT - 1))) {
            kat_gc_nursery_recycle(
                (int64_t)(off / KAT_GC_NURSERY_SLOT));
            return;
        }
    }
    int b = kat_gc_fl_bucket(h->size);
    if (b < 0 ||
        kat_gc_fl_bytes + kat_gc_fl_chunk(b) >
            KAT_GC_FL_CAP_BYTES) {
        /* Cold path: a slab chunk is abandoned to its
         * slab (never free()d interior); abandoning can
         * empty a slab, so allow a fresh audit. */
        if (kat_gc_slab_find(h) >= 0) {
            kat_gc_slab_no_recycle = 0;
            return;
        }
        free(h);
        return;
    }
    h->size = (int64_t)(uintptr_t)kat_gc_fl[b];
    kat_gc_fl[b] = h;
    kat_gc_fl_bytes += kat_gc_fl_chunk(b);
}
__attribute__((always_inline))
static void kat_gc_fl_push(KatGcHdr *h) {
    kat_gc_lock();
    kat_gc_fl_push_locked2(h, 1);
    kat_gc_unlock();
}
/* #strict drop: the chunk can never be a nursery slot. */
__attribute__((always_inline))
static void kat_gc_fl_push_strict(KatGcHdr *h) {
    kat_gc_lock();
    kat_gc_fl_push_locked2(h, 0);
    kat_gc_unlock();
}

/* Perf (2026-12-24): heap trimming, called by the collector
 * (gc_mu held, threads stopped) only after a cycle freed
 * >=4 MiB with live bytes under a quarter of the freed
 * amount -- a burst that ended, not steady churn. Measured
 * before this: 100k strings built in a spawned thread, then
 * dropped and collected (gcLive 3), left RSS at 23.7 MiB
 * vs a 1.9 MiB baseline: registry cap, collector scratch
 * (freed by the caller), the 1 MiB freelist and glibc arena
 * top all stayed at peak. Shrinking the registry only when
 * cap >= 16k slots and live is under cap/8 keeps the
 * rehash cost amortized against the burst that grew it;
 * the freelist keeps 256 KiB so the next small burst still
 * recycles without malloc. malloc_trim is weak: glibc
 * returns the arena top to the OS, other libcs simply skip
 * it. Semantics unchanged -- same live set, same lookup
 * results; only retained capacity changes. */
__attribute__((weak)) extern int malloc_trim(size_t pad);
static void kat_gc_trim_heap(void) {
    if (kat_gc_cap >= 16384 &&
        kat_gc_live_n * 8 < kat_gc_cap) {
        int64_t nc = 1024;
        while (nc < kat_gc_live_n * 2) nc *= 2;
        kat_gc_rehash_to(nc); /* OOM keeps the old table */
    }
    for (int b = 0; b < KAT_GC_FL_BUCKETS &&
                    kat_gc_fl_bytes > 256 * 1024; b++) {
        while (kat_gc_fl[b] &&
               kat_gc_fl_bytes > 256 * 1024) {
            KatGcHdr *h = kat_gc_fl[b];
            kat_gc_fl[b] =
                (KatGcHdr *)(uintptr_t)h->size;
            kat_gc_fl_bytes -= kat_gc_fl_chunk(b);
            /* Slab chunks are abandoned, never free()d
             * interior; the slab audit below returns
             * their slab if nothing else points into it. */
            if (kat_gc_slab_find(h) < 0) free(h);
        }
    }
    /* Slab trimming (perf 2026-12-24): audit, then return
     * dead slabs past a 256 KiB retained floor so a burst
     * that carved megabytes of slabs does not pin them.
     * Descriptor removal is swap-with-last. */
    if (kat_gc_slab_bytes > 256 * 1024) {
        kat_gc_slab_audit();
        kat_gc_slab_no_recycle = 0;
        for (int64_t i = 0;
             i < kat_gc_slabs_n &&
             kat_gc_slab_bytes > 256 * 1024;) {
            if (!kat_gc_slabs[i].dead) {
                i++;
                continue;
            }
            free(kat_gc_slabs[i].base);
            kat_gc_slab_bytes -= KAT_GC_SLAB_SIZE;
            kat_gc_slabs[i] =
                kat_gc_slabs[--kat_gc_slabs_n];
            kat_gc_slab_cur = -1;
        }
    }
    /* An empty nursery region returns to the OS too;
     * stale words into it then simply miss every lookup.
     * A region with live slots stays (bounded 256 KiB). */
    if (kat_gc_nursery && kat_gc_nursery_live == 0) {
        free(kat_gc_nursery_raw);
        free(kat_gc_nursery_state);
        free(kat_gc_nursery_free);
        kat_gc_nursery = NULL;
        kat_gc_nursery_raw = NULL;
        kat_gc_nursery_state = NULL;
        kat_gc_nursery_free = NULL;
        kat_gc_nursery_free_n = 0;
        kat_gc_nursery_bump = 0;
        kat_gc_nursery_full = 0;
    }
    if (malloc_trim) malloc_trim(0);
}

#if KAT_GC_STW
/* Stop-the-world handler. Async-signal-safe operations only:
 * atomic loads/stores, a byte copy loop, sem_post/sem_wait,
 * and the initial-exec TLS slot read (no pthread_getspecific:
 * not async-signal-safe). errno is saved/restored so the
 * interrupted code never sees the handler's sem_* errno.
 * The interrupted registers come from the ucontext the
 * kernel built; the stack scan covers everything above SP. */
static void kat_gc_stop_handler(int sig, siginfo_t *info,
                                void *uctx) {
    (void)sig;
    (void)info;
    int saved_errno = errno;
    KatGcThread *me = kat_gc_tls_slot;
    if (!me || !kat_gc_collecting ||
        me->state == KAT_GC_COLLECTOR) {
        errno = saved_errno;
        return; /* spurious / reserved-signal noise */
    }
    ucontext_t *uc = (ucontext_t *)uctx;
#if defined(__x86_64__)
    const unsigned char *src =
        (const unsigned char *)uc->uc_mcontext.gregs;
    size_t n = sizeof(uc->uc_mcontext.gregs);
    me->park_sp =
        (void *)(uintptr_t)uc->uc_mcontext.gregs[REG_RSP];
#elif defined(__aarch64__)
    const unsigned char *src =
        (const unsigned char *)uc->uc_mcontext.regs;
    size_t n = sizeof(uc->uc_mcontext.regs);
    me->park_sp = (void *)(uintptr_t)uc->uc_mcontext.sp;
#endif
    if (n > sizeof(me->regs)) n = sizeof(me->regs);
    for (size_t i = 0; i < n; i++) me->regs[i] = src[i];
    __atomic_store_n(&me->parked, 1, __ATOMIC_SEQ_CST);
    sem_post(&me->ack);
    /* EINTR loop (Gemini review 2026-12-24, reproduced): an
     * unrelated signal whose handler lacks SA_RESTART wakes
     * sem_wait with EINTR; returning then would resume the
     * mutator mid-collection AND leave the collector's later
     * release token queued for the next cycle. Only a real
     * release post (or a non-EINTR error) ends the park. */
    while (sem_wait(&me->release) != 0 && errno == EINTR)
        ;
    __atomic_store_n(&me->parked, 0, __ATOMIC_SEQ_CST);
    errno = saved_errno;
}
#endif

static void kat_gc_unblock_signal(void) {
#if KAT_GC_STW
    sigset_t set;
    sigemptyset(&set);
    sigaddset(&set, KAT_GC_SIGNAL);
    pthread_sigmask(SIG_UNBLOCK, &set, NULL);
#endif
}

/* fork(): prepare waits out any running cycle (collect_mu is
 * held for the whole cycle; the forking thread may itself be
 * stopped and released by that cycle first), parent releases,
 * child keeps only the forking thread and fresh locks. */
static void kat_gc_atfork_prepare(void) {
    pthread_mutex_lock(&kat_gc_collect_mu);
    pthread_mutex_lock(&kat_gc_mu);
    pthread_mutex_lock(&kat_gc_reg_mu);
}
static void kat_gc_atfork_parent(void) {
    pthread_mutex_unlock(&kat_gc_reg_mu);
    pthread_mutex_unlock(&kat_gc_mu);
    pthread_mutex_unlock(&kat_gc_collect_mu);
}
static void kat_child_clear_fork(void);
static void kat_gc_atfork_child(void) {
    KatGcThread *me = kat_gc_my_slot();
    kat_child_clear_fork();
    pthread_mutex_init(&kat_gc_collect_mu, NULL);
    pthread_mutex_init(&kat_gc_mu, NULL);
    pthread_mutex_init(&kat_gc_reg_mu, NULL);
    pthread_cond_init(&kat_gc_reg_cond, NULL);
    kat_gc_collecting = 0;
    kat_gc_tls_slot = me;
    kat_gc_multi = 0; /* only the forking thread survives */
    if (me) {
        me->next = NULL;
        me->state = KAT_GC_RUNNING;
        me->parked = 0;
        sem_init(&me->ack, 0, 0);
        sem_init(&me->release, 0, 0);
        kat_gc_threads_list = me;
        kat_gc_stack_top = me->stack_top;
    } else {
        kat_gc_threads_list = NULL;
    }
}

__attribute__((noinline))
void kat_gc_init(void *stack_top, int64_t strict) {
    kat_gc_stack_top = stack_top;
    kat_gc_strict = strict;
    const char *s = getenv("KAT_GC_STRESS");
    if (s && s[0] == '1') kat_gc_stress = 1;
    const char *t = getenv("KAT_GC_THRESHOLD");
    if (t && t[0]) {
        int64_t v = 0;
        for (const char *p = t; *p >= '0' && *p <= '9'; p++)
            v = v * 10 + (*p - '0');
        if (v > 0) {
            kat_gc_thresh_n = v;
            kat_gc_thresh_fixed = 1;
        }
    }
    if (pthread_key_create(&kat_gc_tls_key, NULL) == 0)
        kat_gc_tls_ready = 1;
    KatGcThread *me = &kat_gc_main_thread;
    memset(me, 0, sizeof(*me));
    me->tid = pthread_self();
    me->state = KAT_GC_RUNNING;
    me->stack_top = stack_top;
    sem_init(&me->ack, 0, 0);
    sem_init(&me->release, 0, 0);
    me->next = kat_gc_threads_list;
    kat_gc_threads_list = me;
    if (kat_gc_tls_ready)
        pthread_setspecific(kat_gc_tls_key, me);
    kat_gc_tls_slot = me;
#if KAT_GC_STW
    if (!strict) {
        struct sigaction sa;
        memset(&sa, 0, sizeof(sa));
        sa.sa_sigaction = kat_gc_stop_handler;
        sa.sa_flags = SA_SIGINFO | SA_RESTART;
        sigemptyset(&sa.sa_mask);
        sigaction(KAT_GC_SIGNAL, &sa, NULL);
        kat_gc_unblock_signal();
    }
#endif
    pthread_atfork(kat_gc_atfork_prepare, kat_gc_atfork_parent,
                   kat_gc_atfork_child);
}

/* Parent side of spawn: allocate the PENDING slot before
 * pthread_create and hand it to the child in the spawn arg. */
void *kat_gc_thread_enter(void) {
    /* Before pthread_create: from here on every hot path
     * takes the real registry mutex (see kat_gc_lock). */
    __atomic_store_n(&kat_gc_multi, 1, __ATOMIC_SEQ_CST);
    KatGcThread *slot =
        (KatGcThread *)malloc(sizeof(KatGcThread));
    if (!slot) return NULL;
    memset(slot, 0, sizeof(*slot));
    slot->state = KAT_GC_PENDING;
    sem_init(&slot->ack, 0, 0);
    sem_init(&slot->release, 0, 0);
    pthread_mutex_lock(&kat_gc_reg_mu);
    slot->next = kat_gc_threads_list;
    kat_gc_threads_list = slot;
    pthread_mutex_unlock(&kat_gc_reg_mu);
    return slot;
}

/* Child side: first thing in the spawn entry, before the
 * user body. Fills tid/stack bounds and flips RUNNING. */
__attribute__((noinline))
void kat_gc_thread_register(void *p) {
    KatGcThread *slot = (KatGcThread *)p;
    if (!slot) return;
    slot->tid = pthread_self();
    pthread_attr_t attr;
    if (pthread_getattr_np(pthread_self(), &attr) == 0) {
        void *addr = NULL;
        size_t size = 0;
        if (pthread_attr_getstack(&attr, &addr, &size) == 0 &&
            addr)
            slot->stack_top = (char *)addr + size;
        pthread_attr_destroy(&attr);
    }
    if (kat_gc_tls_ready)
        pthread_setspecific(kat_gc_tls_key, slot);
    kat_gc_tls_slot = slot;
    if (!kat_gc_strict) kat_gc_unblock_signal();
    pthread_mutex_lock(&kat_gc_reg_mu);
    slot->state = KAT_GC_RUNNING;
    pthread_cond_broadcast(&kat_gc_reg_cond);
    pthread_mutex_unlock(&kat_gc_reg_mu);
}

void kat_gc_thread_exit(void) {
    KatGcThread *me = kat_gc_my_slot();
    if (!me || me == &kat_gc_main_thread) return;
    pthread_mutex_lock(&kat_gc_reg_mu);
    if (kat_gc_collecting) {
        /* The collector may be about to signal this tid;
         * stay registered (and scannable) until the cycle
         * ends, then wait for the handler to fully leave
         * the slot before freeing it. */
        me->state = KAT_GC_EXITING;
        while (kat_gc_collecting)
            pthread_cond_wait(&kat_gc_reg_cond,
                              &kat_gc_reg_mu);
        while (__atomic_load_n(&me->parked, __ATOMIC_SEQ_CST))
            sched_yield();
    }
    KatGcThread **link = &kat_gc_threads_list;
    while (*link && *link != me) link = &(*link)->next;
    if (*link) *link = me->next;
    pthread_mutex_unlock(&kat_gc_reg_mu);
    if (kat_gc_tls_ready)
        pthread_setspecific(kat_gc_tls_key, NULL);
    kat_gc_tls_slot = NULL;
    sem_destroy(&me->ack);
    sem_destroy(&me->release);
    free(me);
}

static double kat_gc_now_ms(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec * 1000.0 +
           (double)ts.tv_nsec / 1000000.0;
}

static int kat_gc_hdr_cmp(const void *a, const void *b) {
    uintptr_t pa = (uintptr_t)*(KatGcHdr *const *)a;
    uintptr_t pb = (uintptr_t)*(KatGcHdr *const *)b;
    return (pa > pb) - (pa < pb);
}

/* Perf (2026-12-23): sort the live set by address with a
 * 4-pass 16-bit LSD radix sort instead of qsort. glibc qsort
 * pays an indirect comparator call per comparison
 * (~n log2 n calls; measured the dominant share of a
 * 100k-live cycle), radix is 4 linear passes with the
 * counts in cache-warm static storage. aux is a cached
 * scratch buffer the collector sizes before scanning;
 * NULL aux (OOM) or small n falls back to qsort. Only the
 * collector calls this, under collect_mu, so the static
 * counts cannot race. */
static KatGcHdr **kat_gc_sort_aux;
static int64_t kat_gc_sort_aux_cap;
static void kat_gc_sort_live(KatGcHdr **sorted, int64_t n) {
    if (kat_gc_sort_aux_cap < n || n < 4096) {
        qsort(sorted, (size_t)n, sizeof(KatGcHdr *),
              kat_gc_hdr_cmp);
        return;
    }
    static uint32_t counts[65536];
    KatGcHdr **src = sorted;
    KatGcHdr **dst = kat_gc_sort_aux;
    for (int shift = 0; shift < 64; shift += 16) {
        memset(counts, 0, sizeof(counts));
        for (int64_t i = 0; i < n; i++)
            counts[((uintptr_t)src[i] >> shift) & 0xFFFF]++;
        uint32_t sum = 0;
        for (int i = 0; i < 65536; i++) {
            uint32_t c = counts[i];
            counts[i] = sum;
            sum += c;
        }
        for (int64_t i = 0; i < n; i++) {
            KatGcHdr *h = src[i];
            dst[counts[((uintptr_t)h >> shift) & 0xFFFF]++] = h;
        }
        KatGcHdr **tmp = src;
        src = dst;
        dst = tmp;
    }
    /* 4 passes = even: result is back in sorted[]. */
}

/* Mark the object containing word w (base..base+size inclusive
 * of one-past-the-end), pushing it on the worklist once.
 * Callers bound w to the tracked heap range. `sorted` starts
 * the cycle unsorted (slot-walk order); *sorted_ready flips
 * when the lazy qsort below has run. */
static void kat_gc_mark_word(uintptr_t w, KatGcHdr **sorted,
                             const int64_t *sizes, int64_t n,
                             KatGcHdr **work, int64_t *work_n,
                             int *sorted_ready) {
    /* Nursery words resolve by slot arithmetic, exact or
     * interior; no other tracked object can contain an
     * address inside the reserved region, so a miss here
     * (free slot, header bytes, padding past the payload)
     * is final. Young objects are not in sorted[] and old
     * ones mark through the same header either way. */
    if (kat_gc_nursery) {
        uintptr_t off =
            w - (uintptr_t)kat_gc_nursery;
        if (off < (uintptr_t)KAT_GC_NURSERY_SLOTS *
                      KAT_GC_NURSERY_SLOT) {
            if (off < (uintptr_t)kat_gc_nursery_bump *
                          KAT_GC_NURSERY_SLOT) {
                int64_t slot =
                    (int64_t)(off / KAT_GC_NURSERY_SLOT);
                if (kat_gc_nursery_state[slot] !=
                    KAT_GC_SLOT_FREE) {
                    KatGcHdr *h =
                        kat_gc_nursery_hdr(slot);
                    uintptr_t base =
                        (uintptr_t)h + KAT_GC_HDR;
                    if (w >= base &&
                        w <= base + (uintptr_t)h->size &&
                        h->mark != kat_gc_epoch) {
                        h->mark = kat_gc_epoch;
                        work[(*work_n)++] = h;
                    }
                }
            }
            return;
        }
    }
    if (n == 0) return;
    /* Perf (2026-12-23): most pointer words in a heap scan
     * are exact payload bases (Vec/Map buffers, struct
     * fields); the registry hash finds those in O(1)
     * instead of a log2(n)-step binary search over a
     * cache-cold sorted array (~35 ms/cycle at 100k live).
     * Misses fall through to the binary search, which is
     * still what catches interior pointers. */
    KatGcHdr *exact = kat_gc_lookup((const void *)w);
    if (exact) {
        if (exact->mark != kat_gc_epoch) {
            exact->mark = kat_gc_epoch;
            work[(*work_n)++] = exact;
        }
        return;
    }
    /* Perf (2026-12-23): sort lazily, only when an exact-miss
     * word inside the heap range actually needs the interior
     * binary search. Pointer-dense heaps (Vec<str> buffers)
     * scan as all exact hits, so the O(n log n) qsort of the
     * whole live set -- paid every cycle before -- usually
     * never runs; a cycle with a real interior pointer (or a
     * heap-range-looking integer) pays it once, exactly as
     * before. Semantics unchanged: same objects marked. */
    /* Perf (2026-12-23): the first few exact-miss words in
     * a cycle do not sort at all. Measured on the GC alloc
     * bench: 3 miss words per collect (stack words that land
     * in the heap span) forced a qsort of the ~1025-object
     * live set every cycle, to answer 3 containment queries.
     * A linear containment scan over the unsorted live array
     * answers one miss in n simple compares; the first 8
     * misses scan (bounded 8n extra work worst case), and
     * only a cycle with more interior candidates than that
     * pays the sort + binary search below. *sorted_ready
     * encodes the state: 0 = unsorted, no misses yet;
     * -k = unsorted, k linear misses done; 1 = sorted.
     * Same objects marked either way: containment is
     * base <= w <= base+size, exactly the binary search's
     * predicate, and tracked payloads never overlap, so at
     * most one object can contain w. Perf: sizes[] is the
     * parallel size cache the slot walk filled while it was
     * touching each header anyway, so this scan streams two
     * sequential arrays instead of dereferencing ~n scattered
     * headers per miss word. sizes[] pairs with sorted[]
     * only until the lazy sort reorders sorted[] -- which is
     * exactly when this linear path stops being used; the
     * binary search below reads the header as before. */
    if (*sorted_ready <= 0 && *sorted_ready > -8) {
        (*sorted_ready)--;
        for (int64_t i = 0; i < n; i++) {
            KatGcHdr *h = sorted[i];
            uintptr_t base = (uintptr_t)h + KAT_GC_HDR;
            if (w >= base &&
                w <= base + (uintptr_t)sizes[i]) {
                if (h->mark != kat_gc_epoch) {
                    h->mark = kat_gc_epoch;
                    work[(*work_n)++] = h;
                }
                return;
            }
        }
        return;
    }
    if (*sorted_ready != 1) {
        kat_gc_sort_live(sorted, n);
        *sorted_ready = 1;
    }
    int64_t lo = 0, hi = n - 1;
    while (lo < hi) {
        int64_t mid = lo + (hi - lo + 1) / 2;
        if ((uintptr_t)sorted[mid] + KAT_GC_HDR <= w)
            lo = mid;
        else
            hi = mid - 1;
    }
    KatGcHdr *h = sorted[lo];
    uintptr_t base = (uintptr_t)h + KAT_GC_HDR;
    if (w <= base + (uintptr_t)h->size &&
        h->mark != kat_gc_epoch) {
        h->mark = kat_gc_epoch;
        work[(*work_n)++] = h;
    }
}

/* lo/hi bound every tracked payload (first base .. last
 * end, inclusive): most stack/heap words are integers or
 * code pointers outside that range and skip the binary
 * search entirely (perf 2026-12-23). */
static void kat_gc_scan(const void *from, const void *to,
                        KatGcHdr **sorted,
                        const int64_t *sizes, int64_t n,
                        KatGcHdr **work, int64_t *work_n,
                        uintptr_t lo, uintptr_t hi,
                        int *sorted_ready) {
    uintptr_t a = (uintptr_t)from & ~(uintptr_t)7;
    uintptr_t b = (uintptr_t)to;
    for (uintptr_t p = a; p + 8 <= b; p += 8) {
        uintptr_t w;
        memcpy(&w, (const void *)p, 8);
        if (w >= lo && w <= hi)
            kat_gc_mark_word(w, sorted, sizes, n, work,
                             work_n, sorted_ready);
    }
}

/* Scan one parked thread: saved registers + stack words from
 * its snapshot SP (minus the x86_64 red zone) to its top.
 * A range that looks wrong (SP above top, absurd span) scans
 * registers only rather than walking unmapped memory. */
static void kat_gc_scan_thread(KatGcThread *th,
                               KatGcHdr **sorted,
                               const int64_t *sizes, int64_t n,
                               KatGcHdr **work, int64_t *work_n,
                               uintptr_t lo, uintptr_t hi,
                               int *sorted_ready) {
    if (th->state == KAT_GC_PARKED_SELF)
        kat_gc_scan(&th->jb, (char *)&th->jb + sizeof(th->jb),
                    sorted, sizes, n, work, work_n, lo, hi,
                    sorted_ready);
    else
        kat_gc_scan(th->regs, th->regs + sizeof(th->regs),
                    sorted, sizes, n, work, work_n, lo, hi,
                    sorted_ready);
    uintptr_t sp = (uintptr_t)th->park_sp;
    uintptr_t top = (uintptr_t)th->stack_top;
    if (sp && top && sp < top && top - sp <= (64u << 20))
        kat_gc_scan((const void *)(sp - 128), (const void *)top,
                    sorted, sizes, n, work, work_n, lo, hi,
                    sorted_ready);
}

/* Self-park while another thread's cycle runs: snapshot
 * registers, publish PARKED_SELF + SP, wait for the cycle to
 * end. The collector scans the snapshot, so roots held only
 * in this thread's registers/stack survive. Returns 1 when
 * it actually parked (a cycle was running). */
static int kat_gc_park_self(void) {
    KatGcThread *me = kat_gc_my_slot();
    if (!me) {
        /* Unregistered (FFI) thread: cannot publish roots;
         * just wait the cycle out. */
        if (!kat_gc_collecting) return 0;
        while (kat_gc_collecting) sched_yield();
        return 1;
    }
    pthread_mutex_lock(&kat_gc_reg_mu);
    if (!kat_gc_collecting) {
        pthread_mutex_unlock(&kat_gc_reg_mu);
        return 0;
    }
    volatile char here = 0;
    me->park_sp = (void *)&here;
    me->state = KAT_GC_PARKED_SELF;
    if (setjmp(me->jb) == 0) {
        while (kat_gc_collecting)
            pthread_cond_wait(&kat_gc_reg_cond,
                              &kat_gc_reg_mu);
    }
    me->state = KAT_GC_RUNNING;
    pthread_mutex_unlock(&kat_gc_reg_mu);
    return 1;
}

/* One full cycle. manual=1 (gcCollect) waits out a running
 * cycle and then runs its own; manual=0 (automatic, from
 * kat_gc_malloc) parks through a running cycle and skips --
 * that cycle already reset the thresholds. */
__attribute__((noinline))
static int64_t kat_gc_collect_impl(int64_t manual) {
    if (kat_gc_strict) return 0;
    KatGcThread *me = kat_gc_my_slot();
    if (me && me->state == KAT_GC_COLLECTOR) return 0;
    for (;;) {
        if (pthread_mutex_trylock(&kat_gc_collect_mu) == 0)
            break;
        kat_gc_park_self();
        if (!manual) return 0;
        sched_yield();
    }
    double t0 = kat_gc_now_ms();
    pthread_mutex_lock(&kat_gc_reg_mu);
    kat_gc_collecting = 1;
    if (me) me->state = KAT_GC_COLLECTOR;
    pthread_mutex_unlock(&kat_gc_reg_mu);

    /* Take gc_mu + reg_mu (in that order everywhere) so no
     * thread we stop can hold either. While any slot is
     * PENDING, drop both and wait for the child to register
     * -- it needs reg_mu to do so. */
    for (;;) {
        pthread_mutex_lock(&kat_gc_mu);
        pthread_mutex_lock(&kat_gc_reg_mu);
        int pending = 0;
        for (KatGcThread *th = kat_gc_threads_list; th;
             th = th->next)
            if (th->state == KAT_GC_PENDING) pending = 1;
        if (!pending) break;
        pthread_mutex_unlock(&kat_gc_reg_mu);
        pthread_mutex_unlock(&kat_gc_mu);
        pthread_mutex_lock(&kat_gc_reg_mu);
        if (kat_gc_collecting) {
            struct timespec ts;
            clock_gettime(CLOCK_REALTIME, &ts);
            ts.tv_nsec += 5 * 1000 * 1000;
            if (ts.tv_nsec >= 1000000000L) {
                ts.tv_sec++;
                ts.tv_nsec -= 1000000000L;
            }
            pthread_cond_timedwait(&kat_gc_reg_cond,
                                   &kat_gc_reg_mu, &ts);
        }
        pthread_mutex_unlock(&kat_gc_reg_mu);
    }
    /* Holding gc_mu + reg_mu from here to the release. */

#if !KAT_GC_STW
    /* No ucontext layout: slice-19 deferral. */
    for (KatGcThread *th = kat_gc_threads_list; th;
         th = th->next) {
        if (th != me && th->state != KAT_GC_PARKED_SELF) {
            kat_gc_collecting = 0;
            if (me) me->state = KAT_GC_RUNNING;
            pthread_cond_broadcast(&kat_gc_reg_cond);
            pthread_mutex_unlock(&kat_gc_reg_mu);
            pthread_mutex_unlock(&kat_gc_mu);
            pthread_mutex_unlock(&kat_gc_collect_mu);
            return 0;
        }
    }
#endif

    /* Stop every other registered thread. PARKED_SELF slots
     * are already snapshot-parked; RUNNING/EXITING get the
     * signal and ack from the handler. */
    KatGcThread *stopped[64];
    int stopped_n = 0;
    int stopped_cap = 64;
    KatGcThread **stopped_big = NULL;
#if KAT_GC_STW
    for (KatGcThread *th = kat_gc_threads_list; th;
         th = th->next) {
        if (th == me || th->state == KAT_GC_PARKED_SELF)
            continue;
        if (pthread_kill(th->tid, KAT_GC_SIGNAL) == ESRCH) {
            /* Died without the exit path: stack gone, roots
             * are garbage. Unlink now (reg_mu held). */
            KatGcThread **link = &kat_gc_threads_list;
            while (*link && *link != th) link = &(*link)->next;
            if (*link) *link = th->next;
            continue;
        }
        if (stopped_n == stopped_cap) {
            int ncap = stopped_cap * 2;
            KatGcThread **nb = (KatGcThread **)malloc(
                sizeof(KatGcThread *) * (size_t)ncap);
            if (!nb) break; /* OOM: ack what we stopped */
            memcpy(nb, stopped_big ? stopped_big : stopped,
                   sizeof(KatGcThread *) * (size_t)stopped_n);
            free(stopped_big);
            stopped_big = nb;
            stopped_cap = ncap;
        }
        (stopped_big ? stopped_big : stopped)[stopped_n++] = th;
    }
    KatGcThread **stopped_list =
        stopped_big ? stopped_big : stopped;
    for (int i = 0; i < stopped_n; i++)
        /* EINTR loop: proceeding on a spurious wake would scan
         * and sweep while that thread is still running. */
        while (sem_wait(&stopped_list[i]->ack) != 0 &&
               errno == EINTR)
            ;
#else
    KatGcThread **stopped_list = stopped;
    (void)stopped_big;
    (void)stopped_cap;
#endif

    int64_t n = kat_gc_live_n;
    static KatGcHdr **sorted;
    static KatGcHdr **work;
    static int64_t *sizes;
    static int64_t scratch_cap;
    if (scratch_cap < n || kat_gc_sort_aux_cap < n) {
        int64_t nc = scratch_cap ? scratch_cap : 1024;
        while (nc < n) nc *= 2;
        KatGcHdr **ns = (KatGcHdr **)realloc(
            sorted, sizeof(KatGcHdr *) * (size_t)nc);
        /* Assign each successful realloc at once: a later
         * failure must not leave a static pointing at the
         * block an earlier realloc already moved/freed.
         * scratch_cap only advances when all three fit, so a
         * partial grow simply retries next cycle. */
        if (ns) sorted = ns;
        KatGcHdr **nw = ns ? (KatGcHdr **)realloc(
            work, sizeof(KatGcHdr *) * (size_t)nc) : NULL;
        if (nw) work = nw;
        int64_t *nsz = nw ? (int64_t *)realloc(
            sizes, sizeof(int64_t) * (size_t)nc) : NULL;
        if (nsz) sizes = nsz;
        KatGcHdr **na = nsz ? (KatGcHdr **)realloc(
            kat_gc_sort_aux,
            sizeof(KatGcHdr *) * (size_t)nc) : NULL;
        if (na) {
            kat_gc_sort_aux = na;
            kat_gc_sort_aux_cap = nc;
        }
        if (ns && nw && nsz) scratch_cap = nc;
    }
    int64_t freed = 0;
    if (sorted && work && sizes && scratch_cap >= n) {
        kat_gc_epoch++; /* epoch marking: no clearing pass */
        /* sorted[]/sizes[] hold registry objects only;
         * young nursery objects mark by slot arithmetic
         * and never enter the sorted array. n (live_n,
         * young included) sized the scratch above, so the
         * worklist fits every marked object; reg_n is the
         * sorted-array length the scans search. */
        int64_t i = 0;
        uintptr_t heap_lo = UINTPTR_MAX;
        uintptr_t heap_hi = 0;
        for (int64_t s2 = 0; s2 < kat_gc_cap; s2++) {
            KatGcHdr *h = kat_gc_slots[s2];
            if (!h || h == KAT_GC_TOMB) continue;
            sizes[i] = h->size;
            sorted[i++] = h;
            uintptr_t base = (uintptr_t)h + KAT_GC_HDR;
            if (base < heap_lo) heap_lo = base;
            uintptr_t end = base + (uintptr_t)h->size;
            if (end > heap_hi) heap_hi = end;
        }
        int64_t reg_n = i;
        if (kat_gc_nursery && kat_gc_nursery_bump > 0) {
            uintptr_t base = (uintptr_t)kat_gc_nursery;
            uintptr_t end = base +
                (uintptr_t)kat_gc_nursery_bump *
                    KAT_GC_NURSERY_SLOT;
            if (base < heap_lo) heap_lo = base;
            if (end > heap_hi) heap_hi = end;
        }
        if (heap_lo == UINTPTR_MAX) heap_lo = 0;
        /* sorted[] is in slot-walk order until the first
         * interior-pointer candidate forces the lazy qsort
         * in kat_gc_mark_word. */
        int sorted_ready = 0;
        int64_t work_n = 0;
        /* Own registers + stack. */
        jmp_buf regs;
        memset(&regs, 0, sizeof(regs));
        if (setjmp(regs) == 0) {
            kat_gc_scan(&regs, (char *)&regs + sizeof(regs),
                        sorted, sizes, reg_n, work, &work_n,
                        heap_lo, heap_hi, &sorted_ready);
        }
        volatile char here = 0;
        const void *top =
            me && me->stack_top ? me->stack_top
                                : kat_gc_stack_top;
        if (top && (uintptr_t)top > (uintptr_t)&here &&
            (uintptr_t)top - (uintptr_t)&here <= (64u << 20))
            kat_gc_scan((const void *)&here, top, sorted,
                        sizes, reg_n, work, &work_n, heap_lo,
                        heap_hi, &sorted_ready);
        /* Every other registered thread, parked. */
        for (KatGcThread *th = kat_gc_threads_list; th;
             th = th->next) {
            if (th == me) continue;
            kat_gc_scan_thread(th, sorted, sizes, reg_n,
                               work, &work_n, heap_lo,
                               heap_hi, &sorted_ready);
        }
        /* Heap-to-heap: contents of marked objects, word by
         * word (struct fields, Vec/Map buffers, closure
         * envs, channel ring payloads, mutex payload slots
         * all live here). */
        for (int64_t k = 0; k < work_n; k++) {
            KatGcHdr *h = work[k];
            kat_gc_scan((char *)h + KAT_GC_HDR,
                        (char *)h + KAT_GC_HDR + h->size,
                        sorted, sizes, reg_n, work, &work_n,
                        heap_lo, heap_hi, &sorted_ready);
        }
        int64_t freed_bytes = 0;
        for (int64_t s2 = 0; s2 < kat_gc_cap; s2++) {
            KatGcHdr *h = kat_gc_slots[s2];
            if (!h || h == KAT_GC_TOMB) continue;
            if (h->mark == kat_gc_epoch) {
                /* survivor: epoch mark needs no clearing */
            } else {
                kat_gc_slots[s2] = KAT_GC_TOMB;
                kat_gc_tombs++;
                kat_gc_live_n--;
                kat_gc_live_bytes -= h->size;
                freed++;
                freed_bytes += h->size;
                if (kat_gc_drops_n)
                    kat_gc_drop_take(
                        (char *)h + KAT_GC_HDR);
                kat_gc_fl_push_locked2(h, 1);
            }
        }
        /* Nursery sweep: dead young slots recycle,
         * survivors promote in place into the registry
         * (insert OOM keeps the object young for the next
         * cycle -- still live, still counted). Old slots
         * were handled by the registry sweep above, whose
         * fl_push recycles the slot. */
        if (kat_gc_nursery) {
            for (int64_t slot = 0;
                 slot < kat_gc_nursery_bump; slot++) {
                if (kat_gc_nursery_state[slot] !=
                    KAT_GC_SLOT_YOUNG)
                    continue;
                KatGcHdr *h = kat_gc_nursery_hdr(slot);
                if (h->mark == kat_gc_epoch) {
                    if (kat_gc_insert(h))
                        kat_gc_nursery_state[slot] =
                            KAT_GC_SLOT_OLD;
                } else {
                    kat_gc_live_n--;
                    kat_gc_live_bytes -= h->size;
                    freed++;
                    freed_bytes += h->size;
                    if (kat_gc_drops_n)
                        kat_gc_drop_take(
                            (char *)h + KAT_GC_HDR);
                    kat_gc_nursery_recycle(slot);
                }
            }
        }
        kat_gc_since_n = 0;
        kat_gc_since_bytes = 0;
        if (freed) kat_gc_slab_no_recycle = 0;
        if (!kat_gc_thresh_fixed) {
            int64_t tn = kat_gc_live_n * 2;
            /* Perf (2026-12-24): floor 512, not 1024. On the
             * GC alloc bench (200k small strings, ~0 live)
             * threshold 512 beat 1024 by ~3% interleaved
             * (best/median 10.54/11.10 vs 10.92/11.50, 61
             * rounds; rechecked 10.64/11.19 vs 11.00/11.51):
             * halving the cycle footprint halves freelist
             * reuse distance and the registry cap the
             * collector walks, outweighing the doubled fixed
             * cycle cost (~1.7 us measured at threshold 64).
             * 256 was worse (fixed cost wins), 768 in
             * between. Live sets above 256 objects are
             * unaffected (2x live dominates); small-live
             * programs also get shorter pauses and lower
             * retained heap. A sweep-over-live-array variant
             * (slot indices from the fill walk, skipping the
             * second cap walk) was measured and rejected the
             * same day: random tombstone writes + extra
             * scratch arrays cost more than the streaming
             * slot scan they replaced (~5-10% slower). */
            if (tn < 512) tn = 512;
            if (tn > (1 << 20)) tn = 1 << 20;
            kat_gc_thresh_n = tn;
        }
        int64_t tb = kat_gc_live_bytes * 2;
        if (tb < 256 * 1024) tb = 256 * 1024;
        if (tb > 64 * 1024 * 1024) tb = 64 * 1024 * 1024;
        kat_gc_thresh_bytes = tb;
        /* Heap trimming (see kat_gc_trim_heap): only a
         * burst-ending cycle pays it. Scratch arrays are
         * freed here because they are collect_impl statics;
         * the next cycle reallocs them at its own size. */
        if (freed_bytes >= 4 * 1024 * 1024 &&
            kat_gc_live_bytes * 4 < freed_bytes) {
            if (scratch_cap >= 16384 &&
                kat_gc_live_n * 8 < scratch_cap) {
                free(sorted);
                free(work);
                free(sizes);
                free(kat_gc_sort_aux);
                sorted = NULL;
                work = NULL;
                sizes = NULL;
                kat_gc_sort_aux = NULL;
                scratch_cap = 0;
                kat_gc_sort_aux_cap = 0;
            }
            kat_gc_trim_heap();
        }
    }
    /* sorted/work scratch stays cached for the next cycle,
     * unless the trim above returned it. */

    /* Release stopped threads before clearing collecting:
     * an EXITING thread frees its slot only after collecting
     * clears AND its handler has left, and we never touch a
     * slot after posting its release. */
    for (int i = 0; i < stopped_n; i++)
        sem_post(&stopped_list[i]->release);
    free(stopped_big);
    kat_gc_collecting = 0;
    if (me) me->state = KAT_GC_RUNNING;
    pthread_cond_broadcast(&kat_gc_reg_cond);
    pthread_mutex_unlock(&kat_gc_reg_mu);
    pthread_mutex_unlock(&kat_gc_mu);
    pthread_mutex_unlock(&kat_gc_collect_mu);
    double pause = kat_gc_now_ms() - t0;
    kat_gc_collections_n++;
    kat_gc_pause_total += pause;
    if (pause > kat_gc_pause_max) kat_gc_pause_max = pause;
    return freed;
}

__attribute__((noinline))
int64_t kat_gc_collect(void) {
    return kat_gc_collect_impl(1);
}

/* Nursery slot allocation, out of line and cold: inlining
 * it into kat_gc_malloc bloated every caller and cost the
 * #strict alloc bench ~5% even though strict never takes
 * the branch. Caller holds kat_gc_mu; NULL means region
 * full/OOM and the caller falls through to the registry
 * path with the lock still held. */
__attribute__((cold, noinline))
static void *kat_gc_nursery_alloc(int64_t n) {
    if (!kat_gc_nursery_ensure()) return NULL;
    int64_t slot = -1;
    if (kat_gc_nursery_free_n > 0)
        slot = kat_gc_nursery_free[--kat_gc_nursery_free_n];
    else if (kat_gc_nursery_bump < KAT_GC_NURSERY_SLOTS)
        slot = kat_gc_nursery_bump++;
    if (slot < 0) {
        kat_gc_nursery_full = 1;
        return NULL;
    }
    if (kat_gc_nursery_free_n == 0 &&
        kat_gc_nursery_bump >= KAT_GC_NURSERY_SLOTS)
        kat_gc_nursery_full = 1;
    KatGcHdr *nh = kat_gc_nursery_hdr(slot);
    nh->size = n;
    nh->mark = 0; /* epoch 0 */
    kat_gc_nursery_state[slot] = KAT_GC_SLOT_YOUNG;
    kat_gc_nursery_live++;
    kat_gc_live_n++;
    kat_gc_live_bytes += n;
    kat_gc_since_n++;
    kat_gc_since_bytes += n;
    return (char *)nh + KAT_GC_HDR;
}

/* Perf (2026-12-24): #strict-specialized entry point.
 * The backend knows the program mode at emit time (mixed
 * programs run whole-binary #nonstrict), so #strict IR
 * calls kat_gc_malloc_strict and LTO inlines this impl
 * with strict_mode constant 1: strict callers carry no
 * nursery/collect code at all (the nursery branch was
 * predicted taken in their layout, +3-4% on the strict
 * guard after the nursery landed) and --gc-sections
 * drops the collector from strict binaries. A symmetric
 * _gc entry measured ~10% SLOWER on the GC alloc bench
 * (the full nursery/collect/slab impl force-inlined into
 * every caller), so #nonstrict keeps the generic
 * kat_gc_malloc, as do kat_gc_realloc and external .ll
 * users, reading the mode from kat_gc_strict. */
__attribute__((always_inline))
static void *kat_gc_malloc_mode(int64_t n, int strict_mode) {
    if (n < 0) return NULL;
    if (!strict_mode &&
        (kat_gc_stress || kat_gc_since_n >= kat_gc_thresh_n ||
         kat_gc_since_bytes >= kat_gc_thresh_bytes)) {
        kat_gc_collect_impl(0);
    }
    int b = kat_gc_fl_bucket(n);
    KatGcHdr *h = NULL;
    int locked = 0;
    /* Nursery fast path (see nursery section): small
     * #nonstrict payloads pop/bump a slot and skip the
     * freelist + registry insert entirely. A full region
     * (old survivors) or OOM falls through to the
     * registry path with the lock already held. */
    if (__builtin_expect(!strict_mode &&
                             n <= KAT_GC_NURSERY_MAX_PAYLOAD &&
                             !kat_gc_nursery_full,
                         1)) {
        kat_gc_lock();
        locked = 1;
        void *np = kat_gc_nursery_alloc(n);
        if (np) {
            kat_gc_unlock();
            return np;
        }
    }
    if (b >= 0) {
        if (!locked) kat_gc_lock();
        locked = 1;
        h = kat_gc_fl[b];
        if (h) {
            kat_gc_fl[b] =
                (KatGcHdr *)(uintptr_t)h->size;
            kat_gc_fl_bytes -= kat_gc_fl_chunk(b);
        } else {
            /* Freelist miss: bump-carve from a slab before
             * paying malloc (perf 2026-12-24, slab section
             * above). Still under the lock; NULL (budget
             * spent / OOM) falls through to malloc. */
            h = kat_gc_slab_carve(kat_gc_fl_chunk(b));
            if (!h) {
                kat_gc_unlock();
                locked = 0;
            }
        }
    }
    if (!h) {
        h = malloc(b >= 0 ? (size_t)kat_gc_fl_chunk(b)
                          : KAT_GC_HDR +
                                (size_t)(n > 0 ? n : 1));
        if (!h) return NULL;
    }
    h->size = n;
    h->mark = strict_mode ? 1 : 0; /* refcount / epoch 0 */
    if (!locked) kat_gc_lock();
    if (!kat_gc_insert(h)) {
        /* Table full and rehash OOM: fail the allocation
         * rather than hand out an untracked block the
         * collector/drop glue could never account for. */
        /* Dispose slab-aware: a carved chunk is abandoned
         * to its slab, never free()d interior. */
        kat_gc_fl_push_locked2(h, 0);
        kat_gc_unlock();
        return NULL;
    }
    kat_gc_live_n++;
    kat_gc_live_bytes += n;
    kat_gc_since_n++;
    kat_gc_since_bytes += n;
    kat_gc_unlock();
    return (char *)h + KAT_GC_HDR;
}
__attribute__((always_inline))
void *kat_gc_malloc_strict(int64_t n) {
    return kat_gc_malloc_mode(n, 1);
}
void *kat_gc_malloc(int64_t n) {
    return kat_gc_malloc_mode(n, kat_gc_strict != 0);
}

/* Slice 25 (#strict refcount + destructor): one release
 * path for drop glue and explicit free. Decrement the
 * header refcount; at zero, unregister, run the registered
 * destructor (closure env: drop owned captures) outside
 * the lock, then free. Pointer comparison only -- p is
 * never dereferenced, so literals, FFI pointers, bogus
 * bufFree handles and already-dropped pointers are no-ops.
 * #nonstrict: no-op, the collector owns everything (an
 * alias may still point at the block). */
/* Perf (2026-12-24): mode-constant release/retain/set_drop,
 * same shape as kat_gc_malloc_strict above. #strict IR calls
 * the _strict entries (mode constant folded in their bodies,
 * no kat_gc_strict load/branch at every scope-exit drop;
 * deliberately NOT always_inline -- force-inlining release
 * into every drop-glue loop bloated vec_strict +4KiB for no
 * measured gain, LTO inlines where it pays),
 * and set_drop skips the nursery probe strict never uses);
 * #nonstrict IR emits no drop/retain/free calls at all (they
 * were pure no-ops there -- user glue was already gated off,
 * only cold runtime helpers still called them). Generic
 * entries stay for kat_gc_realloc/external .ll users. */
__attribute__((always_inline))
static void kat_gc_release_mode(void *p, int strict_mode) {
    if (!p || !strict_mode) return;
    void (*drop_fn)(void *) = NULL;
    KatGcHdr *dead = NULL;
    kat_gc_lock();
    size_t slot;
    KatGcHdr *h = kat_gc_lookup_slot(p, &slot);
    if (h && --h->mark <= 0) {
        drop_fn = kat_gc_drop_take(p);
        kat_gc_remove_at(slot, h);
        dead = h;
    }
    kat_gc_unlock();
    if (dead) {
        if (drop_fn) drop_fn(p);
        kat_gc_fl_push_strict(dead);
    }
}

void kat_gc_free(void *p) {
    kat_gc_release_mode(p, kat_gc_strict != 0);
}
void kat_gc_free_strict(void *p) {
    kat_gc_release_mode(p, 1);
}

/* Slice 41: is p a live tracked allocation? Buffer handles are
 * raw i64s; buf* ops validate through this before dereferencing,
 * so a bogus/freed handle is a no-op instead of a segfault. The
 * candidate pointer is never dereferenced (hash lookup only). */
/* Slice 41: explicit bufFree. Buffers are manual handles, so
 * bufFree really frees in #nonstrict too (the C backend always
 * did; kat_gc_free's nonstrict no-op left LLVM buffers to the
 * collector and allocLive/bufCap diverged after free). Safe
 * against the collector: it holds kat_gc_mu for the whole
 * cycle, and once unregistered a stale handle value found by
 * a later stack scan simply fails lookup. Using an alias of
 * the handle after bufFree is the caller's bug, as in C --
 * now it reads as a dead handle instead of dangling. */
void kat_gc_free_buf(void *p) {
    if (!p) return;
    void (*drop_fn)(void *) = NULL;
    KatGcHdr *dead = NULL;
    kat_gc_lock();
    size_t slot;
    KatGcHdr *h = kat_gc_lookup_slot(p, &slot);
    if (h) {
        drop_fn = kat_gc_drop_take(p);
        kat_gc_remove_at(slot, h);
        dead = h;
    } else {
        /* Young nursery buffer: not in the registry yet.
         * Recycle the slot; a stale alias then reads as a
         * dead handle, exactly as after a registry free. */
        int64_t nslot = kat_gc_nursery_slot_of(p);
        if (nslot >= 0 &&
            kat_gc_nursery_state[nslot] ==
                KAT_GC_SLOT_YOUNG) {
            KatGcHdr *nh = kat_gc_nursery_hdr(nslot);
            drop_fn = kat_gc_drop_take(p);
            kat_gc_live_n--;
            kat_gc_live_bytes -= nh->size;
            kat_gc_nursery_recycle(nslot);
        }
    }
    kat_gc_unlock();
    if (drop_fn) drop_fn(p);
    if (dead) kat_gc_fl_push(dead);
}

int64_t kat_gc_is_live(void *p) {
    if (!p) return 0;
    kat_gc_lock();
    int64_t live = kat_gc_lookup(p) != NULL;
    if (!live) {
        int64_t nslot = kat_gc_nursery_slot_of(p);
        live = nslot >= 0 &&
               kat_gc_nursery_state[nslot] !=
                   KAT_GC_SLOT_FREE;
    }
    kat_gc_unlock();
    return live;
}

/* Slice 20 (#strict drop glue): registry-safe drop, the
 * kat_drop_ptr of the C backend; slice 25 made it
 * refcounted with env destructors (kat_gc_release above),
 * so a copied plain-fn env dies with its last copy, not
 * its first. */
void kat_llvm_drop_ptr(void *p) {
    kat_gc_release_mode(p, kat_gc_strict != 0);
}
void kat_llvm_drop_ptr_strict(void *p) {
    kat_gc_release_mode(p, 1);
}

/* Retain on copy of a plain fn value (C's kat_retain_ptr):
 * the copy and the original share one env; each drop
 * decrements. #nonstrict: no-op (mark is the GC's). */
__attribute__((always_inline))
static void kat_llvm_retain_mode(void *p, int strict_mode) {
    if (!p || !strict_mode) return;
    kat_gc_lock();
    KatGcHdr *h = kat_gc_lookup(p);
    if (h) h->mark++;
    kat_gc_unlock();
}
void kat_llvm_retain_ptr(void *p) {
    kat_llvm_retain_mode(p, kat_gc_strict != 0);
}
void kat_llvm_retain_ptr_strict(void *p) {
    kat_llvm_retain_mode(p, 1);
}

/* Register the destructor run when p's refcount reaches
 * zero (closure envs drop their owned captures there).
 * Set once, right after allocation, before the value can
 * be copied or shared with another thread. */
__attribute__((always_inline))
static void kat_llvm_set_drop_mode(void *p,
                                   void (*drop_fn)(void *),
                                   int strict_mode) {
    if (!p) return;
    kat_gc_lock();
    KatGcHdr *h = kat_gc_lookup(p);
    if (!h && !strict_mode) {
        int64_t nslot = kat_gc_nursery_slot_of(p);
        if (nslot >= 0 &&
            kat_gc_nursery_state[nslot] ==
                KAT_GC_SLOT_YOUNG)
            h = kat_gc_nursery_hdr(nslot);
    }
    if (h) kat_gc_drop_put(p, drop_fn);
    kat_gc_unlock();
}
void kat_llvm_set_drop(void *p, void (*drop_fn)(void *)) {
    kat_llvm_set_drop_mode(p, drop_fn, kat_gc_strict != 0);
}
void kat_llvm_set_drop_strict(void *p,
                              void (*drop_fn)(void *)) {
    kat_llvm_set_drop_mode(p, drop_fn, 1);
}

__attribute__((noinline))
void *kat_gc_realloc(void *p, int64_t n) {
    if (!p) return kat_gc_malloc(n);
    if (n <= 0) n = 1;
    if (n > INT64_MAX - KAT_GC_HDR) return NULL;
    /* Size from the registry, never a header read at
     * p-16 on an unvalidated pointer (slice 24). Callers (Vec grow/shrink) always pass
     * a tracked block; an untracked p has no known size to
     * copy from, so fail instead of over-reading it. */
    kat_gc_lock();
    size_t slot;
    KatGcHdr *h = kat_gc_lookup_slot(p, &slot);
    if (!h) {
        /* Young nursery buffer: resize in place while it
         * fits the slot; growing past it alloc+copies and
         * leaves the young slot for the collector, the
         * #nonstrict alias rule as for registry buffers. */
        int64_t nslot = kat_gc_nursery_slot_of(p);
        if (nslot < 0 ||
            kat_gc_nursery_state[nslot] !=
                KAT_GC_SLOT_YOUNG) {
            kat_gc_unlock();
            return NULL;
        }
        KatGcHdr *nh = kat_gc_nursery_hdr(nslot);
        int64_t nold = nh->size;
        if (n <= KAT_GC_NURSERY_MAX_PAYLOAD) {
            nh->size = n;
            kat_gc_live_bytes += n - nold;
            kat_gc_since_n++;
            kat_gc_since_bytes += n;
            kat_gc_unlock();
            return p;
        }
        kat_gc_unlock();
        void *np = kat_gc_malloc(n);
        if (!np) return NULL;
        memcpy(np, p, (size_t)(nold < n ? nold : n));
        return np;
    }
    int64_t old = h->size;
    int b = kat_gc_fl_bucket(old);
    int64_t cap = b >= 0 ? kat_gc_fl_chunk(b) - KAT_GC_HDR
                         : old;
    /* Perf (2026-12-23): resize in place when the chunk
     * already has room -- small chunks are allocated at
     * full bucket capacity, so a same-bucket grow or any
     * modest shrink needs no alloc+copy+free and no
     * registry churn. A shrink to half or less still goes
     * through alloc+copy+free below so shrinkToFit
     * actually returns the spare pages (RSS), and the
     * retained-capacity case is bounded by the bucket
     * size or half the old buffer. Same pointer in both
     * modes: a #nonstrict alias header keeps pointing at
     * valid contents (existing elements never move), and
     * the collector scans by the updated size, so only
     * the logical payload is treated as roots. */
    if (n <= cap && (n > old / 2 || b >= 0)) {
        h->size = n;
        kat_gc_live_bytes += n - old;
        kat_gc_since_n++;
        kat_gc_since_bytes += n;
        kat_gc_unlock();
        return p;
    }
    /* Perf (2026-12-23): large #strict buffers grow through
     * glibc realloc instead of alloc+memcpy+free. Vec push
     * doubling to 5M i64 spent most of its time faulting in
     * each fresh buffer and copying; an mmap-backed chunk
     * reallocs by mremap with no copy and no refault, and a
     * heap-top chunk extends in place. #strict only: in
     * #nonstrict an alias header may still point at the old
     * buffer, which a moving realloc would dangle, so that
     * path keeps alloc+copy and leaves the old block for
     * the collector. Small chunks stay off realloc: their
     * usable size is the bucket capacity, which realloc
     * would silently change under the freelist. The
     * registry lock is held across remove+realloc+insert
     * so the collector can never scan a moved chunk;
     * insert cannot fail here because remove just left a
     * tombstone somewhere in the table for the probe to
     * find. On realloc failure the old chunk is untouched
     * and re-registered before returning NULL. */
    if (kat_gc_strict && b < 0 && n > old) {
        kat_gc_remove_at(slot, h);
        KatGcHdr *nh = (KatGcHdr *)realloc(
            h, KAT_GC_HDR + (size_t)n);
        if (!nh) {
            kat_gc_insert(h);
            kat_gc_live_n++;
            kat_gc_live_bytes += old;
            kat_gc_unlock();
            return NULL;
        }
        nh->size = n;
        if (nh != h && kat_gc_drops_n) {
            void (*fn)(void *) = kat_gc_drop_take(p);
            if (fn)
                kat_gc_drop_put(
                    (char *)nh + KAT_GC_HDR, fn);
        }
        kat_gc_insert(nh);
        kat_gc_live_n++;
        kat_gc_live_bytes += n;
        kat_gc_since_n++;
        kat_gc_since_bytes += n;
        kat_gc_unlock();
        return (char *)nh + KAT_GC_HDR;
    }
    kat_gc_unlock();
    void *np = kat_gc_malloc(n);
    if (!np) return NULL;
    memcpy(np, p, (size_t)(old < n ? old : n));
    if (kat_gc_strict) kat_gc_free(p);
    /* #nonstrict: old buffer stays tracked for the collector;
     * an alias header may still point at it. */
    return np;
}

int64_t kat_gc_live(void) { return kat_gc_live_n; }
int64_t kat_alloc_live(void) { return kat_gc_live_n; }
int64_t kat_gc_collections(void) { return kat_gc_collections_n; }
double kat_gc_pause_max_ms(void) { return kat_gc_pause_max; }
double kat_gc_pause_avg_ms(void) {
    return kat_gc_collections_n
               ? kat_gc_pause_total / (double)kat_gc_collections_n
               : 0.0;
}

/* Slice 42: live-socket registry, mirroring the C runtime.
 * A socket handle is a raw i64 fd; without this tcpClose(1)
 * closed stdout and a double-close could close an unrelated
 * fd the OS had since reused the number for. Only sockets Kat
 * created (tcpConnect/tcpListen/tcpAccept/udpBind/udpConnect)
 * are operable; bogus, stdio and already-closed handles are
 * no-ops / default returns in the IR wrappers. Close untracks
 * first, so exactly one close reaches the OS. */
static pthread_mutex_t kat_fd_mu = PTHREAD_MUTEX_INITIALIZER;
static int64_t *kat_fd_slots = NULL;
static size_t kat_fd_cap = 0, kat_fd_n = 0, kat_fd_tombs = 0;
static size_t kat_fd_hash(int64_t fd) {
    uint64_t x = (uint64_t)(fd + 1) * 0x9E3779B97F4A7C15ULL;
    x ^= x >> 29;
    return (size_t)x;
}
static void kat_fd_grow(void) {
    size_t nc = kat_fd_cap ? kat_fd_cap * 2 : 64;
    int64_t *ns = malloc(nc * sizeof(int64_t));
    if (!ns) abort();
    for (size_t i = 0; i < nc; i++) ns[i] = -1;
    for (size_t i = 0; i < kat_fd_cap; i++) {
        int64_t fd = kat_fd_slots[i];
        if (fd < 0) continue;
        size_t j = kat_fd_hash(fd) & (nc - 1);
        while (ns[j] >= 0) j = (j + 1) & (nc - 1);
        ns[j] = fd;
    }
    free(kat_fd_slots);
    kat_fd_slots = ns; kat_fd_cap = nc; kat_fd_tombs = 0;
}
int64_t kat_fd_track(int64_t fd) {
    if (fd < 0) return fd;
    pthread_mutex_lock(&kat_fd_mu);
    if ((kat_fd_n + kat_fd_tombs + 1) * 10 > kat_fd_cap * 7)
        kat_fd_grow();
    size_t j = kat_fd_hash(fd) & (kat_fd_cap - 1);
    size_t first_tomb = (size_t)-1;
    for (;;) {
        int64_t q = kat_fd_slots[j];
        if (q == fd) break;
        if (q == -2 && first_tomb == (size_t)-1) first_tomb = j;
        if (q == -1) {
            size_t at = first_tomb != (size_t)-1 ? first_tomb : j;
            if (first_tomb != (size_t)-1) kat_fd_tombs--;
            kat_fd_slots[at] = fd;
            kat_fd_n++;
            break;
        }
        j = (j + 1) & (kat_fd_cap - 1);
    }
    pthread_mutex_unlock(&kat_fd_mu);
    return fd;
}
int64_t kat_fd_untrack(int64_t fd) {
    int64_t found = 0;
    pthread_mutex_lock(&kat_fd_mu);
    if (fd >= 0 && kat_fd_cap) {
        size_t j = kat_fd_hash(fd) & (kat_fd_cap - 1);
        for (;;) {
            int64_t q = kat_fd_slots[j];
            if (q == -1) break;
            if (q == fd) {
                kat_fd_slots[j] = -2;
                kat_fd_n--; kat_fd_tombs++;
                found = 1;
                break;
            }
            j = (j + 1) & (kat_fd_cap - 1);
        }
    }
    pthread_mutex_unlock(&kat_fd_mu);
    return found;
}
int64_t kat_fd_is_live(int64_t fd) {
    int64_t found = 0;
    pthread_mutex_lock(&kat_fd_mu);
    if (fd >= 0 && kat_fd_cap) {
        size_t j = kat_fd_hash(fd) & (kat_fd_cap - 1);
        for (;;) {
            int64_t q = kat_fd_slots[j];
            if (q == -1) break;
            if (q == fd) { found = 1; break; }
            j = (j + 1) & (kat_fd_cap - 1);
        }
    }
    pthread_mutex_unlock(&kat_fd_mu);
    return found;
}

/* Slice 43: live-child registry, mirroring the C runtime.
 * A pid handle is a raw i64; without this killPid(-1, 9)
 * signalled every process the user owns, killPid(0, sig) the
 * whole process group, killPid(1, sig) init, and a pid above
 * 2^32 truncated onto a real one; waitPid(-1) reaped whichever
 * child exited first, and a reaped pid could be reused by an
 * unrelated process a later killPid then signalled. Only
 * children Kat itself created (fork/spawn) are operable;
 * waitPid/reap untrack what they reap. The atfork child
 * handler clears the inherited set: siblings are not the
 * fork child's children. */
static pthread_mutex_t kat_child_mu = PTHREAD_MUTEX_INITIALIZER;
static int64_t *kat_child_slots = NULL;
static size_t kat_child_cap = 0, kat_child_n = 0, kat_child_tombs = 0;
static size_t kat_child_hash(int64_t pid) {
    uint64_t x = (uint64_t)pid * 0x9E3779B97F4A7C15ULL;
    x ^= x >> 29;
    return (size_t)x;
}
static void kat_child_grow(void) {
    size_t nc = kat_child_cap ? kat_child_cap * 2 : 64;
    int64_t *ns = malloc(nc * sizeof(int64_t));
    if (!ns) abort();
    for (size_t i = 0; i < nc; i++) ns[i] = -1;
    for (size_t i = 0; i < kat_child_cap; i++) {
        int64_t pid = kat_child_slots[i];
        if (pid < 0) continue;
        size_t j = kat_child_hash(pid) & (nc - 1);
        while (ns[j] >= 0) j = (j + 1) & (nc - 1);
        ns[j] = pid;
    }
    free(kat_child_slots);
    kat_child_slots = ns; kat_child_cap = nc; kat_child_tombs = 0;
}
int64_t kat_child_track(int64_t pid) {
    if (pid <= 0) return pid;
    pthread_mutex_lock(&kat_child_mu);
    if ((kat_child_n + kat_child_tombs + 1) * 10 > kat_child_cap * 7)
        kat_child_grow();
    size_t j = kat_child_hash(pid) & (kat_child_cap - 1);
    size_t first_tomb = (size_t)-1;
    for (;;) {
        int64_t q = kat_child_slots[j];
        if (q == pid) break;
        if (q == -2 && first_tomb == (size_t)-1) first_tomb = j;
        if (q == -1) {
            size_t at = first_tomb != (size_t)-1 ? first_tomb : j;
            if (first_tomb != (size_t)-1) kat_child_tombs--;
            kat_child_slots[at] = pid;
            kat_child_n++;
            break;
        }
        j = (j + 1) & (kat_child_cap - 1);
    }
    pthread_mutex_unlock(&kat_child_mu);
    return pid;
}
int64_t kat_child_untrack(int64_t pid) {
    int64_t found = 0;
    pthread_mutex_lock(&kat_child_mu);
    if (pid > 0 && kat_child_cap) {
        size_t j = kat_child_hash(pid) & (kat_child_cap - 1);
        for (;;) {
            int64_t q = kat_child_slots[j];
            if (q == -1) break;
            if (q == pid) {
                kat_child_slots[j] = -2;
                kat_child_n--; kat_child_tombs++;
                found = 1;
                break;
            }
            j = (j + 1) & (kat_child_cap - 1);
        }
    }
    pthread_mutex_unlock(&kat_child_mu);
    return found;
}
int64_t kat_child_is_live(int64_t pid) {
    int64_t found = 0;
    pthread_mutex_lock(&kat_child_mu);
    if (pid > 0 && kat_child_cap) {
        size_t j = kat_child_hash(pid) & (kat_child_cap - 1);
        for (;;) {
            int64_t q = kat_child_slots[j];
            if (q == -1) break;
            if (q == pid) { found = 1; break; }
            j = (j + 1) & (kat_child_cap - 1);
        }
    }
    pthread_mutex_unlock(&kat_child_mu);
    return found;
}
static void kat_child_clear_fork(void) {
    /* Only the forking thread survives in the child. Free the
     * inherited table (orphaning it would leak and, under
     * LeakSanitizer, rewrite the child's exit code) and
     * reinitialize a possibly locked mutex. */
    pthread_mutex_init(&kat_child_mu, NULL);
    free(kat_child_slots);
    kat_child_slots = NULL;
    kat_child_cap = 0; kat_child_n = 0; kat_child_tombs = 0;
}
