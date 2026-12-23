"""Gemini review 2026-12-24 GC runtime bugs, reproduced then fixed.

1. C99 chunk table: fixed 16384 slots, probes looped for(;;)
   until an empty slot; live+tombstones filling every slot made
   absent-lookup and insert spin forever.
2. LLVM STW handler: sem_wait without EINTR retry, errno not
   saved, plain-int64 kat_gc_collecting, pthread_getspecific in
   a signal handler.
3. Destructor side table: kat_gc_drop_put reused the first
   tombstone before checking whether p was registered later in
   the probe chain, so a second set_drop created a duplicate
   entry and the destructor could be handed out twice.
"""
import os, subprocess, tempfile, textwrap, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def build_run(src, timeout=30):
    with tempfile.TemporaryDirectory() as td:
        c = os.path.join(td, "h.c")
        exe = os.path.join(td, "h")
        open(c, "w").write(src)
        subprocess.run(["clang",  # gcc -Wclobbered is pre-existing in llvm_gc.c
                         "-O1", "-Wall", "-Wextra", "-Werror",
                        "-o", exe, c, "-lpthread"],
                       check=True, capture_output=True, text=True)
        r = subprocess.run([exe], timeout=timeout,
                           capture_output=True, text=True)
        return r


class GeminiGc(unittest.TestCase):
    def test_chunk_table_churn_beyond_capacity(self):
        lines = open(os.path.join(ROOT, "katc.py")).read().splitlines()
        start = next(i for i, l in enumerate(lines)
                     if l.startswith("#define KAT_GC_CHUNK_TABLE"))
        end = next(i for i, l in enumerate(lines)
                   if l.startswith("static KatObj* kat_gc_resolve_header"))
        body = "\n".join(lines[start:end])
        src = textwrap.dedent(f"""
            #include <stdint.h>
            #include <stddef.h>
            #include <stdio.h>
            #include <stdlib.h>
            #include <string.h>
            #define KAT_GC_CHUNK ((size_t)262144)
            typedef struct KatChunk {{ size_t size; }} KatChunk;
            static void* kat_raw_alloc(size_t n) {{
                void* p = malloc(n);
                if (!p) exit(1);
                return p;
            }}
            {body}
            static uintptr_t seg_of(size_t k) {{
                return (uintptr_t)(0x100000000ULL + k * KAT_GC_CHUNK);
            }}
            int main(void) {{
                /* 10 waves x 20000 distinct segments: far past the
                   old 16384-slot hang, live set alone overflows it. */
                for (int wave = 0; wave < 10; wave++) {{
                    for (size_t k = 0; k < 20000; k++)
                        kat_gc_chunk_table_add_seg(
                            seg_of(wave * 20000 + k),
                            seg_of(wave * 20000 + k));
                    for (size_t k = 0; k < 20000; k += 997)
                        if (!kat_gc_chunk_lookup(seg_of(wave * 20000 + k)))
                            return 2;
                    if (kat_gc_chunk_lookup(seg_of(999999))) return 3;
                    for (size_t k = 0; k < 20000; k++) {{
                        uintptr_t seg = seg_of(wave * 20000 + k);
                        KatChunkTable* t = kat_gc_chunk_cur;
                        size_t i = kat_gc_chunk_hash(seg, t->cap);
                        for (size_t q = 0; q < t->cap; q++) {{
                            uintptr_t v = t->keys[i];
                            if (v == seg) {{
                                t->keys[i] = ~(uintptr_t)0;
                                t->vals[i] = 0;
                                kat_gc_chunk_live--;
                                kat_gc_chunk_tombs++;
                                break;
                            }}
                            if (!v) break;
                            i = (i + 1) & (t->cap - 1);
                        }}
                    }}
                }}
                if (kat_gc_chunk_live != 0) return 4;
                /* One 40000-segment chunk via the real add/remove. */
                KatChunk big;
                big.size = 40000 * KAT_GC_CHUNK;
                kat_gc_chunk_table_add(&big);
                if (!kat_gc_chunk_lookup(
                        (uintptr_t)&big + 20000 * KAT_GC_CHUNK))
                    return 5;
                kat_gc_chunk_table_remove(&big);
                if (kat_gc_chunk_lookup(
                        (uintptr_t)&big + 20000 * KAT_GC_CHUNK))
                    return 6;
                if (kat_gc_chunk_live != 0) return 7;
                printf("chunk table ok cap=%zu\\n",
                       kat_gc_chunk_cur->cap);
                return 0;
            }}
            """)
        r = build_run(src)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("chunk table ok", r.stdout)

    def test_drop_put_double_register_single_destructor(self):
        gc = os.path.join(ROOT, "llvm_gc.c")
        src = textwrap.dedent(f"""
            #include "{gc}"
            #include <stdio.h>
            static int drops;
            static void drop_fn(void* p) {{ (void)p; drops++; }}
            int main(void) {{
                void *A = NULL, *B = NULL;
                for (uintptr_t x = 0x100000; x < 0x200000 && !B; x += 16)
                    for (uintptr_t y = x + 16; y < 0x200000; y += 16)
                        if ((kat_gc_drop_hash((void*)x) & 63) ==
                            (kat_gc_drop_hash((void*)y) & 63)) {{
                            A = (void*)x; B = (void*)y; break;
                        }}
                kat_gc_drop_put(A, drop_fn);
                kat_gc_drop_put(B, drop_fn);
                void (*f)(void*) = kat_gc_drop_take(A);
                if (!f) return 2;
                f(A); /* A slot becomes a tombstone before B */
                kat_gc_drop_put(B, drop_fn); /* re-register B */
                if (kat_gc_drops_n != 1) return 3;
                int takes = 0;
                void (*g)(void*);
                while ((g = kat_gc_drop_take(B))) {{ g(B); takes++; }}
                if (takes != 1 || drops != 2) return 4;
                printf("drop table ok\\n");
                return 0;
            }}
            """)
        r = build_run(src)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_stw_handler_hardening_present(self):
        src = open(os.path.join(ROOT, "llvm_gc.c")).read()
        handler = src[src.index("static void kat_gc_stop_handler"):]
        handler = handler[:handler.index("\n}\n")]
        # EINTR retry on the park, errno saved/restored, TLS slot
        # instead of pthread_getspecific inside the handler.
        self.assertIn("errno == EINTR", handler)
        self.assertIn("saved_errno", handler)
        self.assertIn("kat_gc_tls_slot", handler)
        self.assertNotIn("pthread_getspecific", handler)
        self.assertNotIn("kat_gc_my_slot()", handler)
        self.assertIn("static _Atomic int64_t kat_gc_collecting;", src)
        # Collector ack wait has the same EINTR loop.
        self.assertIn("sem_wait(&stopped_list[i]->ack)", src)
        ack = src[src.index("sem_wait(&stopped_list[i]->ack)"):]
        self.assertIn("errno == EINTR", ack[:200])


if __name__ == "__main__":
    unittest.main()
