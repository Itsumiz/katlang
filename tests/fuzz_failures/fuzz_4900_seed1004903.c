#if defined(__GNUC__) || defined(__clang__)
#define KAT_MAYBE_UNUSED __attribute__((unused))
#else
#define KAT_MAYBE_UNUSED
#endif
#define KAT_GC 0  /* strict: ownership, no GC */

/* ---- Kat runtime: native stdlib, no Python, no interpreter ---- */
#if !defined(KAT_WASM) && !defined(_WIN32)
#define _POSIX_C_SOURCE 200809L
#define _DEFAULT_SOURCE 1
#endif
#ifdef KAT_WASM
typedef __SIZE_TYPE__ size_t;
typedef __INT64_TYPE__ int64_t;
typedef __UINT64_TYPE__ uint64_t;
typedef __UINTPTR_TYPE__ uintptr_t;
typedef unsigned char uint8_t;
#define NULL ((void*)0)
#define true 1
#define false 0
typedef int bool;
#include <stdarg.h>
__attribute__((import_module("env"), import_name("kat_write")))
void kat_host_write(const char* ptr, int len);
static KAT_MAYBE_UNUSED char kat_heap[1<<20];
static KAT_MAYBE_UNUSED size_t kat_heap_used = 0;
typedef struct KatFree { struct KatFree* next; size_t size; } KatFree;
/* Segregated free lists by size class: first-fit over one list is
   quadratic under string churn. */
static KAT_MAYBE_UNUSED const size_t kat_size_classes[] = {
    32, 48, 64, 80, 96, 128, 160, 192, 256, 384, 512, 768, 1024,
    2048, 4096, 8192, 16384, 32768, 65536, 262144 };
#define KAT_NCLASSES (sizeof(kat_size_classes)/sizeof(kat_size_classes[0]))
static KAT_MAYBE_UNUSED KatFree* kat_free_lists[KAT_NCLASSES];
static KAT_MAYBE_UNUSED int kat_class_of(size_t n){
    for (size_t i = 0; i < KAT_NCLASSES; i++)
        if (n <= kat_size_classes[i]) return (int)i;
    return -1;
}
static KAT_MAYBE_UNUSED void* kat_raw_alloc(size_t n){
    int c = kat_class_of(n);
    if (c < 0) {  /* huge: bump only, never reused */
        n = (n + 15) & ~(size_t)15;
        if (kat_heap_used + n > sizeof(kat_heap)) return NULL;
        void* p = kat_heap + kat_heap_used; kat_heap_used += n; return p;
    }
    if (kat_free_lists[c]) {
        KatFree* blk = kat_free_lists[c];
        kat_free_lists[c] = blk->next;
        return blk;
    }
    size_t need = kat_size_classes[c];
    if (kat_heap_used + need > sizeof(kat_heap)) return NULL;
    void* p = kat_heap + kat_heap_used; kat_heap_used += need; return p;
}
static KAT_MAYBE_UNUSED void kat_raw_free(void* p, size_t n){
    int c = kat_class_of(n);
    if (c < 0) return;  /* huge block: leaked until heap reset */
    KatFree* blk = (KatFree*)p; blk->size = kat_size_classes[c];
    blk->next = kat_free_lists[c]; kat_free_lists[c] = blk;
}
static KAT_MAYBE_UNUSED size_t kat_strlen(const char* s){ size_t n=0; while(s[n]) n++; return n; }
/* compiler may synthesize these calls even with -nostdlib */
size_t strlen(const char* s){ return kat_strlen(s); }
void* memcpy(void* d, const void* s, size_t n){
    char* dd=(char*)d; const char* ss=(const char*)s;
    for (size_t i=0;i<n;i++) dd[i]=ss[i]; return d; }
void* memset(void* d, int c, size_t n){
    char* dd=(char*)d; for (size_t i=0;i<n;i++) dd[i]=(char)c; return d; }
static KAT_MAYBE_UNUSED void kat_write_str(const char* s){ kat_host_write(s, (int)kat_strlen(s)); }
#else
#include <stdio.h>
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <stdbool.h>
#include <math.h>
#include <time.h>
#include <setjmp.h>
#include <ctype.h>
#if defined(_WIN32)
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <direct.h>
#include <process.h>
#else
#include <unistd.h>
#include <fcntl.h>
#include <errno.h>
#include <poll.h>
#include <signal.h>
#include <termios.h>
#include <dlfcn.h>
#include <pthread.h>
#include <sys/ioctl.h>
#include <sys/wait.h>
#include <sys/resource.h>
#include <sys/socket.h>
#include <netinet/tcp.h>
#include <netdb.h>
#include <netinet/in.h>
#include <arpa/inet.h>
#endif
static KAT_MAYBE_UNUSED int kat_argc = 0;
static KAT_MAYBE_UNUSED char** kat_argv = NULL;
static KAT_MAYBE_UNUSED void* kat_raw_alloc(size_t n){ void* p = malloc(n); if(!p){ fputs("kat: out of memory\n", stderr); exit(1);} return p; }
static KAT_MAYBE_UNUSED void kat_raw_free(void* p, size_t n){ (void)n; free(p); }
static KAT_MAYBE_UNUSED size_t kat_strlen(const char* s){ return strlen(s); }
static KAT_MAYBE_UNUSED void kat_write_str(const char* s){ fputs(s, stdout); }
/* Line-buffered stdout even to pipes: println is visible immediately
   (servers printing a port, prompts), print fragments coalesce until
   the newline. No fflush-per-write cost. */
__attribute__((constructor)) static void kat_init_io(void){
    setvbuf(stdout, NULL, _IOLBF, 0);
}
#endif
/* ---- memory: #strict = ownership, no GC (allocations never freed by a
   collector; deterministic). #nonstrict = conservative mark-sweep GC.
   Heap objects are strings (concat / strOf / interpolation results);
   literals, structs and arrays are not heap objects. Roots are the C
   stack + registers (native) or linear memory outside the heap (wasm),
   so any live local/temporary/field pointer keeps its string alive.
   Conservative = a stale pointer-shaped word may retain garbage a
   while; it can never free a live string. ---- */
#if KAT_GC
typedef struct KatObj {
    struct KatObj* next; size_t size; int marked; int pad;
} KatObj;
#define KAT_GC_HEADER 24  /* sizeof(KatObj) */
static KAT_MAYBE_UNUSED KatObj* kat_gc_objs = NULL;
static KAT_MAYBE_UNUSED size_t kat_gc_live_bytes = 0, kat_gc_since = 0;
static KAT_MAYBE_UNUSED int64_t kat_gc_live_count = 0, kat_gc_ncollect = 0;
static KAT_MAYBE_UNUSED double kat_gc_pause_max_ms_v = 0, kat_gc_pause_total_ms = 0;
static KAT_MAYBE_UNUSED size_t kat_gc_threshold = 0, kat_gc_base_threshold = 0;
static KAT_MAYBE_UNUSED uintptr_t kat_gc_lo = 0, kat_gc_hi = 0;
void* kat_stack_base = NULL;
static KAT_MAYBE_UNUSED const char** kat_gc_roots[65536];
static KAT_MAYBE_UNUSED int kat_gc_root_n = 0;
static KAT_MAYBE_UNUSED int kat_gc_root_height(void){ return kat_gc_root_n; }
static KAT_MAYBE_UNUSED void kat_gc_root_restore(int h){ kat_gc_root_n = h; }
static KAT_MAYBE_UNUSED void kat_gc_root_add(const char** slot, int frame){
    for (int i = frame; i < kat_gc_root_n; i++)
        if (kat_gc_roots[i] == slot) return;   /* loop decl: once */
    if (kat_gc_root_n < 65536) kat_gc_roots[kat_gc_root_n++] = slot;
}
static KAT_MAYBE_UNUSED void kat_gc_mark_obj(KatObj* o);
/* Sorted-by-address index rebuilt each collection so marking a
   candidate word is a binary search, not a list walk. This matters
   on WASM, where heap addresses are small integers and half the
   words in memory look like heap pointers. */
#define KAT_GC_INDEX_MAX 65536
static KAT_MAYBE_UNUSED KatObj* kat_gc_index[KAT_GC_INDEX_MAX];
static KAT_MAYBE_UNUSED size_t kat_gc_index_n = 0;
static KAT_MAYBE_UNUSED void kat_gc_index_sort(long lo, long hi){
    long i = lo, j = hi;
    uintptr_t pivot = (uintptr_t)kat_gc_index[(lo + hi) / 2];
    while (i <= j) {
        while ((uintptr_t)kat_gc_index[i] < pivot) i++;
        while ((uintptr_t)kat_gc_index[j] > pivot) j--;
        if (i <= j) {
            KatObj* t = kat_gc_index[i];
            kat_gc_index[i] = kat_gc_index[j]; kat_gc_index[j] = t;
            i++; j--;
        }
    }
    if (lo < j) kat_gc_index_sort(lo, j);
    if (i < hi) kat_gc_index_sort(i, hi);
}
static KAT_MAYBE_UNUSED void kat_gc_mark_ptr(uintptr_t cand){
    if (cand < kat_gc_lo || cand >= kat_gc_hi) return;
    if (kat_gc_index_n) {
        size_t lo = 0, hi = kat_gc_index_n;
        while (lo < hi) {
            size_t mid = (lo + hi) / 2;
            uintptr_t payload = (uintptr_t)kat_gc_index[mid] + KAT_GC_HEADER;
            if (payload <= cand) lo = mid + 1; else hi = mid;
        }
        if (lo == 0) return;
        KatObj* o = kat_gc_index[lo - 1];
        uintptr_t payload = (uintptr_t)o + KAT_GC_HEADER;
        if (cand < payload + o->size) kat_gc_mark_obj(o);
        return;
    }
    for (KatObj* o = kat_gc_objs; o; o = o->next) {
        uintptr_t payload = (uintptr_t)o + KAT_GC_HEADER;
        if (cand >= payload && cand < payload + o->size) {
            kat_gc_mark_obj(o); return;
        }
    }
}
static KAT_MAYBE_UNUSED void kat_gc_mark_obj(KatObj* o){
    if (o->marked) return;
    o->marked = 1;
    uintptr_t* words = (uintptr_t*)((char*)o + KAT_GC_HEADER);
    size_t n = o->size / sizeof(uintptr_t);
    for (size_t i = 0; i < n; i++) kat_gc_mark_ptr(words[i]);
}
static KAT_MAYBE_UNUSED void kat_gc_scan(uintptr_t lo, uintptr_t hi){
    if (lo > hi) { uintptr_t t = lo; lo = hi; hi = t; }
    lo &= ~(uintptr_t)(sizeof(uintptr_t) - 1);  /* pointer-aligned words */
    for (uintptr_t a = lo; a + sizeof(uintptr_t) <= hi; a += sizeof(uintptr_t))
        kat_gc_mark_ptr(*(uintptr_t*)a);
}
__attribute__((noinline)) static KAT_MAYBE_UNUSED int64_t kat_gc_collect(void){
#ifndef KAT_WASM
    struct timespec kat_gc_t0, kat_gc_t1;
    clock_gettime(CLOCK_MONOTONIC, &kat_gc_t0);
#endif
    kat_gc_index_n = 0;
    int kat_gc_index_overflow = 0;
    for (KatObj* o = kat_gc_objs; o; o = o->next) {
        o->marked = 0;
        if (kat_gc_index_n < KAT_GC_INDEX_MAX)
            kat_gc_index[kat_gc_index_n++] = o;
        else kat_gc_index_overflow = 1;
    }
    if (kat_gc_index_overflow) kat_gc_index_n = 0;  /* list-walk fallback */
    if (kat_gc_index_n > 1) kat_gc_index_sort(0, (long)kat_gc_index_n - 1);
#ifdef KAT_WASM
    /* WASM locals live outside linear memory, so conservative stack
       scanning cannot see them. Roots are precise instead: codegen
       registers every str local/param/field on a shadow stack, and
       collection runs at statement boundaries (no live temporaries). */
    for (int i = 0; i < kat_gc_root_n; i++)
        if (kat_gc_roots[i]) kat_gc_mark_ptr((uintptr_t)*kat_gc_roots[i]);
#else
    /* Spill callee-saved registers onto the stack so the scan sees
       roots held only in registers. (setjmp is not enough: glibc
       mangles the saved register values in jmp_buf.) */
    volatile char marker = 0;
#if defined(__x86_64__)
    __asm__ volatile("push %%rbx; push %%r12; push %%r13; push %%r14;"
                     "push %%r15" ::: "memory");
    if (kat_stack_base)
        kat_gc_scan((uintptr_t)&marker - 128, (uintptr_t)kat_stack_base);
    __asm__ volatile("pop %%r15; pop %%r14; pop %%r13; pop %%r12;"
                     "pop %%rbx" ::: "memory");
#elif defined(__aarch64__)
    __asm__ volatile("stp x19, x20, [sp, #-16]!; stp x21, x22, [sp, #-16]!;"
                     "stp x23, x24, [sp, #-16]!; stp x25, x26, [sp, #-16]!;"
                     "stp x27, x28, [sp, #-16]!" ::: "memory");
    if (kat_stack_base)
        kat_gc_scan((uintptr_t)&marker - 128, (uintptr_t)kat_stack_base);
    __asm__ volatile("ldp x27, x28, [sp], #16; ldp x25, x26, [sp], #16;"
                     "ldp x23, x24, [sp], #16; ldp x21, x22, [sp], #16;"
                     "ldp x19, x20, [sp], #16" ::: "memory");
#else
    jmp_buf regs; (void)setjmp(regs);
    kat_gc_scan((uintptr_t)&regs, (uintptr_t)&regs + sizeof(regs));
    if (kat_stack_base)
        kat_gc_scan((uintptr_t)&marker, (uintptr_t)kat_stack_base);
#endif
    (void)marker;
#endif
    int64_t freed = 0;
    KatObj** link = &kat_gc_objs;
    kat_gc_live_bytes = 0; kat_gc_live_count = 0;
    kat_gc_lo = ~(uintptr_t)0; kat_gc_hi = 0;
    while (*link) {
        KatObj* o = *link;
        if (!o->marked) {
            *link = o->next; freed++;
            kat_raw_free(o, KAT_GC_HEADER + o->size);
        } else {
            kat_gc_live_bytes += o->size; kat_gc_live_count++;
            if ((uintptr_t)o < kat_gc_lo) kat_gc_lo = (uintptr_t)o;
            uintptr_t end = (uintptr_t)o + KAT_GC_HEADER + o->size;
            if (end > kat_gc_hi) kat_gc_hi = end;
            link = &o->next;
        }
    }
    if (kat_gc_live_count == 0) { kat_gc_lo = 0; kat_gc_hi = 0; }
    kat_gc_ncollect++; kat_gc_since = 0;
#ifndef KAT_WASM
    clock_gettime(CLOCK_MONOTONIC, &kat_gc_t1);
    { double ms = (kat_gc_t1.tv_sec - kat_gc_t0.tv_sec) * 1000.0
                + (kat_gc_t1.tv_nsec - kat_gc_t0.tv_nsec) / 1e6;
      if (ms > kat_gc_pause_max_ms_v) kat_gc_pause_max_ms_v = ms;
      kat_gc_pause_total_ms += ms; }
#endif
    size_t want = kat_gc_live_bytes * 2;
    kat_gc_threshold = want > kat_gc_base_threshold ? want
                                                     : kat_gc_base_threshold;
    return freed;
}
__attribute__((noinline)) static KAT_MAYBE_UNUSED void* kat_alloc(size_t n){
    if (!kat_gc_threshold) {
#ifdef KAT_WASM
        kat_gc_base_threshold = 65536;
#else
        const char* env = getenv("KAT_GC_THRESHOLD");
        long v = env ? atol(env) : 0;
        kat_gc_base_threshold = v > 0 ? (size_t)v : 1048576;  /* 1MiB: fewer, cheaper collections */
#endif
        kat_gc_threshold = kat_gc_base_threshold;
    }
#ifndef KAT_WASM
    if (kat_gc_since > kat_gc_threshold) (void)kat_gc_collect();
#endif
    KatObj* o = (KatObj*)kat_raw_alloc(KAT_GC_HEADER + n);
    if (!o) { (void)kat_gc_collect();
              o = (KatObj*)kat_raw_alloc(KAT_GC_HEADER + n); }
    if (!o) return NULL;
    o->size = n; o->marked = 0; o->next = kat_gc_objs; kat_gc_objs = o;
    kat_gc_since += n; kat_gc_live_count++;
    if ((uintptr_t)o < kat_gc_lo || kat_gc_lo == 0) kat_gc_lo = (uintptr_t)o;
    uintptr_t end = (uintptr_t)o + KAT_GC_HEADER + n;
    if (end > kat_gc_hi) kat_gc_hi = end;
    return (char*)o + KAT_GC_HEADER;
}
static KAT_MAYBE_UNUSED void kat_gc_maybe_collect(void){
    if (!kat_gc_threshold) return;
    if (kat_gc_since > kat_gc_threshold) (void)kat_gc_collect();
}
static KAT_MAYBE_UNUSED int64_t kat_gc_live(void){ return kat_gc_live_count; }
static KAT_MAYBE_UNUSED int64_t kat_gc_collections(void){ return kat_gc_ncollect; }
static KAT_MAYBE_UNUSED double kat_gc_pause_max_ms(void){ return kat_gc_pause_max_ms_v; }
static KAT_MAYBE_UNUSED double kat_gc_pause_avg_ms(void){
    return kat_gc_ncollect ? kat_gc_pause_total_ms / kat_gc_ncollect : 0; }
static KAT_MAYBE_UNUSED void kat_drop_ptr(const void* p){ (void)p; /* GC owns it */ }
static KAT_MAYBE_UNUSED void kat_retain_ptr(const void* p){ (void)p; }
static KAT_MAYBE_UNUSED int64_t kat_alloc_live(void){ return kat_gc_live_count; }
#else
/* #strict RAII registry: every kat_alloc block is registered;
   kat_drop_ptr frees it exactly once and ignores literals, argv/env
   pointers and FFI returns (never registered). This makes drop glue
   safe for borrowed-looking copies: first drop wins, later drops of
   the same pointer are no-ops, so conditional moves cannot
   double-free. Open-addressing table, grows as needed. */
typedef struct { void* ptr; size_t size; int64_t refs; } KatAllocSlot;
static KAT_MAYBE_UNUSED KatAllocSlot* kat_alloc_slots = NULL;
#if !defined(KAT_WASM) && !defined(_WIN32)
static KAT_MAYBE_UNUSED pthread_mutex_t kat_reg_mu = PTHREAD_MUTEX_INITIALIZER;
#define KAT_REG_LOCK() pthread_mutex_lock(&kat_reg_mu)
#define KAT_REG_UNLOCK() pthread_mutex_unlock(&kat_reg_mu)
#elif defined(_WIN32)
static KAT_MAYBE_UNUSED SRWLOCK kat_reg_mu = SRWLOCK_INIT;
#define KAT_REG_LOCK() AcquireSRWLockExclusive(&kat_reg_mu)
#define KAT_REG_UNLOCK() ReleaseSRWLockExclusive(&kat_reg_mu)
#else
#define KAT_REG_LOCK() ((void)0)
#define KAT_REG_UNLOCK() ((void)0)
#endif
static KAT_MAYBE_UNUSED size_t kat_alloc_cap = 0, kat_alloc_n = 0, kat_alloc_tombs = 0;
static KAT_MAYBE_UNUSED int64_t kat_alloc_live_n = 0;
static KAT_MAYBE_UNUSED size_t kat_alloc_hash(void* p){
    uintptr_t x = (uintptr_t)p >> 4;
    x ^= x >> 16; x *= 0x9E3779B97F4A7C15ULL; x ^= x >> 29;
    return (size_t)x;
}
static KAT_MAYBE_UNUSED void kat_alloc_grow(void){
    size_t nc = kat_alloc_cap ? kat_alloc_cap * 2 : 1024;
    KatAllocSlot* ns = (KatAllocSlot*)kat_raw_alloc(nc * sizeof(KatAllocSlot));
    for (size_t i = 0; i < nc; i++){ ns[i].ptr = NULL; ns[i].size = 0; ns[i].refs = 0; }
    for (size_t i = 0; i < kat_alloc_cap; i++){
        void* p = kat_alloc_slots[i].ptr;
        if (!p || p == (void*)1) continue;
        size_t j = kat_alloc_hash(p) & (nc - 1);
        while (ns[j].ptr) j = (j + 1) & (nc - 1);
        ns[j] = kat_alloc_slots[i];
    }
    if (kat_alloc_slots)
        kat_raw_free(kat_alloc_slots, kat_alloc_cap * sizeof(KatAllocSlot));
    kat_alloc_slots = ns; kat_alloc_cap = nc; kat_alloc_tombs = 0;
}
static KAT_MAYBE_UNUSED void kat_alloc_register(void* p, size_t n){
    if (!p) return;
    if ((kat_alloc_n + kat_alloc_tombs + 1) * 10 > kat_alloc_cap * 7)
        kat_alloc_grow();
    size_t j = kat_alloc_hash(p) & (kat_alloc_cap - 1);
    size_t first_tomb = (size_t)-1;
    for (;;){
        void* q = kat_alloc_slots[j].ptr;
        if (q == p){ kat_alloc_slots[j].size = n; return; }
        if (q == (void*)1 && first_tomb == (size_t)-1) first_tomb = j;
        if (!q){
            size_t at = first_tomb != (size_t)-1 ? first_tomb : j;
            if (first_tomb != (size_t)-1) kat_alloc_tombs--;
            kat_alloc_slots[at].ptr = p; kat_alloc_slots[at].size = n;
            kat_alloc_slots[at].refs = 1;
            kat_alloc_n++; kat_alloc_live_n++;
            return;
        }
        j = (j + 1) & (kat_alloc_cap - 1);
    }
}
static KAT_MAYBE_UNUSED int kat_alloc_unregister(void* p, size_t* size_out){
    if (!p || !kat_alloc_cap) return 0;
    size_t j = kat_alloc_hash(p) & (kat_alloc_cap - 1);
    for (;;){
        void* q = kat_alloc_slots[j].ptr;
        if (!q) return 0;
        if (q == p){
            if (size_out) *size_out = kat_alloc_slots[j].size;
            kat_alloc_slots[j].ptr = (void*)1; kat_alloc_slots[j].size = 0;
            kat_alloc_n--; kat_alloc_tombs++; kat_alloc_live_n--;
            return 1;
        }
        j = (j + 1) & (kat_alloc_cap - 1);
    }
}
static KAT_MAYBE_UNUSED void* kat_alloc(size_t n){
    void* p = kat_raw_alloc(n);
    KAT_REG_LOCK();
    kat_alloc_register(p, n);
    KAT_REG_UNLOCK();
    return p;
}
static KAT_MAYBE_UNUSED void kat_retain_ptr(const void* p){
    if (!p) return;
    KAT_REG_LOCK();
    if (kat_alloc_cap){
        size_t j = kat_alloc_hash((void*)p) & (kat_alloc_cap - 1);
        for (;;){
            void* q = kat_alloc_slots[j].ptr;
            if (!q) break;
            if (q == p){ kat_alloc_slots[j].refs++; break; }
            j = (j + 1) & (kat_alloc_cap - 1);
        }
    }
    KAT_REG_UNLOCK();
}
static KAT_MAYBE_UNUSED void kat_drop_ptr(const void* p){
    size_t n = 0;
    int do_free = 0;
    KAT_REG_LOCK();
    if (p && kat_alloc_cap){
        size_t j = kat_alloc_hash((void*)p) & (kat_alloc_cap - 1);
        for (;;){
            void* q = kat_alloc_slots[j].ptr;
            if (!q) break;
            if (q == p){
                if (--kat_alloc_slots[j].refs > 0) break;
                n = kat_alloc_slots[j].size;
                kat_alloc_slots[j].ptr = (void*)1;
                kat_alloc_slots[j].size = 0;
                kat_alloc_slots[j].refs = 0;
                kat_alloc_n--; kat_alloc_tombs++;
                kat_alloc_live_n--; do_free = 1;
                break;
            }
            j = (j + 1) & (kat_alloc_cap - 1);
        }
    }
    KAT_REG_UNLOCK();
    if (do_free) kat_raw_free((void*)p, n);
}
static KAT_MAYBE_UNUSED int64_t kat_alloc_live(void){ return kat_alloc_live_n; }
#endif
static KAT_MAYBE_UNUSED char* kat_cat(const char* a, const char* b){
    size_t la = kat_strlen(a), lb = kat_strlen(b);
    char* out = (char*)kat_alloc(la + lb + 1);
    memcpy(out, a, la);
    memcpy(out + la, b, lb + 1);
    return out;
}
/* Long a+b+c+... chains: ONE allocation, and flat C (nested kat_cat
   calls 2000 deep crash clang itself). */
static KAT_MAYBE_UNUSED char* kat_cat_many(int n, ...){
    va_list ap, aq; va_start(ap, n); va_copy(aq, ap);
    size_t total = 1;
    for (int i = 0; i < n; i++)
        total += kat_strlen(va_arg(ap, const char*));
    va_end(ap);
    char* out = (char*)kat_alloc(total);
    size_t off = 0;
    for (int i = 0; i < n; i++) {
        const char* s = va_arg(aq, const char*);
        size_t l = kat_strlen(s);
        memcpy(out + off, s, l); off += l;
    }
    va_end(aq);
    out[off] = 0;
    return out;
}
/* left side is a string literal: length known at compile time */
static KAT_MAYBE_UNUSED char* kat_cat_lit(const char* a, size_t la, const char* b){
    size_t lb = kat_strlen(b);
    char* out = (char*)kat_alloc(la + lb + 1);
    memcpy(out, a, la);
    memcpy(out + la, b, lb + 1);
    return out;
}
/* "lit" + strOf(v) in ONE allocation, digits written in place */
static KAT_MAYBE_UNUSED char* kat_cat_lit_i64(const char* a, size_t la, int64_t v){
    char tmp[32]; int i = 0;
    uint64_t u = v < 0 ? (uint64_t)(-(v + 1)) + 1 : (uint64_t)v;
    if (u == 0) tmp[i++] = '0';
    while (u) { tmp[i++] = (char)('0' + (u % 10)); u /= 10; }
    size_t digits = (size_t)i + (v < 0 ? 1 : 0);
    char* out = (char*)kat_alloc(la + digits + 1);
    memcpy(out, a, la);
    size_t j = la;
    if (v < 0) out[j++] = '-';
    while (i > 0) out[j++] = tmp[--i];
    out[j] = 0;
    return out;
}
static KAT_MAYBE_UNUSED const char* kat_i64_str(int64_t v){
    char tmp[32]; int i=0, neg=0;
    if (v==0) return "0";
    uint64_t u = v < 0 ? (uint64_t)(-(v + 1)) + 1 : (uint64_t)v;
    if (v<0) neg=1;
    while (u>0){ tmp[i++]=(char)('0'+(u%10)); u/=10; }
    char* out=(char*)kat_alloc((size_t)i+2); int j=0;
    if (neg) out[j++]='-';
    while (i>0) out[j++]=tmp[--i];
    out[j]=0; return out;
}
static KAT_MAYBE_UNUSED const char* kat_f64_str(double v){
#ifdef KAT_WASM
    if (v!=v) return "nan";
    if (v>1e15 || v<-1e15) return kat_i64_str((int64_t)v);
    int neg = v<0; if (neg) v=-v;
    int64_t whole = (int64_t)v;
    double frac = v - (double)whole;
    char fbuf[16]; int fi=0;
    for (int d=0; d<6; d++){ frac*=10; int digit=(int)frac; fbuf[fi++]=(char)('0'+digit); frac-=digit; }
    while (fi>0 && fbuf[fi-1]=='0') fi--;
    fbuf[fi]=0;
    const char* w = kat_i64_str(whole);
    const char* out = neg ? kat_cat("-", w) : w;
    if (fi==0) return kat_cat(out, ".0");
    return kat_cat(kat_cat(out, "."), fbuf);
#else
    char* buf=(char*)kat_alloc(64);
    /* %.17g round-trips; trim to shortest-ish via %g fallback look */
    snprintf(buf, 64, "%.10g", v);
    if (!strchr(buf,'.') && !strchr(buf,'e') && !strchr(buf,'n') && !strchr(buf,'i'))
        strcat(buf, ".0");
    return buf;
#endif
}
static KAT_MAYBE_UNUSED const char* kat_bool_str(bool v){ return v ? "true" : "false"; }
static KAT_MAYBE_UNUSED void kat_print_i64(int64_t v){
    char buf[32]; int i = 31; buf[i] = 0;
    uint64_t u = v < 0 ? (uint64_t)(-(v + 1)) + 1 : (uint64_t)v;
    if (u == 0) buf[--i] = '0';
    while (u) { buf[--i] = (char)('0' + (u % 10)); u /= 10; }
    if (v < 0) buf[--i] = '-';
    kat_write_str(buf + i);
}
static KAT_MAYBE_UNUSED void kat_print_f64(double v){
#ifdef KAT_WASM
    kat_write_str(kat_f64_str(v));
#else
    char buf[64];
    snprintf(buf, sizeof buf, "%.10g", v);
    if (!strchr(buf,'.') && !strchr(buf,'e') && !strchr(buf,'n') && !strchr(buf,'i'))
        strcat(buf, ".0");
    kat_write_str(buf);
#endif
}
static KAT_MAYBE_UNUSED void kat_print_bool(bool v){ kat_write_str(kat_bool_str(v)); }
static KAT_MAYBE_UNUSED void kat_print_str(const char* v){ kat_write_str(v); }
/* println is one atomic line across threads: value+newline under the
   stream lock, else spawn/parallel output interleaves mid-line.
   print stays unlocked fragments. WASM is single-threaded. */
static KAT_MAYBE_UNUSED void kat_out_lock(void){
#if defined(KAT_WASM)
#elif defined(_WIN32)
    _lock_file(stdout);
#else
    flockfile(stdout);
#endif
}
static KAT_MAYBE_UNUSED void kat_out_unlock(void){
#if defined(KAT_WASM)
#elif defined(_WIN32)
    _unlock_file(stdout);
#else
    funlockfile(stdout);
#endif
}
static KAT_MAYBE_UNUSED void kat_println_i64(int64_t v){
    kat_out_lock(); kat_print_i64(v); kat_write_str("\n");
    kat_out_unlock();
}
static KAT_MAYBE_UNUSED void kat_println_f64(double v){
    kat_out_lock(); kat_print_f64(v); kat_write_str("\n");
    kat_out_unlock();
}
static KAT_MAYBE_UNUSED void kat_println_bool(bool v){
    kat_out_lock(); kat_print_bool(v); kat_write_str("\n");
    kat_out_unlock();
}
static KAT_MAYBE_UNUSED void kat_println_str(const char* v){
    kat_out_lock(); kat_print_str(v); kat_write_str("\n");
    kat_out_unlock();
}
static KAT_MAYBE_UNUSED int kat_strcmp(const char* a, const char* b){
    size_t i=0; while(a[i] && a[i]==b[i]) i++;
    return (int)(unsigned char)a[i] - (int)(unsigned char)b[i];
}
/* Map<K,V> hashing: FNV-1a for str, splitmix64 finalizer for i64. */
static KAT_MAYBE_UNUSED uint64_t kat_hash_str(const char* s){
    uint64_t h = 1469598103934665603ULL;
    while (*s) { h ^= (unsigned char)*s++; h *= 1099511628211ULL; }
    return h;
}
static KAT_MAYBE_UNUSED uint64_t kat_hash_i64(int64_t v){
    uint64_t h = (uint64_t)v + 0x9e3779b97f4a7c15ULL;
    h = (h ^ (h >> 30)) * 0xbf58476d1ce4e5b9ULL;
    h = (h ^ (h >> 27)) * 0x94d049bb133111ebULL;
    return h ^ (h >> 31);
}
#ifdef KAT_WASM
static KAT_MAYBE_UNUSED double kat_sqrt(double v){ return __builtin_sqrt(v); }
#else
static KAT_MAYBE_UNUSED double kat_sqrt(double v){ return sqrt(v); }
#endif
static KAT_MAYBE_UNUSED double kat_fabs(double v){ return v < 0 ? -v : v; }
/* floor/ceil/trunc are single instructions on WASM (f64.floor etc.)
   and libm/instructions natively via the clang builtins. round is
   half-away-from-zero (C round semantics) on every target: WASM's
   f64.nearest is banker's rounding, so it is built from trunc. */
static KAT_MAYBE_UNUSED double kat_floor(double v){ return __builtin_floor(v); }
static KAT_MAYBE_UNUSED double kat_ceil(double v){ return __builtin_ceil(v); }
static KAT_MAYBE_UNUSED double kat_trunc(double v){ return __builtin_trunc(v); }
static KAT_MAYBE_UNUSED double kat_round(double v){
    double t = __builtin_trunc(v), d = v - t;
    if (d >= 0.5) return t + 1;
    if (d <= -0.5) return t - 1;
    return t; /* NaN and huge/integral values pass through */
}
/* f64 -> i64 saturates (Rust `as` semantics): NaN is 0, values at or
   past the i64 range clamp to INT64_MIN/MAX, the rest truncate
   toward zero. Never UB, never a trap. */
static KAT_MAYBE_UNUSED int64_t kat_to_i64(double v){
    if (v != v) return 0;
    if (v >= 9223372036854775808.0) return 9223372036854775807LL;
    if (v <= -9223372036854775808.0) return -9223372036854775807LL - 1;
    return (int64_t)v;
}
static KAT_MAYBE_UNUSED int64_t kat_min_i64(int64_t a, int64_t b){ return a < b ? a : b; }
static KAT_MAYBE_UNUSED int64_t kat_max_i64(int64_t a, int64_t b){ return a > b ? a : b; }
/* NaN propagates (like WASM f64.min/max), unlike C fmin/fmax. */
static KAT_MAYBE_UNUSED double kat_min_f64(double a, double b){
    if (a != a) return a;
    if (b != b) return b;
    return a < b ? a : b;
}
static KAT_MAYBE_UNUSED double kat_max_f64(double a, double b){
    if (a != a) return a;
    if (b != b) return b;
    return a > b ? a : b;
}
static KAT_MAYBE_UNUSED int64_t kat_llabs(int64_t v){
    return v < 0 ? (int64_t)((uint64_t)(-(v + 1)) + 1) : v;
}
/* ---- defined arithmetic + runtime safety ----
   i64 + - * and unary - wrap modulo 2^64 (computed in uint64_t, so no
   signed-overflow UB for the C compiler to exploit; same instructions,
   no speed cost). Division/modulo by zero, INT64_MIN / -1, and array
   indices out of bounds panic: message, exit 101 (trap on WASM) —
   never SIGFPE, never an out-of-bounds read/write. f64 keeps IEEE
   semantics (1.0/0.0 is inf). */
__attribute__((noreturn)) KAT_MAYBE_UNUSED static void kat_panic_at(
        const char* msg, const char* file, int line){
#ifdef KAT_WASM
    kat_write_str("kat: panic: "); kat_write_str(file);
    kat_write_str(":"); kat_write_str(kat_i64_str(line));
    kat_write_str(": "); kat_write_str(msg);
    kat_write_str("\n"); __builtin_trap();
#else
    fprintf(stderr, "kat: panic: %s:%d: %s\n", file, line, msg);
    fflush(stderr); exit(101);
#endif
}
__attribute__((noreturn)) KAT_MAYBE_UNUSED static void kat_panic(const char* msg){
#ifdef KAT_WASM
    kat_write_str("kat: panic: "); kat_write_str(msg);
    kat_write_str("\n"); __builtin_trap();
#else
    fprintf(stderr, "kat: panic: %s\n", msg);
    fflush(stderr); exit(101);
#endif
}
/* assert(cond[, msg]): msg is NULL when omitted. The message
   expression is only evaluated on failure (codegen emits a ternary),
   so assert(x > 0, "bad {x}") costs nothing when x is fine. */
static KAT_MAYBE_UNUSED void kat_assert_fail(int64_t line, const char* msg){
#ifdef KAT_WASM
    kat_write_str("kat: panic: assertion failed at line ");
    kat_write_str(kat_i64_str(line));
    if (msg) { kat_write_str(": "); kat_write_str(msg); }
    kat_write_str("\n"); __builtin_trap();
#else
    fprintf(stderr, "kat: panic: assertion failed at line %lld%s%s\n",
            (long long)line, msg ? ": " : "", msg ? msg : "");
    fflush(stderr); exit(101);
#endif
}
static KAT_MAYBE_UNUSED int64_t kat_from_u64(uint64_t u){
    int64_t v; memcpy(&v, &u, sizeof v); return v;
}
static KAT_MAYBE_UNUSED int64_t kat_add_i64(int64_t a, int64_t b){
    return kat_from_u64((uint64_t)a + (uint64_t)b);
}
static KAT_MAYBE_UNUSED int64_t kat_sub_i64(int64_t a, int64_t b){
    return kat_from_u64((uint64_t)a - (uint64_t)b);
}
static KAT_MAYBE_UNUSED int64_t kat_mul_i64(int64_t a, int64_t b){
    return kat_from_u64((uint64_t)a * (uint64_t)b);
}
static KAT_MAYBE_UNUSED int64_t kat_neg_i64(int64_t a){
    return kat_from_u64(0 - (uint64_t)a);
}
static KAT_MAYBE_UNUSED int64_t kat_div_i64(int64_t a, int64_t b){
    if (b == 0) kat_panic("division by zero");
    if (a == (-9223372036854775807LL - 1) && b == -1)
        kat_panic("division overflow: INT64_MIN / -1");
    return a / b;
}
static KAT_MAYBE_UNUSED int64_t kat_mod_i64(int64_t a, int64_t b){
    if (b == 0) kat_panic("modulo by zero");
    if (a == (-9223372036854775807LL - 1) && b == -1)
        kat_panic("modulo overflow: INT64_MIN % -1");
    return a % b;
}
/* ---- threads + channels (Go-like, Kat-flavoured) ----
   spawn runs a closure on a new OS thread (detached). Chan<T> is a
   shared handle: send/recv block, close wakes everyone, iterating
   a Chan drains it until closed+empty. Unbuffered chan<T>() is a
   rendezvous; chan<T>(n) buffers n values.
   WASM is single-threaded: spawn runs inline and a channel op that
   would block panics (use buffered channels there). */
#if !defined(KAT_WASM) && !defined(_WIN32)
#include <pthread.h>
#endif
typedef struct KatChan {
#if defined(KAT_WASM)
    int kat_dummy;
#elif defined(_WIN32)
    CRITICAL_SECTION mu;
    CONDITION_VARIABLE ne, nf;
#else
    pthread_mutex_t mu;
    pthread_cond_t ne, nf;
#endif
    char* buf;
    int64_t cap, head, len, elem;
    bool closed;
} KatChan;
static KAT_MAYBE_UNUSED void kat_chan_lock(KatChan* c){
#ifdef KAT_WASM
    (void)c;
#elif defined(_WIN32)
    EnterCriticalSection(&c->mu);
#else
    pthread_mutex_lock(&c->mu);
#endif
}
static KAT_MAYBE_UNUSED void kat_chan_unlock(KatChan* c){
#ifdef KAT_WASM
    (void)c;
#elif defined(_WIN32)
    LeaveCriticalSection(&c->mu);
#else
    pthread_mutex_unlock(&c->mu);
#endif
}
static KAT_MAYBE_UNUSED void kat_chan_wait_ne(KatChan* c){
#ifdef KAT_WASM
    (void)c;
    kat_panic("channel would block on WASM (single thread): use a buffered chan<T>(n)");
#elif defined(_WIN32)
    SleepConditionVariableCS(&c->ne, &c->mu, INFINITE);
#else
    pthread_cond_wait(&c->ne, &c->mu);
#endif
}
static KAT_MAYBE_UNUSED void kat_chan_wait_nf(KatChan* c){
#ifdef KAT_WASM
    (void)c;
    kat_panic("channel would block on WASM (single thread): use a buffered chan<T>(n)");
#elif defined(_WIN32)
    SleepConditionVariableCS(&c->nf, &c->mu, INFINITE);
#else
    pthread_cond_wait(&c->nf, &c->mu);
#endif
}
static KAT_MAYBE_UNUSED void kat_chan_wake(KatChan* c){
#ifdef KAT_WASM
    (void)c;
#elif defined(_WIN32)
    WakeAllConditionVariable(&c->ne);
    WakeAllConditionVariable(&c->nf);
#else
    pthread_cond_broadcast(&c->ne);
    pthread_cond_broadcast(&c->nf);
#endif
}
static KAT_MAYBE_UNUSED KatChan* kat_chan_new(int64_t elem, int64_t cap){
    if (cap < 0) kat_panic("chan capacity cannot be negative");
    KatChan* c = (KatChan*)kat_raw_alloc(sizeof(KatChan));
    memset(c, 0, sizeof(KatChan));
#if defined(_WIN32) && !defined(KAT_WASM)
    InitializeCriticalSection(&c->mu);
    InitializeConditionVariable(&c->ne);
    InitializeConditionVariable(&c->nf);
#elif !defined(KAT_WASM)
    pthread_mutex_init(&c->mu, NULL);
    pthread_cond_init(&c->ne, NULL);
    pthread_cond_init(&c->nf, NULL);
#endif
    c->elem = elem;
    c->cap = cap;
    int64_t slots = cap > 0 ? cap : 1;
    c->buf = (char*)kat_raw_alloc((size_t)(slots * elem));
    return c;
}
static KAT_MAYBE_UNUSED void kat_chan_send(KatChan* c, const void* val){
    kat_chan_lock(c);
    if (c->closed) { kat_chan_unlock(c); kat_panic("send on closed channel"); }
    if (c->cap == 0) {
        while (c->len > 0 && !c->closed) kat_chan_wait_nf(c);
        if (c->closed) { kat_chan_unlock(c); kat_panic("send on closed channel"); }
        memcpy(c->buf, val, (size_t)c->elem);
        c->len = 1;
        kat_chan_wake(c);
        while (c->len > 0 && !c->closed) kat_chan_wait_nf(c);
        kat_chan_unlock(c);
        return;
    }
    while (c->len >= c->cap && !c->closed) kat_chan_wait_nf(c);
    if (c->closed) { kat_chan_unlock(c); kat_panic("send on closed channel"); }
    int64_t tail = (c->head + c->len) % c->cap;
    memcpy(c->buf + tail * c->elem, val, (size_t)c->elem);
    c->len++;
    kat_chan_wake(c);
    kat_chan_unlock(c);
}
/* returns false when closed and drained */
static KAT_MAYBE_UNUSED bool kat_chan_recv(KatChan* c, void* out){
    kat_chan_lock(c);
    while (c->len == 0 && !c->closed) kat_chan_wait_ne(c);
    if (c->len == 0) { kat_chan_unlock(c); return false; }
    if (c->cap == 0) {
        memcpy(out, c->buf, (size_t)c->elem);
        c->len = 0;
    } else {
        memcpy(out, c->buf + c->head * c->elem, (size_t)c->elem);
        c->head = (c->head + 1) % c->cap;
        c->len--;
    }
    kat_chan_wake(c);
    kat_chan_unlock(c);
    return true;
}
/* Portable sort (WASM runtime has no qsort): shell sort, cmp like qsort. */
static KAT_MAYBE_UNUSED void kat_coll_sort(void* data, int64_t len, size_t esz,
                          int (*cmp)(const void*, const void*)){
    char* d = (char*)data;
    char tmp[64];
    if (esz > sizeof tmp) return; /* sort elems are scalar/str */
    for (int64_t gap = len / 2; gap > 0; gap /= 2)
        for (int64_t i = gap; i < len; i++) {
            memcpy(tmp, d + i * (int64_t)esz, esz);
            int64_t j = i;
            while (j >= gap && cmp(d + (j - gap) * (int64_t)esz, tmp) > 0) {
                memcpy(d + j * (int64_t)esz, d + (j - gap) * (int64_t)esz, esz);
                j -= gap;
            }
            memcpy(d + j * (int64_t)esz, tmp, esz);
        }
}
static KAT_MAYBE_UNUSED bool kat_chan_try_recv(KatChan* c, void* out){
    kat_chan_lock(c);
    if (c->len == 0) { kat_chan_unlock(c); return false; }
    if (c->cap == 0) {
        memcpy(out, c->buf, (size_t)c->elem);
        c->len = 0;
    } else {
        memcpy(out, c->buf + c->head * c->elem, (size_t)c->elem);
        c->head = (c->head + 1) % c->cap;
        c->len--;
    }
    kat_chan_wake(c);
    kat_chan_unlock(c);
    return true;
}
static KAT_MAYBE_UNUSED bool kat_chan_is_closed_drained(KatChan* c){
    kat_chan_lock(c);
    bool r = c->closed && c->len == 0;
    kat_chan_unlock(c);
    return r;
}
static KAT_MAYBE_UNUSED void kat_chan_close(KatChan* c){
    kat_chan_lock(c);
    c->closed = true;
    kat_chan_wake(c);
    kat_chan_unlock(c);
}
static KAT_MAYBE_UNUSED int64_t kat_chan_len(KatChan* c){
    kat_chan_lock(c);
    int64_t n = c->len;
    kat_chan_unlock(c);
    return n;
}
typedef struct KatSpawn { void* fn; void* env; } KatSpawn;
typedef struct { void* impl; } KatMutexHandle;
#if !defined(KAT_WASM) && !defined(_WIN32)
typedef struct { pthread_mutex_t mu; void* data; } KatMutexImpl;
static KAT_MAYBE_UNUSED void* kat_mutex_new(size_t n, const void* init){
    KatMutexImpl* m = (KatMutexImpl*)kat_alloc(sizeof(KatMutexImpl));
    pthread_mutex_init(&m->mu, NULL);
    m->data = kat_alloc(n);
    memcpy(m->data, init, n);
    return m;
}
static KAT_MAYBE_UNUSED void kat_mutex_lock(void* p){
    pthread_mutex_lock(&((KatMutexImpl*)p)->mu); }
static KAT_MAYBE_UNUSED void kat_mutex_unlock(void* p){
    pthread_mutex_unlock(&((KatMutexImpl*)p)->mu); }
static KAT_MAYBE_UNUSED void* kat_mutex_data(void* p){ return ((KatMutexImpl*)p)->data; }
#elif defined(_WIN32)
typedef struct { SRWLOCK mu; void* data; } KatMutexImpl;
static KAT_MAYBE_UNUSED void* kat_mutex_new(size_t n, const void* init){
    KatMutexImpl* m = (KatMutexImpl*)kat_alloc(sizeof(KatMutexImpl));
    InitializeSRWLock(&m->mu);
    m->data = kat_alloc(n);
    memcpy(m->data, init, n);
    return m;
}
static KAT_MAYBE_UNUSED void kat_mutex_lock(void* p){
    AcquireSRWLockExclusive(&((KatMutexImpl*)p)->mu); }
static KAT_MAYBE_UNUSED void kat_mutex_unlock(void* p){
    ReleaseSRWLockExclusive(&((KatMutexImpl*)p)->mu); }
static KAT_MAYBE_UNUSED void* kat_mutex_data(void* p){ return ((KatMutexImpl*)p)->data; }
#else
typedef struct { void* data; } KatMutexImpl;
static KAT_MAYBE_UNUSED void* kat_mutex_new(size_t n, const void* init){
    KatMutexImpl* m = (KatMutexImpl*)kat_alloc(sizeof(KatMutexImpl));
    m->data = kat_alloc(n);
    memcpy(m->data, init, n);
    return m;
}
static KAT_MAYBE_UNUSED void kat_mutex_lock(void* p){ (void)p; }
static KAT_MAYBE_UNUSED void kat_mutex_unlock(void* p){ (void)p; }
static KAT_MAYBE_UNUSED void* kat_mutex_data(void* p){ return ((KatMutexImpl*)p)->data; }
#endif
#if !defined(KAT_WASM) && !defined(_WIN32)
typedef struct { pthread_rwlock_t rw; void* data; } KatRwImpl;
static KAT_MAYBE_UNUSED void* kat_rwlock_new(size_t n, const void* init){
    KatRwImpl* m = (KatRwImpl*)kat_alloc(sizeof(KatRwImpl));
    pthread_rwlock_init(&m->rw, NULL);
    m->data = kat_alloc(n); memcpy(m->data, init, n); return m;
}
static KAT_MAYBE_UNUSED void kat_rwlock_read(void* p){
    pthread_rwlock_rdlock(&((KatRwImpl*)p)->rw); }
static KAT_MAYBE_UNUSED void kat_rwlock_write(void* p){
    pthread_rwlock_wrlock(&((KatRwImpl*)p)->rw); }
static KAT_MAYBE_UNUSED void kat_rwlock_unlock(void* p){
    pthread_rwlock_unlock(&((KatRwImpl*)p)->rw); }
static KAT_MAYBE_UNUSED void* kat_rwlock_data(void* p){ return ((KatRwImpl*)p)->data; }
#elif defined(_WIN32)
typedef struct { SRWLOCK rw; void* data; } KatRwImpl;
static KAT_MAYBE_UNUSED void* kat_rwlock_new(size_t n, const void* init){
    KatRwImpl* m = (KatRwImpl*)kat_alloc(sizeof(KatRwImpl));
    InitializeSRWLock(&m->rw);
    m->data = kat_alloc(n); memcpy(m->data, init, n); return m;
}
static KAT_MAYBE_UNUSED void kat_rwlock_read(void* p){
    AcquireSRWLockShared(&((KatRwImpl*)p)->rw); }
static KAT_MAYBE_UNUSED void kat_rwlock_write(void* p){
    AcquireSRWLockExclusive(&((KatRwImpl*)p)->rw); }
static KAT_MAYBE_UNUSED void kat_rwlock_unlock(void* p){ (void)p; }
static KAT_MAYBE_UNUSED void* kat_rwlock_data(void* p){ return ((KatRwImpl*)p)->data; }
#else
typedef struct { void* data; } KatRwImpl;
static KAT_MAYBE_UNUSED void* kat_rwlock_new(size_t n, const void* init){
    KatRwImpl* m = (KatRwImpl*)kat_alloc(sizeof(KatRwImpl));
    m->data = kat_alloc(n); memcpy(m->data, init, n); return m;
}
static KAT_MAYBE_UNUSED void kat_rwlock_read(void* p){ (void)p; }
static KAT_MAYBE_UNUSED void kat_rwlock_write(void* p){ (void)p; }
static KAT_MAYBE_UNUSED void kat_rwlock_unlock(void* p){ (void)p; }
static KAT_MAYBE_UNUSED void* kat_rwlock_data(void* p){ return ((KatRwImpl*)p)->data; }
#endif
#if defined(_WIN32) && !defined(KAT_WASM)
static KAT_MAYBE_UNUSED unsigned __stdcall kat_spawn_entry(void* p){
    KatSpawn s = *(KatSpawn*)p;
    kat_raw_free(p, sizeof(KatSpawn));
    ((void (*)(void*))s.fn)(s.env);
    return 0;
}
#elif !defined(KAT_WASM)
static KAT_MAYBE_UNUSED void* kat_spawn_entry(void* p){
    KatSpawn s = *(KatSpawn*)p;
    kat_raw_free(p, sizeof(KatSpawn));
    ((void (*)(void*))s.fn)(s.env);
    return NULL;
}
#endif
static KAT_MAYBE_UNUSED void kat_spawn_thread(void* fn, void* env){
#ifdef KAT_WASM
    ((void (*)(void*))fn)(env);  /* single thread: run inline */
#elif defined(_WIN32)
    KatSpawn* s = (KatSpawn*)kat_raw_alloc(sizeof(KatSpawn));
    s->fn = fn; s->env = env;
    uintptr_t h = _beginthreadex(NULL, 0, kat_spawn_entry, s, 0, NULL);
    if (!h) kat_panic("could not spawn thread");
    CloseHandle((HANDLE)h);
#else
    KatSpawn* s = (KatSpawn*)kat_raw_alloc(sizeof(KatSpawn));
    s->fn = fn; s->env = env;
    pthread_t th;
    if (pthread_create(&th, NULL, kat_spawn_entry, s) != 0)
        kat_panic("could not spawn thread");
    pthread_detach(th);
#endif
}
static KAT_MAYBE_UNUSED void kat_sleep_1ms(void){
#ifdef KAT_WASM
#elif defined(_WIN32)
    Sleep(1);
#else
    struct timespec ts; ts.tv_sec = 0; ts.tv_nsec = 1000000;
    nanosleep(&ts, NULL);
#endif
}
static KAT_MAYBE_UNUSED int64_t kat_check_index(int64_t i, int64_t n){
    if (i < 0 || i >= n){
#ifdef KAT_WASM
        kat_write_str("kat: panic: index ");
        kat_write_str(kat_i64_str(i));
        kat_write_str(" out of bounds for array of length ");
        kat_write_str(kat_i64_str(n));
        kat_write_str("\n"); __builtin_trap();
#else
        fprintf(stderr, "kat: panic: index %lld out of bounds for "
                "array of length %lld\n", (long long)i, (long long)n);
        fflush(stderr); exit(101);
#endif
    }
    return i;
}
/* Bitwise ops on i64 two's-complement bits (via uint64_t, so no
   implementation-defined signed behaviour). Shifts: count must be
   0..=63, else panic like division by zero — never C UB. >> is
   arithmetic (sign-extending); << wraps modulo 2^64. */
static KAT_MAYBE_UNUSED int64_t kat_and_i64(int64_t a, int64_t b){
    return kat_from_u64((uint64_t)a & (uint64_t)b);
}
static KAT_MAYBE_UNUSED int64_t kat_or_i64(int64_t a, int64_t b){
    return kat_from_u64((uint64_t)a | (uint64_t)b);
}
static KAT_MAYBE_UNUSED int64_t kat_xor_i64(int64_t a, int64_t b){
    return kat_from_u64((uint64_t)a ^ (uint64_t)b);
}
static KAT_MAYBE_UNUSED int64_t kat_not_i64(int64_t a){
    return kat_from_u64(~(uint64_t)a);
}
static KAT_MAYBE_UNUSED int64_t kat_shl_i64(int64_t a, int64_t n){
    if (n < 0 || n > 63) kat_panic("shift count out of range (0..=63)");
    return kat_from_u64((uint64_t)a << (unsigned)n);
}
static KAT_MAYBE_UNUSED int64_t kat_shr_i64(int64_t a, int64_t n){
    if (n < 0 || n > 63) kat_panic("shift count out of range (0..=63)");
    if (a >= 0) return a >> (unsigned)n;
    return kat_from_u64(0 - ((uint64_t)(-(a + 1)) >> (unsigned)n) - 1);
}
static KAT_MAYBE_UNUSED void kat_add_assign_i64(int64_t* p, int64_t v){ *p = kat_add_i64(*p, v); }
static KAT_MAYBE_UNUSED void kat_sub_assign_i64(int64_t* p, int64_t v){ *p = kat_sub_i64(*p, v); }
static KAT_MAYBE_UNUSED void kat_mul_assign_i64(int64_t* p, int64_t v){ *p = kat_mul_i64(*p, v); }
static KAT_MAYBE_UNUSED void kat_div_assign_i64(int64_t* p, int64_t v){ *p = kat_div_i64(*p, v); }
static KAT_MAYBE_UNUSED void kat_mod_assign_i64(int64_t* p, int64_t v){ *p = kat_mod_i64(*p, v); }
static KAT_MAYBE_UNUSED void kat_and_assign_i64(int64_t* p, int64_t v){ *p = kat_and_i64(*p, v); }
static KAT_MAYBE_UNUSED void kat_or_assign_i64(int64_t* p, int64_t v){ *p = kat_or_i64(*p, v); }
static KAT_MAYBE_UNUSED void kat_xor_assign_i64(int64_t* p, int64_t v){ *p = kat_xor_i64(*p, v); }
static KAT_MAYBE_UNUSED void kat_shl_assign_i64(int64_t* p, int64_t v){ *p = kat_shl_i64(*p, v); }
static KAT_MAYBE_UNUSED void kat_shr_assign_i64(int64_t* p, int64_t v){ *p = kat_shr_i64(*p, v); }

/* ---- native stdlib (OS APIs) ---- */
#ifdef KAT_WASM
/* WASM: no OS. Safe stubs so programs still compile/run; host IO is
   limited to kat_write. Real WASI support is roadmap. */
static KAT_MAYBE_UNUSED int64_t kat_os_arg_count(void){ return 0; }
static KAT_MAYBE_UNUSED const char* kat_os_arg(int64_t i){ (void)i; return ""; }
static KAT_MAYBE_UNUSED const char* kat_os_env_get(const char* n){ (void)n; return ""; }
static KAT_MAYBE_UNUSED bool kat_os_env_has(const char* n){ (void)n; return false; }
static KAT_MAYBE_UNUSED bool kat_os_env_set(const char* n, const char* v){ (void)n; (void)v; return false; }
static KAT_MAYBE_UNUSED const char* kat_os_cwd(void){ return ""; }
static KAT_MAYBE_UNUSED int64_t kat_os_pid(void){ return 0; }
static KAT_MAYBE_UNUSED const char* kat_os_os_name(void){ return "wasm"; }
static KAT_MAYBE_UNUSED void kat_os_exit(int64_t c){ (void)c; __builtin_trap(); }
static KAT_MAYBE_UNUSED int64_t kat_os_exec(const char* c){ (void)c; return -1; }
static KAT_MAYBE_UNUSED const char* kat_os_read_file(const char* p){ (void)p; return ""; }
static KAT_MAYBE_UNUSED bool kat_os_write_file(const char* p, const char* d){ (void)p; (void)d; return false; }
static KAT_MAYBE_UNUSED bool kat_os_append_file(const char* p, const char* d){ (void)p; (void)d; return false; }
static KAT_MAYBE_UNUSED bool kat_os_file_exists(const char* p){ (void)p; return false; }
static KAT_MAYBE_UNUSED bool kat_os_delete_file(const char* p){ (void)p; return false; }
static KAT_MAYBE_UNUSED const char* kat_os_read_line(void){ return ""; }
static KAT_MAYBE_UNUSED const char* kat_os_input(const char* prompt){ kat_write_str(prompt); return ""; }
static KAT_MAYBE_UNUSED const char* kat_os_date_str(int64_t ms){ (void)ms; return "1970-01-01"; }
static KAT_MAYBE_UNUSED const char* kat_os_time_str(int64_t ms){ (void)ms; return "00:00:00"; }
static KAT_MAYBE_UNUSED void kat_os_eprint(const char* s){ kat_write_str(s); }
static KAT_MAYBE_UNUSED void kat_os_eprintln(const char* s){ kat_write_str(s); kat_write_str("\n"); }
static KAT_MAYBE_UNUSED int64_t kat_os_now_ms(void){ return 0; }
static KAT_MAYBE_UNUSED int64_t kat_os_monotonic_ms(void){ return 0; }
static KAT_MAYBE_UNUSED void kat_os_sleep_ms(int64_t ms){ (void)ms; }
static KAT_MAYBE_UNUSED void kat_os_sleep(int64_t ms){ (void)ms; }
static KAT_MAYBE_UNUSED int64_t kat_os_random_i64(int64_t lo, int64_t hi){ return lo<=hi?lo:hi; }
static KAT_MAYBE_UNUSED int64_t kat_os_tcp_connect(const char* h, int64_t p){ (void)h; (void)p; return -1; }
static KAT_MAYBE_UNUSED int64_t kat_os_tcp_listen(int64_t p){ (void)p; return -1; }
static KAT_MAYBE_UNUSED int64_t kat_os_tcp_accept(int64_t fd){ (void)fd; return -1; }
static KAT_MAYBE_UNUSED int64_t kat_os_tcp_port(int64_t fd){ (void)fd; return -1; }
static KAT_MAYBE_UNUSED bool kat_os_tcp_send(int64_t fd, const char* d){ (void)fd; (void)d; return false; }
static KAT_MAYBE_UNUSED const char* kat_os_tcp_recv(int64_t fd, int64_t n){ (void)fd; (void)n; return ""; }
static KAT_MAYBE_UNUSED void kat_os_tcp_close(int64_t fd){ (void)fd; }
static KAT_MAYBE_UNUSED const char* kat_os_https_request(const char* a, const char* b,
    const char* c, const char* d, const char* e){
    (void)a; (void)b; (void)c; (void)d; (void)e; return ""; }
static KAT_MAYBE_UNUSED int64_t kat_os_buf_new(int64_t c){ (void)c; return -1; }
static KAT_MAYBE_UNUSED void kat_os_buf_free(int64_t h){ (void)h; }
static KAT_MAYBE_UNUSED int64_t kat_os_buf_cap(int64_t h){ (void)h; return 0; }
static KAT_MAYBE_UNUSED int64_t kat_os_buf_get(int64_t h, int64_t i){ (void)h; (void)i; return 0; }
static KAT_MAYBE_UNUSED void kat_os_buf_set(int64_t h, int64_t i, int64_t v){ (void)h; (void)i; (void)v; }
static KAT_MAYBE_UNUSED int64_t kat_os_buf_recv(int64_t fd, int64_t h){ (void)fd; (void)h; return -1; }
static KAT_MAYBE_UNUSED int64_t kat_os_buf_load_file(const char* p){ (void)p; return -1; }
static KAT_MAYBE_UNUSED bool kat_os_buf_save_file(int64_t h, const char* p, int64_t n){ (void)h; (void)p; (void)n; return false; }
static KAT_MAYBE_UNUSED int64_t kat_os_buf_zlib_decompress(int64_t a, int64_t b, int64_t c, int64_t d){ (void)a; (void)b; (void)c; (void)d; return -1; }
static KAT_MAYBE_UNUSED int64_t kat_os_buf_zlib_compress(int64_t a, int64_t b, int64_t c){ (void)a; (void)b; (void)c; return -1; }
static KAT_MAYBE_UNUSED bool kat_os_buf_send(int64_t fd, int64_t h, int64_t n){ (void)fd; (void)h; (void)n; return false; }
static KAT_MAYBE_UNUSED int64_t kat_os_fd_poll(int64_t a, int64_t b, int64_t ms){ (void)a; (void)b; (void)ms; return 0; }
static KAT_MAYBE_UNUSED int64_t kat_os_fd_poll2(int64_t a, int64_t b, int64_t w, int64_t ms){ (void)a; (void)b; (void)w; (void)ms; return 0; }
static KAT_MAYBE_UNUSED int64_t kat_os_buf_send_part(int64_t fd, int64_t h, int64_t off, int64_t n){ (void)fd; (void)h; (void)off; (void)n; return -1; }
static KAT_MAYBE_UNUSED bool kat_os_fd_nb(int64_t fd, bool on){ (void)fd; (void)on; return false; }
static KAT_MAYBE_UNUSED bool kat_os_fd_nodelay(int64_t fd){ (void)fd; return false; }
static KAT_MAYBE_UNUSED bool kat_os_fd_shutdown(int64_t fd, int64_t how){ (void)fd; (void)how; return false; }
static KAT_MAYBE_UNUSED int64_t kat_os_fork(void){ return -1; }
static KAT_MAYBE_UNUSED int64_t kat_os_spawn(const char* c){ (void)c; return -1; }
static KAT_MAYBE_UNUSED int64_t kat_os_wait_pid(int64_t p){ (void)p; return -1; }
static KAT_MAYBE_UNUSED bool kat_os_kill_pid(int64_t p, int64_t sig){ (void)p; (void)sig; return false; }
static KAT_MAYBE_UNUSED int64_t kat_os_reap(void){ return 0; }
static KAT_MAYBE_UNUSED void kat_os_sig_ignore(int64_t sig){ (void)sig; }
static KAT_MAYBE_UNUSED int64_t kat_os_rss_kb(void){ return -1; }
static KAT_MAYBE_UNUSED bool kat_os_term_raw(bool on){ (void)on; return false; }
static KAT_MAYBE_UNUSED int64_t kat_os_term_key(int64_t ms){ (void)ms; return -1; }
static KAT_MAYBE_UNUSED int64_t kat_os_term_cols(void){ return 80; }
static KAT_MAYBE_UNUSED int64_t kat_os_term_rows(void){ return 24; }
static KAT_MAYBE_UNUSED bool kat_os_gui_open(int64_t w, int64_t h, const char* t){ (void)w; (void)h; (void)t; return false; }
static KAT_MAYBE_UNUSED void kat_os_gui_close(void){}
static KAT_MAYBE_UNUSED void kat_os_gui_clear(int64_t c){ (void)c; }
static KAT_MAYBE_UNUSED void kat_os_gui_rect(int64_t x,int64_t y,int64_t w,int64_t h,int64_t c){ (void)x;(void)y;(void)w;(void)h;(void)c; }
static KAT_MAYBE_UNUSED void kat_os_gui_text(int64_t x,int64_t y,const char* t,int64_t c){ (void)x;(void)y;(void)t;(void)c; }
static KAT_MAYBE_UNUSED void kat_os_gui_flush(void){}
static KAT_MAYBE_UNUSED int64_t kat_os_gui_event(int64_t ms){ (void)ms; return 0; }
static KAT_MAYBE_UNUSED int64_t kat_os_gui_mouse_x(void){ return 0; }
static KAT_MAYBE_UNUSED int64_t kat_os_gui_mouse_y(void){ return 0; }
static KAT_MAYBE_UNUSED int64_t kat_os_gui_width(void){ return 0; }
static KAT_MAYBE_UNUSED int64_t kat_os_gui_height(void){ return 0; }
#else
static KAT_MAYBE_UNUSED int64_t kat_os_arg_count(void){ return (int64_t)kat_argc; }
static KAT_MAYBE_UNUSED const char* kat_os_arg(int64_t i){
    if (i < 0 || i >= kat_argc || !kat_argv) return "";
    return kat_argv[i];
}
static KAT_MAYBE_UNUSED const char* kat_os_env_get(const char* n){
    const char* v = getenv(n); return v ? v : "";
}
static KAT_MAYBE_UNUSED bool kat_os_env_has(const char* n){ return getenv(n) != NULL; }
static KAT_MAYBE_UNUSED bool kat_os_env_set(const char* n, const char* v){
#if defined(_WIN32)
    return _putenv_s(n, v) == 0;
#else
    return setenv(n, v, 1) == 0;
#endif
}
static KAT_MAYBE_UNUSED const char* kat_os_cwd(void){
    char* buf = (char*)kat_alloc(4096);
#if defined(_WIN32)
    return _getcwd(buf, 4096) ? buf : "";
#else
    return getcwd(buf, 4096) ? buf : "";
#endif
}
static KAT_MAYBE_UNUSED int64_t kat_os_pid(void){
#if defined(_WIN32)
    return (int64_t)GetCurrentProcessId();
#else
    return (int64_t)getpid();
#endif
}
static KAT_MAYBE_UNUSED const char* kat_os_os_name(void){
#if defined(_WIN32)
    return "windows";
#elif defined(__APPLE__)
    return "macos";
#elif defined(__linux__)
    return "linux";
#else
    return "posix";
#endif
}
static KAT_MAYBE_UNUSED void kat_os_exit(int64_t c){ exit((int)c); }
static KAT_MAYBE_UNUSED int64_t kat_os_exec(const char* c){ return (int64_t)system(c); }
static KAT_MAYBE_UNUSED const char* kat_os_read_file(const char* path){
    FILE* f = fopen(path, "rb"); if (!f) return "";
    fseek(f, 0, SEEK_END); long n = ftell(f); fseek(f, 0, SEEK_SET);
    if (n < 0) { fclose(f); return ""; }
    char* buf = (char*)kat_alloc((size_t)n + 1);
    size_t got = fread(buf, 1, (size_t)n, f); fclose(f);
    buf[got] = 0; return buf;
}
static KAT_MAYBE_UNUSED bool kat_os_write_mode(const char* path, const char* data, const char* mode){
    FILE* f = fopen(path, mode); if (!f) return false;
    size_t n = kat_strlen(data);
    bool ok = fwrite(data, 1, n, f) == n;
    return fclose(f) == 0 && ok;
}
static KAT_MAYBE_UNUSED bool kat_os_write_file(const char* p, const char* d){ return kat_os_write_mode(p, d, "wb"); }
static KAT_MAYBE_UNUSED bool kat_os_append_file(const char* p, const char* d){ return kat_os_write_mode(p, d, "ab"); }
static KAT_MAYBE_UNUSED bool kat_os_file_exists(const char* p){
    FILE* f = fopen(p, "rb"); if (!f) return false; fclose(f); return true;
}
static KAT_MAYBE_UNUSED bool kat_os_delete_file(const char* p){ return remove(p) == 0; }
static KAT_MAYBE_UNUSED const char* kat_os_read_line(void){
    fflush(stdout);
    size_t cap = 256, len = 0;
    char* buf = (char*)kat_alloc(cap);
    int ch;
    while ((ch = fgetc(stdin)) != EOF && ch != '\n') {
        if (len + 2 > cap) { cap *= 2; char* nb = (char*)kat_alloc(cap);
            memcpy(nb, buf, len); buf = nb; }
        buf[len++] = (char)ch;
    }
    if (len > 0 && buf[len-1] == '\r') len--;
    buf[len] = 0; return buf;
}
static KAT_MAYBE_UNUSED const char* kat_os_input(const char* prompt){
    fputs(prompt, stdout); fflush(stdout);
    return kat_os_read_line();
}
static KAT_MAYBE_UNUSED const char* kat_os_date_str(int64_t ms){
    time_t t = (time_t)(ms / 1000);
    struct tm tmv;
#if defined(_WIN32)
    localtime_s(&tmv, &t);
#else
    localtime_r(&t, &tmv);
#endif
    char* buf = (char*)kat_alloc(32);
    snprintf(buf, 32, "%04d-%02d-%02d", tmv.tm_year + 1900,
             tmv.tm_mon + 1, tmv.tm_mday);
    return buf;
}
static KAT_MAYBE_UNUSED const char* kat_os_time_str(int64_t ms){
    time_t t = (time_t)(ms / 1000);
    struct tm tmv;
#if defined(_WIN32)
    localtime_s(&tmv, &t);
#else
    localtime_r(&t, &tmv);
#endif
    char* buf = (char*)kat_alloc(32);
    snprintf(buf, 32, "%02d:%02d:%02d", tmv.tm_hour, tmv.tm_min,
             tmv.tm_sec);
    return buf;
}
static KAT_MAYBE_UNUSED void kat_os_eprint(const char* s){ fputs(s, stderr); }
static KAT_MAYBE_UNUSED void kat_os_eprintln(const char* s){
    /* one atomic line across threads, like kat_println_* */
#if defined(_WIN32)
    _lock_file(stderr);
#else
    flockfile(stderr);
#endif
    fputs(s, stderr); fputc('\n', stderr);
#if defined(_WIN32)
    _unlock_file(stderr);
#else
    funlockfile(stderr);
#endif
}
static KAT_MAYBE_UNUSED int64_t kat_os_now_ms(void){
#if defined(_WIN32)
    FILETIME ft; GetSystemTimeAsFileTime(&ft);
    uint64_t v = ((uint64_t)ft.dwHighDateTime << 32) | ft.dwLowDateTime;
    return (int64_t)(v / 10000 - 11644473600000ULL);
#else
    struct timespec ts; clock_gettime(CLOCK_REALTIME, &ts);
    return (int64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
#endif
}
static KAT_MAYBE_UNUSED int64_t kat_os_monotonic_ms(void){
#if defined(_WIN32)
    return (int64_t)GetTickCount64();
#else
    struct timespec ts; clock_gettime(CLOCK_MONOTONIC, &ts);
    return (int64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
#endif
}
static KAT_MAYBE_UNUSED void kat_os_sleep_ms(int64_t ms){
    if (ms <= 0) return;
#if defined(_WIN32)
    Sleep((DWORD)ms);
#else
    struct timespec ts; ts.tv_sec = ms / 1000; ts.tv_nsec = (ms % 1000) * 1000000;
    nanosleep(&ts, NULL);
#endif
}
static KAT_MAYBE_UNUSED void kat_os_sleep(int64_t ms){ kat_os_sleep_ms(ms); }
static KAT_MAYBE_UNUSED int64_t kat_os_random_i64(int64_t lo, int64_t hi){
    if (hi < lo) { int64_t t = lo; lo = hi; hi = t; }
    static int seeded = 0;
    if (!seeded) { seeded = 1; srand((unsigned)(kat_os_now_ms() ^ kat_os_pid())); }
    uint64_t span = (uint64_t)hi - (uint64_t)lo + 1;
    uint64_t r = (uint64_t)rand() << 32 | (uint64_t)rand();
    if (span == 0) return kat_from_u64((uint64_t)lo + r);  /* full i64 range */
    return kat_from_u64((uint64_t)lo + r % span);
}
/* TCP: handles are OS socket fds widened to i64; -1 on error. */
#if defined(_WIN32)
static KAT_MAYBE_UNUSED int kat_wsa_started = 0;
static KAT_MAYBE_UNUSED void kat_net_init(void){
    if (!kat_wsa_started) { WSADATA w; WSAStartup(MAKEWORD(2,2), &w); kat_wsa_started = 1; }
}
#else
static KAT_MAYBE_UNUSED void kat_net_init(void){}
#endif
static KAT_MAYBE_UNUSED int64_t kat_os_tcp_connect(const char* host, int64_t port){
    kat_net_init();
    char port_str[16]; snprintf(port_str, sizeof(port_str), "%lld", (long long)port);
    struct addrinfo hints, *res = NULL;
    memset(&hints, 0, sizeof(hints));
    hints.ai_family = AF_UNSPEC; hints.ai_socktype = SOCK_STREAM;
    if (getaddrinfo(host, port_str, &hints, &res) != 0) return -1;
    int64_t fd = -1;
    for (struct addrinfo* ai = res; ai; ai = ai->ai_next) {
        int s = (int)socket(ai->ai_family, ai->ai_socktype, ai->ai_protocol);
        if (s < 0) continue;
        if (connect(s, ai->ai_addr, (int)ai->ai_addrlen) == 0) { fd = s; break; }
#if defined(_WIN32)
        closesocket(s);
#else
        close(s);
#endif
    }
    freeaddrinfo(res);
    return fd;
}
/* httpsRequest(method, host, path, headers, body) -> full response.
   Real TLS via OpenSSL dlopen (no link-time dependency; cert +
   hostname verification on). "" on any failure. Linux/macOS;
   Windows/WASM stub for now. headers is raw "K: V\r\n" lines. */
#if defined(__linux__) || defined(__APPLE__)
static KAT_MAYBE_UNUSED const char* kat_os_https_request(const char* method,
        const char* host, const char* path, const char* headers,
        const char* body){
    void* lib = dlopen("libssl.so.3", RTLD_NOW);
    if (!lib) lib = dlopen("libssl.so", RTLD_NOW);
    if (!lib) lib = dlopen("libssl.dylib", RTLD_NOW);
    if (!lib) return "";
    typedef void* (*kat_ssl_fn)(void);
    kat_ssl_fn TLS_client_method = (kat_ssl_fn)dlsym(lib, "TLS_client_method");
    void* (*SSL_CTX_new)(void*) = (void* (*)(void*))dlsym(lib, "SSL_CTX_new");
    void* (*SSL_new)(void*) = (void* (*)(void*))dlsym(lib, "SSL_new");
    int (*SSL_set_fd)(void*, int) = (int (*)(void*, int))dlsym(lib, "SSL_set_fd");
    int (*SSL_connect)(void*) = (int (*)(void*))dlsym(lib, "SSL_connect");
    int (*SSL_write)(void*, const void*, int) =
        (int (*)(void*, const void*, int))dlsym(lib, "SSL_write");
    int (*SSL_read)(void*, void*, int) =
        (int (*)(void*, void*, int))dlsym(lib, "SSL_read");
    int (*SSL_shutdown)(void*) = (int (*)(void*))dlsym(lib, "SSL_shutdown");
    void (*SSL_free)(void*) = (void (*)(void*))dlsym(lib, "SSL_free");
    void (*SSL_CTX_free)(void*) = (void (*)(void*))dlsym(lib, "SSL_CTX_free");
    long (*SSL_ctrl)(void*, int, long, void*) =
        (long (*)(void*, int, long, void*))dlsym(lib, "SSL_ctrl");
    int (*SSL_CTX_set_default_verify_paths)(void*) =
        (int (*)(void*))dlsym(lib, "SSL_CTX_set_default_verify_paths");
    void (*SSL_CTX_set_verify)(void*, int, void*) =
        (void (*)(void*, int, void*))dlsym(lib, "SSL_CTX_set_verify");
    int (*SSL_set1_host)(void*, const char*) =
        (int (*)(void*, const char*))dlsym(lib, "SSL_set1_host");
    if (!TLS_client_method || !SSL_CTX_new || !SSL_new || !SSL_set_fd ||
        !SSL_connect || !SSL_write || !SSL_read) return "";
    char hostbuf[256];
    snprintf(hostbuf, sizeof(hostbuf), "%s", host);
    int64_t port = 443;
    char* colon = strrchr(hostbuf, ':');
    if (colon && colon[1]) { *colon = 0; port = atoll(colon + 1); }
    host = hostbuf;
    int64_t fd = kat_os_tcp_connect(host, port);
    if (fd < 0) return "";
    void* ctx = SSL_CTX_new(TLS_client_method());
    if (!ctx) { close((int)fd); return ""; }
    if (SSL_CTX_set_default_verify_paths)
        SSL_CTX_set_default_verify_paths(ctx);
    if (SSL_CTX_set_verify) SSL_CTX_set_verify(ctx, 1, NULL);
    void* ssl = SSL_new(ctx);
    if (!ssl) { SSL_CTX_free(ctx); close((int)fd); return ""; }
    SSL_set_fd(ssl, (int)fd);
    if (SSL_ctrl) SSL_ctrl(ssl, 55, 0, (void*)host); /* SNI */
    if (SSL_set1_host) SSL_set1_host(ssl, host);
    if (SSL_connect(ssl) != 1) {
        SSL_free(ssl); SSL_CTX_free(ctx); close((int)fd); return "";
    }
    size_t blen = kat_strlen(body);
    size_t cap = kat_strlen(method) + kat_strlen(host) +
                 kat_strlen(path) + kat_strlen(headers) + blen + 256;
    char* req = (char*)kat_raw_alloc(cap);
    int rn = snprintf(req, cap,
        "%s %s HTTP/1.1\r\nHost: %s\r\n%sContent-Length: %zu\r\n"
        "Connection: close\r\n\r\n",
        method, path, host, headers, blen);
    int sent = 0;
    while (sent < rn) {
        int r = SSL_write(ssl, req + sent, rn - sent);
        if (r <= 0) break;
        sent += r;
    }
    size_t bsent = 0;
    while (bsent < blen) {
        int r = SSL_write(ssl, body + bsent, (int)(blen - bsent));
        if (r <= 0) break;
        bsent += (size_t)r;
    }
    kat_raw_free(req, cap);
    size_t rcap = 65536, rlen = 0;
    char* resp = (char*)kat_raw_alloc(rcap);
    for (;;) {
        if (rlen + 8192 > rcap) {
            size_t ncap = rcap * 2;
            char* nb = (char*)kat_raw_alloc(ncap);
            memcpy(nb, resp, rlen);
            kat_raw_free(resp, rcap);
            resp = nb; rcap = ncap;
        }
        int r = SSL_read(ssl, resp + rlen, 8192);
        if (r <= 0) break;
        rlen += (size_t)r;
    }
    if (SSL_shutdown) SSL_shutdown(ssl);
    SSL_free(ssl); SSL_CTX_free(ctx); close((int)fd);
    char* out = (char*)kat_alloc(rlen + 1);
    memcpy(out, resp, rlen); out[rlen] = 0;
    kat_raw_free(resp, rcap);
    return out;
}
#else
static KAT_MAYBE_UNUSED const char* kat_os_https_request(const char* a, const char* b,
        const char* c, const char* d, const char* e){
    (void)a; (void)b; (void)c; (void)d; (void)e; return ""; }
#endif
static KAT_MAYBE_UNUSED int64_t kat_os_tcp_listen(int64_t port){
    kat_net_init();
    int s = (int)socket(AF_INET, SOCK_STREAM, 0);
    if (s < 0) return -1;
    int yes = 1;
    setsockopt(s, SOL_SOCKET, SO_REUSEADDR, (const char*)&yes, sizeof(yes));
    struct sockaddr_in addr; memset(&addr, 0, sizeof(addr));
    addr.sin_family = AF_INET; addr.sin_addr.s_addr = htonl(INADDR_ANY);
    addr.sin_port = htons((unsigned short)port);
    if (bind(s, (struct sockaddr*)&addr, sizeof(addr)) != 0 || listen(s, 16) != 0) {
#if defined(_WIN32)
        closesocket(s);
#else
        close(s);
#endif
        return -1;
    }
    return (int64_t)s;
}
static KAT_MAYBE_UNUSED int64_t kat_os_tcp_accept(int64_t fd){
    int s = (int)accept((int)fd, NULL, NULL);
    return s < 0 ? -1 : (int64_t)s;
}
static KAT_MAYBE_UNUSED int64_t kat_os_tcp_port(int64_t fd){
    struct sockaddr_in addr; 
#if defined(_WIN32)
    int len = sizeof(addr);
#else
    socklen_t len = sizeof(addr);
#endif
    if (getsockname((int)fd, (struct sockaddr*)&addr, &len) != 0) return -1;
    return (int64_t)ntohs(addr.sin_port);
}
static KAT_MAYBE_UNUSED bool kat_os_tcp_send(int64_t fd, const char* data){
    size_t n = kat_strlen(data), sent = 0;
    while (sent < n) {
        int r = (int)send((int)fd, data + sent, (int)(n - sent), 0);
        if (r <= 0) return false;
        sent += (size_t)r;
    }
    return true;
}
static KAT_MAYBE_UNUSED const char* kat_os_tcp_recv(int64_t fd, int64_t max){
    if (max <= 0) max = 4096;
    char* buf = (char*)kat_alloc((size_t)max + 1);
    int r = (int)recv((int)fd, buf, (int)max, 0);
    if (r < 0) r = 0;
    buf[r] = 0; return buf;
}
static KAT_MAYBE_UNUSED void kat_os_tcp_close(int64_t fd){
    if (fd < 0) return;
#if defined(_WIN32)
    closesocket((int)fd);
#else
    close((int)fd);
#endif
}
/* ---- binary buffers, fd events, processes, terminal, GUI ---- */
typedef struct KatBuf { int64_t cap; unsigned char data[1]; } KatBuf;
static KAT_MAYBE_UNUSED int64_t kat_os_buf_new(int64_t cap){
    if (cap <= 0) cap = 4096;
    /* raw alloc: buffers are manually freed, must bypass the GC heap */
    KatBuf* b = (KatBuf*)kat_raw_alloc(sizeof(KatBuf) + (size_t)cap);
    b->cap = cap; return (int64_t)(uintptr_t)b;
}
static KAT_MAYBE_UNUSED void kat_os_buf_free(int64_t h){ if (h > 0) kat_raw_free((void*)(uintptr_t)h, 0); }
static KAT_MAYBE_UNUSED int64_t kat_os_buf_cap(int64_t h){ return h > 0 ? ((KatBuf*)(uintptr_t)h)->cap : 0; }
static KAT_MAYBE_UNUSED int64_t kat_os_buf_get(int64_t h, int64_t i){
    if (h <= 0 || i < 0 || i >= ((KatBuf*)(uintptr_t)h)->cap) return 0;
    return ((KatBuf*)(uintptr_t)h)->data[i];
}
static KAT_MAYBE_UNUSED void kat_os_buf_set(int64_t h, int64_t i, int64_t v){
    if (h <= 0 || i < 0 || i >= ((KatBuf*)(uintptr_t)h)->cap) return;
    ((KatBuf*)(uintptr_t)h)->data[i] = (unsigned char)v;
}
static KAT_MAYBE_UNUSED int64_t kat_os_buf_load_file(const char* path){
    FILE* f = fopen(path, "rb");
    if (!f) return -1;
    fseek(f, 0, SEEK_END);
    long n = ftell(f);
    fseek(f, 0, SEEK_SET);
    if (n < 0) { fclose(f); return -1; }
    int64_t h = kat_os_buf_new(n > 0 ? n : 1);
    KatBuf* b = (KatBuf*)(uintptr_t)h;
    b->cap = n;
    if (n > 0 && fread(b->data, 1, (size_t)n, f) != (size_t)n) {
        fclose(f); return -1;
    }
    fclose(f);
    return h;
}
static KAT_MAYBE_UNUSED bool kat_os_buf_save_file(int64_t h, const char* path, int64_t n){
    if (h <= 0) return false;
    KatBuf* b = (KatBuf*)(uintptr_t)h;
    if (n < 0 || n > b->cap) n = b->cap;
    FILE* f = fopen(path, "wb");
    if (!f) return false;
    bool ok = n == 0 || fwrite(b->data, 1, (size_t)n, f) == (size_t)n;
    fclose(f);
    return ok;
}
/* zlib via dlopen (PNG IDAT, gzip-ish work). Returned buf cap is
   the actual byte length. -1 on failure / no libz. */
static KAT_MAYBE_UNUSED void* kat_zlib_lib(void){
    static void* lib = NULL;
    static int tried = 0;
    if (!tried) {
        tried = 1;
#if defined(__linux__) || defined(__APPLE__)
        lib = dlopen("libz.so.1", RTLD_NOW);
        if (!lib) lib = dlopen("libz.so", RTLD_NOW);
        if (!lib) lib = dlopen("libz.dylib", RTLD_NOW);
#endif
    }
    return lib;
}
static KAT_MAYBE_UNUSED int64_t kat_os_buf_zlib_decompress(int64_t src, int64_t off,
                                          int64_t len, int64_t out_cap){
    void* lib = kat_zlib_lib();
    if (!lib || src <= 0 || out_cap <= 0) return -1;
    int (*uncompress)(unsigned char*, unsigned long*,
                      const unsigned char*, unsigned long) =
        (int (*)(unsigned char*, unsigned long*,
                 const unsigned char*, unsigned long))
        dlsym(lib, "uncompress");
    if (!uncompress) return -1;
    KatBuf* s = (KatBuf*)(uintptr_t)src;
    if (off < 0 || len < 0 || off + len > s->cap) return -1;
    int64_t h = kat_os_buf_new(out_cap);
    KatBuf* b = (KatBuf*)(uintptr_t)h;
    unsigned long out_len = (unsigned long)out_cap;
    if (uncompress(b->data, &out_len, s->data + off,
                   (unsigned long)len) != 0) return -1;
    b->cap = (int64_t)out_len;
    return h;
}
static KAT_MAYBE_UNUSED int64_t kat_os_buf_zlib_compress(int64_t src, int64_t len,
                                        int64_t level){
    void* lib = kat_zlib_lib();
    if (!lib || src <= 0 || len < 0) return -1;
    unsigned long (*compressBound)(unsigned long) =
        (unsigned long (*)(unsigned long))dlsym(lib, "compressBound");
    int (*compress2)(unsigned char*, unsigned long*,
                     const unsigned char*, unsigned long, int) =
        (int (*)(unsigned char*, unsigned long*,
                 const unsigned char*, unsigned long, int))
        dlsym(lib, "compress2");
    if (!compressBound || !compress2) return -1;
    KatBuf* s = (KatBuf*)(uintptr_t)src;
    if (len > s->cap) len = s->cap;
    unsigned long bound = compressBound((unsigned long)len);
    int64_t h = kat_os_buf_new((int64_t)bound);
    KatBuf* b = (KatBuf*)(uintptr_t)h;
    unsigned long out_len = bound;
    if (compress2(b->data, &out_len, s->data, (unsigned long)len,
                  (int)level) != 0) return -1;
    b->cap = (int64_t)out_len;
    return h;
}
static KAT_MAYBE_UNUSED int64_t kat_os_buf_recv(int64_t fd, int64_t h){
    if (h <= 0) return -1;
    KatBuf* b = (KatBuf*)(uintptr_t)h;
#if defined(_WIN32)
    int r = recv((int)fd, (char*)b->data, (int)b->cap, 0);
#else
    ssize_t r = recv((int)fd, b->data, (size_t)b->cap, 0);
#endif
    return (int64_t)r;  /* 0 = EOF, -1 = error/would-block */
}
static KAT_MAYBE_UNUSED bool kat_os_buf_send(int64_t fd, int64_t h, int64_t n){
    if (h <= 0 || n < 0) return false;
    KatBuf* b = (KatBuf*)(uintptr_t)h;
    if (n > b->cap) n = b->cap;
    int64_t sent = 0;
    while (sent < n) {
#if defined(_WIN32)
        int r = send((int)fd, (char*)b->data + sent, (int)(n - sent), 0);
#else
        ssize_t r = send((int)fd, b->data + sent, (size_t)(n - sent), 0);
#endif
        if (r <= 0) return false;
        sent += r;
    }
    return true;
}
/* poll two fds; mask: 1=a readable 2=b readable 4=a hup/err 8=b hup/err.
   Pass -1 for an fd you don't care about. ms<0 blocks. */
static KAT_MAYBE_UNUSED int64_t kat_os_fd_poll(int64_t a, int64_t b, int64_t ms){
#if defined(_WIN32)
    (void)a; (void)b; (void)ms; return 0;
#else
    struct pollfd pf[2];
    pf[0].fd = (int)a; pf[0].events = POLLIN; pf[0].revents = 0;
    pf[1].fd = (int)b; pf[1].events = POLLIN; pf[1].revents = 0;
    int r = poll(pf, 2, (int)ms);
    if (r <= 0) return 0;
    int64_t mask = 0;
    if (pf[0].revents & POLLIN) mask |= 1;
    if (pf[1].revents & POLLIN) mask |= 2;
    if (pf[0].revents & (POLLHUP|POLLERR)) mask |= 4;
    if (pf[1].revents & (POLLHUP|POLLERR)) mask |= 8;
    return mask;
#endif
}
/* poll two fds with write interest: wmask bit0=a wants POLLOUT, bit1=b.
   Result mask: 1=a readable 2=b readable 4=a hup/err 8=b hup/err
   16=a writable 32=b writable. Read interest is always on for fd>=0;
   pass -1 to skip an fd entirely. */
static KAT_MAYBE_UNUSED int64_t kat_os_fd_poll2(int64_t a, int64_t b, int64_t wmask, int64_t ms){
#if defined(_WIN32)
    (void)a; (void)b; (void)wmask; (void)ms; return 0;
#else
    struct pollfd pf[2];
    pf[0].fd = (int)a; pf[0].events = POLLIN | ((wmask&1) ? POLLOUT : 0); pf[0].revents = 0;
    pf[1].fd = (int)b; pf[1].events = POLLIN | ((wmask&2) ? POLLOUT : 0); pf[1].revents = 0;
    int r = poll(pf, 2, (int)ms);
    if (r <= 0) return 0;
    int64_t mask = 0;
    if (pf[0].revents & POLLIN) mask |= 1;
    if (pf[1].revents & POLLIN) mask |= 2;
    if (pf[0].revents & (POLLHUP|POLLERR)) mask |= 4;
    if (pf[1].revents & (POLLHUP|POLLERR)) mask |= 8;
    if (pf[0].revents & POLLOUT) mask |= 16;
    if (pf[1].revents & POLLOUT) mask |= 32;
    return mask;
#endif
}
/* one nonblocking send attempt: bytes sent, -2 = would block, -1 = error */
static KAT_MAYBE_UNUSED int64_t kat_os_buf_send_part(int64_t fd, int64_t h, int64_t off, int64_t n){
    if (h <= 0 || off < 0 || n <= 0) return -1;
    KatBuf* b = (KatBuf*)(uintptr_t)h;
    if (off + n > b->cap) n = b->cap - off;
    if (n <= 0) return -1;
#if defined(_WIN32)
    int r = send((int)fd, (char*)b->data + off, (int)n, 0);
    if (r < 0 && WSAGetLastError() == WSAEWOULDBLOCK) return -2;
#else
    ssize_t r = send((int)fd, b->data + off, (size_t)n, 0);
    if (r < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) return -2;
#endif
    return (int64_t)r;
}
static KAT_MAYBE_UNUSED bool kat_os_fd_nb(int64_t fd, bool on){
#if defined(_WIN32)
    u_long mode = on ? 1 : 0;
    return ioctlsocket((int)fd, FIONBIO, &mode) == 0;
#else
    int fl = fcntl((int)fd, F_GETFL, 0);
    if (fl < 0) return false;
    return fcntl((int)fd, F_SETFL, on ? (fl|O_NONBLOCK) : (fl&~O_NONBLOCK)) == 0;
#endif
}
static KAT_MAYBE_UNUSED bool kat_os_fd_nodelay(int64_t fd){
    int yes = 1;
    return setsockopt((int)fd, IPPROTO_TCP, TCP_NODELAY,
                      (const char*)&yes, sizeof(yes)) == 0;
}
static KAT_MAYBE_UNUSED bool kat_os_fd_shutdown(int64_t fd, int64_t how){
#if defined(_WIN32)
    return shutdown((int)fd, how==0?SD_RECEIVE:(how==1?SD_SEND:SD_BOTH)) == 0;
#else
    return shutdown((int)fd, how==0?SHUT_RD:(how==1?SHUT_WR:SHUT_RDWR)) == 0;
#endif
}
static KAT_MAYBE_UNUSED int64_t kat_os_fork(void){
#if defined(_WIN32)
    return -1;
#else
    fflush(stdout); fflush(stderr);  /* don't duplicate buffered output */
    pid_t p = fork();
    return p < 0 ? -1 : (int64_t)p;  /* 0 in child */
#endif
}
static KAT_MAYBE_UNUSED int64_t kat_os_spawn(const char* cmd){
#if defined(_WIN32)
    (void)cmd; return -1;
#else
    pid_t p = fork();
    if (p < 0) return -1;
    if (p == 0) { execl("/bin/sh", "sh", "-c", cmd, (char*)NULL); _exit(127); }
    return (int64_t)p;
#endif
}
static KAT_MAYBE_UNUSED int64_t kat_os_wait_pid(int64_t pid){
#if defined(_WIN32)
    (void)pid; return -1;
#else
    int st = 0;
    if (waitpid((pid_t)pid, &st, 0) < 0) return -1;
    return WIFEXITED(st) ? WEXITSTATUS(st) : -1;
#endif
}
static KAT_MAYBE_UNUSED bool kat_os_kill_pid(int64_t pid, int64_t sig){
#if defined(_WIN32)
    (void)pid; (void)sig; return false;
#else
    return kill((pid_t)pid, (int)sig) == 0;
#endif
}
static KAT_MAYBE_UNUSED int64_t kat_os_reap(void){
#if defined(_WIN32)
    return 0;
#else
    int64_t n = 0; int st;
    while (waitpid(-1, &st, WNOHANG) > 0) n++;
    return n;
#endif
}
static KAT_MAYBE_UNUSED void kat_os_sig_ignore(int64_t sig){
#if !defined(_WIN32)
    signal((int)sig, SIG_IGN);
#else
    (void)sig;
#endif
}
static KAT_MAYBE_UNUSED int64_t kat_os_rss_kb(void){
#if defined(__linux__)
    FILE* f = fopen("/proc/self/status", "r");
    if (!f) return -1;
    char line[256]; int64_t rss = -1;
    while (fgets(line, sizeof(line), f)) {
        if (strncmp(line, "VmRSS:", 6) == 0) { rss = strtoll(line+6, NULL, 10); break; }
    }
    fclose(f); return rss;
#else
    return -1;
#endif
}
/* chr/byteAt/charCount/codepointAt live with the shared string
   helpers below: pure UTF-8, identical on native and WASM. */
/* terminal raw mode + key reads for TUIs (POSIX; stub on Windows) */
#if !defined(_WIN32)
static KAT_MAYBE_UNUSED struct termios kat_term_saved; static int kat_term_raw_on = 0;
#endif
static KAT_MAYBE_UNUSED bool kat_os_term_raw(bool on){
#if defined(_WIN32)
    (void)on; return false;
#else
    if (on && !kat_term_raw_on) {
        if (tcgetattr(0, &kat_term_saved) != 0) return false;
        struct termios raw = kat_term_saved;
        raw.c_iflag &= ~(BRKINT|ICRNL|INPCK|ISTRIP|IXON);
        raw.c_oflag &= ~(OPOST);
        raw.c_cflag |= CS8;
        raw.c_lflag &= ~(ECHO|ICANON|IEXTEN|ISIG);
        raw.c_cc[VMIN] = 0; raw.c_cc[VTIME] = 1;
        if (tcsetattr(0, TCSAFLUSH, &raw) != 0) return false;
        kat_term_raw_on = 1; return true;
    }
    if (!on && kat_term_raw_on) {
        tcsetattr(0, TCSAFLUSH, &kat_term_saved);
        kat_term_raw_on = 0; return true;
    }
    return true;
#endif
}
/* key code: byte value, arrows 1001=up 1002=down 1003=right 1004=left,
   -1 = timeout/no key. */
static KAT_MAYBE_UNUSED int64_t kat_os_term_key(int64_t ms){
#if defined(_WIN32)
    (void)ms; return -1;
#else
    struct pollfd pf; pf.fd = 0; pf.events = POLLIN; pf.revents = 0;
    if (poll(&pf, 1, (int)ms) <= 0) return -1;
    unsigned char c;
    if (read(0, &c, 1) != 1) return -1;
    if (c != 27) return c;
    unsigned char seq[2];
    struct pollfd pf2; pf2.fd = 0; pf2.events = POLLIN; pf2.revents = 0;
    if (poll(&pf2, 1, 10) <= 0) return 27;
    if (read(0, &seq[0], 1) != 1) return 27;
    if (seq[0] != '[') return 27;
    if (poll(&pf2, 1, 10) <= 0) return 27;
    if (read(0, &seq[1], 1) != 1) return 27;
    if (seq[1] == 'A') return 1001;
    if (seq[1] == 'B') return 1002;
    if (seq[1] == 'C') return 1003;
    if (seq[1] == 'D') return 1004;
    return 27;
#endif
}
static KAT_MAYBE_UNUSED int64_t kat_os_term_cols(void){
#if defined(_WIN32)
    return 80;
#else
    struct winsize ws;
    if (ioctl(1, TIOCGWINSZ, &ws) == 0 && ws.ws_col > 0) return ws.ws_col;
    return 80;
#endif
}
static KAT_MAYBE_UNUSED int64_t kat_os_term_rows(void){
#if defined(_WIN32)
    return 24;
#else
    struct winsize ws;
    if (ioctl(1, TIOCGWINSZ, &ws) == 0 && ws.ws_row > 0) return ws.ws_row;
    return 24;
#endif
}
/* Native GUI: X11 loaded with dlopen at runtime (no link-time dependency,
   binary stays tiny and runs headless for non-GUI modes). Colors are
   0xRRGGBB pixels (TrueColor). Events: 0 none, 1 expose, 2 close,
   3 resize, 1000+keysym (key), 2000+button (click, see guiMouseX/y),
   3000 motion. Stub (returns false) on Windows/macOS/WASM for now. */
#if defined(__linux__)
typedef void* KatDisplay; typedef unsigned long KatWindow; typedef void* KatGC;
static KAT_MAYBE_UNUSED KatDisplay kat_gui_dpy = NULL; static KatWindow kat_gui_win = 0;
static KAT_MAYBE_UNUSED KatGC kat_gui_gc = NULL; static unsigned long kat_gui_wm_delete = 0;
static KAT_MAYBE_UNUSED int64_t kat_gui_mx = 0, kat_gui_my = 0, kat_gui_w = 0, kat_gui_h = 0;
static KAT_MAYBE_UNUSED void* (*kat_XOpenDisplay)(const char*);
static KAT_MAYBE_UNUSED int (*kat_XDefaultScreen)(void*);
static KAT_MAYBE_UNUSED unsigned long (*kat_XRootWindow)(void*, int);
static KAT_MAYBE_UNUSED unsigned long (*kat_XCreateSimpleWindow)(void*, unsigned long, int, int,
    unsigned, unsigned, unsigned, unsigned long, unsigned long);
static KAT_MAYBE_UNUSED int (*kat_XMapWindow)(void*, unsigned long);
static KAT_MAYBE_UNUSED int (*kat_XStoreName)(void*, unsigned long, const char*);
static KAT_MAYBE_UNUSED int (*kat_XSelectInput)(void*, unsigned long, long);
static KAT_MAYBE_UNUSED void* (*kat_XCreateGC)(void*, unsigned long, unsigned long, void*);
static KAT_MAYBE_UNUSED int (*kat_XSetForeground)(void*, void*, unsigned long);
static KAT_MAYBE_UNUSED int (*kat_XFillRectangle)(void*, unsigned long, void*, int, int, unsigned, unsigned);
static KAT_MAYBE_UNUSED int (*kat_XDrawString)(void*, unsigned long, void*, int, int, const char*, int);
static KAT_MAYBE_UNUSED int (*kat_XFlush)(void*);
static KAT_MAYBE_UNUSED int (*kat_XPending)(void*);
static KAT_MAYBE_UNUSED int (*kat_XNextEvent)(void*, void*);
static KAT_MAYBE_UNUSED unsigned long (*kat_XInternAtom)(void*, const char*, int);
static KAT_MAYBE_UNUSED int (*kat_XSetWMProtocols)(void*, unsigned long, unsigned long*, int);
static KAT_MAYBE_UNUSED unsigned long (*kat_XLookupKeysym)(void*, int);
static KAT_MAYBE_UNUSED int (*kat_XCloseDisplay)(void*);
static KAT_MAYBE_UNUSED int kat_gui_load(void){
    void* lib = dlopen("libX11.so.6", RTLD_NOW);
    if (!lib) lib = dlopen("libX11.so", RTLD_NOW);
    if (!lib) return 0;
#define KAT_SYM(name) kat_##name = (__typeof__(kat_##name))dlsym(lib, #name); \
    if (!kat_##name) return 0;
    KAT_SYM(XOpenDisplay) KAT_SYM(XDefaultScreen) KAT_SYM(XRootWindow)
    KAT_SYM(XCreateSimpleWindow) KAT_SYM(XMapWindow) KAT_SYM(XStoreName)
    KAT_SYM(XSelectInput) KAT_SYM(XCreateGC) KAT_SYM(XSetForeground)
    KAT_SYM(XFillRectangle) KAT_SYM(XDrawString) KAT_SYM(XFlush)
    KAT_SYM(XPending) KAT_SYM(XNextEvent) KAT_SYM(XInternAtom)
    KAT_SYM(XSetWMProtocols) KAT_SYM(XLookupKeysym) KAT_SYM(XCloseDisplay)
#undef KAT_SYM
    return 1;
}
static KAT_MAYBE_UNUSED bool kat_os_gui_open(int64_t w, int64_t h, const char* title){
    if (kat_gui_dpy) return true;
    if (!kat_gui_load()) return false;
    kat_gui_dpy = kat_XOpenDisplay(NULL);
    if (!kat_gui_dpy) return false;
    int scr = kat_XDefaultScreen(kat_gui_dpy);
    kat_gui_win = kat_XCreateSimpleWindow(kat_gui_dpy,
        kat_XRootWindow(kat_gui_dpy, scr), 0, 0,
        (unsigned)w, (unsigned)h, 1, 0x111114, 0x111114);
    kat_XStoreName(kat_gui_dpy, kat_gui_win, title);
    /* Exposure|KeyPress|ButtonPress|PointerMotion|StructureNotify */
    kat_XSelectInput(kat_gui_dpy, kat_gui_win,
        (1L<<15)|(1L<<0)|(1L<<2)|(1L<<6)|(1L<<17));
    kat_gui_gc = kat_XCreateGC(kat_gui_dpy, kat_gui_win, 0, NULL);
    kat_gui_wm_delete = kat_XInternAtom(kat_gui_dpy, "WM_DELETE_WINDOW", 0);
    kat_XSetWMProtocols(kat_gui_dpy, kat_gui_win, &kat_gui_wm_delete, 1);
    kat_XMapWindow(kat_gui_dpy, kat_gui_win);
    kat_XFlush(kat_gui_dpy);
    kat_gui_w = w; kat_gui_h = h;
    return true;
}
static KAT_MAYBE_UNUSED void kat_os_gui_close(void){
    if (kat_gui_dpy) { kat_XCloseDisplay(kat_gui_dpy); kat_gui_dpy = NULL; }
}
static KAT_MAYBE_UNUSED void kat_os_gui_clear(int64_t color){
    if (!kat_gui_dpy) return;
    kat_XSetForeground(kat_gui_dpy, kat_gui_gc, (unsigned long)color);
    kat_XFillRectangle(kat_gui_dpy, kat_gui_win, kat_gui_gc, 0, 0,
        (unsigned)kat_gui_w, (unsigned)kat_gui_h);
}
static KAT_MAYBE_UNUSED void kat_os_gui_rect(int64_t x, int64_t y, int64_t w, int64_t h, int64_t color){
    if (!kat_gui_dpy) return;
    kat_XSetForeground(kat_gui_dpy, kat_gui_gc, (unsigned long)color);
    kat_XFillRectangle(kat_gui_dpy, kat_gui_win, kat_gui_gc,
        (int)x, (int)y, (unsigned)w, (unsigned)h);
}
static KAT_MAYBE_UNUSED void kat_os_gui_text(int64_t x, int64_t y, const char* t, int64_t color){
    if (!kat_gui_dpy) return;
    kat_XSetForeground(kat_gui_dpy, kat_gui_gc, (unsigned long)color);
    kat_XDrawString(kat_gui_dpy, kat_gui_win, kat_gui_gc,
        (int)x, (int)y, t, (int)kat_strlen(t));
}
static KAT_MAYBE_UNUSED void kat_os_gui_flush(void){ if (kat_gui_dpy) kat_XFlush(kat_gui_dpy); }
static KAT_MAYBE_UNUSED int64_t kat_os_gui_event(int64_t ms){
    if (!kat_gui_dpy) return 0;
    int64_t waited = 0;
    for (;;) {
        if (kat_XPending(kat_gui_dpy) > 0) {
            char ev[256]; memset(ev, 0, sizeof(ev));
            kat_XNextEvent(kat_gui_dpy, ev);
            int type = *(int*)ev;
            if (type == 12) return 1;                    /* Expose */
            if (type == 33) {                            /* ClientMessage */
                if (*(unsigned long*)(ev+56) == kat_gui_wm_delete) return 2;
                return 0;
            }
            if (type == 22) {                            /* ConfigureNotify */
                kat_gui_w = *(int*)(ev+56); kat_gui_h = *(int*)(ev+60);
                return 3;
            }
            if (type == 2) {                             /* KeyPress */
                unsigned long ks = kat_XLookupKeysym(ev, 0);
                return 1000 + (int64_t)ks;
            }
            if (type == 4) {                             /* ButtonPress */
                kat_gui_mx = *(int*)(ev+64); kat_gui_my = *(int*)(ev+68);
                return 2000 + *(unsigned*)(ev+84);
            }
            if (type == 6) {                             /* MotionNotify */
                kat_gui_mx = *(int*)(ev+64); kat_gui_my = *(int*)(ev+68);
                return 3000;
            }
            return 0;
        }
        if (waited >= ms) return 0;
        struct timespec ts; ts.tv_sec = 0; ts.tv_nsec = 5000000;
        nanosleep(&ts, NULL); waited += 5;
    }
}
static KAT_MAYBE_UNUSED int64_t kat_os_gui_mouse_x(void){ return kat_gui_mx; }
static KAT_MAYBE_UNUSED int64_t kat_os_gui_mouse_y(void){ return kat_gui_my; }
static KAT_MAYBE_UNUSED int64_t kat_os_gui_width(void){ return kat_gui_w; }
static KAT_MAYBE_UNUSED int64_t kat_os_gui_height(void){ return kat_gui_h; }
#else
static KAT_MAYBE_UNUSED bool kat_os_gui_open(int64_t w, int64_t h, const char* t){ (void)w; (void)h; (void)t; return false; }
static KAT_MAYBE_UNUSED void kat_os_gui_close(void){}
static KAT_MAYBE_UNUSED void kat_os_gui_clear(int64_t c){ (void)c; }
static KAT_MAYBE_UNUSED void kat_os_gui_rect(int64_t x,int64_t y,int64_t w,int64_t h,int64_t c){ (void)x;(void)y;(void)w;(void)h;(void)c; }
static KAT_MAYBE_UNUSED void kat_os_gui_text(int64_t x,int64_t y,const char* t,int64_t c){ (void)x;(void)y;(void)t;(void)c; }
static KAT_MAYBE_UNUSED void kat_os_gui_flush(void){}
static KAT_MAYBE_UNUSED int64_t kat_os_gui_event(int64_t ms){ (void)ms; return 0; }
static KAT_MAYBE_UNUSED int64_t kat_os_gui_mouse_x(void){ return 0; }
static KAT_MAYBE_UNUSED int64_t kat_os_gui_mouse_y(void){ return 0; }
static KAT_MAYBE_UNUSED int64_t kat_os_gui_width(void){ return 0; }
static KAT_MAYBE_UNUSED int64_t kat_os_gui_height(void){ return 0; }
#endif

#endif /* !KAT_WASM */
/* string helpers: pure, work on every target incl. WASM */
static KAT_MAYBE_UNUSED bool kat_os_contains(const char* s, const char* sub){
    size_t ls = kat_strlen(s), lsub = kat_strlen(sub);
    if (lsub == 0) return true;
    if (lsub > ls) return false;
    for (size_t i = 0; i + lsub <= ls; i++) {
        size_t j = 0; while (j < lsub && s[i+j] == sub[j]) j++;
        if (j == lsub) return true;
    }
    return false;
}
/* Byte index of the first occurrence of sub in s, or -1. Empty sub
   matches at 0, consistent with contains(s, "") == true. Byte index,
   like len/substring: indexOf("🎀x", "x") == 4. */
static KAT_MAYBE_UNUSED int64_t kat_os_index_of(const char* s, const char* sub){
    size_t ls = kat_strlen(s), lsub = kat_strlen(sub);
    if (lsub == 0) return 0;
    if (lsub > ls) return -1;
    for (size_t i = 0; i + lsub <= ls; i++) {
        size_t j = 0; while (j < lsub && s[i+j] == sub[j]) j++;
        if (j == lsub) return (int64_t)i;
    }
    return -1;
}
/* Replace every non-overlapping occurrence of from with to, in one
   allocation (count first, then fill). Empty from returns a copy of s
   unchanged -- never an infinite insert. Matching is bytewise, so a
   valid UTF-8 from/to pair keeps the result valid UTF-8. */
static KAT_MAYBE_UNUSED const char* kat_os_replace(const char* s, const char* from,
                                  const char* to){
    size_t ls = kat_strlen(s), lf = kat_strlen(from),
           lt = kat_strlen(to);
    if (lf == 0 || lf > ls) {
        char* out = (char*)kat_alloc(ls + 1);
        for (size_t i = 0; i < ls; i++) out[i] = s[i];
        out[ls] = 0; return out;
    }
    size_t count = 0;
    for (size_t i = 0; i + lf <= ls; ) {
        size_t j = 0; while (j < lf && s[i+j] == from[j]) j++;
        if (j == lf) { count++; i += lf; } else i++;
    }
    if (count == 0) {
        char* out = (char*)kat_alloc(ls + 1);
        for (size_t i = 0; i < ls; i++) out[i] = s[i];
        out[ls] = 0; return out;
    }
    /* count*lt can overflow size_t on wasm32 before kat_alloc sees it */
    if (lt > 0 && count > ((size_t)1 << 28) / lt)
        kat_panic("replace result too large");
    size_t total = ls - count * lf + count * lt;
    if (total > ((size_t)1 << 28)) kat_panic("replace result too large");
    char* out = (char*)kat_alloc(total + 1);
    size_t o = 0;
    for (size_t i = 0; i < ls; ) {
        size_t j = 0;
        if (i + lf <= ls)
            while (j < lf && s[i+j] == from[j]) j++;
        if (j == lf) {
            for (size_t k = 0; k < lt; k++) out[o++] = to[k];
            i += lf;
        } else out[o++] = s[i++];
    }
    out[o] = 0; return out;
}
/* s repeated n times in one allocation; n <= 0 gives "". Oversized
   results panic instead of overflowing size_t (wasm32) or OOMing. */
static KAT_MAYBE_UNUSED const char* kat_os_repeat(const char* s, int64_t n){
    size_t ls = kat_strlen(s);
    if (n <= 0 || ls == 0) {
        char* out = (char*)kat_alloc(1); out[0] = 0; return out;
    }
    if ((uint64_t)n > ((uint64_t)1 << 28) / (uint64_t)ls)
        kat_panic("repeat result too large");
    size_t total = ls * (size_t)n;
    char* out = (char*)kat_alloc(total + 1);
    for (int64_t r = 0; r < n; r++)
        for (size_t i = 0; i < ls; i++) out[(size_t)r * ls + i] = s[i];
    out[total] = 0; return out;
}
static KAT_MAYBE_UNUSED bool kat_os_starts_with(const char* s, const char* pre){
    size_t i = 0; while (pre[i]) { if (s[i] != pre[i]) return false; i++; }
    return true;
}
static KAT_MAYBE_UNUSED bool kat_os_ends_with(const char* s, const char* suf){
    size_t ls = kat_strlen(s), lf = kat_strlen(suf);
    if (lf > ls) return false;
    for (size_t i = 0; i < lf; i++) if (s[ls-lf+i] != suf[i]) return false;
    return true;
}
/* UTF-8 helpers. Kat str is byte-indexed (len/byteAt/substring count
   bytes), but no stdlib call may split a UTF-8 sequence or emit invalid
   UTF-8 from valid input. Invalid input bytes (files, TCP) pass through
   unchanged where possible; codepointAt rejects them with -1. */
static KAT_MAYBE_UNUSED int kat_utf8_cont(unsigned char c){ return (c & 0xC0) == 0x80; }
/* Decode the sequence at s[i] (i < ls). Returns its byte length and
   stores the codepoint, or 0 if invalid/truncated/overlong/surrogate. */
static KAT_MAYBE_UNUSED int kat_utf8_decode(const char* s, int64_t ls, int64_t i,
                           int64_t* cp){
    unsigned char c = (unsigned char)s[i];
    if (c < 0x80) { *cp = c; return 1; }
    int n; int64_t v, min_v;
    if ((c & 0xE0) == 0xC0)      { n = 2; v = c & 0x1F; min_v = 0x80; }
    else if ((c & 0xF0) == 0xE0) { n = 3; v = c & 0x0F; min_v = 0x800; }
    else if ((c & 0xF8) == 0xF0) { n = 4; v = c & 0x07; min_v = 0x10000; }
    else return 0;
    if (i + n > ls) return 0;
    for (int k = 1; k < n; k++) {
        unsigned char cc = (unsigned char)s[i + k];
        if (!kat_utf8_cont(cc)) return 0;
        v = (v << 6) | (cc & 0x3F);
    }
    if (v < min_v || v > 0x10FFFF || (v >= 0xD800 && v <= 0xDFFF))
        return 0;
    *cp = v; return n;
}
static KAT_MAYBE_UNUSED int kat_utf8_encode(char* out, int64_t cp){
    if (cp < 0x80) { out[0] = (char)cp; return 1; }
    if (cp < 0x800) {
        out[0] = (char)(0xC0 | (cp >> 6));
        out[1] = (char)(0x80 | (cp & 0x3F)); return 2;
    }
    if (cp < 0x10000) {
        out[0] = (char)(0xE0 | (cp >> 12));
        out[1] = (char)(0x80 | ((cp >> 6) & 0x3F));
        out[2] = (char)(0x80 | (cp & 0x3F)); return 3;
    }
    out[0] = (char)(0xF0 | (cp >> 18));
    out[1] = (char)(0x80 | ((cp >> 12) & 0x3F));
    out[2] = (char)(0x80 | ((cp >> 6) & 0x3F));
    out[3] = (char)(0x80 | (cp & 0x3F)); return 4;
}
/* chr(cp): the one-character string for a Unicode scalar value,
   UTF-8 encoded. Invalid values (negative, surrogate, > U+10FFFF)
   and 0 give "" -- str is NUL-terminated, so chr(0) cannot exist.
   For raw bytes use the buf_* API, not chr. */
static KAT_MAYBE_UNUSED const char* kat_os_chr(int64_t c){
    char* b = (char*)kat_alloc(5);
    if (c <= 0 || c > 0x10FFFF || (c >= 0xD800 && c <= 0xDFFF)) {
        b[0] = 0; return b;
    }
    b[kat_utf8_encode(b, c)] = 0; return b;
}
static KAT_MAYBE_UNUSED int64_t kat_os_byte_at(const char* s, int64_t i){
    if (i < 0 || i >= (int64_t)kat_strlen(s)) return 0;
    return (unsigned char)s[i];
}
/* Number of codepoints (invalid bytes count as one each). */
static KAT_MAYBE_UNUSED int64_t kat_os_char_count(const char* s){
    int64_t ls = (int64_t)kat_strlen(s), n = 0;
    for (int64_t i = 0; i < ls; i++)
        if (!kat_utf8_cont((unsigned char)s[i])) n++;
    return n;
}
/* Codepoint starting at byte index i, or -1 when i is out of bounds,
   inside a sequence, or the sequence is invalid. */
static KAT_MAYBE_UNUSED int64_t kat_os_codepoint_at(const char* s, int64_t i){
    int64_t ls = (int64_t)kat_strlen(s), cp;
    if (i < 0 || i >= ls) return -1;
    if (!kat_utf8_decode(s, ls, i, &cp)) return -1;
    return cp;
}
static KAT_MAYBE_UNUSED const char* kat_os_substring(const char* s, int64_t start, int64_t len){
    int64_t ls = (int64_t)kat_strlen(s);
    if (start < 0) start = 0;
    if (start > ls) start = ls;
    if (len < 0 || len > ls - start) len = ls - start;
    int64_t end = start + len;
    /* Snap inward to UTF-8 boundaries: start skips a partial leading
       character, end drops a partial trailing one. The result is a
       subset of the requested byte range and never splits a sequence
       (for valid UTF-8 input the result is valid UTF-8). */
    while (start < end && kat_utf8_cont((unsigned char)s[start])) start++;
    while (end > start && end < ls &&
           kat_utf8_cont((unsigned char)s[end])) end--;
    len = end - start;
    char* out = (char*)kat_alloc((size_t)len + 1);
    for (int64_t i = 0; i < len; i++) out[i] = s[start+i];
    out[len] = 0; return out;
}
/* Case mapping covers ASCII, Latin-1 letters, Greek, and Cyrillic --
   every mapping there preserves UTF-8 byte length, so it rewrites in
   place. Not full Unicode (no ß->SS, no Turkish i); other codepoints
   pass through unchanged. */
static KAT_MAYBE_UNUSED int64_t kat_case_map(int64_t cp, int up){
    if (up) {
        if (cp >= 'a' && cp <= 'z') return cp - 32;
        if (cp >= 0xE0 && cp <= 0xFE && cp != 0xF7) return cp - 32;
        if (cp == 0xFF) return 0x178;                    /* ÿ -> Ÿ */
        if (cp >= 0x3B1 && cp <= 0x3C1) return cp - 32;  /* α-ρ */
        if (cp >= 0x3C3 && cp <= 0x3CB) return cp - 32;  /* σ-ϋ */
        if (cp == 0x3C2) return 0x3A3;                   /* ς -> Σ */
        if (cp >= 0x430 && cp <= 0x44F) return cp - 32;  /* а-я */
        if (cp >= 0x450 && cp <= 0x45F) return cp - 80;  /* ѐ-џ */
    } else {
        if (cp >= 'A' && cp <= 'Z') return cp + 32;
        if (cp >= 0xC0 && cp <= 0xDE && cp != 0xD7) return cp + 32;
        if (cp == 0x178) return 0xFF;                    /* Ÿ -> ÿ */
        if (cp >= 0x391 && cp <= 0x3A1) return cp + 32;  /* Α-Ρ */
        if (cp >= 0x3A3 && cp <= 0x3AB) return cp + 32;  /* Σ-Ϋ */
        if (cp >= 0x410 && cp <= 0x42F) return cp + 32;  /* А-Я */
        if (cp >= 0x400 && cp <= 0x40F) return cp + 80;  /* Ѐ-Џ */
    }
    return cp;
}
static KAT_MAYBE_UNUSED const char* kat_os_case(const char* s, int up){
    int64_t n = (int64_t)kat_strlen(s);
    char* out = (char*)kat_alloc((size_t)n + 1);
    for (int64_t i = 0; i < n; i++) out[i] = s[i];
    out[n] = 0;
    for (int64_t i = 0; i < n; ) {
        int64_t cp; int w = kat_utf8_decode(out, n, i, &cp);
        if (!w) { i++; continue; }  /* invalid byte: leave as-is */
        int64_t mapped = kat_case_map(cp, up);
        if (mapped != cp) kat_utf8_encode(out + i, mapped);
        i += w;
    }
    return out;
}
static KAT_MAYBE_UNUSED const char* kat_os_to_upper(const char* s){ return kat_os_case(s, 1); }
static KAT_MAYBE_UNUSED const char* kat_os_to_lower(const char* s){ return kat_os_case(s, 0); }
static KAT_MAYBE_UNUSED int kat_is_space(char c){
    return c==' '||c=='\t'||c=='\n'||c=='\r'||c=='\v'||c=='\f';
}
/* ---- batteries: input, math constants, pad, split, atomic ---- */
static KAT_MAYBE_UNUSED double kat_os_pi(void){ return 3.141592653589793; }
static KAT_MAYBE_UNUSED double kat_os_e_const(void){ return 2.718281828459045; }
static KAT_MAYBE_UNUSED double kat_os_tau(void){ return 6.283185307179586; }
static KAT_MAYBE_UNUSED const char* kat_os_pad_start(const char* s, int64_t width, const char* pad){
    int64_t len = (int64_t)kat_strlen(s);
    if (len >= width || !pad[0]) return s;
    const char* out = s;
    while ((int64_t)kat_strlen(out) < width) out = kat_cat(pad, out);
    int64_t excess = (int64_t)kat_strlen(out) - width;
    return excess > 0 ? kat_os_substring(out, excess, width) : out;
}
static KAT_MAYBE_UNUSED const char* kat_os_pad_end(const char* s, int64_t width, const char* pad){
    int64_t len = (int64_t)kat_strlen(s);
    if (len >= width || !pad[0]) return s;
    const char* out = s;
    while ((int64_t)kat_strlen(out) < width) out = kat_cat(out, pad);
    return kat_os_substring(out, 0, width);
}
static KAT_MAYBE_UNUSED int64_t kat_split_count(const char* s, const char* sep){
    if (!sep[0]) return (int64_t)kat_strlen(s) + 1;
    int64_t count = 1;
    size_t sl = kat_strlen(sep);
    for (const char* p = s; *p; p++) {
        size_t i = 0;
        while (i < sl && p[i] == sep[i]) i++;
        if (i == sl) { count++; p += sl - 1; }
    }
    return count;
}
static KAT_MAYBE_UNUSED const char* kat_split_part(const char* s, const char* sep, int64_t idx){
    if (!sep[0]) {
        if (idx >= (int64_t)kat_strlen(s)) return "";
        return kat_os_substring(s, idx, 1);
    }
    size_t sl = kat_strlen(sep);
    const char* start = s;
    int64_t cur = 0;
    for (const char* p = s; ; p++) {
        size_t i = 0;
        while (i < sl && p[i] == sep[i]) i++;
        if (i == sl || !*p) {
            if (cur == idx)
                return kat_os_substring(start, 0, (int64_t)(p - start));
            if (!*p) return "";
            cur++;
            p += sl - 1;
            start = p + 1;
        }
    }
}
static KAT_MAYBE_UNUSED int64_t* kat_atomic_new(int64_t v){
    int64_t* p = (int64_t*)kat_raw_alloc(sizeof(int64_t));
    *p = v;
    return p;
}
static KAT_MAYBE_UNUSED int64_t kat_atomic_get(int64_t* p){
    return __atomic_load_n(p, __ATOMIC_SEQ_CST);
}
static KAT_MAYBE_UNUSED void kat_atomic_set(int64_t* p, int64_t v){
    __atomic_store_n(p, v, __ATOMIC_SEQ_CST);
}
static KAT_MAYBE_UNUSED int64_t kat_atomic_add(int64_t* p, int64_t v){
    return __atomic_add_fetch(p, v, __ATOMIC_SEQ_CST);
}
static KAT_MAYBE_UNUSED const char* kat_os_trim(const char* s){
    int64_t a = 0, b = (int64_t)kat_strlen(s);
    while (a < b && kat_is_space(s[a])) a++;
    while (b > a && kat_is_space(s[b-1])) b--;
    return kat_os_substring(s, a, b - a);
}
static KAT_MAYBE_UNUSED int64_t kat_os_parse_i64(const char* s){
    /* Saturates at INT64_MIN/MAX on overflow (no Result type yet). */
    int neg = 0; uint64_t v = 0; size_t i = 0;
    while (s[i]==' '||s[i]=='\t') i++;
    if (s[i]=='-'){ neg=1; i++; } else if (s[i]=='+') i++;
    uint64_t cap = neg ? (uint64_t)9223372036854775808ULL
                       : (uint64_t)9223372036854775807ULL;
    while (s[i]>='0' && s[i]<='9'){
        uint64_t d = (uint64_t)(s[i++] - '0');
        if (v > (cap - d) / 10) v = cap;
        else v = v * 10 + d;
    }
    return neg ? kat_from_u64(0 - v) : (int64_t)v;
}
static KAT_MAYBE_UNUSED double kat_os_parse_f64(const char* s){
#ifdef KAT_WASM
    double sign = 1, v = 0, frac = 0, div = 1; size_t i = 0;
    while (s[i]==' '||s[i]=='\t') i++;
    if (s[i]=='-'){ sign=-1; i++; } else if (s[i]=='+') i++;
    while (s[i]>='0' && s[i]<='9') v = v*10 + (s[i++]-'0');
    if (s[i]=='.'){ i++; while (s[i]>='0' && s[i]<='9'){ frac = frac*10 + (s[i++]-'0'); div *= 10; } }
    return sign * (v + frac/div);
#else
    return strtod(s, NULL);
#endif
}
#ifdef KAT_WASM
#define KAT_MAIN __attribute__((export_name("main"))) int kat_entry(void)
#else
#define KAT_MAIN int main(int argc, char** argv)
#endif
#if KAT_GC
extern void* kat_stack_base;
#endif

typedef struct KatE_Tag KatE_Tag;
typedef struct KatE_Result_lt_i64_c_str_gt KatE_Result_lt_i64_c_str_gt;
typedef struct KatColl_Map_lt_str_c_i64_gt KatColl_Map_lt_str_c_i64_gt;
typedef struct KatColl_Vec_lt_Vec_lt_str_gt_gt KatColl_Vec_lt_Vec_lt_str_gt_gt;
typedef struct KatColl_Vec_lt_i64_gt KatColl_Vec_lt_i64_gt;
typedef struct KatColl_Vec_lt_str_gt KatColl_Vec_lt_str_gt;
typedef struct { void* fn; void* env; } KatClosure_fn_i64_gt_bool;
typedef struct { void* fn; void* env; } KatClosure_fn_i64_gt_i64;
typedef struct { int64_t* impl; } KatAtomicI64;
struct KatE_Tag { int64_t tag; union {
        const char* kat_v_Named;
        int64_t kat_v_Count;
    } v; };
struct KatE_Result_lt_i64_c_str_gt { int64_t tag; union {
        int64_t kat_v_Ok;
        const char* kat_v_Err;
    } v; };
struct KatColl_Vec_lt_i64_gt { int64_t* data; int64_t len; int64_t cap; };
typedef struct { const char* key; int64_t val; bool used; bool tomb; } KatColl_Map_lt_str_c_i64_gtEntry;
struct KatColl_Map_lt_str_c_i64_gt { KatColl_Map_lt_str_c_i64_gtEntry* entries; int64_t len; int64_t cap; int64_t filled; };
struct KatColl_Vec_lt_str_gt { const char** data; int64_t len; int64_t cap; };
struct KatColl_Vec_lt_Vec_lt_str_gt_gt { KatColl_Vec_lt_str_gt* data; int64_t len; int64_t cap; };
static KAT_MAYBE_UNUSED void kat_drop_str(const char* v);
static KAT_MAYBE_UNUSED void kat_drop_Map_lt_str_c_i64_gt(KatColl_Map_lt_str_c_i64_gt v);
static KAT_MAYBE_UNUSED void kat_drop_Result_lt_i64_c_str_gt(KatE_Result_lt_i64_c_str_gt v);
static KAT_MAYBE_UNUSED void kat_drop_Tag(KatE_Tag v);
static KAT_MAYBE_UNUSED void kat_drop_Vec_lt_str_gt(KatColl_Vec_lt_str_gt v);
static KAT_MAYBE_UNUSED void kat_drop_Vec_lt_Vec_lt_str_gt_gt(KatColl_Vec_lt_Vec_lt_str_gt_gt v);
static KAT_MAYBE_UNUSED void kat_drop_Vec_lt_i64_gt(KatColl_Vec_lt_i64_gt v);
static KAT_MAYBE_UNUSED void kat_drop_fn_i64_gt_bool(KatClosure_fn_i64_gt_bool v);
static KAT_MAYBE_UNUSED void kat_drop_fn_i64_gt_i64(KatClosure_fn_i64_gt_i64 v);

static KAT_MAYBE_UNUSED KatColl_Map_lt_str_c_i64_gt kat_coll_Map_lt_str_c_i64_gt_new(void) { KatColl_Map_lt_str_c_i64_gt m; m.entries = 0; m.len = 0; m.cap = 0; m.filled = 0; return m; }
static KAT_MAYBE_UNUSED int64_t kat_coll_Map_lt_str_c_i64_gt_slot(KatColl_Map_lt_str_c_i64_gt* m, const char* key) {
    int64_t mask = m->cap - 1;
    int64_t i = (int64_t)(kat_hash_str(key) & (uint64_t)mask);
    int64_t first_tomb = -1;
    for (;;) {
        KatColl_Map_lt_str_c_i64_gtEntry* e = &m->entries[i];
        if (!e->used && !e->tomb)
            return first_tomb >= 0 ? first_tomb : i;
        if (e->tomb && first_tomb < 0) first_tomb = i;
        if (e->used && (kat_strcmp(e->key, key) == 0)) return i;
        i = (i + 1) & mask;
    }
}
static KAT_MAYBE_UNUSED void kat_coll_Map_lt_str_c_i64_gt_grow(KatColl_Map_lt_str_c_i64_gt* m) {
    int64_t nc = m->cap ? m->cap * 2 : 16;
    KatColl_Map_lt_str_c_i64_gtEntry* ne = (KatColl_Map_lt_str_c_i64_gtEntry*)kat_alloc((size_t)nc * sizeof(KatColl_Map_lt_str_c_i64_gtEntry));
    if (!ne) kat_panic("out of memory");
    memset(ne, 0, (size_t)nc * sizeof(KatColl_Map_lt_str_c_i64_gtEntry));
    KatColl_Map_lt_str_c_i64_gtEntry* old = m->entries; int64_t oc = m->cap;
    m->entries = ne; m->cap = nc; m->filled = m->len;
    for (int64_t i = 0; i < oc; i++) {
        if (!old[i].used) continue;
        const char* key = old[i].key;
        int64_t s = kat_coll_Map_lt_str_c_i64_gt_slot(m, key);
        m->entries[s] = old[i];
    }
#if !KAT_GC
    if (old) kat_drop_ptr(old);
#endif
}
static KAT_MAYBE_UNUSED void kat_coll_Map_lt_str_c_i64_gt_set(KatColl_Map_lt_str_c_i64_gt* m, const char* key, int64_t val) {
    if (m->cap == 0 || (m->filled + 1) * 10 > m->cap * 7) kat_coll_Map_lt_str_c_i64_gt_grow(m);
    int64_t s = kat_coll_Map_lt_str_c_i64_gt_slot(m, key);
    KatColl_Map_lt_str_c_i64_gtEntry* e = &m->entries[s];
    if (!e->used) {
        if (!e->tomb) m->filled++;
        e->key = key; e->used = true; e->tomb = false; m->len++;
    } else {
#if !KAT_GC
        
        if (memcmp(&e->key, &key, sizeof(const char*)) != 0) kat_drop_str(key);
#endif
    }
    e->val = val;
}
static KAT_MAYBE_UNUSED int64_t* kat_coll_Map_lt_str_c_i64_gt_get_ptr(KatColl_Map_lt_str_c_i64_gt* m, const char* key) {
    if (m->cap == 0) return 0;
    int64_t s = kat_coll_Map_lt_str_c_i64_gt_slot(m, key);
    return m->entries[s].used ? &m->entries[s].val : 0;
}
static KAT_MAYBE_UNUSED int64_t kat_coll_Map_lt_str_c_i64_gt_get(KatColl_Map_lt_str_c_i64_gt* m, const char* key) {
    int64_t* p = kat_coll_Map_lt_str_c_i64_gt_get_ptr(m, key);
    if (!p) kat_panic("Map key not found");
    return *p;
}
static KAT_MAYBE_UNUSED int64_t kat_coll_Map_lt_str_c_i64_gt_getOr(KatColl_Map_lt_str_c_i64_gt* m, const char* key, int64_t dflt) {
    int64_t* p = kat_coll_Map_lt_str_c_i64_gt_get_ptr(m, key);
    return p ? *p : dflt;
}
static KAT_MAYBE_UNUSED int64_t* kat_coll_Map_lt_str_c_i64_gt_get_or_ptr(KatColl_Map_lt_str_c_i64_gt* m, const char* key, int64_t* dflt) {
    int64_t* p = kat_coll_Map_lt_str_c_i64_gt_get_ptr(m, key);
    return p ? p : dflt;
}
static KAT_MAYBE_UNUSED bool kat_coll_Map_lt_str_c_i64_gt_has(KatColl_Map_lt_str_c_i64_gt* m, const char* key) { return kat_coll_Map_lt_str_c_i64_gt_get_ptr(m, key) != 0; }
static KAT_MAYBE_UNUSED bool kat_coll_Map_lt_str_c_i64_gt_remove(KatColl_Map_lt_str_c_i64_gt* m, const char* key) {
    if (m->cap == 0) return false;
    int64_t s = kat_coll_Map_lt_str_c_i64_gt_slot(m, key);
    KatColl_Map_lt_str_c_i64_gtEntry* e = &m->entries[s];
    if (!e->used) return false;
#if !KAT_GC
    kat_drop_str(e->key); 
#endif
    e->used = false; e->tomb = true; m->len--;
    return true;
}
static KAT_MAYBE_UNUSED void kat_coll_Map_lt_str_c_i64_gt_clear(KatColl_Map_lt_str_c_i64_gt* m) {
#if !KAT_GC
    for (int64_t i = 0; i < m->cap; i++) if (m->entries[i].used) {
        kat_drop_str(m->entries[i].key);
        
    }
#endif
    if (m->entries) memset(m->entries, 0, (size_t)m->cap * sizeof(KatColl_Map_lt_str_c_i64_gtEntry));
    m->len = 0; m->filled = 0;
}


static KAT_MAYBE_UNUSED KatColl_Vec_lt_Vec_lt_str_gt_gt kat_coll_Vec_lt_Vec_lt_str_gt_gt_new(void) { KatColl_Vec_lt_Vec_lt_str_gt_gt v; v.data = 0; v.len = 0; v.cap = 0; return v; }
static KAT_MAYBE_UNUSED void kat_coll_Vec_lt_Vec_lt_str_gt_gt_push(KatColl_Vec_lt_Vec_lt_str_gt_gt* v, KatColl_Vec_lt_str_gt x) {
    if (v->len == v->cap) {
        int64_t nc = v->cap ? v->cap * 2 : 8;
        KatColl_Vec_lt_str_gt* nd = (KatColl_Vec_lt_str_gt*)kat_alloc((size_t)nc * sizeof(KatColl_Vec_lt_str_gt));
        if (!nd) kat_panic("out of memory");
        if (v->data) {
            memcpy(nd, v->data, (size_t)v->len * sizeof(KatColl_Vec_lt_str_gt));
#if !KAT_GC
            kat_drop_ptr(v->data);
#endif
        }
        v->data = nd; v->cap = nc;
    }
    v->data[v->len++] = x;
}
static KAT_MAYBE_UNUSED KatColl_Vec_lt_str_gt kat_coll_Vec_lt_Vec_lt_str_gt_gt_pop(KatColl_Vec_lt_Vec_lt_str_gt_gt* v) {
    if (v->len == 0) kat_panic("pop from empty Vec");
    return v->data[--v->len];
}
static KAT_MAYBE_UNUSED KatColl_Vec_lt_str_gt* kat_coll_Vec_lt_Vec_lt_str_gt_gt_at(KatColl_Vec_lt_Vec_lt_str_gt_gt* v, int64_t i) {
    return &v->data[kat_check_index(i, v->len)];
}
static KAT_MAYBE_UNUSED KatColl_Vec_lt_str_gt kat_coll_Vec_lt_Vec_lt_str_gt_gt_get(KatColl_Vec_lt_Vec_lt_str_gt_gt* v, int64_t i) { return *kat_coll_Vec_lt_Vec_lt_str_gt_gt_at(v, i); }
static KAT_MAYBE_UNUSED void kat_coll_Vec_lt_Vec_lt_str_gt_gt_set(KatColl_Vec_lt_Vec_lt_str_gt_gt* v, int64_t i, KatColl_Vec_lt_str_gt x) {
    KatColl_Vec_lt_str_gt* p = kat_coll_Vec_lt_Vec_lt_str_gt_gt_at(v, i);
#if !KAT_GC
    if (memcmp(p, &x, sizeof(KatColl_Vec_lt_str_gt)) != 0) kat_drop_Vec_lt_str_gt(*p);
#endif
    *p = x;
}
static KAT_MAYBE_UNUSED void kat_coll_Vec_lt_Vec_lt_str_gt_gt_clear(KatColl_Vec_lt_Vec_lt_str_gt_gt* v) {
#if !KAT_GC
    for (int64_t i = 0; i < v->len; i++) kat_drop_Vec_lt_str_gt(v->data[i]);
#endif
    v->len = 0;
}
static KAT_MAYBE_UNUSED int kat_coll_Vec_lt_Vec_lt_str_gt_gt_cmp(const void* a, const void* b) {
    KatColl_Vec_lt_str_gt x = *(KatColl_Vec_lt_str_gt*)a; KatColl_Vec_lt_str_gt y = *(KatColl_Vec_lt_str_gt*)b;
    (void)x; (void)y;
    return 0; /* sort rejects this elem */
}
static KAT_MAYBE_UNUSED void kat_coll_Vec_lt_Vec_lt_str_gt_gt_sort(KatColl_Vec_lt_Vec_lt_str_gt_gt* v) {
    kat_coll_sort(v->data, v->len, sizeof(KatColl_Vec_lt_str_gt), kat_coll_Vec_lt_Vec_lt_str_gt_gt_cmp);
}
static KAT_MAYBE_UNUSED void kat_coll_Vec_lt_Vec_lt_str_gt_gt_reverse(KatColl_Vec_lt_Vec_lt_str_gt_gt* v) {
    for (int64_t i = 0, j = v->len - 1; i < j; i++, j--) {
        KatColl_Vec_lt_str_gt t = v->data[i]; v->data[i] = v->data[j]; v->data[j] = t;
    }
}
static KAT_MAYBE_UNUSED void kat_coll_Vec_lt_Vec_lt_str_gt_gt_shuffle(KatColl_Vec_lt_Vec_lt_str_gt_gt* v) {
    for (int64_t i = v->len - 1; i > 0; i--) {
        int64_t j = kat_os_random_i64(0, i);
        KatColl_Vec_lt_str_gt t = v->data[i]; v->data[i] = v->data[j]; v->data[j] = t;
    }
}
static KAT_MAYBE_UNUSED int64_t kat_coll_Vec_lt_Vec_lt_str_gt_gt_indexOf(KatColl_Vec_lt_Vec_lt_str_gt_gt* v, KatColl_Vec_lt_str_gt x) {
    (void)x;
    for (int64_t i = 0; i < v->len; i++)
        if (0 /* contains rejects this elem */) return i;
    return -1;
}
static KAT_MAYBE_UNUSED bool kat_coll_Vec_lt_Vec_lt_str_gt_gt_contains(KatColl_Vec_lt_Vec_lt_str_gt_gt* v, KatColl_Vec_lt_str_gt x) {
    return kat_coll_Vec_lt_Vec_lt_str_gt_gt_indexOf(v, x) >= 0;
}
static KAT_MAYBE_UNUSED void kat_coll_Vec_lt_Vec_lt_str_gt_gt_insert(KatColl_Vec_lt_Vec_lt_str_gt_gt* v, int64_t i, KatColl_Vec_lt_str_gt x) {
    if (i < 0 || i > v->len)
        kat_panic("insert index out of bounds for Vec");
    kat_coll_Vec_lt_Vec_lt_str_gt_gt_push(v, x);
    memmove(&v->data[i + 1], &v->data[i],
            (size_t)(v->len - 1 - i) * sizeof(KatColl_Vec_lt_str_gt));
    v->data[i] = x;
}
static KAT_MAYBE_UNUSED KatColl_Vec_lt_str_gt kat_coll_Vec_lt_Vec_lt_str_gt_gt_remove(KatColl_Vec_lt_Vec_lt_str_gt_gt* v, int64_t i) {
    KatColl_Vec_lt_str_gt x = *kat_coll_Vec_lt_Vec_lt_str_gt_gt_at(v, i);
    memmove(&v->data[i], &v->data[i + 1],
            (size_t)(v->len - 1 - i) * sizeof(KatColl_Vec_lt_str_gt));
    v->len--;
    return x;
}
static KAT_MAYBE_UNUSED KatColl_Vec_lt_str_gt* kat_coll_Vec_lt_Vec_lt_str_gt_gt_first_ptr(KatColl_Vec_lt_Vec_lt_str_gt_gt* v) {
    if (v->len == 0) kat_panic("first of empty Vec");
    return &v->data[0];
}
static KAT_MAYBE_UNUSED KatColl_Vec_lt_str_gt* kat_coll_Vec_lt_Vec_lt_str_gt_gt_last_ptr(KatColl_Vec_lt_Vec_lt_str_gt_gt* v) {
    if (v->len == 0) kat_panic("last of empty Vec");
    return &v->data[v->len - 1];
}
static KAT_MAYBE_UNUSED KatColl_Vec_lt_str_gt kat_coll_Vec_lt_Vec_lt_str_gt_gt_first(KatColl_Vec_lt_Vec_lt_str_gt_gt* v) { return *kat_coll_Vec_lt_Vec_lt_str_gt_gt_first_ptr(v); }
static KAT_MAYBE_UNUSED KatColl_Vec_lt_str_gt kat_coll_Vec_lt_Vec_lt_str_gt_gt_last(KatColl_Vec_lt_Vec_lt_str_gt_gt* v) { return *kat_coll_Vec_lt_Vec_lt_str_gt_gt_last_ptr(v); }


static KAT_MAYBE_UNUSED KatColl_Vec_lt_i64_gt kat_coll_Vec_lt_i64_gt_new(void) { KatColl_Vec_lt_i64_gt v; v.data = 0; v.len = 0; v.cap = 0; return v; }
static KAT_MAYBE_UNUSED void kat_coll_Vec_lt_i64_gt_push(KatColl_Vec_lt_i64_gt* v, int64_t x) {
    if (v->len == v->cap) {
        int64_t nc = v->cap ? v->cap * 2 : 8;
        int64_t* nd = (int64_t*)kat_alloc((size_t)nc * sizeof(int64_t));
        if (!nd) kat_panic("out of memory");
        if (v->data) {
            memcpy(nd, v->data, (size_t)v->len * sizeof(int64_t));
#if !KAT_GC
            kat_drop_ptr(v->data);
#endif
        }
        v->data = nd; v->cap = nc;
    }
    v->data[v->len++] = x;
}
static KAT_MAYBE_UNUSED int64_t kat_coll_Vec_lt_i64_gt_pop(KatColl_Vec_lt_i64_gt* v) {
    if (v->len == 0) kat_panic("pop from empty Vec");
    return v->data[--v->len];
}
static KAT_MAYBE_UNUSED int64_t* kat_coll_Vec_lt_i64_gt_at(KatColl_Vec_lt_i64_gt* v, int64_t i) {
    return &v->data[kat_check_index(i, v->len)];
}
static KAT_MAYBE_UNUSED int64_t kat_coll_Vec_lt_i64_gt_get(KatColl_Vec_lt_i64_gt* v, int64_t i) { return *kat_coll_Vec_lt_i64_gt_at(v, i); }
static KAT_MAYBE_UNUSED void kat_coll_Vec_lt_i64_gt_set(KatColl_Vec_lt_i64_gt* v, int64_t i, int64_t x) {
    int64_t* p = kat_coll_Vec_lt_i64_gt_at(v, i);
#if !KAT_GC
    if (memcmp(p, &x, sizeof(int64_t)) != 0) 
#endif
    *p = x;
}
static KAT_MAYBE_UNUSED void kat_coll_Vec_lt_i64_gt_clear(KatColl_Vec_lt_i64_gt* v) {
#if !KAT_GC
    for (int64_t i = 0; i < v->len; i++) 
#endif
    v->len = 0;
}
static KAT_MAYBE_UNUSED int kat_coll_Vec_lt_i64_gt_cmp(const void* a, const void* b) {
    int64_t x = *(int64_t*)a; int64_t y = *(int64_t*)b;
    (void)x; (void)y;
    return (x > y) - (x < y);
}
static KAT_MAYBE_UNUSED void kat_coll_Vec_lt_i64_gt_sort(KatColl_Vec_lt_i64_gt* v) {
    kat_coll_sort(v->data, v->len, sizeof(int64_t), kat_coll_Vec_lt_i64_gt_cmp);
}
static KAT_MAYBE_UNUSED void kat_coll_Vec_lt_i64_gt_reverse(KatColl_Vec_lt_i64_gt* v) {
    for (int64_t i = 0, j = v->len - 1; i < j; i++, j--) {
        int64_t t = v->data[i]; v->data[i] = v->data[j]; v->data[j] = t;
    }
}
static KAT_MAYBE_UNUSED void kat_coll_Vec_lt_i64_gt_shuffle(KatColl_Vec_lt_i64_gt* v) {
    for (int64_t i = v->len - 1; i > 0; i--) {
        int64_t j = kat_os_random_i64(0, i);
        int64_t t = v->data[i]; v->data[i] = v->data[j]; v->data[j] = t;
    }
}
static KAT_MAYBE_UNUSED int64_t kat_coll_Vec_lt_i64_gt_indexOf(KatColl_Vec_lt_i64_gt* v, int64_t x) {
    (void)x;
    for (int64_t i = 0; i < v->len; i++)
        if (v->data[i] == x) return i;
    return -1;
}
static KAT_MAYBE_UNUSED bool kat_coll_Vec_lt_i64_gt_contains(KatColl_Vec_lt_i64_gt* v, int64_t x) {
    return kat_coll_Vec_lt_i64_gt_indexOf(v, x) >= 0;
}
static KAT_MAYBE_UNUSED void kat_coll_Vec_lt_i64_gt_insert(KatColl_Vec_lt_i64_gt* v, int64_t i, int64_t x) {
    if (i < 0 || i > v->len)
        kat_panic("insert index out of bounds for Vec");
    kat_coll_Vec_lt_i64_gt_push(v, x);
    memmove(&v->data[i + 1], &v->data[i],
            (size_t)(v->len - 1 - i) * sizeof(int64_t));
    v->data[i] = x;
}
static KAT_MAYBE_UNUSED int64_t kat_coll_Vec_lt_i64_gt_remove(KatColl_Vec_lt_i64_gt* v, int64_t i) {
    int64_t x = *kat_coll_Vec_lt_i64_gt_at(v, i);
    memmove(&v->data[i], &v->data[i + 1],
            (size_t)(v->len - 1 - i) * sizeof(int64_t));
    v->len--;
    return x;
}
static KAT_MAYBE_UNUSED int64_t* kat_coll_Vec_lt_i64_gt_first_ptr(KatColl_Vec_lt_i64_gt* v) {
    if (v->len == 0) kat_panic("first of empty Vec");
    return &v->data[0];
}
static KAT_MAYBE_UNUSED int64_t* kat_coll_Vec_lt_i64_gt_last_ptr(KatColl_Vec_lt_i64_gt* v) {
    if (v->len == 0) kat_panic("last of empty Vec");
    return &v->data[v->len - 1];
}
static KAT_MAYBE_UNUSED int64_t kat_coll_Vec_lt_i64_gt_first(KatColl_Vec_lt_i64_gt* v) { return *kat_coll_Vec_lt_i64_gt_first_ptr(v); }
static KAT_MAYBE_UNUSED int64_t kat_coll_Vec_lt_i64_gt_last(KatColl_Vec_lt_i64_gt* v) { return *kat_coll_Vec_lt_i64_gt_last_ptr(v); }


static KAT_MAYBE_UNUSED KatColl_Vec_lt_str_gt kat_coll_Vec_lt_str_gt_new(void) { KatColl_Vec_lt_str_gt v; v.data = 0; v.len = 0; v.cap = 0; return v; }
static KAT_MAYBE_UNUSED void kat_coll_Vec_lt_str_gt_push(KatColl_Vec_lt_str_gt* v, const char* x) {
    if (v->len == v->cap) {
        int64_t nc = v->cap ? v->cap * 2 : 8;
        const char** nd = (const char**)kat_alloc((size_t)nc * sizeof(const char*));
        if (!nd) kat_panic("out of memory");
        if (v->data) {
            memcpy(nd, v->data, (size_t)v->len * sizeof(const char*));
#if !KAT_GC
            kat_drop_ptr(v->data);
#endif
        }
        v->data = nd; v->cap = nc;
    }
    v->data[v->len++] = x;
}
static KAT_MAYBE_UNUSED const char* kat_coll_Vec_lt_str_gt_pop(KatColl_Vec_lt_str_gt* v) {
    if (v->len == 0) kat_panic("pop from empty Vec");
    return v->data[--v->len];
}
static KAT_MAYBE_UNUSED const char** kat_coll_Vec_lt_str_gt_at(KatColl_Vec_lt_str_gt* v, int64_t i) {
    return &v->data[kat_check_index(i, v->len)];
}
static KAT_MAYBE_UNUSED const char* kat_coll_Vec_lt_str_gt_get(KatColl_Vec_lt_str_gt* v, int64_t i) { return *kat_coll_Vec_lt_str_gt_at(v, i); }
static KAT_MAYBE_UNUSED void kat_coll_Vec_lt_str_gt_set(KatColl_Vec_lt_str_gt* v, int64_t i, const char* x) {
    const char** p = kat_coll_Vec_lt_str_gt_at(v, i);
#if !KAT_GC
    if (memcmp(p, &x, sizeof(const char*)) != 0) kat_drop_str(*p);
#endif
    *p = x;
}
static KAT_MAYBE_UNUSED void kat_coll_Vec_lt_str_gt_clear(KatColl_Vec_lt_str_gt* v) {
#if !KAT_GC
    for (int64_t i = 0; i < v->len; i++) kat_drop_str(v->data[i]);
#endif
    v->len = 0;
}
static KAT_MAYBE_UNUSED int kat_coll_Vec_lt_str_gt_cmp(const void* a, const void* b) {
    const char* x = *(const char**)a; const char* y = *(const char**)b;
    (void)x; (void)y;
    return kat_strcmp(x, y);
}
static KAT_MAYBE_UNUSED void kat_coll_Vec_lt_str_gt_sort(KatColl_Vec_lt_str_gt* v) {
    kat_coll_sort(v->data, v->len, sizeof(const char*), kat_coll_Vec_lt_str_gt_cmp);
}
static KAT_MAYBE_UNUSED void kat_coll_Vec_lt_str_gt_reverse(KatColl_Vec_lt_str_gt* v) {
    for (int64_t i = 0, j = v->len - 1; i < j; i++, j--) {
        const char* t = v->data[i]; v->data[i] = v->data[j]; v->data[j] = t;
    }
}
static KAT_MAYBE_UNUSED void kat_coll_Vec_lt_str_gt_shuffle(KatColl_Vec_lt_str_gt* v) {
    for (int64_t i = v->len - 1; i > 0; i--) {
        int64_t j = kat_os_random_i64(0, i);
        const char* t = v->data[i]; v->data[i] = v->data[j]; v->data[j] = t;
    }
}
static KAT_MAYBE_UNUSED int64_t kat_coll_Vec_lt_str_gt_indexOf(KatColl_Vec_lt_str_gt* v, const char* x) {
    (void)x;
    for (int64_t i = 0; i < v->len; i++)
        if (kat_strcmp(v->data[i], x) == 0) return i;
    return -1;
}
static KAT_MAYBE_UNUSED bool kat_coll_Vec_lt_str_gt_contains(KatColl_Vec_lt_str_gt* v, const char* x) {
    return kat_coll_Vec_lt_str_gt_indexOf(v, x) >= 0;
}
static KAT_MAYBE_UNUSED void kat_coll_Vec_lt_str_gt_insert(KatColl_Vec_lt_str_gt* v, int64_t i, const char* x) {
    if (i < 0 || i > v->len)
        kat_panic("insert index out of bounds for Vec");
    kat_coll_Vec_lt_str_gt_push(v, x);
    memmove(&v->data[i + 1], &v->data[i],
            (size_t)(v->len - 1 - i) * sizeof(const char*));
    v->data[i] = x;
}
static KAT_MAYBE_UNUSED const char* kat_coll_Vec_lt_str_gt_remove(KatColl_Vec_lt_str_gt* v, int64_t i) {
    const char* x = *kat_coll_Vec_lt_str_gt_at(v, i);
    memmove(&v->data[i], &v->data[i + 1],
            (size_t)(v->len - 1 - i) * sizeof(const char*));
    v->len--;
    return x;
}
static KAT_MAYBE_UNUSED const char** kat_coll_Vec_lt_str_gt_first_ptr(KatColl_Vec_lt_str_gt* v) {
    if (v->len == 0) kat_panic("first of empty Vec");
    return &v->data[0];
}
static KAT_MAYBE_UNUSED const char** kat_coll_Vec_lt_str_gt_last_ptr(KatColl_Vec_lt_str_gt* v) {
    if (v->len == 0) kat_panic("last of empty Vec");
    return &v->data[v->len - 1];
}
static KAT_MAYBE_UNUSED const char* kat_coll_Vec_lt_str_gt_first(KatColl_Vec_lt_str_gt* v) { return *kat_coll_Vec_lt_str_gt_first_ptr(v); }
static KAT_MAYBE_UNUSED const char* kat_coll_Vec_lt_str_gt_last(KatColl_Vec_lt_str_gt* v) { return *kat_coll_Vec_lt_str_gt_last_ptr(v); }

static KAT_MAYBE_UNUSED void kat_drop_str(const char* v) { kat_drop_ptr(v); }
static KAT_MAYBE_UNUSED void kat_drop_Map_lt_str_c_i64_gt(KatColl_Map_lt_str_c_i64_gt v) { for (int64_t i = 0; i < v.cap; i++) if (v.entries[i].used) { kat_drop_str(v.entries[i].key); } kat_drop_ptr(v.entries); }
static KAT_MAYBE_UNUSED void kat_drop_Result_lt_i64_c_str_gt(KatE_Result_lt_i64_c_str_gt v) { switch (v.tag) { case 0: break; case 1: kat_drop_str(v.v.kat_v_Err); break; default: break; } }
static KAT_MAYBE_UNUSED void kat_drop_Tag(KatE_Tag v) { switch (v.tag) { case 0: kat_drop_str(v.v.kat_v_Named); break; case 1: break; case 2: break; default: break; } }
static KAT_MAYBE_UNUSED void kat_drop_Vec_lt_str_gt(KatColl_Vec_lt_str_gt v) { for (int64_t i = 0; i < v.len; i++) kat_drop_str(v.data[i]); kat_drop_ptr(v.data); }
static KAT_MAYBE_UNUSED void kat_drop_Vec_lt_Vec_lt_str_gt_gt(KatColl_Vec_lt_Vec_lt_str_gt_gt v) { for (int64_t i = 0; i < v.len; i++) kat_drop_Vec_lt_str_gt(v.data[i]); kat_drop_ptr(v.data); }
static KAT_MAYBE_UNUSED void kat_drop_Vec_lt_i64_gt(KatColl_Vec_lt_i64_gt v) { kat_drop_ptr(v.data); }
static KAT_MAYBE_UNUSED void kat_drop_fn_i64_gt_bool(KatClosure_fn_i64_gt_bool v) { kat_drop_ptr(v.env); }
static KAT_MAYBE_UNUSED void kat_drop_fn_i64_gt_i64(KatClosure_fn_i64_gt_i64 v) { kat_drop_ptr(v.env); }
static KAT_MAYBE_UNUSED void kat_swap_const_char_(const char** a, const char** b) { const char* t = *a; *a = *b; *b = t; }
static KAT_MAYBE_UNUSED const char* kat_enum_name_Tag(KatE_Tag kat_e);
static KAT_MAYBE_UNUSED int kat_cmp_Tag(KatE_Tag a, KatE_Tag b);
static KAT_MAYBE_UNUSED bool kat_eq_KatE_Tag(KatE_Tag a, KatE_Tag b);
static KAT_MAYBE_UNUSED const char* kat_enum_name_Result_lt_i64_c_str_gt(KatE_Result_lt_i64_c_str_gt kat_e);
static KAT_MAYBE_UNUSED int kat_cmp_Result_lt_i64_c_str_gt(KatE_Result_lt_i64_c_str_gt a, KatE_Result_lt_i64_c_str_gt b);
static KAT_MAYBE_UNUSED bool kat_eq_KatE_Result_lt_i64_c_str_gt(KatE_Result_lt_i64_c_str_gt a, KatE_Result_lt_i64_c_str_gt b);
static KAT_MAYBE_UNUSED const char* kat_enum_name_Tag(KatE_Tag kat_e) { switch (kat_e.tag) { case 0: return kat_cat(kat_cat("Named(", kat_cat(kat_cat("\"", kat_e.v.kat_v_Named), "\"")), ")"); case 1: return kat_cat(kat_cat("Count(", kat_i64_str(kat_e.v.kat_v_Count)), ")"); case 2: return "Unit"; default: return "Tag.?"; } }
static KAT_MAYBE_UNUSED int kat_cmp_Tag(KatE_Tag a, KatE_Tag b) { if (a.tag != b.tag) return (a.tag > b.tag) - (a.tag < b.tag); switch (a.tag) { case 0: return kat_strcmp(a.v.kat_v_Named, b.v.kat_v_Named); case 1: return ((a.v.kat_v_Count > b.v.kat_v_Count) - (a.v.kat_v_Count < b.v.kat_v_Count)); case 2: return 0; default: return 0; } }
static KAT_MAYBE_UNUSED bool kat_eq_KatE_Tag(KatE_Tag a, KatE_Tag b) { if (a.tag != b.tag) return false; switch (a.tag) { case 0: return (kat_strcmp(a.v.kat_v_Named, b.v.kat_v_Named) == 0); case 1: return (a.v.kat_v_Count == b.v.kat_v_Count); case 2: return true; default: return true; } }
static KAT_MAYBE_UNUSED const char* kat_enum_name_Result_lt_i64_c_str_gt(KatE_Result_lt_i64_c_str_gt kat_e) { switch (kat_e.tag) { case 0: return kat_cat(kat_cat("Ok(", kat_i64_str(kat_e.v.kat_v_Ok)), ")"); case 1: return kat_cat(kat_cat("Err(", kat_cat(kat_cat("\"", kat_e.v.kat_v_Err), "\"")), ")"); default: return "Result<i64,str>.?"; } }
static KAT_MAYBE_UNUSED int kat_cmp_Result_lt_i64_c_str_gt(KatE_Result_lt_i64_c_str_gt a, KatE_Result_lt_i64_c_str_gt b) { if (a.tag != b.tag) return (a.tag > b.tag) - (a.tag < b.tag); switch (a.tag) { case 0: return ((a.v.kat_v_Ok > b.v.kat_v_Ok) - (a.v.kat_v_Ok < b.v.kat_v_Ok)); case 1: return kat_strcmp(a.v.kat_v_Err, b.v.kat_v_Err); default: return 0; } }
static KAT_MAYBE_UNUSED bool kat_eq_KatE_Result_lt_i64_c_str_gt(KatE_Result_lt_i64_c_str_gt a, KatE_Result_lt_i64_c_str_gt b) { if (a.tag != b.tag) return false; switch (a.tag) { case 0: return (a.v.kat_v_Ok == b.v.kat_v_Ok); case 1: return (kat_strcmp(a.v.kat_v_Err, b.v.kat_v_Err) == 0); default: return true; } }
typedef struct { char kat_empty_; } KatEnv_0;
static KAT_MAYBE_UNUSED int64_t kat_closure_0(KatEnv_0* kat_env, int64_t kat_v_x);
typedef struct { char kat_empty_; } KatEnv_1;
static KAT_MAYBE_UNUSED bool kat_closure_1(KatEnv_1* kat_env, int64_t kat_v_x);
typedef struct { char kat_empty_; } KatEnv_2;
static KAT_MAYBE_UNUSED int64_t kat_closure_2(KatEnv_2* kat_env, int64_t kat_v_v);
static KAT_MAYBE_UNUSED int64_t kat_fn_takeStr(const char* kat_v_s);
static KAT_MAYBE_UNUSED int64_t kat_fn_borrowLen(const char* kat_v_s);
static KAT_MAYBE_UNUSED void kat_fn_appendBang(const char** kat_v_s);
static KAT_MAYBE_UNUSED KatE_Result_lt_i64_c_str_gt kat_fn_parseish(int64_t kat_v_n);
static KAT_MAYBE_UNUSED KatE_Result_lt_i64_c_str_gt kat_fn_chain(int64_t kat_v_n);
KAT_MAIN;
static KAT_MAYBE_UNUSED int64_t kat_fn_takeStr(const char* kat_v_s) {
    (void)kat_v_s;
    bool kat_v_s_live = true;
#line 4 "fuzz_4900.kat"
    { int64_t kat_rv_1 = ((int64_t)kat_strlen(kat_v_s));
    if (kat_v_s_live) kat_drop_str(kat_v_s);
    return kat_rv_1; }
    if (kat_v_s_live) kat_drop_str(kat_v_s);
    kat_panic("unreachable: missing return");
}
static KAT_MAYBE_UNUSED int64_t kat_fn_borrowLen(const char* kat_v_s) {
    (void)kat_v_s;
#line 5 "fuzz_4900.kat"
    return ((int64_t)kat_strlen(kat_v_s));
    kat_panic("unreachable: missing return");
}
static KAT_MAYBE_UNUSED void kat_fn_appendBang(const char** kat_v_s) {
    (void)kat_v_s;
#line 6 "fuzz_4900.kat"
    { const char** kat_tgt_2 = &((*kat_v_s));
      const char* kat_rhs_2 = "!";
      { const char* kat_old_2 = *kat_tgt_2;
        *kat_tgt_2 = kat_cat(kat_old_2, kat_rhs_2);
        kat_drop_ptr(kat_old_2);
    } }
}
static KAT_MAYBE_UNUSED KatE_Result_lt_i64_c_str_gt kat_fn_parseish(int64_t kat_v_n) {
    (void)kat_v_n;
#line 8 "fuzz_4900.kat"
    if ((kat_v_n < ((int64_t)0))) {
        const char* kat_bt_3 = kat_i64_str(kat_v_n);
        bool kat_bt_3_live = true;
        return ((KatE_Result_lt_i64_c_str_gt){ .tag = 1, .v.kat_v_Err = kat_cat_lit_i64("neg", 3, kat_v_n) });
        if (kat_bt_3_live) kat_drop_str(kat_bt_3);
    }
#line 9 "fuzz_4900.kat"
    return ((KatE_Result_lt_i64_c_str_gt){ .tag = 0, .v.kat_v_Ok = kat_mul_i64(kat_v_n, ((int64_t)2)) });
    kat_panic("unreachable: missing return");
}
static KAT_MAYBE_UNUSED KatE_Result_lt_i64_c_str_gt kat_fn_chain(int64_t kat_v_n) {
    (void)kat_v_n;
#line 12 "fuzz_4900.kat"
    const char* kat_bt_4 = kat_i64_str(kat_v_n);
    bool kat_bt_4_live = true;
    const char* kat_v_s = kat_cat_lit_i64("c", 1, kat_v_n);
    bool kat_v_s_live = true;
    if (kat_bt_4_live) kat_drop_str(kat_bt_4);
#line 13 "fuzz_4900.kat"
#line 14 "fuzz_4900.kat"
    int64_t kat_v_v = ({ KatE_Result_lt_i64_c_str_gt kat_try_5 = kat_fn_parseish(kat_v_n);  if (kat_try_5.tag == 1) { kat_print_str("chain-done\n"); if (kat_v_s_live) kat_drop_str(kat_v_s); return ((KatE_Result_lt_i64_c_str_gt){ .tag = 1, .v.kat_v_Err = kat_try_5.v.kat_v_Err }); } kat_try_5.v.kat_v_Ok; });
#line 15 "fuzz_4900.kat"
    { KatE_Result_lt_i64_c_str_gt kat_rv_6 = ((KatE_Result_lt_i64_c_str_gt){ .tag = 0, .v.kat_v_Ok = kat_add_i64(kat_v_v, ((int64_t)kat_strlen(kat_v_s))) });
#line 13 "fuzz_4900.kat"
    kat_print_str("chain-done\n");
    if (kat_v_s_live) kat_drop_str(kat_v_s);
    return kat_rv_6; }
    kat_print_str("chain-done\n");
    if (kat_v_s_live) kat_drop_str(kat_v_s);
    kat_panic("unreachable: missing return");
}
KAT_MAIN {
#ifndef KAT_WASM
    kat_argc = argc; kat_argv = argv;
#endif
#line 18 "fuzz_4900.kat"
    int64_t kat_v_total = ((int64_t)0);
#line 20 "fuzz_4900.kat"
    {
#line 21 "fuzz_4900.kat"
        KatColl_Vec_lt_Vec_lt_str_gt_gt kat_v_xss1 = kat_coll_Vec_lt_Vec_lt_str_gt_gt_new();
        bool kat_v_xss1_live = true;
#line 22 "fuzz_4900.kat"
        { int64_t kat_lo_9 = ((int64_t)0);
          int64_t kat_hi_7 = ((int64_t)4);
          for (int64_t kat_v_i = kat_lo_9, kat_done_9 = 0; !kat_done_9 && kat_v_i < kat_hi_7; kat_done_9 = (kat_v_i == kat_hi_7), kat_v_i = kat_add_i64(kat_v_i, 1)) {
#line 23 "fuzz_4900.kat"
            KatColl_Vec_lt_str_gt kat_v_inner2 = kat_coll_Vec_lt_str_gt_new();
            bool kat_v_inner2_live = true;
#line 24 "fuzz_4900.kat"
            const char* kat_bt_8 = kat_i64_str(kat_v_i);
            bool kat_bt_8_live = true;
            kat_coll_Vec_lt_str_gt_push(&(kat_v_inner2), kat_cat_lit_i64("n", 1, kat_v_i));
            if (kat_bt_8_live) kat_drop_str(kat_bt_8);
#line 25 "fuzz_4900.kat"
            const char* kat_bt_9 = kat_i64_str(kat_add_i64(kat_v_i, ((int64_t)1)));
            bool kat_bt_9_live = true;
            kat_coll_Vec_lt_str_gt_push(&(kat_v_inner2), kat_cat_lit_i64("m", 1, kat_add_i64(kat_v_i, ((int64_t)1))));
            if (kat_bt_9_live) kat_drop_str(kat_bt_9);
#line 26 "fuzz_4900.kat"
            kat_coll_Vec_lt_Vec_lt_str_gt_gt_push(&(kat_v_xss1), kat_v_inner2);
            kat_v_inner2_live = false;
            if (kat_v_inner2_live) kat_drop_Vec_lt_str_gt(kat_v_inner2);
          }
        }
#line 28 "fuzz_4900.kat"
        { int64_t* kat_tgt_10 = &(kat_v_total);
          int64_t kat_rhs_10 = (&(kat_v_xss1))->len;
          kat_add_assign_i64(kat_tgt_10, kat_rhs_10); }
#line 29 "fuzz_4900.kat"
        if ((kat_mod_i64(kat_v_total, ((int64_t)2)) == ((int64_t)0))) {
            { KatColl_Vec_lt_Vec_lt_str_gt_gt* kat_tgt_11 = &(kat_v_xss1);
              KatColl_Vec_lt_Vec_lt_str_gt_gt kat_rhs_11 = kat_coll_Vec_lt_Vec_lt_str_gt_gt_new();
              if (memcmp(kat_tgt_11, &kat_rhs_11, sizeof(KatColl_Vec_lt_Vec_lt_str_gt_gt)) != 0) kat_drop_Vec_lt_Vec_lt_str_gt_gt(*kat_tgt_11);
              *kat_tgt_11 = kat_rhs_11;
            }
            kat_v_xss1_live = true;
        }
#line 30 "fuzz_4900.kat"
        { int64_t* kat_tgt_12 = &(kat_v_total);
          int64_t kat_rhs_12 = (&(kat_v_xss1))->len;
          kat_add_assign_i64(kat_tgt_12, kat_rhs_12); }
        if (kat_v_xss1_live) kat_drop_Vec_lt_Vec_lt_str_gt_gt(kat_v_xss1);
    }
#line 32 "fuzz_4900.kat"
    {
#line 33 "fuzz_4900.kat"
        KatColl_Vec_lt_i64_gt kat_v_xs3 = kat_coll_Vec_lt_i64_gt_new();
        bool kat_v_xs3_live = true;
#line 34 "fuzz_4900.kat"
        kat_coll_Vec_lt_i64_gt_push(&(kat_v_xs3), ((int64_t)4));
#line 35 "fuzz_4900.kat"
        kat_coll_Vec_lt_i64_gt_push(&(kat_v_xs3), ((int64_t)16));
#line 36 "fuzz_4900.kat"
        kat_coll_Vec_lt_i64_gt_push(&(kat_v_xs3), ((int64_t)5));
#line 37 "fuzz_4900.kat"
        kat_coll_Vec_lt_i64_gt_sort(&(kat_v_xs3));
#line 38 "fuzz_4900.kat"
        kat_coll_Vec_lt_i64_gt_reverse(&(kat_v_xs3));
#line 39 "fuzz_4900.kat"
        { int64_t* kat_tgt_13 = &(kat_v_total);
          int64_t kat_rhs_13 = kat_add_i64(kat_add_i64(kat_coll_Vec_lt_i64_gt_first(&(kat_v_xs3)), kat_coll_Vec_lt_i64_gt_last(&(kat_v_xs3))), (&(kat_v_xs3))->len);
          kat_add_assign_i64(kat_tgt_13, kat_rhs_13); }
#line 40 "fuzz_4900.kat"
        KatColl_Vec_lt_i64_gt kat_v_d4 = ({ KatColl_Vec_lt_i64_gt* kat_xs_14 = &(kat_v_xs3); KatClosure_fn_i64_gt_i64 kat_cl_14 = ((KatClosure_fn_i64_gt_i64){ .fn = (void*)kat_closure_0, .env = 0 }); KatColl_Vec_lt_i64_gt kat_out_14 = kat_coll_Vec_lt_i64_gt_new(); for (int64_t kat_i_14 = 0; kat_i_14 < kat_xs_14->len; kat_i_14++) { kat_coll_Vec_lt_i64_gt_push(&kat_out_14, ((int64_t (*)(void*, int64_t))kat_cl_14.fn)(kat_cl_14.env, kat_xs_14->data[kat_i_14])); } kat_out_14; });
        bool kat_v_d4_live = true;
#line 41 "fuzz_4900.kat"
        KatColl_Vec_lt_i64_gt kat_v_e5 = ({ KatColl_Vec_lt_i64_gt* kat_xs_15 = &(kat_v_xs3); KatClosure_fn_i64_gt_bool kat_cl_15 = ((KatClosure_fn_i64_gt_bool){ .fn = (void*)kat_closure_1, .env = 0 }); KatColl_Vec_lt_i64_gt kat_out_15 = kat_coll_Vec_lt_i64_gt_new(); for (int64_t kat_i_15 = 0; kat_i_15 < kat_xs_15->len; kat_i_15++) { if (((bool (*)(void*, int64_t))kat_cl_15.fn)(kat_cl_15.env, kat_xs_15->data[kat_i_15])) kat_coll_Vec_lt_i64_gt_push(&kat_out_15, kat_xs_15->data[kat_i_15]); } kat_out_15; });
        bool kat_v_e5_live = true;
#line 42 "fuzz_4900.kat"
        { int64_t* kat_tgt_16 = &(kat_v_total);
          int64_t kat_rhs_16 = kat_add_i64((&(kat_v_d4))->len, (&(kat_v_e5))->len);
          kat_add_assign_i64(kat_tgt_16, kat_rhs_16); }
#line 43 "fuzz_4900.kat"
        {
          const KatColl_Vec_lt_i64_gt* kat_iter_17 = &(kat_v_xs3);
          int64_t kat_len_17 = kat_iter_17->len;
          for (int64_t kat_idx_17 = 0; kat_idx_17 < kat_len_17; kat_idx_17++) {
            int64_t kat_v_v = kat_iter_17->data[kat_idx_17];
            { int64_t* kat_tgt_18 = &(kat_v_total);
              int64_t kat_rhs_18 = kat_v_v;
              kat_add_assign_i64(kat_tgt_18, kat_rhs_18); }
          }
        }
#line 44 "fuzz_4900.kat"
        kat_coll_Vec_lt_i64_gt_set(&(kat_v_xs3), ((int64_t)0), ((int64_t)5));
#line 45 "fuzz_4900.kat"
        { int64_t* kat_tgt_19 = &(kat_v_total);
          int64_t kat_rhs_19 = kat_coll_Vec_lt_i64_gt_pop(&(kat_v_xs3));
          kat_add_assign_i64(kat_tgt_19, kat_rhs_19); }
#line 46 "fuzz_4900.kat"
        { KatColl_Vec_lt_i64_gt* kat_tgt_20 = &(kat_v_xs3);
          KatColl_Vec_lt_i64_gt kat_rhs_20 = kat_coll_Vec_lt_i64_gt_new();
          if (memcmp(kat_tgt_20, &kat_rhs_20, sizeof(KatColl_Vec_lt_i64_gt)) != 0) kat_drop_Vec_lt_i64_gt(*kat_tgt_20);
          *kat_tgt_20 = kat_rhs_20;
        }
        kat_v_xs3_live = true;
#line 47 "fuzz_4900.kat"
        kat_coll_Vec_lt_i64_gt_push(&(kat_v_xs3), ((int64_t)1));
#line 48 "fuzz_4900.kat"
        { int64_t* kat_tgt_21 = &(kat_v_total);
          int64_t kat_rhs_21 = kat_coll_Vec_lt_i64_gt_get(&(kat_v_xs3), ((int64_t)0));
          kat_add_assign_i64(kat_tgt_21, kat_rhs_21); }
        if (kat_v_e5_live) kat_drop_Vec_lt_i64_gt(kat_v_e5);
        if (kat_v_d4_live) kat_drop_Vec_lt_i64_gt(kat_v_d4);
        if (kat_v_xs3_live) kat_drop_Vec_lt_i64_gt(kat_v_xs3);
    }
#line 50 "fuzz_4900.kat"
    {
#line 51 "fuzz_4900.kat"
        const char* kat_bt_22 = kat_i64_str(((int64_t)8));
        bool kat_bt_22_live = true;
        const char* kat_v_s6 = kat_cat_lit_i64("mewd", 4, ((int64_t)8));
        bool kat_v_s6_live = true;
        if (kat_bt_22_live) kat_drop_str(kat_bt_22);
#line 52 "fuzz_4900.kat"
#line 53 "fuzz_4900.kat"
        {
#line 54 "fuzz_4900.kat"
            const char* kat_bt_23 = kat_i64_str(((int64_t)kat_strlen(kat_v_s6)));
            bool kat_bt_23_live = true;
            const char* kat_v_t7 = kat_cat_lit_i64("inner", 5, ((int64_t)kat_strlen(kat_v_s6)));
            bool kat_v_t7_live = true;
            if (kat_bt_23_live) kat_drop_str(kat_bt_23);
#line 55 "fuzz_4900.kat"
#line 56 "fuzz_4900.kat"
            { int64_t* kat_tgt_24 = &(kat_v_total);
              int64_t kat_rhs_24 = ((int64_t)kat_strlen(kat_v_t7));
              kat_add_assign_i64(kat_tgt_24, kat_rhs_24); }
#line 55 "fuzz_4900.kat"
            const char* kat_bt_26 = kat_i64_str(((int64_t)kat_strlen(kat_v_t7)));
            bool kat_bt_26_live = true;
            const char* kat_bt_25 = kat_cat_lit("defer-inner ", 12, kat_bt_26);
            bool kat_bt_25_live = true;
            kat_println_str(kat_bt_25);
            if (kat_bt_25_live) kat_drop_str(kat_bt_25);
            if (kat_bt_26_live) kat_drop_str(kat_bt_26);
            if (kat_v_t7_live) kat_drop_str(kat_v_t7);
        }
#line 58 "fuzz_4900.kat"
        { int64_t* kat_tgt_27 = &(kat_v_total);
          int64_t kat_rhs_27 = ((int64_t)kat_strlen(kat_v_s6));
          kat_add_assign_i64(kat_tgt_27, kat_rhs_27); }
#line 52 "fuzz_4900.kat"
        kat_print_str("defer-outer\n");
        if (kat_v_s6_live) kat_drop_str(kat_v_s6);
    }
#line 60 "fuzz_4900.kat"
    {
#line 61 "fuzz_4900.kat"
        const char* kat_v_s8 = "Hello tail";
        bool kat_v_s8_live = true;
#line 62 "fuzz_4900.kat"
        const char* kat_v_u9 = kat_os_to_upper(kat_v_s8);
        bool kat_v_u9_live = true;
#line 63 "fuzz_4900.kat"
        const char* kat_bt_29 = kat_os_substring(kat_v_s8, ((int64_t)0), ((int64_t)5));
        bool kat_bt_29_live = true;
        { int64_t* kat_tgt_28 = &(kat_v_total);
          int64_t kat_rhs_28 = kat_add_i64(((int64_t)kat_strlen(kat_v_u9)), ((int64_t)kat_strlen(kat_bt_29)));
          kat_add_assign_i64(kat_tgt_28, kat_rhs_28); }
        if (kat_bt_29_live) kat_drop_str(kat_bt_29);
#line 64 "fuzz_4900.kat"
        if (kat_os_contains(kat_v_s8, "ell")) {
            { int64_t* kat_tgt_30 = &(kat_v_total);
              int64_t kat_rhs_30 = ((int64_t)1);
              kat_add_assign_i64(kat_tgt_30, kat_rhs_30); }
        }
#line 65 "fuzz_4900.kat"
        const char* kat_bt_32 = kat_os_repeat("ab", ((int64_t)4));
        bool kat_bt_32_live = true;
        { int64_t* kat_tgt_31 = &(kat_v_total);
          int64_t kat_rhs_31 = kat_add_i64(kat_os_index_of(kat_v_s8, "o"), ((int64_t)kat_strlen(kat_bt_32)));
          kat_add_assign_i64(kat_tgt_31, kat_rhs_31); }
        if (kat_bt_32_live) kat_drop_str(kat_bt_32);
#line 66 "fuzz_4900.kat"
        const char* kat_bt_34 = kat_os_trim("  x  ");
        bool kat_bt_34_live = true;
        { int64_t* kat_tgt_33 = &(kat_v_total);
          int64_t kat_rhs_33 = kat_add_i64(((int64_t)kat_strlen(kat_bt_34)), kat_os_parse_i64("56"));
          kat_add_assign_i64(kat_tgt_33, kat_rhs_33); }
        if (kat_bt_34_live) kat_drop_str(kat_bt_34);
#line 67 "fuzz_4900.kat"
        { int64_t* kat_tgt_35 = &(kat_v_total);
          int64_t kat_rhs_35 = ((int64_t)kat_strlen(kat_v_s8));
          kat_add_assign_i64(kat_tgt_35, kat_rhs_35); }
        if (kat_v_u9_live) kat_drop_str(kat_v_u9);
        if (kat_v_s8_live) kat_drop_str(kat_v_s8);
    }
#line 69 "fuzz_4900.kat"
    {
#line 70 "fuzz_4900.kat"
        const char* kat_bt_36 = kat_i64_str(((int64_t)4));
        bool kat_bt_36_live = true;
        const char* kat_v_s10 = kat_cat_lit_i64("purrd", 5, ((int64_t)4));
        bool kat_v_s10_live = true;
        if (kat_bt_36_live) kat_drop_str(kat_bt_36);
#line 71 "fuzz_4900.kat"
#line 72 "fuzz_4900.kat"
        {
#line 73 "fuzz_4900.kat"
            const char* kat_bt_37 = kat_i64_str(((int64_t)kat_strlen(kat_v_s10)));
            bool kat_bt_37_live = true;
            const char* kat_v_t11 = kat_cat_lit_i64("inner", 5, ((int64_t)kat_strlen(kat_v_s10)));
            bool kat_v_t11_live = true;
            if (kat_bt_37_live) kat_drop_str(kat_bt_37);
#line 74 "fuzz_4900.kat"
#line 75 "fuzz_4900.kat"
            { int64_t* kat_tgt_38 = &(kat_v_total);
              int64_t kat_rhs_38 = ((int64_t)kat_strlen(kat_v_t11));
              kat_add_assign_i64(kat_tgt_38, kat_rhs_38); }
#line 74 "fuzz_4900.kat"
            const char* kat_bt_40 = kat_i64_str(((int64_t)kat_strlen(kat_v_t11)));
            bool kat_bt_40_live = true;
            const char* kat_bt_39 = kat_cat_lit("defer-inner ", 12, kat_bt_40);
            bool kat_bt_39_live = true;
            kat_println_str(kat_bt_39);
            if (kat_bt_39_live) kat_drop_str(kat_bt_39);
            if (kat_bt_40_live) kat_drop_str(kat_bt_40);
            if (kat_v_t11_live) kat_drop_str(kat_v_t11);
        }
#line 77 "fuzz_4900.kat"
        { int64_t* kat_tgt_41 = &(kat_v_total);
          int64_t kat_rhs_41 = ((int64_t)kat_strlen(kat_v_s10));
          kat_add_assign_i64(kat_tgt_41, kat_rhs_41); }
#line 71 "fuzz_4900.kat"
        kat_print_str("defer-outer\n");
        if (kat_v_s10_live) kat_drop_str(kat_v_s10);
    }
#line 79 "fuzz_4900.kat"
    {
#line 80 "fuzz_4900.kat"
        const char* kat_bt_42 = kat_i64_str(((int64_t)5));
        bool kat_bt_42_live = true;
        const char* kat_v_a12 = kat_cat_lit_i64("taila", 5, ((int64_t)5));
        bool kat_v_a12_live = true;
        if (kat_bt_42_live) kat_drop_str(kat_bt_42);
#line 81 "fuzz_4900.kat"
        const char* kat_bt_43 = kat_i64_str(((int64_t)8));
        bool kat_bt_43_live = true;
        const char* kat_v_b13 = kat_cat_lit_i64("katbb", 5, ((int64_t)8));
        bool kat_v_b13_live = true;
        if (kat_bt_43_live) kat_drop_str(kat_bt_43);
#line 82 "fuzz_4900.kat"
        kat_swap_const_char_(&(kat_v_a12), &(kat_v_b13));
#line 83 "fuzz_4900.kat"
        { int64_t* kat_tgt_44 = &(kat_v_total);
          int64_t kat_rhs_44 = kat_add_i64(((int64_t)kat_strlen(kat_v_a12)), kat_fn_takeStr(kat_v_b13));
          kat_add_assign_i64(kat_tgt_44, kat_rhs_44); }
#line 84 "fuzz_4900.kat"
        { int64_t* kat_tgt_45 = &(kat_v_total);
          int64_t kat_rhs_45 = ((int64_t)kat_strlen(kat_v_a12));
          kat_add_assign_i64(kat_tgt_45, kat_rhs_45); }
        if (kat_v_b13_live) kat_drop_str(kat_v_b13);
        if (kat_v_a12_live) kat_drop_str(kat_v_a12);
    }
#line 86 "fuzz_4900.kat"
    {
#line 87 "fuzz_4900.kat"
        { int64_t kat_lo_55 = ((int64_t)0);
          int64_t kat_hi_46 = ((int64_t)3);
          for (int64_t kat_v_i = kat_lo_55, kat_done_55 = 0; !kat_done_55 && kat_v_i < kat_hi_46; kat_done_55 = (kat_v_i == kat_hi_46), kat_v_i = kat_add_i64(kat_v_i, 1)) {
#line 88 "fuzz_4900.kat"
            KatE_Tag kat_v_g14 = ((KatE_Tag){ .tag = 2 });
            bool kat_v_g14_live = true;
#line 89 "fuzz_4900.kat"
            if ((kat_mod_i64(kat_v_i, ((int64_t)3)) == ((int64_t)0))) {
#line 90 "fuzz_4900.kat"
                const char* kat_bt_48 = kat_i64_str(kat_v_i);
                bool kat_bt_48_live = true;
                { KatE_Tag* kat_tgt_47 = &(kat_v_g14);
                  KatE_Tag kat_rhs_47 = ((KatE_Tag){ .tag = 0, .v.kat_v_Named = kat_cat_lit_i64("purr", 4, kat_v_i) });
                  if (memcmp(kat_tgt_47, &kat_rhs_47, sizeof(KatE_Tag)) != 0) kat_drop_Tag(*kat_tgt_47);
                  *kat_tgt_47 = kat_rhs_47;
                }
                kat_v_g14_live = true;
                if (kat_bt_48_live) kat_drop_str(kat_bt_48);
            } else #line 91 "fuzz_4900.kat"
            if ((kat_mod_i64(kat_v_i, ((int64_t)3)) == ((int64_t)1))) {
#line 92 "fuzz_4900.kat"
                { KatE_Tag* kat_tgt_49 = &(kat_v_g14);
                  KatE_Tag kat_rhs_49 = ((KatE_Tag){ .tag = 1, .v.kat_v_Count = kat_mul_i64(kat_v_i, ((int64_t)4)) });
                  if (memcmp(kat_tgt_49, &kat_rhs_49, sizeof(KatE_Tag)) != 0) kat_drop_Tag(*kat_tgt_49);
                  *kat_tgt_49 = kat_rhs_49;
                }
                kat_v_g14_live = true;
            }
#line 94 "fuzz_4900.kat"
            { KatE_Tag kat_match_50 = kat_v_g14;
                if (kat_match_50.tag == 0) {
                    const char* kat_v_nm = kat_match_50.v.kat_v_Named;
#line 95 "fuzz_4900.kat"
                    { int64_t* kat_tgt_51 = &(kat_v_total);
                      int64_t kat_rhs_51 = ((int64_t)kat_strlen(kat_v_nm));
                      kat_add_assign_i64(kat_tgt_51, kat_rhs_51); }
                } else if (kat_match_50.tag == 1) {
                    int64_t kat_v_c = kat_match_50.v.kat_v_Count;
#line 96 "fuzz_4900.kat"
                    { int64_t* kat_tgt_52 = &(kat_v_total);
                      int64_t kat_rhs_52 = kat_v_c;
                      kat_add_assign_i64(kat_tgt_52, kat_rhs_52); }
                } else {
#line 97 "fuzz_4900.kat"
                    { int64_t* kat_tgt_53 = &(kat_v_total);
                      int64_t kat_rhs_53 = ((int64_t)1);
                      kat_add_assign_i64(kat_tgt_53, kat_rhs_53); }
                }
            }
#line 99 "fuzz_4900.kat"
            int64_t kat_v_v15 = ({ KatE_Tag kat_match_54 = kat_v_g14; int64_t kat_matchres_54; if (kat_match_54.tag == 0) { { const char* kat_v_nm = kat_match_54.v.kat_v_Named; kat_matchres_54 = ((int64_t)kat_strlen(kat_v_nm)); } } else if (kat_match_54.tag == 1) { { int64_t kat_v_c = kat_match_54.v.kat_v_Count; kat_matchres_54 = kat_v_c; } } else { kat_matchres_54 = ((int64_t)0); } kat_matchres_54; });
#line 104 "fuzz_4900.kat"
            { int64_t* kat_tgt_55 = &(kat_v_total);
              int64_t kat_rhs_55 = kat_v_v15;
              kat_add_assign_i64(kat_tgt_55, kat_rhs_55); }
            if (kat_v_g14_live) kat_drop_Tag(kat_v_g14);
          }
        }
    }
#line 107 "fuzz_4900.kat"
    {
#line 108 "fuzz_4900.kat"
        { int64_t kat_lo_62 = ((int64_t)0);
          int64_t kat_hi_56 = ((int64_t)6);
          for (int64_t kat_v_i = kat_lo_62, kat_done_62 = 0; !kat_done_62 && kat_v_i < kat_hi_56; kat_done_62 = (kat_v_i == kat_hi_56), kat_v_i = kat_add_i64(kat_v_i, 1)) {
#line 109 "fuzz_4900.kat"
            const char* kat_bt_57 = kat_i64_str(kat_v_i);
            bool kat_bt_57_live = true;
            const char* kat_v_s16 = kat_cat_lit_i64("miz", 3, kat_v_i);
            bool kat_v_s16_live = true;
            if (kat_bt_57_live) kat_drop_str(kat_bt_57);
#line 110 "fuzz_4900.kat"
            if ((kat_v_i >= ((int64_t)1))) {
#line 111 "fuzz_4900.kat"
                { int64_t* kat_tgt_58 = &(kat_v_total);
                  int64_t kat_rhs_58 = kat_fn_takeStr(kat_v_s16);
                  kat_add_assign_i64(kat_tgt_58, kat_rhs_58); }
            } else {
#line 113 "fuzz_4900.kat"
                { int64_t* kat_tgt_59 = &(kat_v_total);
                  int64_t kat_rhs_59 = ((int64_t)kat_strlen(kat_v_s16));
                  kat_add_assign_i64(kat_tgt_59, kat_rhs_59); }
            }
#line 115 "fuzz_4900.kat"
            const char* kat_bt_61 = kat_i64_str(kat_v_i);
            bool kat_bt_61_live = true;
            { const char** kat_tgt_60 = &(kat_v_s16);
              const char* kat_rhs_60 = kat_cat_lit_i64("re", 2, kat_v_i);
              if (memcmp(kat_tgt_60, &kat_rhs_60, sizeof(const char*)) != 0) kat_drop_str(*kat_tgt_60);
              *kat_tgt_60 = kat_rhs_60;
            }
            kat_v_s16_live = true;
            if (kat_bt_61_live) kat_drop_str(kat_bt_61);
#line 116 "fuzz_4900.kat"
            { int64_t* kat_tgt_62 = &(kat_v_total);
              int64_t kat_rhs_62 = ((int64_t)kat_strlen(kat_v_s16));
              kat_add_assign_i64(kat_tgt_62, kat_rhs_62); }
            if (kat_v_s16_live) kat_drop_str(kat_v_s16);
          }
        }
    }
#line 119 "fuzz_4900.kat"
    {
#line 120 "fuzz_4900.kat"
        const char* kat_bt_63 = kat_i64_str(((int64_t)2));
        bool kat_bt_63_live = true;
        const char* kat_v_s17 = kat_cat_lit_i64("mew", 3, ((int64_t)2));
        bool kat_v_s17_live = true;
        if (kat_bt_63_live) kat_drop_str(kat_bt_63);
#line 121 "fuzz_4900.kat"
        { int64_t* kat_tgt_64 = &(kat_v_total);
          int64_t kat_rhs_64 = kat_fn_borrowLen(kat_v_s17);
          kat_add_assign_i64(kat_tgt_64, kat_rhs_64); }
#line 122 "fuzz_4900.kat"
        const char* kat_v_t18 = kat_cat(kat_v_s17, "!");
        bool kat_v_t18_live = true;
#line 123 "fuzz_4900.kat"
        { int64_t* kat_tgt_65 = &(kat_v_total);
          int64_t kat_rhs_65 = kat_fn_takeStr(kat_v_t18);
          kat_add_assign_i64(kat_tgt_65, kat_rhs_65); }
#line 124 "fuzz_4900.kat"
        { int64_t* kat_tgt_66 = &(kat_v_total);
          int64_t kat_rhs_66 = ((int64_t)kat_strlen(kat_v_s17));
          kat_add_assign_i64(kat_tgt_66, kat_rhs_66); }
#line 125 "fuzz_4900.kat"
        const char* kat_bt_68 = kat_i64_str(kat_mod_i64(kat_v_total, ((int64_t)7)));
        bool kat_bt_68_live = true;
        { const char** kat_tgt_67 = &(kat_v_s17);
          const char* kat_rhs_67 = kat_cat_lit_i64("nekox", 5, kat_mod_i64(kat_v_total, ((int64_t)7)));
          if (memcmp(kat_tgt_67, &kat_rhs_67, sizeof(const char*)) != 0) kat_drop_str(*kat_tgt_67);
          *kat_tgt_67 = kat_rhs_67;
        }
        kat_v_t18_live = false;
        kat_v_s17_live = true;
        if (kat_bt_68_live) kat_drop_str(kat_bt_68);
#line 126 "fuzz_4900.kat"
        { const char** kat_tgt_69 = &(kat_v_s17);
          const char* kat_rhs_69 = kat_v_s17;
          if (memcmp(kat_tgt_69, &kat_rhs_69, sizeof(const char*)) != 0) kat_drop_str(*kat_tgt_69);
          *kat_tgt_69 = kat_rhs_69;
        }
        kat_v_s17_live = true;
#line 127 "fuzz_4900.kat"
        kat_fn_appendBang((&(kat_v_s17)));
#line 128 "fuzz_4900.kat"
        { int64_t* kat_tgt_70 = &(kat_v_total);
          int64_t kat_rhs_70 = kat_fn_takeStr(kat_v_s17);
          kat_add_assign_i64(kat_tgt_70, kat_rhs_70); }
        if (kat_v_t18_live) kat_drop_str(kat_v_t18);
        if (kat_v_s17_live) kat_drop_str(kat_v_s17);
    }
#line 130 "fuzz_4900.kat"
    {
#line 131 "fuzz_4900.kat"
        { int64_t* kat_tgt_71 = &(kat_v_total);
          int64_t kat_rhs_71 = ({ KatE_Result_lt_i64_c_str_gt kat_opt_72 = kat_fn_chain(((int64_t)1)); int64_t kat_dflt_73 = ((int64_t)-1); int64_t kat_out_73; if (kat_opt_72.tag == 0) { kat_out_73 = kat_opt_72.v.kat_v_Ok; } else { kat_out_73 = kat_dflt_73; } kat_out_73; });
          kat_add_assign_i64(kat_tgt_71, kat_rhs_71); }
#line 132 "fuzz_4900.kat"
        { int64_t* kat_tgt_74 = &(kat_v_total);
          int64_t kat_rhs_74 = ({ KatE_Result_lt_i64_c_str_gt kat_opt_75 = ({ KatE_Result_lt_i64_c_str_gt kat_opt_76 = kat_fn_chain(((int64_t)2)); __auto_type kat_cl_77 = ((KatClosure_fn_i64_gt_i64){ .fn = (void*)kat_closure_2, .env = 0 }); KatE_Result_lt_i64_c_str_gt kat_out_77; if (kat_opt_76.tag == 0) kat_out_77 = ((KatE_Result_lt_i64_c_str_gt){ .tag = 0, .v.kat_v_Ok = ((int64_t (*)(void*, int64_t))kat_cl_77.fn)(kat_cl_77.env, kat_opt_76.v.kat_v_Ok) }); else kat_out_77 = ((KatE_Result_lt_i64_c_str_gt){ .tag = 1, .v.kat_v_Err = kat_opt_76.v.kat_v_Err }); kat_out_77; }); int64_t kat_dflt_78 = ((int64_t)0); int64_t kat_out_78; if (kat_opt_75.tag == 0) { kat_out_78 = kat_opt_75.v.kat_v_Ok; } else { kat_out_78 = kat_dflt_78; } kat_out_78; });
          kat_add_assign_i64(kat_tgt_74, kat_rhs_74); }
    }
#line 134 "fuzz_4900.kat"
    {
#line 135 "fuzz_4900.kat"
        KatColl_Map_lt_str_c_i64_gt kat_v_m19 = kat_coll_Map_lt_str_c_i64_gt_new();
        bool kat_v_m19_live = true;
#line 136 "fuzz_4900.kat"
        kat_coll_Map_lt_str_c_i64_gt_set(&(kat_v_m19), "hp", ((int64_t)34));
#line 137 "fuzz_4900.kat"
        kat_coll_Map_lt_str_c_i64_gt_set(&(kat_v_m19), "hp", ((int64_t)50));
#line 138 "fuzz_4900.kat"
        kat_coll_Map_lt_str_c_i64_gt_set(&(kat_v_m19), "mp", ((int64_t)47));
#line 139 "fuzz_4900.kat"
        { int64_t* kat_tgt_79 = &(kat_v_total);
          int64_t kat_rhs_79 = kat_add_i64(kat_add_i64(kat_coll_Map_lt_str_c_i64_gt_get(&(kat_v_m19), "hp"), kat_coll_Map_lt_str_c_i64_gt_getOr(&(kat_v_m19), "zz", ((int64_t)5))), (&(kat_v_m19))->len);
          kat_add_assign_i64(kat_tgt_79, kat_rhs_79); }
#line 140 "fuzz_4900.kat"
        if (kat_coll_Map_lt_str_c_i64_gt_has(&(kat_v_m19), "mp")) {
            { int64_t* kat_tgt_80 = &(kat_v_total);
              int64_t kat_rhs_80 = kat_coll_Map_lt_str_c_i64_gt_get(&(kat_v_m19), "mp");
              kat_add_assign_i64(kat_tgt_80, kat_rhs_80); }
        }
#line 141 "fuzz_4900.kat"
        kat_coll_Map_lt_str_c_i64_gt_remove(&(kat_v_m19), "mp");
#line 142 "fuzz_4900.kat"
        if (kat_coll_Map_lt_str_c_i64_gt_has(&(kat_v_m19), "mp")) {
            { int64_t* kat_tgt_81 = &(kat_v_total);
              int64_t kat_rhs_81 = ((int64_t)1000);
              kat_add_assign_i64(kat_tgt_81, kat_rhs_81); }
        }
        if (kat_v_m19_live) kat_drop_Map_lt_str_c_i64_gt(kat_v_m19);
    }
#line 144 "fuzz_4900.kat"
    kat_println_i64(kat_v_total);
#line 145 "fuzz_4900.kat"
    kat_println_i64(kat_alloc_live());
    return 0;
}
static KAT_MAYBE_UNUSED int64_t kat_closure_0(KatEnv_0* kat_env, int64_t kat_v_x) {
    (void)kat_env;
    (void)kat_v_x;
    int64_t kat_rv_82 = kat_mul_i64(kat_v_x, ((int64_t)2));
    return kat_rv_82;
}
static KAT_MAYBE_UNUSED bool kat_closure_1(KatEnv_1* kat_env, int64_t kat_v_x) {
    (void)kat_env;
    (void)kat_v_x;
    bool kat_rv_83 = (kat_mod_i64(kat_v_x, ((int64_t)2)) == ((int64_t)0));
    return kat_rv_83;
}
static KAT_MAYBE_UNUSED int64_t kat_closure_2(KatEnv_2* kat_env, int64_t kat_v_v) {
    (void)kat_env;
    (void)kat_v_v;
    int64_t kat_rv_84 = kat_add_i64(kat_v_v, ((int64_t)10));
    return kat_rv_84;
}
