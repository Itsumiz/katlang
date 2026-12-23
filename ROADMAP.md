# Kat Roadmap 🎀

*"If it's impossible, prove it."*

Grounded in Gemini's Modernization & Hardening Playbook (2026-12-24),
audited claim-by-claim against the tree the same night. Statuses below
are measured, not aspirational: **DONE** = landed + tested,
**PARTIAL** = real progress, named remainder, **OPEN** = not started
or only designed. Where Gemini's snapshot was already stale, the
correction is recorded — credit where due, no fake progress.

## Mandates that outrank this roadmap (Kaity)

- **Identity:** per-file `#strict` (ownership/borrow/RAII) /
  `#nonstrict` (Purr Collector GC), one-way interop
  (`#nonstrict` → `#strict` only). camelCase builtins only.
  `?` over `Ok`. No invented flavor keywords, no Python ceremony.
- **Goal:** *"make me feel like a kid again when coding using this"* —
  readability judged by Kaity's eyes, zero ceremony, idea → running
  program in seconds. Syntax/example decisions serve play first.
- **Speed:** *"gotta make this shit faster than anything else."*
  Perf claims need interleaved benchmark proof (best + median,
  verified output, backend/flags named). Never fake a benchmark,
  never trade correctness or `#strict` safety for speed.
- **Honesty:** not production-ready until proven. Known blockers:
  precise GC roots/statepoints (conservative today — measured
  2026-12-24: 25% of a dropped 512 MiB heap pinned by stale roots,
  84 ms max pause while growing), per-OS LLVM layouts, clean full
  gate + 5,000-program fuzz rerun, self-hosting.
- **kattunnel** is plaintext/shared-token only — never exposed to
  the internet. Live ItsuTunnel / port 25565 untouched, always.
- No domain/hosting/spending/launch without Kaity's explicit word.
  Public repo: github.com/Itsumiz/katlang (his go-ahead 2026-12-24).

## Ground rules for every slice

1. Never break green tests: targeted suites per slice, docs check
   (`docs/check-docs.py`, 17/17) same change; full gate when the
   tree is quiet enough to mean something.
2. Backend parity: semantic changes pass C99 (default) and LLVM,
   WASM where applicable.
3. `SPEC.md` + `INVARIANTS.md` updated in the same change as any
   semantics change.
4. No fake safety: never silence a borrow/drop bug with a runtime
   workaround the checker could prove or reject.
5. Claim slices in
   `~/workspace/goals/kat-programming-language/hidden_files/loop-state.md`
   before editing; back up edited files dated under `hidden_files/`.

## Sequencing warning — read before Phase 1

Three loops edit this tree every 5 minutes (main/compiler owns
`katc.py`, stdlib owns `packages/`+examples, perf owns
`llvm_backend.py`+`bench/`). **The monolith split (Phase 1) must
not run while the loops are editing the same files** — moving
27k lines under three concurrent writers guarantees lost work.
Protocol for Phase 1: Kaity pauses the loops (or the split worker
claims exclusive ownership in loop-state and loops take
non-compiler slices), split lands in one verified pass, loops
resume against the package layout with updated ownership lines.
Smaller extractions that don't move loop-owned regions (e.g.
runtime `.c` files, if generated output stays byte-identical) may
proceed under a normal claim.

## Phase 1 (P0) — Break up the monoliths — OPEN

Measured 2026-12-24 ~03:00: `katc.py` **28,028 LOC** (grew past
Gemini's 27,665 — slices land daily), `llvm_backend.py`
**18,327 LOC** (shrank from 22,531 tonight: embedded Clang-23 IR
removed, see checklist #2 note). No `katc/` package exists yet;
`katc.py` is still the whole compiler.

Target layout (Gemini's, adopted): `katc/` package with
`errors.py`, `lexer.py`, `parser.py`, `ast_nodes.py`, `types.py`,
`checker/{decls,exprs,borrow,match,builtins}.py`, `mir/`,
`backend_c/{codegen.py,runtime/*.c|h}`, `backend_llvm/`,
`fmt.py`, `warnings.py`, `cli.py`; `katc.py` becomes a thin shim
re-exporting public symbols so tests/launcher keep working.
Builtin/method signatures become one data-driven registry
(`MethodSpec` table) shared by checker + both backends, replacing
parallel `if method == ...` chains — this is the drift killer.

Order inside the phase: extract embedded C runtime to real
`.c`/`.h` files first (lintable with clang `-Wall -Werror`),
then leaf modules (errors → lexer → types → fmt → warnings →
parser), re-exporting symbols at each step. Verification: full
test suite green, no file over ~2,500 LOC.

**Blocked on:** loop-pause/claim protocol above. Do not start
casually between loop runs.

## Phase 2 (P0) — Shared lowered IR (Kat-MIR) — OPEN

Still true: C99 `Codegen` and LLVM `LlvmGen` independently
re-implement evaluation order, drop placement, defer unwinding,
temp spills, closure capture packing. Tonight proved the cost
again (slice 96: C99-only eval-order + double-eval + ICE bugs).

Stale sub-claims, corrected:
- *"LLVM collection removal doesn't zero slots"* — **fixed**
  slice 90 LLVM half (clear/pop/remove/etc. zero dead slots;
  gcLive 103→3). `INVARIANTS.md` line ~178 still says "LLVM
  removal does not zero yet (queued)" — doc is stale, fix it.
- *"C99 unbound temps leak"* — **fixed** slice 95
  (`tests/test_fresh_temp95.py`); LLVM was already clean there.

Design adopted: MIR after Checker — locals/places, basic-block
CFG, explicit `Move`/`Drop`/`StorageLive`/`StorageDead`,
drop lowering once (flags only for conditional moves, defer LIFO
then drop LIFO on every exit path, fresh temps spilled + dropped
at statement end). Both backends become mechanical emitters.
Safety net first: checklist #4 parity differential tests
(claimed 2026-12-24, in flight).

## Phase 3 (P1) — Zero-overhead `#strict` — PARTIAL

Gemini's core claim is still true: the C99 runtime allocation
registry (`kat_reg_mu` + open-addressing `KatAllocSlot` table,
katc.py ~14167+) locks and hash-probes on every
`kat_alloc`/`kat_drop_ptr`/`kat_retain_ptr`/`kat_set_drop` in
`#strict`, because `str` can be a static literal, FFI pointer, or
heap allocation and drop glue asks the registry which. It also
silently ignores double-drops — hiding ownership bugs.

Already landed (Gemini snapshot missed / predates):
- GC side: single-thread lock fast path, capped size-class
  freelist, slab/bump young allocation, fused registry
  lookup+remove on drop paths, header 32→16 B. Alloc churn
  `#strict` ~7.4 ms vs Go 26.1 baseline; GC churn ~8.8 ms.
- All-`#strict` binaries contain zero GC symbols (invariant).

Remainder (the phase): representation-level ownership tagging
(KatStr `cap`, Phase 4), inline atomic RC header for closure
environments, registry kept only behind `--debug-alloc` /
`KAT_DEBUG_ALLOC=1` as an abort-on-double-free sanitizer,
`allocLive()` from a relaxed atomic counter. Verification:
full suite under `KAT_DEBUG_ALLOC=1`, 8-thread `#strict` alloc
benchmark showing scaling instead of mutex contention.
**Depends on Phase 4** for strings; closure RC can go first.

## Phase 4 (P1) — KatStr {ptr, len, cap} + fixed-width ints/Bytes — OPEN

Verified tonight, Gemini exactly right:
- `str` is NUL-terminated `const char*`; `len()` is `strlen`
  (O(n)). Ran it: `len("a\0b")` → **1**, `"a\0b" + "c"` → `"ac"`
  (len 2). Silent truncation is real.
- No `u8`/`i32`/`u32`/`u64`/`f32`/`Bytes` types exist in
  `SPEC.md` or the checker. Binary protocols pay for it.

Design adopted: `KatStr { const char* ptr; i64 len; i64 cap; }`,
heap strings still NUL-terminated at `ptr[len]` for zero-cost C
FFI, `cap == 0` = literal/borrowed slice (never freed),
`len` O(1), embedded `\0` preserved, `slice` returns borrowed
view. LLVM `%KatStr = { ptr, i64, i64 }`, identical ABI.
Then `u8/i32/u32/u64/f32` with explicit conversions (no silent
narrowing) and `Bytes`/`Vec<u8>` byte methods + binary TCP/file
IO. Verification: `"a\0b".len() == 3`, binary round-trip
0x00–0xFF, 10 MiB `len()` in 1M-loop < 5 ms.
This is the biggest single unlock: Phases 3 and 5 both lean on it.

## Phase 5 (P1) — `&str` ergonomics, kill `s + ""` — PARTIAL

Half of Gemini's diagnosis is already fixed, half is worse than
he said:
- **Auto-borrow works today** (ran it tonight): `fn shout(s: &str)`
  accepts `"literal"`, owned `name` (stays usable), and field
  projection `r.headers` (no partial move). `try_auto_borrow`
  exists in the checker. Guard clauses (slice 80b) killed the
  `s + ""` return workaround; map literals / bare `[]`/`[:]` /
  `fn =>` / field defaults / bare variants landed slices 84–94.
- **But signatures still take `str` by value:** 75 public package
  fns take `str` params vs 3 taking `&str`; `x + ""` appears
  **191 times** in non-test packages/vendor/examples (http 32,
  json 17, text 20, …). The workaround is alive because the
  stdlib surface never migrated.

Remainder: audit read-only builtins + package fns → `&str`,
delete every `x + ""`/needless `.clone()`, sync vendor copies,
docs same change. Claimed 2026-12-24 (checklist #6, in flight).
Compiler needs found along the way go to loop-state for main loop.

## Stats extraction — OPEN (smaller than claimed)

Gemini said ~55 niche Vec stats methods; measured **28 names**
(14 metrics × plain/`By`: gini, palma, atkinson, hoover, theil,
herfindahl, decile…nonile, percentile/quartile/quintile/sextile/
septile/octile) baked into checker + both runtimes + LSP
(`llvm_stats.c` now source-compiled, no longer embedded).
Move to `packages/stats` in Kat code; compiler keeps generic
Vec primitives. Low–medium risk, shrinks both backends.

## Beyond the playbook (already queued / known)

- **Precise GC roots/statepoints** — the measured 25% pinning +
  84 ms pause (512 MiB test) make this the top GC lever, ahead
  of nursery registry-skip. Gemini's Phase 2 drop/temp lowering
  helps; shadow roots are the bridge.
- **Capture-by-reference in `#nonstrict`** and **fn values
  Send/Sync** — block clean Discord handlers and HTTP
  spawn-per-connection (`serveParallel`). HTTP router + path
  params + keep-alive/chunked/timeouts already landed; TLS open.
- **Target syntax remainder:** `count`/`find` forms, optional
  semicolons everywhere, `&Shape.Dot`, bare `None`/`Some`
  patterns. (`Map.capacity`/`reserve`/`shrinkToFit` landed
  slice 98, both backends.)
- **Per-OS LLVM layouts** (macOS/Windows/WASM LLVM = pointed
  `E_TOOLCHAIN`; C99 cross covers), **clean gate + 5,000-fuzz
  rerun**, **self-hosting** after foundations.
- **Security hardening DONE 2026-12-24** (Gemini review round 1):
  katpkg tar symlink traversal, git flag injection, lockfile
  verification, katbind null-handle — all reproduced, fixed,
  attack-tested (`tests/test_gemini_security.py` 10/10). GC
  runtime bugs likewise (`tests/test_gemini_gc.py` 3/3): chunk
  table hang, STW signal EINTR/errno/TLS, destructor double-drop.

## Execution checklist (Gemini order, owners assigned)

| # | Slice | Status | Owner |
|---|-------|--------|-------|
| 1 | README sync with SPEC | **DONE** 2026-12-24 (intro rewritten, honest open list) | — |
| 2 | Extract embedded runtimes to real C files | **PARTIAL** — LLVM side done tonight (`llvm_gc.c`/`llvm_stats.c` source-compiled + cached via user clang, `_RUNTIME` declares only; kills Clang ≤22 `f0x` breakage + baked glibc layouts). C99 runtime still embedded strings in katc.py | perf loop (done) / dedicated slice under loop-pause protocol |
| 3 | Split monoliths into `katc/` package + shim | OPEN — **needs loop pause/claim protocol first** | dedicated slice, Kaity's call to pause loops |
| 4 | `tests/test_backend_parity.py` differential C99 vs LLVM | IN FLIGHT (claimed 2026-12-24) | dedicated slice |
| 5 | KatStr {ptr,len,cap}, O(1) len, `\0` preserved | OPEN — biggest unlock, do before 6 finishes hardening signatures around `const char*` assumptions | main loop (compiler) + perf loop (LLVM ABI) |
| 6 | Read-only builtins/packages → `&str`, kill `x + ""` | IN FLIGHT (claimed 2026-12-24); auto-borrow already works | stdlib loop / dedicated slice |
| 7 | Kat-MIR + unified drop/temp lowering | OPEN — after parity tests (#4) exist as safety net | main loop |
| 8 | Registry → inline RC + `KAT_DEBUG_ALLOC` sanitizer | OPEN — closure RC first, string part after #5 | main + perf loops |
| 9 | Stats methods → `packages/stats` | OPEN — 28 names measured | stdlib loop (package) + main/perf (removal) |
| 10 | `u8/i32/u32/u64/Bytes`, `@repr(C)`, import resolution | OPEN — after/with #5 | main loop |
| 11 | Traits/bounds unify, shadow roots, mixed-mode drops | PARTIAL — traits + bounds landed; precise/shadow roots + per-boundary drops open | main + perf loops |

## Recommended first three slices

1. **Parity tests (#4)** — safety net before MIR/KatStr surgery;
   already claimed, land it and fix what it exposes.
2. **`&str` migration (#6)** — visible kid-again win, deletes 191
   workaround hacks, no compiler risk; already claimed.
3. **KatStr (#5)** — unlocks zero-overhead `#strict` (#3),
   binary data, O(1) len; schedule as a claimed multi-run slice
   across main+perf loops, parity tests as the gate.
   Monolith split (#3) only when Kaity pauses the loops.
