# Kat compiler invariants

Guarantees `katc.py` must preserve across every change. If a change
cannot keep one, the feature is rejected at compile time with a
pointed error instead — no TODO bypasses, no 95%-sound checker
(`AGENTS.md`: "No fake safety"). Language semantics: `SPEC.md`.
Boundary: `docs/INTEROP.md`.

## 1. Drop flags and RAII cleanup

- In an all-`#strict` binary every owned local (str, Vec, Map,
  struct, array, payload enum, Option/Result payload, closure env)
  is registered for scope-exit drop with a live flag
  (`<cname>_live`). Scope exit emits `if (live) kat_drop_T(v);` in
  reverse declaration order (LIFO), innermost scope first.
- A visible whole-variable move clears the flag where the move is
  evaluated (the ident emits `({ live = false; v; })`), so a
  moved-from local is never dropped. Conditional moves — in one
  if/match arm only, in an `else err ->` fallback, or on the RHS of
  `&&`/`||` — leave the flag set on the path that did not move:
  the flag, not static knowledge, decides at runtime, and the
  untaken path drops the local at scope exit. The `else err ->`
  fallback binding carries its own live flag for the same reason.
- One cleanup path serves fallthrough, `return`, `break`,
  `continue` (including labeled jumps over nested scopes), `defer`,
  and `?` early return. The return value is computed before defers
  and drops run. Defers do not run on `exit()`/panic; drops are not
  promised there either.
- Overwriting a `var` drops the old value before storing the new
  one; self-assignment (`s = s + "!"`, `s += t`) must not free the
  value being read. Fresh temporaries borrowed by a call are
  dropped after the call (`live_temps`), never before.
- Enum drop glue is recursive and tag-switched: only the active
  variant's payload is dropped. Struct/array/Vec/Map glue drops
  elements/fields/entries, then the buffer.
- Map keys (slice 33): `set`/`m[k] = v` move the key in (index
  assign is not an alias — a still-bound key must never be freed by
  `clear()`); a borrowed `&K`/`&mut K` index-store key is pointed
  `E_TYPE` in both modes (slice 117 — it used to store the borrow
  itself and dangle); probe keys borrow and fresh owned probes drop after
  the statement; borrowed probe arguments accept `&T`/`&mut T`
  reborrows (slice 99, C `probe_value` reads aggregate refs
  through -- `&Point` must never reach a collection helper as a
  raw pointer); array search probes (slice 111) borrow the
  same way and spill in place after the receiver, never
  hoisted above it; array/Vec `min`/`max` `str` winners
  deep-copy on both backends (slice 113 -- LLVM Vec used to
  alias the element pointer, dangling after Vec drop);
  array predicate forms (slice 114) lend owned elements
  &T, copy-param closures retain their copy, find/rfind
  str winners deep-copy like min/max; array
  map/filter/fold/partitionPoint (slice 116) keep exact Vec
  ownership -- map/filter build a fresh Vec (filter copy
  elements only), fold's acc moves in/through/out and init
  evaluates after the closure, partitionPoint probes
  O(log n) elements; array takeWhile/dropWhile/minBy/
  maxBy/sumBy (slice 118) keep exact Vec ownership --
  takeWhile/dropWhile build a fresh Vec (copy/str only,
  str deep-copied, predicate stops at first false),
  minBy/maxBy return Option<T> copy/str winner deep-copied
  for str, sumBy lends owned elements &T; owned str keys in
  minBy/maxBy/sortBy (Vec + array, both backends, slice 119)
  drop exactly once -- loser/old-best/final-best, sortBy all
  keys before the key buffer -- while &str keys aliasing
  elements never drop; array productBy/avgBy (slice 120)
  lend owned elements &T and allocate nothing -- i64
  product wraps defined, avgBy incremental f64 mean in
  Option<f64>;
  `&"..."` is a lenderless `&str` (slice 100,
  static storage -- `getOr(k, &"missing")` spills an immutable
  slot where the helper wants an address, never a writable
  alias of the literal; `&str` params/fields may default to a
  literal, `&mut "..."`/`&interp` stay `E_BORROW`);
  duplicate-key overwrite, remove, clear, and retain
  drop the keys they discard. `keys()`/`clone()` copy only
  copy/str/plain-value keys — owned keys are a pointed `E_TYPE`,
  never a shallow alias of the entries. Compound `m[k] op= v`
  (slice 55) borrows the key like a probe and inserts only a
  clone of it on a missing key (cloneable keys only, `E_TYPE`
  otherwise); receiver/key/RHS evaluate exactly once in order,
  and a fresh RHS string of `str +=` drops after the statement
  on both backends. Map foreach `for k, v in m` (slice 56)
  scans hash slots in `keys()`/`forEach` order on both
  backends (cap/entries re-read per slot, so `#nonstrict`
  growth mid-scan cannot dangle); `k`/`v` are view copies,
  never owners, and the Map is loaned for the loop in
  `#strict`. An unused foreach binding emits `(void)` casts
  so `-Werror` C stays clean. Match guards (slice 57)
  evaluate only after their pattern matches, with the payload
  binding in scope, on both backends; only unguarded arms
  cover for exhaustiveness/duplicate/unreachable purposes,
  and a guard that moves an owned value is `E_MOVE`.
  Copy-payload match bindings are copies on both backends
  (LLVM aliased the scrutinee slot before slice 57).
  Option/Result patterns (slice 58) are bare `Some(x)`/`None`/
  `Ok(v)`/`Err(e)` (qualified spelling accepted) with the same
  view/exhaustiveness/guard rules as enum arms on both backends
  (C tagged union, LLVM `{i1, T}`/`{i1, T, E}` bit + slot);
  a pattern dict's plain-name `variant` must never be read as a
  constructor `(type, name)` tuple in clone substitution.
  `if let`/`while let` (slice 60) desugar in the parser to a
  two-arm match (while-let: `while true { match ... { pat =>
  body, _ => break } }`), never a new node kind, so checker,
  warnings, formatter and both backends cannot drift from
  match; the synthetic `_` arm is exempt from the
  unreachable-arm error (single-variant enum patterns cover
  everything) and from nothing else.
- Iterator foreach (slice 34): `for x in it` calls the
  `impl Iterator<Item>` `next(&mut self)` exactly once per
  yield plus the final `None`; the iterable evaluates once, a
  fresh temporary drops at loop end (return/break included,
  continue keeps it), elements drop per iteration unless moved
  out, and the index counts yields even across `continue`
  (C counts at yield/recv — Chan foreach shares this; a tail
  increment is skipped by plain `continue`). Generic-struct
  `next` monomorphizes via the `iterator_next` annotation in
  both instantiation scans, substituted inside generic clones.
- A discarded `Result` error payload is dropped on every path
  that throws it away: `unwrapOr` and plain `else` fallback drop
  it in the Err branch, `else fail` drops it before returning the
  replacement error, and the `else err -> ...` binding is an
  owned local of the fallback/block scope (dropped unless the
  fallback moves it out; a block value that is a bare owned ident
  moves out and is not dropped at block exit). Formatting
  intermediates are owned too: enum/Option/Result name strings
  (`println`, `strOf`, interpolation) and `padStart`/`padEnd`
  free their pieces (`kat_cat_drop`), so printing never leaks.
- Drop glue only frees when `drop_enabled()`: current function is
  `#strict` **and** no file in the program is `#nonstrict`. In a
  mixed program the GC owns allocations (§6) and drop calls are
  no-ops, so strict code can never free a value `#nonstrict` code
  still aliases.

## 2. Allocation registry (second line of defence)

- Every `kat_alloc` block in an all-`#strict` binary is registered
  in a hash registry (pointer → size, refcount). `kat_drop_ptr`
  frees a registered block exactly once: first drop wins, later
  drops of the same pointer are ignored. This makes drop glue safe
  for borrowed-looking copies where a move was not statically
  visible.
- Unregistered pointers are never freed: string literals, argv/env
  pointers, and FFI returns pass through drop glue harmlessly.
- Closure environments are refcounted through the registry: copying
  a plain `fn(...)` value retains, dropping decrements, the env is
  freed at zero.
- Vec resize/fill (slice 47, both backends): the fill value is
  borrowed and copied per slot (str deep copy, refcounted copy
  retained, else bitwise — never an `impl Clone` call); fill
  copies before dropping any old element, resize-shrink drops
  the tail like truncate, and a fresh fill value drops at
  statement end. Rotate/shuffle trade slots by memcpy and drop
  nothing, on either backend.
- Scalar agreement (slice 48, both backends): bool ordering
  is `false < true` direct, generic, and in containers;
  `toI64` saturates (NaN -> 0, clamp, truncate) -- a bare
  LLVM `fptosi` is poison out of range and must never be
  emitted unclamped; `min`/`max` propagate NaN from either
  side; `abs(-0.0)` is `-0.0` on both backends. Compound
  assignment mirrors the binary operator in the checker:
  `%=` is i64-only, so no backend ever sees an `f64` `%`
  (C99 ICE / LLVM `frem` split before slice 48).
- Main signature (slice 49): fallible main's Ok is the exit
  code, so only i64/bool/f64 Ok type-check; str/aggregate Ok
  is `E_MAIN` in the checker for both backends. No backend
  ever truncates a pointer or ICEs on a main return shape.
  An f64 Ok converts like `toI64` (NaN -> 0, saturate, slice
  50): the exit-code path never emits a bare C cast or LLVM
  `fptosi` on an unclamped double.
- f64 derived ordering is total (slice 51, both backends):
  NaN greatest in `Vec.sort`/`isSorted`/`binarySearch`,
  `sortBy` keys, and enum/`Option` payload order; a
  comparator that makes NaN equal to everything is a bug
  (shell sort vs libc qsort placed it differently, neither
  sorted). Direct `<`/`==` stay IEEE; `min`/`max`/`minBy`/
  `maxBy` keep first-wins, NaN never replaces.
- Fresh-temp spills evaluate where the source does (slice 53,
  C99 #strict): a borrowed fresh temporary in a conditional or
  repeated context (`&&`/`||` RHS, match/if arm, while
  condition, assert message) assigns in place via a late-init
  statement temp, never hoisted above the statement — dead
  branches run nothing, loop conditions re-run per check and
  drop the previous value. Straight-line spills keep hoisting
  for operand order.
- `allocLive()` exposes the live registered count; leak tests assert
  it returns to its starting value once owned locals drop (shared
  `Mutex`/`Chan` handles stay counted while reachable).
  A registry entry surviving scope exit in a test is a leak bug,
  not a rounding error.
- In GC mode (`#nonstrict` anywhere) `kat_drop_ptr` is a no-op and
  the collector owns every block; the registry must not also free.
  LLVM IR enforces this at emit time: `#nonstrict` drop/retain/free
  call lines are deleted (set_drop stays -- the collector runs
  destructors; `kat_gc_free_buf` stays -- manual handles), and
  `#strict` calls mode-constant `_strict` entries instead.

### LLVM backend (slices 19-25): conservative GC, drop glue

- Every LLVM runtime/codegen heap allocation goes through
  `kat_gc_malloc` (`#strict` IR: the mode-constant
  `kat_gc_malloc_strict` entry, same impl) (16-byte header
  registry, `llvm_gc.c`;
  destructors for closure envs/chan handles live in a side
  table keyed by payload, taken on release, removed by the
  sweep, moved by a moving realloc); the
  only raw `malloc`/`free` left in the emitted IR is inside the
  collector itself. `gc*`/`allocLive` report that registry —
  never stub values.
- `#nonstrict` collection is **conservative mark-sweep**, not
  precise statepoints: roots are main-thread stack words +
  callee-saved registers (`setjmp` buffer), then marked heap
  contents word by word; interior and one-past-the-end pointers
  retain. False retention (stale word, pointer-shaped integer)
  is allowed for a cycle; freeing anything reachable is not.
  Collection buffers are scanned whole, so every removal that
  vacates a slot zeroes it (slice 90, C99): Vec clear/pop/
  remove/swapRemove/dedup/retain/truncate and Map remove/
  retain/clear leave no stale pointer retaining the removed
  element. LLVM removal does not zero yet (queued).
- Collection is stop-the-world (slice 23): every spawned
  thread registers a slot before user code (PENDING from
  the parent); the collector holds collect/gc/registry
  locks while SIGUSR1-stopping every other registered
  thread, scans parked stacks + ucontext registers, then
  releases. No thread is ever scanned while running, no
  stopped thread can hold a GC lock, a mid-cycle collector
  contender self-parks on a snapshot, and an exiting
  thread unlinks only after the cycle ends. `SIGUSR1` is
  reserved in `#nonstrict`; FFI threads are unscanned.
- `#strict` LLVM never collects. Slice 20 drop glue mirrors
  C RAII for bound values: owned locals/params drop at scope
  exit on every path, live flags clear where a move is
  evaluated, overwrite/Map-set drops the old value, and
  `allocLive()` returns to baseline at scope exit. The free
  (`kat_llvm_drop_ptr`) is registry-safe: only tracked
  blocks free, exactly once; literals/argv/FFI/aliases are
  no-ops. Since slice 24 the registry is an
  open-addressing hash table keyed by header address
  (like C's `kat_alloc`): insert/lookup/remove O(1)
  amortized, sweep iterates slots, table never shrinks;
  a list registry made N drops O(N^2) (60k strings:
  ~5.0s -> ~24ms). Free/drop/realloc never dereference
  the candidate pointer — double/bogus `bufFree` is a
  no-op. Slice 41: every `buf*` op on both backends
  validates the raw i64 handle against the live-buffer
  registry before dereferencing (C: dedicated hash set
  + counter feeding allocLive/gcLive, buffers stay raw
  allocations outside the GC heap; LLVM:
  `kat_gc_is_live` over the GC registry, and
  `kat_gc_free_buf` frees immediately in #nonstrict too,
  under `kat_gc_mu` so it cannot race a collection
  cycle). Bogus/freed handles return defaults, never
  crash; validation never dereferences the candidate.
  Slice 42: the same for socket handles — every fd-taking
  builtin validates the raw i64 fd against the live-socket
  registry (hash set + mutex in both runtimes; LLVM's lives
  in `llvm_gc.c`) before any syscall. Only Kat-created
  sockets (tcpConnect/tcpListen/tcpAccept/udpBind/
  udpConnect) operate; bogus/stdio/FFI/closed handles are
  no-ops/defaults and fdPoll treats them as absent. Close
  untracks first: exactly one close reaches the OS, so a
  double-close can never close a reused fd number.
  Internal https closes untrack too.
  Slice 43: the same for child-pid handles — waitPid/killPid
  validate the raw i64 pid against the live-child registry
  (hash set + mutex in both runtimes; LLVM's lives in
  `llvm_gc.c`, cleared by its atfork child handler) before
  any syscall. Only fork/spawn children operate; 0/-1/1/self/
  foreign/truncating/reaped pids are -1/false and never reach
  the OS, so killPid cannot signal a process group, every
  owned process, or a reused pid. waitPid/reap untrack what
  they reap; the fork child clears the inherited set; the
  signal number is range-checked 0-64 pre-truncation.
  Slice 44: ports are range-checked 0..65535 pre-syscall
  on both backends (tcpConnect/tcpListen/udpBind/
  udpConnect/udpSendTo/bufUdpSendTo) — an i64 port is
  never truncated to 16 bits, so p + 65536 cannot wrap
  onto p and -1 cannot bind 65535; 0 stays ephemeral.
  Slice 45: timeouts/recv sizes never truncate — poll
  timeouts saturate at INT_MAX ms (negative = forever;
  4294967295 used to wrap to an infinite wait), tcpRecv/
  udpRecvFrom max caps at 64MiB with the fd checked before
  allocating (i64-max overflowed the alloc: C OOM, LLVM
  segfault), fdShutdown how is 0..2 only, guiOpen dims
  1..32767 only, dateStr/timeStr check localtime failure.
  Slice 46: allocation sizes never wrap — chan cap*elem
  and pad width panic past 256MiB (chan<i64>(2^61) wrapped
  to a 0-byte buffer; pad was O(width^2) with no ceiling),
  bufNew past 256MiB returns -1 (was C OOM exit / LLVM
  segfault) and its internal callers propagate -1.
  No pre-generated GC/stats IR is embedded in
  `llvm_backend.py` (Clang-23 f0x floats broke clang
  <= 22; glibc layouts were baked in): `llvm_gc.c` +
  `llvm_stats.c` compile to cached bitcode with the
  user's clang at link time, collector entry points keep
  `noinline` in C, and `regen_llvm_gc.py --check` is the
  guard. Slice 21
  container-mutation drops and slice 22 temporary drops
  (discarded/borrowed fresh temps, combinator payloads
  that do not survive) keep `allocLive()` at C's numbers
  on the drop probes. Fresh match scrutinees drop at
  statement end / abrupt exit on both backends, and
  borrowing a payload out of a match expression over a
  temporary scrutinee is `E_BORROW` (the binding's
  lenders are the scrutinee place, captured at check
  time). Slice 25 closure env ownership (both backends):
  the env registers a destructor in the allocation
  registry; owned captures carry live flags inside the
  env, cleared where the body moves one out (conditional
  paths included), and the destructor drops whatever is
  still live when the env refcount reaches zero — bound,
  overwritten, container-stored, never-called, spawn
  (dropped after the thread body) and parallel-for
  (shared env dropped after the join) alike. Plain-fn
  copies retain the env at every copy site
  (decl/assign/return/arg/store/capture-fill; Option/
  Result/enum payloads retain recursively), so a copy
  can never outlive its env; self-assignment neither
  retains nor drops. Borrow captures are never dropped
  by the env. Scoped combinator/lock closure literals
  (map/filter/lock/read/write/unwrapOrElse/...) drop
  their env on both backends (slice 26): the literal
  spills to a late-init statement temp (C) / tracked temp
  (LLVM), assigned where it is created so capture
  snapshots keep source evaluation order — hoisting the
  env before the receiver runs would snapshot copy
  captures early. Drops at statement end and on every
  abrupt exit; re-evaluation (while condition) drops the
  previous env first. Fresh place/receiver temporaries
  (slice 28, both backends): a fresh owned value used only
  as an index base, Vec/Map/user method receiver, or
  len/join argument spills to a statement temp (C:
  receiver_addr late temp, assigned in place so evaluation
  order and while-condition re-evaluation drop the
  previous value first; LLVM: gen_place track_fresh) and
  drops at statement end / abrupt exit. Callers that move
  a payload out of the place (Option/Result unwrap) must
  not track it; &-returning user/trait methods do not
  track the receiver (view escape). Checker rejects
  mutating a temporary and storing a view into one, so
  the statement-end drop cannot dangle.
  Fresh owned results (slice 95, C99; LLVM already
  tracked them): a match/if expression, an `else`
  fallback and a `?` unwrap move or construct an owned
  result exactly like a call, so they spill/drop at
  every borrow, discarded-statement and match-scrutinee
  site (one FRESH_OWNED_KINDS list in katc.py); str
  comparison operands and a field read off a fresh
  temporary (`mkHolder().s`) drop their base the same
  way. Places are never in the list: their owner drops
  them, and the checker rejects moving a borrowed
  payload/field out, so the statement-end drop cannot
  dangle or double-free.
  Variant construction is not a place (slice 96): a unit
  variant node (`Shape.Dot`, bare `Dot`, `None`) is ident/field
  shaped but an rvalue, so is_place() excludes it — auto-borrow,
  generic &T inference and &mut-method receivers all reject it
  pointedly instead of addressing a temporary (was
  E_ICE_CODEGEN); `&Shape.Dot` is E_BORROW bind-first. A local
  shadowing a variant name stays a place.
  Temp-rooted field/index places (slice 106, C99): a field
  or element chain rooted in a fresh temporary
  (`mk().headers.len()`, `mk().inner.items`, `mkArr()[0]`)
  is addressable only through the spilled base statement
  temp -- gen_lvalue spills the root (slice 95 pattern) so
  (*temp).field is the place and the whole base drops once
  at statement end; foreach over such a place iterates it
  in situ instead of copying the field out (copy + root
  drop double-freed). Was E_ICE_CODEGEN on C99 only.
  Shared handles (slice 29, both backends): Chan/Mutex/
  RwLock/Atomic impls carry the registry refcount; every
  copy site retains (decl/assign/return/arg/store/capture
  via needs_retain, plus collection element copies --
  get/first/last/clone/filter/find/values/getOr/takeWhile
  -- closure-param element copies, and lock copy-out of a
  refcounted payload) and every drop decrements. The
  registered destructor drops the payload / queued chan
  values, frees data/buffer, destroys the sync primitive.
  Fresh handle receivers spill to statement temps. The
  parallel-for done chan is retained per worker and
  dropped in the entry after send, so main's post-join
  drop cannot destroy it under an exiting sender (TSan).
  Spawn extra roots carry the exact env size: the GC
  scans `env..env+size`, never a fixed 64 bytes past a
  small env (TSan heap-use-after-free, slice 25).
  `#nonstrict` free/drop are no-ops; realloc leaves the old
  buffer to the collector (alias headers may point at it).
- Counts are backend-specific (granularity/thresholds): tests
  assert survival/reclaim/bounds on LLVM, not C's exact numbers.

## 3. Closure kinds: `fn` / `fnborrow` / `fnmove`

- Plain `fn(T) -> U` values copy (refcounted env, §2) and may be
  stored in containers, passed, and returned. They never carry
  borrow captures.
- `fnborrow(T) -> U` (borrow-capture closure) is local-only: it
  never type-checks into a container, a return, or a plain
  `fn(...)` parameter (`E_BORROW`). Its captures' loans are tracked
  for the closure's whole scope. Exemptions are only where escape
  is impossible by construction: a literal handed to a synchronous
  builtin consumer (lock/read/write, combinators — invoked before
  return, never stored; move captures stay call-once there) and
  the `parallel for` body (workers join before the statement
  ends; captures `Sync`-checked, binding immutable + no-move).
- `fnmove(T) -> U` (move-capture closure) is call-once and never
  copies (`is_copy_t` is false): calling consumes the binding in
  `#strict`; calling through a field/index is `E_MOVE`. `spawn`
  requires `fnmove() -> void`, so thread captures always move.
- A closure kind is never silently coerced to another: escape or
  reuse is a pointed error naming the fix (bind locally, or capture
  with `move |...|`).

## 4. `&mut` moves, `&` copies

- `&T` is a copy type; `&mut T` is not (`is_copy` excludes it).
  Binding, passing, or returning a `&mut` consumes the source
  binding wherever `#strict` rules apply, including across the
  interop boundary — two live `&mut` aliases to one place must be
  unrepresentable.
- Downgrading `&mut T` to `&T` is the only implicit reference
  conversion, and it copies the downgraded view.
- While a `&mut` loan lives the owner is unusable; while any loan
  lives the owner cannot move, be `&mut`-borrowed, or be assigned
  (fields/elements included). Loans are lexical (scope of the
  holding variable) and conservative: aggregates and call results
  carry their lender, so escape through a struct/array/return is
  rejected even when a smarter checker could prove it safe.
- `swap` of a type containing a borrow is rejected in `#strict`:
  swap cannot track the lender scope.

## 5. One-way interop

- `#nonstrict` may import `#strict`; `#strict` importing
  `#nonstrict` is `E_IMPORT` at the import statement. A file with
  no directive inherits its importer's mode. Each function is
  checked under its own file's directive.
- An all-`#strict` binary contains zero GC symbols and no collector
  runtime. Linking the GC is triggered only by a `#nonstrict` file
  in the program (`any_nonstrict`), never by a library a strict
  file imports.
- Boundary values are never marshalled or copied implicitly:
  scalars copy, `&T` lends for the call, owned values move, `&mut`
  moves (§4). In mixed programs the GC owns boundary allocations
  (§1, §2), so the strict side's guarantees degrade to
  borrow-checking only — never to use-after-free.
- `spawn`/`parallel for`/channels work in `#nonstrict`: the Purr
  Collector is generational + incremental (per-thread TLAB bump
  allocation, no global alloc lock on the fast path; minor
  collections mark only the nursery from precise shadow roots +
  bounded conservative stack scan + dirty cards; write barrier
  only in `#nonstrict` codegen; major marking in bounded
  stop-the-world slices with Dijkstra insertion barrier, then
  incremental sweeping; objects never move, promotion is
  tenure-in-place; park at allocation/statement safepoints,
  blocked-in-channel/mutex/sleep counts as parked, channel
  buffers and spawn envs are roots). Concurrent marking is not
  landed — do not claim it. `Send`/`Sync` are derived auto
  traits (SPEC §8): borrows are never `Send` (no lifetimes), and
  every thread-crossing point — chan/mutex/rwlock creation,
  channel send/recv, lock, spawn captures, parallel-for
  captures/elements — enforces them in both modes with
  `E_THREAD`. Generic crossings require an explicit
  `<T: Send>` / `<T: Sync>` bound.

- Clone is explicit, never a hidden shallow copy: a type is
  cloneable only as copy/str/plain-value, a user `impl Clone`,
  or a container/Option/Result/array of cloneable parts, and
  every clone the compiler emits (x.clone(), Vec/Map
  clone/take/drop/slice/keys/values, nested) produces a fresh
  independent owner in both backends. `<T: Clone>` is
  satisfied by every cloneable type (slice 37) and lowers
  per concrete type; an unbounded parameter records a clone
  requirement. Default is builtin only for scalars/str/empty
  Vec/Map/None (and arrays of defaults); structs/enums need
  `impl Default`. `T.default()`/`i64.default()` and
  `unwrapOrDefault` build the default only where asked
  (unwrapOrDefault: only on None/Err, Err payload drops).
  Impls reached only through generic instantiation count as
  reachable for `W_UNUSED_FN`.
- Trait signatures are exact: wrong self kind, return type,
  argument count or parameter type in any `impl Trait for T`
  is `E_TRAIT` (slice 38: `other: T`/`&mut T`/wrong type in
  Eq/Ord, user-trait params, generic methods in trait impls),
  never an ICE at the call site or a wrong-shape LLVM read.
  `Self` substitutes as a whole word (a type named `Selfish`
  stays `Selfish`). `Error.source` is the one optional
  method: an impl that omits it gets a synthesized default
  (`None`) registered like a written method, so bound calls
  and the fallible-main cause chain never name a missing fn;
  the synthesized decl is exempt from unused-fn warnings, and
  impls of a trait method called through a bound count as
  reachable.
- Generic `From` impls (slice 39) are coherent: parameters are
  single-uppercase-letter names declared by use on either side
  of the impl, `?` conversion matches exactly one impl by
  unification (overlap is `E_REDECLARE` at the impl, never an
  ambiguous pick at the `?`), and an unknown longer source name
  is `E_NAME` — a typo can never become a blanket conversion.
  The conversion fn monomorphizes per error-type pair on both
  backends, substituting inside generic clones like
  `iterator_next`. Fresh field-access bases (`make().v`) drop at
  statement end on LLVM like C; partial moves out of a field
  stay `E_MOVE`, so the field is only borrowed.

## 5b. Module visibility

- A file with any `pub` decl has a private-by-default surface:
  non-`pub` decls are reachable only from their own file, however
  imported (flat/selective/qualified). Every use site checks —
  calls, fn values, type naming (annotations, signatures, explicit
  type arguments), construction, match patterns, field/method
  access on inferred values, `impl` on a private type/trait,
  trait bounds. A hole at any one site is a bug, not a feature.
- Inferred private values stay usable as opaque handles (pass
  them back into `pub` fns, through generics); only naming or
  opening them outside their file is `E_VIS`. Internal type
  validation of inferred/substituted types must not re-check
  visibility (`vis=False` paths in `check_type_exists`).
- Per-field `pub` / `pub` methods (slice 54): any `pub` field
  makes the struct's other fields file-private (read/write/
  borrow/construct cross-file is `E_VIS`, generic structs too);
  any `pub` inherent method makes the type's other inherent
  methods/associated fns file-private. None marked = legacy
  follow-the-type. Trait impl methods take no `pub` (`E_PARSE`).
- Files with no `pub` keep the legacy flat rule. Qualified type
  names canonicalize to the plain decl name before codegen, so
  neither backend ever sees `lib.Point` as a type spelling.

## 5c. Expected-type inference (slice 59)

- The expected type propagates into match/if arms and array
  elements; an arm/element that cannot infer alone (`None`,
  `Ok`/`Err`, bare variant, `[]`) defers and rechecks against
  the sibling type, `Ok`/`Err` partial types completing each
  other. Deferred rechecking rolls back loans/instantiations
  from the failed attempt, and move/loan merging treats a
  deferred arm exactly like a first-pass arm — inference never
  weakens `#strict` move checking. A bare type-parameter
  expectation says nothing and defers to siblings.
- Generic-call arguments (slice 61): unbound parameters are `?`
  wildcards in the argument's expected type; an argument whose
  result still carries `?` leaves, or that cannot infer alone,
  defers (moves/loans/instantiations rolled back) and rechecks
  after siblings pin more parameters, so no `?` or unbound
  parameter spelling ever reaches codegen. Partial types from a
  deferred nested generic pin what they can. The expected return
  type may pin the rest. Unpinnable parameters are `E_GENERIC`,
  never a leaked unknown type.

- Constant strings (slice 62): a literal concat or all-text
  interpolation folds to one string constant on BOTH backends
  (katc.py `const_str`, mirrored in llvm_backend.py), so
  `allocLive()` agrees number-for-number in `#strict`;
  runtime concat allocates once per `+` on C99, while LLVM
  fuses a 3+-operand chain (`a + b + c`) into one
  allocation (perf loop 2026-12-24, same builder as fused
  interpolation; operands still evaluate left to right,
  fresh operands drop at statement end, `#strict`
  `allocLive()` still ends at 0 on both).
- Lock re-entry (slice 63): both runtimes keep a per-thread
  held-lock list (impl + mode mutex/read/write), checked
  before acquiring. Same-thread Mutex re-entry, RwLock
  upgrade/write re-entry, and read-inside-write panic
  (exit 101) instead of deadlocking silently; recursive
  read and nesting different locks stay legal. The list is
  thread-local -- no shared state, no race, cross-thread
  contention untouched -- and alias handle copies share the
  impl pointer, so they are caught. A void implicit return
  under the GC runs as a statement (never `__auto_type` of
  void); that ICE hit `#nonstrict` lock closures ending in
  `println`.
- Located panics (slices 64-68): arithmetic, Vec/Map method,
  channel/lock, string-size (replace/repeat/padStart/
  padEnd 256MiB ceilings), and failed-assert panics carry
  the exact Kat call
  site on both backends, byte-identical, imported files
  included. Codegen passes explicit file/line literals
  (`loc_args`), never `__FILE__`/`__LINE__`; runtime-internal
  callers pass NULL/0 and keep the bare form.
- Typed constructors (slice 69): `Vec<i64>.new()` /
  `Map<str, i64>.new()` / `Chan<i64>.new()` and generic
  associated fns with explicit type arguments
  (`Pair<i64, str>.make(...)`) resolve in the checker to the
  same `method`/instantiation nodes as the annotated forms, so
  both backends emit identical code; explicit arguments are
  visibility-checked like annotations, and arguments must agree
  with the explicit seed. The parser's speculative type-argument
  parse requires `.ident(` after `>`, so comparisons never
  misparse.
- Typed constructors completed (slice 70): `Chan<T>.new(cap)`,
  `Mutex<T>.new(v)` / `RwLock<T>.new(v)`,
  `Option<T>.Some(v)` / bare `Option<T>.None`,
  `Result<T, E>.Ok(v)` / `.Err(e)`, `AtomicI64.new(v)` /
  `AtomicBool.new(v)` desugar in the checker to the exact
  nodes the lowercase/plain forms build (`mutex<T>(v)`,
  `Some(v)`, `atomicI64(v)`, the `None` variant ident), so
  both backends emit identical code and Send/Sync/payload
  checks are the existing ones. The parser's bare-constructor
  form is restricted to builtin type names, so comparisons
  still backtrack; a variant ident receiver spills as a
  temporary on LLVM instead of resolving as a variable.

- Type aliases (slice 71): `type Name<T> = Target` expands in
  the checker (`expand_type_aliases`) before any declaration
  registers, and the alias decls leave the program, so C99 and
  LLVM only ever see the target type -- move/drop/Send/Sync and
  diagnostics are the target's by construction. Target names
  resolve where the alias was written; caller arguments expand
  where they were written; a type parameter shadows an alias of
  the same name. Constructor/variant/pattern heads rewrite to
  the target head with the target's type arguments (bare generic
  alias constructors drop hole arguments so checker inference
  pins them). Cycles, unknown targets (validated even when
  unused), arity, duplicate/reserved names, private cross-file
  use, and impl-on-alias are pointed errors; `pub type` opts its
  file into a public surface like any pub declaration.

- Top-level consts (slice 72): `const NAME: T = <const-expr>`
  (T = i64/f64/bool/str or an alias for one) evaluates in the
  checker (`expand_consts`, after alias expansion) and folds to
  a literal at every use site -- expressions, `[T; NAME]` array
  sizes (encoded `@NAME` in the type string until folded), and
  match patterns (`pat_const` -> pat_int/pat_bool/pat_str) --
  and the decls leave the program, so C99 and LLVM only ever
  see the literal: no storage, move, drop, or backend
  disagreement by construction. The use-site walk is
  scope-aware (locals/params/loop and match bindings shadow a
  const); qualified `lib.NAME` resolves through the import
  namespace, private cross-file use is `E_VIS`, and `pub const`
  opts its file into a public surface. Every const is
  validated even when unused: cycles, unknown names,
  annotation mismatches, non-const initializers, i64 overflow,
  division by zero, out-of-range shifts, and non-finite f64
  are pointed errors (runtime arithmetic still wraps / is
  IEEE; a const may not). `const` is contextual, not a
  keyword. An uppercase name before a block brace is a value,
  not a struct literal, unless the brace opens `field:` pairs
  (`match LIMIT { ... }`, `for i in 0..LIMIT { ... }`).

- Safe access (slice 73): `e?.chain` is a parser desugar to
  `e.map(|__kat_safe_N| __kat_safe_N.chain)` with a `safecall`
  flag on the call node; the chain parse stops at a further
  `?.`/`?`/`++` so those bind to the whole Option result. No
  new AST kind reaches the checker or either backend: move,
  drop, borrow, and codegen are exactly `map`'s, except the
  checker flips a safecall whose chain returns `Option<V>` to
  `andThen` (flattening, Kotlin-style) by rewriting
  `option_method`, which both backends key off. The flag exists
  only for diagnostics: non-Option/Result receivers and void
  chains are pointed `E_TYPE` at the `?.`, never at the
  synthetic `map`/closure. Fresh binding names are
  parser-countered (`__kat_safe_N`) so nested safe accesses
  cannot capture each other; user code naming that pattern
  inside a chain argument would shadow -- arguments are inside
  the closure, so a user `__kat_safe_1` there reads the payload,
  not their variable (accepted, same class as `__kat_test_N`).

- Default parameter values (slice 74): the checker synthesizes a
  chain of wrapper fns, one per omitted arity (`W_k` binds the
  first k arguments, evaluates default k, calls `W_{k+1}` or the
  fn), appended to the decl list before checking, so defaults
  are checked like ordinary call arguments in the defining
  file's scope and both backends emit ordinary fns -- no backend
  knows defaults exist. Call sites redirect by arity in
  `check_call`/`check_method_fn_call` after visibility checks;
  diagnostics inside the chain use `display_name` (the written
  fn/method name), never the synthetic wrapper name. The parsed
  default nodes are cleared from the decl after synthesis so
  backend/warning scans never visit unchecked expression nodes;
  the checked copies live in the wrapper bodies. Wrappers are
  `synthetic`, so unused-fn warnings never name them.

- Struct field defaults (slice 87): the checker synthesizes a
  zero-arg fn per defaulted field (generic over the struct's
  type params, `display_name` "P.x default"), appended to the
  decl list before checking, so defaults are checked in the
  defining file's scope and both backends emit ordinary fns --
  no backend knows field defaults exist. Construction (literal
  and constructor form, plain and generic) inserts a call for
  each omitted defaulted field after the written fields; the
  parsed default nodes are cleared from the decl after
  synthesis. The synthetic fns are `pub` (a pub struct's
  defaults must be callable cross-file) and `synthetic`, so
  unused-fn warnings never name them. The formatter consumes
  the closing token of an empty brace pair it prints as `{}`
  (P {} used to mangle the rest of the file).

- Named arguments (slice 75): the parser records `arg_names`
  (parallel to `args`, only when some argument is named, so
  plain calls keep their exact AST); the checker reorders
  `args` into parameter order and drops `arg_names` at the
  resolution site -- user fn (`check_call`), method/associated
  fn (`check_method_fn_call`, parameters after self, before
  the slice-74 wrapper redirect), trait signature, struct
  constructor fields -- so move/borrow/codegen only ever see
  a positional call. (Argument order: slice 76 below.)
  Supplied arguments must form a parameter prefix: trailing
  defaults omittable, never skippable. Pipe prepends a
  positional slot; a trailing lambda (flagged `trailing`)
  binds the last parameter even after named arguments.
  Builtin/closure/collection/Option/atomic/variant paths call
  `reject_named_args` -- a name there is pointed `E_ARITY`,
  never silently positional. The token-based formatter needs
  no change.
- Argument evaluation order (slice 76): multi-argument user,
  generic, method, trait, closure, native-builtin and min/max
  calls evaluate left to right (parameter order for named
  arguments) on both backends. The C backend spills each
  argument into a `kat_arg_` temp in order (`sequenced_call`)
  because C order is unspecified and gcc goes right to left;
  closure callee evaluates before its arguments.
  Collection builtin methods route through `sequenced_call`
  since slice 96 (receiver pointer first, then arguments;
  the get/getOr/resize/fill special paths generate key/size
  before default/fill so hoisted temps keep source order).
  Slice 112 closed the remaining C-chosen corners: a fresh
  owned probe (Vec contains/indexOf/find/binarySearch value,
  join separator, Map key, startsWith/endsWith argument)
  spills in place instead of hoisting above the statement
  (hoisting ran it before a fresh receiver, diverging from
  LLVM), binarySearch/join/index calls sequence receiver
  then probe/index (join previously evaluated the receiver
  address twice), and `sequenced_call` no longer bails on a
  fresh-receiver address `&(kat_recv_N)` -- the pointer temp
  lives inside the sequenced statement expression, inside
  the receiver temp's scope, so getOr/insert/set arguments
  now sequence left to right under gcc too.
  Slice 96 also fixed `"k" + strOf(trace(2))` evaluating
  trace twice on C99 (the literal+strOf fusion regenerated
  an operand already hoisted into a statement temp) and
  `println(ms.getOr(k, &fallback))` ICE'ing on a double
  dereference of the &T aggregate result. (Binary operands:
  slice 77 below.)
- Binary/interp evaluation order (slice 77): binary operands
  and string-interpolation pieces evaluate left to right on
  both backends, including which panicking operand reports
  first (`a[9] + 10 / z` is the bounds panic everywhere).
  The LLVM multi-piece interpolation builder and fused
  concat chains (perf loop 2026-12-24) keep that order:
  pieces/operands evaluate left to right, then one
  allocation is filled from them.
  The C backend spills both operands into `kat_bin_` temps
  in source order (`seq_bin`/`seq_values`, memory barrier
  after each spill so gcc cannot sink a load past a later
  call) whenever either side may have an observable effect
  (call, panicking div/mod/shift/index, `?`/else/match);
  pure operands stay inline, &&/|| already sequence in C,
  and flat >32-operand chains sequence the same way. The
  same slice fixed a pre-existing gcc #nonstrict bug:
  a fresh receiver (`mkVec()[0]`) lived in a
  statement-expression temp whose slot later calls reused,
  reading a clobbered length; fresh receivers now always
  spill to the statement-lived late temp (dropped in
  #strict, GC-owned in #nonstrict). Collection builtin
  method receiver/argument order joined in slice 96.
  Also fixed slice 76's loc spill: the file,line
  pair rode into sequenced_call as one temp, emitting
  invalid C, so located native builtins (repeat/padStart/
  padEnd/replace) ICE'd on the C backend; loc args now
  append unspilled (`tail=`).

## 6. Zero C leakage, emitted-C quality

- Brace escapes (slice 78): string interpolation is scanned on
  the RAW literal body (`parse_string_parts`), never after
  decoding, so `\{`, `\}`, `\x7b`, `\u007b` and `\u{7b}` are
  literal braces and cannot open/close an interpolation; `{{`
  and `}}` still collapse. A nested string inside `{expr}`
  (written `\"...\"`) keeps its own escapes and interpolations
  and its braces never close the outer interpolation. Empty
  `{}` / unclosed `{` are `E_PARSE` at the brace with the
  literal-brace spellings as the hint. Match patterns take the
  same literal reading (`"\{"` matches "{"), and a text-only
  string is a plain `str` node on both backends.
- Trait bounds in closures (slice 83): trait-method lookup
  reads `cur_bounds` (enclosing generic fn bounds merged with
  generic-struct owner bounds), never `self.fn` -- inside a
  closure `self.fn` is the closure and carries no bounds, so
  `o?.label()` / `o.map(|v| v.label())` on `T: Named` was
  E_TRAIT. No new AST/codegen: the same `trait_method` node
  monomorphizes per instantiation on both backends; unbounded
  or wrong-trait bounds and non-implementing instantiations
  stay pointed E_TRAIT.
- Raw strings (slice 80): `r"..."` / `r#"..."#` lex as one
  string token (hash count matched by backreference in
  `TOKEN_RE`; `#` is escaped there because the pattern is
  VERBOSE) and `raw_string_body` short-circuits both
  `parse_string_parts` and `decode_string`, so no escape or
  interpolation processing ever touches the contents on either
  backend. Unclosed raw strings are `E_PARSE` at the opener
  in `lex`, before the token regex can mis-blame the contents.
  The formatter passes the token through verbatim (idempotent,
  multiline included).
- Map literals (slice 84): `maplit` entries are a list of
  (key, value) tuples; every generic AST walker must recurse
  into tuples or calls/reads inside entries (and structlit
  fields) go unseen — the unused, must-use, and same-call
  borrow walkers were fixed to do so in this slice. C codegen
  spills key then value through `seq_values` per entry: as
  plain C call arguments their order is unspecified and
  gcc -O0 evaluated the value first. LLVM emits key, value,
  `_set` in IR order. A fresh map literal is an owned
  temporary on both backends (dropped when unbound).
- Use-inference (slice 85): a bare `var xs = []` / `var m = [:]`
  declaration scans the rest of its block (`_rest_stack`,
  maintained by `check_block`) for the first element-fixing use
  and pre-checks that use's arguments in a scratch scope —
  intervening top-level declarations simulated, loop bindings
  declared with element types — with moves, borrows, loans, and
  instantiations rolled back, so the real check of the use sees
  untouched state and enforces the inferred type. Closures are
  not scanned; a nested redeclaration shadows. The inferred type
  is passed as the literal's expected type, so codegen needs no
  special case on either backend.
- Expression bodies (slice 86) desugar in the parser
  (`parse_fn_body`) to a block whose only statement returns the
  expression (or the assignment node `parse_stmt` builds), so
  no checker/codegen path knows the difference. The one
  codegen fix it forced: C void `main` is `int main`, so a
  bare or void-expression return there emits `return 0;`
  (`cur_fn_name` in the C backend) -- it previously ICE'd,
  including plain `fn main() { return }`.
- Map rendering (slice 91): `println`/`strOf`/interpolation
  render a Map sorted by key (`["ana": 7]`, `[:]` empty),
  never hash-slot order. Both backends collect used entries
  into an index array plus a rendered-key array (keys render
  exactly once; the rendered array is GC-scanned in
  #nonstrict and registry-freed in #strict), insertion-sort
  by natural key order / `impl Ord` cmp / rendered key text
  with entry index as tie-break, then render values in that
  order. A generic Display/Ord impl nested inside a shown
  aggregate monomorphizes on both backends (LLVM's mono scan
  reads `show_type`; it did not before, so `Vec<Wrap<i64>>`
  printed structurally on LLVM while C used the impl).
- Str lines/isEmpty (slice 92): `s.lines()` / `s.isEmpty()`
  (and the free forms) are checker-level str methods like
  split/join, implemented in both runtimes
  (single-pass `kat_split_into`/`kat_lines_into` on C99
  since slice 108 and `kat_llvm_split_into`/
  `kat_llvm_lines_into` on LLVM -- the old count+part(i)
  rescan was O(n^2) on both, pieces byte-identical incl.
  UTF-8 snapping, push growth/capacity unchanged) with
  identical Rust semantics. These builtins borrow their str
  args: a fresh owned arg spills to a statement temp on C99
  (`borrow_str` via `temp_if_fresh`) and is tracked on LLVM —
  before slice 92, C99 `split(mk(), sep)` / `join(xs, mk())`
  leaked one allocation per fresh str arg.
- LLVM replace (2026-12-24 perf loop): `kat_llvm_replace`
  counts and fills hit-to-hit via `strstr` + span `memcpy`;
  dense hits (windowed average gap < 16 bytes, checked at
  power-of-two hit counts) restart/fill on the byte loop,
  since strstr call overhead dominates there. All allocas
  in the entry block. Semantics byte-identical to C99
  (non-overlapping, empty/overlong/no-match copy, 256MiB
  ceiling, one alloc).
- C99 search/replace/repeat/pad (slice 109): shared
  `kat_find_sub` jumps first-byte to first-byte via
  `kat_memchr` (native `memchr`, WASM byte loop; a hit landing
  exactly on the start offset — dense replace advancing by the
  pattern length — stays call-free) and verifies with
  `kat_memcmp` (2-byte patterns inline); `contains`/`indexOf`/
  `replace` count+fill run on it, replace fills with `memcpy`
  spans (<=8-byte replacements inline), and `repeat`/`pad`
  fill by doubling `memcpy` (`kat_fill_repeat`). Semantics,
  256MiB ceilings and one-allocation shape unchanged on both
  backends; adversarial dense non-match (`aaaa...` vs `aaab`)
  is still O(n*lf) worst case, same as before.
- LLVM case (2026-12-24 perf loop): `kat_llvm_case`
  (toUpper/toLower) flips 8 ASCII bytes at a time with a
  SWAR range mask and scalar-flips the tail; any byte
  >= 128 hands off to the decode/case-map/encode path
  (Latin/Greek/Cyrillic maps, invalid UTF-8 skipped one
  byte) and the fast loop re-enters after it. One alloc,
  semantics byte-identical to C99.
- C99 case (slice 110): `kat_os_case` matches the LLVM shape —
  `memcpy` copy-out, 8-byte SWAR ASCII flip (same mask formula,
  `memcpy` word load/store so alignment/aliasing-safe, WASM
  included), scalar ASCII tail, byte >= 128 to the existing
  decode/map/encode path with wide-loop re-entry. One alloc,
  semantics unchanged; ASCII upper+lower 120KB x50 best
  29.29 -> 8.35ms, mixed Unicode 36.67 -> 27.34ms
  (interleaved 21, verified identical output).
- Bare variant patterns (slice 93): `Circle(r) =>` / `Dot =>`
  resolve in the checker against the scrutinee enum and are
  normalized to the qualified `pat_enum` form before codegen,
  so both backends see identical ASTs and exhaustiveness /
  duplicate / guard / payload-view rules are exactly the
  qualified spelling's. Const expansion defers a bare name
  that names no const (a const of the same name still wins);
  on a non-enum scrutinee the old bare-name `E_MATCH` is
  unchanged, and a name that is no variant of the scrutinee
  is `E_NAME` with did-you-mean -- a bare name never binds
  or catches all. Bare `Some`/`None`/`Ok`/`Err` follow the
  same rule (slice 97): the parser tags them Option/Result,
  but when the scrutinee is a user enum owning that variant
  name the checker renormalizes to the qualified user-enum
  pattern; Option/Result scrutinees and enums without the
  variant keep the wrong-family `E_MATCH`.
- Bare payload-variant construction (slice 94): `Circle(2.0)`
  under an expected `Shape` (annotation/parameter/return/
  assignment/field/element/nested payload) is normalized in
  the checker to the qualified `Shape.Circle(2.0)` node, so
  payload/arity/visibility checks and both backends are the
  qualified spelling's exactly; the payload argument itself
  is checked against the payload type, so nested bare
  variants resolve. A local/fn/struct of the same name wins.
  Slice 103: with no expectation, bare unit and payload
  variants resolve when exactly one visible enum owns the
  name (`val d = Dot`); an expected enum wins over ambiguity,
  several visible owners are pointed `E_NAME` ambiguity, a
  sole private owner is `E_VIS` like the qualified spelling,
  and `Some`/`None`/`Ok`/`Err` never resolve this way.
- The user never sees a raw gcc/clang diagnostic. A C compiler
  rejection of emitted code is wrapped as `E_ICE_CODEGEN` ("this is
  a katc bug, not a problem with your program", Kat span where
  known); raw output appears only under `KAT_DEBUG_ICE=1`. A missing
  `--link` library is `E_TOOLCHAIN`, not an ICE.
- Emitted C99 compiles `-std=c99 -Wall -Wextra -Werror` with zero
  warnings; it is strict-aliasing / signed-overflow /
  uninitialized safe (wrapping arithmetic is done in unsigned,
  panics are explicit checks). `#line` directives map gdb and
  panics back to `file.kat:line`. `--emit-c` output stays readable.
- User names are mangled (`kat_v_`, `kat_f_`, `KatS_`, …) so Kat
  code may use C keywords and runtime symbol names safely.
  Diagnostics always use Kat type names, never mangled C.
- Panics print a clean Kat message with `file.kat:line:col` and
  exit 101 (trap on WASM) — never a segfault or UB from checked
  operations (bounds, division, shift, unwrap/expect).

## 7. Sanitizer and test gate

- ASan+UBSan on all `#strict` test programs, TSan on concurrent
  ones: zero leaks, errors, or races. If a sanitizer runtime is
  unavailable on the machine, that is documented honestly and
  alternatives are tried — a pass is never faked.
- Every compiler change ships positive runtime tests (under
  ASan+UBSan), negative compile-fail tests asserting exact error
  codes and spans, and adversarial edge tests (`tests/adversarial/`).
- `make gate` is the one gate: unit + compile-fail + adversarial +
  ASan/UBSan + TSan + `-Wall -Werror` C99 + compile-checked docs
  (`docs/check-docs.py`). Nothing is done unless it exits 0, or the
  staged gate honestly documents the unavailable pieces.
  **Staged:** the Makefile does not yet provide a `gate` target
  (today: `test`/`check`/`fmt`/`examples`/`install`/`bench`);
  sanitizer runs live in individual tests (e.g. the Mutex TSan
  stress in `tests/test_errors_mutex.py`) until the gate lands.
- Benchmarks are honest or unpublished: sources, versions, integer
  widths, overflow settings, backend, and flags travel with the
  numbers (`bench/BENCHMARKS.md`). If Kat looks worse, the numbers
  say so. Kat inherits its C backend; "no overhead beyond the
  backend" is the claim, never "beats Rust" on a backend artefact.
- `SPEC.md` and this file are updated in the same change as any
  semantics change. Docs examples are compile-checked
  (`docs/check-docs.py`); a doc claim without a passing example or
  test is staged wording, not a feature.
