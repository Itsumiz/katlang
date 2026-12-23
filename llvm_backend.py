#!/usr/bin/env python3
"""Kat LLVM backend, slices 1-68: textual LLVM IR emission.

Reuses katc's lexer/parser/typechecker/borrow checker (the AST
arrives checked and type-annotated); only codegen is new here.
C99 remains the default backend -- this is opt-in via
`--target llvm` (IR + clang to a native binary) or `--emit-llvm`
(write the .ll).

Slice 1 coverage: functions + recursion, i64/f64/bool/str,
arithmetic/comparison/bitwise/shifts (with the same panic guards
as the C runtime: division/modulo by zero, INT64_MIN / -1, shift
count outside 0..=63), if/else, while, for over ranges,
break/continue, string literals/concat/interpolation, print/
println/eprint/eprintln, len/strOf/toI64/toF64/abs/min/max,
sqrt/floor/ceil/round/trunc, assert/panic/exit, &scalar borrows
(real pointers: &mut writes reach the caller), if-expressions,
main returning void
or i64. Runtime is libc called directly (printf/puts/fputs/
malloc/strlen/strcmp/snprintf) plus small helpers emitted in IR
(concat, i64/f64 to-string matching the C runtime's %.10g + ".0"
rule, panic exit 101).

Slice 2 adds structs: named IR types, literals (incl. the
Point(x, y) constructor sugar, which the checker desugars to a
structlit), nested structs, str/scalar fields, field read/write/
compound-assign/++/-- through places (locals, &struct params,
nested fields, spilled temporaries), by-value params/returns,
&struct/&mut struct as real pointers, impl methods (borrow/mut/
move self + associated fns), and deep ==/!= (str fields compare
by content, like C). Struct copies are value copies; str fields
are shallow pointer copies with no drop yet -- strings leak in
this backend exactly as in slice 1, never double-freed.

Slice 3 adds Vec<T> (T = i64/f64/bool/str/struct/Vec<T>): one
IR type {ptr, i64, i64} (data/len/cap, like C), literals and
Vec.new(), push/pop/get/set/first/last/insert/remove/
swapRemove/extend/clone/clear/truncate/reserve/shrinkToFit/
capacity/len/isEmpty, sort (scalar/str, qsort) / reverse /
swap, contains/indexOf, sum/product, join, indexing (read/write/
compound/++/--, field-of-element), for-in (value and
index+value, len snapshot like C), &Vec/&mut Vec and by-value
params/returns, Vec struct fields, deep ==/!=. Bounds and
empty-pop/first/last panics match the C messages/exit 101.
Buffers and str elements leak exactly like slice 1-2 strings
(no drop yet, never double-freed); clone copies the buffer
(capacity preserved, like C) with shallow elements.

Slice 4 adds fixed arrays [T; N] (T = i64/f64/bool/str/struct/
Vec<T>/[U; M]): IR type [N x T], literals (typed or inferred),
indexing read/write/compound/++/-- through places (locals,
&array/&mut array params, struct fields, nested arrays, spilled
temporaries like make()[i]), by-value params/returns, array
struct fields, Vec<[T; N]> elements, len() (compile-time N,
argument still evaluated), for-in (value and index+value, over
locals, borrows and temporaries), deep ==/!= (str elements by
content, like C). Out-of-bounds indexing panics with the exact
C message/exit 101 via the shared index-panic helper.

Slice 5 adds Option<T>/Result<T, E> (payloads any slice 1-4
type, incl. nested Option/Result, structs, Vec, [T; N]):
Some/None/Ok/Err, isSome/isNone/isOk/isErr, unwrap/expect
(C panic messages/exit 101; expect/okOr/withContext arguments
lazy like C, unwrapOr and plain `else` fallback eager like C),
okOr, ok()/err(), flatten, withContext, the `?` operator,
`else` fallback / `else fail` / `else { }` diverging block /
`else err -> ...` binding forms, deep ==/!=, ordering
(tag first: Some < None, Ok < Err, then payload), printing
and interpolation (Some(1), None, Err("bad"), struct/Vec
payloads as Some(...)), Option/Result struct fields,
Vec<Option<T>> elements, &Option/&Result params, and
Vec.min()/max() returning Option<T> (i64/f64/str, empty is
None, NaN scan behavior matches C). IR layout: Option is
{i1, T}; Result is {i1, T, E} -- both payload slots, no
union yet, so Result values are wider than C's tagged union
(semantics identical, layout internal only). Payloads leak like slice 1-4 strings (no drop yet).

Slice 6 adds Map<K, V> (K = i64/str/bool, V any slice 1-5
type incl. structs, Vec, [T; N], Option/Result, nested Map):
IR type {ptr, i64, i64, i64} (entries/len/cap/filled, like C)
with a per-instantiation entry type {K, V, i1, i1}
(key/val/used/tomb; Map<str, V> with an 8-byte V instead
caches the key hash in the entry tail padding as one i64
state word -- perf 2026-12-24, see map_info) and
per-instantiation slot/grow/set/
get_ptr/remove/clear helpers mirroring the C open-addressing
table exactly -- same FNV-1a (str) / splitmix64 (i64/bool)
hash, linear probing, tombstones, growth at load > 0.7 from
cap 16 doubling -- so hash-slot order (keys()/values()) and
capacity growth match C. Map.new()/mapNew<K, V>(), set/get/
getOr/has/remove/len/isEmpty/clear/keys/values/clone/extend/
capacity/reserve/shrinkToFit (slice 98),
len(map), indexing read (panic "Map key not found", exit 101)
and assign (insert/update), field-of-value places
(m[k].field), &Map/&mut Map and by-value params/returns, Map
struct fields, Vec<Map>/Option<Map> elements. get/getOr of an
owned V return a &V view into the entry (copy V by value,
&str as the string pointer), exactly like C; getOr's default
is eager for copy V and borrowed for owned V. keys()/values()/
clone() deep-copy str keys/values like C; extend() moves the
other map in (duplicate keys overwrite, field self-alias is a
no-op like C). Entries/keys/values leak like slice 1-5
buffers (no drop yet, never double-freed; the old entries
buffer is not freed on grow/extend either, so a #nonstrict
alias header never dangles).

Slice 7 adds enums + match: unit enums are a bare i64 tag
(like C); payload enums are a named IR type {i64, P...} with
one slot per payload variant (no union yet -- wider than C,
semantics identical), payloads any slice 1-6 type incl.
structs, Vec, [T; N], Option/Result, Map, nested enums.
Variant construction (qualified and contextual bare), match
statement + match expression over enum/i64/bool/str with
or-patterns, _ and payload bindings (the binding aliases the
payload slot in the scrutinee place, so owned payloads read
in place like C; scrutinee evaluated once, never moved),
deep ==/!=, ordering (tag, then payload), printing/
interpolation (Circle(2.0), str payload quoted, aggregate
payload ...), enum struct fields, Vec<Enum>/Option<Enum>/
Map values, &Enum/&mut Enum and by-value params/returns,
impl/associated methods on enums. Payloads leak like slice
1-6 buffers (no drop yet, never double-freed).

Slice 8 adds defer + labeled break/continue: deferred
call/assignment runs LIFO at enclosing-scope exit on
fallthrough, return (value computed first), break/continue
(incl. labeled, running every defer jumped over), and the
early returns inside ? / else fail; reads are by reference
against the scopes visible where the defer was written, so
an inner shadowing declaration never rebinds its names --
exactly the C backend. Labeled loops (outer: while/for)
break/continue from nested loops, defer-aware.

Slice 9 adds closures: a closure value is {ptr, ptr}
(fn, env) like C. Literal closures (expression and block,
incl. nested and immediately-invoked) lift to
@kat_llvm_closure_N(ptr env, params...); named fns used as
values get an env-ignoring wrapper. Captures follow the
checker exactly: copy types by value into a malloc'd env,
owned types by borrow (env holds a pointer to the captured
place, so mutations through either side are visible exactly
as in C; str borrow-captures hold the string pointer, so a
later rebind is not seen), move |...| owned captures by
value. Plain fn(T) -> U values copy/store/pass/return like
C (struct fields, Vec/Map/Option/Result/array elements,
params, returns); fnborrow stays local-only and fnmove
call-once because the checker enforces both before codegen.
Calling through locals/fields/indexes/temporaries works.
Consumers: Vec.map/filter/fold/any/all/count/find/rfind/
position/rposition/partitionPoint/retain/takeWhile/
dropWhile/forEach/sortBy/minBy/maxBy/sumBy/productBy,
Option/Result map/mapErr/andThen/filter/isSomeAnd/
isOkAnd/isErrAnd/unwrapOrElse/okOrElse/inspect/
inspectErr, Map.retain/any/all/count/forEach -- receiver
then closure evaluated first, element/key/value lending
(copy by value, owned as &T, &str as the string pointer),
short-circuit and len/cap re-reads exactly like C.
Environments leak like slice 1-8 buffers (no drop/refcount
yet, never double-freed; slice 19's GC reclaims them in
#nonstrict, and allocLive() observes the tracked count).

Slice 10 adds generics by monomorphization, exactly like
the C backend: generic fns (incl. impl methods on generic
structs and trait-bound calls -- v.show() where v: T: Show
resolves to the concrete Type__method, display() on scalars
is the builtin conversion) clone per concrete type-argument
set reachable from non-generic code, transitively, checker
annotations substituted; generic structs register per
instantiation (Pair<i64,str>) with substituted fields, so
literals/fields/deep ==/Vec/Map/Option/enum-payload/array
elements all work. Unused generic fns emit nothing.

Slice 11 adds Mutex<T>/RwLock<T> scoped locks and
AtomicI64/AtomicBool: handles are bare pointers like C's
KatMutexHandle.impl (copyable, aliasing the same lock),
payload in its own malloc'd slot behind a real
pthread_mutex_t/pthread_rwlock_t (64-byte opaque buffer,
x86_64 glibc sizes 40/56; cross targets must revisit).
lock/read/write evaluate receiver then closure, lock,
lend &mut T / &T (read of str lends the string pointer),
copy the payload out under the lock when the closure
returns it (str deep-copied), then unlock -- exactly C.
Atomics are a malloc'd i64 cell with seq_cst load/store/
atomicrmw (add/sub return the new value, swap the old,
like C's __atomic_*_fetch/exchange); AtomicBool stores
0/1 in the same cell. Handles work as params/returns,
struct fields, Vec/Map/Option elements and closure
captures.

Slice 12 adds threads: spawn (block / fn-call / closure-call
forms, captures exactly as the checker rules them -- move
captures owned by the thread), Chan<T> handles (bare impl
pointer, copyable/aliasing like Mutex) via chan<T>() /
chan<T>(n) / Chan.new(), send/recv/close/len/isEmpty and
len(chan), for-in draining (index+value too), select
(recv arms + at most one timeout arm, 1ms poll exactly
like C, timeout binding is the waited ms), and parallel
for over Vec/[T; N] (one detached thread per element,
joined on a done channel). The channel runtime mirrors
C's KatChan: pthread mutex + two condvars, unbuffered
rendezvous, buffered ring, close wakes everyone, send on
closed / recv from closed+drained / negative capacity /
select-all-closed panic with the C messages, exit 101.
Payloads are any slice 1-11 type (str/struct/Vec/Option/
enum/closure/Mutex/...), memcpy'd through the ring like
C. Send evaluates its argument before the receiver,
exactly like C's statement expression. Handles, buffers
and spawn envs leak like slice 1-12 buffers (no drop yet;
slice 19's GC reclaims them in #nonstrict, thread-safe
since slice 23, so nothing dangles).

Slice 13 adds the native stdlib core: args (argCount/arg/
args(), main now takes argc/argv), env (envGet as
Option<str>/envHas/envSet), cwd/pid/osName/exec (exit code
decoded like C: signal = 128+N, spawn failure -1), file IO
(readFile/writeFile/appendFile/fileExists/deleteFile/
readLine/input), time (nowMs/monotonicMs/sleepMs/sleep,
dateStr/timeStr local time), randomI64 (bounds swapped,
full-range span wraps like C), string helpers
(contains/startsWith/endsWith/substring with UTF-8 inward
snapping/toUpper/toLower with the C case map incl.
Latin-1/Greek/Cyrillic/trim/indexOf/replace/repeat with
the C oversize panics/parseI64 saturating/parseF64/
padStart/padEnd/chr/byteAt/charCount/codepointAt),
pi/eConst/tau, split/join. Semantics mirror the C
runtime's kat_os_* exactly. Allocas now hoist to the
entry block: an alloca inside a loop body grew the stack
every iteration (raytrace 480x360 aa=2 segfaulted before
this slice unlocked it; now byte-identical to C).
Buffers leak like slice 1-12 strings.

Slice 14 adds tcp/buf/fd/process/term natives: tcpConnect
(getaddrinfo loop)/tcpListen/tcpAccept/tcpPort/tcpSend/
tcpRecv/tcpClose, binary buffers (bufNew/Free/Cap/Get/Set/
Recv/Send/SendPart with -2 would-block/LoadFile/SaveFile,
zlib compress/decompress via dlopen like C), fdPoll/fdPoll2
masks, fdNb/fdNodelay/fdShutdown, fork/spawn/waitPid/
killPid/reap/sigIgnore/rssKb, termRaw/termKey/termCols/
termRows -- kat_os_* semantics mirrored exactly, so
defer.kat and kattunnel-shaped code run on this backend.
x86_64 Linux constants/layouts (addrinfo/pollfd/termios/
winsize) like slices 11-12; cross targets must revisit.

Slice 15 adds the last native family: gui* (X11 via dlopen
libX11.so.6/.so, no link-time dependency, headless guiOpen
is false and the rest no-op/0 like C) and httpsRequest
(OpenSSL via dlopen libssl.so.3/.so/.dylib, cert + hostname
verification on, SNI, "" on any failure, host:port split
like C). kat_os_* semantics mirrored exactly, so
kattunnel.kat itself now builds whole on this backend.

Slice 16 adds cross targets within the Linux/glibc family:
emit_llvm(triple=...) stamps the requested target triple
into the IR (default x86_64-pc-linux-gnu), so
--target llvm-linux-arm64 emits aarch64 IR that clang
--target=aarch64-unknown-linux-gnu compiles to an ARM64
object; linking needs the matching sysroot, and katc
reports a missing one as pointed E_TOOLCHAIN, never an
ICE. Same-OS only for now: the runtime's pthread/termios/
socket layouts and libc symbol names are glibc-shaped, so
macOS/Windows/WASM LLVM targets are pointed errors in
katc (the C99 cross targets cover those) until their
layouts/constants are mirrored per-OS.

Slice 17 adds fallible functions: `fn f() ! E` and
`fn f() -> T ! E` (ret is Result<T, E> / Result<i64, E>
exactly as the checker rewrites it), bare `return` and
fallthrough as Ok(zero) like C, `return x` wrapping Ok
(the checker's wrap_ok annotation, substituted through
generic clones in both backends), impl methods, and a
Result-returning main: Err prints `error: <msg>` (str/
Error/AnyError) or `error` to stderr and exits 1, Ok
exits with (int)Ok for i64/bool/f64 like C -- other Ok
types are pointed (C ICEs or truncates a pointer there).
Error/AnyError are char* like C. examples/syntax.kat now
builds whole on this backend.

Slice 18 adds the Vec statistics family, plain and *By
(avg/variance/.../nonileRatio and avgBy/.../nonileRatioBy,
56 ops): keys collect into a scratch f64 buffer in receiver
order (len snapshot, like sortBy; a closure pushing to the
same Vec in #nonstrict is not rescanned) and one runtime
dispatch (@kat_llvm_stat, llvm_stats.c beside this file,
compiled to a cached bitcode object by the user's clang
at link time and declared in _RUNTIME) computes exactly C's formulas -- Welford/Pebay
moments, shell-sorted quantile interpolation, scaled share
sums, NaN/inf poisoning and None conditions included.
Sorted-family *By closures never run when len/q already
fails the precondition, exactly like C; q/closure evaluation
order matches C too. Scratch buffer leaks like the rest.

Slice 19 adds gc*/allocLive: every runtime/codegen heap
allocation is tracked (16-byte header, llvm_gc.c beside
this file, compiled to a cached bitcode object by the
user's clang at link time like slice 18's stats;
_RUNTIME only declares its symbols)
and #nonstrict gets a conservative mark-sweep collector --
roots are the main thread's stack words plus callee-saved
registers (setjmp buffer), then marked heap contents word
by word, so struct fields, Vec/Map buffers, closure envs
and channel/mutex payloads keep their referents alive and
interior pointers count. NOT precise statepoints (roadmap):
a stale stack word or pointer-shaped integer retains
garbage for a cycle, but nothing reachable is freed.
Automatic collection before an allocation at an adaptive
threshold (max(1024 objects, 2x live) / max(256 KiB, 2x
live bytes)); KAT_GC_STRESS=1 collects at every allocation,
KAT_GC_THRESHOLD pins the object threshold.
gcCollect/gcLive/
gcCollections/gcPauseMaxMs/gcPauseAvgMs report real
freed/live/collection/pause numbers; counts differ from C
(allocation granularity and thresholds differ; gc.kat:
LLVM freed ~965/live ≤3/586 collections vs C 2742/4/40).
#strict never collects; gc* there stays the checker's
E_GC. In #nonstrict free is a no-op and realloc leaves
the old buffer to the collector, since an alias header
may still point at it.

Slice 23 makes collection thread-safe stop-the-world:
every spawned thread registers a slot before running user
code (PENDING from the parent, so a just-created thread is
never missed), the collector takes the collect/gc/registry
locks, SIGUSR1-stops every other registered thread (the
handler copies its ucontext registers, acks, parks;
SA_RESTART so interrupted syscalls resume), scans each
parked stack + registers, sweeps, releases. A thread that
wants to collect mid-cycle self-parks on a setjmp snapshot
instead of blocking unscanned; exiting threads wait out
the cycle before unlinking; fork() reinitializes the
registry in the child. SIGUSR1 is reserved in #nonstrict
(sigIgnore(10) no-ops). FFI-created threads are not
registered or scanned -- the documented limit. Still not
precise statepoints: roots are conservative stack/register
words on every thread.

Slice 20 adds #strict drop glue, mirroring C's RAII:
owned locals and params (str/Vec/Map/struct/enum/
Option/Result/array/closure env) drop at scope exit on
every path -- fallthrough, return, break, continue, ?
and else-fail early return -- innermost scope first,
defers before their scope's drops. Live flags clear
where a move is evaluated, so a value moved on one
if/match/&&/|| path still drops on the other;
assignment overwrite (ident/field/index, not through
&mut, self-assignment safe) and str += drop the old
value; Map set overwrite drops old value + duplicate
key and Map grow drops the old table; else-err,
chan-foreach and select recv bindings drop at their
merge/iteration end unless moved out. Glue is recursive
per type (tag-switched enums, active Option/Result
payload only) over kat_llvm_drop_ptr, the registry-safe
free: literals/argv/FFI/already-dropped pointers are
no-ops, first drop wins, so shallow copies cannot
double-free. allocLive()
returns to baseline at scope exit for owned locals,
like C. Slice 21 adds container-mutation drops:
Vec clear/truncate/set-overwrite/retain and Map
remove/clear/retain drop the removed owned key/values
in #strict (pop/remove/swapRemove return the element,
so ownership transfers and nothing drops), and
Vec/Map extend drops the moved-in source buffer/table
(elements transfer). Slice 22 adds temporary drops:
discarded fresh values (make(); v.map(...)) drop at
the statement; fresh temps borrowed by println/concat/
interp/&T arguments/len/strOf/while conditions (per
iteration)/foreach iterables spill to live-flagged
slots and drop at statement end or on any abrupt exit
(return/break/continue/?/else-fail), never on a
continue that must keep the iterable; combinators drop
the side that does not survive (unwrapOr/orelse unused
default + Err payload, ok()/err() unconverted payload,
filter-rejected payload, else-fail original error,
withContext old error, test-method fresh receivers).
allocLive matches C number for number on the drop
probes (and beats it on if-expression temps, which C
leaks). Fresh match scrutinees drop at statement end /
abrupt exit like C (borrowing a payload out of a
match expression over a temporary is E_BORROW).
Slice 25 adds closure env ownership, mirroring C: env
destructor + per-capture live flags in the env, refcounted
plain-fn copies (retain at copy sites, header mark word is
the #strict refcount), spawn env drop after the body,
parallel shared-env drop after the join. Slice 26 drops
scoped combinator/lock closure envs via track_temp (C's
late-init statement temp; while-condition envs drop per
iteration in gen_while). Slice 28 drops fresh
place/receiver temporaries (index into a fresh Vec/Map,
len(make()), join(split(...)), fresh method receivers)
via gen_place track_fresh, like C. Slice 29 refcounts
shared handles (Chan/Mutex/RwLock/Atomic) like closure
envs, mirroring C: copies retain at every copy site
(incl. collection element copies, closure-param element
copies, lock copy-out), drops decrement, the last copy's
registered destructor drops payload/queued values and
destroys the sync primitive; fresh handle receivers
track_temp at statement end. That was the last
documented #strict leak class.
Hash registry (slice 24): tracked headers live in an
open-addressing hash table keyed by header address
(like C's kat_alloc registry), not a linked list, so
insert/lookup/remove are O(1) amortized -- dropping
60k live strings went from ~5.0s (quadratic list scan
per drop) to ~24ms, matching C. The sweep iterates
table slots; the table never shrinks. Free/drop/realloc
are registry-lookup only and never dereference the
candidate pointer, so a double bufFree or a bogus
bufFree handle is a no-op here (C's raw bufFree still
crashes on those -- manual-handle UB there). The GC/stats C sources are compiled by the user's clang
at link time (runtime_objects, cached bitcode) -- no
pre-generated IR is embedded, so clang <= 22 and other
libc/OS layouts work; regen_llvm_gc.py --check guards
that no embedded IR creeps back. Collector entry points
keep noinline in the C source (roots must stay above the
scanned stack range); kat_gc_malloc/free/drop stay
inlinable for the LTO freelist fast path, as they were
in the embedded IR.

Slice 27 adds swap(a, b): exchanges two mutable places
(ident/field/Vec/array/Map index, &mut write-through) via
gen_place loads/stores; values move, drop flags stay with
each place, matching C. Found by C-vs-LLVM differential
fuzzing: 45/150 seeded programs used swap and failed to
build on LLVM; all build and match after this slice.

Slice 48 is scalar agreement (both backends): bool
ordering in binop (generic lt(false, true) was pointed
here, direct false < true was E_TYPE in the checker),
toI64 saturates via NaN/clamp selects (bare fptosi was
poison out of range and returned garbage), min/max
propagate NaN from either side, abs f64 mirrors
kat_fabs so abs(-0.0) stays -0.0, and the checker rejects
f64 %= (C99 ICE vs LLVM frem split). The family audit
behind it found every builtin and Vec/Map/str/Option/
Result/Chan method already present on this backend.

Not yet (pointed error, use the default C99 backend):
precise GC statepoints, non-Linux cross targets.
Roadmap order: GC statepoints (precise roots), then
per-OS runtime layouts for macOS/Windows/WASM.
"""

import copy
import hashlib
import os
import re
import struct
import subprocess


class LlvmUnsupported(Exception):
    """A checked program using something slices 1-68 cannot emit.
    katc turns this into a pointed diagnostic; never a traceback
    and never silently wrong IR."""

    def __init__(self, what, line=None):
        super().__init__(what)
        self.what = what
        self.line = line


# --- External runtime objects (Gemini review 2026-12-24) ---
# _RUNTIME used to embed pre-generated Clang-23 textual IR for
# llvm_stats.c + llvm_gc.c (~6k lines pasted into every .ll).
# That IR used LLVM 23 f0x hex-float syntax (clang <= 22 rejects
# it: E_ICE_CODEGEN "expected value token") and baked the dev
# machine's glibc layouts (pthread_cond/ucontext/sem_t/sigaction)
# into every binary. Now _RUNTIME only declares the symbols and
# katc's _link_llvm links bitcode objects compiled from the .c
# sources beside this file with the *user's* clang, cached by
# source+clang+flags+triple hash. Bitcode (not .o) so the native
# -flto link still inlines kat_gc_malloc's freelist fast path
# exactly as the single-module embedding did.
_RUNTIME_SOURCES = {
    "llvm_gc.c": ["-O1", "-fno-unroll-loops"],
    "llvm_stats.c": ["-O1", "-fno-unroll-loops",
                     "-fno-math-errno", "-ffp-contract=off"],
}


def _runtime_cache_dir():
    override = os.environ.get("KAT_LLVM_RUNTIME_CACHE_DIR")
    if override:
        return override
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(
        os.path.expanduser("~"), ".cache")
    return os.path.join(base, "kat", "llvm-runtime")


def runtime_objects(cc, triple=None, native=False):
    """Compile (or fetch from cache) llvm_gc.c + llvm_stats.c
    bitcode with cc; return [gc_bc, stats_bc] paths for the link.

    Raises LlvmUnsupported with a pointed message when the
    sources are missing beside this file or clang rejects them
    (katc turns that into E_TOOLCHAIN). Cache key covers source
    bytes, clang version string, flags and target triple, so
    editing llvm_gc.c or upgrading clang rebuilds; a stale
    object is never linked. KAT_LLVM_RUNTIME_CACHE=0 forces a
    rebuild into the cache dir every time."""
    here = os.path.dirname(os.path.abspath(__file__))
    try:
        ver = subprocess.run(cc + ["--version"], capture_output=True,
                             text=True, timeout=30)
        clang_ver = (ver.stdout or ver.stderr).splitlines()[0]
    except (OSError, subprocess.TimeoutExpired, IndexError):
        clang_ver = "unknown"
    cache = _runtime_cache_dir()
    try:
        os.makedirs(cache, exist_ok=True)
    except OSError:
        import tempfile
        cache = tempfile.mkdtemp(prefix="kat-llvm-runtime-")
    out = []
    for name, flags in _RUNTIME_SOURCES.items():
        path = os.path.join(here, name)
        if not os.path.isfile(path):
            raise LlvmUnsupported(
                f"LLVM runtime source {name} not found beside "
                f"llvm_backend.py ({here}); reinstall Kat or use "
                f"the default C99 backend (drop --target llvm)")
        with open(path, "rb") as f:
            digest = hashlib.sha256(f.read())
        cmd_flags = list(flags)
        if triple:
            cmd_flags.append(f"--target={triple}")
        elif native:
            cmd_flags.append("-march=native")
        digest.update(clang_ver.encode())
        digest.update(" ".join(cmd_flags).encode())
        bc = os.path.join(
            cache, f"{name[:-2]}-{digest.hexdigest()[:16]}.bc")
        if os.environ.get("KAT_LLVM_RUNTIME_CACHE") == "0" \
                or not os.path.isfile(bc):
            tmp = f"{bc}.tmp{os.getpid()}"
            cmd = cc + cmd_flags + ["-emit-llvm", "-c", path,
                                    "-o", tmp]
            try:
                r = subprocess.run(cmd, capture_output=True,
                                   text=True, timeout=120)
            except (OSError, subprocess.TimeoutExpired) as e:
                raise LlvmUnsupported(
                    f"cannot compile LLVM runtime {name} with "
                    f"{cc[0]!r}: {e}; check KAT_CC / PATH, or use "
                    f"the default C99 backend")
            if r.returncode != 0:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                extra = ""
                if triple:
                    extra = (f"\n(cross target {triple}: this "
                             f"usually means the {triple} sysroot "
                             f"/ libc headers are not installed)")
                raise LlvmUnsupported(
                    f"clang rejected LLVM runtime source {name}:\n"
                    f"{r.stderr.strip()[:2000]}{extra}")
            os.replace(tmp, bc)  # atomic; races just rewrite
        out.append(bc)
    return out


_IR = {"i64": "i64", "f64": "double", "bool": "i1",
       "str": "ptr", "void": "void",
       # Error/AnyError are const char* in C (slice 17).
       "Error": "ptr", "AnyError": "ptr"}
_DEFAULT = {"i64": "0", "f64": "0.0", "bool": "false",
            "str": "null", "Error": "null",
            "AnyError": "null"}


def _base(t):
    """Strip borrow/own wrappers: &str, &mut str, own str -> str."""
    if not t:
        return t
    for p in ("&mut ", "&", "own "):
        if t.startswith(p):
            return t[len(p):].strip()
    return t


def _is_ref_scalar(t):
    """&i64/&mut Point/... -- a pointer to the caller's slot.
    &str is different: str itself is already a pointer value,
    so an immutable borrow IS the char*. But &mut str must
    be a pointer to the slot, or rebinds (s += "!") would
    silently not reach the caller (slice 11 differential)."""
    return bool(t) and t.startswith("&") and \
        (_base(t) != "str" or t.startswith("&mut "))


def _vec_elem(t):
    """Vec<T> -> T (nested <> balanced), else None."""
    t = _base(t)
    if not t or not t.startswith("Vec<") or not t.endswith(">"):
        return None
    inner, depth, i = t[4:-1], 0, 0
    while i < len(inner):
        if inner.startswith("->", i):
            i += 2
            continue
        c = inner[i]
        if c in "<(":
            depth += 1
        elif c in ">)":
            depth -= 1
        elif c == "," and depth == 0:
            return None
        i += 1
    return inner.strip() or None


def _generic_args(t, name):
    """Name<A, B> -> [A, B] (nested <>/[] balanced), else None."""
    t = _base(t)
    if not t or not t.startswith(name + "<") or \
            not t.endswith(">"):
        return None
    inner = t[len(name) + 1:-1]
    args, depth, cur, i = [], 0, "", 0
    while i < len(inner):
        if inner.startswith("->", i):
            cur += "->"
            i += 2
            continue
        c = inner[i]
        if c in "<[(":
            depth += 1
        elif c in ">])":
            depth -= 1
        if c == "," and depth == 0:
            args.append(cur.strip())
            cur = ""
        else:
            cur += c
        i += 1
    if cur.strip():
        args.append(cur.strip())
    return args or None


def _option_elem(t):
    """Option<T> -> T, else None."""
    args = _generic_args(t, "Option")
    return args[0] if args and len(args) == 1 else None


def _result_parts(t):
    """Result<T, E> -> (T, E), else None."""
    args = _generic_args(t, "Result")
    return (args[0], args[1]) if args and len(args) == 2 \
        else None


def _map_parts(t):
    """Map<K, V> -> (K, V), else None."""
    args = _generic_args(t, "Map")
    return (args[0], args[1]) if args and len(args) == 2 \
        else None


def _lock_parts(t):
    """("Mutex", T) / ("RwLock", T), else None."""
    for name in ("Mutex", "RwLock"):
        args = _generic_args(t, name)
        if args and len(args) == 1:
            return name, args[0]
    return None


def _chan_elem(t):
    """Chan<T> -> T, else None."""
    args = _generic_args(t, "Chan")
    return args[0] if args and len(args) == 1 else None


def _is_handle(t):
    """Copyable shared handles: Chan/Mutex/RwLock/Atomic*."""
    t = _base(t)
    return t in ("AtomicI64", "AtomicBool") or \
        _lock_parts(t) is not None or _chan_elem(t) is not None


def _array_parts(t):
    """[T; N] -> (T, N), else None. Nested arrays: the inner
    [U; M] is T (greedy match takes the last '; N]')."""
    t = _base(t)
    if not t:
        return None
    m = re.fullmatch(r"\[(.+);\s*(\d+)\]", t)
    return (m.group(1).strip(), int(m.group(2))) if m else None


def _fn_type_parts(t):
    """fn(i64,str)->bool / fnborrow(...) / fnmove(...) ->
    ([params], ret), else None. Canonical spelling has no
    spaces; a leading & is the caller's to strip."""
    if not t or not t.startswith(("fn(", "fnmove(",
                                   "fnborrow(")):
        return None
    depth, i = 0, t.index("(")
    while i < len(t):
        if t.startswith("->", i):
            i += 2
            continue
        if t[i] in "(<[":
            depth += 1
        elif t[i] in ")>]":
            depth -= 1
            if depth == 0:
                break
        i += 1
    if depth != 0 or t[i + 1:i + 3] != "->":
        return None
    inner, ret = t[t.index("(") + 1:i], t[i + 3:]
    if not inner:
        return [], ret
    args, depth, cur, j = [], 0, "", 0
    while j < len(inner):
        if inner.startswith("->", j):
            cur += "->"
            j += 2
            continue
        ch = inner[j]
        if ch in "(<[":
            depth += 1
        elif ch in ")>]":
            depth -= 1
        if ch == "," and depth == 0:
            args.append(cur)
            cur = ""
        else:
            cur += ch
        j += 1
    args.append(cur)
    return args, ret


def _generic_parts(t):
    """("Pair", ["i64", "str"]) for "Pair<i64,str>", else None.
    Mirrors katc.generic_parts (types are strings)."""
    if not t:
        return None
    m = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_.]*)<(.+)>", t,
                     re.DOTALL)
    if not m:
        return None
    args, depth, cur, text, i = [], 0, "", m.group(2), 0
    while i < len(text):
        if text.startswith("->", i):
            cur += "->"
            i += 2
            continue
        ch = text[i]
        if ch in "<[(":
            depth += 1
        elif ch in ">])":
            depth -= 1
        if ch == "," and depth == 0:
            args.append(cur)
            cur = ""
        else:
            cur += ch
        i += 1
    args.append(cur)
    return m.group(1), args


def _subst_type(t, mapping):
    """Replace type parameters in t per {param: concrete};
    mirrors katc.subst_type (fnborrow/fnmove prefix kept)."""
    if not t or not mapping:
        return t
    if t in mapping:
        return mapping[t]
    if t.startswith("&"):
        prefix = "&mut " if t.startswith("&mut ") else "&"
        return prefix + _subst_type(t[len(prefix):].strip(),
                                    mapping)
    if t.startswith("own "):
        return "own " + _subst_type(t[4:].strip(), mapping)
    ap = _array_parts(t)
    if ap is not None:
        return f"[{_subst_type(ap[0], mapping)};{ap[1]}]"
    fp = _fn_type_parts(t)
    if fp is not None:
        pre = t[:t.index("(") + 1]
        return (pre + ",".join(_subst_type(a, mapping)
                               for a in fp[0]) + ")->"
                + _subst_type(fp[1], mapping))
    gp = _generic_parts(t)
    if gp is not None:
        return (gp[0] + "<" + ",".join(
            _subst_type(a, mapping) for a in gp[1]) + ">")
    return t


def _mangle_type(t):
    """IR-safe suffix for a Kat type; mirrors katc.mangle_type
    so mono names match the C backend's."""
    t = (t.replace("&mut ", "mutref_").replace("&", "ref_")
         .replace("<", "_lt_").replace(">", "_gt_")
         .replace(",", "_c_").replace("[", "arr_")
         .replace(";", "_semi_").replace("]", "_end"))
    return re.sub(r"[^A-Za-z0-9]+", "_", t).strip("_")


def _mono_name(name, type_args):
    return name + "__" + "__".join(_mangle_type(a)
                                   for a in type_args)


def _float_const(v):
    # Exact hex form: decimal IR constants must round-trip, hex
    # always does.
    bits = struct.unpack("<Q", struct.pack("<d", v))[0]
    return "0x%016X" % bits


# Libc signatures the runtime block already declares; an
# extern fn naming one of these must call through that
# declaration (converting widths), not redeclare it.
_RUNTIME_SIGS = {
    "puts": ("i32", ["ptr"]),
    "fputs": ("i32", ["ptr", "ptr"]),
    "malloc": ("ptr", ["i64"]),
    "realloc": ("ptr", ["ptr", "i64"]),
    "free": ("void", ["ptr"]),
    "memmove": ("ptr", ["ptr", "ptr", "i64"]),
    "qsort": ("void", ["ptr", "i64", "i64", "ptr"]),
    "strlen": ("i64", ["ptr"]),
    "strcmp": ("i32", ["ptr", "ptr"]),
    "memcpy": ("ptr", ["ptr", "ptr", "i64"]),
    "memset": ("ptr", ["ptr", "i32", "i64"]),
    "strcat": ("ptr", ["ptr", "ptr"]),
    "strchr": ("ptr", ["ptr", "i32"]),
    "exit": ("void", ["i32"]),
    "fflush": ("i32", ["ptr"]),
    "getenv": ("ptr", ["ptr"]),
    "setenv": ("i32", ["ptr", "ptr", "i32"]),
    "getcwd": ("ptr", ["ptr", "i64"]),
    "getpid": ("i32", []),
    "system": ("i32", ["ptr"]),
    "fopen": ("ptr", ["ptr", "ptr"]),
    "fclose": ("i32", ["ptr"]),
    "fseek": ("i32", ["ptr", "i64", "i32"]),
    "ftell": ("i64", ["ptr"]),
    "fread": ("i64", ["ptr", "i64", "i64", "ptr"]),
    "fwrite": ("i64", ["ptr", "i64", "i64", "ptr"]),
    "remove": ("i32", ["ptr"]),
    "fgetc": ("i32", ["ptr"]),
    "clock_gettime": ("i32", ["i32", "ptr"]),
    "srand": ("void", ["i32"]),
    "rand": ("i32", []),
    "strstr": ("ptr", ["ptr", "ptr"]),
    "strncmp": ("i32", ["ptr", "ptr", "i64"]),
    "strtod": ("double", ["ptr", "ptr"]),
    "localtime_r": ("ptr", ["ptr", "ptr"]),
    "nanosleep": ("i32", ["ptr", "ptr"]),
    "socket": ("i32", ["i32", "i32", "i32"]),
    "setsockopt": ("i32", ["i32", "i32", "i32", "ptr", "i32"]),
    "bind": ("i32", ["i32", "ptr", "i32"]),
    "listen": ("i32", ["i32", "i32"]),
    "accept": ("i32", ["i32", "ptr", "ptr"]),
    "getsockname": ("i32", ["i32", "ptr", "ptr"]),
    "send": ("i64", ["i32", "ptr", "i64", "i32"]),
    "recv": ("i64", ["i32", "ptr", "i64", "i32"]),
    "close": ("i32", ["i32"]),
    "connect": ("i32", ["i32", "ptr", "i32"]),
    "getaddrinfo": ("i32", ["ptr", "ptr", "ptr", "ptr"]),
    "freeaddrinfo": ("void", ["ptr"]),
    "shutdown": ("i32", ["i32", "i32"]),
    "poll": ("i32", ["ptr", "i64", "i32"]),
    "__errno_location": ("ptr", []),
    "fork": ("i32", []),
    "_exit": ("void", ["i32"]),
    "waitpid": ("i32", ["i32", "ptr", "i32"]),
    "kill": ("i32", ["i32", "i32"]),
    "signal": ("ptr", ["i32", "ptr"]),
    "dlopen": ("ptr", ["ptr", "i32"]),
    "dlsym": ("ptr", ["ptr", "ptr"]),
    "fgets": ("ptr", ["ptr", "i32", "ptr"]),
    "strtoll": ("i64", ["ptr", "ptr", "i32"]),
    "tcgetattr": ("i32", ["i32", "ptr"]),
    "tcsetattr": ("i32", ["i32", "i32", "ptr"]),
    "read": ("i64", ["i32", "ptr", "i64"]),
}

# Slice 13 native stdlib core: Kat builtin -> (IR return,
# [IR args], runtime helper). Semantics mirror the C
# runtime's kat_os_* exactly; envGet/pi/eConst/tau/split/
# join/args are special-cased in gen_native. gc*/allocLive
# landed in slice 19 (gen_call dispatch, llvm_gc.c).
# (Slice 14 added
# tcp/buf/fd/process/term, slice 15 gui/https, to this
# table -- every native builtin is in now.)
_NATIVE13 = {
    "argCount": ("i64", [], "kat_llvm_arg_count"),
    "arg": ("ptr", ["i64"], "kat_llvm_arg"),
    "envHas": ("i1", ["ptr"], "kat_llvm_env_has"),
    "envSet": ("i1", ["ptr", "ptr"], "kat_llvm_env_set"),
    "cwd": ("ptr", [], "kat_llvm_cwd"),
    "pid": ("i64", [], "kat_llvm_pid"),
    "osName": ("ptr", [], "kat_llvm_os_name"),
    "exec": ("i64", ["ptr"], "kat_llvm_exec"),
    "readFile": ("ptr", ["ptr"], "kat_llvm_read_file"),
    "writeFile": ("i1", ["ptr", "ptr"], "kat_llvm_write_file"),
    "appendFile": ("i1", ["ptr", "ptr"], "kat_llvm_append_file"),
    "fileExists": ("i1", ["ptr"], "kat_llvm_file_exists"),
    "deleteFile": ("i1", ["ptr"], "kat_llvm_delete_file"),
    "readLine": ("ptr", [], "kat_llvm_read_line"),
    "input": ("ptr", ["ptr"], "kat_llvm_input"),
    "nowMs": ("i64", [], "kat_llvm_now_ms"),
    "monotonicMs": ("i64", [], "kat_llvm_monotonic_ms"),
    "sleepMs": ("void", ["i64"], "kat_llvm_sleep_ms"),
    "sleep": ("void", ["i64"], "kat_llvm_sleep_ms"),
    "randomI64": ("i64", ["i64", "i64"], "kat_llvm_random_i64"),
    "contains": ("i1", ["ptr", "ptr"], "kat_llvm_contains"),
    "startsWith": ("i1", ["ptr", "ptr"], "kat_llvm_starts_with"),
    "endsWith": ("i1", ["ptr", "ptr"], "kat_llvm_ends_with"),
    "substring": ("ptr", ["ptr", "i64", "i64"],
                  "kat_llvm_substring"),
    "toUpper": ("ptr", ["ptr"], "kat_llvm_to_upper"),
    "toLower": ("ptr", ["ptr"], "kat_llvm_to_lower"),
    "trim": ("ptr", ["ptr"], "kat_llvm_trim"),
    "indexOf": ("i64", ["ptr", "ptr"], "kat_llvm_index_of"),
    "replace": ("ptr", ["ptr", "ptr", "ptr"],
                "kat_llvm_replace"),
    "repeat": ("ptr", ["ptr", "i64"], "kat_llvm_repeat"),
    "parseI64": ("i64", ["ptr"], "kat_llvm_parse_i64"),
    "parseF64": ("double", ["ptr"], "kat_llvm_parse_f64"),
    "padStart": ("ptr", ["ptr", "i64", "ptr"],
                 "kat_llvm_pad_start"),
    "padEnd": ("ptr", ["ptr", "i64", "ptr"], "kat_llvm_pad_end"),
    "dateStr": ("ptr", ["i64"], "kat_llvm_date_str"),
    "timeStr": ("ptr", ["i64"], "kat_llvm_time_str"),
    "chr": ("ptr", ["i64"], "kat_llvm_chr"),
    "byteAt": ("i64", ["ptr", "i64"], "kat_llvm_byte_at"),
    "charCount": ("i64", ["ptr"], "kat_llvm_char_count"),
    "codepointAt": ("i64", ["ptr", "i64"],
                    "kat_llvm_codepoint_at"),
    # Slice 14: tcp/buf/fd/process/term (same table shape).
    "tcpConnect": ("i64", ["ptr", "i64"], "kat_llvm_tcp_connect"),
    "tcpListen": ("i64", ["i64"], "kat_llvm_tcp_listen"),
    "tcpAccept": ("i64", ["i64"], "kat_llvm_tcp_accept"),
    "tcpPort": ("i64", ["i64"], "kat_llvm_tcp_port"),
    "tcpSend": ("i1", ["i64", "ptr"], "kat_llvm_tcp_send"),
    "tcpRecv": ("ptr", ["i64", "i64"], "kat_llvm_tcp_recv"),
    "tcpClose": ("void", ["i64"], "kat_llvm_tcp_close"),
    # Slice 40: UDP datagrams + fdClose (same shapes as C).
    "udpBind": ("i64", ["i64"], "kat_llvm_udp_bind"),
    "udpConnect": ("i64", ["ptr", "i64"], "kat_llvm_udp_connect"),
    "udpSendTo": ("i1", ["i64", "ptr", "i64", "ptr"],
                  "kat_llvm_udp_send_to"),
    "udpRecvFrom": ("ptr", ["i64", "i64"], "kat_llvm_udp_recv_from"),
    "udpFromHost": ("ptr", [], "kat_llvm_udp_from_host"),
    "udpFromPort": ("i64", [], "kat_llvm_udp_from_port"),
    "bufUdpSendTo": ("i1", ["i64", "i64", "i64", "ptr", "i64"],
                     "kat_llvm_buf_udp_send_to"),
    "bufUdpRecv": ("i64", ["i64", "i64"], "kat_llvm_buf_udp_recv"),
    "fdClose": ("void", ["i64"], "kat_llvm_fd_close"),
    "bufNew": ("i64", ["i64"], "kat_llvm_buf_new"),
    "bufFree": ("void", ["i64"], "kat_llvm_buf_free"),
    "bufCap": ("i64", ["i64"], "kat_llvm_buf_cap"),
    "bufGet": ("i64", ["i64", "i64"], "kat_llvm_buf_get"),
    "bufSet": ("void", ["i64", "i64", "i64"], "kat_llvm_buf_set"),
    "bufRecv": ("i64", ["i64", "i64"], "kat_llvm_buf_recv"),
    "bufSend": ("i1", ["i64", "i64", "i64"], "kat_llvm_buf_send"),
    "bufLoadFile": ("i64", ["ptr"], "kat_llvm_buf_load_file"),
    "bufSaveFile": ("i1", ["i64", "ptr", "i64"],
                    "kat_llvm_buf_save_file"),
    "bufZlibDecompress": ("i64", ["i64", "i64", "i64", "i64"],
                          "kat_llvm_buf_zlib_decompress"),
    "bufZlibCompress": ("i64", ["i64", "i64", "i64"],
                        "kat_llvm_buf_zlib_compress"),
    "fdPoll": ("i64", ["i64", "i64", "i64"], "kat_llvm_fd_poll"),
    "fdPoll2": ("i64", ["i64", "i64", "i64", "i64"],
                "kat_llvm_fd_poll2"),
    "bufSendPart": ("i64", ["i64", "i64", "i64", "i64"],
                    "kat_llvm_buf_send_part"),
    "fdNb": ("i1", ["i64", "i1"], "kat_llvm_fd_nb"),
    "fdNodelay": ("i1", ["i64"], "kat_llvm_fd_nodelay"),
    "fdShutdown": ("i1", ["i64", "i64"], "kat_llvm_fd_shutdown"),
    "fork": ("i64", [], "kat_llvm_fork"),
    "spawn": ("i64", ["ptr"], "kat_llvm_spawn_cmd"),
    "waitPid": ("i64", ["i64"], "kat_llvm_wait_pid"),
    "killPid": ("i1", ["i64", "i64"], "kat_llvm_kill_pid"),
    "reap": ("i64", [], "kat_llvm_reap"),
    "sigIgnore": ("void", ["i64"], "kat_llvm_sig_ignore"),
    "rssKb": ("i64", [], "kat_llvm_rss_kb"),
    "termRaw": ("i1", ["i1"], "kat_llvm_term_raw"),
    "termKey": ("i64", ["i64"], "kat_llvm_term_key"),
    "termCols": ("i64", [], "kat_llvm_term_cols"),
    "termRows": ("i64", [], "kat_llvm_term_rows"),
    # Slice 15: gui (X11 dlopen) + https (OpenSSL dlopen).
    "guiOpen": ("i1", ["i64", "i64", "ptr"], "kat_llvm_gui_open"),
    "guiClose": ("void", [], "kat_llvm_gui_close"),
    "guiClear": ("void", ["i64"], "kat_llvm_gui_clear"),
    "guiRect": ("void", ["i64", "i64", "i64", "i64", "i64"],
                "kat_llvm_gui_rect"),
    "guiText": ("void", ["i64", "i64", "ptr", "i64"],
                "kat_llvm_gui_text"),
    "guiFlush": ("void", [], "kat_llvm_gui_flush"),
    "guiEvent": ("i64", ["i64"], "kat_llvm_gui_event"),
    "guiMouseX": ("i64", [], "kat_llvm_gui_mouse_x"),
    "guiMouseY": ("i64", [], "kat_llvm_gui_mouse_y"),
    "guiWidth": ("i64", [], "kat_llvm_gui_width"),
    "guiHeight": ("i64", [], "kat_llvm_gui_height"),
    "httpsRequest": ("ptr", ["ptr", "ptr", "ptr", "ptr", "ptr"],
                     "kat_llvm_https_request"),
}



class _Fn:
    def __init__(self, gen, decl):
        self.gen = gen
        self.decl = decl
        self.ret_raw = decl.get("ret") or "void"
        self.ret = _base(self.ret_raw)
        self.lines = []
        self.allocas = []
        self.tmp = 0
        self.label = 0
        self.scopes = [{}]      # name -> (alloca, kat type)
        self.loops = []         # (break, continue, loop label)
        # Parallel to gen_block nesting: each entry is
        # [is_loop, loop_label, [(stmt, scopes snapshot)]].
        self.defer_scopes = []
        # Slice 20 drop glue: each defer scope carries its
        # drop entries as a 4th element [is_loop, label,
        # defers, drops]; drop_base holds params, dropped
        # on every fn exit. Entry: (name, type, slot, live).
        self.drop_base = []
        # Slice 25: closure-env capture entries (name, type,
        # env field slot, env live slot). Never dropped at
        # body exit -- the env destructor owns them; the
        # entry exists so a move out of the capture clears
        # the env live flag where it is evaluated.
        self.env_drops = []
        # Slice 22: borrowed fresh temporaries (println(make()),
        # strOf(i) inside a concat, a &T argument nobody binds)
        # spill to slots with live flags, dropped at statement
        # end or on any abrupt exit -- C's live_temps. The live
        # flag starts false in the entry block: a temp tracked
        # inside one if/match/&& arm must not read garbage on
        # the path that never created it.
        self.live_temps = []
        self.entry_inits = []
        # live_temps length at each enclosing loop body:
        # break/continue drop only temps created inside the
        # loop, never the iterable/condition temp that must
        # survive a continue (the loop statement's wrapper
        # drops that one when the loop ends).
        self.loop_temp_marks = []
        self.draining = set()   # defer-scope ids being emitted
        self.terminated = False

    def emit(self, s):
        # Allocas hoist to the entry block (render): an
        # alloca executed inside a loop body grows the stack
        # every iteration until it segfaults -- raytrace at
        # 480x360 aa=2 did exactly that (slice 13). Every
        # alloca here is fixed-size; the slot is simply
        # reused across iterations, stores reinitialize it.
        if " = alloca " in s:
            self.allocas.append("  " + s)
        else:
            self.lines.append("  " + s)

    def render(self):
        out = []
        for line in self.lines:
            out.append(line)
            if line == "entry:":
                out += self.allocas
                out += self.entry_inits
        return "\n".join(out)

    def fresh(self):
        self.tmp += 1
        return f"%t{self.tmp}"

    def fresh_label(self, hint):
        self.label += 1
        return f"{hint}.{self.label}"

    def block(self, label):
        self.lines.append(f"{label}:")
        self.terminated = False

    def branch(self, label):
        if not self.terminated:
            self.emit(f"br label %{label}")
            self.terminated = True

    def lookup(self, name):
        for scope in reversed(self.scopes):
            if name in scope:
                return scope[name]
        return None


class LlvmGen:
    def __init__(self, decls, strict, filename="<input>",
                 triple="x86_64-pc-linux-gnu", sources=None):
        self.strict = strict
        self.triple = triple
        # Slice 10: monomorphize generics exactly like the C
        # backend (clone per concrete type-argument set,
        # checker annotations substituted), so the rest of
        # codegen only ever sees concrete fns/structs.
        self.generic_structs = {
            d["name"]: d for d in decls
            if d.get("k") == "struct" and d.get("type_params")}
        generic_fns = {
            d["name"]: d for d in decls
            if d.get("k") == "fn" and d.get("type_params")}
        self.generic_fn_names = set(generic_fns)
        self.decls = self._monomorphize(decls, generic_fns)
        self.filename = filename
        # Slice 64: source map (path/offset/lines per file, as
        # load_program built it) so located panics name the
        # imported file a node came from, like C's loc_args.
        self.sources = sources or []
        self.strings = {}       # text -> @.str.N
        self.fns = {}           # name -> decl
        self.structs = {}       # name -> decl (non-generic only)
        self.used_structs = []  # names, first-use order
        self.used_maps = {}     # Map<K, V> -> entry/helper names
        self.enums = {}         # name -> [(variant, payload|None)]
        self.used_enums = []    # payload-enum names, first use
        self.declared_externs = {}  # C symbol -> IR signature
        self.drop_types = set()  # slice 20: glue to emit
        self.retain_types = set()  # slice 25: retain glue
        self.closures = []      # closure literal nodes, lifted
        self.fn_values = set()  # named fns used as values
        self.qcmp_types = set()  # slice 32: Ord qsort wrappers
        seen_nodes = set()

        def scan(node):
            if isinstance(node, dict):
                if id(node) in seen_nodes:
                    return
                seen_nodes.add(id(node))
                if node.get("k") == "closure":
                    node["_llvm_id"] = len(self.closures)
                    self.closures.append(node)
                if node.get("fn_value"):
                    self.fn_values.add(node["fn_value"])
                for v in node.values():
                    scan(v)
            elif isinstance(node, (list, tuple)):
                for v in node:
                    scan(v)

        scan(self.decls)
        for d in self.decls:
            if d.get("k") == "fn":
                self.fns[d["name"]] = d
            elif d.get("k") == "struct" and \
                    not d.get("type_params"):
                self.structs[d["name"]] = d
            elif d.get("k") == "enum":
                self.enums[d["name"]] = list(d.get("variants", []))
        self._register_generic_structs()

    # -- generics (slice 10) -------------------------------------
    def _monomorphize(self, decls, generic_fns):
        """Concrete decls only: abstract generic fns dropped,
        one substituted clone per reachable instantiation
        (transitively -- a clone may instantiate more)."""
        out = [d for d in decls
               if not (d.get("k") == "fn"
                       and d.get("type_params"))]
        if not generic_fns:
            return out
        queue, seen = [], set()

        def scan(node):
            if isinstance(node, dict):
                if node.get("generic_fn") and \
                        node.get("type_args"):
                    key = (node["generic_fn"],
                           tuple(node["type_args"]))
                    if key not in seen:
                        seen.add(key)
                        queue.append(key)
                for v in node.values():
                    scan(v)
            elif isinstance(node, (list, tuple)):
                for v in node:
                    scan(v)

        # Slice 91: a shown aggregate may hide a generic
        # Display impl (Vec<Wrap<i64>>, Map value) or order
        # by a generic key's Ord cmp; monomorphize both like
        # C. Struct fields / enum payloads expand transitively.
        nested_of = {}
        for d in decls:
            if d.get("k") == "struct":
                nested_of[d["name"]] = [
                    ft for _f, ft in d.get("fields", [])]
            elif d.get("k") == "enum":
                nested_of[d["name"]] = [
                    pt for _v, pt in d.get("variants", [])
                    if pt]

        def scan_show(t):
            seen_t, stack = set(), [t]
            while stack:
                cur = _base(stack.pop() or "")
                if cur in seen_t:
                    continue
                seen_t.add(cur)
                gp = _generic_parts(cur)
                if gp:
                    base = gp[0].split(".")[-1]
                    for meth in ("display", "cmp"):
                        mname = f"{base}__{meth}"
                        if mname in generic_fns and len(
                                gp[1]) == len(generic_fns[
                                    mname]["type_params"]):
                            key = (mname, tuple(gp[1]))
                            if key not in seen:
                                seen.add(key)
                                queue.append(key)
                    stack.extend(gp[1])
                    stack.extend(nested_of.get(base, []))
                else:
                    stack.extend(
                        nested_of.get(cur.split(".")[-1], []))

        def scan_trait(node):
            if isinstance(node, dict):
                if node.get("show_type"):
                    scan_show(node["show_type"])
                if node.get("display_type"):
                    # Slice 31: println/strOf/interp Display.
                    gp = _generic_parts(
                        _base(node["display_type"]))
                    if gp:
                        base = gp[0].split(".")[-1]
                        mname = f"{base}__display"
                        if mname in generic_fns:
                            key = (mname, tuple(gp[1]))
                            if key not in seen:
                                seen.add(key)
                                queue.append(key)
                for key in ("eq_type", "cmp_type", "recv_type",
                            "elem_type", "key_type", "type",
                            "clone_method",
                            "default_type"):
                    tv = node.get(key)
                    if isinstance(tv, str) and "<" in tv:
                        # Slice 32: ==/ordering/Vec methods on a
                        # generic struct call its Eq/Ord mono.
                        stack = [tv]
                        while stack:
                            gp = _generic_parts(_base(stack.pop()))
                            if not gp:
                                continue
                            base = gp[0].split(".")[-1]
                            for meth in ("eq", "cmp", "hash",
                                         "clone", "default"):
                                mname = f"{base}__{meth}"
                                if mname in generic_fns and len(
                                        gp[1]) == len(generic_fns[
                                            mname]["type_params"]):
                                    key2 = (mname, tuple(gp[1]))
                                    if key2 not in seen:
                                        seen.add(key2)
                                        queue.append(key2)
                            stack.extend(gp[1])
                if node.get("iterator_next") and \
                        node["iterator_next"][1]:
                    key = (node["iterator_next"][0],
                           tuple(node["iterator_next"][1]))
                    if key[0] in generic_fns and key not in seen:
                        seen.add(key)
                        queue.append(key)
                if node.get("from_call") and node["from_call"][1]:
                    # Slice 39: ? through a generic From impl.
                    key = (node["from_call"][0],
                           tuple(node["from_call"][1]))
                    if key[0] in generic_fns and key not in seen:
                        seen.add(key)
                        queue.append(key)
                if node.get("trait_method"):
                    recv_t = _base(node.get("recv_type") or "")
                    gp = _generic_parts(recv_t)
                    if gp:
                        base = gp[0].split(".")[-1]
                        mname = f"{base}__{node['trait_method'][1]}"
                        if mname in generic_fns:
                            key = (mname, tuple(gp[1]))
                            if key not in seen:
                                seen.add(key)
                                queue.append(key)
                for v in node.values():
                    scan_trait(v)
            elif isinstance(node, (list, tuple)):
                for v in node:
                    scan_trait(v)

        for d in out:
            scan(d.get("body"))
            scan_trait(d.get("body"))
        while queue:
            name, type_args = queue.pop(0)
            decl = generic_fns.get(name)
            if decl is None:
                continue  # checker guarantees it exists
            mapping = dict(zip(decl["type_params"], type_args))
            clone = copy.deepcopy(decl)
            clone["name"] = _mono_name(name, type_args)
            clone["type_params"] = []
            clone["params"] = [
                (p, _subst_type(t, mapping))
                for p, t in decl.get("params", [])]
            clone["ret"] = _subst_type(decl.get("ret") or "void",
                                       mapping)

            def subst(node):
                if isinstance(node, dict):
                    for key in ("type", "arg_type", "eq_type",
                                "elem_type", "key_type", "iter_type",
                                "scrut_type", "bind_type",
                                "recv_type", "indexOf",
                                "closure_type", "ret_type",
                                "closure_call", "auto_borrow",
                                "mutex_lock", "mutex_new",
                                "chan_type", "wrap_ok",
                                "fail_ret", "inner_type",
                                "from_src", "from_dst",
                                "display_type", "default_type",
                                "show_type", "clone_method"):
                        if isinstance(node.get(key), str):
                            node[key] = _subst_type(
                                node[key], mapping)
                    if node.get("method"):
                        kind, ct, meth = node["method"]
                        node["method"] = (
                            kind, _subst_type(ct, mapping), meth)
                    if node.get("option_method"):
                        fam, rt, meth = node["option_method"]
                        node["option_method"] = (
                            fam, _subst_type(rt, mapping), meth)
                    if isinstance(node.get("variant"), tuple):
                        # Pattern variant is a plain name
                        # (slice 58), not the constructor tuple.
                        vt, vn = node["variant"]
                        node["variant"] = (
                            _subst_type(vt, mapping), vn)
                    if node.get("k") == "closure":
                        node.pop("_llvm_id", None)
                        node["param_types"] = [
                            _subst_type(a, mapping) for a in
                            node.get("param_types") or []]
                        for cap in node.get("captures") or []:
                            cap["type"] = _subst_type(
                                cap["type"], mapping)
                    if node.get("type_args"):
                        node["type_args"] = [
                            _subst_type(a, mapping)
                            for a in node["type_args"]]
                    if node.get("iterator_next"):
                        iname, itargs = node["iterator_next"]
                        node["iterator_next"] = (
                            iname,
                            [_subst_type(a, mapping)
                             for a in itargs])
                    if node.get("from_call"):
                        fname, fargs = node["from_call"]
                        node["from_call"] = (
                            fname,
                            [_subst_type(a, mapping)
                             for a in fargs])
                    if node.get("k") == "structlit":
                        node["name"] = _subst_type(
                            node["name"], mapping)
                    for v in node.values():
                        subst(v)
                elif isinstance(node, (list, tuple)):
                    for v in node:
                        subst(v)

            subst(clone.get("body"))
            out.append(clone)
            scan(clone.get("body"))
            scan_trait(clone.get("body"))
        return out

    def _register_generic_structs(self):
        """Register every reachable generic-struct instantiation
        (Pair<i64,str>) as a concrete struct decl with
        substituted fields, so all `t in self.structs` paths
        (literals, fields, eq, printing) work unchanged."""
        if not self.generic_structs:
            return
        type_keys = ("type", "arg_type", "eq_type", "elem_type",
                     "key_type",
                     "iter_type", "scrut_type", "bind_type",
                     "recv_type", "indexOf", "closure_type",
                     "ret_type", "closure_call", "auto_borrow",
                     "mutex_lock", "mutex_new", "chan_type",
                     "wrap_ok", "fail_ret", "inner_type",
                     "from_src", "from_dst",
                     "display_type", "cmp_type")
        pending = []

        def collect(t):
            if not isinstance(t, str) or not t:
                return
            t = _base(t)
            if t.startswith("own "):
                t = t[4:].strip()
            ap = _array_parts(t)
            if ap is not None:
                collect(ap[0])
                return
            fp = _fn_type_parts(t)
            if fp is not None:
                for a in fp[0]:
                    collect(a)
                collect(fp[1])
                return
            gp = _generic_parts(t)
            if gp is not None:
                base = gp[0].split(".")[-1]
                if base in self.generic_structs and \
                        t not in self.structs:
                    decl = self.generic_structs[base]
                    mapping = dict(zip(decl["type_params"],
                                       gp[1]))
                    fields = [(f, _subst_type(ft, mapping))
                              for f, ft in
                              decl.get("fields", [])]
                    self.structs[t] = {
                        "k": "struct", "name": t,
                        "fields": fields,
                        "line": decl.get("line")}
                    pending.extend(ft for _f, ft in fields)
                for a in gp[1]:
                    collect(a)

        def scan(node):
            if isinstance(node, dict):
                for key in type_keys:
                    collect(node.get(key))
                if node.get("k") == "structlit":
                    collect(node.get("name"))
                if node.get("method"):
                    collect(node["method"][1])
                for a in node.get("type_args") or []:
                    collect(a)
                for v in node.values():
                    scan(v)
            elif isinstance(node, (list, tuple)):
                for v in node:
                    scan(v)

        for d in self.decls:
            for _p, t in d.get("params", []) or []:
                collect(t)
            collect(d.get("ret"))
            if d.get("k") == "struct" and \
                    not d.get("type_params"):
                for _f, t in d.get("fields", []):
                    collect(t)
            if d.get("k") == "enum":
                for _v, t in d.get("variants", []):
                    collect(t)
            scan(d.get("body"))
        while pending:
            collect(pending.pop())

    # -- entry ---------------------------------------------------
    def _with_recursive_clone(self, d, chunk):
        """Perf (2026-12-24): one-level recursive inlining.

        LLVM's inliner will not inline a function into itself
        (inlinehint/alwaysinline/a raised inline-threshold all
        leave fib at ~42 ms where gcc's recursive inlining
        gets ~21), so a small self-recursive fn gets an
        internal alwaysinline clone: the original's self-calls
        go to the clone, the clone's self-calls go back to the
        original, and the inliner splices exactly one level
        into every frame. That halves call count on branching
        recursion and lets LLVM CSE duplicate subcalls it can
        prove pure (fib(n-3) twice). Inlining preserves
        semantics for impure bodies too -- drops, defers and
        panics in the clone execute once per recursive call,
        exactly as the call did; fn-value references keep
        naming the original. Gated to small bodies so a large
        recursive fn does not pay double code size, and main
        is excluded (its frame anchors the GC stack scan).
        Mutual recursion is untouched."""
        name = d.get("name") or ""
        if (not name or name == "main" or d.get("extern")
                or not chunk.startswith("define ")):
            return [chunk]
        sym = f"@kat_fn_{name}("
        # The define line itself contains sym once.
        self_calls = chunk.count(sym) - 1
        if not 1 <= self_calls <= 8:
            return [chunk]
        if chunk.count("\n") > 160 or \
                chunk.count("alloca") > 64:
            return [chunk]
        head, _, rest = chunk.partition("\n")
        if not head.endswith(") {"):
            return [chunk]
        clone_head = ("define internal " +
                      head[len("define "):].replace(
                          sym, f"@kat_fn_{name}.inl(", 1)
                      [:-2] + " alwaysinline {")
        original = head + "\n" + rest.replace(
            sym, f"@kat_fn_{name}.inl(")
        return [original, clone_head + "\n" + rest]

    def generate(self):
        body = []
        for d in self.decls:
            k = d.get("k")
            if k == "fn":
                body.extend(self._with_recursive_clone(
                    d, self.gen_fn(d)))
            elif k == "test":
                continue  # only built in test mode, like C99
            elif k in ("struct", "enum", "trait"):
                continue  # type defs emitted for used types
            else:
                raise LlvmUnsupported(
                    f"{k} declarations are not in the LLVM "
                    f"backend yet (slices 1-68: functions + "
                    f"structs + Vec + [T; N] + Option/Result + "
                    f"Map + enums/match + closures)",
                    d.get("line"))
        if "main" not in self.fns:
            raise LlvmUnsupported("no fn main to build an entry "
                                  "point from")
        # Lifted closures + fn-value wrappers: generated after
        # the plain fns so every type they use registers before
        # assembly (env types, map entries, named types).
        closure_body = [self.gen_closure(node)
                        for node in self.closures]
        closure_body += [d for node in self.closures
                         if (d := self.gen_env_drop(node))]
        closure_body += [self.gen_par_entry(node)
                         for node in self.closures
                         if node.get("parallel")]
        closure_body += [self.gen_fn_value(name)
                         for name in sorted(self.fn_values)]
        # Map entry types/helpers are per-instantiation; expand
        # nested Map/struct values to a fixpoint so every entry
        # type is known before assembly.
        seen_maps = 0
        while seen_maps != len(self.used_maps):
            seen_maps = len(self.used_maps)
            for t in list(self.used_maps):
                for part in _map_parts(t):
                    self.ir_type(part)
        out = [f'; Kat LLVM backend (slices 1-68) -- '
               f'{self.filename}',
               f'; mode: {"strict" if self.strict else "nonstrict"}',
               f'target triple = "{self.triple}"', ""]
        out.append("%kat.vec = type { ptr, i64, i64 }")
        out.append("%kat.map = type { ptr, i64, i64, i64 }")
        out += self._named_type_defs()
        out += self._map_entry_defs()
        out += self._closure_env_defs()
        out += self._string_consts()
        # Perf (2026-12-24): #strict-specialized alloc
        # entry. Generated chunks call
        # @kat_gc_malloc_strict so LTO inlines the
        # allocator with the mode constant (#strict
        # callers carry no nursery/collect code; a _gc
        # twin measured ~10% slower, so #nonstrict keeps
        # the generic entry). Only generated text is
        # renamed -- _string_consts above (user literals)
        # and the filename header are untouched, and user
        # fns are @kat_fn_* so no name can collide.
        alloc_sym = ("@kat_gc_malloc_strict(" if self.strict
                     else "@kat_gc_malloc(")
        # Perf (2026-12-24): same specialization for the
        # release side. #strict drop/retain/free/set_drop
        # rename to always_inline _strict entries (mode
        # constant, no kat_gc_strict load per scope exit;
        # set_drop skips the nursery probe). #nonstrict
        # drop/retain/free are pure no-ops in llvm_gc.c
        # (collector owns everything; user glue was already
        # gated off by drop_enabled), so their call lines
        # in runtime helpers are deleted outright -- set_drop
        # stays, the collector still runs destructors, and
        # kat_gc_free_buf (manual handles) is untouched.
        _noop_call = re.compile(
            r"^\s*call void @(?:kat_llvm_drop_ptr|"
            r"kat_llvm_retain_ptr|kat_gc_free)"
            r"\(ptr [^)]*\)\s*$", re.M)

        def mode_alloc(chunk):
            chunk = chunk.replace("@kat_gc_malloc(", alloc_sym)
            if self.strict:
                for sym in ("kat_llvm_drop_ptr",
                            "kat_llvm_retain_ptr",
                            "kat_llvm_set_drop",
                            "kat_gc_free"):
                    chunk = chunk.replace(
                        f"@{sym}(", f"@{sym}_strict(")
            else:
                chunk = _noop_call.sub("", chunk)
            return chunk
        out += [mode_alloc(_RUNTIME), ""]
        out += [mode_alloc(c) for c in self._map_helpers()]
        out += [mode_alloc(c) for c in closure_body]
        out += [mode_alloc(c) for c in body]
        for t in sorted(self.qcmp_types):
            name = self.trait_fn_name(t, "Ord", "cmp")
            out.append(
                f"define i32 @kat_llvm_qcmp_{_mangle_type(t)}"
                f"(ptr %a, ptr %b) {{\n"
                f"  %r = call i64 @kat_fn_{name}(ptr %a, ptr %b)\n"
                f"  %gt = icmp sgt i64 %r, 0\n"
                f"  %lt = icmp slt i64 %r, 0\n"
                f"  %gi = zext i1 %gt to i32\n"
                f"  %li = zext i1 %lt to i32\n"
                f"  %d = sub i32 %gi, %li\n"
                f"  ret i32 %d\n}}")
        out += [mode_alloc(c) for c in self._drop_glue()]
        out += [mode_alloc(c) for c in self._retain_glue()]
        out.append(mode_alloc(self._main_wrapper()))
        return "\n".join(out) + "\n"

    def _string_consts(self):
        lines = []
        for text, name in self.strings.items():
            raw = text.encode("utf-8")
            esc = "".join(chr(b) if 32 <= b < 127 and chr(b)
                          not in '"\\' else "\\%02X" % b
                          for b in raw)
            lines.append(f'{name} = private unnamed_addr constant '
                         f'[{len(raw) + 1} x i8] c"{esc}\\00"')
        if lines:
            lines.append("")
        return lines

    def str_const(self, text):
        if text not in self.strings:
            self.strings[text] = f"@.str.{len(self.strings)}"
        return self.strings[text]

    def loc(self, node):
        """(file, line) of node in its own Kat source file."""
        line = (node or {}).get("line") or 0
        for src in self.sources:
            if src["offset"] < line <= \
                    src["offset"] + src["lines"]:
                return src["path"], line - src["offset"]
        return self.filename, line

    def loc_args(self, node):
        path, line = self.loc(node)
        return f"ptr {self.str_const(path)}, i64 {line}"

    def const_str(self, e):
        """Slice 62: Python str if e is a compile-time string
        constant, else None -- mirrors katc.py const_str, so a
        literal concat/interp folds to one string constant here
        too instead of allocating (allocLive matched C only for
        runtime strings before; "boom" + "" counted 1 here, 0
        on C99)."""
        if e["k"] == "str":
            return e["val"]
        if e["k"] == "interp" and all(
                kind == "text" for kind, _ in e["parts"]):
            return "".join(part for _, part in e["parts"])
        if e["k"] == "bin" and e["op"] == "+":
            l, r = self.const_str(e["l"]), self.const_str(e["r"])
            if l is not None and r is not None:
                return l + r
        return None

    def _str_of_i64_arg(self, fn, e):
        """Perf loop 2026-12-23: the i64 argument node if e is
        strOf(<i64>), else None -- lets concat fuse into
        kat_llvm_concat_i64 / kat_llvm_i64_concat (one alloc,
        no snprintf intermediate), like C's kat_cat_lit_i64.
        Same builtin-name assumption gen_call already makes."""
        if not e or e.get("k") != "call":
            return None
        callee = e.get("fn") or {}
        if callee.get("name") != "strOf":
            return None
        args = e.get("args") or []
        if len(args) != 1 or args[0].get("display_type"):
            return None
        if self.expr_type(fn, args[0]) != "i64":
            return None
        return args[0]

    def _struct_ir_name(self, name):
        if "<" in name:  # generic instantiation Pair<i64,str>
            return f"%kat.{_mangle_type(name)}"
        clean = "".join(c if c.isalnum() or c == "_" else "_"
                        for c in name)
        return f"%kat.{clean}"

    def _enum_has_payload(self, name):
        return any(pt is not None
                   for _, pt in self.enums.get(name, []))

    def _enum_ir_name(self, name):
        clean = "".join(c if c.isalnum() or c == "_" else "_"
                        for c in name)
        return f"%kat.enum.{clean}"

    def _enum_slot(self, name, variant):
        """IR struct index of a payload variant's slot
        ({i64 tag, one slot per payload variant}), else None."""
        idx = 1
        for vname, pt in self.enums[name]:
            if pt is None:
                continue
            if vname == variant:
                return idx
            idx += 1
        return None

    def _named_type_defs(self):
        # Only named types actually referenced, dependencies
        # first (a nested struct/enum type must be defined
        # before use; struct fields and enum payloads can
        # reference each other).
        ordered, seen = [], set()

        def visit(kind, name):
            if (kind, name) in seen:
                return
            seen.add((kind, name))
            if kind == "struct":
                decl = self.structs[name]
                members = [(f, t) for f, t in
                           decl.get("fields", [])]
                what = f"struct {name} field"
            else:
                decl = {"line": None}
                members = [(v, t) for v, t in self.enums[name]
                           if t is not None]
                what = f"enum {name} variant"
            for mname, mtype in members:
                fb = _base(mtype)
                if fb in self.structs:
                    visit("struct", fb)
                elif fb in self.enums:
                    if self._enum_has_payload(fb):
                        visit("enum", fb)
                elif _vec_elem(fb) is not None or \
                        _array_parts(fb) is not None or \
                        _option_elem(fb) is not None or \
                        _result_parts(fb) is not None or \
                        _map_parts(fb) is not None or \
                        _fn_type_parts(fb) is not None or \
                        _is_handle(fb):
                    self.ir_type(fb, decl)  # validate element
                elif fb not in _IR or fb == "void":
                    raise LlvmUnsupported(
                        f"{what} {mname}: {mtype} "
                        f"is not in the LLVM backend yet "
                        f"(slices 2-12: i64/f64/bool/str/struct/"
                        f"Vec/[T; N]/Option/Result/Map/enum/fn/"
                        f"Chan/Mutex/RwLock/Atomic)",
                        decl.get("line"))
            ordered.append((kind, name))

        for name in self.used_structs:
            visit("struct", name)
        for name in self.used_enums:
            visit("enum", name)
        lines = []
        for kind, name in ordered:
            if kind == "struct":
                fields = ", ".join(
                    self.field_ir_type(ft)
                    for _, ft in self.structs[name].get(
                        "fields", []))
                lines.append(f"{self._struct_ir_name(name)} = "
                             f"type {{ {fields} }}")
            else:
                slots = ", ".join(
                    self.ir_type(pt)
                    for _, pt in self.enums[name]
                    if pt is not None)
                lines.append(f"{self._enum_ir_name(name)} = "
                             f"type {{ i64, {slots} }}")
        if lines:
            lines.append("")
        return lines

    def field_ir_type(self, ftype, node=None):
        """Slot IR type (struct field / array element): a &T
        slot holds a real pointer."""
        if _is_ref_scalar(ftype):
            self.ir_type(_base(ftype), node)  # validate target
            return "ptr"
        return self.ir_type(ftype, node)

    def field_index(self, struct_name, field, node=None):
        decl = self.structs.get(struct_name)
        if decl is None:
            raise LlvmUnsupported(
                f"type {struct_name} is not in the LLVM backend "
                f"yet (slices 2-12: plain structs + Vec + "
                f"Option/Result + Map + enums + closures)",
                (node or {}).get("line"))
        for i, (fname, ftype) in enumerate(
                decl.get("fields", [])):
            if fname == field:
                return i, ftype
        raise LlvmUnsupported(
            f"struct {struct_name} has no field {field} in "
            f"the LLVM backend", (node or {}).get("line"))

    def default_val(self, t):
        t = _base(t)
        return _DEFAULT.get(t, "zeroinitializer")

    def _main_wrapper(self):
        ret = _base(self.fns["main"].get("ret") or "void")
        head = ("define i32 @main(i32 %argc, ptr %argv) {\n"
                "entry:\n"
                "  %kat.gc.top = call ptr "
                "@llvm.frameaddress.p0(i32 0)\n"
                "  call void @kat_gc_init(ptr %kat.gc.top, "
                f"i64 {1 if self.strict else 0})\n"
                "  %kat.argc64 = sext i32 %argc to i64\n"
                "  store i64 %kat.argc64, "
                "ptr @kat_llvm_argc\n"
                "  store ptr %argv, ptr @kat_llvm_argv\n")
        if ret == "void":
            return (head + "  call void @kat_fn_main()\n"
                    "  ret i32 0\n}")
        if ret == "i64":
            return (head + "  %r = call i64 @kat_fn_main()\n"
                    "  %c = trunc i64 %r to i32\n"
                    "  ret i32 %c\n}")
        rp = _result_parts(ret)
        if rp is not None:
            # Slice 17: fallible main, exactly like C's
            # KAT_MAIN wrapper: Err prints `error: <msg>`
            # (str/Error/AnyError) or `error` to stderr and
            # exits 1; Ok exits with (int)Ok. Only i64/bool/
            # f64 Ok have a defined conversion; slice 49
            # rejects other Ok types E_MAIN in the checker
            # (C99 truncated/ICE'd, LLVM pointed before), so
            # the raise below is unreachable defense.
            ok_t, err_t = rp
            if ok_t not in ("i64", "bool", "f64"):
                raise LlvmUnsupported(
                    f"fn main returning Result<{ok_t}, "
                    f"{err_t}> is not in the LLVM backend "
                    f"yet (slice 17: Ok must be i64/bool/f64 "
                    f"for the exit code; use the C99 backend)")
            irt = self.ir_type(ret)
            # Slice 50: f64 Ok converts like toI64 (NaN -> 0,
            # clamp INT64_MIN/MAX, truncate toward zero), then
            # truncates to the i32 exit code, matching C99's
            # (int)kat_to_i64(...). A bare fptosi to i32 is
            # poison for NaN/1e30 and diverged from C99.
            conv = {"i64": "  %c = trunc i64 %ok to i32\n",
                    "bool": "  %c = zext i1 %ok to i32\n",
                    "f64": (
                        "  %c.isnan = fcmp uno double %ok, %ok\n"
                        "  %c.safe = select i1 %c.isnan, "
                        "double 0.0, double %ok\n"
                        "  %c.hi = fcmp oge double %c.safe, "
                        "9.223372036854776e18\n"
                        "  %c.lo = fcmp ole double %c.safe, "
                        "-9.223372036854776e18\n"
                        "  %c.cl1 = select i1 %c.hi, "
                        "double 9.223372036854775e18, "
                        "double %c.safe\n"
                        "  %c.cl2 = select i1 %c.lo, "
                        "double -9.223372036854776e18, "
                        "double %c.cl1\n"
                        "  %c.conv = fptosi double %c.cl2 "
                        "to i64\n"
                        "  %c.sat = select i1 %c.hi, "
                        "i64 9223372036854775807, i64 %c.conv\n"
                        "  %c = trunc i64 %c.sat to i32\n"),
                    }[ok_t]
            err_decl = self.fns.get(
                f"{err_t.split('.')[-1]}__message")
            err_tail = "  ret i32 1\n"
            if err_t in ("str", "Error", "AnyError"):
                show = ("  %errstream = load ptr, ptr @stderr\n"
                        "  call i32 (ptr, ptr, ...) @fprintf"
                        "(ptr %errstream, "
                        "ptr @.kat.fmt.error, ptr %err)\n")
            elif err_decl is not None and \
                    err_decl.get("trait_impl") == "Error":
                # Slice 31: message() reports the error.
                show = (
                    f"  %errslot = alloca "
                    f"{self.ir_type(err_t)}\n"
                    f"  store {self.ir_type(err_t)} %err, "
                    f"ptr %errslot\n"
                    f"  %errmsg = call ptr @kat_fn_"
                    f"{err_t.split('.')[-1]}__message"
                    f"(ptr %errslot)\n"
                    "  %errstream = load ptr, ptr @stderr\n"
                    "  call i32 (ptr, ptr, ...) @fprintf"
                    "(ptr %errstream, "
                    "ptr @.kat.fmt.error, ptr %errmsg)\n"
                    # Slice 35: source() cause chain, exactly
                    # like C (default source is None).
                    f"  %errsrc = call {{ i1, ptr }} @kat_fn_"
                    f"{err_t.split('.')[-1]}__source"
                    f"(ptr %errslot)\n"
                    "  %srctag = extractvalue { i1, ptr } "
                    "%errsrc, 0\n"
                    "  %srcmsg = extractvalue { i1, ptr } "
                    "%errsrc, 1\n"
                    "  br i1 %srctag, label %main.caused, "
                    "label %main.errdone\n"
                    "main.caused:\n"
                    "  call i32 (ptr, ptr, ...) @fprintf"
                    "(ptr %errstream, "
                    "ptr @.kat.fmt.caused, ptr %srcmsg)\n"
                    "  br label %main.errdone\n")
                err_tail = "main.errdone:\n  ret i32 1\n"
            else:
                show = ("  %errstream = load ptr, ptr @stderr\n"
                        "  call i32 @fputs(ptr @.kat.str.error, "
                        "ptr %errstream)\n")
            return (head
                    + f"  %r = call {irt} @kat_fn_main()\n"
                    + f"  %tag = extractvalue {irt} %r, 0\n"
                    + f"  %ok = extractvalue {irt} %r, 1\n"
                    + f"  %err = extractvalue {irt} %r, 2\n"
                    + "  br i1 %tag, label %main.ok, "
                      "label %main.err\n"
                    + "main.err:\n" + show
                    + err_tail
                    + "main.ok:\n" + conv
                    + "  ret i32 %c\n}")
        raise LlvmUnsupported(f"fn main returning {ret} is not "
                              f"in the LLVM backend yet")

    # -- types ---------------------------------------------------
    def ir_type(self, t, node=None):
        t = _base(t)
        fp = _fn_type_parts(t)
        if fp is not None:
            # Closure value {fn, env}, like C's KatClosure_*.
            # Validate params/ret so unsupported payloads are
            # pointed here, not invalid IR later.
            for pt in fp[0]:
                if pt == "void":
                    raise LlvmUnsupported(
                        f"{t} is not in the LLVM backend",
                        (node or {}).get("line"))
                self.ir_type(_base(pt), node)
            if fp[1] != "void":
                self.ir_type(_base(fp[1]), node)
            return "{ ptr, ptr }"
        ap = _array_parts(t)
        if ap is not None:
            return f"[{ap[1]} x {self.field_ir_type(ap[0], node)}]"
        elem = _vec_elem(t)
        if elem is not None:
            self.ir_type(elem, node)  # validate element type
            return "%kat.vec"
        oe = _option_elem(t)
        if oe is not None:
            if oe == "void":
                raise LlvmUnsupported(
                    "Option<void> is not in the LLVM backend",
                    (node or {}).get("line"))
            return f"{{ i1, {self.ir_type(oe, node)} }}"
        rp = _result_parts(t)
        if rp is not None:
            if "void" in rp:
                raise LlvmUnsupported(
                    f"{t} is not in the LLVM backend",
                    (node or {}).get("line"))
            return (f"{{ i1, {self.ir_type(rp[0], node)}, "
                    f"{self.ir_type(rp[1], node)} }}")
        mp = _map_parts(t)
        if mp is not None:
            if mp[0] not in ("i64", "str", "bool") and not (
                    self.trait_fn_name(mp[0], "Hash", "hash")
                    and self.trait_fn_name(mp[0], "Eq", "eq")):
                raise LlvmUnsupported(
                    f"Map key type {mp[0]} is not in the LLVM "
                    f"backend (slice 33: i64/str/bool or impl "
                    f"Hash + impl Eq keys)",
                    (node or {}).get("line"))
            if mp[1] == "void":
                raise LlvmUnsupported(
                    f"{t} is not in the LLVM backend",
                    (node or {}).get("line"))
            self.map_info(t, node)  # register + validate V
            return "%kat.map"
        ce = _chan_elem(t)
        if ce is not None:
            if ce == "void":
                raise LlvmUnsupported(
                    f"{t} is not in the LLVM backend",
                    (node or {}).get("line"))
            self.ir_type(ce, node)  # validate payload
            return "ptr"  # handle = impl pointer, like C
        lp = _lock_parts(t)
        if lp is not None:
            if lp[1] == "void":
                raise LlvmUnsupported(
                    f"{t} is not in the LLVM backend",
                    (node or {}).get("line"))
            self.ir_type(lp[1], node)  # validate payload
            return "ptr"  # handle = impl pointer, like C
        if t in ("AtomicI64", "AtomicBool"):
            return "ptr"  # handle = i64 cell pointer, like C
        if t in self.enums:
            if not self._enum_has_payload(t):
                return "i64"  # unit enum: bare tag, like C
            if t not in self.used_enums:
                self.used_enums.append(t)
                for _, pt in self.enums[t]:
                    if pt is not None and _base(pt) != t:
                        self.ir_type(pt, node)  # validate
            return self._enum_ir_name(t)
        if t in self.structs:
            if t not in self.used_structs:
                self.used_structs.append(t)
            return self._struct_ir_name(t)
        if t not in _IR:
            raise LlvmUnsupported(
                f"type {t} is not in the LLVM backend yet "
                f"(slices 1-68: i64/f64/bool/str/struct/Vec/"
                f"[T; N]/Option/Result/Map/enum/fn/"
                f"Chan/Mutex/RwLock/Atomic)",
                (node or {}).get("line"))
        return _IR[t]


    # -- drop glue (slice 20, #strict) ---------------------------
    def needs_drop(self, t):
        """Mirror katc.needs_drop: owned types whose value owns
        heap. Handles (Chan/Mutex/RwLock/Atomic) are
        refcounted shared impl pointers (slice 29): dropping
        a copy decrements, the last copy destroys. &T and
        scalars own nothing."""
        if not t or t.startswith("&"):
            return False
        t = _base(t)
        if t in ("i64", "f64", "bool", "void"):
            return False
        if _is_handle(t):
            return True
        if t in ("str", "Error", "AnyError"):
            return True
        if _fn_type_parts(t) or _array_parts(t):
            return True
        if _vec_elem(t) is not None or _map_parts(t) or \
                _option_elem(t) is not None or _result_parts(t):
            return True
        return t in self.structs or t in self.enums

    def drop_enabled(self):
        # Mixed strict/nonstrict programs: katc passes
        # strict=False for the whole binary then (GC owns
        # boundary allocations, C drop glue disabled too).
        return self.strict

    def _drop_fn_name(self, t):
        return f"kat_llvm_drop_{_mangle_type(_base(t))}"

    def register_drop(self, fn, name, t, slot):
        """Track an owned local/param for scope-exit drop.
        The live flag clears where a move is evaluated, so a
        value moved on one path still drops on the other;
        kat_llvm_drop_ptr is the second line of defence
        (first drop wins, literals/aliases are no-ops)."""
        if not self.drop_enabled() or not self.needs_drop(t):
            return None
        t = _base(t)
        self.drop_types.add(t)
        fn.tmp += 1
        live = f"%live.{name}.{fn.tmp}"
        fn.emit(f"{live} = alloca i1")
        fn.emit(f"store i1 true, ptr {live}")
        entry = (name, t, slot, live)
        if fn.defer_scopes:
            fn.defer_scopes[-1][3].append(entry)
        else:
            fn.drop_base.append(entry)
        return entry

    def make_drop_entry(self, fn, name, t, slot):
        """Drop entry for an owned binding whose value is
        stored per iteration/arm (chan foreach, select):
        caller stores i1 true into entry[3] after the value
        lands, and passes the entry as gen_block
        extra_drops so break/continue/return drop it too."""
        if not self.drop_enabled() or not self.needs_drop(t):
            return None
        t = _base(t)
        self.drop_types.add(t)
        fn.tmp += 1
        live = f"%live.{name}.{fn.tmp}"
        fn.emit(f"{live} = alloca i1")
        fn.emit(f"store i1 false, ptr {live}")
        return (name, t, slot, live)

    def _drop_entry_for(self, fn, name, slot=None):
        scopes = [s[3] for s in fn.defer_scopes]
        for entries in reversed(
                scopes + [fn.drop_base, fn.env_drops]):
            for e in reversed(entries):
                if e[0] == name and \
                        (slot is None or e[2] == slot):
                    return e
        return None

    def mark_moved(self, fn, name, slot=None):
        e = self._drop_entry_for(fn, name, slot)
        if e is not None and not fn.terminated:
            fn.emit(f"store i1 false, ptr {e[3]}")

    def emit_drop_value(self, fn, t, val):
        """Drop an owned SSA value now (assignment overwrite,
        discarded payload): glue call, registry-safe."""
        if not self.drop_enabled() or not self.needs_drop(t):
            return
        t = _base(t)
        self.drop_types.add(t)
        fn.emit(f"call void @{self._drop_fn_name(t)}"
                f"({self.ir_type(t)} {val})")

    def needs_retain(self, t, seen=None):
        """Copy types owning a refcounted allocation: plain
        fn values, shared handles (slice 29), and
        Option/Result/enum payloads of those (C's
        needs_retain). Move aggregates transfer ownership
        and never retain; fnmove never copies."""
        if not t or t.startswith("&"):
            return False
        t = _base(t)
        if _is_handle(t):
            return True
        if _fn_type_parts(t):
            return not t.startswith("fnmove(")
        oe = _option_elem(t)
        if oe is not None:
            return self.needs_retain(oe, seen)
        rp = _result_parts(t)
        if rp is not None:
            return any(self.needs_retain(a, seen) for a in rp)
        if t in self.enums:
            seen = seen or set()
            if t in seen:
                return False
            seen = seen | {t}
            return any(pt is not None and
                       self.needs_retain(pt, seen)
                       for _, pt in self.enums[t])
        return False

    def _retain_fn_name(self, t):
        return f"kat_llvm_retain_{_mangle_type(_base(t))}"

    def emit_retain_value(self, fn, t, val):
        if not self.drop_enabled() or \
                not self.needs_retain(t):
            return
        t = _base(t)
        self.retain_types.add(t)
        fn.emit(f"call void @{self._retain_fn_name(t)}"
                f"({self.ir_type(t)} {val})")

    def gen_value_as(self, fn, e, want):
        """gen_expr into a copy context expecting `want`:
        a place of refcounted-fn copy type retains its env
        for the new owner (decl/assign/return/arg/store),
        mirroring C's gen_expr_as. Fresh values already own
        their one reference; moved places transfer it."""
        val = self.gen_expr(fn, e)
        if want is not None and e.get("k") in \
                ("ident", "field", "index") and \
                not e.get("moved_from"):
            self.emit_retain_value(fn, want, val)
        return val

    def _retain_glue(self):
        if not self.retain_types:
            return []
        queue = list(self.retain_types)
        seen = set(queue)
        while queue:
            t = queue.pop()
            nested = []
            oe = _option_elem(t)
            rp = _result_parts(t)
            if oe is not None:
                nested.append(oe)
            elif rp is not None:
                nested.extend(rp)
            elif t in self.enums:
                nested.extend(pt for _, pt in self.enums[t]
                              if pt is not None)
            for n in nested:
                n = _base(n)
                if self.needs_retain(n) and n not in seen:
                    seen.add(n)
                    queue.append(n)
        out = []
        for t in sorted(seen):
            out.append(self._retain_glue_one(t))
        if out:
            out.append("")
        return out

    def _retain_glue_one(self, t):
        fn = _Fn(self, {"name": "retain", "ret": "void"})
        irt = self.ir_type(t)
        fn.lines.append(
            f"define void @{self._retain_fn_name(t)}"
            f"({irt} %v) {{")
        fn.block("entry")
        self._retain_glue_body(fn, t, "%v")
        if not fn.terminated:
            fn.emit("ret void")
        fn.lines.append("}")
        return fn.render()

    def _retain_glue_body(self, fn, t, val):
        if _is_handle(t):
            fn.emit(f"call void @kat_llvm_retain_ptr"
                    f"(ptr {val})")
            return
        if _fn_type_parts(t):
            env = self.extract(fn, t, val, 1)
            fn.emit(f"call void @kat_llvm_retain_ptr"
                    f"(ptr {env})")
            return
        oe = _option_elem(t)
        if oe is not None:
            if self.needs_retain(oe):
                tag = self.extract(fn, t, val, 0)
                yes = fn.fresh_label("retain.some")
                no = fn.fresh_label("retain.none")
                fn.emit(f"br i1 {tag}, label %{yes}, "
                        f"label %{no}")
                fn.terminated = True
                fn.block(yes)
                pv = self.extract(fn, t, val, 1)
                self.emit_retain_value(fn, oe, pv)
                fn.branch(no)
                fn.block(no)
            return
        rp = _result_parts(t)
        if rp is not None:
            tag = self.extract(fn, t, val, 0)
            ok_l = fn.fresh_label("retain.ok")
            err_l = fn.fresh_label("retain.err")
            end_l = fn.fresh_label("retain.res.end")
            fn.emit(f"br i1 {tag}, label %{ok_l}, "
                    f"label %{err_l}")
            fn.terminated = True
            fn.block(ok_l)
            if self.needs_retain(rp[0]):
                pv = self.extract(fn, t, val, 1)
                self.emit_retain_value(fn, rp[0], pv)
            fn.branch(end_l)
            fn.block(err_l)
            if self.needs_retain(rp[1]):
                ev = self.extract(fn, t, val, 2)
                self.emit_retain_value(fn, rp[1], ev)
            fn.branch(end_l)
            fn.block(end_l)
            return
        if t in self.enums:
            cases = [(i, vname, pt) for i, (vname, pt)
                     in enumerate(self.enums[t])
                     if pt is not None and
                     self.needs_retain(pt)]
            if not cases:
                return
            tag = self.extract(fn, t, val, 0)
            end_l = fn.fresh_label("retain.enum.end")
            labels = [fn.fresh_label("retain.variant")
                      for _ in cases]
            sw = " ".join(f"i64 {i}, label %{lab}"
                          for (i, _, _), lab
                          in zip(cases, labels))
            fn.emit(f"switch i64 {tag}, label %{end_l} "
                    f"[ {sw} ]")
            fn.terminated = True
            for (i, vname, pt), lab in zip(cases, labels):
                fn.block(lab)
                pv = self.extract(fn, t, val,
                                  self._enum_slot(t, vname))
                self.emit_retain_value(fn, pt, pv)
                fn.branch(end_l)
            fn.block(end_l)

    def is_fresh_owned(self, fn, e):
        """A fresh owned temporary nobody binds: call/bin/
        interp/structlit/arraylit/closure/match/if/try/orelse
        producing an owned type. Idents/fields/indexes read
        through an owner and are never dropped here (C's
        temp_if_fresh + exprstmt rule, widened to the
        expression forms LLVM evaluates to a phi). A &T result
        lends the owner's value: never owned."""
        if not e or e.get("k") not in (
                "call", "bin", "interp", "structlit",
                "arraylit", "maplit", "closure", "matchexpr",
                "try", "orelse"):
            return False
        t = e.get("type") or self.expr_type(fn, e)
        if not t or t.startswith("&"):
            return False
        return self.needs_drop(_base(t))

    def track_temp(self, fn, t, val):
        """Spill a borrowed fresh temporary; drop it at
        statement end / abrupt exit. Returns the slot (for
        &T arguments) or None when drops are off."""
        if not self.drop_enabled() or not self.needs_drop(t):
            return None
        t = _base(t)
        self.drop_types.add(t)
        fn.tmp += 1
        slot = f"%temp.{fn.tmp}"
        live = f"%temp.live.{fn.tmp}"
        fn.emit(f"{slot} = alloca {self.ir_type(t)}")
        fn.emit(f"{live} = alloca i1")
        fn.entry_inits.append(f"  store i1 false, ptr {live}")
        fn.emit(f"store {self.ir_type(t)} {val}, ptr {slot}")
        fn.emit(f"store i1 true, ptr {live}")
        fn.live_temps.append((slot, t, slot, live))
        return slot

    def probe_key(self, fn, node, key_t, owner=None):
        """Slice 33: evaluate a Map probe key (borrowed); a
        fresh owned one drops at statement end, like C."""
        key = self.gen_expr(fn, node)
        key = self.coerce(fn, key, self.expr_type(fn, node),
                          key_t, owner or node)
        if self.is_fresh_owned(fn, node):
            self.track_temp(fn, key_t, key)
        return key

    def drop_vec_tail(self, fn, vec_ptr, elem, start):
        """Drop Vec elements [start, len) in #strict
        (clear/truncate/retain tail). Slots beyond the new
        len are never read again; registry-safe glue makes
        a shallow-copy alias a no-op, like C."""
        if not self.drop_enabled() or \
                not self.needs_drop(elem):
            return
        data = self.vec_data(fn, vec_ptr)
        length = self.vec_len(fn, vec_ptr)
        self._drop_loop(
            fn, data, length, self.field_ir_type(elem),
            lambda ev: self.emit_drop_value(fn, elem, ev),
            start=start)

    def drop_map_entry_at(self, fn, info, ep):
        """Drop the owned key/value of the Map entry at ep
        (raw load: _map_entry_load deep-copies str)."""
        for idx, t in ((0, info["key"]), (1, info["val"])):
            if not self.needs_drop(t):
                continue
            kp = fn.fresh()
            fn.emit(f"{kp} = getelementptr {info['entry']}, "
                    f"ptr {ep}, i32 0, i32 {idx}")
            kv = fn.fresh()
            fn.emit(f"{kv} = load {self.ir_type(t)}, "
                    f"ptr {kp}")
            self.emit_drop_value(fn, t, kv)

    def _emit_drops(self, fn, entries):
        for name, t, slot, live in reversed(entries):
            if fn.terminated:
                return
            cur = fn.fresh()
            fn.emit(f"{cur} = load i1, ptr {live}")
            drop_l = fn.fresh_label("drop")
            end_l = fn.fresh_label("drop.end")
            fn.emit(f"br i1 {cur}, label %{drop_l}, "
                    f"label %{end_l}")
            fn.terminated = True
            fn.block(drop_l)
            val = fn.fresh()
            fn.emit(f"{val} = load {self.ir_type(t)}, "
                    f"ptr {slot}")
            self.emit_drop_value(fn, t, val)
            fn.emit(f"store i1 false, ptr {live}")
            fn.branch(end_l)
            fn.block(end_l)

    def _drop_glue(self):
        """Recursive per-type drop functions for every owned
        type registered during codegen, closed over nested
        owned types. Mirrors katc.drop_helper exactly:
        str/Error env ptr via registry-safe drop_ptr, Vec
        elements then buffer, Map used entries then table,
        enum tag-switched payload, Option/Result active
        payload only, struct fields, array elements,
        closure env (captures leak like C)."""
        seen = self._drop_closure()
        out = []
        for t in sorted(seen):
            out.append(self._drop_glue_one(t))
            if _lock_parts(t) is not None or \
                    _chan_elem(t) is not None:
                out.append(self._handle_destructor(t))
        if out:
            out.append("")
        return out

    def _drop_closure(self):
        if not self.drop_types:
            return set()
        # Closure over nested owned types.
        queue = list(self.drop_types)
        seen = set(queue)
        while queue:
            t = queue.pop()
            nested = []
            ap = _array_parts(t)
            if ap:
                nested.append(ap[0])
            elif _vec_elem(t) is not None:
                nested.append(_vec_elem(t))
            elif _map_parts(t):
                nested.extend(_map_parts(t))
            elif _option_elem(t) is not None:
                nested.append(_option_elem(t))
            elif _result_parts(t):
                nested.extend(_result_parts(t))
            elif t in self.structs:
                nested.extend(ft for _, ft in
                              self.structs[t].get("fields", []))
            elif t in self.enums:
                nested.extend(pt for _, pt in self.enums[t]
                              if pt is not None)
            elif _lock_parts(t) is not None:
                nested.append(_lock_parts(t)[1])
            elif _chan_elem(t) is not None:
                nested.append(_chan_elem(t))
            for n in nested:
                n = _base(n)
                if self.needs_drop(n) and n not in seen:
                    seen.add(n)
                    queue.append(n)
        return seen

    def _drop_glue_one(self, t):
        fn = _Fn(self, {"name": "drop", "ret": "void"})
        irt = self.ir_type(t)
        fn.lines.append(f"define void @{self._drop_fn_name(t)}"
                        f"({irt} %v) {{")
        fn.block("entry")
        self._drop_glue_body(fn, t, "%v")
        if not fn.terminated:
            fn.emit("ret void")
        fn.lines.append("}")
        return fn.render()

    def _handle_drop_fn_name(self, t):
        return f"kat_llvm_handle_drop_{_mangle_type(_base(t))}"

    def _handle_destructor(self, t):
        """Destructor registered on a Chan/Mutex/RwLock impl
        (slice 29): runs at refcount zero -- drop payload /
        queued values, free data/buffer, destroy the sync
        primitive. Impl block freed by the registry."""
        fn = _Fn(self, {"name": "handledrop", "ret": "void"})
        fn.lines.append(
            f"define void @{self._handle_drop_fn_name(t)}"
            f"(ptr %impl) {{")
        fn.block("entry")
        lp = _lock_parts(t)
        if lp is not None:
            kind, inner = lp
            slot = fn.fresh()
            fn.emit(f"{slot} = getelementptr i8, ptr %impl, "
                    f"i64 64")
            data = fn.fresh()
            fn.emit(f"{data} = load ptr, ptr {slot}")
            if self.needs_drop(inner):
                irt = self.field_ir_type(inner)
                pv = fn.fresh()
                fn.emit(f"{pv} = load {irt}, ptr {data}")
                self.emit_drop_value(fn, inner, pv)
            fn.emit(f"call void @kat_llvm_drop_ptr(ptr {data})")
            destroy = ("pthread_mutex_destroy"
                       if kind == "Mutex"
                       else "pthread_rwlock_destroy")
            fn.emit(f"call i32 @{destroy}(ptr %impl)")
        else:
            elem = _chan_elem(t)
            # buf 192, cap 200, head 208, len 216, elem 224
            vals = {}
            for name, off, irt in (("buf", 192, "ptr"),
                                   ("cap", 200, "i64"),
                                   ("head", 208, "i64"),
                                   ("len", 216, "i64"),
                                   ("esz", 224, "i64")):
                sp = fn.fresh()
                fn.emit(f"{sp} = getelementptr i8, ptr %impl, "
                        f"i64 {off}")
                v = fn.fresh()
                fn.emit(f"{v} = load {irt}, ptr {sp}")
                vals[name] = v
            if self.needs_drop(elem):
                irt = self.field_ir_type(elem)
                fn.tmp += 1
                idx = f"%handledrop.idx.{fn.tmp}"
                fn.emit(f"{idx} = alloca i64")
                fn.emit(f"store i64 0, ptr {idx}")
                cond_l = fn.fresh_label("handledrop.cond")
                body_l = fn.fresh_label("handledrop.body")
                end_l = fn.fresh_label("handledrop.end")
                fn.branch(cond_l)
                fn.block(cond_l)
                i = fn.fresh()
                fn.emit(f"{i} = load i64, ptr {idx}")
                cmp_t = fn.fresh()
                fn.emit(f"{cmp_t} = icmp slt i64 {i}, "
                        f"{vals['len']}")
                fn.emit(f"br i1 {cmp_t}, label %{body_l}, "
                        f"label %{end_l}")
                fn.terminated = True
                fn.block(body_l)
                # slot = cap > 0 ? (head + i) % cap : 0
                summed = fn.fresh()
                fn.emit(f"{summed} = add i64 {vals['head']}, {i}")
                capped = fn.fresh()
                fn.emit(f"{capped} = icmp sgt i64 "
                        f"{vals['cap']}, 0")
                modded = fn.fresh()
                # srem by cap only on the capped path would
                # need a branch; cap==0 implies len<=1 and
                # head==0, so select on a safe divisor.
                safe = fn.fresh()
                fn.emit(f"{safe} = select i1 {capped}, "
                        f"i64 {vals['cap']}, i64 1")
                fn.emit(f"{modded} = srem i64 {summed}, {safe}")
                slot_i = fn.fresh()
                fn.emit(f"{slot_i} = select i1 {capped}, "
                        f"i64 {modded}, i64 0")
                off = fn.fresh()
                fn.emit(f"{off} = mul i64 {slot_i}, "
                        f"{vals['esz']}")
                ep = fn.fresh()
                fn.emit(f"{ep} = getelementptr i8, "
                        f"ptr {vals['buf']}, i64 {off}")
                ev = fn.fresh()
                fn.emit(f"{ev} = load {irt}, ptr {ep}")
                self.emit_drop_value(fn, elem, ev)
                nxt = fn.fresh()
                fn.emit(f"{nxt} = add i64 {i}, 1")
                fn.emit(f"store i64 {nxt}, ptr {idx}")
                fn.branch(cond_l)
                fn.block(end_l)
            fn.emit("call i32 @pthread_mutex_destroy(ptr %impl)")
            ne = fn.fresh()
            fn.emit(f"{ne} = getelementptr i8, ptr %impl, i64 64")
            fn.emit(f"call i32 @pthread_cond_destroy(ptr {ne})")
            nf = fn.fresh()
            fn.emit(f"{nf} = getelementptr i8, ptr %impl, i64 128")
            fn.emit(f"call i32 @pthread_cond_destroy(ptr {nf})")
            fn.emit(f"call void @kat_llvm_drop_ptr"
                    f"(ptr {vals['buf']})")
        if not fn.terminated:
            fn.emit("ret void")
        fn.lines.append("}")
        return fn.render()

    def _drop_glue_body(self, fn, t, val):
        if _is_handle(t):
            fn.emit(f"call void @kat_llvm_drop_ptr(ptr {val})")
            return
        if t in ("str", "Error", "AnyError"):
            fn.emit(f"call void @kat_llvm_drop_ptr(ptr {val})")
            return
        if _fn_type_parts(t):
            env = self.extract(fn, t, val, 1)
            fn.emit(f"call void @kat_llvm_drop_ptr(ptr {env})")
            return
        ap = _array_parts(t)
        if ap is not None:
            elem, n = ap
            if self.needs_drop(elem):
                for i in range(n):
                    ev = fn.fresh()
                    fn.emit(f"{ev} = extractvalue {self.ir_type(t)} "
                            f"{val}, {i}")
                    self.emit_drop_value(fn, elem, ev)
            return
        elem = _vec_elem(t)
        if elem is not None:
            data = self.extract(fn, t, val, 0)
            length = self.extract(fn, t, val, 1)
            if self.needs_drop(elem):
                self._drop_loop(fn, data, length,
                                self.field_ir_type(elem),
                                lambda ev: self.emit_drop_value(
                                    fn, elem, ev))
            fn.emit(f"call void @kat_llvm_drop_ptr(ptr {data})")
            return
        mp = _map_parts(t)
        if mp is not None:
            info = self.map_info(t)
            entries = self.extract(fn, t, val, 0)
            cap = self.extract(fn, t, val, 2)
            if self.needs_drop(mp[0]) or self.needs_drop(mp[1]):
                def drop_entry(ep):
                    used = self.emit_map_used(fn, info, ep)
                    yes = fn.fresh_label("drop.used")
                    no = fn.fresh_label("drop.unused")
                    fn.emit(f"br i1 {used}, label %{yes}, "
                            f"label %{no}")
                    fn.terminated = True
                    fn.block(yes)
                    for idx, kt in ((0, mp[0]), (1, mp[1])):
                        if self.needs_drop(kt):
                            kp = fn.fresh()
                            fn.emit(f"{kp} = getelementptr "
                                    f"{info['entry']}, ptr {ep}, "
                                    f"i32 0, i32 {idx}")
                            kv = fn.fresh()
                            fn.emit(f"{kv} = load "
                                    f"{self.ir_type(kt)}, "
                                    f"ptr {kp}")
                            self.emit_drop_value(fn, kt, kv)
                    fn.branch(no)
                    fn.block(no)
                self._drop_loop(fn, entries, cap,
                                info["entry"], drop_entry,
                                by_ptr=True)
            fn.emit("call void @kat_llvm_drop_ptr"
                    f"(ptr {entries})")
            return
        oe = _option_elem(t)
        if oe is not None:
            if self.needs_drop(oe):
                tag = self.extract(fn, t, val, 0)
                yes = fn.fresh_label("drop.some")
                no = fn.fresh_label("drop.none")
                fn.emit(f"br i1 {tag}, label %{yes}, label %{no}")
                fn.terminated = True
                fn.block(yes)
                pv = self.extract(fn, t, val, 1)
                self.emit_drop_value(fn, oe, pv)
                fn.branch(no)
                fn.block(no)
            return
        rp = _result_parts(t)
        if rp is not None:
            tag = self.extract(fn, t, val, 0)
            ok_l = fn.fresh_label("drop.ok")
            err_l = fn.fresh_label("drop.err")
            end_l = fn.fresh_label("drop.res.end")
            fn.emit(f"br i1 {tag}, label %{ok_l}, label %{err_l}")
            fn.terminated = True
            fn.block(ok_l)
            if self.needs_drop(rp[0]):
                pv = self.extract(fn, t, val, 1)
                self.emit_drop_value(fn, rp[0], pv)
            fn.branch(end_l)
            fn.block(err_l)
            if self.needs_drop(rp[1]):
                ev = self.extract(fn, t, val, 2)
                self.emit_drop_value(fn, rp[1], ev)
            fn.branch(end_l)
            fn.block(end_l)
            return
        if t in self.enums:
            if not self._enum_has_payload(t):
                return
            tag = self.extract(fn, t, val, 0)
            end_l = fn.fresh_label("drop.enum.end")
            cases = [(i, vname, pt) for i, (vname, pt)
                     in enumerate(self.enums[t])
                     if pt is not None and self.needs_drop(pt)]
            if not cases:
                return
            labels = [fn.fresh_label("drop.variant")
                      for _ in cases]
            # LLVM switch cases are whitespace-separated.
            sw = " ".join(f"i64 {i}, label %{lab}"
                           for (i, _, _), lab
                           in zip(cases, labels))
            fn.emit(f"switch i64 {tag}, label %{end_l} [ {sw} ]")
            fn.terminated = True
            for (i, vname, pt), lab in zip(cases, labels):
                fn.block(lab)
                pv = self.extract(fn, t, val,
                                  self._enum_slot(t, vname))
                self.emit_drop_value(fn, pt, pv)
                fn.branch(end_l)
            fn.block(end_l)
            return
        if t in self.structs:
            for i, (fname, ftype) in enumerate(
                    self.structs[t].get("fields", [])):
                if self.needs_drop(ftype):
                    fv = self.extract(fn, t, val, i)
                    self.emit_drop_value(fn, ftype, fv)
            return

    def _drop_loop(self, fn, data, length, elem_irt, body,
                   by_ptr=False, start="0"):
        # Index alloca, not a phi: the Map body branches
        # (used check), so the back-edge predecessor is not
        # the body block. Allocas hoist to entry.
        fn.tmp += 1
        idx = f"%drop.idx.{fn.tmp}"
        fn.emit(f"{idx} = alloca i64")
        fn.emit(f"store i64 {start}, ptr {idx}")
        cond_l = fn.fresh_label("drop.loop.cond")
        body_l = fn.fresh_label("drop.loop.body")
        end_l = fn.fresh_label("drop.loop.end")
        fn.branch(cond_l)
        fn.block(cond_l)
        i = fn.fresh()
        fn.emit(f"{i} = load i64, ptr {idx}")
        cmp_t = fn.fresh()
        fn.emit(f"{cmp_t} = icmp slt i64 {i}, {length}")
        fn.emit(f"br i1 {cmp_t}, label %{body_l}, "
                f"label %{end_l}")
        fn.terminated = True
        fn.block(body_l)
        ep = fn.fresh()
        fn.emit(f"{ep} = getelementptr {elem_irt}, ptr {data}, "
                f"i64 {i}")
        if by_ptr:
            body(ep)
        else:
            ev = fn.fresh()
            fn.emit(f"{ev} = load {elem_irt}, ptr {ep}")
            body(ev)
        nxt = fn.fresh()
        fn.emit(f"{nxt} = add i64 {i}, 1")
        fn.emit(f"store i64 {nxt}, ptr {idx}")
        fn.branch(cond_l)
        fn.block(end_l)

    # -- Map (slice 6) -------------------------------------------
    def map_info(self, t, node=None):
        """Register a Map<K, V> instantiation: entry type +
        helper prefix, validating K/V on first use."""
        t = _base(t)
        if t in self.used_maps:
            return self.used_maps[t]
        key_t, val_t = _map_parts(t)
        idx = len(self.used_maps)
        info = {"entry": f"%kat.mapentry.{idx}",
                "prefix": f"kat_llvm_map{idx}",
                "key": key_t, "val": val_t, "cached": False}
        self.used_maps[t] = info
        self.ir_type(key_t, node)
        vir = self.ir_type(val_t, node)
        # Perf (2026-12-24): Map<str, V> with an 8-byte value
        # caches the key hash in the entry. {ptr, V, i1, i1}
        # is already 24 bytes with 6 bytes of tail padding,
        # so one i64 state word (0 empty, 1 tombstone,
        # hash|top-bit used) costs no space: probing compares
        # the cached hash before chasing the key string, and
        # grow reinserts by cached hash instead of re-running
        # serial FNV-1a over every key. Same hash and probing,
        # so slot order (keys()/values()) is unchanged.
        info["cached"] = key_t == "str" and vir in (
            "i64", "f64", "ptr", "%kat.vec", "%kat.map")
        return info

    def _map_entry_defs(self):
        lines = []
        for info in self.used_maps.values():
            tail = "i64" if info["cached"] else "i1, i1"
            lines.append(
                f"{info['entry']} = type "
                f"{{ {self.ir_type(info['key'])}, "
                f"{self.ir_type(info['val'])}, {tail} }}")
        if lines:
            lines.append("")
        return lines

    def emit_map_used(self, fn, info, ep):
        """i1 register: is the entry at ep occupied? Cached
        entries encode it in the state word (hash|top-bit,
        unsigned > 1); plain entries in the used i1."""
        p = fn.fresh()
        fn.emit(f"{p} = getelementptr {info['entry']}, "
                f"ptr {ep}, i32 0, i32 2")
        if not info["cached"]:
            used = fn.fresh()
            fn.emit(f"{used} = load i1, ptr {p}")
            return used
        state = fn.fresh()
        fn.emit(f"{state} = load i64, ptr {p}")
        used = fn.fresh()
        fn.emit(f"{used} = icmp ugt i64 {state}, 1")
        return used

    def emit_map_tombstone(self, fn, info, ep):
        p = fn.fresh()
        fn.emit(f"{p} = getelementptr {info['entry']}, "
                f"ptr {ep}, i32 0, i32 2")
        if info["cached"]:
            fn.emit(f"store i64 1, ptr {p}")
            return
        fn.emit(f"store i1 false, ptr {p}")
        tp = fn.fresh()
        fn.emit(f"{tp} = getelementptr {info['entry']}, "
                f"ptr {ep}, i32 0, i32 3")
        fn.emit(f"store i1 true, ptr {tp}")

    def _map_helpers(self):
        """Per-instantiation slot/grow/set/get_ptr/remove/clear,
        mirroring the C table exactly (hash, probing,
        tombstones, 0.7 load growth from cap 16)."""
        out = []
        for info in self.used_maps.values():
            out.append(self._map_helper_ir(info))
        if out:
            out.append("")
        return out

    def _map_helper_ir(self, info):
        entry, p = info["entry"], info["prefix"]
        kir = self.ir_type(info["key"])
        vir = self.ir_type(info["val"])
        overwrite_drops = ""
        remove_drops = ""
        clear_drops = ""
        # Perf loop 2026-12-24 (slice 90 LLVM half): a removed
        # entry's key/value bytes are zeroed (tombstone state
        # stays for probing) -- stale pointers in the scanned
        # table retained every removed key/value under GC.
        # Map retain already zeroed; clear memsets the table.
        remove_zero = (
            f"  %rz0p = getelementptr {entry}, ptr %e, "
            f"i32 0, i32 0\n"
            f"  store {kir} {self.default_val(info['key'])}, "
            f"ptr %rz0p\n"
            f"  %rz1p = getelementptr {entry}, ptr %e, "
            f"i32 0, i32 1\n"
            f"  store {vir} {self.default_val(info['val'])}, "
            f"ptr %rz1p\n")
        if self.drop_enabled():
            for idx, t, irt in ((0, info["key"], kir),
                                (1, info["val"], vir)):
                if not self.needs_drop(t):
                    continue
                self.drop_types.add(_base(t))
                remove_drops += (
                    f"  %drop{idx}p = getelementptr {entry}, "
                    f"ptr %e, i32 0, i32 {idx}\n"
                    f"  %drop{idx} = load {irt}, "
                    f"ptr %drop{idx}p\n"
                    f"  call void "
                    f"@{self._drop_fn_name(t)}"
                    f"({irt} %drop{idx})\n")
                clear_drops += (
                    f"  %cdrop{idx}p = getelementptr {entry}, "
                    f"ptr %ce, i32 0, i32 {idx}\n"
                    f"  %cdrop{idx} = load {irt}, "
                    f"ptr %cdrop{idx}p\n"
                    f"  call void "
                    f"@{self._drop_fn_name(t)}"
                    f"({irt} %cdrop{idx})\n")
            if self.needs_drop(info["val"]):
                self.drop_types.add(_base(info["val"]))
                overwrite_drops += (
                    f"  %oldvalp = getelementptr {entry}, "
                    f"ptr %e, i32 0, i32 1\n"
                    f"  %oldval = load {vir}, ptr %oldvalp\n"
                    f"  call void "
                    f"@{self._drop_fn_name(info['val'])}"
                    f"({vir} %oldval)\n")
            if self.needs_drop(info["key"]):
                self.drop_types.add(_base(info["key"]))
                overwrite_drops += (
                    f"  call void "
                    f"@{self._drop_fn_name(info['key'])}"
                    f"({kir} %key)\n")
        eq_pred = "check.key"
        if info["key"] == "str":
            hash_ir = ("  %hash = call i64 "
                       "@kat_llvm_hash_str(ptr %key)")
            # Perf loop 2026-12-24: inline byte-eq loop
            # instead of a strcmp PLT call per probe step;
            # short keys paid call overhead to compare a
            # handful of bytes. Same semantics as strcmp
            # equality (NUL-terminated byte compare).
            # Long keys hand off to vectorized strcmp
            # after 16 equal bytes (it rescans those 16,
            # trivial); a mismatch or NUL inside the head
            # never pays the PLT call.
            eq_pred = "eq.done"
            eq_ir = (
                "  br label %eq.loop\n"
                "eq.loop:\n"
                "  %pa = phi ptr [%ek, %check.key], "
                "[%pa2, %eq.next]\n"
                "  %pb = phi ptr [%key, %check.key], "
                "[%pb2, %eq.next]\n"
                "  %eqi = phi i64 [0, %check.key], "
                "[%eqi2, %eq.next]\n"
                "  %eqcap = icmp eq i64 %eqi, 16\n"
                "  br i1 %eqcap, label %eq.strcmp, "
                "label %eq.byte\n"
                "eq.byte:\n"
                "  %ca = load i8, ptr %pa\n"
                "  %cb = load i8, ptr %pb\n"
                "  %same = icmp eq i8 %ca, %cb\n"
                "  br i1 %same, label %eq.same, "
                "label %eq.false\n"
                "eq.same:\n"
                "  %end = icmp eq i8 %ca, 0\n"
                "  br i1 %end, label %eq.true, "
                "label %eq.next\n"
                "eq.next:\n"
                "  %pa2 = getelementptr i8, ptr %pa, i64 1\n"
                "  %pb2 = getelementptr i8, ptr %pb, i64 1\n"
                "  %eqi2 = add i64 %eqi, 1\n"
                "  br label %eq.loop\n"
                "eq.strcmp:\n"
                "  %eqsc = call i32 @strcmp(ptr %ek, "
                "ptr %key)\n"
                "  %eqseq = icmp eq i32 %eqsc, 0\n"
                "  br label %eq.done\n"
                "eq.true:\n"
                "  br label %eq.done\n"
                "eq.false:\n"
                "  br label %eq.done\n"
                "eq.done:\n"
                "  %eq = phi i1 [true, %eq.true], "
                "[false, %eq.false], [%eqseq, %eq.strcmp]")
        elif info["key"] == "bool":
            hash_ir = ("  %keyi = zext i1 %key to i64\n"
                       "  %hash = call i64 "
                       "@kat_llvm_hash_i64(i64 %keyi)")
            eq_ir = "  %eq = icmp eq i1 %ek, %key"
        elif info["key"] == "i64":
            hash_ir = ("  %hash = call i64 "
                       "@kat_llvm_hash_i64(i64 %key)")
            eq_ir = "  %eq = icmp eq i64 %ek, %key"
        else:
            # Slice 33: user key -- impl Hash picks the bucket
            # (splitmix-mixed like C), impl Eq resolves
            # collisions. The probe slot is allocated once in
            # entry and reused by every eq call in the loop.
            hash_name = self.trait_fn_name(
                info["key"], "Hash", "hash")
            eq_name = self.trait_fn_name(info["key"], "Eq", "eq")
            hash_ir = (
                f"  %keyslot = alloca {kir}\n"
                f"  store {kir} %key, ptr %keyslot\n"
                f"  %userhash = call i64 "
                f"@kat_fn_{hash_name}(ptr %keyslot)\n"
                "  %hash = call i64 "
                "@kat_llvm_hash_i64(i64 %userhash)")
            eq_ir = (f"  %eq = call i1 @kat_fn_{eq_name}"
                     "(ptr %keyp, ptr %keyslot)")
        # Cached-hash fragments (see map_info). Plain entries
        # keep the exact old IR; cached entries swap the
        # used/tomb i1 pair for the i64 state word, slot
        # returns {index, state} so set can store the hash it
        # already computed, and grow probes by state alone.
        cached = info["cached"]
        slot_ret = "{ i64, i64 }" if cached else "i64"
        hstate_ir = ("\n  %hstate = or i64 %hash, "
                     "-9223372036854775808") if cached else ""
        if cached:
            probe_state = (
                f"  %statep = getelementptr {entry}, ptr %e, "
                "i32 0, i32 2\n"
                "  %state = load i64, ptr %statep\n"
                "  %empty = icmp eq i64 %state, 0\n"
                "  %tomb = icmp eq i64 %state, 1\n"
                "  %used = icmp ugt i64 %state, 1")
            check_branch = (
                "  br i1 %used, label %check.hash, "
                "label %next\n"
                "check.hash:\n"
                "  %hmatch = icmp eq i64 %state, %hstate\n"
                "  br i1 %hmatch, label %check.key, "
                "label %next")
            ftnext_extra = ", [%ft2, %check.hash]"
            ret_empty = (
                "  %rout = insertvalue { i64, i64 } undef, "
                "i64 %r, 0\n"
                "  %rout2 = insertvalue { i64, i64 } %rout, "
                "i64 %hstate, 1\n"
                "  ret { i64, i64 } %rout2")
            ret_i = (
                "  %routi = insertvalue { i64, i64 } undef, "
                "i64 %i, 0\n"
                "  %routi2 = insertvalue { i64, i64 } %routi, "
                "i64 %hstate, 1\n"
                "  ret { i64, i64 } %routi2")
            slot_hash_ir = f"""
define i64 @{p}_slot_hash(ptr %m, i64 %state) {{
entry:
  %entriesp = getelementptr %kat.map, ptr %m, i32 0, i32 0
  %entries = load ptr, ptr %entriesp
  %capp = getelementptr %kat.map, ptr %m, i32 0, i32 2
  %cap = load i64, ptr %capp
  %mask = sub i64 %cap, 1
  %i0 = and i64 %state, %mask
  br label %loop
loop:
  %i = phi i64 [%i0, %entry], [%inext, %next]
  %e = getelementptr {entry}, ptr %entries, i64 %i
  %statep = getelementptr {entry}, ptr %e, i32 0, i32 2
  %st = load i64, ptr %statep
  %empty = icmp eq i64 %st, 0
  br i1 %empty, label %ret.i, label %next
ret.i:
  ret i64 %i
next:
  %iraw = add i64 %i, 1
  %inext = and i64 %iraw, %mask
  br label %loop
}}
"""
            grow_reinsert = (
                f"  %statep2 = getelementptr {entry}, ptr %e, "
                "i32 0, i32 2\n"
                "  %state2 = load i64, ptr %statep2\n"
                f"  %s = call i64 @{p}_slot_hash"
                "(ptr %m, i64 %state2)")
            set_slot = (
                f"  %sr = call {{ i64, i64 }} @{p}_slot"
                f"(ptr %m, {kir} %key)\n"
                "  %s = extractvalue { i64, i64 } %sr, 0\n"
                "  %hstate = extractvalue { i64, i64 } %sr, 1")
            slot_call = (
                f"  %sr = call {{ i64, i64 }} @{p}_slot"
                f"(ptr %m, {kir} %key)\n"
                "  %s = extractvalue { i64, i64 } %sr, 0")
            insert_ir = (
                "  %tomb = icmp eq i64 %state, 1\n"
                "  %filled2 = load i64, ptr %filledp\n"
                "  %filled3 = add i64 %filled2, 1\n"
                "  %nf = select i1 %tomb, i64 %filled2, "
                "i64 %filled3\n"
                "  store i64 %nf, ptr %filledp\n"
                f"  %keyp = getelementptr {entry}, ptr %e, "
                "i32 0, i32 0\n"
                f"  store {kir} %key, ptr %keyp\n"
                "  store i64 %hstate, ptr %statep\n"
                "  %lenp = getelementptr %kat.map, ptr %m, "
                "i32 0, i32 1\n"
                "  %len = load i64, ptr %lenp\n"
                "  %len2 = add i64 %len, 1\n"
                "  store i64 %len2, ptr %lenp")
            remove_state = "  store i64 1, ptr %statep"
        else:
            probe_state = (
                f"  %usedp = getelementptr {entry}, ptr %e, "
                "i32 0, i32 2\n"
                "  %used = load i1, ptr %usedp\n"
                f"  %tombp = getelementptr {entry}, ptr %e, "
                "i32 0, i32 3\n"
                "  %tomb = load i1, ptr %tombp\n"
                "  %nu = xor i1 %used, true\n"
                "  %nt = xor i1 %tomb, true\n"
                "  %empty = and i1 %nu, %nt")
            check_branch = ("  br i1 %used, label %check.key, "
                            "label %next")
            ftnext_extra = ""
            ret_empty = "  ret i64 %r"
            ret_i = "  ret i64 %i"
            slot_hash_ir = ""
            grow_reinsert = (
                f"  %keyp = getelementptr {entry}, ptr %e, "
                "i32 0, i32 0\n"
                f"  %key = load {kir}, ptr %keyp\n"
                f"  %s = call i64 @{p}_slot"
                f"(ptr %m, {kir} %key)")
            set_slot = (f"  %s = call i64 @{p}_slot"
                        f"(ptr %m, {kir} %key)")
            slot_call = set_slot
            insert_ir = (
                f"  %tombp = getelementptr {entry}, ptr %e, "
                "i32 0, i32 3\n"
                "  %tomb = load i1, ptr %tombp\n"
                "  %filled2 = load i64, ptr %filledp\n"
                "  %filled3 = add i64 %filled2, 1\n"
                "  %nf = select i1 %tomb, i64 %filled2, "
                "i64 %filled3\n"
                "  store i64 %nf, ptr %filledp\n"
                f"  %keyp = getelementptr {entry}, ptr %e, "
                "i32 0, i32 0\n"
                f"  store {kir} %key, ptr %keyp\n"
                "  store i1 true, ptr %usedp\n"
                "  store i1 false, ptr %tombp\n"
                "  %lenp = getelementptr %kat.map, ptr %m, "
                "i32 0, i32 1\n"
                "  %len = load i64, ptr %lenp\n"
                "  %len2 = add i64 %len, 1\n"
                "  store i64 %len2, ptr %lenp")
            remove_state = (
                "  store i1 false, ptr %usedp\n"
                f"  %tombp = getelementptr {entry}, ptr %e, "
                "i32 0, i32 3\n"
                "  store i1 true, ptr %tombp")

        def used_ir(ep="%e", used="%used"):
            if cached:
                return (
                    f"  %statep = getelementptr {entry}, "
                    f"ptr {ep}, i32 0, i32 2\n"
                    "  %state = load i64, ptr %statep\n"
                    f"  {used} = icmp ugt i64 %state, 1")
            return (
                f"  %usedp = getelementptr {entry}, "
                f"ptr {ep}, i32 0, i32 2\n"
                f"  {used} = load i1, ptr %usedp")

        grow_used = used_ir()
        set_used = used_ir()
        get_used = used_ir()
        remove_used = used_ir()
        clear_used = used_ir("%ce", "%cused")
        return f"""
define {slot_ret} @{p}_slot(ptr %m, {kir} %key) {{
entry:
  %entriesp = getelementptr %kat.map, ptr %m, i32 0, i32 0
  %entries = load ptr, ptr %entriesp
  %capp = getelementptr %kat.map, ptr %m, i32 0, i32 2
  %cap = load i64, ptr %capp
  %mask = sub i64 %cap, 1
{hash_ir}{hstate_ir}
  %i0 = and i64 %hash, %mask
  br label %loop
loop:
  %i = phi i64 [%i0, %entry], [%inext, %next]
  %ft = phi i64 [-1, %entry], [%ftnext, %next]
  %e = getelementptr {entry}, ptr %entries, i64 %i
{probe_state}
  br i1 %empty, label %ret.empty, label %check
ret.empty:
  %hasft = icmp sge i64 %ft, 0
  %r = select i1 %hasft, i64 %ft, i64 %i
{ret_empty}
check:
  %noft = icmp slt i64 %ft, 0
  %takeft = and i1 %tomb, %noft
  %ft2 = select i1 %takeft, i64 %i, i64 %ft
{check_branch}
check.key:
  %keyp = getelementptr {entry}, ptr %e, i32 0, i32 0
  %ek = load {kir}, ptr %keyp
{eq_ir}
  br i1 %eq, label %ret.i, label %next
ret.i:
{ret_i}
next:
  %ftnext = phi i64 [%ft2, %check], [%ft2, %{eq_pred}]{ftnext_extra}
  %iraw = add i64 %i, 1
  %inext = and i64 %iraw, %mask
  br label %loop
}}
{slot_hash_ir}
define void @{p}_rehash(ptr %m, i64 %nc) {{
entry:
  %entriesp = getelementptr %kat.map, ptr %m, i32 0, i32 0
  %old = load ptr, ptr %entriesp
  %lenp = getelementptr %kat.map, ptr %m, i32 0, i32 1
  %len = load i64, ptr %lenp
  %capp = getelementptr %kat.map, ptr %m, i32 0, i32 2
  %cap = load i64, ptr %capp
  %filledp = getelementptr %kat.map, ptr %m, i32 0, i32 3
  %eszp = getelementptr {entry}, ptr null, i64 1
  %esz = ptrtoint ptr %eszp to i64
  %maxn = udiv i64 4611686018427387904, %esz
  %toobig = icmp ugt i64 %nc, %maxn
  br i1 %toobig, label %oom, label %alloc
alloc:
  %bytes = mul i64 %nc, %esz
  %ne = call ptr @kat_gc_malloc(i64 %bytes)
  %null = icmp eq ptr %ne, null
  br i1 %null, label %oom, label %zero
zero:
  call ptr @memset(ptr %ne, i32 0, i64 %bytes)
  store ptr %ne, ptr %entriesp
  store i64 %nc, ptr %capp
  store i64 %len, ptr %filledp
  br label %loop
loop:
  %i = phi i64 [0, %zero], [%i2, %inc]
  %go = icmp slt i64 %i, %cap
  br i1 %go, label %body, label %done
body:
  %e = getelementptr {entry}, ptr %old, i64 %i
{grow_used}
  br i1 %used, label %reinsert, label %inc
reinsert:
{grow_reinsert}
  %dst = getelementptr {entry}, ptr %ne, i64 %s
  %ev = load {entry}, ptr %e
  store {entry} %ev, ptr %dst
  br label %inc
inc:
  %i2 = add i64 %i, 1
  br label %loop
done:
  ; Slice 20: old entries buffer drops in #strict
  ; (registry-safe); in #nonstrict drop_ptr is a no-op
  ; and the collector reclaims it, alias header or not.
  call void @kat_llvm_drop_ptr(ptr %old)
  ret void
oom:
  call void @kat_llvm_panic(ptr @.kat.msg.oom)
  unreachable
}}

define void @{p}_grow(ptr %m) {{
entry:
  %capp = getelementptr %kat.map, ptr %m, i32 0, i32 2
  %cap = load i64, ptr %capp
  %has = icmp ne i64 %cap, 0
  %cap2 = shl i64 %cap, 1
  %nc = select i1 %has, i64 %cap2, i64 16
  call void @{p}_rehash(ptr %m, i64 %nc)
  ret void
}}

; Slice 98: reserve(n) = room for n more new keys with no
; rehash (set grows past 70% load, so the table must satisfy
; filled + n <= floor(cap * 7 / 10), or len + n after a rehash
; clears tombstones). floor(x * 7 / 10) is computed as
; (x / 10) * 7 + ((x % 10) * 7) / 10 so x * 7 cannot overflow.
define void @{p}_reserve(ptr %m, i64 %n) {{
entry:
  %npos = icmp sgt i64 %n, 0
  br i1 %npos, label %go, label %done
go:
  %lenp = getelementptr %kat.map, ptr %m, i32 0, i32 1
  %len = load i64, ptr %lenp
  %capp = getelementptr %kat.map, ptr %m, i32 0, i32 2
  %cap = load i64, ptr %capp
  %filledp = getelementptr %kat.map, ptr %m, i32 0, i32 3
  %filled = load i64, ptr %filledp
  %room0 = sub i64 9223372036854775807, %len
  %toobig = icmp sgt i64 %n, %room0
  br i1 %toobig, label %oom, label %check
check:
  %need = add i64 %len, %n
  %cap10 = sdiv i64 %cap, 10
  %cap7 = mul i64 %cap10, 7
  %caprem = srem i64 %cap, 10
  %rem7 = mul i64 %caprem, 7
  %rem7d = sdiv i64 %rem7, 10
  %usable = add i64 %cap7, %rem7d
  %room = sub i64 %usable, %filled
  %fits = icmp sle i64 %n, %room
  %hascap = icmp ne i64 %cap, 0
  %skip = and i1 %hascap, %fits
  br i1 %skip, label %done, label %loop.init
loop.init:
  %nc0 = select i1 %hascap, i64 %cap, i64 16
  br label %loop
loop:
  %nc = phi i64 [%nc0, %loop.init], [%nc2, %double]
  %nc10 = sdiv i64 %nc, 10
  %nc7 = mul i64 %nc10, 7
  %ncrem = srem i64 %nc, 10
  %nrem7 = mul i64 %ncrem, 7
  %nrem7d = sdiv i64 %nrem7, 10
  %ncusable = add i64 %nc7, %nrem7d
  %enough = icmp sle i64 %need, %ncusable
  br i1 %enough, label %rehash, label %grow.nc
grow.nc:
  %ncbig = icmp sgt i64 %nc, 4611686018427387903
  br i1 %ncbig, label %oom, label %double
double:
  %nc2 = shl i64 %nc, 1
  br label %loop
rehash:
  call void @{p}_rehash(ptr %m, i64 %nc)
  br label %done
oom:
  call void @kat_llvm_panic(ptr @.kat.msg.oom)
  unreachable
done:
  ret void
}}

define void @{p}_shrinkToFit(ptr %m) {{
entry:
  %entriesp = getelementptr %kat.map, ptr %m, i32 0, i32 0
  %entries = load ptr, ptr %entriesp
  %lenp = getelementptr %kat.map, ptr %m, i32 0, i32 1
  %len = load i64, ptr %lenp
  %capp = getelementptr %kat.map, ptr %m, i32 0, i32 2
  %cap = load i64, ptr %capp
  %filledp = getelementptr %kat.map, ptr %m, i32 0, i32 3
  %filled = load i64, ptr %filledp
  %empty = icmp eq i64 %len, 0
  br i1 %empty, label %free, label %loop
free:
  call void @kat_llvm_drop_ptr(ptr %entries)
  store ptr null, ptr %entriesp
  store i64 0, ptr %capp
  store i64 0, ptr %filledp
  ret void
loop:
  %nc = phi i64 [16, %entry], [%nc2, %double]
  %nc10 = sdiv i64 %nc, 10
  %nc7 = mul i64 %nc10, 7
  %ncrem = srem i64 %nc, 10
  %nrem7 = mul i64 %ncrem, 7
  %nrem7d = sdiv i64 %nrem7, 10
  %ncusable = add i64 %nc7, %nrem7d
  %enough = icmp sle i64 %len, %ncusable
  br i1 %enough, label %check, label %double
double:
  %nc2 = shl i64 %nc, 1
  br label %loop
check:
  %samecap = icmp eq i64 %nc, %cap
  %notomb = icmp eq i64 %filled, %len
  %skip = and i1 %samecap, %notomb
  br i1 %skip, label %done, label %rehash
rehash:
  call void @{p}_rehash(ptr %m, i64 %nc)
  br label %done
done:
  ret void
}}

define void @{p}_set(ptr %m, {kir} %key, {vir} %val) {{
entry:
  %capp = getelementptr %kat.map, ptr %m, i32 0, i32 2
  %cap = load i64, ptr %capp
  %filledp = getelementptr %kat.map, ptr %m, i32 0, i32 3
  %filled = load i64, ptr %filledp
  %cap0 = icmp eq i64 %cap, 0
  %f1 = add i64 %filled, 1
  %lhs = mul i64 %f1, 10
  %rhs = mul i64 %cap, 7
  %loadgt = icmp sgt i64 %lhs, %rhs
  %needgrow = or i1 %cap0, %loadgt
  br i1 %needgrow, label %grow, label %slot
grow:
  call void @{p}_grow(ptr %m)
  br label %slot
slot:
{set_slot}
  %entriesp = getelementptr %kat.map, ptr %m, i32 0, i32 0
  %entries = load ptr, ptr %entriesp
  %e = getelementptr {entry}, ptr %entries, i64 %s
{set_used}
  br i1 %used, label %overwrite, label %insert
overwrite:
  ; Slice 20: overwriting drops the old value and the
  ; duplicate key argument, like C's coll set.
{overwrite_drops}  br label %store.val
insert:
{insert_ir}
  br label %store.val
store.val:
  %valp = getelementptr {entry}, ptr %e, i32 0, i32 1
  store {vir} %val, ptr %valp
  ret void
}}

define ptr @{p}_get_ptr(ptr %m, {kir} %key) {{
entry:
  %capp = getelementptr %kat.map, ptr %m, i32 0, i32 2
  %cap = load i64, ptr %capp
  %cap0 = icmp eq i64 %cap, 0
  br i1 %cap0, label %ret.null, label %find
find:
{slot_call}
  %entriesp = getelementptr %kat.map, ptr %m, i32 0, i32 0
  %entries = load ptr, ptr %entriesp
  %e = getelementptr {entry}, ptr %entries, i64 %s
{get_used}
  br i1 %used, label %val, label %ret.null
val:
  %valp = getelementptr {entry}, ptr %e, i32 0, i32 1
  ret ptr %valp
ret.null:
  ret ptr null
}}

define i1 @{p}_remove(ptr %m, {kir} %key) {{
entry:
  %capp = getelementptr %kat.map, ptr %m, i32 0, i32 2
  %cap = load i64, ptr %capp
  %cap0 = icmp eq i64 %cap, 0
  br i1 %cap0, label %ret.false, label %find
find:
{slot_call}
  %entriesp = getelementptr %kat.map, ptr %m, i32 0, i32 0
  %entries = load ptr, ptr %entriesp
  %e = getelementptr {entry}, ptr %entries, i64 %s
{remove_used}
  br i1 %used, label %do, label %ret.false
do:
  ; Slice 21: removed key/value drop in #strict; slice 90:
  ; key/value bytes zeroed so GC scanning the table does not
  ; retain them, tombstone state stays for probing.
{remove_drops}{remove_zero}{remove_state}
  %lenp = getelementptr %kat.map, ptr %m, i32 0, i32 1
  %len = load i64, ptr %lenp
  %len2 = sub i64 %len, 1
  store i64 %len2, ptr %lenp
  ret i1 true
ret.false:
  ret i1 false
}}

define void @{p}_clear(ptr %m) {{
entry:
  %entriesp = getelementptr %kat.map, ptr %m, i32 0, i32 0
  %entries = load ptr, ptr %entriesp
  %capp = getelementptr %kat.map, ptr %m, i32 0, i32 2
  %cap = load i64, ptr %capp
  %has = icmp ne ptr %entries, null
  br i1 %has, label %drop.loop, label %done
drop.loop:
  %ci = phi i64 [0, %entry], [%ci2, %drop.inc]
  %cgo = icmp slt i64 %ci, %cap
  br i1 %cgo, label %drop.body, label %zero
drop.body:
  %ce = getelementptr {entry}, ptr %entries, i64 %ci
{clear_used}
  br i1 %cused, label %drop.do, label %drop.inc
drop.do:
{clear_drops}  br label %drop.inc
drop.inc:
  %ci2 = add i64 %ci, 1
  br label %drop.loop
zero:
  %eszp = getelementptr {entry}, ptr null, i64 1
  %esz = ptrtoint ptr %eszp to i64
  %bytes = mul i64 %cap, %esz
  call ptr @memset(ptr %entries, i32 0, i64 %bytes)
  br label %done
done:
  %lenp = getelementptr %kat.map, ptr %m, i32 0, i32 1
  store i64 0, ptr %lenp
  %filledp = getelementptr %kat.map, ptr %m, i32 0, i32 3
  store i64 0, ptr %filledp
  ret void
}}
""".strip()

    def expr_type(self, fn, e):
        t = _base(e.get("type"))
        if t:
            return t
        k = e.get("k")
        if k == "int":
            return "i64"
        if k == "float":
            return "f64"
        if k == "bool":
            return "bool"
        if k in ("str", "interp"):
            return "str"
        if k == "ident":
            slot = fn.lookup(e["name"])
            if slot:
                return _base(slot[1])
        if k == "un":
            return "bool" if e["op"] == "!" else \
                self.expr_type(fn, e["e"])
        if k == "borrow":
            return self.expr_type(fn, e["e"])
        if k == "closure":
            return _base(e.get("type")) or "void"
        if k == "structlit":
            return e["name"]
        if k == "arraylit":
            return _base(e.get("type")) or "void"
        if k == "index":
            if e.get("type"):
                return _base(e["type"])
            base_t = self.expr_type(fn, e["e"])
            ap = _array_parts(base_t)
            if ap is not None:
                return ap[0]
            mp = _map_parts(e.get("indexOf")) or \
                _map_parts(base_t)
            if mp is not None:
                return mp[1]
            return _vec_elem(e.get("indexOf")) or \
                _vec_elem(base_t) or "void"
        if k == "field":
            base_t = _base(self.expr_type(fn, e["e"]))
            _, ftype = self.field_index(base_t, e["field"], e)
            return _base(ftype)
        if k == "matchexpr":
            return _base(e.get("type")) or self.expr_type(
                fn, e["arms"][0]["expr"])
        if k == "call":
            if e.get("method"):
                return _base(e.get("type")) or "void"
            if e.get("method_fn"):
                mname = e["method_fn"][0]
                if e.get("generic_fn"):
                    mname = _mono_name(e["generic_fn"],
                                       e["type_args"])
                decl = self.fns.get(mname)
                if decl is not None:
                    return _base(decl.get("ret") or "void")
            name = (e.get("fn") or {}).get("name")
            if e.get("generic_fn"):
                name = _mono_name(e["generic_fn"],
                                  e["type_args"])
            if name in self.fns:
                return _base(self.fns[name].get("ret") or "void")
            if name in ("len", "toI64", "gcCollect", "gcLive",
                        "gcCollections", "allocLive"):
                return "i64"
            if name in ("toF64", "sqrt", "floor", "ceil",
                        "round", "trunc", "gcPauseMaxMs",
                        "gcPauseAvgMs"):
                return "f64"
            if name == "strOf":
                return "str"
            if name in ("abs", "min", "max"):
                return _base(e.get("arg_type")) or "i64"
            return "void"
        raise LlvmUnsupported(f"cannot tell the type of this "
                              f"{k} in the LLVM backend yet",
                              e.get("line"))

    def coerce(self, fn, val, got, want, node=None):
        """Kat's one implicit conversion: i64 -> f64.
        str/Error/AnyError are the same char* in C and ptr
        here (slice 17), so conversions among them -- also
        nested, Result<i64, str> -> Result<i64, Error> --
        are identity."""
        if got == want or want is None:
            return val
        if got and want and re.sub(
                r"\b(Error|AnyError)\b", "str", got) == \
                re.sub(r"\b(Error|AnyError)\b", "str", want):
            return val
        if got == "i64" and want == "f64":
            t = fn.fresh()
            fn.emit(f"{t} = sitofp i64 {val} to double")
            return t
        raise LlvmUnsupported(f"conversion {got} -> {want} is "
                              f"not in the LLVM backend yet",
                              (node or {}).get("line"))

    # -- functions -----------------------------------------------
    def gen_fn(self, d):
        if d.get("extern"):
            # FFI: declare the C symbol (checker already
            # restricted params/ret to C-ABI scalars/str).
            symbol = d["extern"]
            ret_irt = self.ir_type(d.get("ret") or "void", d)
            param_irts = [self.ir_type(t, d)
                          for _, t in d.get("params", [])]
            sig = (ret_irt, tuple(param_irts))
            if symbol in _RUNTIME_SIGS:
                return ""  # call converts through runtime decl
            prev = self.declared_externs.get(symbol)
            if prev is not None:
                if prev != sig:
                    raise LlvmUnsupported(
                        f"extern symbol {symbol} declared with "
                        f"two signatures is not in the LLVM "
                        f"backend", d.get("line"))
                return ""
            self.declared_externs[symbol] = sig
            return (f"declare {ret_irt} @{symbol}"
                    f"({', '.join(param_irts)})")
        if d.get("type_params"):
            raise LlvmUnsupported(
                f"generic fn {d['name']} is not in the LLVM "
                f"backend yet", d.get("line"))
        # Slice 17: bang fns need no special signature --
        # the checker already rewrote ret to Result<T, E>
        # (Result<i64, E> for `! E`); bare return /
        # fallthrough / return-x wrapping live in the
        # return statement and the fallthrough below.
        fn = _Fn(self, d)
        params = []
        for name, t in d.get("params", []):
            irt = "ptr" if _is_ref_scalar(t) \
                else self.ir_type(t, d)
            params.append((name, t, irt))
        sig = ", ".join(f"{irt} %arg.{name}"
                        for name, _, irt in params)
        ret_irt = "ptr" if _is_ref_scalar(fn.ret_raw) \
            else self.ir_type(fn.ret, d)
        # Slice 19: kat_fn_main must not inline into @main --
        # the GC stack scan stops at the @main frame that
        # captured the stack top, so main's locals have to
        # live in a frame below it.
        noinline = " noinline" if d["name"] == "main" else ""
        fn.lines.append(f"define {ret_irt} "
                        f"@kat_fn_{d['name']}({sig}){noinline} {{")
        fn.block("entry")
        for name, t, irt in params:
            slot = f"%v.{name}.{fn.tmp + 1}"
            fn.tmp += 1
            fn.emit(f"{slot} = alloca {irt}")
            fn.emit(f"store {irt} %arg.{name}, ptr {slot}")
            fn.scopes[0][name] = (slot, t)
            self.register_drop(fn, name, t, slot)
        self.gen_block(fn, d["body"])
        if not fn.terminated:
            self._emit_drops(fn, fn.drop_base)
        if not fn.terminated:
            if fn.ret == "void":
                fn.emit("ret void")
            elif _is_ref_scalar(fn.ret_raw):
                fn.emit("ret ptr null")
            elif d.get("bang"):
                # Slice 17: fallthrough is Ok(zero) like C;
                # zeroinitializer would be Err(zero) here
                # (tag true = Ok in this backend).
                val = self.make_tagged(fn, fn.ret, "true",
                                       [], d)
                fn.emit(f"ret {self.ir_type(fn.ret)} {val}")
            else:
                fn.emit(f"ret {self.ir_type(fn.ret)} "
                        f"{self.default_val(fn.ret)}")
        fn.lines.append("}")
        return fn.render()

    # -- closures (slice 9) --------------------------------------
    def _env_ir_name(self, node):
        return f"%kat.env.{node['_llvm_id']}"

    def _capture_borrow_dest(self, cap):
        """Borrow capture whose env slot holds the captured
        place's address (owned aggregate, &mut str): inside
        the body the name aliases that place, like C's
        (*env->field). str and &mut T captures instead hold
        the pointer value itself in the env slot."""
        return cap["mode"] == "borrow" and \
            cap["type"] != "str" and \
            not _is_ref_scalar(cap["type"])

    def _capture_field_irt(self, cap, node=None):
        if cap["mode"] == "borrow":
            return "ptr"
        return self.field_ir_type(cap["type"], node)

    def droppable_capture(self, cap):
        """Capture the env owns: moved-in owned values and
        copied refcounted fn values. Borrow captures belong
        to the lender (C's droppable_capture)."""
        return cap["mode"] != "borrow" and \
            self.needs_drop(cap["type"])

    def _capture_live_index(self, node, cap):
        caps = node.get("captures") or []
        ordinal = [c for c in caps
                   if self.droppable_capture(c)].index(cap)
        return len(caps) + ordinal

    def _closure_env_defs(self):
        lines = []
        for node in self.closures:
            caps = node.get("captures") or []
            field_irts = [self._capture_field_irt(cap, node)
                          for cap in caps]
            # Live flags after the captures: body clears one
            # where a move out is evaluated; the destructor
            # drops whatever is still live at last-copy death.
            field_irts += ["i1" for cap in caps
                           if self.droppable_capture(cap)]
            fields = ", ".join(field_irts) or "i8"
            lines.append(f"{self._env_ir_name(node)} = "
                         f"type {{ {fields} }}")
            if node.get("parallel"):
                elem = node["param_types"][0]
                lines.append(
                    f"%kat.par.{node['_llvm_id']} = type "
                    f"{{ ptr, "
                    f"{self.field_ir_type(elem, node)}, ptr }}")
        if lines:
            lines.append("")
        return lines

    def gen_closure(self, node):
        ret = node.get("ret_type") or "void"
        params = [(name, pt) for (name, _t, _sp), pt in
                  zip(node.get("params", []),
                      node.get("param_types", []))]
        fn = _Fn(self, {"name": "closure", "ret": ret})
        sig = ["ptr %arg.env"]
        for name, pt in params:
            irt = "ptr" if _is_ref_scalar(pt) \
                else self.ir_type(pt, node)
            sig.append(f"{irt} %arg.{name}")
        ret_irt = "ptr" if _is_ref_scalar(ret) \
            else self.ir_type(ret, node)
        fn.lines.append(
            f"define {ret_irt} "
            f"@kat_llvm_closure_{node['_llvm_id']}"
            f"({', '.join(sig)}) {{")
        fn.block("entry")
        for name, pt in params:
            irt = "ptr" if _is_ref_scalar(pt) \
                else self.ir_type(pt, node)
            fn.tmp += 1
            slot = f"%v.{name}.{fn.tmp}"
            fn.emit(f"{slot} = alloca {irt}")
            fn.emit(f"store {irt} %arg.{name}, ptr {slot}")
            fn.scopes[0][name] = (slot, pt)
            self.register_drop(fn, name, pt, slot)
        for i, cap in enumerate(node.get("captures") or []):
            # Validate the captured type even when the env
            # slot is a bare pointer (borrow capture).
            self.ir_type(_base(cap["type"]), node)
            field = fn.fresh()
            fn.emit(f"{field} = getelementptr "
                    f"{self._env_ir_name(node)}, ptr %arg.env, "
                    f"i32 0, i32 {i}")
            if self._capture_borrow_dest(cap):
                dest = fn.fresh()
                fn.emit(f"{dest} = load ptr, ptr {field}")
                fn.scopes[0][cap["name"]] = (dest, cap["type"])
            else:
                fn.scopes[0][cap["name"]] = (field, cap["type"])
            if self.drop_enabled() and \
                    self.droppable_capture(cap):
                self.drop_types.add(_base(cap["type"]))
                live = fn.fresh()
                fn.emit(f"{live} = getelementptr "
                        f"{self._env_ir_name(node)}, "
                        f"ptr %arg.env, i32 0, i32 "
                        f"{self._capture_live_index(node, cap)}")
                fn.env_drops.append(
                    (cap["name"], _base(cap["type"]),
                     field, live))
        if node.get("expr") is not None:
            fn.scopes.append({})
            fn.defer_scopes.append([False, None, [], []])
            e = node["expr"]
            if ret == "void":
                val = self.gen_expr(fn, e)
                if not fn.terminated and \
                        self.is_fresh_owned(fn, e):
                    self.emit_drop_value(
                        fn, self.expr_type(fn, e), val)
                self.gen_pending_defers(fn)
                if not fn.terminated:
                    fn.emit("ret void")
            elif _is_ref_scalar(ret):
                val = self.gen_borrow_ptr(fn, e)
                self.gen_pending_defers(fn)
                if not fn.terminated:
                    fn.emit(f"ret ptr {val}")
            else:
                val = self.gen_value_as(fn, e, _base(ret))
                val = self.coerce(fn, val,
                                  self.expr_type(fn, e),
                                  _base(ret), node)
                self.gen_pending_defers(fn)
                if not fn.terminated:
                    fn.emit(f"ret {ret_irt} {val}")
            fn.defer_scopes.pop()
            fn.scopes.pop()
            fn.terminated = True
        else:
            self.gen_block(fn, node["body"])
            if not fn.terminated:
                self._emit_drops(fn, fn.drop_base)
            if not fn.terminated:
                if ret == "void":
                    fn.emit("ret void")
                elif _is_ref_scalar(ret):
                    fn.emit("ret ptr null")
                else:
                    fn.emit(f"ret {ret_irt} "
                            f"{self.default_val(ret)}")
        fn.lines.append("}")
        return fn.render()

    def gen_env_drop(self, node):
        """Env destructor (slice 25): registered with
        kat_llvm_set_drop at env allocation, run by the
        registry when the env refcount reaches zero. Drops
        owned captures still live (not moved out of the
        body); borrow captures are the lender's."""
        caps = [(i, c) for i, c in
                enumerate(node.get("captures") or [])
                if self.droppable_capture(c)]
        if not caps:
            return None
        fn = _Fn(self, {"name": "envdrop", "ret": "void"})
        fn.lines.append(
            f"define void "
            f"@kat_llvm_env_drop_{node['_llvm_id']}"
            f"(ptr %arg.env) {{")
        fn.block("entry")
        entries = []
        for i, cap in caps:
            field = fn.fresh()
            fn.emit(f"{field} = getelementptr "
                    f"{self._env_ir_name(node)}, "
                    f"ptr %arg.env, i32 0, i32 {i}")
            live = fn.fresh()
            fn.emit(f"{live} = getelementptr "
                    f"{self._env_ir_name(node)}, "
                    f"ptr %arg.env, i32 0, i32 "
                    f"{self._capture_live_index(node, cap)}")
            entries.append((cap["name"], _base(cap["type"]),
                            field, live))
            self.drop_types.add(_base(cap["type"]))
        self._emit_drops(fn, entries)
        if not fn.terminated:
            fn.emit("ret void")
        fn.lines.append("}")
        return fn.render()

    def gen_fn_value(self, name):
        """Named fn used as a closure value: env-ignoring
        wrapper with the closure calling convention."""
        decl = self.fns.get(name)
        if decl is None or decl.get("type_params"):
            raise LlvmUnsupported(
                f"fn {name} as a value is not in the LLVM "
                f"backend yet (slice 9: plain named fns)",
                (decl or {}).get("line"))
        ret = decl.get("ret") or "void"
        fn = _Fn(self, decl)
        sig = ["ptr %arg.env"]
        for pname, pt in decl.get("params", []):
            irt = "ptr" if _is_ref_scalar(pt) \
                else self.ir_type(pt, decl)
            sig.append(f"{irt} %arg.{pname}")
        ret_irt = "ptr" if _is_ref_scalar(ret) \
            else self.ir_type(_base(ret), decl)
        fn.lines.append(f"define {ret_irt} "
                        f"@kat_llvm_fnvalue_{name}"
                        f"({', '.join(sig)}) {{")
        fn.block("entry")
        args = []
        for pname, pt in decl.get("params", []):
            irt = "ptr" if _is_ref_scalar(pt) \
                else self.ir_type(pt, decl)
            fn.tmp += 1
            slot = f"%v.{pname}.{fn.tmp}"
            fn.emit(f"{slot} = alloca {irt}")
            fn.emit(f"store {irt} %arg.{pname}, ptr {slot}")
            fn.scopes[0][pname] = (slot, pt)
            args.append({"k": "ident", "name": pname,
                         "type": pt, "line": decl.get("line")})
        val = self.emit_call(fn, {"line": decl.get("line")},
                             name, decl, args)
        if _base(ret) == "void":
            fn.emit("ret void")
        else:
            fn.emit(f"ret {ret_irt} {val}")
        fn.lines.append("}")
        return fn.render()

    def gen_closure_value(self, fn, e):
        caps = e.get("captures") or []
        if not caps:
            env = "null"
        else:
            env_t = self._env_ir_name(e)
            gp = fn.fresh()
            fn.emit(f"{gp} = getelementptr {env_t}, ptr null, "
                    f"i64 1")
            size = fn.fresh()
            fn.emit(f"{size} = ptrtoint ptr {gp} to i64")
            env = fn.fresh()
            fn.emit(f"{env} = call ptr @kat_gc_malloc(i64 {size})")
            null = fn.fresh()
            fn.emit(f"{null} = icmp eq ptr {env}, null")
            bad_l = fn.fresh_label("env.oom")
            ok_l = fn.fresh_label("env.ok")
            fn.emit(f"br i1 {null}, label %{bad_l}, "
                    f"label %{ok_l}")
            fn.terminated = True
            fn.block(bad_l)
            fn.emit("call void @kat_llvm_panic"
                    "(ptr @.kat.msg.oom)")
            fn.emit("unreachable")
            fn.terminated = True
            fn.block(ok_l)
            for i, cap in enumerate(caps):
                slot = fn.lookup(cap["name"])
                if slot is None:
                    raise LlvmUnsupported(
                        f"capturing {cap['name']} is not in "
                        f"the LLVM backend yet (globals/"
                        f"constants: later slice)",
                        e.get("line"))
                ident = {"k": "ident", "name": cap["name"],
                         "type": cap["type"],
                         "line": e.get("line")}
                if self._capture_borrow_dest(cap):
                    val = self.gen_place(fn, ident)[0]
                    irt = "ptr"
                elif _is_ref_scalar(cap["type"]):
                    val = fn.fresh()
                    fn.emit(f"{val} = load ptr, ptr {slot[0]}")
                    irt = "ptr"
                else:
                    val = self.gen_expr(fn, ident)
                    irt = self._capture_field_irt(cap, e)
                field = fn.fresh()
                fn.emit(f"{field} = getelementptr {env_t}, "
                        f"ptr {env}, i32 0, i32 {i}")
                fn.emit(f"store {irt} {val}, ptr {field}")
                if cap["mode"] == "copy":
                    # Retain the copied fn env; this env's
                    # destructor drops the copy.
                    self.emit_retain_value(
                        fn, cap["type"], val)
                if self.droppable_capture(cap):
                    live = fn.fresh()
                    fn.emit(f"{live} = getelementptr {env_t}, "
                            f"ptr {env}, i32 0, i32 "
                            f"{self._capture_live_index(e, cap)}")
                    fn.emit(f"store i1 true, ptr {live}")
                if cap["mode"] == "move":
                    self.mark_moved(fn, cap["name"], slot[0])
            if any(self.droppable_capture(c) for c in caps):
                fn.emit(f"call void @kat_llvm_set_drop"
                        f"(ptr {env}, ptr "
                        f"@kat_llvm_env_drop_{e['_llvm_id']})")
        out = fn.fresh()
        fn.emit(f"{out} = insertvalue {{ ptr, ptr }} "
                f"zeroinitializer, ptr "
                f"@kat_llvm_closure_{e['_llvm_id']}, 0")
        out2 = fn.fresh()
        fn.emit(f"{out2} = insertvalue {{ ptr, ptr }} {out}, "
                f"ptr {env}, 1")
        if caps and e.get("scoped") and self.drop_enabled():
            # Slice 26: scoped closure literal (combinator /
            # lock argument), invoked synchronously, never
            # stored, nobody binds it -- spill to a statement
            # temp so the env drops at statement end / abrupt
            # exit (while-condition temps drop per iteration
            # in gen_while), like C's late-init temp.
            self.track_temp(fn, e["type"], out2)
        return out2

    def call_closure_val(self, fn, cl_val, cl_type, args,
                         node=None):
        """Indirect call through a {fn, env} value; args are
        (irt, value) pairs already evaluated in order."""
        fp = _fn_type_parts(cl_type)
        if fp is None:
            raise LlvmUnsupported(
                f"calling a {cl_type} value is not in the "
                f"LLVM backend yet (slice 9: closures)",
                (node or {}).get("line"))
        ret = fp[1]
        ret_irt = "ptr" if _is_ref_scalar(ret) \
            else self.ir_type(ret, node)
        fptr = fn.fresh()
        fn.emit(f"{fptr} = extractvalue {{ ptr, ptr }} "
                f"{cl_val}, 0")
        env = fn.fresh()
        fn.emit(f"{env} = extractvalue {{ ptr, ptr }} "
                f"{cl_val}, 1")
        vals = [f"ptr {env}"] + [f"{irt} {v}"
                                 for irt, v in args]
        call = f"call {ret_irt} {fptr}({', '.join(vals)})"
        if ret == "void":
            fn.emit(call)
            return "0"
        out = fn.fresh()
        fn.emit(f"{out} = {call}")
        return out

    def _closure_arg(self, fn, arg, pt, node=None):
        if _is_ref_scalar(pt):
            return "ptr", self.gen_borrow_ptr(fn, arg)
        val = self.gen_value_as(fn, arg, _base(pt))
        if pt == "&str" and self.is_fresh_owned(fn, arg):
            self.track_temp(fn, "str", val)
        val = self.coerce(fn, val, self.expr_type(fn, arg),
                          _base(pt), node)
        return self.ir_type(pt, node), val

    def gen_closure_call(self, fn, e):
        # Callee first, then arguments left to right, like C.
        cl_type = e["closure_call"]
        cl_val = self.gen_expr(fn, e["fn"])
        params, _ret = _fn_type_parts(cl_type)
        args = [self._closure_arg(fn, arg, pt, e)
                for arg, pt in zip(e.get("args", []), params)]
        return self.call_closure_val(fn, cl_val, cl_type,
                                     args, e)

    # -- statements ----------------------------------------------
    def gen_block(self, fn, block, is_loop=False, label=None,
                  extra_drops=()):
        if is_loop:
            fn.loop_temp_marks.append(len(fn.live_temps))
        fn.scopes.append({})
        fn.defer_scopes.append(
            [is_loop, label, [], list(extra_drops)])
        for s in block.get("stmts", []):
            if fn.terminated:
                break
            self.gen_stmt(fn, s)
        if not fn.terminated:
            # Fallthrough exit: this scope's defers, LIFO,
            # then its drops (C's order: a defer may still
            # read the locals it was written beside).
            # (Abrupt exits already emitted them at the
            # return/break/continue point.)
            self._emit_defers(fn, fn.defer_scopes[-1])
            if not fn.terminated:
                self._emit_drops(fn, fn.defer_scopes[-1][3])
        fn.defer_scopes.pop()
        fn.scopes.pop()
        if is_loop:
            fn.loop_temp_marks.pop()

    def _emit_defers(self, fn, scope):
        # Generate against the scopes visible where each defer
        # was written, not where it is emitted: a return/break
        # inside a shadowing inner block must not rebind names.
        # Reads are by reference (slots), so values are those
        # at scope exit, like C. The draining mark stops a
        # nested early exit inside a deferred statement from
        # re-running this scope (double-run / infinite codegen).
        if id(scope) in fn.draining:
            return
        fn.draining.add(id(scope))
        try:
            for stmt, scopes in reversed(scope[2]):
                if fn.terminated:
                    break
                saved, fn.scopes = fn.scopes, \
                    [dict(sc) for sc in scopes]
                try:
                    self.gen_stmt(fn, stmt)
                finally:
                    fn.scopes = saved
        finally:
            fn.draining.discard(id(scope))

    def gen_pending_defers(self, fn, upto_loop=False,
                           upto_label=None):
        """Defers for scopes being exited, innermost first,
        LIFO within each. upto_loop stops after (and includes)
        the nearest loop scope -- break/continue; upto_label
        stops after the named loop's scope, so a labeled
        break/continue runs every defer it jumps over."""
        # Borrowed fresh temps die on every abrupt exit too
        # (return/break/continue/?/else-fail), before defers,
        # like C. Entries stay listed; the live flag makes a
        # second drop a no-op and the statement wrapper that
        # owns the snapshot truncates the list.
        if fn.live_temps and not fn.terminated:
            if upto_loop or upto_label:
                mark = fn.loop_temp_marks[-1] \
                    if fn.loop_temp_marks else 0
                self._emit_drops(fn, fn.live_temps[mark:])
            else:
                self._emit_drops(fn, fn.live_temps)
        for idx in range(len(fn.defer_scopes) - 1, -1, -1):
            scope = fn.defer_scopes[idx]
            is_loop, label = scope[0], scope[1]
            self._emit_defers(fn, scope)
            if fn.terminated:
                return
            self._emit_drops(fn, scope[3])
            if fn.terminated:
                return
            if upto_label is not None and label == upto_label:
                return
            if upto_loop and is_loop:
                return
        # Full fn exit (return / ? / else fail): params drop
        # last, after every block scope.
        if upto_label is None and not upto_loop:
            self._emit_drops(fn, fn.drop_base)

    def gen_stmt(self, fn, s):
        # Statement temps (slice 22): borrowed fresh values
        # created while generating this statement drop when
        # it ends. Nested statements flush only their own
        # (snapshot), so a temp borrowed by an outer
        # condition/iterable survives the inner statements
        # and dies with the outer one. Abrupt exits drop
        # them in gen_pending_defers instead.
        before = len(fn.live_temps)
        try:
            self.gen_stmt_inner(fn, s)
        finally:
            temps = fn.live_temps[before:]
            del fn.live_temps[before:]
            if temps and not fn.terminated:
                self._emit_drops(fn, temps)

    def gen_stmt_inner(self, fn, s):
        k = s.get("k")
        if k == "block":
            self.gen_block(fn, s)
        elif k == "decl":
            self.gen_decl(fn, s)
        elif k == "assign":
            self.gen_assign(fn, s)
        elif k == "exprstmt":
            val = self.gen_expr(fn, s["expr"])
            if not fn.terminated and \
                    self.is_fresh_owned(fn, s["expr"]):
                # Discarded fresh owned value drops now
                # (make(); v.map(...); "a" + "b"), like C.
                # A bare ident/field/index reads through its
                # owner and drops with the owner instead.
                self.emit_drop_value(
                    fn, self.expr_type(fn, s["expr"]), val)
        elif k == "return":
            # Return value computed first, then every scope's
            # defers run innermost-first, then ret -- like C
            # (defer x = 99 does not change `return x`).
            e = s.get("expr")
            if s.get("bang_return") or \
                    (e is None and fn.ret != "void"):
                # Slice 17: bare return in a fallible fn is
                # Ok(zero) -- zeroinitializer of Result<T, E>
                # is tag=true... no: tag i1 false is Err in
                # C's layout but true=Ok here, so build the
                # Ok explicitly (payload zero like C's
                # .v.kat_v_Ok = 0).
                val = self.make_tagged(fn, fn.ret, "true",
                                       [], s)
                self.gen_pending_defers(fn)
                if not fn.terminated:
                    fn.emit(f"ret {self.ir_type(fn.ret, s)} "
                            f"{val}")
            elif s.get("wrap_ok"):
                # Slice 17: `return x` in a fallible fn wraps
                # Ok(x); the checker proved x : T and stamped
                # wrap_ok = Result<T, E> (substituted through
                # generic clones).
                ok_t = _result_parts(s["wrap_ok"])[0]
                val = self.gen_value_as(fn, e, ok_t)
                val = self.coerce(fn, val,
                                  self.expr_type(fn, e),
                                  ok_t, s)
                val = self.make_tagged(
                    fn, s["wrap_ok"], "true",
                    [(1, ok_t, val)], s)
                self.gen_pending_defers(fn)
                if not fn.terminated:
                    fn.emit(f"ret "
                            f"{self.ir_type(s['wrap_ok'], s)} "
                            f"{val}")
            elif e is None or fn.ret == "void":
                if e is not None:
                    self.gen_expr(fn, e)
                self.gen_pending_defers(fn)
                if not fn.terminated:
                    fn.emit("ret void")
            elif _is_ref_scalar(fn.ret_raw):
                val = self.gen_borrow_ptr(fn, e)
                self.gen_pending_defers(fn)
                if not fn.terminated:
                    fn.emit(f"ret ptr {val}")
            else:
                val = self.gen_value_as(fn, e, fn.ret)
                val = self.coerce(fn, val,
                                  self.expr_type(fn, e),
                                  fn.ret, s)
                self.gen_pending_defers(fn)
                if not fn.terminated:
                    fn.emit(f"ret {self.ir_type(fn.ret, s)} "
                            f"{val}")
            fn.terminated = True
        elif k == "if":
            self.gen_if(fn, s)
        elif k == "while":
            self.gen_while(fn, s)
        elif k == "for":
            self.gen_for(fn, s)
        elif k == "foreach":
            self.gen_foreach(fn, s)
        elif k == "spawn":
            self.gen_spawn(fn, s)
        elif k == "parallel_for":
            self.gen_parallel_for(fn, s)
        elif k == "select":
            self.gen_select(fn, s)
        elif k == "match":
            self.gen_match(fn, s)
        elif k == "defer":
            if not fn.defer_scopes:
                raise LlvmUnsupported(
                    "defer outside a block is not in the LLVM "
                    "backend yet", s.get("line"))
            fn.defer_scopes[-1][2].append(
                (s["stmt"], [dict(sc) for sc in fn.scopes]))
        elif k in ("break", "continue"):
            if not fn.loops:
                raise LlvmUnsupported(f"{k} outside a loop",
                                      s.get("line"))
            label = s.get("label")
            if label:
                target = next(
                    (lp for lp in reversed(fn.loops)
                     if lp[2] == label), None)
                if target is None:
                    raise LlvmUnsupported(
                        f"{k} {label} with no enclosing loop "
                        f"labeled {label}", s.get("line"))
                self.gen_pending_defers(fn, upto_label=label)
            else:
                target = fn.loops[-1]
                self.gen_pending_defers(fn, upto_loop=True)
            fn.branch(target[0 if k == "break" else 1])
        elif k == "incdec":
            self.gen_incdec(fn, s)
        else:
            raise LlvmUnsupported(
                f"{k} statements are not in the LLVM backend "
                f"yet (slices 1-68: functions/structs/Vec/"
                f"[T; N]/Option/Result/Map/enums/match/defer/"
                f"closures/threads)",
                s.get("line"))

    def gen_decl(self, fn, s):
        init = s.get("init")
        t = s.get("type")
        if t is None and init is not None:
            # Inferred &T binding (val r = xs.get(0)): keep the
            # borrow, expr_type alone would strip it to T and
            # register a drop for the lender's value (&str
            # included: _is_ref_scalar excludes it, but a &str
            # view owns nothing either).
            it = init.get("type")
            t = it if it and it.startswith("&") \
                else self.expr_type(fn, init)
        if t is None:
            raise LlvmUnsupported("untyped declaration without "
                                  "an initializer", s.get("line"))
        irt = "ptr" if _is_ref_scalar(t) else self.ir_type(t, s)
        fn.tmp += 1
        slot = f"%v.{s['name']}.{fn.tmp}"
        fn.emit(f"{slot} = alloca {irt}")
        fn.scopes[-1][s["name"]] = (slot, t)
        if init is not None:
            if _is_ref_scalar(t):
                val = self.gen_borrow_ptr(fn, init)
            else:
                val = self.gen_value_as(fn, init, _base(t))
                val = self.coerce(fn, val,
                                  self.expr_type(fn, init),
                                  _base(t), s)
            fn.emit(f"store {irt} {val}, ptr {slot}")
        else:
            fn.emit(f"store {irt} {self.default_val(t)}, "
                    f"ptr {slot}")
        if not _is_ref_scalar(t):
            self.register_drop(fn, s["name"], t, slot)

    def _expr_is_ref(self, e):
        """True when e's value is a &T/&mut T pointer (T != str):
        the checker stamps that type on borrows, &T idents and
        view-returning calls (Vec/Map get, &T-returning fns)."""
        return _is_ref_scalar(e.get("type"))

    def _assign_rebinds_ref(self, fn, s):
        target = s["target"]
        if target.get("k") != "ident":
            return False
        slot = fn.lookup(target["name"])
        if slot is None or not _is_ref_scalar(slot[1]):
            return False
        e = s["expr"]
        if e.get("k") == "borrow":
            return True
        if _is_ref_scalar(e.get("type")):
            return True
        if e.get("k") == "ident":
            src = fn.lookup(e["name"])
            return bool(src and _is_ref_scalar(src[1]))
        return False

    def gen_assign(self, fn, s):
        target = s["target"]
        if target.get("k") not in ("ident", "field", "index"):
            raise LlvmUnsupported(
                "assignment to this place is not in the LLVM "
                "backend yet (slices 1-68)", s.get("line"))
        op = s.get("op") or "="
        mp = _map_parts(target.get("indexOf"))
        if mp is not None:
            # m[k] = v is Map.set (insert/update), not a store
            # through a place: the key may not exist yet.
            map_ptr, _ = self.gen_place(fn, target["e"])
            if op == "=":
                key = self.gen_value_as(fn, target["idx"], mp[0])
                key = self.coerce(fn, key,
                                  self.expr_type(fn, target["idx"]),
                                  mp[0], s)
            else:
                # Borrowed probe key (slice 55): a fresh owned
                # one drops at statement end; only a clone is
                # inserted when the key is missing.
                key = self.probe_key(fn, target["idx"], mp[0], s)
            val = self.gen_value_as(fn, s["expr"], mp[1])
            val = self.coerce(fn, val,
                              self.expr_type(fn, s["expr"]),
                              mp[1], s)
            if op == "+=" and mp[1] == "str" and \
                    self.is_fresh_owned(fn, s["expr"]):
                self.track_temp(fn, "str", val)
            info = self.map_info(target["indexOf"], s)
            if op == "=":
                fn.emit(f"call void @{info['prefix']}_set"
                        f"(ptr {map_ptr}, "
                        f"{self.ir_type(mp[0], s)} {key}, "
                        f"{self.ir_type(mp[1], s)} {val})")
                return
            # Slice 55: m[k] op= v, mirroring C: key borrowed,
            # present value updates in place, missing key
            # inserts clone(key) starting from the zero value.
            # Receiver/key/RHS already evaluated once, in order.
            ptr = self.map_get_ptr(fn, map_ptr,
                                   target["indexOf"], key, s)
            missing = fn.fresh()
            fn.emit(f"{missing} = icmp eq ptr {ptr}, null")
            miss_l = fn.fresh_label("map.compound.missing")
            hit_l = fn.fresh_label("map.compound.hit")
            end_l = fn.fresh_label("map.compound.end")
            fn.emit(f"br i1 {missing}, label %{miss_l}, "
                    f"label %{hit_l}")
            fn.terminated = True
            fn.block(hit_l)
            cur = fn.fresh()
            fn.emit(f"{cur} = load {self.ir_type(mp[1], s)}, "
                    f"ptr {ptr}")
            new = self.binop(fn, op[:-1], cur, val, mp[1],
                             mp[1], s)
            fn.emit(f"store {self.ir_type(mp[1], s)} {new}, "
                    f"ptr {ptr}")
            if op == "+=" and mp[1] == "str":
                self.emit_drop_value(fn, "str", cur)
            fn.branch(end_l)
            fn.block(miss_l)
            zero = (self.str_const("") if mp[1] == "str"
                    else self.default_val(mp[1]))
            new = self.binop(fn, op[:-1], zero, val, mp[1],
                             mp[1], s)
            ckey = self.emit_clone_value(fn, mp[0], key, s)
            fn.emit(f"call void @{info['prefix']}_set"
                    f"(ptr {map_ptr}, "
                    f"{self.ir_type(mp[0], s)} {ckey}, "
                    f"{self.ir_type(mp[1], s)} {new})")
            fn.branch(end_l)
            fn.block(end_l)
            return
        if op == "=" and self._assign_rebinds_ref(fn, s):
            # r = xs.get(1) / r = m.get(k): rebind the &T slot
            # itself, do not store through the old view.
            slot = fn.lookup(target["name"])[0]
            val = self.gen_borrow_ptr(fn, s["expr"])
            fn.emit(f"store ptr {val}, ptr {slot}")
            return
        if op == "=" and target.get("k") == "field" and \
                (s["expr"].get("k") == "borrow"
                 or _is_ref_scalar(s["expr"].get("type"))):
            base_t = _base(self.expr_type(fn, target["e"]))
            if base_t in self.structs:
                idx, ftype = self.field_index(
                    base_t, target["field"], s)
                if _is_ref_scalar(ftype):
                    base_ptr, _ = self.gen_place(fn, target["e"])
                    slot = fn.fresh()
                    fn.emit(f"{slot} = getelementptr "
                            f"{self.ir_type(base_t, s)}, "
                            f"ptr {base_ptr}, i32 0, i32 {idx}")
                    val = self.gen_borrow_ptr(fn, s["expr"])
                    fn.emit(f"store ptr {val}, ptr {slot}")
                    return
        if op == "=" and target.get("k") == "index" and \
                (s["expr"].get("k") == "borrow"
                 or _is_ref_scalar(s["expr"].get("type"))):
            ap = _array_parts(self.expr_type(fn, target["e"]))
            if ap is not None and _is_ref_scalar(ap[0]):
                arr_ptr, _ = self.gen_place(fn, target["e"])
                idx = self.gen_expr(fn, target["idx"])
                size = self.elem_size(fn, ap[0], s)
                slot = fn.fresh()
                fn.emit(f"{slot} = call ptr "
                        f"@kat_llvm_array_at(ptr {arr_ptr}, "
                        f"i64 {idx}, i64 {ap[1]}, i64 {size}, "
                        f"{self.loc_args(target)})")
                val = self.gen_borrow_ptr(fn, s["expr"])
                fn.emit(f"store ptr {val}, ptr {slot}")
                return
        ptr, t = self.gen_place(fn, target)
        raw_t = t
        t = _base(t)
        irt = self.ir_type(t, s)
        if op == "=":
            self_assign0 = (
                target.get("k") == "ident"
                and s["expr"].get("k") == "ident"
                and s["expr"].get("name") == target.get("name"))
            val = (self.gen_expr(fn, s["expr"]) if self_assign0
                   else self.gen_value_as(fn, s["expr"], t))
            val = self.coerce(fn, val,
                              self.expr_type(fn, s["expr"]), t, s)
            # Overwrite drops the old value first (C's rule),
            # except writing through a &mut place (the owner
            # still drops it) and self-assignment (the value
            # being stored IS the old value). A conditionally
            # moved ident target drops only when still live.
            self_assign = (
                target.get("k") == "ident"
                and s["expr"].get("k") == "ident"
                and s["expr"].get("name") == target.get("name"))
            root_ref = target.get("k") in ("field", "index") \
                and str(self.expr_type(fn, target["e"])) \
                .startswith("&")
            if self.needs_drop(t) and not self_assign \
                    and not root_ref \
                    and not str(raw_t).startswith("&"):
                old = fn.fresh()
                fn.emit(f"{old} = load {irt}, ptr {ptr}")
                entry = self._drop_entry_for(
                    fn, target.get("name"), ptr) \
                    if target.get("k") == "ident" else None
                if entry is not None:
                    live = fn.fresh()
                    fn.emit(f"{live} = load i1, ptr {entry[3]}")
                    drop_l = fn.fresh_label("assign.drop")
                    end_l = fn.fresh_label("assign.drop.end")
                    fn.emit(f"br i1 {live}, label %{drop_l}, "
                            f"label %{end_l}")
                    fn.terminated = True
                    fn.block(drop_l)
                    self.emit_drop_value(fn, t, old)
                    fn.branch(end_l)
                    fn.block(end_l)
                else:
                    self.emit_drop_value(fn, t, old)
            fn.emit(f"store {irt} {val}, ptr {ptr}")
            if target.get("k") == "ident":
                entry = self._drop_entry_for(
                    fn, target["name"], ptr)
                if entry is not None:
                    fn.emit(f"store i1 true, ptr {entry[3]}")
            return
        cur = fn.fresh()
        fn.emit(f"{cur} = load {irt}, ptr {ptr}")
        rhs = self.gen_expr(fn, s["expr"])
        rhs = self.coerce(fn, rhs,
                          self.expr_type(fn, s["expr"]), t, s)
        if op == "+=" and t == "str" and \
                self.is_fresh_owned(fn, s["expr"]):
            # Slice 55: a fresh RHS string is only borrowed by
            # the concat; drop it at statement end like C
            # (s += "y" + "" leaked one alloc per iteration).
            self.track_temp(fn, "str", rhs)
        val = self.binop(fn, op[:-1], cur, rhs, t, t, s)
        fn.emit(f"store {irt} {val}, ptr {ptr}")
        if op == "+=" and t == "str":
            # s += t built a fresh string; the old one drops
            # (registry-safe: a literal old value is a no-op).
            self.emit_drop_value(fn, "str", cur)

    def gen_incdec(self, fn, s):
        e = s["e"]
        if e.get("k") not in ("ident", "field", "index"):
            raise LlvmUnsupported(
                "++/-- on this place is not in the LLVM "
                "backend yet", s.get("line"))
        ptr, t = self.gen_place(fn, e)
        if _base(t) != "i64":
            raise LlvmUnsupported("++/-- needs an i64 place "
                                  "in the LLVM backend",
                                  s.get("line"))
        cur = fn.fresh()
        fn.emit(f"{cur} = load i64, ptr {ptr}")
        nxt = fn.fresh()
        ins = "add" if s["op"] == "++" else "sub"
        fn.emit(f"{nxt} = {ins} i64 {cur}, 1")
        fn.emit(f"store i64 {nxt}, ptr {ptr}")

    def gen_if(self, fn, s):
        cond = self.gen_expr(fn, s["cond"])
        then_l = fn.fresh_label("if.then")
        else_l = fn.fresh_label("if.else")
        end_l = fn.fresh_label("if.end")
        has_else = s.get("else") is not None
        fn.emit(f"br i1 {cond}, label %{then_l}, "
                f"label %{else_l if has_else else end_l}")
        fn.terminated = True
        fn.block(then_l)
        self.gen_block(fn, s["then"])
        then_done = fn.terminated
        fn.branch(end_l)
        else_done = True
        if has_else:
            fn.block(else_l)
            els = s["else"]
            if els.get("k") == "block":
                self.gen_block(fn, els)
            else:  # else-if chain arrives as a bare if stmt
                self.gen_stmt(fn, els)
            else_done = fn.terminated
            fn.branch(end_l)
        fn.block(end_l)
        if then_done and else_done and has_else:
            # Both arms exited; end is unreachable but must exist
            # for the branches above. Keep it valid, mark dead.
            fn.emit("unreachable")
            fn.terminated = True

    def gen_while(self, fn, s):
        cond_l = fn.fresh_label("while.cond")
        body_l = fn.fresh_label("while.body")
        end_l = fn.fresh_label("while.end")
        fn.branch(cond_l)
        fn.block(cond_l)
        before = len(fn.live_temps)
        cond = self.gen_expr(fn, s["cond"])
        # Condition temps are borrowed only by the test:
        # drop them here, every iteration, or the slot
        # overwrite leaks all but the last (C drops them
        # per iteration too). Entries stay for the owning
        # statement wrapper; live flags guard re-drops.
        if len(fn.live_temps) > before and not fn.terminated:
            self._emit_drops(fn, fn.live_temps[before:])
        fn.emit(f"br i1 {cond}, label %{body_l}, label %{end_l}")
        fn.terminated = True
        fn.block(body_l)
        fn.loops.append((end_l, cond_l, s.get("label")))
        self.gen_block(fn, s["body"], is_loop=True,
                       label=s.get("label"))
        fn.loops.pop()
        fn.branch(cond_l)
        fn.block(end_l)

    def gen_for(self, fn, s):
        if "lo" not in s:
            raise LlvmUnsupported(
                "for over a collection is not in the LLVM "
                "backend yet (slices 1-68: ranges + Vec + "
                "[T; N])", s.get("line"))
        lo = self.gen_expr(fn, s["lo"])
        hi = self.gen_expr(fn, s["hi"])
        fn.tmp += 1
        slot = f"%v.{s['name']}.{fn.tmp}"
        fn.emit(f"{slot} = alloca i64")
        fn.emit(f"store i64 {lo}, ptr {slot}")
        cond_l = fn.fresh_label("for.cond")
        body_l = fn.fresh_label("for.body")
        inc_l = fn.fresh_label("for.inc")
        end_l = fn.fresh_label("for.end")
        fn.branch(cond_l)
        fn.block(cond_l)
        cur = fn.fresh()
        fn.emit(f"{cur} = load i64, ptr {slot}")
        cmp_t = fn.fresh()
        pred = "sle" if s.get("incl") else "slt"
        fn.emit(f"{cmp_t} = icmp {pred} i64 {cur}, {hi}")
        fn.emit(f"br i1 {cmp_t}, label %{body_l}, label %{end_l}")
        fn.terminated = True
        fn.block(body_l)
        fn.scopes.append({s["name"]: (slot, "i64")})
        fn.loops.append((end_l, inc_l, s.get("label")))
        self.gen_block(fn, s["body"], is_loop=True,
                       label=s.get("label"))
        fn.loops.pop()
        fn.scopes.pop()
        fn.branch(inc_l)
        fn.block(inc_l)
        cur = fn.fresh()
        fn.emit(f"{cur} = load i64, ptr {slot}")
        if s.get("incl"):
            # cur == hi == i64 max: incrementing wraps to a
            # negative and loops forever (C backend guards too).
            at_hi = fn.fresh()
            fn.emit(f"{at_hi} = icmp eq i64 {cur}, {hi}")
            step_l = fn.fresh_label("for.step")
            fn.emit(f"br i1 {at_hi}, label %{end_l}, "
                    f"label %{step_l}")
            fn.terminated = True
            fn.block(step_l)
        nxt = fn.fresh()
        fn.emit(f"{nxt} = add i64 {cur}, 1")
        fn.emit(f"store i64 {nxt}, ptr {slot}")
        fn.branch(cond_l)
        fn.block(end_l)

    def gen_foreach(self, fn, s):
        if s.get("map_iter"):
            return self.gen_foreach_map(fn, s)
        if s.get("iterator_next"):
            return self.gen_foreach_iterator(fn, s)
        iter_t = _base(s.get("iter_type"))
        ce = _chan_elem(iter_t)
        if ce is not None:
            return self.gen_foreach_chan(fn, s, ce)
        elem = _vec_elem(iter_t)
        ap = _array_parts(iter_t)
        if elem is None and ap is None:
            raise LlvmUnsupported(
                f"for over {iter_t} is not in the LLVM backend "
                f"yet (slices 3-12: Vec/[T; N]/Chan)", s.get("line"))
        if ap is not None:
            elem = ap[0]
        base_ptr, _ = self.gen_place(fn, s["iter"])
        if self.is_fresh_owned(fn, s["iter"]):
            # Fresh iterable (for x in makeVec() / [a, b]):
            # borrowed by the loop, dropped when the loop
            # statement ends (or on return; continue keeps
            # it via loop_temp_marks).
            iv = fn.fresh()
            fn.emit(f"{iv} = load {self.ir_type(iter_t, s)}, "
                    f"ptr {base_ptr}")
            self.track_temp(fn, iter_t, iv)
        # Len snapshot, like C: the body cannot grow the loop.
        # An array's length is its compile-time N.
        length = str(ap[1]) if ap is not None else \
            self.vec_len(fn, base_ptr)
        fn.tmp += 1
        idx_slot = f"%v.foreach.idx.{fn.tmp}"
        fn.emit(f"{idx_slot} = alloca i64")
        fn.emit(f"store i64 0, ptr {idx_slot}")
        elem_slot = f"%v.{s['name']}.{fn.tmp}"
        fn.emit(f"{elem_slot} = alloca "
                f"{self.field_ir_type(elem, s)}")
        scope = {s["name"]: (elem_slot, elem)}
        if s.get("index_name"):
            scope[s["index_name"]] = (idx_slot, "i64")
        cond_l = fn.fresh_label("foreach.cond")
        body_l = fn.fresh_label("foreach.body")
        inc_l = fn.fresh_label("foreach.inc")
        end_l = fn.fresh_label("foreach.end")
        fn.branch(cond_l)
        fn.block(cond_l)
        cur = fn.fresh()
        fn.emit(f"{cur} = load i64, ptr {idx_slot}")
        cmp_t = fn.fresh()
        fn.emit(f"{cmp_t} = icmp slt i64 {cur}, {length}")
        fn.emit(f"br i1 {cmp_t}, label %{body_l}, "
                f"label %{end_l}")
        fn.terminated = True
        fn.block(body_l)
        data = base_ptr if ap is not None else \
            self.vec_data(fn, base_ptr)
        ep = fn.fresh()
        fn.emit(f"{ep} = getelementptr "
                f"{self.field_ir_type(elem, s)}, ptr {data}, "
                f"i64 {cur}")
        ev = fn.fresh()
        fn.emit(f"{ev} = load {self.field_ir_type(elem, s)}, "
                f"ptr {ep}")
        fn.emit(f"store {self.field_ir_type(elem, s)} {ev}, "
                f"ptr {elem_slot}")
        fn.scopes.append(scope)
        fn.loops.append((end_l, inc_l, s.get("label")))
        self.gen_block(fn, s["body"], is_loop=True,
                       label=s.get("label"))
        fn.loops.pop()
        fn.scopes.pop()
        fn.branch(inc_l)
        fn.block(inc_l)
        cur = fn.fresh()
        fn.emit(f"{cur} = load i64, ptr {idx_slot}")
        nxt = fn.fresh()
        fn.emit(f"{nxt} = add i64 {cur}, 1")
        fn.emit(f"store i64 {nxt}, ptr {idx_slot}")
        fn.branch(cond_l)
        fn.block(end_l)

    def gen_foreach_map(self, fn, s):
        # Slice 56: for k, v in m -- hash-slot scan like
        # Map.forEach and the C backend; cap/entries re-read
        # per slot, key/value are read-only view copies.
        iter_t = _base(s.get("iter_type"))
        key_t, val_t = s["key_type"], s["elem_type"]
        info = self.map_info(iter_t, s)
        entry = info["entry"]
        base_ptr, _ = self.gen_place(fn, s["iter"])
        if self.is_fresh_owned(fn, s["iter"]):
            iv = fn.fresh()
            fn.emit(f"{iv} = load {self.ir_type(iter_t, s)}, "
                    f"ptr {base_ptr}")
            self.track_temp(fn, iter_t, iv)
        fn.tmp += 1
        idx_slot = f"%v.mapforeach.idx.{fn.tmp}"
        fn.emit(f"{idx_slot} = alloca i64")
        fn.emit(f"store i64 0, ptr {idx_slot}")
        key_slot = f"%v.{s['index_name']}.{fn.tmp}"
        fn.emit(f"{key_slot} = alloca "
                f"{self.field_ir_type(key_t, s)}")
        val_slot = f"%v.{s['name']}.{fn.tmp}"
        fn.emit(f"{val_slot} = alloca "
                f"{self.field_ir_type(val_t, s)}")
        scope = {s["index_name"]: (key_slot, key_t),
                 s["name"]: (val_slot, val_t)}
        cond_l = fn.fresh_label("mapforeach.cond")
        body_l = fn.fresh_label("mapforeach.body")
        do_l = fn.fresh_label("mapforeach.do")
        inc_l = fn.fresh_label("mapforeach.inc")
        end_l = fn.fresh_label("mapforeach.end")
        fn.branch(cond_l)
        fn.block(cond_l)
        cur = fn.fresh()
        fn.emit(f"{cur} = load i64, ptr {idx_slot}")
        _entries, cap = self._map_entries_cap(fn, base_ptr)
        cmp_t = fn.fresh()
        fn.emit(f"{cmp_t} = icmp slt i64 {cur}, {cap}")
        fn.emit(f"br i1 {cmp_t}, label %{body_l}, "
                f"label %{end_l}")
        fn.terminated = True
        fn.block(body_l)
        entries, _cap = self._map_entries_cap(fn, base_ptr)
        ep = fn.fresh()
        fn.emit(f"{ep} = getelementptr {entry}, "
                f"ptr {entries}, i64 {cur}")
        used = self.emit_map_used(fn, info, ep)
        fn.emit(f"br i1 {used}, label %{do_l}, "
                f"label %{inc_l}")
        fn.terminated = True
        fn.block(do_l)
        for slot, idx, t in ((key_slot, 0, key_t),
                             (val_slot, 1, val_t)):
            p = fn.fresh()
            fn.emit(f"{p} = getelementptr {entry}, ptr {ep}, "
                    f"i32 0, i32 {idx}")
            v = fn.fresh()
            fn.emit(f"{v} = load {self.field_ir_type(t, s)}, "
                    f"ptr {p}")
            fn.emit(f"store {self.field_ir_type(t, s)} {v}, "
                    f"ptr {slot}")
        fn.scopes.append(scope)
        fn.loops.append((end_l, inc_l, s.get("label")))
        self.gen_block(fn, s["body"], is_loop=True,
                       label=s.get("label"))
        fn.loops.pop()
        fn.scopes.pop()
        fn.branch(inc_l)
        fn.block(inc_l)
        cur = fn.fresh()
        fn.emit(f"{cur} = load i64, ptr {idx_slot}")
        nxt = fn.fresh()
        fn.emit(f"{nxt} = add i64 {cur}, 1")
        fn.emit(f"store i64 {nxt}, ptr {idx_slot}")
        fn.branch(cond_l)
        fn.block(end_l)

    # -- Vec helpers ---------------------------------------------
    def vec_field(self, fn, vec_ptr, idx):
        out = fn.fresh()
        fn.emit(f"{out} = getelementptr %kat.vec, "
                f"ptr {vec_ptr}, i32 0, i32 {idx}")
        return out

    def vec_data(self, fn, vec_ptr):
        p = self.vec_field(fn, vec_ptr, 0)
        out = fn.fresh()
        fn.emit(f"{out} = load ptr, ptr {p}")
        return out

    def vec_len(self, fn, vec_ptr):
        p = self.vec_field(fn, vec_ptr, 1)
        out = fn.fresh()
        fn.emit(f"{out} = load i64, ptr {p}")
        return out

    def elem_size(self, fn, elem, node=None):
        gp = fn.fresh()
        fn.emit(f"{gp} = getelementptr "
                f"{self.field_ir_type(elem, node)}, ptr null, i64 1")
        out = fn.fresh()
        fn.emit(f"{out} = ptrtoint ptr {gp} to i64")
        return out

    def approx_type_size(self, t, seen=()):
        """Static size estimate for perf gating only (the
        sortBy permute window): a wrong estimate costs
        speed, never correctness, because both permute
        shapes are correct for every element type and the
        helper re-checks the real size. None = unknown."""
        if not t or t in seen:
            return None
        if t.startswith("&"):
            return 8
        t = _base(t)
        if t in ("i64", "f64", "str", "u64", "i32", "f32",
                 "u32", "bool", "char"):
            return {"bool": 1, "char": 4}.get(
                t, 4 if t in ("i32", "f32", "u32") else 8)
        if _vec_elem(t) is not None:
            return 24
        if _map_parts(t) is not None:
            return 32
        if _fn_type_parts(t) is not None:
            return 16
        ap = _array_parts(t)
        if ap is not None:
            inner = self.approx_type_size(ap[0], seen)
            return None if inner is None else inner * ap[1]
        decl = self.structs.get(t)
        if decl is not None:
            total, align = 0, 1
            for _fname, ftype in decl.get("fields", []):
                fsize = self.approx_type_size(
                    ftype, seen + (t,))
                if fsize is None:
                    return None
                falign = min(fsize, 8) if fsize else 1
                # bool fields pack at byte alignment.
                if _base(ftype) == "bool":
                    falign = 1
                align = max(align, falign)
                total = (total + falign - 1) // falign \
                    * falign + fsize
            return (total + align - 1) // align * align
        return None

    def vec_push_val(self, fn, vec_ptr, elem, val, node=None):
        irt = self.ir_type(elem, node)
        size = self.elem_size(fn, elem, node)
        # Perf loop 2026-12-24: inline the len<cap fast path.
        # Calling kat_llvm_vec_grow on every push cost a call
        # (plus len/cap reloads inside it) even when capacity
        # was already reserved, and the call was an alias
        # barrier stopping the optimizer hoisting len/data
        # out of push loops. Grow (same OOM path) only when
        # full; len is unchanged by grow, data is reloaded
        # after it on both paths.
        length = self.vec_len(fn, vec_ptr)
        capp = self.vec_field(fn, vec_ptr, 2)
        cap = fn.fresh()
        fn.emit(f"{cap} = load i64, ptr {capp}")
        room = fn.fresh()
        fn.emit(f"{room} = icmp ult i64 {length}, {cap}")
        grow_l = fn.fresh_label("push.grow")
        store_l = fn.fresh_label("push.store")
        fn.emit(f"br i1 {room}, label %{store_l}, "
                f"label %{grow_l}")
        fn.block(grow_l)
        fn.emit(f"call void @kat_llvm_vec_grow"
                f"(ptr {vec_ptr}, i64 {size})")
        fn.branch(store_l)
        fn.block(store_l)
        data = self.vec_data(fn, vec_ptr)
        ep = fn.fresh()
        fn.emit(f"{ep} = getelementptr {irt}, ptr {data}, "
                f"i64 {length}")
        fn.emit(f"store {irt} {val}, ptr {ep}")
        nxt = fn.fresh()
        fn.emit(f"{nxt} = add i64 {length}, 1")
        lp = self.vec_field(fn, vec_ptr, 1)
        fn.emit(f"store i64 {nxt}, ptr {lp}")

    def vec_at(self, fn, vec_ptr, elem, idx, node=None):
        size = self.elem_size(fn, elem, node)
        out = fn.fresh()
        # Indexing (slice 64) and method calls get/set/remove
        # (slice 65) carry their source site.
        loc = self.loc_args(node) if node else "ptr null, i64 0"
        fn.emit(f"{out} = call ptr @kat_llvm_vec_at"
                f"(ptr {vec_ptr}, i64 {idx}, i64 {size}, {loc})")
        return out

    # -- expressions ---------------------------------------------
    def gen_expr(self, fn, e):
        """Value of e. A &T expression (view-returning call,
        borrow, match/if arm yielding &T, ?/else of one) in
        value position dereferences, like C: println(m.get(k))
        prints the value, peek(&b) + 1 adds through the view.
        Places that need the pointer itself go through
        gen_place/gen_borrow_ptr, never here."""
        if e.get("k") in ("call", "matchexpr", "borrow",
                          "try", "orelse") and \
                _is_ref_scalar(e.get("type")):
            if e.get("k") == "matchexpr":
                ptr = self.gen_ifexpr(fn, e) \
                    if e.get("ifexpr") else \
                    self.gen_match_expr(fn, e)
            elif e.get("k") == "borrow":
                ptr = self.gen_borrow_ptr(fn, e)
            elif e.get("k") == "call":
                ptr, _ = self.gen_place(fn, e)
            else:  # try/orelse yielding &T: raw value is ptr
                ptr = self._gen_expr_inner(fn, e)
            out = fn.fresh()
            fn.emit(f"{out} = load "
                    f"{self.ir_type(_base(e['type']), e)}, "
                    f"ptr {ptr}")
            return out
        return self._gen_expr_inner(fn, e)

    def _gen_expr_inner(self, fn, e):
        k = e.get("k")
        if k == "int":
            return str(int(e["val"].replace("_", ""), 0))
        if k == "float":
            return _float_const(float(e["val"].replace("_", "")))
        if k == "bool":
            return "true" if e["val"] else "false"
        if k == "str":
            return self.str_const(e["val"])
        if k == "interp":
            return self.gen_interp(fn, e)
        if k == "closure":
            return self.gen_closure_value(fn, e)
        if k == "ident" and e.get("fn_value"):
            out = fn.fresh()
            fn.emit(f"{out} = insertvalue {{ ptr, ptr }} "
                    f"zeroinitializer, ptr "
                    f"@kat_llvm_fnvalue_{e['fn_value']}, 0")
            out2 = fn.fresh()
            fn.emit(f"{out2} = insertvalue {{ ptr, ptr }} "
                    f"{out}, ptr null, 1")
            return out2
        if k == "ident" and e.get("variant"):
            return self.gen_variant(fn, e)
        if k == "try":
            return self.gen_try(fn, e)
        if k == "orelse":
            return self.gen_orelse(fn, e)
        if k == "ident":
            slot = fn.lookup(e["name"])
            if slot is None:
                raise LlvmUnsupported(
                    f"variable {e['name']} is not in the LLVM "
                    f"backend yet (globals/constants: slice 2)",
                    e.get("line"))
            ptr, t = slot
            if _is_ref_scalar(t):
                dest = fn.fresh()
                fn.emit(f"{dest} = load ptr, ptr {ptr}")
                v = fn.fresh()
                fn.emit(f"{v} = load {self.ir_type(t, e)}, "
                        f"ptr {dest}")
                return v
            v = fn.fresh()
            fn.emit(f"{v} = load {self.ir_type(t, e)}, "
                    f"ptr {ptr}")
            if e.get("moved_from"):
                # Clear the drop flag where the move is
                # evaluated, not after the statement: a move
                # in one if/match arm or &&/|| RHS only
                # happens on the path that runs it, and the
                # untaken path must still drop (C's rule).
                self.mark_moved(fn, e["moved_from"], ptr)
            return v
        if k == "structlit":
            return self.gen_structlit(fn, e)
        if k == "arraylit":
            return self.gen_vec_lit(fn, e)
        if k == "maplit":
            return self.gen_map_lit(fn, e)
        if k == "index":
            ptr, t = self.gen_place(fn, e)
            v = fn.fresh()
            fn.emit(f"{v} = load {self.ir_type(t, e)}, "
                    f"ptr {ptr}")
            return v
        if k == "field" and self.qualified_variant(e, fn):
            return self.gen_variant(fn, e)
        if k == "field":
            ptr, t = self.gen_place(fn, e)
            v = fn.fresh()
            fn.emit(f"{v} = load {self.ir_type(t, e)}, "
                    f"ptr {ptr}")
            return v
        if k == "borrow":
            if _base(self.expr_type(fn, e["e"])) == "str" \
                    and not e.get("mut"):
                return self.gen_expr(fn, e["e"])
            return self.gen_borrow_ptr(fn, e)
        if k == "matchexpr" and e.get("ifexpr"):
            return self.gen_ifexpr(fn, e)
        if k == "matchexpr":
            return self.gen_match_expr(fn, e)
        if k == "un":
            return self.gen_un(fn, e)
        if k == "bin":
            return self.gen_bin(fn, e)
        if k == "call":
            return self.gen_call(fn, e)
        raise LlvmUnsupported(
            f"{k} expressions are not in the LLVM backend yet "
            f"(slices 1-68)", e.get("line"))

    def gen_place(self, fn, e, track_fresh=False):
        """Address + Kat type of an lvalue: a local, a &T local
        (deref), a field chain, or a spilled temporary struct
        (call/structlit result) so p.x / make(1).x share code.
        track_fresh (slice 28): the caller only borrows the
        place for this statement (index base, Vec/Map/user
        method receiver, len/join argument), so a fresh owned
        temporary spilled here drops at statement end instead
        of leaking its buffer/elements -- C's receiver_addr
        late temp. Callers that move a payload out of the
        place (Option/Result unwrap) must not pass it."""
        k = e.get("k")
        if k == "ident" and not e.get("variant"):
            # A variant ident (Option<T>.None, slice 70) is a
            # temporary value, not a place: spill below.
            slot = fn.lookup(e["name"])
            if slot is None:
                raise LlvmUnsupported(
                    f"variable {e['name']} is not in the LLVM "
                    f"backend yet (globals/constants: later "
                    f"slice)", e.get("line"))
            ptr, t = slot
            if _is_ref_scalar(t):
                dest = fn.fresh()
                fn.emit(f"{dest} = load ptr, ptr {ptr}")
                return dest, _base(t)
            return ptr, t
        if k == "index":
            base_t = self.expr_type(fn, e["e"])
            ap = _array_parts(base_t)
            if ap is not None:
                elem, n = ap
                arr_ptr, _ = self.gen_place(fn, e["e"], track_fresh=True)
                idx = self.gen_expr(fn, e["idx"])
                size = self.elem_size(fn, elem, e)
                out = fn.fresh()
                fn.emit(f"{out} = call ptr "
                        f"@kat_llvm_array_at(ptr {arr_ptr}, "
                        f"i64 {idx}, i64 {n}, i64 {size}, "
                        f"{self.loc_args(e)})")
                if _is_ref_scalar(elem):
                    dest = fn.fresh()
                    fn.emit(f"{dest} = load ptr, ptr {out}")
                    return dest, _base(elem)
                return out, elem
            mp = _map_parts(e.get("indexOf")) or \
                _map_parts(base_t)
            if mp is not None:
                map_ptr, _ = self.gen_place(
                    fn, e["e"], track_fresh=True)
                key = self.probe_key(fn, e["idx"], mp[0], e)
                ptr = self.map_get_ptr(fn, map_ptr,
                                       e.get("indexOf")
                                       or base_t, key, e)
                return self.map_val_or_panic(fn, ptr, e), mp[1]
            elem = _vec_elem(e.get("indexOf")) or \
                _vec_elem(base_t)
            if elem is None:
                raise LlvmUnsupported(
                    f"indexing {base_t} is not in the LLVM "
                    f"backend yet (slices 3-7: Vec/[T; N]/Map)",
                    e.get("line"))
            vec_ptr, _ = self.gen_place(
                fn, e["e"], track_fresh=True)
            idx = self.gen_expr(fn, e["idx"])
            return self.vec_at(fn, vec_ptr, elem, idx, e), elem
        if k == "borrow":
            t = _base(self.expr_type(fn, e["e"]))
            return self.gen_borrow_ptr(fn, e), t
        if k == "call" and e.get("method") and \
                e["method"][0] == "Vec" and \
                e["method"][2] in ("get", "first", "last"):
            # &T result: the element address itself.
            vec_ptr, _ = self.gen_place(
                fn, e["fn"]["e"], track_fresh=True)
            return self.vec_elem_ptr(fn, e, vec_ptr), \
                _base(e.get("type"))
        if k == "call" and e.get("method") and \
                e["method"][0] == "Array" and \
                e["method"][2] in ("get", "first", "last"):
            # Slice 111: &T result: the element address itself.
            arr_ptr, _ = self.gen_place(
                fn, e["fn"]["e"], track_fresh=True)
            return self.array_elem_ptr(fn, e, arr_ptr), \
                _base(e.get("type"))
        if k == "call" and e.get("method") and \
                e["method"][0] == "Map" and \
                e["method"][2] in ("get", "getOr") and \
                _is_ref_scalar(e.get("type")):
            # &V result: the entry value address itself.
            return self.map_method_val_ptr(fn, e), \
                _base(e.get("type"))
        if k == "call" and _is_ref_scalar(e.get("type")):
            # &T-returning fn/method: the pointer is the place.
            return self._gen_expr_inner(fn, e), \
                _base(e.get("type"))
        if k == "field" and not (
                e["e"].get("k") == "ident"
                and e["e"].get("name") in self.enums):
            # Enum variant receiver (Tier.HT1.label()): not a
            # place -- falls through to the spill below. A fresh
            # owned base (make().v) drops at statement end: the
            # checker rejects partial moves out of a field in
            # #strict, so the field is only ever borrowed here
            # (slice 39; C already dropped it, LLVM leaked).
            base_ptr, base_t = self.gen_place(
                fn, e["e"], track_fresh=True)
            base_t = _base(base_t)
            idx, ftype = self.field_index(base_t, e["field"], e)
            out = fn.fresh()
            fn.emit(f"{out} = getelementptr "
                    f"{self.ir_type(base_t, e)}, ptr {base_ptr}, "
                    f"i32 0, i32 {idx}")
            if _is_ref_scalar(ftype):
                dest = fn.fresh()
                fn.emit(f"{dest} = load ptr, ptr {out}")
                return dest, _base(ftype)
            return out, ftype
        # Temporary value (structlit/call/ifexpr): spill it.
        t = _base(self.expr_type(fn, e))
        irt = self.ir_type(t, e)
        val = self.gen_expr(fn, e)
        if track_fresh and self.is_fresh_owned(fn, e):
            slot = self.track_temp(fn, t, val)
            if slot is not None:
                return slot, t
        fn.tmp += 1
        slot = f"%spill.{fn.tmp}"
        fn.emit(f"{slot} = alloca {irt}")
        fn.emit(f"store {irt} {val}, ptr {slot}")
        return slot, t

    def gen_array_lit(self, fn, e):
        ap = _array_parts(e.get("type"))
        elems = e.get("elems", [])
        if ap is None:
            if not elems:
                raise LlvmUnsupported(
                    "untyped empty array literal is not in "
                    "the LLVM backend yet", e.get("line"))
            elem = self.expr_type(fn, elems[0])
            ap = (elem, len(elems))
        elem, n = ap
        irt = self.ir_type(f"[{elem};{n}]", e)
        acc = "undef"
        for i, item in enumerate(elems):
            if _is_ref_scalar(elem):
                val = self.gen_borrow_ptr(fn, item)
            else:
                val = self.gen_value_as(fn, item, elem)
                val = self.coerce(fn, val,
                                  self.expr_type(fn, item),
                                  elem, e)
            out = fn.fresh()
            fn.emit(f"{out} = insertvalue {irt} {acc}, "
                    f"{self.field_ir_type(elem, e)} {val}, {i}")
            acc = out
        return acc if acc != "undef" else "zeroinitializer"

    def gen_vec_lit(self, fn, e):
        if not e.get("vec_lit"):
            return self.gen_array_lit(fn, e)
        elem = _vec_elem(e.get("type"))
        if elem is None:
            raise LlvmUnsupported(
                "untyped Vec literal is not in the LLVM "
                "backend yet", e.get("line"))
        fn.tmp += 1
        slot = f"%vec.lit.{fn.tmp}"
        fn.emit(f"{slot} = alloca %kat.vec")
        fn.emit(f"store %kat.vec zeroinitializer, ptr {slot}")
        for item in e.get("elems", []):
            val = self.gen_value_as(fn, item, elem)
            val = self.coerce(fn, val,
                              self.expr_type(fn, item), elem, e)
            self.vec_push_val(fn, slot, elem, val, e)
        out = fn.fresh()
        fn.emit(f"{out} = load %kat.vec, ptr {slot}")
        return out

    def gen_map_lit(self, fn, e):
        # Slice 84: mirror gen_vec_lit -- zeroed %kat.map
        # slot, entries set left to right (key then value)
        # through the same _set the method call emits.
        mp = _map_parts(e.get("type"))
        if mp is None:
            raise LlvmUnsupported(
                "untyped map literal is not in the LLVM "
                "backend yet", e.get("line"))
        key_t, val_t = mp
        info = self.map_info(e["type"], e)
        fn.tmp += 1
        slot = f"%map.lit.{fn.tmp}"
        fn.emit(f"{slot} = alloca %kat.map")
        fn.emit(f"store %kat.map zeroinitializer, ptr {slot}")
        for key_e, val_e in e.get("entries", []):
            key = self.gen_value_as(fn, key_e, key_t)
            key = self.coerce(fn, key,
                              self.expr_type(fn, key_e),
                              key_t, e)
            val = self.gen_value_as(fn, val_e, val_t)
            val = self.coerce(fn, val,
                              self.expr_type(fn, val_e),
                              val_t, e)
            fn.emit(f"call void @{info['prefix']}_set"
                    f"(ptr {slot}, "
                    f"{self.ir_type(key_t, e)} {key}, "
                    f"{self.ir_type(val_t, e)} {val})")
        out = fn.fresh()
        fn.emit(f"{out} = load %kat.map, ptr {slot}")
        return out

    def gen_structlit(self, fn, e):
        name = e["name"]
        decl = self.structs.get(name)
        if decl is None:
            raise LlvmUnsupported(
                f"struct {name} is not in the LLVM backend yet "
                f"(slice 2: plain structs)", e.get("line"))
        given = dict(e.get("fields", []))
        irt = self.ir_type(name, e)
        acc = "undef"
        for idx, (fname, ftype) in enumerate(
                decl.get("fields", [])):
            if fname not in given:
                raise LlvmUnsupported(
                    f"struct literal {name} is missing field "
                    f"{fname} in the LLVM backend",
                    e.get("line"))
            fexpr = given[fname]
            if _is_ref_scalar(ftype):
                val = self.gen_borrow_ptr(fn, fexpr)
            else:
                val = self.gen_value_as(fn, fexpr, _base(ftype))
                val = self.coerce(fn, val,
                                  self.expr_type(fn, fexpr),
                                  _base(ftype), e)
            out = fn.fresh()
            fn.emit(f"{out} = insertvalue {irt} {acc}, "
                    f"{self.field_ir_type(ftype, e)} {val}, {idx}")
            acc = out
        if acc == "undef":  # zero-field struct
            acc = "zeroinitializer"
        return acc

    def gen_borrow_ptr(self, fn, e):
        """Address of the borrowed place: &x / &mut x, &p.field,
        an auto-borrowed variable, or a reborrowed &T local."""
        inner = e["e"] if e.get("k") == "borrow" else e
        if inner.get("k") == "str":
            # Slice 100: &"missing" where an address is wanted
            # (getOr borrowed default, ref if/match arm): spill
            # the static literal into a slot, like &x on a str
            # local. The slot is only ever loaded through.
            slot = fn.fresh()
            fn.emit(f"{slot} = alloca ptr")
            fn.emit(f"store ptr {self.gen_expr(fn, inner)}, "
                    f"ptr {slot}")
            return slot
        if inner.get("k") == "matchexpr" and \
                _is_ref_scalar(inner.get("type")):
            # phi of &T pointers, raw (gen_expr would deref)
            return self.gen_ifexpr(fn, inner) \
                if inner.get("ifexpr") else \
                self.gen_match_expr(fn, inner)
        if inner.get("k") in ("ident", "field", "index") or \
                (inner.get("k") == "call"
                 and (inner.get("method")
                      or _is_ref_scalar(inner.get("type")))):
            ptr, _ = self.gen_place(fn, inner,
                                    track_fresh=True)
            return ptr
        # Slice 102: a temporary auto-borrowed into &T
        # (show(Point { ... }), show(makePoint()), show(41))
        # spills to a statement temp; gen_place materializes
        # it and track_fresh drops an owned one at statement
        # end, mirroring C's late_spill.
        ptr, _ = self.gen_place(fn, inner, track_fresh=True)
        return ptr

    def gen_ifexpr(self, fn, e):
        t = self.expr_type(fn, e)
        is_ref = _is_ref_scalar(e.get("type"))
        cond = self.gen_expr(fn, e["scrut"])
        then_l = fn.fresh_label("ifx.then")
        else_l = fn.fresh_label("ifx.else")
        end_l = fn.fresh_label("ifx.end")
        fn.emit(f"br i1 {cond}, label %{then_l}, "
                f"label %{else_l}")
        fn.terminated = True
        fn.block(then_l)
        if is_ref:
            then_val = self.gen_borrow_ptr(
                fn, e["arms"][0]["expr"])
        else:
            then_val = self.gen_value_as(fn, e["arms"][0]["expr"], t)
            then_val = self.coerce(
                fn, then_val,
                self.expr_type(fn, e["arms"][0]["expr"]), t, e)
        then_from = self._cur_label(fn)
        fn.branch(end_l)
        fn.block(else_l)
        if is_ref:
            else_val = self.gen_borrow_ptr(
                fn, e["arms"][1]["expr"])
        else:
            else_val = self.gen_value_as(fn, e["arms"][1]["expr"], t)
            else_val = self.coerce(
                fn, else_val,
                self.expr_type(fn, e["arms"][1]["expr"]), t, e)
        else_from = self._cur_label(fn)
        fn.branch(end_l)
        fn.block(end_l)
        out = fn.fresh()
        phi_irt = "ptr" if is_ref else self.ir_type(t, e)
        fn.emit(f"{out} = phi {phi_irt} "
                f"[{then_val}, %{then_from}], "
                f"[{else_val}, %{else_from}]")
        return out

    # -- Option/Result (slice 5) ---------------------------------
    def make_tagged(self, fn, t, tag, payloads, node=None):
        """Option {i1, T} / Result {i1, T, E} value; tag is an
        i1 SSA value or 'true'/'false' (true = Some/Ok)."""
        irt = self.ir_type(t, node)
        out = fn.fresh()
        fn.emit(f"{out} = insertvalue {irt} zeroinitializer, "
                f"i1 {tag}, 0")
        acc = out
        for idx, pt, val in payloads:
            out = fn.fresh()
            fn.emit(f"{out} = insertvalue {irt} {acc}, "
                    f"{self.ir_type(pt, node)} {val}, {idx}")
            acc = out
        return acc

    def extract(self, fn, t, val, idx, node=None):
        out = fn.fresh()
        fn.emit(f"{out} = extractvalue {self.ir_type(t, node)} "
                f"{val}, {idx}")
        return out

    def branch_phi(self, fn, cond, irt, then_gen, else_gen,
                   hint="sel"):
        """cond ? then_gen() : else_gen(), both lazily emitted
        in their own blocks; result via phi."""
        then_l = fn.fresh_label(hint + ".then")
        else_l = fn.fresh_label(hint + ".else")
        end_l = fn.fresh_label(hint + ".end")
        fn.emit(f"br i1 {cond}, label %{then_l}, "
                f"label %{else_l}")
        fn.terminated = True
        fn.block(then_l)
        then_val = then_gen()
        then_from = self._cur_label(fn)
        fn.branch(end_l)
        fn.block(else_l)
        else_val = else_gen()
        else_from = self._cur_label(fn)
        fn.branch(end_l)
        fn.block(end_l)
        out = fn.fresh()
        fn.emit(f"{out} = phi {irt} [{then_val}, "
                f"%{then_from}], [{else_val}, %{else_from}]")
        return out

    def qualified_variant(self, e, fn=None):
        """Option<i64>.None / Result<i64,str>.Err(x) / Color.Red
        / Shape.Circle(1.5) arrive as a field access on a
        type-name ident (the checker rewrites bare None in Vec
        literals to this form too). Returns (type, variant)
        or None."""
        callee = e.get("fn") if e.get("k") == "call" else e
        if not callee or callee.get("k") != "field":
            return None
        base = callee.get("e") or {}
        t = _base(base.get("name"))
        if base.get("k") != "ident":
            return None
        if fn is not None and fn.lookup(base["name"]) is not None:
            return None  # a local shadows the type name
        if (_option_elem(t) is not None
                or _result_parts(t) is not None) and \
                callee.get("field") in ("Some", "None", "Ok",
                                        "Err"):
            return t, callee["field"]
        if t in self.enums and callee.get("field") in \
                [v for v, _ in self.enums[t]]:
            return t, callee["field"]
        return None

    def gen_variant(self, fn, e):
        t, name = e.get("variant") or \
            self.qualified_variant(e, fn)
        t = _base(t)
        if t in self.enums:
            variants = self.enums[t]
            tag = [v for v, _ in variants].index(name)
            payload = dict(variants)[name]
            if not self._enum_has_payload(t):
                return str(tag)
            irt = self.ir_type(t, e)
            out = fn.fresh()
            fn.emit(f"{out} = insertvalue {irt} "
                    f"zeroinitializer, i64 {tag}, 0")
            if payload is None:
                return out
            args = e.get("args", [])
            if not args:
                raise LlvmUnsupported(
                    f"{t}.{name} without a payload is not in "
                    f"the LLVM backend", e.get("line"))
            val = self.gen_value_as(fn, args[0], _base(payload))
            val = self.coerce(fn, val,
                              self.expr_type(fn, args[0]),
                              _base(payload), e)
            slot = self._enum_slot(t, name)
            out2 = fn.fresh()
            fn.emit(f"{out2} = insertvalue {irt} {out}, "
                    f"{self.ir_type(payload, e)} {val}, {slot}")
            return out2
        oe = _option_elem(t)
        rp = _result_parts(t)
        if oe is None and rp is None:
            raise LlvmUnsupported(
                f"enum {t} is not in the LLVM backend yet "
                f"(slice 7: declared enums + Option/Result)",
                e.get("line"))
        if name == "None":
            return self.make_tagged(fn, t, "false", [], e)
        args = e.get("args", [])
        if not args:
            raise LlvmUnsupported(
                f"{name} without a payload is not in the LLVM "
                f"backend", e.get("line"))
        pt = oe if name == "Some" else \
            rp[0] if name == "Ok" else rp[1]
        val = self.gen_value_as(fn, args[0], pt)
        val = self.coerce(fn, val,
                          self.expr_type(fn, args[0]), pt, e)
        idx = 2 if name == "Err" else 1
        return self.make_tagged(fn, t, "true" if name != "Err"
                                else "false",
                                [(idx, pt, val)], e)

    # -- match (slice 7) -----------------------------------------
    def _match_scrutinee(self, fn, e):
        """(ptr, type, value) of the scrutinee, evaluated once.
        Places keep their address so a payload binding aliases
        the payload slot (owned payloads read in place, like
        C); temporaries spill. Never moved."""
        scrut = e["scrut"]
        base = _base(e.get("scrut_type")) or \
            self.expr_type(fn, scrut)
        placeable = (
            (scrut.get("k") == "ident"
             and not scrut.get("variant")
             and fn.lookup(scrut["name"]) is not None)
            or (scrut.get("k") == "field"
                and not self.qualified_variant(scrut, fn))
            or scrut.get("k") in ("index", "borrow")
            or (scrut.get("k") == "call"
                and (scrut.get("method")
                     or _is_ref_scalar(scrut.get("type")))))
        if placeable:
            ptr, _ = self.gen_place(fn, scrut)
        else:
            irt = self.ir_type(base, e)
            val = self.gen_expr(fn, scrut)
            val = self.coerce(fn, val,
                              self.expr_type(fn, scrut),
                              base, e)
            fn.tmp += 1
            ptr = f"%match.scrut.{fn.tmp}"
            fn.emit(f"{ptr} = alloca {irt}")
            fn.emit(f"store {irt} {val}, ptr {ptr}")
            if self.is_fresh_owned(fn, scrut):
                # Fresh scrutinee nobody owns: drop at
                # statement end / abrupt exit, like C.
                # Payload bindings only borrow it (moving
                # one out is E_MOVE, borrowing one out of
                # a match expression is E_BORROW).
                self.track_temp(fn, base, val)
        val = fn.fresh()
        fn.emit(f"{val} = load {self.ir_type(base, e)}, "
                f"ptr {ptr}")
        return ptr, base, val

    def _pat_cond(self, fn, pat, base, val, node):
        """i1 SSA value (or 'true') for one pattern."""
        k = pat["k"]
        if k == "pat_wild":
            return "true"
        if k == "pat_str":
            c = fn.fresh()
            fn.emit(f"{c} = call i32 @strcmp(ptr {val}, "
                    f"ptr {self.str_const(pat['value'])})")
            out = fn.fresh()
            fn.emit(f"{out} = icmp eq i32 {c}, 0")
            return out
        if k == "pat_bool":
            out = fn.fresh()
            fn.emit(f"{out} = icmp eq i1 {val}, "
                    f"{'true' if pat['value'] else 'false'}")
            return out
        if k == "pat_enum" and (_option_elem(base) is not None
                                or _result_parts(base)):
            # Slice 58: Option {i1, T} / Result {i1, T, E}:
            # field 0 is the is-Some/is-Ok bit; pat value is
            # the checker tag (Some/Ok 0, None/Err 1).
            bit = self.extract(fn, base, val, 0, node)
            out = fn.fresh()
            fn.emit(f"{out} = icmp eq i1 {bit}, "
                    f"{'true' if pat['value'] == 0 else 'false'}")
            return out
        if k == "pat_enum" and self._enum_has_payload(base):
            tag = self.extract(fn, base, val, 0, node)
            out = fn.fresh()
            fn.emit(f"{out} = icmp eq i64 {tag}, "
                    f"{pat['value']}")
            return out
        # pat_int, or unit-enum tag (bare i64 like C)
        out = fn.fresh()
        fn.emit(f"{out} = icmp eq i64 {val}, {pat['value']}")
        return out

    def _arm_binding_scope(self, fn, arm, base, scrut_ptr,
                           node):
        """Push the payload-binding scope for an arm; caller
        pops. Owned payloads alias the payload slot (read in
        place, scrutinee loaned by the checker); copy payloads
        are copied into their own slot like C, so mutating the
        scrutinee in a guard or the arm body cannot change the
        binding under it (slice 57)."""
        scope = {}
        if len(arm["pats"]) == 1:
            pat = arm["pats"][0]
            if pat.get("bind") and pat.get("bind_type"):
                if _option_elem(base) is not None:
                    slot = 1  # Some payload
                elif _result_parts(base):
                    slot = 1 if pat["variant"] == "Ok" else 2
                else:
                    slot = self._enum_slot(base,
                                           pat["variant"])
                ptr = fn.fresh()
                fn.emit(f"{ptr} = getelementptr "
                        f"{self.ir_type(base, node)}, "
                        f"ptr {scrut_ptr}, i32 0, i32 {slot}")
                if not self.needs_drop(pat["bind_type"]):
                    irt = self.ir_type(pat["bind_type"], node)
                    val = fn.fresh()
                    fn.emit(f"{val} = load {irt}, ptr {ptr}")
                    fn.tmp += 1
                    own = f"%match.bind.{fn.tmp}"
                    fn.emit(f"{own} = alloca {irt}")
                    fn.emit(f"store {irt} {val}, ptr {own}")
                    ptr = own
                scope[pat["bind"]] = (ptr, pat["bind_type"])
        fn.scopes.append(scope)

    def _match_arm_branch(self, fn, arm, base, val, node,
                          scrut_ptr, arm_l, next_l, prefix):
        """Pattern test (+ slice 57 guard) branching to arm_l or
        next_l from the current block. A guard runs in its own
        block, reached only when the pattern matched, with the
        payload binding in scope; that scope stays pushed for
        the arm body/value and the caller pops it (returns True).
        Without a guard nothing is pushed (returns False)."""
        conds = [self._pat_cond(fn, pat, base, val, node)
                 for pat in arm["pats"]]
        cond = conds[0]
        for other in conds[1:]:
            out = fn.fresh()
            fn.emit(f"{out} = or i1 {cond}, {other}")
            cond = out
        guard = arm.get("guard")
        if guard is None:
            if cond == "true":
                fn.branch(arm_l)
            else:
                fn.emit(f"br i1 {cond}, label %{arm_l}, "
                        f"label %{next_l}")
                fn.terminated = True
            return False
        guard_l = fn.fresh_label(prefix + ".guard")
        if cond == "true":
            fn.branch(guard_l)
        else:
            fn.emit(f"br i1 {cond}, label %{guard_l}, "
                    f"label %{next_l}")
            fn.terminated = True
        fn.block(guard_l)
        self._arm_binding_scope(fn, arm, base, scrut_ptr, node)
        g = self.gen_expr(fn, guard)
        fn.emit(f"br i1 {g}, label %{arm_l}, label %{next_l}")
        fn.terminated = True
        return True

    def gen_match(self, fn, s):
        scrut_ptr, base, val = self._match_scrutinee(fn, s)
        end_l = fn.fresh_label("match.end")
        arms = s["arms"]
        for i, arm in enumerate(arms):
            arm_l = fn.fresh_label("match.arm")
            last = i == len(arms) - 1
            pushed = False
            if last:
                # Checker proved exhaustiveness; the last arm
                # is unguarded and a plain else, like C.
                fn.branch(arm_l)
                next_l = None
            else:
                next_l = fn.fresh_label("match.next")
                pushed = self._match_arm_branch(
                    fn, arm, base, val, s, scrut_ptr,
                    arm_l, next_l, "match")
            fn.block(arm_l)
            if not pushed:
                self._arm_binding_scope(fn, arm, base,
                                        scrut_ptr, s)
            self.gen_block(fn, arm["body"])
            fn.scopes.pop()
            fn.branch(end_l)
            if next_l is not None:
                fn.block(next_l)
        fn.block(end_l)

    def gen_match_expr(self, fn, e):
        scrut_ptr, base, val = self._match_scrutinee(fn, e)
        result_t = _base(e.get("type"))
        is_ref = _is_ref_scalar(e.get("type"))
        end_l = fn.fresh_label("matchx.end")
        incoming = []
        arms = e["arms"]
        for i, arm in enumerate(arms):
            arm_l = fn.fresh_label("matchx.arm")
            last = i == len(arms) - 1
            next_l = None
            pushed = False
            if last:
                fn.branch(arm_l)
            else:
                next_l = fn.fresh_label("matchx.next")
                pushed = self._match_arm_branch(
                    fn, arm, base, val, e, scrut_ptr,
                    arm_l, next_l, "matchx")
            fn.block(arm_l)
            if not pushed:
                self._arm_binding_scope(fn, arm, base,
                                        scrut_ptr, e)
            if is_ref:
                arm_val = self.gen_borrow_ptr(fn, arm["expr"])
            else:
                arm_val = self.gen_value_as(fn, arm["expr"], result_t)
                arm_val = self.coerce(
                    fn, arm_val,
                    self.expr_type(fn, arm["expr"]),
                    result_t, e)
            fn.scopes.pop()
            if not fn.terminated:
                incoming.append((arm_val, self._cur_label(fn)))
                fn.branch(end_l)
            if next_l is not None:
                fn.block(next_l)
        fn.block(end_l)
        if not incoming:
            raise LlvmUnsupported(
                "match expression where every arm diverges is "
                "not in the LLVM backend yet", e.get("line"))
        out = fn.fresh()
        phi_irt = "ptr" if is_ref else self.ir_type(result_t, e)
        pairs = ", ".join(f"[{v}, %{lbl}]"
                          for v, lbl in incoming)
        fn.emit(f"{out} = phi {phi_irt} {pairs}")
        return out

    def gen_option_method(self, fn, e):
        family, recv_t, method = e["option_method"]
        recv_t = _base(recv_t)
        oe = _option_elem(recv_t)
        rp = _result_parts(recv_t)
        ok_t = oe if oe is not None else rp[0]
        err_t = rp[1] if rp is not None else None
        args = e.get("args", [])
        # Receiver by place so &Option params / fields / Vec
        # elements work; temporaries spill (evaluated once).
        ptr, _ = self.gen_place(fn, e["fn"]["e"])
        recv = fn.fresh()
        fn.emit(f"{recv} = load {self.ir_type(recv_t, e)}, "
                f"ptr {ptr}")
        recv_node = e["fn"]["e"]
        if recv_node.get("moved_from"):
            # Non-test methods move the receiver in; the
            # payload ownership transfers to the result.
            self.mark_moved(fn, recv_node["moved_from"], ptr)
        tag = self.extract(fn, recv_t, recv, 0, e)
        if method in ("isSome", "isOk", "isNone", "isErr"):
            # Borrowed test: a place receiver keeps ownership;
            # a fresh temporary's payload drops after it.
            if self.is_fresh_owned(fn, recv_node):
                self.track_temp(fn, recv_t, recv)
            if method in ("isSome", "isOk"):
                return tag
            out = fn.fresh()
            fn.emit(f"{out} = xor i1 {tag}, true")
            return out
        if method in ("unwrap", "expect"):
            bad_l = fn.fresh_label("unwrap.bad")
            ok_l = fn.fresh_label("unwrap.ok")
            fn.emit(f"br i1 {tag}, label %{ok_l}, "
                    f"label %{bad_l}")
            fn.terminated = True
            fn.block(bad_l)
            if method == "expect":
                # Lazy like C: msg only runs on failure.
                msg = self.gen_expr(fn, args[0])
            else:
                msg = self.str_const(
                    "unwrap of None" if family == "Option"
                    else "unwrap of Err")
            fn.emit(f"call void @kat_llvm_panic_at"
                    f"(ptr {msg}, {self.loc_args(e)})")
            fn.emit("unreachable")
            fn.terminated = True
            fn.block(ok_l)
            return self.extract(fn, recv_t, recv, 1, e)
        if method == "unwrapOr":
            # Eager like C: default runs either way. The
            # unused side drops: default on Some/Ok, the Err
            # payload on Err (Option's None carries nothing).
            dflt = self.gen_expr(fn, args[0])
            dflt = self.coerce(fn, dflt,
                               self.expr_type(fn, args[0]),
                               ok_t, e)
            payload = self.extract(fn, recv_t, recv, 1, e)

            def take_payload():
                self.emit_drop_value(fn, ok_t, dflt)
                return payload

            def take_dflt():
                if err_t is not None:
                    err_v = self.extract(fn, recv_t, recv,
                                         2, e)
                    self.emit_drop_value(fn, err_t, err_v)
                return dflt

            return self.branch_phi(
                fn, tag, self.ir_type(ok_t, e),
                take_payload, take_dflt, "unwrapOr")
        if method == "unwrapOrDefault":
            # Slice 36: default built only on None/Err; the
            # Err payload drops there.
            payload = self.extract(fn, recv_t, recv, 1, e)

            def take_dflt():
                if err_t is not None:
                    err_v = self.extract(fn, recv_t, recv,
                                         2, e)
                    self.emit_drop_value(fn, err_t, err_v)
                return self.emit_default_value(
                    fn, e.get("default_type") or ok_t, e)

            return self.branch_phi(
                fn, tag, self.ir_type(ok_t, e),
                lambda: payload, take_dflt, "unwrapOrDefault")
        if method == "okOr":
            out_t = _base(e.get("type"))
            payload = self.extract(fn, recv_t, recv, 1, e)

            def make_ok():
                return self.make_tagged(fn, out_t, "true",
                                        [(1, ok_t, payload)], e)

            def make_err():
                # Lazy like C: error only built on None.
                ev = self.gen_expr(fn, args[0])
                ev = self.coerce(fn, ev,
                                 self.expr_type(fn, args[0]),
                                 _result_parts(out_t)[1], e)
                return self.make_tagged(
                    fn, out_t, "false",
                    [(2, _result_parts(out_t)[1], ev)], e)

            return self.branch_phi(fn, tag,
                                   self.ir_type(out_t, e),
                                   make_ok, make_err, "okOr")
        if method == "withContext":
            if err_t != "str":
                raise LlvmUnsupported(
                    f"withContext on {recv_t} is not in the "
                    f"LLVM backend yet (slice 5: "
                    f"Result<T, str>)", e.get("line"))
            err_v = self.extract(fn, recv_t, recv, 2, e)

            def make_err():
                # Lazy like C: context only built on Err.
                ctx = self.gen_expr(fn, args[0])
                pre = fn.fresh()
                fn.emit(f"{pre} = call ptr @kat_llvm_concat"
                        f"(ptr {ctx}, "
                        f"ptr {self.str_const(': ')})")
                msg = fn.fresh()
                fn.emit(f"{msg} = call ptr @kat_llvm_concat"
                        f"(ptr {pre}, ptr {err_v})")
                if self.is_fresh_owned(fn, args[0]):
                    self.track_temp(fn, "str", ctx)
                self.track_temp(fn, "str", pre)
                self.emit_drop_value(fn, "str", err_v)
                return self.make_tagged(fn, recv_t, "false",
                                        [(2, "str", msg)], e)

            return self.branch_phi(fn, tag,
                                   self.ir_type(recv_t, e),
                                   lambda: recv, make_err,
                                   "withContext")
        if method in ("ok", "err"):
            # The payload that does not convert drops.
            out_t = _base(e.get("type"))
            if method == "ok":
                payload = self.extract(fn, recv_t, recv, 1, e)
                err_v = self.extract(fn, recv_t, recv, 2, e)
                return self.branch_phi(
                    fn, tag, self.ir_type(out_t, e),
                    lambda: self.make_tagged(
                        fn, out_t, "true",
                        [(1, ok_t, payload)], e),
                    lambda: (self.emit_drop_value(
                        fn, err_t, err_v),
                        self.make_tagged(fn, out_t, "false",
                                         [], e))[1],
                    "okconv")
            payload = self.extract(fn, recv_t, recv, 2, e)
            ok_v = self.extract(fn, recv_t, recv, 1, e)
            return self.branch_phi(
                fn, tag, self.ir_type(out_t, e),
                lambda: (self.emit_drop_value(fn, ok_t, ok_v),
                         self.make_tagged(fn, out_t, "false",
                                          [], e))[1],
                lambda: self.make_tagged(
                    fn, out_t, "true",
                    [(1, err_t, payload)], e),
                "errconv")
        if method == "flatten":
            out_t = _base(e.get("type"))
            inner = self.extract(fn, recv_t, recv, 1, e)
            if family == "Option":
                inner_t = ok_t
                itag = self.extract(fn, inner_t, inner, 0, e)
                both = fn.fresh()
                fn.emit(f"{both} = and i1 {tag}, {itag}")
                payload = self.extract(fn, inner_t, inner, 1, e)
                return self.make_tagged(
                    fn, out_t, both,
                    [(1, _option_elem(out_t), payload)], e)
            # Result<Result<T, E>, E>: outer Err wins as-is,
            # outer Ok passes the inner Result through.
            err_v = self.extract(fn, recv_t, recv, 2, e)

            def make_err():
                return self.make_tagged(fn, out_t, "false",
                                        [(2, err_t, err_v)], e)

            return self.branch_phi(fn, tag,
                                   self.ir_type(out_t, e),
                                   lambda: inner, make_err,
                                   "flatten")
        if method in ("isSomeAnd", "isOkAnd", "isErrAnd",
                      "filter", "inspect", "inspectErr",
                      "map", "mapErr", "andThen",
                      "unwrapOrElse", "okOrElse"):
            # Slice 9 closure combinators. Receiver first,
            # closure value second (always evaluated, like
            # C's kat_cl), call only on the matching variant.
            cl_type = e.get("closure_type")
            fp = _fn_type_parts(cl_type)
            if fp is None:
                raise LlvmUnsupported(
                    f"{family}.{method}() closure is not in "
                    f"the LLVM backend yet (slice 9)",
                    e.get("line"))
            cl_val = self.gen_expr(fn, args[0])
            out_t = _base(e.get("type"))
            err_payload = method in ("isErrAnd", "inspectErr",
                                     "mapErr") or \
                (method == "unwrapOrElse"
                 and family == "Result")
            payload_t = err_t if err_payload else ok_t
            payload_idx = 2 if err_payload else 1
            payload = self.extract(fn, recv_t, recv,
                                   payload_idx, e)

            def lent():
                # Predicate/tap argument: owned payload lent
                # as &T (payload slot address), copy/str by
                # value -- exactly the checker's param type.
                pt = fp[0][0]
                if _is_ref_scalar(pt):
                    p = fn.fresh()
                    fn.emit(f"{p} = getelementptr "
                            f"{self.ir_type(recv_t, e)}, "
                            f"ptr {ptr}, i32 0, "
                            f"i32 {payload_idx}")
                    return "ptr", p
                return self.ir_type(pt, e), payload

            def by_value():
                # map/andThen/mapErr/unwrapOrElse(Result):
                # payload moves into the closure by value.
                return self.ir_type(payload_t, e), payload

            def call_with(arg):
                return self.call_closure_val(
                    fn, cl_val, cl_type, [arg] if arg else [],
                    e)

            if method in ("isSomeAnd", "isOkAnd", "isErrAnd"):
                cond = tag
                if method == "isErrAnd":
                    cond = fn.fresh()
                    fn.emit(f"{cond} = xor i1 {tag}, true")
                out = self.branch_phi(
                    fn, cond, "i1",
                    lambda: call_with(lent()),
                    lambda: "false", "isand")
                if self.is_fresh_owned(fn, recv_node):
                    self.track_temp(fn, recv_t, recv)
                return out
            if method == "filter":
                def keep():
                    pred = call_with(lent())

                    def reject():
                        # Rejected payload drops.
                        self.emit_drop_value(fn, ok_t, payload)
                        return self.make_tagged(
                            fn, recv_t, "false", [], e)

                    return self.branch_phi(
                        fn, pred, self.ir_type(recv_t, e),
                        lambda: recv, reject, "filter")
                return self.branch_phi(
                    fn, tag, self.ir_type(recv_t, e), keep,
                    lambda: self.make_tagged(
                        fn, recv_t, "false", [], e),
                    "filter")
            if method in ("inspect", "inspectErr"):
                cond = tag
                if method == "inspectErr":
                    cond = fn.fresh()
                    fn.emit(f"{cond} = xor i1 {tag}, true")

                def tap():
                    call_with(lent())
                    return recv

                return self.branch_phi(
                    fn, cond, self.ir_type(recv_t, e), tap,
                    lambda: recv, "inspect")
            if method == "map":
                new_t = _option_elem(out_t) if \
                    family == "Option" else \
                    _result_parts(out_t)[0]

                def make_map():
                    val = call_with(by_value())
                    return self.make_tagged(
                        fn, out_t, "true",
                        [(1, new_t, val)], e)

                def make_bad():
                    if family == "Option":
                        return self.make_tagged(
                            fn, out_t, "false", [], e)
                    err_v = self.extract(fn, recv_t, recv,
                                         2, e)
                    return self.make_tagged(
                        fn, out_t, "false",
                        [(2, err_t, err_v)], e)

                return self.branch_phi(
                    fn, tag, self.ir_type(out_t, e),
                    make_map, make_bad, "optmap")
            if method == "mapErr":
                new_err_t = _result_parts(out_t)[1]

                def make_ok():
                    ok_v = self.extract(fn, recv_t, recv,
                                        1, e)
                    return self.make_tagged(
                        fn, out_t, "true",
                        [(1, ok_t, ok_v)], e)

                def make_err():
                    val = call_with(by_value())
                    return self.make_tagged(
                        fn, out_t, "false",
                        [(2, new_err_t, val)], e)

                return self.branch_phi(
                    fn, tag, self.ir_type(out_t, e),
                    make_ok, make_err, "maperr")
            if method == "andThen":
                def make_bad():
                    if family == "Option":
                        return self.make_tagged(
                            fn, out_t, "false", [], e)
                    err_v = self.extract(fn, recv_t, recv,
                                         2, e)
                    return self.make_tagged(
                        fn, out_t, "false",
                        [(2, err_t, err_v)], e)

                return self.branch_phi(
                    fn, tag, self.ir_type(out_t, e),
                    lambda: call_with(by_value()), make_bad,
                    "andthen")
            if method == "unwrapOrElse":
                # payload above is the Err value for Result
                # (the closure argument); the Ok arm needs
                # the Ok payload.
                ok_payload = self.extract(fn, recv_t, recv,
                                          1, e)

                def make_default():
                    if family == "Result":
                        return call_with(by_value())
                    return call_with(None)

                return self.branch_phi(
                    fn, tag, self.ir_type(ok_t, e),
                    lambda: ok_payload, make_default,
                    "unwraporelse")
            # okOrElse
            new_err_t = _result_parts(out_t)[1]

            def make_ok2():
                return self.make_tagged(
                    fn, out_t, "true", [(1, ok_t, payload)], e)

            def make_err2():
                val = call_with(None)
                return self.make_tagged(
                    fn, out_t, "false",
                    [(2, new_err_t, val)], e)

            return self.branch_phi(
                fn, tag, self.ir_type(out_t, e),
                make_ok2, make_err2, "okorelse")
        raise LlvmUnsupported(
            f"{family}.{method}() is not in the LLVM backend "
            f"yet (slices 5+9: isSome/isNone/isOk/isErr/"
            f"isSomeAnd/isOkAnd/isErrAnd/unwrap/expect/"
            f"unwrapOr/unwrapOrElse/okOr/okOrElse/map/"
            f"mapErr/andThen/filter/inspect/inspectErr/ok/"
            f"err/flatten/withContext)",
            e.get("line"))

    def gen_try(self, fn, e):
        inner_t = _base(e.get("inner_type"))
        val = self.gen_expr(fn, e["e"])
        tag = self.extract(fn, inner_t, val, 0, e)
        bad_l = fn.fresh_label("try.bad")
        ok_l = fn.fresh_label("try.ok")
        fn.emit(f"br i1 {tag}, label %{ok_l}, label %{bad_l}")
        fn.terminated = True
        fn.block(bad_l)
        ret_t = fn.ret
        defers_done = False
        if _option_elem(ret_t) is not None:
            bad = self.make_tagged(fn, ret_t, "false", [], e)
        elif _result_parts(ret_t) is not None:
            err_v = self.extract(fn, inner_t, val, 2, e)
            # C runs pending defers/drops before evaluating the
            # returned Err (conversion included); match it so a
            # printing defer and a printing conversion order the
            # same on both backends.
            self.gen_pending_defers(fn)
            defers_done = True
            if e.get("from_fn"):
                # From<E> conversion on the Err path only; the
                # inner error moves into the conversion fn. A
                # generic impl (slice 39) calls its clone.
                fname, fargs = e.get("from_call") or \
                    (e["from_fn"], [])
                if fargs:
                    fname = _mono_name(fname, fargs)
                conv = fn.fresh()
                fn.emit(
                    f"{conv} = call "
                    f"{self.ir_type(_base(e['from_dst']), e)} "
                    f"@kat_fn_{fname}"
                    f"({self.ir_type(_base(e['from_src']), e)} "
                    f"{err_v})")
                err_v = conv
            bad = self.make_tagged(
                fn, ret_t, "false",
                [(2, _result_parts(ret_t)[1], err_v)], e)
        else:
            raise LlvmUnsupported(
                f"? in a fn returning {ret_t} is not in the "
                f"LLVM backend yet", e.get("line"))
        if not defers_done:
            self.gen_pending_defers(fn)
        if not fn.terminated:
            fn.emit(f"ret {self.ir_type(ret_t, e)} {bad}")
        fn.terminated = True
        fn.block(ok_l)
        return self.extract(fn, inner_t, val, 1, e)

    def gen_orelse(self, fn, e):
        inner_t = _base(e.get("inner_type"))
        oe = _option_elem(inner_t)
        rp = _result_parts(inner_t)
        ok_t = oe if oe is not None else rp[0]
        val = self.gen_expr(fn, e["e"])
        tag = self.extract(fn, inner_t, val, 0, e)
        payload = self.extract(fn, inner_t, val, 1, e)
        if "fallback" in e and not e.get("err_name"):
            # Eager like C: fallback runs either way; the
            # unused side drops (fallback on Ok, Err payload
            # on Err), exactly like unwrapOr.
            fb = self.gen_value_as(fn, e["fallback"], ok_t)
            fb = self.coerce(fn, fb,
                             self.expr_type(fn, e["fallback"]),
                             ok_t, e)

            def take_payload():
                self.emit_drop_value(fn, ok_t, fb)
                return payload

            def take_fb():
                if rp is not None:
                    err_v = self.extract(fn, inner_t, val,
                                         2, e)
                    self.emit_drop_value(fn, rp[1], err_v)
                return fb

            return self.branch_phi(
                fn, tag, self.ir_type(ok_t, e),
                take_payload, take_fb, "orelse")
        # Lazy forms: fallback/block/fail only on the bad path,
        # with the error bound when err_name is present.
        bad_l = fn.fresh_label("orelse.bad")
        ok_l = fn.fresh_label("orelse.ok")
        end_l = fn.fresh_label("orelse.end")
        res_slot = None
        if e.get("block_value"):
            # Alloca before the branch: the merge block loads it
            # on both paths, so it must dominate the merge.
            fn.tmp += 1
            res_slot = f"%orelse.res.{fn.tmp}"
            fn.emit(f"{res_slot} = alloca "
                    f"{self.ir_type(ok_t, e)}")
        fn.emit(f"br i1 {tag}, label %{ok_l}, label %{bad_l}")
        fn.terminated = True
        fn.block(bad_l)
        if e.get("err_name"):
            err_t = _base(e.get("err_type"))
            if rp is not None:
                err_v = self.extract(fn, inner_t, val, 2, e)
            else:
                err_v = self.str_const("none")
            fn.tmp += 1
            slot = f"%v.{e['err_name']}.{fn.tmp}"
            fn.emit(f"{slot} = alloca {self.ir_type(err_t, e)}")
            fn.emit(f"store {self.ir_type(err_t, e)} {err_v}, "
                    f"ptr {slot}")
            fn.scopes.append({e["err_name"]: (slot, err_t)})
            fn.defer_scopes.append([False, None, [], []])
            self.register_drop(fn, e["err_name"], err_t, slot)
        try:
            if "fallback" in e:
                fb = self.gen_value_as(fn, e["fallback"], ok_t)
                fb = self.coerce(
                    fn, fb, self.expr_type(fn, e["fallback"]),
                    ok_t, e)
                if e.get("err_name"):
                    # Err binding dies at the merge unless the
                    # fallback moved it out (live flag).
                    self._emit_drops(fn, fn.defer_scopes[-1][3])
                bad_from = self._cur_label(fn)
                fn.branch(end_l)
                fn.block(ok_l)
                ok_from = self._cur_label(fn)
                fn.branch(end_l)
                fn.block(end_l)
                out = fn.fresh()
                fn.emit(f"{out} = phi {self.ir_type(ok_t, e)} "
                        f"[{payload}, %{ok_from}], "
                        f"[{fb}, %{bad_from}]")
                return out
            if "fail" in e:
                if rp is not None:
                    # else fail replaces the error: the
                    # original Err payload drops.
                    err_v = self.extract(fn, inner_t, val,
                                         2, e)
                    self.emit_drop_value(fn, rp[1], err_v)
                ret_t = _base(e.get("fail_ret"))
                if _option_elem(ret_t) is not None:
                    # C drops the message on this path (returns
                    # None); match it exactly.
                    bad = self.make_tagged(fn, ret_t, "false",
                                           [], e)
                elif _result_parts(ret_t) is not None:
                    msg = self.gen_expr(fn, e["fail"])
                    bad = self.make_tagged(
                        fn, ret_t, "false",
                        [(2, _result_parts(ret_t)[1], msg)], e)
                else:
                    raise LlvmUnsupported(
                        f"else fail returning {ret_t} is not "
                        f"in the LLVM backend yet",
                        e.get("line"))
                self.gen_pending_defers(fn)
                if not fn.terminated:
                    fn.emit(f"ret {self.ir_type(ret_t, e)} "
                            f"{bad}")
                fn.terminated = True
                fn.block(ok_l)
                return payload
            # Block form: diverging, or value block (err_name).
            block = e["block"]
            if e.get("block_value"):
                fn.scopes.append({})
                fn.defer_scopes.append([False, None, [], []])
                for st in block.get("stmts", []):
                    if fn.terminated:
                        break
                    if st.get("k") == "orelse_value":
                        v = self.gen_expr(fn, st["expr"])
                        v = self.coerce(
                            fn, v,
                            self.expr_type(fn, st["expr"]),
                            ok_t, e)
                        fn.emit(f"store {self.ir_type(ok_t, e)} "
                                f"{v}, ptr {res_slot}")
                    else:
                        self.gen_stmt(fn, st)
                if not fn.terminated:
                    self._emit_defers(fn, fn.defer_scopes[-1])
                    if not fn.terminated:
                        self._emit_drops(
                            fn, fn.defer_scopes[-1][3])
                fn.defer_scopes.pop()
                if e.get("err_name") and not fn.terminated:
                    # Err binding dies at the merge unless the
                    # block moved it into the value (live flag).
                    self._emit_drops(fn, fn.defer_scopes[-1][3])
                fn.scopes.pop()
                bad_from = self._cur_label(fn)
                fn.branch(end_l)
                fn.block(ok_l)
                fn.emit(f"store {self.ir_type(ok_t, e)} "
                        f"{payload}, ptr {res_slot}")
                fn.branch(end_l)
                fn.block(end_l)
                out = fn.fresh()
                fn.emit(f"{out} = load {self.ir_type(ok_t, e)}, "
                        f"ptr {res_slot}")
                return out
            self.gen_block(fn, block)
            if not fn.terminated:
                # Checker proved divergence; fallthrough is
                # unreachable by construction.
                fn.emit("unreachable")
                fn.terminated = True
            fn.block(ok_l)
            return payload
        finally:
            if e.get("err_name"):
                fn.defer_scopes.pop()
                fn.scopes.pop()

    def gen_interp(self, fn, e):
        # Pieces and intermediate concatenations are fresh
        # temps borrowed by the next concat: drop them at
        # statement end (C hoists the same). A single piece
        # is returned as-is; the caller owns it. A str piece
        # that is a fresh temp ("{strOf(i)}") or a conversion
        # of a non-str value is owned here; an ident/field
        # str piece reads through its owner.
        whole = self.const_str(e)
        if whole is not None:
            return self.str_const(whole)
        pieces = [(k, p) for k, p in e["parts"]
                  if k != "text" or p]
        if len(pieces) > 1:
            return self._gen_interp_fused(fn, pieces)
        multi = len(pieces) > 1
        acc = None
        acc_owned = False
        for kind, part in pieces:
            if kind != "text" and acc is not None and \
                    self.expr_type(fn, part) == "i64" and \
                    not part.get("display_type"):
                # Perf loop 2026-12-23: "item-{i}" fuses like
                # concat + strOf(i64): one alloc for acc+digits.
                if multi and acc_owned:
                    self.track_temp(fn, "str", acc)
                v = self.gen_expr(fn, part)
                t = fn.fresh()
                fn.emit(f"{t} = call ptr "
                        f"@kat_llvm_concat_i64(ptr {acc}, "
                        f"i64 {v})")
                acc = t
                acc_owned = True
                continue
            if kind == "text":
                piece = self.str_const(part)
                owned = False
            else:
                pt = self.expr_type(fn, part)
                piece = self.to_str(fn, part)
                owned = pt != "str" or \
                    self.is_fresh_owned(fn, part)
            if acc is None:
                acc = piece
                acc_owned = owned
            else:
                if multi and acc_owned:
                    self.track_temp(fn, "str", acc)
                if multi and owned:
                    self.track_temp(fn, "str", piece)
                t = fn.fresh()
                fn.emit(f"{t} = call ptr @kat_llvm_concat"
                        f"(ptr {acc}, ptr {piece})")
                acc = t
                acc_owned = True
        return acc if acc is not None else self.str_const("")

    def _gen_interp_fused(self, fn, pieces):
        """Perf (2026-12-24): multi-piece interpolation in ONE
        allocation. The old chain paid an alloc + a drop per
        piece ("item-{i}-{j}" = concat_i64 + concat +
        concat_i64, 146 ms per 1.6M strings where the Vec
        around it cost ~3). Pieces still evaluate strictly
        left to right; only the concatenations fuse: text
        lengths are constants, str pieces strlen, i64 pieces
        render reversed digits into a stack tmp (no strOf
        alloc), then one malloc and a memcpy / i64_copy per
        piece. Owned str pieces track_temp exactly as the
        chain did (dropped at statement end, spilled so the
        malloc's possible collection sees them as roots);
        borrowed pieces read through their owner. Semantics
        match the chain: same bytes, same piece order, one
        fresh owned result."""
        parts = []  # (kind, ptr/tmp, len, ndigits, sign)
        for kind, part in pieces:
            if kind == "text":
                parts.append(("str", self.str_const(part),
                              len(part.encode("utf-8")),
                              None, None))
            elif self.expr_type(fn, part) == "i64" and \
                    not part.get("display_type"):
                v = self.gen_expr(fn, part)
                fn.tmp += 1
                tmp = f"%interp.tmp.{fn.tmp}"
                fn.emit(f"{tmp} = alloca [32 x i8]")
                ndig = fn.fresh()
                fn.emit(f"{ndig} = call i64 "
                        f"@kat_llvm_i64_rev(i64 {v}, "
                        f"ptr {tmp})")
                neg = fn.fresh()
                fn.emit(f"{neg} = icmp slt i64 {v}, 0")
                sign = fn.fresh()
                fn.emit(f"{sign} = zext i1 {neg} to i64")
                length = fn.fresh()
                fn.emit(f"{length} = add i64 {ndig}, {sign}")
                parts.append(("i64", tmp, length, ndig, sign))
            else:
                pt = self.expr_type(fn, part)
                piece = self.to_str(fn, part)
                if pt != "str" or \
                        self.is_fresh_owned(fn, part):
                    self.track_temp(fn, "str", piece)
                length = fn.fresh()
                fn.emit(f"{length} = call i64 @strlen"
                        f"(ptr {piece})")
                parts.append(("str", piece, length,
                              None, None))
        return self._emit_fused_str(fn, parts)

    def _emit_fused_str(self, fn, parts):
        """Fill ONE malloc from pre-evaluated pieces
        (kind, ptr/tmp, len, ndigits, sign): memcpy per str
        piece, i64_copy per i64 piece, NUL at total. Shared
        by fused interpolation and fused concat chains."""
        total = parts[0][2]
        for _k, _p, length, _n, _s in parts[1:]:
            if isinstance(total, int) and \
                    isinstance(length, int):
                total += length
            else:
                t = fn.fresh()
                fn.emit(f"{t} = add i64 {total}, {length}")
                total = t
        cap = fn.fresh()
        fn.emit(f"{cap} = add i64 {total}, 1")
        buf = fn.fresh()
        fn.emit(f"{buf} = call ptr @kat_gc_malloc"
                f"(i64 {cap})")
        off = 0
        for kind, ptr, length, ndig, sign in parts:
            if off == 0:
                dst = buf
            else:
                dst = fn.fresh()
                fn.emit(f"{dst} = getelementptr i8, "
                        f"ptr {buf}, i64 {off}")
            if kind == "i64":
                # Sign byte first; the digit copy overwrites
                # it when sign is 0 (ndig >= 1 always), the
                # same trick kat_llvm_concat_i64 uses.
                fn.emit(f"store i8 45, ptr {dst}")
                ddst = fn.fresh()
                fn.emit(f"{ddst} = getelementptr i8, "
                        f"ptr {dst}, i64 {sign}")
                fn.emit(f"call void @kat_llvm_i64_copy"
                        f"(ptr {ddst}, ptr {ptr}, "
                        f"i64 {ndig})")
            elif length != 0:
                fn.emit(f"call ptr @memcpy(ptr {dst}, "
                        f"ptr {ptr}, i64 {length})")
            if isinstance(off, int) and \
                    isinstance(length, int):
                off += length
            else:
                t = fn.fresh()
                fn.emit(f"{t} = add i64 {off}, {length}")
                off = t
        end = fn.fresh()
        fn.emit(f"{end} = getelementptr i8, ptr {buf}, "
                f"i64 {total}")
        fn.emit(f"store i8 0, ptr {end}")
        return buf

    def _concat_operands(self, fn, e):
        """Flatten a str `+` chain to its operands in
        evaluation (left-to-right) order, or None when e is
        not a 3+-operand chain (2-operand concat already
        fuses via kat_llvm_concat/_i64). Only bin `+` nodes
        whose both sides are str flatten; anything else is
        an operand evaluated as-is."""
        if e.get("k") != "bin" or e.get("op") != "+":
            return None
        if self.expr_type(fn, e["l"]) != "str" or \
                self.expr_type(fn, e["r"]) != "str":
            return None
        ops = []
        for side in (e["l"], e["r"]):
            sub = self._concat_chain(fn, side)
            if sub is not None:
                ops.extend(sub)
            else:
                ops.append(side)
        return ops if len(ops) >= 3 else None

    def _concat_chain(self, fn, e):
        """Operand list of any str `+` node (2+), else None;
        _concat_operands applies the 3+ threshold on top."""
        if e.get("k") != "bin" or e.get("op") != "+":
            return None
        if self.expr_type(fn, e["l"]) != "str" or \
                self.expr_type(fn, e["r"]) != "str":
            return None
        ops = []
        for side in (e["l"], e["r"]):
            sub = self._concat_chain(fn, side)
            if sub is not None:
                ops.extend(sub)
            else:
                ops.append(side)
        return ops

    def _gen_concat_fused(self, fn, operands):
        """Perf (2026-12-24): `a + b + c` in ONE allocation,
        same builder shape as fused interpolation. The old
        chain paid an alloc + a drop per `+` ("item-" +
        strOf(i) + "-" + strOf(j) = concat_i64 + concat +
        concat_i64). Operands evaluate strictly left to
        right; literal operands are constant pieces,
        strOf(i64) renders digits into a stack tmp (no
        strOf alloc), other operands strlen. Fresh owned
        operands track_temp exactly as the chain did
        (dropped at statement end, spilled so a collecting
        malloc sees them as roots); borrowed operands read
        through their owner. Same bytes, same order, one
        fresh owned result."""
        parts = []  # (kind, ptr/tmp, len, ndigits, sign)
        for operand in operands:
            lit = self.const_str(operand)
            if lit is not None:
                parts.append(("str", self.str_const(lit),
                              len(lit.encode("utf-8")),
                              None, None))
                continue
            arg = self._str_of_i64_arg(fn, operand)
            if arg is not None:
                v = self.gen_expr(fn, arg)
                fn.tmp += 1
                tmp = f"%concat.tmp.{fn.tmp}"
                fn.emit(f"{tmp} = alloca [32 x i8]")
                ndig = fn.fresh()
                fn.emit(f"{ndig} = call i64 "
                        f"@kat_llvm_i64_rev(i64 {v}, "
                        f"ptr {tmp})")
                neg = fn.fresh()
                fn.emit(f"{neg} = icmp slt i64 {v}, 0")
                sign = fn.fresh()
                fn.emit(f"{sign} = zext i1 {neg} to i64")
                length = fn.fresh()
                fn.emit(f"{length} = add i64 {ndig}, {sign}")
                parts.append(("i64", tmp, length, ndig, sign))
                continue
            piece = self.gen_expr(fn, operand)
            if self.is_fresh_owned(fn, operand):
                self.track_temp(fn, "str", piece)
            length = fn.fresh()
            fn.emit(f"{length} = call i64 @strlen"
                    f"(ptr {piece})")
            parts.append(("str", piece, length, None, None))
        return self._emit_fused_str(fn, parts)

    def trait_fn_name(self, t, trait, method):
        """Slice 32: IR fn name of t's impl trait method, or None."""
        t = _base(t or "")
        if t in ("i64", "f64", "bool", "str"):
            return None
        gp = _generic_parts(t)
        base = (gp[0] if gp else t).split(".")[-1]
        name = f"{base}__{method}"
        if gp and name in self.generic_fn_names:
            name = _mono_name(name, gp[1])
        decl = self.fns.get(name)
        if decl is None or decl.get("trait_impl") != trait:
            return None
        return name

    def trait_call(self, fn, t, trait, method, l, r, node):
        """Call impl eq/cmp on two values: spill both, pass
        pointers (self/other are borrows)."""
        name = self.trait_fn_name(t, trait, method)
        irt = self.ir_type(t, node)
        slots = []
        for v in (l, r):
            fn.tmp += 1
            slot = f"%trait.arg.{fn.tmp}"
            fn.emit(f"{slot} = alloca {irt}")
            fn.emit(f"store {irt} {v}, ptr {slot}")
            slots.append(slot)
        ret = "i1" if method == "eq" else "i64"
        out = fn.fresh()
        fn.emit(f"{out} = call {ret} @kat_fn_{name}"
                f"(ptr {slots[0]}, ptr {slots[1]})")
        return out

    def emit_clone_value(self, fn, t, val, node=None):
        """Slice 36: fresh independent owned copy of val
        (checker proved t cloneable), mirroring C clone_expr:
        str deep copy, copy/plain bitwise (retained when
        refcounted), impl Clone call, containers/Option/
        Result/array recursively."""
        t = _base(t)
        if t == "str":
            return self._deep_copy_str(fn, val)
        impl = self.trait_fn_name(t, "Clone", "clone")
        if impl:
            irt = self.ir_type(t, node)
            fn.tmp += 1
            slot = f"%clone.arg.{fn.tmp}"
            fn.emit(f"{slot} = alloca {irt}")
            fn.emit(f"store {irt} {val}, ptr {slot}")
            out = fn.fresh()
            fn.emit(f"{out} = call {irt} @kat_fn_{impl}"
                    f"(ptr {slot})")
            return out
        elem = _vec_elem(t)
        if elem is not None:
            fn.tmp += 1
            slot = f"%clone.vec.{fn.tmp}"
            fn.emit(f"{slot} = alloca %kat.vec")
            fn.emit(f"store %kat.vec {val}, ptr {slot}")
            size = self.elem_size(fn, elem, node)
            out = fn.fresh()
            fn.emit(f"{out} = call %kat.vec "
                    f"@kat_llvm_vec_clone(ptr {slot}, "
                    f"i64 {size})")
            # Buffer memcpy copied elements shallowly; replace
            # each with its clone (str/impl/nested), retaining
            # refcounted copies. Plain copy elems are already
            # independent and skip the loop entirely.
            if elem == "str" or self.needs_retain(elem) or \
                    self.trait_fn_name(elem, "Clone", "clone") or \
                    _vec_elem(elem) is not None or \
                    _map_parts(elem) is not None or \
                    _option_elem(elem) is not None or \
                    _result_parts(elem) is not None or \
                    _array_parts(elem) is not None:
                fn.tmp += 1
                oslot = f"%clone.vec.out.{fn.tmp}"
                fn.emit(f"{oslot} = alloca %kat.vec")
                fn.emit(f"store %kat.vec {out}, ptr {oslot}")
                data = self.vec_data(fn, oslot)
                length = self.vec_len(fn, oslot)
                irt = self.field_ir_type(elem, node)

                def fix(ep):
                    ev = fn.fresh()
                    fn.emit(f"{ev} = load {irt}, ptr {ep}")
                    cv = self.emit_clone_value(
                        fn, elem, ev, node)
                    fn.emit(f"store {irt} {cv}, ptr {ep}")

                self._drop_loop(fn, data, length, irt, fix,
                                by_ptr=True)
                out = fn.fresh()
                fn.emit(f"{out} = load %kat.vec, ptr {oslot}")
            return out
        mp = _map_parts(t)
        if mp is not None:
            info = self.map_info(t, node)
            fn.tmp += 1
            slot = f"%clone.map.{fn.tmp}"
            fn.emit(f"{slot} = alloca %kat.map")
            fn.emit(f"store %kat.map {val}, ptr {slot}")
            entries, cap = self._map_entries_cap(fn, slot)
            fn.tmp += 1
            oslot = f"%clone.map.out.{fn.tmp}"
            fn.emit(f"{oslot} = alloca %kat.map")
            fn.emit(f"store %kat.map zeroinitializer, "
                    f"ptr {oslot}")

            def body(ep):
                key = self._map_entry_load(
                    fn, info, ep, 0, mp[0], node)
                v = self._map_entry_load(
                    fn, info, ep, 1, mp[1], node)
                fn.emit(
                    f"call void @{info['prefix']}_set"
                    f"(ptr {oslot}, "
                    f"{self.ir_type(mp[0], node)} {key}, "
                    f"{self.ir_type(mp[1], node)} {v})")

            self._map_for_each(fn, entries, cap, info, body,
                               "clone.map")
            out = fn.fresh()
            fn.emit(f"{out} = load %kat.map, ptr {oslot}")
            return out
        oe = _option_elem(t)
        rp = _result_parts(t)
        if oe is not None or rp is not None:
            ok_t = oe if oe is not None else rp[0]
            tag = self.extract(fn, t, val, 0, node)
            payload = self.extract(fn, t, val, 1, node)

            def make_ok():
                cv = self.emit_clone_value(
                    fn, ok_t, payload, node)
                return self.make_tagged(
                    fn, t, "true", [(1, ok_t, cv)], node)

            def make_bad():
                if rp is None:
                    return self.make_tagged(
                        fn, t, "false", [], node)
                err_v = self.extract(fn, t, val, 2, node)
                cv = self.emit_clone_value(
                    fn, rp[1], err_v, node)
                return self.make_tagged(
                    fn, t, "false", [(2, rp[1], cv)], node)

            return self.branch_phi(
                fn, tag, self.ir_type(t, node),
                make_ok, make_bad, "clone.opt")
        ap = _array_parts(t)
        if ap is not None:
            irt = self.ir_type(t, node)
            acc = "zeroinitializer"
            for i in range(ap[1]):
                ev = fn.fresh()
                fn.emit(f"{ev} = extractvalue {irt} {val}, {i}")
                cv = self.emit_clone_value(fn, ap[0], ev, node)
                out = fn.fresh()
                fn.emit(f"{out} = insertvalue {irt} {acc}, "
                        f"{self.field_ir_type(ap[0], node)} "
                        f"{cv}, {i}")
                acc = out
            return acc
        self.emit_retain_value(fn, t, val)
        return val

    def emit_default_value(self, fn, t, node=None):
        """Slice 36: Default::default() of t (checker proved
        t defaultable), mirroring C default_expr."""
        t = _base(t)
        impl = self.trait_fn_name(t, "Default", "default")
        if impl:
            out = fn.fresh()
            fn.emit(f"{out} = call {self.ir_type(t, node)} "
                    f"@kat_fn_{impl}()")
            return out
        if t in ("i64", "bool"):
            return "0" if t == "i64" else "false"
        if t == "f64":
            return _float_const(0.0)
        if t == "str":
            return self.str_const("")
        if _vec_elem(t) is not None or _map_parts(t) is not None:
            if _map_parts(t) is not None:
                self.map_info(t, node)
            return "zeroinitializer"
        if _option_elem(t) is not None:
            return self.make_tagged(fn, t, "false", [], node)
        ap = _array_parts(t)
        if ap is not None:
            irt = self.ir_type(t, node)
            acc = "zeroinitializer"
            for i in range(ap[1]):
                dv = self.emit_default_value(fn, ap[0], node)
                out = fn.fresh()
                fn.emit(f"{out} = insertvalue {irt} {acc}, "
                        f"{self.field_ir_type(ap[0], node)} "
                        f"{dv}, {i}")
                acc = out
            return acc
        return "zeroinitializer"

    def display_fn_name(self, t):
        """Slice 31: IR fn name of t's Display impl, or None."""
        t = _base(t or "")
        if t in ("i64", "f64", "bool", "str"):
            return None
        gp = _generic_parts(t)
        base = (gp[0] if gp else t).split(".")[-1]
        name = f"{base}__display"
        if gp and name in self.generic_fn_names:
            name = _mono_name(name, gp[1])
        decl = self.fns.get(name)
        if decl is None or \
                decl.get("trait_impl") != "Display":
            return None
        return name

    def gen_display(self, fn, e, t):
        name = self.display_fn_name(t)
        ptr, _ = self.gen_place(fn, e, track_fresh=True)
        out = fn.fresh()
        fn.emit(f"{out} = call ptr @kat_fn_{name}"
                f"(ptr {ptr})")
        return out

    def to_str(self, fn, e):
        t = self.expr_type(fn, e)
        if e.get("display_type") and \
                self.display_fn_name(t):
            return self.gen_display(fn, e, t)
        val = self.gen_expr(fn, e)
        if t != "str" and self.is_fresh_owned(fn, e):
            # strOf(Some(makeStr())) / "{maybe()}": the
            # source temp is only read by the conversion.
            # (t == str returns val itself: caller owns it.)
            self.track_temp(fn, t, val)
        return self.to_str_val(fn, t, val, e)

    def concat_drop(self, fn, a, b, drop_a=True, drop_b=True):
        """kat_llvm_concat + drop owned inputs now (registry-
        safe on literals): loop-safe, unlike track_temp whose
        slot only drops the last iteration's string."""
        out = fn.fresh()
        fn.emit(f"{out} = call ptr @kat_llvm_concat"
                f"(ptr {a}, ptr {b})")
        if drop_a:
            self.emit_drop_value(fn, "str", a)
        if drop_b:
            self.emit_drop_value(fn, "str", b)
        return out

    def show_val(self, fn, t, val, node=None):
        """Slice 88 nested rendering: str quoted, Display impl
        wins, aggregates bracketed -- C's kat_show_* format.
        Returns a fresh owned str (or a literal)."""
        t = _base(t)
        if t == "str":
            q = self.str_const(chr(34))
            body = self.concat_drop(fn, q, val, drop_b=False)
            return self.concat_drop(fn, body, q)
        name = self.display_fn_name(t)
        if name:
            fn.tmp += 1
            slot = f"%show.arg.{fn.tmp}"
            fn.emit(f"{slot} = alloca {self.ir_type(t, node)}")
            fn.emit(f"store {self.ir_type(t, node)} {val}, "
                    f"ptr {slot}")
            out = fn.fresh()
            fn.emit(f"{out} = call ptr @kat_fn_{name}"
                    f"(ptr {slot})")
            return out
        return self.to_str_val(fn, t, val, node)

    def showable_llvm(self, t, seen=None):
        """Mirror of katc Checker.show_blocker is None."""
        t = _base(t)
        if t in ("i64", "f64", "bool", "str"):
            return True
        if self.display_fn_name(t):
            return True
        ap = _array_parts(t)
        if ap is not None:
            return self.showable_llvm(ap[0], seen)
        elem = _vec_elem(t)
        if elem is not None:
            return self.showable_llvm(elem, seen)
        mp = _map_parts(t)
        if mp is not None:
            return (self.showable_llvm(mp[0], seen) and
                    self.showable_llvm(mp[1], seen))
        if t in self.structs:
            seen = seen or set()
            if t in seen:
                return True
            seen = seen | {t}
            return all(self.showable_llvm(ft, seen)
                       for _, ft in
                       self.structs[t].get("fields", []))
        return t in self.enums or \
            _option_elem(t) is not None or \
            _result_parts(t) is not None

    def to_str_val(self, fn, t, val, node=None):
        # Slice 88: LLVM rendering inlines per type, so a
        # recursive aggregate (Node { kids: Vec<Node> })
        # would generate IR forever. C renders it through a
        # recursive kat_show_* helper; here it is a pointed
        # unsupported until LLVM grows show functions.
        t = _base(t)
        if t not in ("i64", "f64", "bool", "str"):
            stack = getattr(self, "_show_stack", None)
            if stack is None:
                stack = self._show_stack = []
            if t in stack:
                raise LlvmUnsupported(
                    f"rendering recursive type {t} is not in "
                    f"the LLVM backend yet (slice 88: the C99 "
                    f"backend renders it; LLVM inlines "
                    f"rendering per type)",
                    (node or {}).get("line"))
            stack.append(t)
            try:
                return self._to_str_val_inner(fn, t, val, node)
            finally:
                stack.pop()
        return self._to_str_val_inner(fn, t, val, node)

    def _to_str_val_inner(self, fn, t, val, node=None):
        t = _base(t)
        if _option_elem(t) is not None or \
                _result_parts(t) is not None:
            return self.tagged_to_str(fn, t, val, node)
        if t in self.enums:
            return self.enum_to_str(fn, t, val, node)
        if t in self.structs:
            fields = self.structs[t].get("fields", [])
            if not fields:
                return self.str_const(t + " {}")
            acc = self.str_const(t + " { ")
            for i, (fname, ft) in enumerate(fields):
                if i:
                    acc = self.concat_drop(
                        fn, acc, self.str_const(", "))
                acc = self.concat_drop(
                    fn, acc, self.str_const(fname + ": "))
                fv = self.extract(fn, t, val, i, node)
                acc = self.concat_drop(
                    fn, acc, self.show_val(fn, ft, fv, node))
            return self.concat_drop(
                fn, acc, self.str_const(" }"))
        ap = _array_parts(t)
        if ap is not None:
            acc = self.str_const("[")
            for i in range(ap[1]):
                if i:
                    acc = self.concat_drop(
                        fn, acc, self.str_const(", "))
                ev = self.extract(fn, t, val, i, node)
                acc = self.concat_drop(
                    fn, acc,
                    self.show_val(fn, ap[0], ev, node))
            return self.concat_drop(
                fn, acc, self.str_const("]"))
        if _map_parts(t) is not None:
            return self.map_to_str(fn, t, val, node)
        elem = _vec_elem(t)
        if elem is not None:
            data = self.extract(fn, t, val, 0, node)
            length = self.extract(fn, t, val, 1, node)
            fn.tmp += 1
            acc_slot = f"%show.acc.{fn.tmp}"
            idx_slot = f"%show.idx.{fn.tmp}"
            fn.emit(f"{acc_slot} = alloca ptr")
            fn.emit(f"store ptr {self.str_const('[')}, "
                    f"ptr {acc_slot}")
            fn.emit(f"{idx_slot} = alloca i64")
            fn.emit(f"store i64 0, ptr {idx_slot}")
            cond_l = fn.fresh_label("show.cond")
            body_l = fn.fresh_label("show.body")
            inc_l = fn.fresh_label("show.inc")
            end_l = fn.fresh_label("show.end")
            fn.branch(cond_l)
            fn.block(cond_l)
            cur = fn.fresh()
            fn.emit(f"{cur} = load i64, ptr {idx_slot}")
            cmp_t = fn.fresh()
            fn.emit(f"{cmp_t} = icmp slt i64 {cur}, {length}")
            fn.emit(f"br i1 {cmp_t}, label %{body_l}, "
                    f"label %{end_l}")
            fn.terminated = True
            fn.block(body_l)
            acc = fn.fresh()
            fn.emit(f"{acc} = load ptr, ptr {acc_slot}")
            first = fn.fresh()
            fn.emit(f"{first} = icmp eq i64 {cur}, 0")
            acc = self.branch_phi(
                fn, first, "ptr", lambda: acc,
                lambda: self.concat_drop(
                    fn, acc, self.str_const(", ")),
                "showsep")
            ep = fn.fresh()
            fn.emit(f"{ep} = getelementptr "
                    f"{self.field_ir_type(elem, node)}, "
                    f"ptr {data}, i64 {cur}")
            ev = fn.fresh()
            fn.emit(f"{ev} = load "
                    f"{self.field_ir_type(elem, node)}, "
                    f"ptr {ep}")
            piece = self.show_val(fn, elem, ev, node)
            acc = self.concat_drop(fn, acc, piece)
            fn.emit(f"store ptr {acc}, ptr {acc_slot}")
            fn.branch(inc_l)
            fn.block(inc_l)
            cur = fn.fresh()
            fn.emit(f"{cur} = load i64, ptr {idx_slot}")
            nxt = fn.fresh()
            fn.emit(f"{nxt} = add i64 {cur}, 1")
            fn.emit(f"store i64 {nxt}, ptr {idx_slot}")
            fn.branch(cond_l)
            fn.block(end_l)
            acc = fn.fresh()
            fn.emit(f"{acc} = load ptr, ptr {acc_slot}")
            return self.concat_drop(
                fn, acc, self.str_const("]"))
        if t == "str":
            return val
        if t == "i64":
            out = fn.fresh()
            fn.emit(f"{out} = call ptr @kat_llvm_i64_str"
                    f"(i64 {val})")
            return out
        if t == "f64":
            out = fn.fresh()
            fn.emit(f"{out} = call ptr @kat_llvm_f64_str"
                    f"(double {val})")
            return out
        if t == "bool":
            out = fn.fresh()
            fn.emit(f"{out} = select i1 {val}, "
                    f"ptr {self.str_const('true')}, "
                    f"ptr {self.str_const('false')}")
            return out
        raise LlvmUnsupported(f"interpolating {t} is not in "
                              f"the LLVM backend yet",
                              (node or {}).get("line"))

    def map_to_str(self, fn, t, val, node=None):
        """Slice 91: Map rendering sorted by key, C's
        kat_show_Map format -- ["kaity": 15], [:] empty.
        Keys render once into a kat_gc_malloc array (scanned
        in #nonstrict, registry-freed in #strict) and double
        as the sort key when the key type has no natural
        order: i64/bool numeric, str bytewise, impl Ord cmp
        when present, else rendered key text; entry index
        breaks ties, so output is deterministic."""
        key_t, val_t = _map_parts(t)
        info = self.map_info(t, node)
        entry = info["entry"]
        fn.tmp += 1
        slot = f"%show.map.{fn.tmp}"
        fn.emit(f"{slot} = alloca %kat.map")
        fn.emit(f"store %kat.map {val}, ptr {slot}")
        entries, cap = self._map_entries_cap(fn, slot)
        length = self.map_len(fn, slot)
        empty = fn.fresh()
        fn.emit(f"{empty} = icmp eq i64 {length}, 0")

        def load_i64(p):
            out = fn.fresh()
            fn.emit(f"{out} = load i64, ptr {p}")
            return out

        def load_ptr(p):
            out = fn.fresh()
            fn.emit(f"{out} = load ptr, ptr {p}")
            return out

        def arr_at(arr, i, irt="i64"):
            out = fn.fresh()
            fn.emit(f"{out} = getelementptr {irt}, ptr {arr}, "
                    f"i64 {i}")
            return out

        def entry_at(i):
            out = fn.fresh()
            fn.emit(f"{out} = getelementptr {entry}, "
                    f"ptr {entries}, i64 {i}")
            return out

        def entry_field(ep, idx, ft):
            p = fn.fresh()
            fn.emit(f"{p} = getelementptr {entry}, ptr {ep}, "
                    f"i32 0, i32 {idx}")
            out = fn.fresh()
            fn.emit(f"{out} = load {self.ir_type(ft, node)}, "
                    f"ptr {p}")
            return out

        def loop(hint, cond_gen, body_gen):
            cond_l = fn.fresh_label(hint + ".cond")
            body_l = fn.fresh_label(hint + ".body")
            end_l = fn.fresh_label(hint + ".end")
            fn.branch(cond_l)
            fn.block(cond_l)
            cond = cond_gen()
            fn.emit(f"br i1 {cond}, label %{body_l}, "
                    f"label %{end_l}")
            fn.terminated = True
            fn.block(body_l)
            body_gen()
            if not fn.terminated:
                fn.branch(cond_l)
            fn.block(end_l)

        def body():
            fn.tmp += 1
            tag = fn.tmp
            bytes_ = fn.fresh()
            fn.emit(f"{bytes_} = mul i64 {length}, 8")
            idx_arr = fn.fresh()
            fn.emit(f"{idx_arr} = call ptr @kat_gc_malloc"
                    f"(i64 {bytes_})")
            ks_arr = fn.fresh()
            fn.emit(f"{ks_arr} = call ptr @kat_gc_malloc"
                    f"(i64 {bytes_})")
            n_slot = f"%show.map.n.{tag}"
            i_slot = f"%show.map.i.{tag}"
            j_slot = f"%show.map.j.{tag}"
            acc_slot = f"%show.map.acc.{tag}"
            for p_, irt, init in ((n_slot, "i64", "0"),
                                  (i_slot, "i64", "0"),
                                  (j_slot, "i64", "0")):
                fn.emit(f"{p_} = alloca {irt}")
                fn.emit(f"store {irt} {init}, ptr {p_}")
            fn.emit(f"{acc_slot} = alloca ptr")
            fn.emit(f"store ptr {self.str_const('[')}, "
                    f"ptr {acc_slot}")

            def collect_cond():
                cur = load_i64(i_slot)
                out = fn.fresh()
                fn.emit(f"{out} = icmp slt i64 {cur}, {cap}")
                return out

            def collect_body():
                cur = load_i64(i_slot)
                ep = entry_at(cur)
                used = self.emit_map_used(fn, info, ep)
                do_l = fn.fresh_label("showmap.take")
                inc_l = fn.fresh_label("showmap.next")
                fn.emit(f"br i1 {used}, label %{do_l}, "
                        f"label %{inc_l}")
                fn.terminated = True
                fn.block(do_l)
                n = load_i64(n_slot)
                fn.emit(f"store i64 {cur}, "
                        f"ptr {arr_at(idx_arr, n)}")
                key = entry_field(ep, 0, key_t)
                rendered = self.show_val(fn, key_t, key, node)
                fn.emit(f"store ptr {rendered}, "
                        f"ptr {arr_at(ks_arr, n, 'ptr')}")
                nxt = fn.fresh()
                fn.emit(f"{nxt} = add i64 {n}, 1")
                fn.emit(f"store i64 {nxt}, ptr {n_slot}")
                fn.branch(inc_l)
                fn.block(inc_l)
                cur = load_i64(i_slot)
                nxt = fn.fresh()
                fn.emit(f"{nxt} = add i64 {cur}, 1")
                fn.emit(f"store i64 {nxt}, ptr {i_slot}")

            loop("showmap.collect", collect_cond, collect_body)
            n = load_i64(n_slot)

            def key_cmp(jm1, j):
                """i64 cmp of the entries at sort positions
                jm1 and j (registers)."""
                if key_t not in ("i64", "bool", "str") and \
                        not self.trait_fn_name(
                            key_t, "Ord", "cmp"):
                    a = load_ptr(arr_at(ks_arr, jm1, "ptr"))
                    b = load_ptr(arr_at(ks_arr, j, "ptr"))
                    c = fn.fresh()
                    fn.emit(f"{c} = call i32 @strcmp"
                            f"(ptr {a}, ptr {b})")
                    out = fn.fresh()
                    fn.emit(f"{out} = sext i32 {c} to i64")
                    return out
                ia = load_i64(arr_at(idx_arr, jm1))
                ib = load_i64(arr_at(idx_arr, j))
                ka = entry_field(entry_at(ia), 0, key_t)
                kb = entry_field(entry_at(ib), 0, key_t)
                if key_t == "str":
                    c = fn.fresh()
                    fn.emit(f"{c} = call i32 @strcmp"
                            f"(ptr {ka}, ptr {kb})")
                    out = fn.fresh()
                    fn.emit(f"{out} = sext i32 {c} to i64")
                    return out
                if key_t in ("i64", "bool"):
                    if key_t == "bool":
                        za, zb = fn.fresh(), fn.fresh()
                        fn.emit(f"{za} = zext i1 {ka} to i64")
                        fn.emit(f"{zb} = zext i1 {kb} to i64")
                        ka, kb = za, zb
                    lt, gt = fn.fresh(), fn.fresh()
                    fn.emit(f"{lt} = icmp slt i64 {ka}, {kb}")
                    fn.emit(f"{gt} = icmp sgt i64 {ka}, {kb}")
                    tmp = fn.fresh()
                    fn.emit(f"{tmp} = select i1 {gt}, i64 1, "
                            f"i64 0")
                    out = fn.fresh()
                    fn.emit(f"{out} = select i1 {lt}, i64 -1, "
                            f"i64 {tmp}")
                    return out
                return self.trait_call(
                    fn, key_t, "Ord", "cmp", ka, kb, node)

            fn.emit(f"store i64 1, ptr {i_slot}")

            def sort_cond():
                cur = load_i64(i_slot)
                out = fn.fresh()
                fn.emit(f"{out} = icmp slt i64 {cur}, {n}")
                return out

            def sort_body():
                cur = load_i64(i_slot)
                fn.emit(f"store i64 {cur}, ptr {j_slot}")
                inner_cond_l = fn.fresh_label("showmap.in.cond")
                inner_body_l = fn.fresh_label("showmap.in.body")
                inner_end_l = fn.fresh_label("showmap.in.end")
                fn.branch(inner_cond_l)
                fn.block(inner_cond_l)
                j = load_i64(j_slot)
                pos = fn.fresh()
                fn.emit(f"{pos} = icmp sgt i64 {j}, 0")
                fn.emit(f"br i1 {pos}, label %{inner_body_l}, "
                        f"label %{inner_end_l}")
                fn.terminated = True
                fn.block(inner_body_l)
                j = load_i64(j_slot)
                jm1 = fn.fresh()
                fn.emit(f"{jm1} = sub i64 {j}, 1")
                cmp_v = key_cmp(jm1, j)
                lt = fn.fresh()
                fn.emit(f"{lt} = icmp slt i64 {cmp_v}, 0")
                eq = fn.fresh()
                fn.emit(f"{eq} = icmp eq i64 {cmp_v}, 0")
                ia = load_i64(arr_at(idx_arr, jm1))
                ib = load_i64(arr_at(idx_arr, j))
                idx_lt = fn.fresh()
                fn.emit(f"{idx_lt} = icmp slt i64 {ia}, {ib}")
                tie = fn.fresh()
                fn.emit(f"{tie} = and i1 {eq}, {idx_lt}")
                stop = fn.fresh()
                fn.emit(f"{stop} = or i1 {lt}, {tie}")
                swap_l = fn.fresh_label("showmap.swap")
                fn.emit(f"br i1 {stop}, label %{inner_end_l}, "
                        f"label %{swap_l}")
                fn.terminated = True
                fn.block(swap_l)
                for arr, irt in ((idx_arr, "i64"),
                                 (ks_arr, "ptr")):
                    pa = arr_at(arr, jm1, irt)
                    pb = arr_at(arr, j, irt)
                    va = fn.fresh()
                    fn.emit(f"{va} = load {irt}, ptr {pa}")
                    vb = fn.fresh()
                    fn.emit(f"{vb} = load {irt}, ptr {pb}")
                    fn.emit(f"store {irt} {vb}, ptr {pa}")
                    fn.emit(f"store {irt} {va}, ptr {pb}")
                nxt = fn.fresh()
                fn.emit(f"{nxt} = sub i64 {j}, 1")
                fn.emit(f"store i64 {nxt}, ptr {j_slot}")
                fn.branch(inner_cond_l)
                fn.block(inner_end_l)
                cur = load_i64(i_slot)
                nxt = fn.fresh()
                fn.emit(f"{nxt} = add i64 {cur}, 1")
                fn.emit(f"store i64 {nxt}, ptr {i_slot}")

            loop("showmap.sort", sort_cond, sort_body)
            fn.emit(f"store i64 0, ptr {j_slot}")

            def render_cond():
                cur = load_i64(j_slot)
                out = fn.fresh()
                fn.emit(f"{out} = icmp slt i64 {cur}, {n}")
                return out

            def render_body():
                j = load_i64(j_slot)
                acc = load_ptr(acc_slot)
                first = fn.fresh()
                fn.emit(f"{first} = icmp eq i64 {j}, 0")
                acc = self.branch_phi(
                    fn, first, "ptr", lambda: acc,
                    lambda: self.concat_drop(
                        fn, acc, self.str_const(", ")),
                    "showmapsep")
                ks = load_ptr(arr_at(ks_arr, j, "ptr"))
                acc = self.concat_drop(fn, acc, ks)
                acc = self.concat_drop(
                    fn, acc, self.str_const(": "))
                ia = load_i64(arr_at(idx_arr, j))
                v = entry_field(entry_at(ia), 1, val_t)
                acc = self.concat_drop(
                    fn, acc, self.show_val(fn, val_t, v, node))
                fn.emit(f"store ptr {acc}, ptr {acc_slot}")
                nxt = fn.fresh()
                fn.emit(f"{nxt} = add i64 {j}, 1")
                fn.emit(f"store i64 {nxt}, ptr {j_slot}")

            loop("showmap.render", render_cond, render_body)
            fn.emit(f"call void @kat_gc_free(ptr {idx_arr})")
            fn.emit(f"call void @kat_gc_free(ptr {ks_arr})")
            acc = load_ptr(acc_slot)
            return self.concat_drop(
                fn, acc, self.str_const("]"))

        return self.branch_phi(
            fn, empty, "ptr",
            lambda: self.str_const("[:]"), body, "showmap")


    def tagged_to_str(self, fn, t, val, node=None):
        """C's enum_name format: Some(1), None, Ok(2),
        Err("bad") -- str payloads quoted, aggregate payloads
        rendered (slice 88), unrenderable as Some(...)."""
        oe = _option_elem(t)
        rp = _result_parts(t)
        ok_t = oe if oe is not None else rp[0]
        ok_name = "Some" if oe is not None else "Ok"
        tag = self.extract(fn, t, val, 0, node)

        def payload_str(pt, idx, name):
            pv = self.extract(fn, t, val, idx, node)
            if self.showable_llvm(pt):
                # Slice 88: aggregate payloads render for
                # real; unrenderable keep Name(...).
                body = self.show_val(fn, pt, pv, node)
            else:
                body = self.str_const("...")
            pre = self.concat_drop(
                fn, self.str_const(name + "("), body)
            return self.concat_drop(
                fn, pre, self.str_const(")"))

        def bad_str():
            if rp is None:
                return self.str_const("None")
            return payload_str(rp[1], 2, "Err")

        return self.branch_phi(
            fn, tag, "ptr",
            lambda: payload_str(ok_t, 1, ok_name), bad_str,
            "tagstr")

    def enum_to_str(self, fn, t, val, node=None):
        """C's enum_name format: Red, Circle(2.0), Text("hi")
        -- str payloads quoted, aggregate payloads rendered
        (slice 88), unrenderable as Name(...)."""
        variants = self.enums[t]
        if not self._enum_has_payload(t):
            # select chain over the bare tag
            acc = self.str_const(t + ".?")
            for i in range(len(variants) - 1, -1, -1):
                cond = fn.fresh()
                fn.emit(f"{cond} = icmp eq i64 {val}, {i}")
                out = fn.fresh()
                fn.emit(f"{out} = select i1 {cond}, "
                        f"ptr {self.str_const(variants[i][0])}, "
                        f"ptr {acc}")
                acc = out
            return acc
        tag = self.extract(fn, t, val, 0, node)

        def variant_str(i):
            vname, pt = variants[i]
            if pt is None:
                return self.str_const(vname)
            pv = self.extract(fn, t, val,
                              self._enum_slot(t, vname), node)
            if self.showable_llvm(pt):
                body = self.show_val(fn, pt, pv, node)
            else:
                body = self.str_const("...")
            pre = self.concat_drop(
                fn, self.str_const(vname + "("), body)
            return self.concat_drop(
                fn, pre, self.str_const(")"))

        def chain(i):
            if i == len(variants) - 1:
                return variant_str(i)
            cond = fn.fresh()
            fn.emit(f"{cond} = icmp eq i64 {tag}, {i}")
            return self.branch_phi(
                fn, cond, "ptr",
                lambda: variant_str(i), lambda: chain(i + 1),
                "enumstr")

        return chain(0)

    def gen_un(self, fn, e):
        op = e["op"]
        t = self.expr_type(fn, e["e"])
        val = self.gen_expr(fn, e["e"])
        out = fn.fresh()
        if op == "-" and t == "i64":
            fn.emit(f"{out} = sub i64 0, {val}")
        elif op == "-" and t == "f64":
            fn.emit(f"{out} = fneg double {val}")
        elif op == "!" and t == "bool":
            fn.emit(f"{out} = xor i1 {val}, true")
        elif op == "~" and t == "i64":
            fn.emit(f"{out} = xor i64 {val}, -1")
        else:
            raise LlvmUnsupported(f"unary {op} on {t} is not "
                                  f"in the LLVM backend yet",
                                  e.get("line"))
        return out

    def gen_bin(self, fn, e):
        op = e["op"]
        if op in ("&&", "||"):
            return self.gen_logic(fn, e)
        lt = self.expr_type(fn, e["l"])
        rt = self.expr_type(fn, e["r"])
        if op == "+" and lt == "str" and rt == "str":
            whole = self.const_str(e)
            if whole is not None:
                return self.str_const(whole)
            # Perf loop 2026-12-24: 3+-operand chains fuse
            # into one allocation (see _gen_concat_fused);
            # 2-operand shapes keep the paths below.
            operands = self._concat_operands(fn, e)
            if operands is not None:
                return self._gen_concat_fused(fn, operands)
            # Perf loop 2026-12-23: "lit" + strOf(i) (the alloc
            # bench) and strOf(i) + s fuse to one allocation.
            # Operand evaluation order is unchanged; the fused
            # side's i64 is evaluated where its strOf was.
            r_arg = self._str_of_i64_arg(fn, e["r"])
            if r_arg is not None:
                l = self.gen_expr(fn, e["l"])
                if self.is_fresh_owned(fn, e["l"]):
                    self.track_temp(fn, "str", l)
                v = self.gen_expr(fn, r_arg)
                out = fn.fresh()
                fn.emit(f"{out} = call ptr "
                        f"@kat_llvm_concat_i64(ptr {l}, "
                        f"i64 {v})")
                return out
            l_arg = self._str_of_i64_arg(fn, e["l"])
            if l_arg is not None:
                v = self.gen_expr(fn, l_arg)
                r = self.gen_expr(fn, e["r"])
                if self.is_fresh_owned(fn, e["r"]):
                    self.track_temp(fn, "str", r)
                out = fn.fresh()
                fn.emit(f"{out} = call ptr "
                        f"@kat_llvm_i64_concat(i64 {v}, "
                        f"ptr {r})")
                return out
        if (lt in self.structs or _vec_elem(lt) is not None
                or _array_parts(lt) is not None) \
                and op in ("==", "!="):
            l = self.gen_expr(fn, e["l"])
            if self.is_fresh_owned(fn, e["l"]):
                self.track_temp(fn, lt, l)
            r = self.gen_expr(fn, e["r"])
            if self.is_fresh_owned(fn, e["r"]):
                self.track_temp(fn, rt, r)
            eq = self.value_eq(fn, lt, l, r, e)
            if op == "==":
                return eq
            out = fn.fresh()
            fn.emit(f"{out} = xor i1 {eq}, true")
            return out
        if (_option_elem(lt) is not None
                or _result_parts(lt) is not None
                or lt in self.enums
                or (lt in self.structs
                    and op in ("<", "<=", ">", ">="))) \
                and op in ("==", "!=", "<", "<=", ">", ">="):
            l = self.gen_expr(fn, e["l"])
            if self.is_fresh_owned(fn, e["l"]):
                self.track_temp(fn, lt, l)
            r = self.gen_expr(fn, e["r"])
            if self.is_fresh_owned(fn, e["r"]):
                self.track_temp(fn, rt, r)
            if op in ("==", "!="):
                eq = self.value_eq(fn, lt, l, r, e)
                if op == "==":
                    return eq
                out = fn.fresh()
                fn.emit(f"{out} = xor i1 {eq}, true")
                return out
            c = self.value_cmp(fn, lt, l, r, e)
            pred = {"<": "slt", "<=": "sle", ">": "sgt",
                    ">=": "sge"}[op]
            out = fn.fresh()
            fn.emit(f"{out} = icmp {pred} i64 {c}, 0")
            return out
        # Result/operand type: comparisons keep operand type,
        # arithmetic promotes i64 -> f64 like the checker.
        want = "f64" if "f64" in (lt, rt) else lt
        l = self.gen_expr(fn, e["l"])
        if lt == "str" and self.is_fresh_owned(fn, e["l"]):
            # Concat/comparison borrows both operands; the
            # result (if any) is a new string the caller owns.
            self.track_temp(fn, "str", l)
        r = self.gen_expr(fn, e["r"])
        if rt == "str" and self.is_fresh_owned(fn, e["r"]):
            self.track_temp(fn, "str", r)
        l = self.coerce(fn, l, lt, want, e)
        r = self.coerce(fn, r, rt, want, e)
        return self.binop(fn, op, l, r, want, want, e)

    def value_eq(self, fn, t, l, r, node):
        t = _base(t)
        if self.trait_fn_name(t, "Eq", "eq"):
            return self.trait_call(fn, t, "Eq", "eq", l, r, node)
        if _option_elem(t) is not None or \
                _result_parts(t) is not None:
            return self.tagged_eq(fn, t, l, r, node)
        if t in self.enums:
            return self.enum_eq(fn, t, l, r, node)
        if t in self.structs:
            return self.struct_eq(fn, t, l, r, node)
        elem = _vec_elem(t)
        if elem is not None:
            return self.vec_eq(fn, elem, l, r, node)
        ap = _array_parts(t)
        if ap is not None:
            return self.array_eq(fn, ap, l, r, node)
        if t == "str":
            c = fn.fresh()
            fn.emit(f"{c} = call i32 @strcmp(ptr {l}, ptr {r})")
            out = fn.fresh()
            fn.emit(f"{out} = icmp eq i32 {c}, 0")
            return out
        if t == "f64":
            out = fn.fresh()
            fn.emit(f"{out} = fcmp oeq double {l}, {r}")
            return out
        out = fn.fresh()
        fn.emit(f"{out} = icmp eq {self.ir_type(t, node)} "
                f"{l}, {r}")
        return out

    def tagged_eq(self, fn, t, l, r, node):
        oe = _option_elem(t)
        rp = _result_parts(t)
        ok_t = oe if oe is not None else rp[0]
        ltag = self.extract(fn, t, l, 0, node)
        rtag = self.extract(fn, t, r, 0, node)
        same = fn.fresh()
        fn.emit(f"{same} = icmp eq i1 {ltag}, {rtag}")

        def payload_eq():
            lv = self.extract(fn, t, l, 1, node)
            rv = self.extract(fn, t, r, 1, node)
            return self.value_eq(fn, ok_t, lv, rv, node)

        def bad_eq():
            if rp is None:
                return "true"  # None == None
            lv = self.extract(fn, t, l, 2, node)
            rv = self.extract(fn, t, r, 2, node)
            return self.value_eq(fn, rp[1], lv, rv, node)

        inner = self.branch_phi(fn, ltag, "i1", payload_eq,
                                bad_eq, "tageq")
        out = fn.fresh()
        fn.emit(f"{out} = and i1 {same}, {inner}")
        return out

    def value_cmp(self, fn, t, l, r, node):
        """-1/0/1 ordering like C's kat_cmp: tag first
        (Some/Ok < None/Err), then payload; slice 51: f64
        uses the total order (NaN greatest), like C."""
        t = _base(t)
        if self.trait_fn_name(t, "Ord", "cmp"):
            raw = self.trait_call(fn, t, "Ord", "cmp", l, r, node)
            gt = fn.fresh()
            fn.emit(f"{gt} = icmp sgt i64 {raw}, 0")
            lt_ = fn.fresh()
            fn.emit(f"{lt_} = icmp slt i64 {raw}, 0")
            gi = fn.fresh()
            fn.emit(f"{gi} = zext i1 {gt} to i64")
            li = fn.fresh()
            fn.emit(f"{li} = zext i1 {lt_} to i64")
            out = fn.fresh()
            fn.emit(f"{out} = sub i64 {gi}, {li}")
            return out
        if t in self.enums:
            if not self._enum_has_payload(t):
                gt = fn.fresh()
                fn.emit(f"{gt} = icmp sgt i64 {l}, {r}")
                lt_ = fn.fresh()
                fn.emit(f"{lt_} = icmp slt i64 {l}, {r}")
                gi = fn.fresh()
                fn.emit(f"{gi} = zext i1 {gt} to i64")
                li = fn.fresh()
                fn.emit(f"{li} = zext i1 {lt_} to i64")
                out = fn.fresh()
                fn.emit(f"{out} = sub i64 {gi}, {li}")
                return out
            ltag = self.extract(fn, t, l, 0, node)
            rtag = self.extract(fn, t, r, 0, node)
            same = fn.fresh()
            fn.emit(f"{same} = icmp eq i64 {ltag}, {rtag}")
            variants = self.enums[t]

            def chain(i):
                vname, pt = variants[i]
                if pt is None:
                    inner = "0"
                else:
                    slot = self._enum_slot(t, vname)
                    lv = self.extract(fn, t, l, slot, node)
                    rv = self.extract(fn, t, r, slot, node)
                    inner = self.value_cmp(fn, pt, lv, rv, node)
                if i == len(variants) - 1:
                    return inner
                cond = fn.fresh()
                fn.emit(f"{cond} = icmp eq i64 {ltag}, {i}")
                return self.branch_phi(
                    fn, cond, "i64", lambda: inner,
                    lambda: chain(i + 1), "enumcmp")

            def diff_tag():
                gt = fn.fresh()
                fn.emit(f"{gt} = icmp sgt i64 {ltag}, {rtag}")
                out = fn.fresh()
                fn.emit(f"{out} = select i1 {gt}, i64 1, "
                        f"i64 -1")
                return out

            return self.branch_phi(fn, same, "i64",
                                   lambda: chain(0), diff_tag,
                                   "enumord")
        if _option_elem(t) is not None or \
                _result_parts(t) is not None:
            oe = _option_elem(t)
            rp = _result_parts(t)
            ok_t = oe if oe is not None else rp[0]
            ltag = self.extract(fn, t, l, 0, node)
            rtag = self.extract(fn, t, r, 0, node)
            same = fn.fresh()
            fn.emit(f"{same} = icmp eq i1 {ltag}, {rtag}")

            def same_tag():
                def ok_cmp():
                    lv = self.extract(fn, t, l, 1, node)
                    rv = self.extract(fn, t, r, 1, node)
                    return self.value_cmp(fn, ok_t, lv, rv,
                                          node)

                def bad_cmp():
                    if rp is None:
                        return "0"
                    lv = self.extract(fn, t, l, 2, node)
                    rv = self.extract(fn, t, r, 2, node)
                    return self.value_cmp(fn, rp[1], lv, rv,
                                          node)

                return self.branch_phi(fn, ltag, "i64",
                                       ok_cmp, bad_cmp,
                                       "tagcmp")

            def diff_tag():
                # Some/Ok (tag true) sorts before None/Err.
                out = fn.fresh()
                fn.emit(f"{out} = select i1 {ltag}, i64 -1, "
                        f"i64 1")
                return out

            return self.branch_phi(fn, same, "i64", same_tag,
                                   diff_tag, "tagord")
        if t == "str":
            c = fn.fresh()
            fn.emit(f"{c} = call i32 @strcmp(ptr {l}, "
                    f"ptr {r})")
            out = fn.fresh()
            fn.emit(f"{out} = sext i32 {c} to i64")
            return out
        if t in ("i64", "f64", "bool"):
            irt = self.ir_type(t, node)
            cmp_ins = "fcmp" if t == "f64" else "icmp"
            gt_p = "ogt" if t == "f64" else "sgt"
            lt_p = "olt" if t == "f64" else "slt"
            if t == "bool":
                gt_p, lt_p = "ugt", "ult"
            gt = fn.fresh()
            fn.emit(f"{gt} = {cmp_ins} {gt_p} {irt} {l}, {r}")
            lt_ = fn.fresh()
            fn.emit(f"{lt_} = {cmp_ins} {lt_p} {irt} {l}, {r}")
            if t == "f64":
                # Slice 51: NaN greatest, like C's cmp.
                ln = fn.fresh()
                fn.emit(f"{ln} = fcmp uno double {l}, {l}")
                rn = fn.fresh()
                fn.emit(f"{rn} = fcmp uno double {r}, {r}")
                rnot = fn.fresh()
                fn.emit(f"{rnot} = xor i1 {rn}, true")
                lnot = fn.fresh()
                fn.emit(f"{lnot} = xor i1 {ln}, true")
                gtn = fn.fresh()
                fn.emit(f"{gtn} = and i1 {ln}, {rnot}")
                ltn = fn.fresh()
                fn.emit(f"{ltn} = and i1 {rn}, {lnot}")
                gt2 = fn.fresh()
                fn.emit(f"{gt2} = or i1 {gt}, {gtn}")
                lt2 = fn.fresh()
                fn.emit(f"{lt2} = or i1 {lt_}, {ltn}")
                gt, lt_ = gt2, lt2
            gi = fn.fresh()
            fn.emit(f"{gi} = zext i1 {gt} to i64")
            li = fn.fresh()
            fn.emit(f"{li} = zext i1 {lt_} to i64")
            out = fn.fresh()
            fn.emit(f"{out} = sub i64 {gi}, {li}")
            return out
        raise LlvmUnsupported(
            f"ordering {t} is not in the LLVM backend yet",
            (node or {}).get("line"))

    def enum_eq(self, fn, t, l, r, node):
        """Tag, then payload deep equality like C (payload
        only compared in its own variant's branch, so a
        garbage str slot of another variant is never read)."""
        if not self._enum_has_payload(t):
            out = fn.fresh()
            fn.emit(f"{out} = icmp eq i64 {l}, {r}")
            return out
        ltag = self.extract(fn, t, l, 0, node)
        rtag = self.extract(fn, t, r, 0, node)
        same = fn.fresh()
        fn.emit(f"{same} = icmp eq i64 {ltag}, {rtag}")
        variants = self.enums[t]

        def chain(i):
            vname, pt = variants[i]
            if pt is None:
                inner = "true"
            else:
                slot = self._enum_slot(t, vname)
                lv = self.extract(fn, t, l, slot, node)
                rv = self.extract(fn, t, r, slot, node)
                inner = self.value_eq(fn, pt, lv, rv, node)
            if i == len(variants) - 1:
                return inner
            cond = fn.fresh()
            fn.emit(f"{cond} = icmp eq i64 {ltag}, {i}")
            return self.branch_phi(
                fn, cond, "i1", lambda: inner,
                lambda: chain(i + 1), "enumeq")

        # chain() emits branches; only run it when tags match
        # would need another phi -- payload compares are pure
        # reads of the slot for ltag's variant, and both sides
        # hold that variant when tags match; when they differ
        # the result is masked by `same` below. The one hazard
        # is a str payload slot holding garbage on the side
        # whose variant differs: strcmp would read it. So gate
        # the whole chain on `same`.
        inner = self.branch_phi(fn, same, "i1",
                                lambda: chain(0),
                                lambda: "false", "enumeqgate")
        return inner

    def vec_eq(self, fn, elem, l, r, node):
        # Spill both, compare len, then elementwise (deep).
        slots = []
        for val in (l, r):
            fn.tmp += 1
            slot = f"%vec.eq.{fn.tmp}"
            fn.emit(f"{slot} = alloca %kat.vec")
            fn.emit(f"store %kat.vec {val}, ptr {slot}")
            slots.append(slot)
        llen = self.vec_len(fn, slots[0])
        rlen = self.vec_len(fn, slots[1])
        same_len = fn.fresh()
        fn.emit(f"{same_len} = icmp eq i64 {llen}, {rlen}")
        fn.tmp += 1
        res_slot = f"%vec.eq.res.{fn.tmp}"
        fn.emit(f"{res_slot} = alloca i1")
        fn.emit(f"store i1 {same_len}, ptr {res_slot}")
        idx_slot = f"%vec.eq.idx.{fn.tmp}"
        fn.emit(f"{idx_slot} = alloca i64")
        fn.emit(f"store i64 0, ptr {idx_slot}")
        cond_l = fn.fresh_label("veceq.cond")
        body_l = fn.fresh_label("veceq.body")
        inc_l = fn.fresh_label("veceq.inc")
        end_l = fn.fresh_label("veceq.end")
        fn.branch(cond_l)
        fn.block(cond_l)
        cur = fn.fresh()
        fn.emit(f"{cur} = load i64, ptr {idx_slot}")
        res = fn.fresh()
        fn.emit(f"{res} = load i1, ptr {res_slot}")
        in_range = fn.fresh()
        fn.emit(f"{in_range} = icmp slt i64 {cur}, {llen}")
        go = fn.fresh()
        fn.emit(f"{go} = and i1 {res}, {in_range}")
        fn.emit(f"br i1 {go}, label %{body_l}, label %{end_l}")
        fn.terminated = True
        fn.block(body_l)
        vals = []
        for slot in slots:
            data = self.vec_data(fn, slot)
            ep = fn.fresh()
            fn.emit(f"{ep} = getelementptr "
                    f"{self.ir_type(elem, node)}, ptr {data}, "
                    f"i64 {cur}")
            ev = fn.fresh()
            fn.emit(f"{ev} = load {self.ir_type(elem, node)}, "
                    f"ptr {ep}")
            vals.append(ev)
        eq = self.value_eq(fn, elem, vals[0], vals[1], node)
        fn.emit(f"store i1 {eq}, ptr {res_slot}")
        fn.branch(inc_l)
        fn.block(inc_l)
        nxt = fn.fresh()
        fn.emit(f"{nxt} = add i64 {cur}, 1")
        fn.emit(f"store i64 {nxt}, ptr {idx_slot}")
        fn.branch(cond_l)
        fn.block(end_l)
        out = fn.fresh()
        fn.emit(f"{out} = load i1, ptr {res_slot}")
        return out

    def array_eq(self, fn, ap, l, r, node):
        # Loop, not unroll: N can be large. Spill both, compare
        # elementwise (deep, like C).
        elem, n = ap
        irt = self.ir_type(f"[{elem};{n}]", node)
        slots = []
        for val in (l, r):
            fn.tmp += 1
            slot = f"%arr.eq.{fn.tmp}"
            fn.emit(f"{slot} = alloca {irt}")
            fn.emit(f"store {irt} {val}, ptr {slot}")
            slots.append(slot)
        fn.tmp += 1
        res_slot = f"%arr.eq.res.{fn.tmp}"
        fn.emit(f"{res_slot} = alloca i1")
        fn.emit(f"store i1 true, ptr {res_slot}")
        idx_slot = f"%arr.eq.idx.{fn.tmp}"
        fn.emit(f"{idx_slot} = alloca i64")
        fn.emit(f"store i64 0, ptr {idx_slot}")
        cond_l = fn.fresh_label("arreq.cond")
        body_l = fn.fresh_label("arreq.body")
        inc_l = fn.fresh_label("arreq.inc")
        end_l = fn.fresh_label("arreq.end")
        fn.branch(cond_l)
        fn.block(cond_l)
        cur = fn.fresh()
        fn.emit(f"{cur} = load i64, ptr {idx_slot}")
        res = fn.fresh()
        fn.emit(f"{res} = load i1, ptr {res_slot}")
        in_range = fn.fresh()
        fn.emit(f"{in_range} = icmp slt i64 {cur}, {n}")
        go = fn.fresh()
        fn.emit(f"{go} = and i1 {res}, {in_range}")
        fn.emit(f"br i1 {go}, label %{body_l}, label %{end_l}")
        fn.terminated = True
        fn.block(body_l)
        vals = []
        for slot in slots:
            ep = fn.fresh()
            fn.emit(f"{ep} = getelementptr {irt}, "
                    f"ptr {slot}, i32 0, i64 {cur}")
            ev = fn.fresh()
            fn.emit(f"{ev} = load {self.ir_type(elem, node)}, "
                    f"ptr {ep}")
            vals.append(ev)
        eq = self.value_eq(fn, elem, vals[0], vals[1], node)
        fn.emit(f"store i1 {eq}, ptr {res_slot}")
        fn.branch(inc_l)
        fn.block(inc_l)
        nxt = fn.fresh()
        fn.emit(f"{nxt} = add i64 {cur}, 1")
        fn.emit(f"store i64 {nxt}, ptr {idx_slot}")
        fn.branch(cond_l)
        fn.block(end_l)
        out = fn.fresh()
        fn.emit(f"{out} = load i1, ptr {res_slot}")
        return out

    def struct_eq(self, fn, name, l, r, node):
        """Deep equality like C: field-wise, str by content,
        nested structs recursively, f64 with == (NaN != NaN)."""
        acc = None
        for idx, (fname, ftype) in enumerate(
                self.structs[name].get("fields", [])):
            fb = _base(ftype)
            irt = self.ir_type(ftype, node)
            lv, rv = fn.fresh(), fn.fresh()
            fn.emit(f"{lv} = extractvalue {self.ir_type(name)} "
                    f"{l}, {idx}")
            fn.emit(f"{rv} = extractvalue {self.ir_type(name)} "
                    f"{r}, {idx}")
            cmp_v = self.value_eq(fn, fb, lv, rv, node)
            if acc is None:
                acc = cmp_v
            else:
                nxt = fn.fresh()
                fn.emit(f"{nxt} = and i1 {acc}, {cmp_v}")
                acc = nxt
        return acc if acc is not None else "true"

    def gen_logic(self, fn, e):
        # Short-circuit, like C: RHS (and its side effects /
        # panics) only runs when the LHS doesn't decide it.
        l = self.gen_expr(fn, e["l"])
        rhs_l = fn.fresh_label("logic.rhs")
        end_l = fn.fresh_label("logic.end")
        if e["op"] == "&&":
            fn.emit(f"br i1 {l}, label %{rhs_l}, label %{end_l}")
        else:
            fn.emit(f"br i1 {l}, label %{end_l}, label %{rhs_l}")
        fn.terminated = True
        lhs_block = fn.lines[-2].rstrip(":") \
            if fn.lines[-2].endswith(":") else None
        # The block we branched from: last label emitted before
        # the br. Track it explicitly instead of guessing.
        lhs_block = self._cur_label(fn)
        fn.block(rhs_l)
        r = self.gen_expr(fn, e["r"])
        rhs_block = self._cur_label(fn)
        fn.branch(end_l)
        fn.block(end_l)
        out = fn.fresh()
        fn.emit(f"{out} = phi i1 [{l}, %{lhs_block}], "
                f"[{r}, %{rhs_block}]")
        return out

    def _cur_label(self, fn):
        for line in reversed(fn.lines):
            if line and not line.startswith(" ") \
                    and line.endswith(":"):
                return line[:-1]
        return "entry"

    def binop(self, fn, op, l, r, lt, rt, node):
        out = fn.fresh()
        if lt == "str":
            if op == "+":
                fn.emit(f"{out} = call ptr @kat_llvm_concat"
                        f"(ptr {l}, ptr {r})")
                return out
            if op in ("==", "!=", "<", "<=", ">", ">="):
                c = fn.fresh()
                fn.emit(f"{c} = call i32 @strcmp(ptr {l}, "
                        f"ptr {r})")
                pred = {"==": "eq", "!=": "ne", "<": "slt",
                        "<=": "sle", ">": "sgt", ">=": "sge"}[op]
                fn.emit(f"{out} = icmp {pred} i32 {c}, 0")
                return out
            raise LlvmUnsupported(f"str {op} is not in the "
                                  f"LLVM backend yet",
                                  node.get("line"))
        if lt == "bool":
            # Slice 48: ordering too (false < true) -- generic
            # lt<T> instantiated at bool reached here and was
            # pointed E_TOOLCHAIN while C99 ran it.
            ins = {"==": "icmp eq", "!=": "icmp ne",
                   "<": "icmp ult", "<=": "icmp ule",
                   ">": "icmp ugt", ">=": "icmp uge",
                   "&": "and", "|": "or", "^": "xor"}.get(op)
            if ins is None:
                raise LlvmUnsupported(f"bool {op} is not in "
                                      f"the LLVM backend yet",
                                      node.get("line"))
            fn.emit(f"{out} = {ins} i1 {l}, {r}")
            return out
        if lt == "f64":
            ins = {"+": "fadd", "-": "fsub", "*": "fmul",
                   "/": "fdiv", "%": "frem",
                   "==": "fcmp oeq", "!=": "fcmp une",
                   "<": "fcmp olt", "<=": "fcmp ole",
                   ">": "fcmp ogt", ">=": "fcmp oge"}.get(op)
            if ins is None:
                raise LlvmUnsupported(f"f64 {op} is not in "
                                      f"the LLVM backend yet",
                                      node.get("line"))
            fn.emit(f"{out} = {ins} double {l}, {r}")
            return out
        # i64: wrapping arithmetic, guarded div/mod/shift --
        # same semantics as the C runtime helpers.
        if op in ("/", "%"):
            helper = "@kat_llvm_div" if op == "/" \
                else "@kat_llvm_mod"
            fn.emit(f"{out} = call i64 {helper}"
                    f"(i64 {l}, i64 {r}, "
                    f"{self.loc_args(node)})")
            return out
        if op in ("<<", ">>"):
            helper = "@kat_llvm_shl" if op == "<<" \
                else "@kat_llvm_shr"
            fn.emit(f"{out} = call i64 {helper}"
                    f"(i64 {l}, i64 {r}, "
                    f"{self.loc_args(node)})")
            return out
        ins = {"+": "add", "-": "sub", "*": "mul",
               "&": "and", "|": "or", "^": "xor",
               "==": "icmp eq", "!=": "icmp ne",
               "<": "icmp slt", "<=": "icmp sle",
               ">": "icmp sgt", ">=": "icmp sge"}.get(op)
        if ins is None:
            raise LlvmUnsupported(f"i64 {op} is not in the "
                                  f"LLVM backend yet",
                                  node.get("line"))
        fn.emit(f"{out} = {ins} i64 {l}, {r}")
        return out

    # -- calls ---------------------------------------------------


    # -- threads/channels (slice 12) -----------------------------
    def gen_chan_method(self, fn, e):
        _kind, coll_t, method = e["method"]
        elem = _chan_elem(coll_t)
        irt = self.field_ir_type(elem, e)
        if method == "new":
            # chan<T>() / chan<T>(n) / Chan.new() (cap 0).
            cap = self.gen_expr(fn, e["args"][0]) \
                if e.get("args") else "0"
            size = self.elem_size(fn, elem, e)
            out = fn.fresh()
            fn.emit(f"{out} = call ptr @kat_llvm_chan_new"
                    f"(i64 {size}, i64 {cap}, "
                    f"{self.loc_args(e)})")
            self.drop_types.add(_base(coll_t))
            fn.emit(f"call void @kat_llvm_set_drop(ptr {out}, "
                    f"ptr @{self._handle_drop_fn_name(coll_t)})")
            return out
        if method == "send":
            # Argument first, then receiver -- C's statement
            # expression spills the value before evaluating
            # (recv).impl, so mk().send(side()) runs side()
            # first. Mirror it exactly.
            arg = e["args"][0]
            if _is_ref_scalar(elem):
                val = self.gen_borrow_ptr(fn, arg)
            else:
                val = self.gen_value_as(fn, arg, _base(elem))
                val = self.coerce(fn, val,
                                  self.expr_type(fn, arg),
                                  _base(elem), e)
            fn.tmp += 1
            slot = f"%chan.send.{fn.tmp}"
            fn.emit(f"{slot} = alloca {irt}")
            fn.emit(f"store {irt} {val}, ptr {slot}")
            handle = self.gen_expr(fn, e["fn"]["e"])
            if self.is_fresh_owned(fn, e["fn"]["e"]):
                self.track_temp(fn, coll_t, handle)
            fn.emit(f"call void @kat_llvm_chan_send"
                    f"(ptr {handle}, ptr {slot}, "
                    f"{self.loc_args(e)})")
            return "0"
        handle = self.gen_expr(fn, e["fn"]["e"])
        if self.is_fresh_owned(fn, e["fn"]["e"]):
            self.track_temp(fn, coll_t, handle)
        if method == "recv":
            fn.tmp += 1
            slot = f"%chan.recv.{fn.tmp}"
            fn.emit(f"{slot} = alloca {irt}")
            ok = fn.fresh()
            fn.emit(f"{ok} = call i1 @kat_llvm_chan_recv"
                    f"(ptr {handle}, ptr {slot})")
            ok_l = fn.fresh_label("chan.recv.ok")
            bad_l = fn.fresh_label("chan.recv.closed")
            fn.emit(f"br i1 {ok}, label %{ok_l}, "
                    f"label %{bad_l}")
            fn.terminated = True
            fn.block(bad_l)
            fn.emit(f"call void @kat_llvm_panic_at"
                    f"(ptr @.kat.msg.recvclosed, "
                    f"{self.loc_args(e)})")
            fn.emit("unreachable")
            fn.terminated = True
            fn.block(ok_l)
            out = fn.fresh()
            fn.emit(f"{out} = load {irt}, ptr {slot}")
            return out
        if method == "close":
            fn.emit(f"call void @kat_llvm_chan_close"
                    f"(ptr {handle})")
            return "0"
        if method in ("len", "isEmpty"):
            n = fn.fresh()
            fn.emit(f"{n} = call i64 @kat_llvm_chan_len"
                    f"(ptr {handle})")
            if method == "len":
                return n
            out = fn.fresh()
            fn.emit(f"{out} = icmp eq i64 {n}, 0")
            return out
        raise LlvmUnsupported(
            f"Chan.{method} is not in the LLVM backend yet "
            f"(slices 1-68: send/recv/close/len/isEmpty)",
            e.get("line"))

    def gen_spawn(self, fn, s):
        # Closure value (captures snapshot / move here), then
        # a detached OS thread runs fn(env) -- like C's
        # kat_spawn_thread(tmp.fn, tmp.env).
        cl_val = self.gen_expr(fn, s["closure"])
        fptr = fn.fresh()
        fn.emit(f"{fptr} = extractvalue {{ ptr, ptr }} "
                f"{cl_val}, 0")
        env = fn.fresh()
        fn.emit(f"{env} = extractvalue {{ ptr, ptr }} "
                f"{cl_val}, 1")
        fn.emit(f"call void @kat_llvm_spawn"
                f"(ptr {fptr}, ptr {env}, i64 1)")

    def gen_foreach_iterator(self, fn, s):
        """Slice 34: for x in it -- call next(&mut it) until
        None, C's gen_foreach_iterator exactly. A place is
        mutated in place; a fresh temporary spills to a tracked
        slot (dropped at loop-statement end / return, kept
        across continue by loop_temp_marks). Elements are
        owned by the binding, dropped per iteration unless
        moved out. Index counts yields (inc block, so continue
        still counts)."""
        elem = s["elem_type"]
        name, targs = s["iterator_next"]
        if targs:
            name = _mono_name(name, targs)
        decl = self.fns.get(name)
        if decl is None:
            raise LlvmUnsupported(
                f"iterator next {name} is not in the LLVM "
                f"backend yet", s.get("line"))
        ptr, _ = self.gen_place(fn, s["iter"], track_fresh=True)
        irt = self.field_ir_type(elem, s)
        fn.tmp += 1
        elem_slot = f"%v.{s['name']}.{fn.tmp}"
        fn.emit(f"{elem_slot} = alloca {irt}")
        idx_slot = f"%v.foreach.idx.{fn.tmp}"
        fn.emit(f"{idx_slot} = alloca i64")
        fn.emit(f"store i64 0, ptr {idx_slot}")
        scope = {s["name"]: (elem_slot, elem)}
        if s.get("index_name"):
            scope[s["index_name"]] = (idx_slot, "i64")
        cond_l = fn.fresh_label("iterforeach.cond")
        body_l = fn.fresh_label("iterforeach.body")
        inc_l = fn.fresh_label("iterforeach.inc")
        end_l = fn.fresh_label("iterforeach.end")
        fn.branch(cond_l)
        fn.block(cond_l)
        opt_t = f"Option<{elem}>"
        opt = self.emit_call(fn, s, name, decl, [],
                             head=[f"ptr {ptr}"], skip=1)
        tag = self.extract(fn, opt_t, opt, 0, s)
        fn.emit(f"br i1 {tag}, label %{body_l}, "
                f"label %{end_l}")
        fn.terminated = True
        fn.block(body_l)
        pv = self.extract(fn, opt_t, opt, 1, s)
        fn.emit(f"store {irt} {pv}, ptr {elem_slot}")
        fn.scopes.append(scope)
        fn.loops.append((end_l, inc_l, s.get("label")))
        entry = self.make_drop_entry(fn, s["name"], elem,
                                     elem_slot)
        extra = []
        if entry is not None:
            fn.emit(f"store i1 true, ptr {entry[3]}")
            extra = [entry]
        self.gen_block(fn, s["body"], is_loop=True,
                       label=s.get("label"),
                       extra_drops=extra)
        fn.loops.pop()
        fn.scopes.pop()
        fn.branch(inc_l)
        fn.block(inc_l)
        cur = fn.fresh()
        fn.emit(f"{cur} = load i64, ptr {idx_slot}")
        nxt = fn.fresh()
        fn.emit(f"{nxt} = add i64 {cur}, 1")
        fn.emit(f"store i64 {nxt}, ptr {idx_slot}")
        fn.branch(cond_l)
        fn.block(end_l)

    def gen_foreach_chan(self, fn, s, elem):
        # Drain until closed+empty; the iterable evaluates
        # exactly once (C re-evaluated it per recv before
        # slice 12 -- fixed there too). Index counts recvs.
        handle = self.gen_expr(fn, s["iter"])
        if self.is_fresh_owned(fn, s["iter"]):
            self.track_temp(fn, s.get("iter_type"), handle)
        irt = self.field_ir_type(elem, s)
        fn.tmp += 1
        elem_slot = f"%v.{s['name']}.{fn.tmp}"
        fn.emit(f"{elem_slot} = alloca {irt}")
        idx_slot = f"%v.foreach.idx.{fn.tmp}"
        fn.emit(f"{idx_slot} = alloca i64")
        fn.emit(f"store i64 0, ptr {idx_slot}")
        scope = {s["name"]: (elem_slot, elem)}
        if s.get("index_name"):
            scope[s["index_name"]] = (idx_slot, "i64")
        cond_l = fn.fresh_label("chanforeach.cond")
        body_l = fn.fresh_label("chanforeach.body")
        inc_l = fn.fresh_label("chanforeach.inc")
        end_l = fn.fresh_label("chanforeach.end")
        fn.branch(cond_l)
        fn.block(cond_l)
        ok = fn.fresh()
        fn.emit(f"{ok} = call i1 @kat_llvm_chan_recv"
                f"(ptr {handle}, ptr {elem_slot})")
        fn.emit(f"br i1 {ok}, label %{body_l}, "
                f"label %{end_l}")
        fn.terminated = True
        fn.block(body_l)
        fn.scopes.append(scope)
        fn.loops.append((end_l, inc_l, s.get("label")))
        # Received payload is owned by the binding: drop it
        # at body exit (break/continue/return included),
        # unless the body moved it out (live flag).
        entry = self.make_drop_entry(fn, s["name"], elem,
                                     elem_slot)
        extra = []
        if entry is not None:
            fn.emit(f"store i1 true, ptr {entry[3]}")
            extra = [entry]
        self.gen_block(fn, s["body"], is_loop=True,
                       label=s.get("label"),
                       extra_drops=extra)
        fn.loops.pop()
        fn.scopes.pop()
        fn.branch(inc_l)
        fn.block(inc_l)
        cur = fn.fresh()
        fn.emit(f"{cur} = load i64, ptr {idx_slot}")
        nxt = fn.fresh()
        fn.emit(f"{nxt} = add i64 {cur}, 1")
        fn.emit(f"store i64 {nxt}, ptr {idx_slot}")
        fn.branch(cond_l)
        fn.block(end_l)

    def gen_select(self, s_fn, s):
        fn = s_fn
        # Arms evaluate in source order (recv handle or
        # timeout ms), then poll try_recv in arm order with
        # a 1ms sleep -- C's gen_select exactly, including
        # the timeout binding being the waited ms and the
        # all-closed panic only when there is no timeout.
        arms = []
        timeout_arm = None
        for i, arm in enumerate(s["arms"]):
            if arm["kind"] == "recv":
                handle = self.gen_expr(
                    fn, arm["expr"]["fn"]["e"])
                if self.is_fresh_owned(
                        fn, arm["expr"]["fn"]["e"]):
                    self.track_temp(
                        fn,
                        arm.get("recv_type")
                        or f"Chan<{arm['elem_type']}>",
                        handle)
                irt = self.field_ir_type(arm["elem_type"], s)
                fn.tmp += 1
                slot = f"%sel.v.{fn.tmp}"
                fn.emit(f"{slot} = alloca {irt}")
                arms.append((handle, slot))
            else:
                timeout_arm = i
                toms = self.gen_expr(
                    fn, arm["expr"]["args"][0])
                fn.tmp += 1
                slot = f"%sel.to.{fn.tmp}"
                fn.emit(f"{slot} = alloca i64")
                fn.emit(f"store i64 {toms}, ptr {slot}")
                arms.append((None, slot))
        fn.tmp += 1
        sel_slot = f"%sel.{fn.tmp}"
        waited_slot = f"%sel.waited.{fn.tmp}"
        fn.emit(f"{sel_slot} = alloca i64")
        fn.emit(f"store i64 -1, ptr {sel_slot}")
        fn.emit(f"{waited_slot} = alloca i64")
        fn.emit(f"store i64 0, ptr {waited_slot}")
        loop_l = fn.fresh_label("select.loop")
        dispatch_l = fn.fresh_label("select.dispatch")
        end_l = fn.fresh_label("select.end")
        fn.branch(loop_l)
        fn.block(loop_l)
        for i, arm in enumerate(s["arms"]):
            if arm["kind"] != "recv":
                continue
            handle, slot = arms[i]
            sel = fn.fresh()
            fn.emit(f"{sel} = load i64, ptr {sel_slot}")
            unset = fn.fresh()
            fn.emit(f"{unset} = icmp slt i64 {sel}, 0")
            try_l = fn.fresh_label("select.try")
            next_l = fn.fresh_label("select.next")
            fn.emit(f"br i1 {unset}, label %{try_l}, "
                    f"label %{next_l}")
            fn.terminated = True
            fn.block(try_l)
            ok = fn.fresh()
            fn.emit(f"{ok} = call i1 @kat_llvm_chan_try_recv"
                    f"(ptr {handle}, ptr {slot})")
            set_l = fn.fresh_label("select.set")
            fn.emit(f"br i1 {ok}, label %{set_l}, "
                    f"label %{next_l}")
            fn.terminated = True
            fn.block(set_l)
            fn.emit(f"store i64 {i}, ptr {sel_slot}")
            fn.branch(next_l)
            fn.block(next_l)
        if timeout_arm is not None:
            sel = fn.fresh()
            fn.emit(f"{sel} = load i64, ptr {sel_slot}")
            unset = fn.fresh()
            fn.emit(f"{unset} = icmp slt i64 {sel}, 0")
            waited = fn.fresh()
            fn.emit(f"{waited} = load i64, ptr {waited_slot}")
            toms = fn.fresh()
            fn.emit(f"{toms} = load i64, "
                    f"ptr {arms[timeout_arm][1]}")
            due = fn.fresh()
            fn.emit(f"{due} = icmp sge i64 {waited}, {toms}")
            fire = fn.fresh()
            fn.emit(f"{fire} = and i1 {unset}, {due}")
            set_l = fn.fresh_label("select.timeout")
            next_l = fn.fresh_label("select.next")
            fn.emit(f"br i1 {fire}, label %{set_l}, "
                    f"label %{next_l}")
            fn.terminated = True
            fn.block(set_l)
            fn.emit(f"store i64 {timeout_arm}, "
                    f"ptr {sel_slot}")
            fn.branch(next_l)
            fn.block(next_l)
        else:
            # No timeout: all recv chans closed+drained is
            # the C panic (checked only while unset).
            sel = fn.fresh()
            fn.emit(f"{sel} = load i64, ptr {sel_slot}")
            unset = fn.fresh()
            fn.emit(f"{unset} = icmp slt i64 {sel}, 0")
            check_l = fn.fresh_label("select.drained")
            next_l = fn.fresh_label("select.next")
            fn.emit(f"br i1 {unset}, label %{check_l}, "
                    f"label %{next_l}")
            fn.terminated = True
            fn.block(check_l)
            drained = None
            for i, arm in enumerate(s["arms"]):
                d = fn.fresh()
                fn.emit(f"{d} = call i1 "
                        f"@kat_llvm_chan_is_closed_drained"
                        f"(ptr {arms[i][0]})")
                if drained is None:
                    drained = d
                else:
                    both = fn.fresh()
                    fn.emit(f"{both} = and i1 {drained}, {d}")
                    drained = both
            bad_l = fn.fresh_label("select.allclosed")
            fn.emit(f"br i1 {drained}, label %{bad_l}, "
                    f"label %{next_l}")
            fn.terminated = True
            fn.block(bad_l)
            fn.emit(f"call void @kat_llvm_panic_at"
                    f"(ptr @.kat.msg.selectclosed, "
                    f"{self.loc_args(s)})")
            fn.emit("unreachable")
            fn.terminated = True
            fn.block(next_l)
        sel = fn.fresh()
        fn.emit(f"{sel} = load i64, ptr {sel_slot}")
        unset = fn.fresh()
        fn.emit(f"{unset} = icmp slt i64 {sel}, 0")
        sleep_l = fn.fresh_label("select.sleep")
        fn.emit(f"br i1 {unset}, label %{sleep_l}, "
                f"label %{dispatch_l}")
        fn.terminated = True
        fn.block(sleep_l)
        fn.emit("call void @kat_llvm_sleep_1ms()")
        waited = fn.fresh()
        fn.emit(f"{waited} = load i64, ptr {waited_slot}")
        nxt = fn.fresh()
        fn.emit(f"{nxt} = add i64 {waited}, 1")
        fn.emit(f"store i64 {nxt}, ptr {waited_slot}")
        fn.branch(loop_l)
        fn.block(dispatch_l)
        for i, arm in enumerate(s["arms"]):
            sel = fn.fresh()
            fn.emit(f"{sel} = load i64, ptr {sel_slot}")
            hit = fn.fresh()
            fn.emit(f"{hit} = icmp eq i64 {sel}, {i}")
            arm_l = fn.fresh_label("select.arm")
            next_l = fn.fresh_label("select.nextarm")
            fn.emit(f"br i1 {hit}, label %{arm_l}, "
                    f"label %{next_l}")
            fn.terminated = True
            fn.block(arm_l)
            if arm["name"] != "_":
                bind_slot = arms[i][1] \
                    if arm["kind"] == "recv" else waited_slot
                fn.scopes.append(
                    {arm["name"]: (bind_slot,
                                   arm["elem_type"])})
                extra = []
                if arm["kind"] == "recv":
                    entry = self.make_drop_entry(
                        fn, arm["name"], arm["elem_type"],
                        bind_slot)
                    if entry is not None:
                        fn.emit(f"store i1 true, ptr {entry[3]}")
                        extra = [entry]
                self.gen_block(fn, arm["body"],
                               extra_drops=extra)
                fn.scopes.pop()
            else:
                self.gen_block(fn, arm["body"])
            fn.branch(end_l)
            fn.block(next_l)
        fn.emit("unreachable")
        fn.terminated = True
        fn.block(end_l)

    def gen_parallel_for(self, fn, s):
        # Done chan, closure (captures snapshot), iterable,
        # one detached thread per element, join by recv --
        # C's gen_parallel_for order and shape.
        cl = s["closure"]
        elem = s["elem_type"]
        iter_t = _base(s.get("iter_type"))
        done = fn.fresh()
        fn.emit(f"{done} = call ptr @kat_llvm_chan_new"
                f"(i64 1, i64 0, ptr null, i64 0)")
        self.drop_types.add("Chan<bool>")
        fn.emit(f"call void @kat_llvm_set_drop(ptr {done}, "
                f"ptr @{self._handle_drop_fn_name('Chan<bool>')})")
        cl_val = self.gen_expr(fn, cl)
        env = fn.fresh()
        fn.emit(f"{env} = extractvalue {{ ptr, ptr }} "
                f"{cl_val}, 1")
        ap = _array_parts(iter_t)
        if ap is not None:
            base_ptr, _ = self.gen_place(fn, s["iter"])
            irt = self.ir_type(iter_t, s)
            val = fn.fresh()
            fn.emit(f"{val} = load {irt}, ptr {base_ptr}")
            fn.tmp += 1
            spill = f"%par.xs.{fn.tmp}"
            fn.emit(f"{spill} = alloca {irt}")
            fn.emit(f"store {irt} {val}, ptr {spill}")
            data = spill
            length = str(ap[1])
        elif _vec_elem(iter_t) is not None:
            base_ptr, _ = self.gen_place(fn, s["iter"])
            data = self.vec_data(fn, base_ptr)
            length = self.vec_len(fn, base_ptr)
        else:
            raise LlvmUnsupported(
                f"parallel for over {iter_t} is not in the "
                f"LLVM backend yet (slices 1-68: Vec/[T; N])",
                s.get("line"))
        par_t = f"%kat.par.{cl['_llvm_id']}"
        fn.tmp += 1
        idx_slot = f"%par.i.{fn.tmp}"
        fn.emit(f"{idx_slot} = alloca i64")
        fn.emit(f"store i64 0, ptr {idx_slot}")
        cond_l = fn.fresh_label("par.cond")
        body_l = fn.fresh_label("par.body")
        inc_l = fn.fresh_label("par.inc")
        join_l = fn.fresh_label("par.join")
        fn.branch(cond_l)
        fn.block(cond_l)
        cur = fn.fresh()
        fn.emit(f"{cur} = load i64, ptr {idx_slot}")
        more = fn.fresh()
        fn.emit(f"{more} = icmp slt i64 {cur}, {length}")
        fn.emit(f"br i1 {more}, label %{body_l}, "
                f"label %{join_l}")
        fn.terminated = True
        fn.block(body_l)
        gp = fn.fresh()
        fn.emit(f"{gp} = getelementptr {par_t}, ptr null, "
                f"i64 1")
        size = fn.fresh()
        fn.emit(f"{size} = ptrtoint ptr {gp} to i64")
        arg = fn.fresh()
        fn.emit(f"{arg} = call ptr @kat_gc_malloc(i64 {size})")
        env_slot = fn.fresh()
        fn.emit(f"{env_slot} = getelementptr {par_t}, "
                f"ptr {arg}, i32 0, i32 0")
        fn.emit(f"store ptr {env}, ptr {env_slot}")
        eirt = self.field_ir_type(elem, s)
        ep = fn.fresh()
        fn.emit(f"{ep} = getelementptr {eirt}, ptr {data}, "
                f"i64 {cur}")
        ev = fn.fresh()
        fn.emit(f"{ev} = load {eirt}, ptr {ep}")
        elem_slot = fn.fresh()
        fn.emit(f"{elem_slot} = getelementptr {par_t}, "
                f"ptr {arg}, i32 0, i32 1")
        fn.emit(f"store {eirt} {ev}, ptr {elem_slot}")
        # Each worker's closure param drops its elem copy.
        self.emit_retain_value(fn, elem, ev)
        done_slot = fn.fresh()
        fn.emit(f"{done_slot} = getelementptr {par_t}, "
                f"ptr {arg}, i32 0, i32 2")
        fn.emit(f"store ptr {done}, ptr {done_slot}")
        # Worker owns a done-chan reference until its send
        # fully returns (C slice 29).
        fn.emit(f"call void @kat_llvm_retain_ptr(ptr {done})")
        fn.emit(f"call void @kat_llvm_spawn"
                f"(ptr @kat_llvm_par_entry_{cl['_llvm_id']}, "
                f"ptr {arg}, i64 0)")
        fn.branch(inc_l)
        fn.block(inc_l)
        cur = fn.fresh()
        fn.emit(f"{cur} = load i64, ptr {idx_slot}")
        nxt = fn.fresh()
        fn.emit(f"{nxt} = add i64 {cur}, 1")
        fn.emit(f"store i64 {nxt}, ptr {idx_slot}")
        fn.branch(cond_l)
        fn.block(join_l)
        fn.emit(f"store i64 0, ptr {idx_slot}")
        jcond_l = fn.fresh_label("par.joincond")
        jbody_l = fn.fresh_label("par.joinbody")
        jinc_l = fn.fresh_label("par.joininc")
        end_l = fn.fresh_label("par.end")
        fn.branch(jcond_l)
        fn.block(jcond_l)
        cur = fn.fresh()
        fn.emit(f"{cur} = load i64, ptr {idx_slot}")
        more = fn.fresh()
        fn.emit(f"{more} = icmp slt i64 {cur}, {length}")
        fn.emit(f"br i1 {more}, label %{jbody_l}, "
                f"label %{end_l}")
        fn.terminated = True
        fn.block(jbody_l)
        fn.tmp += 1
        done_val = f"%par.done.{fn.tmp}"
        fn.emit(f"{done_val} = alloca i1")
        ok = fn.fresh()
        fn.emit(f"{ok} = call i1 @kat_llvm_chan_recv"
                f"(ptr {done}, ptr {done_val})")
        fn.branch(jinc_l)
        fn.block(jinc_l)
        cur = fn.fresh()
        fn.emit(f"{cur} = load i64, ptr {idx_slot}")
        nxt = fn.fresh()
        fn.emit(f"{nxt} = add i64 {cur}, 1")
        fn.emit(f"store i64 {nxt}, ptr {idx_slot}")
        fn.branch(jcond_l)
        fn.block(end_l)
        # Workers joined: the shared env dies here.
        self.emit_drop_value(fn, cl["type"], cl_val)
        if self.drop_enabled():
            fn.emit(f"call void @kat_llvm_drop_ptr(ptr {done})")

    def gen_par_entry(self, node):
        # Thread entry for one parallel-for element: run the
        # closure body, then signal the done channel (C's
        # kat_par_entry_N, incl. freeing the arg block).
        elem = node["param_types"][0]
        eirt = "ptr" if _is_ref_scalar(elem) \
            else self.ir_type(elem, node)
        par_t = f"%kat.par.{node['_llvm_id']}"
        fn = _Fn(self, {"name": "par", "ret": "void"})
        fn.lines.append(
            f"define ptr "
            f"@kat_llvm_par_entry_{node['_llvm_id']}"
            f"(ptr %arg.p) {{")
        fn.block("entry")
        env_slot = fn.fresh()
        fn.emit(f"{env_slot} = getelementptr {par_t}, "
                f"ptr %arg.p, i32 0, i32 0")
        env = fn.fresh()
        fn.emit(f"{env} = load ptr, ptr {env_slot}")
        elem_slot = fn.fresh()
        fn.emit(f"{elem_slot} = getelementptr {par_t}, "
                f"ptr %arg.p, i32 0, i32 1")
        ev = fn.fresh()
        fn.emit(f"{ev} = load {eirt}, ptr {elem_slot}")
        done_slot = fn.fresh()
        fn.emit(f"{done_slot} = getelementptr {par_t}, "
                f"ptr %arg.p, i32 0, i32 2")
        done = fn.fresh()
        fn.emit(f"{done} = load ptr, ptr {done_slot}")
        fn.emit(f"call void "
                f"@kat_llvm_closure_{node['_llvm_id']}"
                f"(ptr {env}, {eirt} {ev})")
        fn.tmp += 1
        tslot = f"%par.t.{fn.tmp}"
        fn.emit(f"{tslot} = alloca i1")
        fn.emit(f"store i1 true, ptr {tslot}")
        fn.emit(f"call void @kat_llvm_chan_send"
                f"(ptr {done}, ptr {tslot}, ptr null, i64 0)")
        fn.emit(f"call void @kat_llvm_drop_ptr(ptr {done})")
        fn.emit("call void @kat_gc_free(ptr %arg.p)")
        fn.emit("ret ptr null")
        fn.lines.append("}")
        return fn.render()

    # -- Mutex/RwLock/Atomics (slice 11) -------------------------
    def gen_lock_new(self, fn, e):
        kind, inner = _lock_parts(e["mutex_new"])
        # Init value first, spilled so the runtime helper can
        # memcpy it into the payload slot, exactly like C.
        val = self.gen_value_as(fn, e["args"][0], inner)
        val = self.coerce(fn, val,
                          self.expr_type(fn, e["args"][0]),
                          inner, e)
        irt = self.ir_type(inner, e)
        fn.tmp += 1
        slot = f"%lock.init.{fn.tmp}"
        fn.emit(f"{slot} = alloca {irt}")
        fn.emit(f"store {irt} {val}, ptr {slot}")
        size = self.elem_size(fn, inner, e)
        helper = ("kat_llvm_mutex_new" if kind == "Mutex"
                  else "kat_llvm_rwlock_new")
        out = fn.fresh()
        fn.emit(f"{out} = call ptr @{helper}"
                f"(i64 {size}, ptr {slot})")
        self.drop_types.add(_base(e["mutex_new"]))
        fn.emit(f"call void @kat_llvm_set_drop(ptr {out}, "
                f"ptr @{self._handle_drop_fn_name(e['mutex_new'])})")
        return out

    def gen_lock_call(self, fn, e):
        _kind, inner = _lock_parts(e["mutex_lock"])
        kind = e.get("lock_kind", "lock")
        # Receiver, then closure (captures snapshot before
        # locking), then lock -- C's evaluation order.
        handle = self.gen_expr(fn, e["fn"]["e"])
        if self.is_fresh_owned(fn, e["fn"]["e"]):
            self.track_temp(fn, e["mutex_lock"], handle)
        cl_val = self.gen_expr(fn, e["args"][0])
        lock_fn = {"lock": "kat_llvm_mutex_lock",
                   "read": "kat_llvm_rwlock_read",
                   "write": "kat_llvm_rwlock_write"}[kind]
        unlock_fn = {"lock": "kat_llvm_mutex_unlock",
                     "read": "kat_llvm_rwlock_unlock",
                     "write": "kat_llvm_rwlock_unlock"}[kind]
        fn.emit(f"call void @{lock_fn}(ptr {handle}, "
                f"{self.loc_args(e)})")
        data = fn.fresh()
        fn.emit(f"{data} = call ptr @kat_llvm_lock_data"
                f"(ptr {handle})")
        ref_t = ("&" if kind == "read" else "&mut ") + inner
        if ref_t == "&str":
            arg = fn.fresh()  # &str lends the string pointer
            fn.emit(f"{arg} = load ptr, ptr {data}")
            arg_pair = ("ptr", arg)
        else:
            arg_pair = ("ptr", data)
        ret_t = ref_t if e.get("mutex_lock_deref") \
            else e["type"]
        cl_type = f"fn({ref_t})->{ret_t}"
        out = self.call_closure_val(fn, cl_val, cl_type,
                                    [arg_pair], e)
        if e.get("mutex_lock_deref"):
            # Copy out BEFORE unlocking (C does the same: a
            # deref after unlock would race the next writer);
            # str deep-copies so it cannot alias the payload.
            if inner == "str":
                src = out
                if ref_t != "&str":
                    src = fn.fresh()
                    fn.emit(f"{src} = load ptr, ptr {out}")
                out = self._deep_copy_str(fn, src)
            else:
                irt = self.ir_type(inner, e)
                val = fn.fresh()
                fn.emit(f"{val} = load {irt}, ptr {out}")
                out = val
                # Refcounted payload copy-out retains before
                # unlocking (C slice 29).
                self.emit_retain_value(fn, inner, out)
        fn.emit(f"call void @{unlock_fn}(ptr {handle})")
        return out

    def gen_atomic_new(self, fn, e, name):
        val = self.gen_expr(fn, e["args"][0])
        if name == "atomicBool":
            cell = fn.fresh()
            fn.emit(f"{cell} = zext i1 {val} to i64")
            val = cell
        out = fn.fresh()
        fn.emit(f"{out} = call ptr @kat_gc_malloc(i64 8)")
        fn.emit(f"store atomic i64 {val}, ptr {out} "
                f"seq_cst, align 8")
        return out

    def gen_atomic_method(self, fn, e):
        method = e["atomic_method"]
        is_bool = _base(e.get("recv_type")) == "AtomicBool"
        # Receiver, then argument, like C.
        cell = self.gen_expr(fn, e["fn"]["e"])
        if self.is_fresh_owned(fn, e["fn"]["e"]):
            self.track_temp(
                fn, e.get("recv_type") or "AtomicI64", cell)
        if method == "get":
            out = fn.fresh()
            fn.emit(f"{out} = load atomic i64, ptr {cell} "
                    f"seq_cst, align 8")
            if is_bool:
                b = fn.fresh()
                fn.emit(f"{b} = icmp ne i64 {out}, 0")
                return b
            return out
        val = self.gen_expr(fn, e["args"][0])
        if is_bool:
            z = fn.fresh()
            fn.emit(f"{z} = zext i1 {val} to i64")
            val = z
        if method == "set":
            fn.emit(f"store atomic i64 {val}, ptr {cell} "
                    f"seq_cst, align 8")
            return "0"
        op = {"add": "add", "sub": "sub",
              "swap": "xchg"}[method]
        old = fn.fresh()
        fn.emit(f"{old} = atomicrmw {op} ptr {cell}, "
                f"i64 {val} seq_cst, align 8")
        if method == "swap":
            if is_bool:
                b = fn.fresh()
                fn.emit(f"{b} = icmp ne i64 {old}, 0")
                return b
            return old
        # add/sub return the NEW value, like C's
        # __atomic_add_fetch (sub negates there; atomicrmw
        # sub wraps identically, incl. INT64_MIN).
        out = fn.fresh()
        fn.emit(f"{out} = {'add' if method == 'add' else 'sub'}"
                f" i64 {old}, {val}")
        return out

    def gen_call(self, fn, e):
        callee = e["fn"]
        if e.get("default_type") and \
                (e.get("fn") or {}).get("field") == "default":
            # Slice 37: T.default() / i64.default(), concrete
            # after monomorphization substitution.
            return self.emit_default_value(
                fn, e["default_type"], e)
        if e.get("variant") or self.qualified_variant(e, fn):
            return self.gen_variant(fn, e)
        if e.get("clone_method"):
            # Slice 36: x.clone() borrows x (place load, fresh
            # temporaries tracked for drop), returns fresh.
            t = _base(e["clone_method"])
            ptr, _ = self.gen_place(
                fn, e["fn"]["e"], track_fresh=True)
            val = fn.fresh()
            fn.emit(f"{val} = load {self.ir_type(t, e)}, "
                    f"ptr {ptr}")
            return self.emit_clone_value(fn, t, val, e)
        if e.get("option_method"):
            return self.gen_option_method(fn, e)
        if e.get("trait_method") or e.get("display_method"):
            return self.gen_trait_call(fn, e)
        if e.get("method_fn"):
            return self.gen_method_call(fn, e)
        if e.get("method"):
            kind = e["method"][0]
            if kind == "Vec":
                return self.gen_vec_method(fn, e)
            if kind == "Map":
                return self.gen_map_method(fn, e)
            if kind == "Chan":
                return self.gen_chan_method(fn, e)
            if kind == "Array":
                return self.gen_array_method(fn, e)
            raise LlvmUnsupported(
                f"{kind} methods are not in the LLVM backend "
                f"yet (slices 1-68: functions/structs/Vec/[T; N]/"
                f"Option/Result/Map/closures/Chan)",
                e.get("line"))
        if e.get("mutex_lock"):
            return self.gen_lock_call(fn, e)
        if e.get("mutex_new"):
            return self.gen_lock_new(fn, e)
        if e.get("atomic_method"):
            return self.gen_atomic_method(fn, e)
        if e.get("closure_call"):
            return self.gen_closure_call(fn, e)
        if callee.get("k") != "ident":
            if callee.get("k") == "field":
                raise LlvmUnsupported(
                    f"method {callee['field']}() is not in "
                    f"the LLVM backend yet (slices 1-68: "
                    f"structs/Vec/Option/Result/Map/closures)",
                    e.get("line"))
            raise LlvmUnsupported(
                "this call form is not in the LLVM "
                "backend yet (slices 1-68)", e.get("line"))
        name = callee["name"]
        args = e.get("args", [])
        if name in ("print", "println", "eprint", "eprintln"):
            return self.gen_print(fn, e, name)
        if name == "len" and len(args) == 1 and \
                _array_parts(self.expr_type(fn, args[0])) \
                is not None:
            # N is compile-time, but the argument still runs
            # exactly once (len(make()) calls make, like C),
            # and a fresh owned array drops at statement end
            # in #strict (slice 52: it leaked its elements).
            self.gen_place(fn, args[0], track_fresh=True)
            return str(_array_parts(
                self.expr_type(fn, args[0]))[1])
        if name == "len" and len(args) == 1 and \
                _vec_elem(self.expr_type(fn, args[0])) \
                is not None:
            vec_ptr, _ = self.gen_place(
                fn, args[0], track_fresh=True)
            return self.vec_len(fn, vec_ptr)
        if name == "len" and len(args) == 1 and \
                _map_parts(self.expr_type(fn, args[0])) \
                is not None:
            map_ptr, _ = self.gen_place(
                fn, args[0], track_fresh=True)
            return self.map_len(fn, map_ptr)
        if name == "len" and len(args) == 1 and \
                _chan_elem(self.expr_type(fn, args[0])) \
                is not None:
            handle = self.gen_expr(fn, args[0])
            out = fn.fresh()
            fn.emit(f"{out} = call i64 @kat_llvm_chan_len"
                    f"(ptr {handle})")
            return out
        if name == "len" and len(args) == 1 and \
                self.expr_type(fn, args[0]) != "str":
            raise LlvmUnsupported(
                f"len() on {self.expr_type(fn, args[0])} is "
                f"not in the LLVM backend yet (slices 1-68: "
                f"len(str) / len(Vec) / len([T; N]) / len(Map))",
                e.get("line"))
        if name == "len" and len(args) == 1 and \
                self.expr_type(fn, args[0]) == "str":
            val = self.gen_expr(fn, args[0])
            if self.is_fresh_owned(fn, args[0]):
                self.track_temp(fn, "str", val)
            n = fn.fresh()
            fn.emit(f"{n} = call i64 @strlen(ptr {val})")
            return n
        if name == "assert" and args:
            cond = self.gen_expr(fn, args[0])
            ok_l = fn.fresh_label("assert.ok")
            bad_l = fn.fresh_label("assert.bad")
            fn.emit(f"br i1 {cond}, label %{ok_l}, "
                    f"label %{bad_l}")
            fn.terminated = True
            fn.block(bad_l)
            # Same text as the C runtime; the message expr is
            # only evaluated on failure, like C's ternary.
            path, line = self.loc(e)
            if len(args) > 1:
                pre = self.str_const(
                    f"{path}:{line}: assertion failed: ")
                user = self.gen_expr(fn, args[1])
                msg = fn.fresh()
                fn.emit(f"{msg} = call ptr @kat_llvm_concat"
                        f"(ptr {pre}, ptr {user})")
            else:
                msg = self.str_const(
                    f"{path}:{line}: assertion failed")
            fn.emit(f"call void @kat_llvm_panic(ptr {msg})")
            fn.emit("unreachable")
            fn.terminated = True
            fn.block(ok_l)
            return "0"
        if name == "panic" and args:
            # C: kat: panic: <file>:<line>: <msg> (kat_panic_at)
            val = self.gen_expr(fn, args[0])
            path, line = self.loc(e)
            pre = self.str_const(f"{path}:{line}: ")
            msg = fn.fresh()
            fn.emit(f"{msg} = call ptr @kat_llvm_concat"
                    f"(ptr {pre}, ptr {val})")
            fn.emit(f"call void @kat_llvm_panic(ptr {msg})")
            fn.emit("unreachable")
            fn.terminated = True
            fn.block(fn.fresh_label("after.panic"))
            return "0"
        if name == "exit" and args:
            val = self.gen_expr(fn, args[0])
            code = fn.fresh()
            fn.emit(f"{code} = trunc i64 {val} to i32")
            fn.emit(f"call void @exit(i32 {code})")
            fn.emit("unreachable")
            fn.terminated = True
            fn.block(fn.fresh_label("after.exit"))
            return "0"
        if name in ("atomicI64", "atomicBool") and args:
            return self.gen_atomic_new(fn, e, name)
        if name == "strOf" and args:
            return self.to_str(fn, args[0])
        if name == "toF64" and args:
            val = self.gen_expr(fn, args[0])
            return self.coerce(fn, val,
                               self.expr_type(fn, args[0]),
                               "f64", e)
        if name == "toI64" and args:
            val = self.gen_expr(fn, args[0])
            if self.expr_type(fn, args[0]) == "i64":
                return val
            # Slice 48: saturate like C's kat_to_i64 (NaN -> 0,
            # clamp to INT64_MIN/MAX, truncate toward zero).
            # A bare fptosi is poison out of range: toI64(1e30)
            # returned garbage here while C99 clamped.
            isnan = fn.fresh()
            fn.emit(f"{isnan} = fcmp uno double {val}, {val}")
            safe = fn.fresh()
            fn.emit(f"{safe} = select i1 {isnan}, double 0.0, "
                    f"double {val}")
            hi = fn.fresh()
            fn.emit(f"{hi} = fcmp oge double {safe}, "
                    f"9.223372036854776e18")
            lo = fn.fresh()
            fn.emit(f"{lo} = fcmp ole double {safe}, "
                    f"-9.223372036854776e18")
            clamped = fn.fresh()
            # Largest double below 2^63 / exactly -2^63, so
            # fptosi stays in range on both ends; the hi
            # select below yields INT64_MAX, fptosi(-2^63)
            # is already INT64_MIN.
            fn.emit(f"{clamped} = select i1 {hi}, "
                    f"double 9.223372036854775e18, "
                    f"double {safe}")
            clamped2 = fn.fresh()
            fn.emit(f"{clamped2} = select i1 {lo}, "
                    f"double -9.223372036854776e18, "
                    f"double {clamped}")
            clamped = clamped2
            conv = fn.fresh()
            fn.emit(f"{conv} = fptosi double {clamped} to i64")
            out = fn.fresh()
            fn.emit(f"{out} = select i1 {hi}, "
                    f"i64 9223372036854775807, i64 {conv}")
            return out
        if name in ("sqrt", "floor", "ceil", "round",
                    "trunc") and args:
            val = self.gen_expr(fn, args[0])
            val = self.coerce(fn, val,
                              self.expr_type(fn, args[0]),
                              "f64", e)
            out = fn.fresh()
            fn.emit(f"{out} = call double "
                    f"@llvm.{name}.f64(double {val})")
            return out
        if name == "abs" and args:
            val = self.gen_expr(fn, args[0])
            if _base(e.get("arg_type")) == "f64":
                # Slice 48: C's kat_fabs is v < 0 ? -v : v, so
                # abs(-0.0) stays -0.0; llvm.fabs cleared the
                # sign bit and disagreed (0.0, 1/abs = +inf).
                neg = fn.fresh()
                fn.emit(f"{neg} = fcmp olt double {val}, 0.0")
                flipped = fn.fresh()
                fn.emit(f"{flipped} = fneg double {val}")
                out = fn.fresh()
                fn.emit(f"{out} = select i1 {neg}, "
                        f"double {flipped}, double {val}")
                return out
            neg = fn.fresh()
            fn.emit(f"{neg} = icmp slt i64 {val}, 0")
            flipped = fn.fresh()
            fn.emit(f"{flipped} = sub i64 0, {val}")
            out = fn.fresh()
            fn.emit(f"{out} = select i1 {neg}, i64 {flipped}, "
                    f"i64 {val}")
            return out
        if name in ("min", "max") and len(args) == 2:
            t = _base(e.get("arg_type")) or "i64"
            a = self.gen_expr(fn, args[0])
            a = self.coerce(fn, a,
                            self.expr_type(fn, args[0]), t, e)
            b = self.gen_expr(fn, args[1])
            b = self.coerce(fn, b,
                            self.expr_type(fn, args[1]), t, e)
            cond = fn.fresh()
            if t == "f64":
                pred = "olt" if name == "min" else "ogt"
                fn.emit(f"{cond} = fcmp {pred} double {a}, {b}")
            else:
                pred = "slt" if name == "min" else "sgt"
                fn.emit(f"{cond} = icmp {pred} i64 {a}, {b}")
            out = fn.fresh()
            fn.emit(f"{out} = select i1 {cond}, {_IR[t]} {a}, "
                    f"{_IR[t]} {b}")
            if t == "f64":
                # Slice 48: NaN propagates from either side,
                # like C's kat_min_f64/kat_max_f64. The plain
                # select dropped a NaN first argument
                # (min(NaN, 1.0) was 1.0 here, nan on C99).
                a_nan = fn.fresh()
                fn.emit(f"{a_nan} = fcmp uno double {a}, {a}")
                b_nan = fn.fresh()
                fn.emit(f"{b_nan} = fcmp uno double {b}, {b}")
                out2 = fn.fresh()
                fn.emit(f"{out2} = select i1 {b_nan}, "
                        f"double {b}, double {out}")
                out3 = fn.fresh()
                fn.emit(f"{out3} = select i1 {a_nan}, "
                        f"double {a}, double {out2}")
                return out3
            return out
        if name == "swap" and len(args) == 2 and \
                name not in self.fns:
            # Slice 27: swap(a, b) exchanges two mutable places
            # (checker-validated: same stored type, ident/field/
            # index only). Places evaluate once via gen_place,
            # which already derefs &mut slots to owner storage;
            # values move, drop/live flags stay with each place,
            # exactly like C's per-type kat_swap_* helper.
            t = _base(e.get("arg_type")) or \
                _base(self.expr_type(fn, args[0]))
            irt = self.ir_type(t, e)
            pa, _ = self.gen_place(fn, args[0])
            pb, _ = self.gen_place(fn, args[1])
            va = fn.fresh()
            fn.emit(f"{va} = load {irt}, ptr {pa}")
            vb = fn.fresh()
            fn.emit(f"{vb} = load {irt}, ptr {pb}")
            fn.emit(f"store {irt} {vb}, ptr {pa}")
            fn.emit(f"store {irt} {va}, ptr {pb}")
            return "0"
        if name in ("gcCollect", "gcLive", "gcCollections",
                    "gcPauseMaxMs", "gcPauseAvgMs",
                    "allocLive") and not args:
            # Slice 19: real tracked-allocation GC (llvm_gc.c).
            helper = {"gcCollect": "kat_gc_collect",
                      "gcLive": "kat_gc_live",
                      "gcCollections": "kat_gc_collections",
                      "gcPauseMaxMs": "kat_gc_pause_max_ms",
                      "gcPauseAvgMs": "kat_gc_pause_avg_ms",
                      "allocLive": "kat_alloc_live"}[name]
            irt = "double" if name.startswith("gcPause") \
                else "i64"
            out = fn.fresh()
            fn.emit(f"{out} = call {irt} @{helper}()")
            return out
        if name in _NATIVE13 or name in (
                "envGet", "pi", "eConst", "tau", "split",
                "join", "args", "lines", "isEmpty"):
            return self.gen_native(fn, e, name, args)
        if e.get("generic_fn"):
            name = _mono_name(e["generic_fn"], e["type_args"])
        decl = self.fns.get(name)
        if decl is None:
            raise LlvmUnsupported(
                f"builtin {name}() is not in the LLVM backend "
                f"yet (slices 1-68: print/println/len/strOf/"
                f"assert/panic/exit + scalar math + "
                f"mutex/rwlock/atomic)",
                e.get("line"))
        return self.emit_call(fn, e, name, decl,
                              e.get("args", []))

    # -- native stdlib core (slice 13) --------------------------
    def gen_native_arg(self, fn, a):
        """Native builtins borrow their str args (returns are
        fresh allocations), so a fresh owned temporary arg
        drops at statement end like C -- slice 40 found LLVM
        leaking one allocation per such arg (contains(
        toUpper(s), x), udpSendTo(fd, udpFromHost(), ...))."""
        val = self.gen_expr(fn, a)
        if self.is_fresh_owned(fn, a):
            self.track_temp(fn, _base(self.expr_type(fn, a)), val)
        return val

    def gen_native(self, fn, e, name, args):
        if name in ("pi", "eConst", "tau"):
            return _float_const({"pi": 3.141592653589793,
                                 "eConst": 2.718281828459045,
                                 "tau": 6.283185307179586}[name])
        if name == "envGet":
            key = self.gen_native_arg(fn, args[0])
            val = fn.fresh()
            fn.emit(f"{val} = call ptr @kat_llvm_env_get"
                    f"(ptr {key})")
            has = fn.fresh()
            fn.emit(f"{has} = icmp ne ptr {val}, null")
            # Option<str> is {i1, ptr}; tag true = Some here
            # (slice 5 layout), payload "" when None like C's
            # env_get fallback is never observed.
            some = fn.fresh()
            fn.emit(f"{some} = insertvalue {{ i1, ptr }} "
                    f"zeroinitializer, i1 {has}, 0")
            out = fn.fresh()
            fn.emit(f"{out} = insertvalue {{ i1, ptr }} "
                    f"{some}, ptr {val}, 1")
            return out
        if name == "join":
            vec_ptr, _ = self.gen_place(
                fn, args[0], track_fresh=True)
            sep = self.gen_native_arg(fn, args[1])
            out = fn.fresh()
            fn.emit(f"{out} = call ptr @kat_llvm_vec_join"
                    f"(ptr {vec_ptr}, ptr {sep})")
            return out
        if name == "isEmpty":
            # Slice 92: one byte load, like C.
            text = self.gen_native_arg(fn, args[0])
            byte = fn.fresh()
            fn.emit(f"{byte} = load i8, ptr {text}")
            out = fn.fresh()
            fn.emit(f"{out} = icmp eq i8 {byte}, 0")
            return out
        if name in ("split", "lines"):
            # Perf loop 2026-12-24: single-pass runtime
            # helpers. The old gen loop called count +
            # part(i), and part(i) rescanned from the
            # start (plus substring strlen of the tail)
            # per piece -- O(n^2) on real CSV/log text.
            text = self.gen_native_arg(fn, args[0])
            fn.tmp += 1
            vec_ptr = f"%native.vec.{fn.tmp}"
            fn.emit(f"{vec_ptr} = alloca %kat.vec")
            fn.emit(f"store %kat.vec zeroinitializer, "
                    f"ptr {vec_ptr}")
            if name == "split":
                sep = self.gen_native_arg(fn, args[1])
                fn.emit(f"call void @kat_llvm_split_into"
                        f"(ptr {vec_ptr}, ptr {text}, "
                        f"ptr {sep})")
            else:
                fn.emit(f"call void @kat_llvm_lines_into"
                        f"(ptr {vec_ptr}, ptr {text})")
            out = fn.fresh()
            fn.emit(f"{out} = load %kat.vec, ptr {vec_ptr}")
            return out
        if name == "args":
            count = fn.fresh()
            fn.emit(f"{count} = call i64 "
                    f"@kat_llvm_arg_count()")
            fn.tmp += 1
            vec_ptr = f"%native.vec.{fn.tmp}"
            idx_slot = f"%native.idx.{fn.tmp}"
            fn.emit(f"{vec_ptr} = alloca %kat.vec")
            fn.emit(f"store %kat.vec zeroinitializer, "
                    f"ptr {vec_ptr}")
            fn.emit(f"{idx_slot} = alloca i64")
            fn.emit(f"store i64 0, ptr {idx_slot}")
            cond_l = fn.fresh_label("native.cond")
            body_l = fn.fresh_label("native.body")
            end_l = fn.fresh_label("native.end")
            fn.branch(cond_l)
            fn.block(cond_l)
            cur = fn.fresh()
            fn.emit(f"{cur} = load i64, ptr {idx_slot}")
            go = fn.fresh()
            fn.emit(f"{go} = icmp slt i64 {cur}, {count}")
            fn.emit(f"br i1 {go}, label %{body_l}, "
                    f"label %{end_l}")
            fn.terminated = True
            fn.block(body_l)
            part = fn.fresh()
            fn.emit(f"{part} = call ptr @kat_llvm_arg"
                    f"(i64 {cur})")
            self.vec_push_val(fn, vec_ptr, "str", part, e)
            nxt = fn.fresh()
            fn.emit(f"{nxt} = add i64 {cur}, 1")
            fn.emit(f"store i64 {nxt}, ptr {idx_slot}")
            fn.branch(cond_l)
            fn.block(end_l)
            out = fn.fresh()
            fn.emit(f"{out} = load %kat.vec, ptr {vec_ptr}")
            return out
        ret, arg_irs, helper = _NATIVE13[name]
        vals = [self.gen_native_arg(fn, a) for a in args]
        call_args = ", ".join(f"{t} {v}" for t, v in
                              zip(arg_irs, vals))
        if name in ("replace", "repeat", "padStart", "padEnd"):
            # Slice 67: size panics carry the call site.
            call_args += f", {self.loc_args(e)}"
        if ret == "void":
            fn.emit(f"call void @{helper}({call_args})")
            return "0"
        out = fn.fresh()
        fn.emit(f"{out} = call {ret} @{helper}({call_args})")
        return out

    # -- Map methods (slice 6) -----------------------------------
    def map_field(self, fn, map_ptr, idx):
        out = fn.fresh()
        fn.emit(f"{out} = getelementptr %kat.map, "
                f"ptr {map_ptr}, i32 0, i32 {idx}")
        return out

    def map_len(self, fn, map_ptr):
        p = self.map_field(fn, map_ptr, 1)
        out = fn.fresh()
        fn.emit(f"{out} = load i64, ptr {p}")
        return out

    def map_get_ptr(self, fn, map_ptr, map_t, key, node=None):
        info = self.map_info(map_t, node)
        out = fn.fresh()
        fn.emit(f"{out} = call ptr @{info['prefix']}_get_ptr"
                f"(ptr {map_ptr}, "
                f"{self.ir_type(info['key'], node)} {key})")
        return out

    def map_val_or_panic(self, fn, ptr, node=None):
        missing = fn.fresh()
        fn.emit(f"{missing} = icmp eq ptr {ptr}, null")
        bad_l = fn.fresh_label("map.missing")
        ok_l = fn.fresh_label("map.found")
        fn.emit(f"br i1 {missing}, label %{bad_l}, "
                f"label %{ok_l}")
        fn.terminated = True
        fn.block(bad_l)
        loc = self.loc_args(node) if node else "ptr null, i64 0"
        fn.emit("call void @kat_llvm_panic_at"
                f"(ptr @.kat.msg.mapkey, {loc})")
        fn.emit("unreachable")
        fn.terminated = True
        fn.block(ok_l)
        return ptr

    def _is_copy_t(self, t):
        """Mirror the checker's is_copy_t for the types this
        backend emits: scalars, &T, fn/fnborrow closure
        values, Option/Result/enums of copy payloads.
        Everything else (str/struct/Vec/Map/[T; N]/fnmove)
        is owned, so Map.get/getOr hand back a &V view
        like C."""
        if t and t.startswith("fnmove("):
            return False
        if _fn_type_parts(t) is not None:
            return True
        if t and t.startswith("&") and \
                not t.startswith("&mut "):
            return True
        t = _base(t)
        if t in ("i64", "f64", "bool"):
            return True
        if _is_handle(t):
            return True  # shared handle copy, like C
        oe = _option_elem(t)
        if oe is not None:
            return self._is_copy_t(oe)
        rp = _result_parts(t)
        if rp is not None:
            return all(self._is_copy_t(a) for a in rp)
        if t in self.enums:
            return all(pt is None or self._is_copy_t(pt)
                       for _, pt in self.enums[t])
        return False

    def _deep_copy_str(self, fn, val):
        out = fn.fresh()
        fn.emit(f"{out} = call ptr @kat_llvm_concat"
                f"(ptr {val}, ptr {self.str_const('')})")
        return out

    def map_method_val_ptr(self, fn, e):
        """Address of get(k)/getOr(k, &dflt) value for owned V:
        get panics on a missing key, getOr selects the borrowed
        default (evaluated before the lookup, like C)."""
        _, recv_t, method = e["method"]
        key_t, _ = _map_parts(recv_t)
        map_ptr, _ = self.gen_place(
            fn, e["fn"]["e"], track_fresh=True)
        key = self.probe_key(fn, e["args"][0], key_t, e)
        default_ptr = None
        if method == "getOr":
            default_ptr = self.gen_borrow_ptr(fn, e["args"][1])
        ptr = self.map_get_ptr(fn, map_ptr, recv_t, key, e)
        if method == "get":
            return self.map_val_or_panic(fn, ptr, e)
        found = fn.fresh()
        fn.emit(f"{found} = icmp ne ptr {ptr}, null")
        out = fn.fresh()
        fn.emit(f"{out} = select i1 {found}, ptr {ptr}, "
                f"ptr {default_ptr}")
        return out

    def _map_for_each(self, fn, entries, cap, info, body,
                      hint="maploop"):
        """Slot-order scan over used entries (C keys/values/
        clone/extend order); body(entry_ptr) emits straight-line
        code per entry. Leaves fn in the end block."""
        entry = info["entry"]
        fn.tmp += 1
        idx_slot = f"%map.scan.idx.{fn.tmp}"
        fn.emit(f"{idx_slot} = alloca i64")
        fn.emit(f"store i64 0, ptr {idx_slot}")
        cond_l = fn.fresh_label(hint + ".cond")
        body_l = fn.fresh_label(hint + ".body")
        do_l = fn.fresh_label(hint + ".do")
        inc_l = fn.fresh_label(hint + ".inc")
        end_l = fn.fresh_label(hint + ".end")
        fn.branch(cond_l)
        fn.block(cond_l)
        cur = fn.fresh()
        fn.emit(f"{cur} = load i64, ptr {idx_slot}")
        in_range = fn.fresh()
        fn.emit(f"{in_range} = icmp slt i64 {cur}, {cap}")
        fn.emit(f"br i1 {in_range}, label %{body_l}, "
                f"label %{end_l}")
        fn.terminated = True
        fn.block(body_l)
        ep = fn.fresh()
        fn.emit(f"{ep} = getelementptr {entry}, "
                f"ptr {entries}, i64 {cur}")
        used = self.emit_map_used(fn, info, ep)
        fn.emit(f"br i1 {used}, label %{do_l}, label %{inc_l}")
        fn.terminated = True
        fn.block(do_l)
        body(ep)
        fn.branch(inc_l)
        fn.block(inc_l)
        cur = fn.fresh()
        fn.emit(f"{cur} = load i64, ptr {idx_slot}")
        nxt = fn.fresh()
        fn.emit(f"{nxt} = add i64 {cur}, 1")
        fn.emit(f"store i64 {nxt}, ptr {idx_slot}")
        fn.branch(cond_l)
        fn.block(end_l)

    def _map_entries_cap(self, fn, map_ptr):
        ep = self.map_field(fn, map_ptr, 0)
        entries = fn.fresh()
        fn.emit(f"{entries} = load ptr, ptr {ep}")
        cp = self.map_field(fn, map_ptr, 2)
        cap = fn.fresh()
        fn.emit(f"{cap} = load i64, ptr {cp}")
        return entries, cap

    def _map_entry_load(self, fn, info, ep, idx, t, node=None):
        p = fn.fresh()
        fn.emit(f"{p} = getelementptr {info['entry']}, "
                f"ptr {ep}, i32 0, i32 {idx}")
        out = fn.fresh()
        fn.emit(f"{out} = load {self.ir_type(t, node)}, ptr {p}")
        # Slice 36: keys/values/clone collect clones, so the
        # result owns its values independent of the entries.
        return self.emit_clone_value(fn, t, out, node)

    def gen_map_closure_method(self, fn, e, map_ptr, info,
                               method):
        """Map.retain/any/all/count/forEach (slice 9): slot
        order scan re-reading entries/cap like C, key/value
        lent (copy by value, owned as &T, &str as the string
        pointer), any/all short-circuit, retain tombstones
        removed entries and decrements len."""
        key_t, val_t = info["key"], info["val"]
        cl_type = e.get("closure_type")
        fp = _fn_type_parts(cl_type)
        if fp is None:
            raise LlvmUnsupported(
                f"Map.{method}() closure is not in the LLVM "
                f"backend yet (slice 9)", e.get("line"))
        cl_val = self.gen_expr(fn, e["args"][0])
        entry = info["entry"]
        fn.tmp += 1
        idx_slot = f"%map.cl.idx.{fn.tmp}"
        fn.emit(f"{idx_slot} = alloca i64")
        fn.emit(f"store i64 0, ptr {idx_slot}")
        res_irt = "i64" if method == "count" else "i1"
        res_slot = None
        if method in ("any", "all", "count"):
            res_slot = f"%map.cl.res.{fn.tmp}"
            init = {"any": "false", "all": "true",
                    "count": "0"}[method]
            fn.emit(f"{res_slot} = alloca {res_irt}")
            fn.emit(f"store {res_irt} {init}, ptr {res_slot}")
        cond_l = fn.fresh_label("mapcl.cond")
        body_l = fn.fresh_label("mapcl.body")
        do_l = fn.fresh_label("mapcl.do")
        inc_l = fn.fresh_label("mapcl.inc")
        end_l = fn.fresh_label("mapcl.end")
        fn.branch(cond_l)
        fn.block(cond_l)
        cur = fn.fresh()
        fn.emit(f"{cur} = load i64, ptr {idx_slot}")
        _entries, cap = self._map_entries_cap(fn, map_ptr)
        in_range = fn.fresh()
        fn.emit(f"{in_range} = icmp slt i64 {cur}, {cap}")
        go = in_range
        if method in ("any", "all"):
            res = fn.fresh()
            fn.emit(f"{res} = load i1, ptr {res_slot}")
            stop = res
            if method == "all":
                stop = fn.fresh()
                fn.emit(f"{stop} = xor i1 {res}, true")
            not_stop = fn.fresh()
            fn.emit(f"{not_stop} = xor i1 {stop}, true")
            go = fn.fresh()
            fn.emit(f"{go} = and i1 {in_range}, {not_stop}")
        fn.emit(f"br i1 {go}, label %{body_l}, "
                f"label %{end_l}")
        fn.terminated = True
        fn.block(body_l)
        entries, _cap = self._map_entries_cap(fn, map_ptr)
        ep = fn.fresh()
        fn.emit(f"{ep} = getelementptr {entry}, "
                f"ptr {entries}, i64 {cur}")
        used = self.emit_map_used(fn, info, ep)
        fn.emit(f"br i1 {used}, label %{do_l}, "
                f"label %{inc_l}")
        fn.terminated = True
        fn.block(do_l)

        def lent(param_t, idx, t):
            p = fn.fresh()
            fn.emit(f"{p} = getelementptr {entry}, ptr {ep}, "
                    f"i32 0, i32 {idx}")
            if _is_ref_scalar(param_t):
                return "ptr", p
            val = fn.fresh()
            fn.emit(f"{val} = load {self.ir_type(t, e)}, "
                    f"ptr {p}")
            if not _is_ref_scalar(param_t):
                self.emit_retain_value(fn, param_t, val)
            return self.ir_type(param_t, e), val

        pred = self.call_closure_val(
            fn, cl_val, cl_type,
            [lent(fp[0][0], 0, key_t),
             lent(fp[0][1], 1, val_t)], e)
        if method == "forEach":
            pass
        elif method == "count":
            def inc():
                cur_res = fn.fresh()
                fn.emit(f"{cur_res} = load i64, "
                        f"ptr {res_slot}")
                nxt = fn.fresh()
                fn.emit(f"{nxt} = add i64 {cur_res}, 1")
                fn.emit(f"store i64 {nxt}, ptr {res_slot}")
            self._if(fn, pred, inc, hint="mapcount")
        elif method == "any":
            self._if(fn, pred, lambda: fn.emit(
                f"store i1 true, ptr {res_slot}"),
                hint="mapany")
        elif method == "all":
            not_pred = fn.fresh()
            fn.emit(f"{not_pred} = xor i1 {pred}, true")
            self._if(fn, not_pred, lambda: fn.emit(
                f"store i1 false, ptr {res_slot}"),
                hint="mapall")
        else:  # retain
            def remove():
                # Recompute the entry like C's macro does
                # after the call (the closure may have grown
                # the table in #nonstrict).
                entries2, _c = self._map_entries_cap(
                    fn, map_ptr)
                ep2 = fn.fresh()
                fn.emit(f"{ep2} = getelementptr {entry}, "
                        f"ptr {entries2}, i64 {cur}")
                if self.drop_enabled():
                    self.drop_map_entry_at(fn, info, ep2)
                for idx, t in ((0, key_t), (1, val_t)):
                    p = fn.fresh()
                    fn.emit(f"{p} = getelementptr {entry}, "
                            f"ptr {ep2}, i32 0, i32 {idx}")
                    fn.emit(f"store {self.ir_type(t, e)} "
                            f"{self.default_val(t)}, ptr {p}")
                self.emit_map_tombstone(fn, info, ep2)
                lenp = self.map_field(fn, map_ptr, 1)
                length = fn.fresh()
                fn.emit(f"{length} = load i64, ptr {lenp}")
                nxt = fn.fresh()
                fn.emit(f"{nxt} = sub i64 {length}, 1")
                fn.emit(f"store i64 {nxt}, ptr {lenp}")

            not_pred = fn.fresh()
            fn.emit(f"{not_pred} = xor i1 {pred}, true")
            self._if(fn, not_pred, remove, hint="mapretain")
        fn.branch(inc_l)
        fn.block(inc_l)
        cur = fn.fresh()
        fn.emit(f"{cur} = load i64, ptr {idx_slot}")
        nxt = fn.fresh()
        fn.emit(f"{nxt} = add i64 {cur}, 1")
        fn.emit(f"store i64 {nxt}, ptr {idx_slot}")
        fn.branch(cond_l)
        fn.block(end_l)
        if res_slot is None:
            return "0"
        out = fn.fresh()
        fn.emit(f"{out} = load {res_irt}, ptr {res_slot}")
        return out

    def gen_map_method(self, fn, e):
        _, recv_t, method = e["method"]
        args = e.get("args", [])
        if method == "new":
            self.ir_type(e.get("type"), e)  # validate K/V
            return "zeroinitializer"
        mp = _map_parts(recv_t)
        if mp is None:
            raise LlvmUnsupported(
                f"Map method on {recv_t} is not in the LLVM "
                f"backend yet", e.get("line"))
        key_t, val_t = mp
        info = self.map_info(recv_t, e)
        if method in ("retain", "any", "all", "count",
                      "forEach"):
            map_ptr, _ = self.gen_place(
                fn, e["fn"]["e"], track_fresh=True)
            return self.gen_map_closure_method(
                fn, e, map_ptr, info, method)
        if method == "get" and not self._is_copy_t(val_t) \
                and val_t != "str":
            return self.map_method_val_ptr(fn, e)
        if method == "getOr" and not self._is_copy_t(val_t) \
                and val_t != "str":
            return self.map_method_val_ptr(fn, e)
        map_ptr, _ = self.gen_place(
            fn, e["fn"]["e"], track_fresh=True)
        if method == "len":
            return self.map_len(fn, map_ptr)
        if method == "isEmpty":
            length = self.map_len(fn, map_ptr)
            out = fn.fresh()
            fn.emit(f"{out} = icmp eq i64 {length}, 0")
            return out
        if method == "clear":
            fn.emit(f"call void @{info['prefix']}_clear"
                    f"(ptr {map_ptr})")
            return "0"
        if method == "capacity":
            _, cap = self._map_entries_cap(fn, map_ptr)
            return cap
        if method == "reserve":
            n = self.gen_expr(fn, args[0])
            fn.emit(f"call void @{info['prefix']}_reserve"
                    f"(ptr {map_ptr}, i64 {n})")
            return "0"
        if method == "shrinkToFit":
            fn.emit(f"call void @{info['prefix']}_shrinkToFit"
                    f"(ptr {map_ptr})")
            return "0"
        if method in ("keys", "values", "clone"):
            entries, cap = self._map_entries_cap(fn, map_ptr)
            fn.tmp += 1
            if method == "clone":
                slot = f"%map.clone.{fn.tmp}"
                fn.emit(f"{slot} = alloca %kat.map")
                fn.emit(f"store %kat.map zeroinitializer, "
                        f"ptr {slot}")

                def clone_body(ep):
                    key = self._map_entry_load(
                        fn, info, ep, 0, key_t, e)
                    val = self._map_entry_load(
                        fn, info, ep, 1, val_t, e)
                    fn.emit(
                        f"call void @{info['prefix']}_set"
                        f"(ptr {slot}, "
                        f"{self.ir_type(key_t, e)} {key}, "
                        f"{self.ir_type(val_t, e)} {val})")

                self._map_for_each(fn, entries, cap, info,
                                   clone_body, "mapclone")
                out = fn.fresh()
                fn.emit(f"{out} = load %kat.map, ptr {slot}")
                return out
            item_t = key_t if method == "keys" else val_t
            idx = 0 if method == "keys" else 1
            slot = f"%map.{method}.{fn.tmp}"
            fn.emit(f"{slot} = alloca %kat.vec")
            fn.emit(f"store %kat.vec zeroinitializer, "
                    f"ptr {slot}")

            def collect_body(ep):
                item = self._map_entry_load(
                    fn, info, ep, idx, item_t, e)
                self.vec_push_val(fn, slot, item_t, item, e)

            self._map_for_each(fn, entries, cap, info,
                               collect_body, "map" + method)
            out = fn.fresh()
            fn.emit(f"{out} = load %kat.vec, ptr {slot}")
            return out
        if method == "extend":
            other = self.gen_expr(fn, args[0])
            fn.tmp += 1
            slot = f"%map.extend.{fn.tmp}"
            fn.emit(f"{slot} = alloca %kat.map")
            fn.emit(f"store %kat.map {other}, ptr {slot}")
            other_entries, other_cap = \
                self._map_entries_cap(fn, slot)
            recv_entries, _ = self._map_entries_cap(fn, map_ptr)
            alias = fn.fresh()
            fn.emit(f"{alias} = icmp eq ptr {other_entries}, "
                    f"{recv_entries}")
            go_l = fn.fresh_label("mapextend.go")
            done_l = fn.fresh_label("mapextend.done")
            fn.emit(f"br i1 {alias}, label %{done_l}, "
                    f"label %{go_l}")
            fn.terminated = True
            fn.block(go_l)

            def extend_body(ep):
                keyp = fn.fresh()
                fn.emit(f"{keyp} = getelementptr "
                        f"{info['entry']}, ptr {ep}, "
                        f"i32 0, i32 0")
                key = fn.fresh()
                fn.emit(f"{key} = load "
                        f"{self.ir_type(key_t, e)}, ptr {keyp}")
                valp = fn.fresh()
                fn.emit(f"{valp} = getelementptr "
                        f"{info['entry']}, ptr {ep}, "
                        f"i32 0, i32 1")
                val = fn.fresh()
                fn.emit(f"{val} = load "
                        f"{self.ir_type(val_t, e)}, ptr {valp}")
                fn.emit(f"call void @{info['prefix']}_set"
                        f"(ptr {map_ptr}, "
                        f"{self.ir_type(key_t, e)} {key}, "
                        f"{self.ir_type(val_t, e)} {val})")

            self._map_for_each(fn, other_entries, other_cap,
                               info, extend_body, "mapextend")
            if self.drop_enabled():
                # extend moves the source in: entries
                # transferred, only its table drops. In
                # #nonstrict an alias may still point at
                # it, so the collector owns it there.
                fn.emit("call void @kat_llvm_drop_ptr"
                        f"(ptr {other_entries})")
            fn.branch(done_l)
            fn.block(done_l)
            return "0"
        # Key-taking methods: set/get/getOr/has/remove. Set
        # moves the key in; probes borrow (fresh ones drop).
        if method == "set":
            key = self.gen_value_as(fn, args[0], key_t)
            key = self.coerce(fn, key,
                              self.expr_type(fn, args[0]),
                              key_t, e)
        else:
            key = self.probe_key(fn, args[0], key_t, e)
        if method == "set":
            val = self.gen_value_as(fn, args[1], val_t)
            val = self.coerce(fn, val,
                              self.expr_type(fn, args[1]),
                              val_t, e)
            fn.emit(f"call void @{info['prefix']}_set"
                    f"(ptr {map_ptr}, "
                    f"{self.ir_type(key_t, e)} {key}, "
                    f"{self.ir_type(val_t, e)} {val})")
            return "0"
        if method == "remove":
            out = fn.fresh()
            fn.emit(f"{out} = call i1 @{info['prefix']}_remove"
                    f"(ptr {map_ptr}, "
                    f"{self.ir_type(key_t, e)} {key})")
            return out
        if method == "has":
            ptr = self.map_get_ptr(fn, map_ptr, recv_t, key, e)
            out = fn.fresh()
            fn.emit(f"{out} = icmp ne ptr {ptr}, null")
            return out
        if method == "get":
            ptr = self.map_get_ptr(fn, map_ptr, recv_t, key, e)
            ptr = self.map_val_or_panic(fn, ptr, e)
            out = fn.fresh()
            fn.emit(f"{out} = load {self.ir_type(val_t, e)}, "
                    f"ptr {ptr}")
            self.emit_retain_value(fn, val_t, out)
            return out
        if method == "getOr":
            # Copy/str V: default is eager, like C. A
            # refcounted default spills to a statement temp
            # (dropped whether used or not) and the result
            # retains, handing the caller one reference.
            if val_t == "str":
                default = self.gen_expr(fn, args[1])
            else:
                default = self.gen_value_as(fn, args[1], val_t)
                default = self.coerce(
                    fn, default,
                    self.expr_type(fn, args[1]), val_t, e)
                if self.needs_retain(val_t):
                    self.track_temp(fn, val_t, default)
            ptr = self.map_get_ptr(fn, map_ptr, recv_t, key, e)
            found = fn.fresh()
            fn.emit(f"{found} = icmp ne ptr {ptr}, null")

            def load_val():
                out = fn.fresh()
                fn.emit(f"{out} = load "
                        f"{self.ir_type(val_t, e)}, ptr {ptr}")
                return out

            out = self.branch_phi(
                fn, found, self.ir_type(val_t, e),
                load_val, lambda: default, "mapgetor")
            self.emit_retain_value(fn, val_t, out)
            return out
        raise LlvmUnsupported(
            f"Map.{method}() is not in the LLVM backend yet "
            f"(slices 6+9: set/get/getOr/has/remove/len/"
            f"isEmpty/clear/keys/values/clone/extend/capacity/"
            f"reserve/shrinkToFit + closure "
            f"retain/any/all/count/forEach)", e.get("line"))

    # -- Vec closure methods (slice 9) ---------------------------
    _VEC_BY_STATS = (
        "avgBy", "varianceBy", "stddevBy", "sampleVarianceBy",
        "sampleStddevBy", "skewnessBy", "kurtosisBy",
        "geometricMeanBy", "harmonicMeanBy", "rmsBy",
        "medianBy", "quantileBy", "iqrBy", "modeBy", "madBy",
        "rangeBy", "trimmedMeanBy", "winsorizedMeanBy",
        "coefficientOfVariationBy", "standardErrorBy",
        "midhingeBy", "trimeanBy", "bowleySkewnessBy",
        "kellySkewnessBy", "midrangeBy",
        "meanAbsoluteDeviationBy", "giniCoefficientBy",
        "herfindahlIndexBy", "shannonEntropyBy",
        "theilIndexBy", "hooverIndexBy", "palmaRatioBy",
        "atkinsonIndexBy", "quintileRatioBy", "decileRatioBy",
        "p90p10RatioBy", "quartileRatioBy", "interdecileRangeBy",
        "quartileDispersionBy", "quartileDeviationBy",
        "decileDispersionBy", "decileDeviationBy", "middecileBy",
        "midquintileBy", "quintileDeviationBy",
        "quintileDispersionBy", "interquintileRangeBy",
        "interpercentileRangeBy", "percentileDeviationBy",
        "percentileDispersionBy", "midpercentileBy",
        "percentileRatioBy", "octileRatioBy", "sextileRatioBy",
        "septileRatioBy", "nonileRatioBy")
    # Plain twins in the same order; index = @kat_llvm_stat op
    # (llvm_stats.c). Moment ops need no sort/precondition.
    _STAT_OPS = tuple(m[:-2] for m in _VEC_BY_STATS)
    _STAT_MOMENT = frozenset((
        "avg", "variance", "stddev", "sampleVariance",
        "sampleStddev", "skewness", "kurtosis",
        "geometricMean", "harmonicMean", "rms",
        "coefficientOfVariation", "standardError"))

    def _if(self, fn, cond, then_body, else_body=None,
            hint="if"):
        then_l = fn.fresh_label(hint + ".then")
        else_l = fn.fresh_label(hint + ".else")
        end_l = fn.fresh_label(hint + ".end")
        fn.emit(f"br i1 {cond}, label %{then_l}, "
                f"label %{else_l if else_body else end_l}")
        fn.terminated = True
        fn.block(then_l)
        then_body()
        fn.branch(end_l)
        if else_body:
            fn.block(else_l)
            else_body()
            fn.branch(end_l)
        fn.block(end_l)

    def _malloc_checked(self, fn, size):
        buf = fn.fresh()
        fn.emit(f"{buf} = call ptr @kat_gc_malloc(i64 {size})")
        null = fn.fresh()
        fn.emit(f"{null} = icmp eq ptr {buf}, null")
        bad_l = fn.fresh_label("malloc.oom")
        ok_l = fn.fresh_label("malloc.ok")
        fn.emit(f"br i1 {null}, label %{bad_l}, "
                f"label %{ok_l}")
        fn.terminated = True
        fn.block(bad_l)
        fn.emit("call void @kat_llvm_panic"
                "(ptr @.kat.msg.oom)")
        fn.emit("unreachable")
        fn.terminated = True
        fn.block(ok_l)
        return buf

    def _vec_elem_ptr_at(self, fn, vec_ptr, elem, idx,
                         node=None):
        data = self.vec_data(fn, vec_ptr)
        out = fn.fresh()
        fn.emit(f"{out} = getelementptr "
                f"{self.field_ir_type(elem, node)}, "
                f"ptr {data}, i64 {idx}")
        return out

    def _load_elem_at(self, fn, vec_ptr, elem, idx, node=None):
        ptr = self._vec_elem_ptr_at(fn, vec_ptr, elem, idx,
                                    node)
        out = fn.fresh()
        fn.emit(f"{out} = load "
                f"{self.field_ir_type(elem, node)}, ptr {ptr}")
        return out

    def _elem_arg(self, fn, vec_ptr, elem, idx, param_t,
                  node=None):
        """Closure element argument: owned lent as &T (the
        element slot), copy/str/&str by value, like C."""
        if _is_ref_scalar(param_t):
            return "ptr", self._vec_elem_ptr_at(
                fn, vec_ptr, elem, idx, node)
        val = self._load_elem_at(fn, vec_ptr, elem, idx, node)
        # Copy-param closure drops its param copy; retain
        # the element for it (slice 29, like C).
        self.emit_retain_value(fn, param_t, val)
        return self.ir_type(param_t, node), val

    def _vec_closure_loop(self, fn, vec_ptr, elem, hint, body,
                          reverse=False, start=None,
                          decided=None, length=None):
        """Index loop re-reading len/data like C's closure
        method loops (a closure pushing to the same Vec in
        #nonstrict extends the scan); decided() -> i1 stop
        flag checked before each element (short-circuit).
        length snapshots the bound instead (sortBy keys)."""
        fn.tmp += 1
        idx_slot = f"%vec.cl.idx.{fn.tmp}"
        fn.emit(f"{idx_slot} = alloca i64")
        if start is not None:
            init = start
        elif reverse:
            length0 = self.vec_len(fn, vec_ptr)
            init = fn.fresh()
            fn.emit(f"{init} = sub i64 {length0}, 1")
        else:
            init = "0"
        fn.emit(f"store i64 {init}, ptr {idx_slot}")
        cond_l = fn.fresh_label(hint + ".cond")
        body_l = fn.fresh_label(hint + ".body")
        inc_l = fn.fresh_label(hint + ".inc")
        end_l = fn.fresh_label(hint + ".end")
        fn.branch(cond_l)
        fn.block(cond_l)
        cur = fn.fresh()
        fn.emit(f"{cur} = load i64, ptr {idx_slot}")
        if reverse:
            in_range = fn.fresh()
            fn.emit(f"{in_range} = icmp sge i64 {cur}, 0")
        else:
            bound = length if length is not None else \
                self.vec_len(fn, vec_ptr)
            in_range = fn.fresh()
            fn.emit(f"{in_range} = icmp slt i64 {cur}, "
                    f"{bound}")
        go = in_range
        if decided is not None:
            stop = decided()
            not_stop = fn.fresh()
            fn.emit(f"{not_stop} = xor i1 {stop}, true")
            go = fn.fresh()
            fn.emit(f"{go} = and i1 {in_range}, {not_stop}")
        fn.emit(f"br i1 {go}, label %{body_l}, "
                f"label %{end_l}")
        fn.terminated = True
        fn.block(body_l)
        body(cur)
        fn.branch(inc_l)
        fn.block(inc_l)
        cur = fn.fresh()
        fn.emit(f"{cur} = load i64, ptr {idx_slot}")
        nxt = fn.fresh()
        fn.emit(f"{nxt} = {'sub' if reverse else 'add'} "
                f"i64 {cur}, 1")
        fn.emit(f"store i64 {nxt}, ptr {idx_slot}")
        fn.branch(cond_l)
        fn.block(end_l)


    def gen_vec_stat(self, fn, e, vec_ptr, elem, method, by):
        """Slice 18: plain/*By Vec statistics -> Option<f64>.
        Keys collect as f64 in receiver order; @kat_llvm_stat
        (llvm_stats.c) mirrors C's formulas/None conditions."""
        args = e.get("args", [])
        plain = method[:-2] if by else method
        op = self._STAT_OPS.index(plain)
        takes_q = plain in ("quantile", "trimmedMean",
                            "winsorizedMean")
        # Evaluation order matches C: receiver (already a
        # place), then q, then the closure value.
        q = self.gen_expr(fn, args[0]) if takes_q else "0.5"
        cl_val = cl_type = param_t = ret_t = None
        if by:
            cl_type = e.get("closure_type")
            fp = _fn_type_parts(cl_type)
            if fp is None:
                raise LlvmUnsupported(
                    f"Vec.{method}() closure is not in the "
                    f"LLVM backend yet (slice 18)",
                    e.get("line"))
            cl_val = self.gen_expr(
                fn, args[1] if takes_q else args[0])
            param_t, ret_t = fp[0][0], fp[1]
        length = self.vec_len(fn, vec_ptr)
        fn.tmp += 1
        buf_slot = f"%vec.stat.buf.{fn.tmp}"
        fn.emit(f"{buf_slot} = alloca ptr")
        fn.emit(f"store ptr null, ptr {buf_slot}")

        def collect():
            size = fn.fresh()
            fn.emit(f"{size} = mul i64 {length}, 8")
            buf = self._malloc_checked(fn, size)
            fn.emit(f"store ptr {buf}, ptr {buf_slot}")

            def body(idx):
                if by:
                    arg = self._elem_arg(fn, vec_ptr, elem,
                                         idx, param_t, e)
                    key = self.call_closure_val(
                        fn, cl_val, cl_type, [arg], e)
                    key_t = ret_t
                else:
                    key = self._load_elem_at(fn, vec_ptr,
                                             elem, idx, e)
                    key_t = elem
                if key_t == "i64":
                    conv = fn.fresh()
                    fn.emit(f"{conv} = sitofp i64 {key} "
                            f"to double")
                    key = conv
                kp = fn.fresh()
                fn.emit(f"{kp} = getelementptr double, "
                        f"ptr {buf}, i64 {idx}")
                fn.emit(f"store double {key}, ptr {kp}")

            self._vec_closure_loop(fn, vec_ptr, elem,
                                   "vecstat", body,
                                   length=length)

        if plain in self._STAT_MOMENT:
            collect()
        else:
            # Sorted family: C never calls the closure when
            # len/q already makes the result None.
            nonempty = fn.fresh()
            fn.emit(f"{nonempty} = icmp sgt i64 {length}, 0")
            qge = fn.fresh()
            fn.emit(f"{qge} = fcmp oge double {q}, 0.0")
            qok = fn.fresh()
            bound = "olt" if plain in ("trimmedMean",
                                       "winsorizedMean") \
                else "ole"
            limit = "0.5" if bound == "olt" else "1.0"
            fn.emit(f"{qok} = fcmp {bound} double {q}, "
                    f"{limit}")
            go = fn.fresh()
            fn.emit(f"{go} = and i1 {nonempty}, {qge}")
            go2 = fn.fresh()
            fn.emit(f"{go2} = and i1 {go}, {qok}")
            self._if(fn, go2, collect, hint="vecstat.go")
        buf = fn.fresh()
        fn.emit(f"{buf} = load ptr, ptr {buf_slot}")
        ok_slot = f"%vec.stat.ok.{fn.tmp}"
        fn.emit(f"{ok_slot} = alloca i64")
        val = fn.fresh()
        fn.emit(f"{val} = call double @kat_llvm_stat"
                f"(i64 {op}, ptr {buf}, i64 {length}, "
                f"double {q}, ptr {ok_slot})")
        ok_v = fn.fresh()
        fn.emit(f"{ok_v} = load i64, ptr {ok_slot}")
        ok = fn.fresh()
        fn.emit(f"{ok} = icmp ne i64 {ok_v}, 0")
        out_t = _base(e.get("type"))
        return self.branch_phi(
            fn, ok, self.ir_type(out_t, e),
            lambda: self.make_tagged(fn, out_t, "true",
                                     [(1, "f64", val)], e),
            lambda: self.make_tagged(fn, out_t, "false",
                                     [], e),
            "vecstat")

    def gen_vec_closure_method(self, fn, e, vec_ptr, elem,
                               method):
        args = e.get("args", [])
        if method in self._VEC_BY_STATS:
            return self.gen_vec_stat(fn, e, vec_ptr, elem,
                                     method, by=True)
        cl_type = e.get("closure_type")
        fp = _fn_type_parts(cl_type)
        if fp is None:
            raise LlvmUnsupported(
                f"Vec.{method}() closure is not in the LLVM "
                f"backend yet (slice 9)", e.get("line"))
        # Receiver place already evaluated; closure value
        # next, fold's init after it -- exactly C's order.
        cl_arg = args[1] if method == "fold" else args[0]
        cl_val = self.gen_expr(fn, cl_arg)
        param_t = fp[0][1] if method == "fold" else fp[0][0]
        ret_t = fp[1]

        def call_elem(idx):
            arg = self._elem_arg(fn, vec_ptr, elem, idx,
                                 param_t, e)
            return self.call_closure_val(
                fn, cl_val, cl_type, [arg], e)

        def out_vec():
            fn.tmp += 1
            slot = f"%vec.cl.out.{fn.tmp}"
            fn.emit(f"{slot} = alloca %kat.vec")
            fn.emit(f"store %kat.vec zeroinitializer, "
                    f"ptr {slot}")
            return slot

        def load_out(slot):
            out = fn.fresh()
            fn.emit(f"{out} = load %kat.vec, ptr {slot}")
            return out

        def result_slot(irt, init):
            fn.tmp += 1
            slot = f"%vec.cl.res.{fn.tmp}"
            fn.emit(f"{slot} = alloca {irt}")
            fn.emit(f"store {irt} {init}, ptr {slot}")
            return slot

        def load_slot(slot, irt):
            out = fn.fresh()
            fn.emit(f"{out} = load {irt}, ptr {slot}")
            return out

        if method == "map":
            slot = out_vec()

            def body(idx):
                val = call_elem(idx)
                self.vec_push_val(fn, slot, ret_t, val, e)

            self._vec_closure_loop(fn, vec_ptr, elem,
                                   "vecmap", body)
            return load_out(slot)
        if method in ("filter", "takeWhile", "dropWhile"):
            slot = out_vec()
            done = result_slot("i1", "false") \
                if method == "takeWhile" else None
            dropping = result_slot("i1", "true") \
                if method == "dropWhile" else None

            def push_item(idx):
                val = self._load_elem_at(fn, vec_ptr, elem,
                                         idx, e)
                if elem == "str":
                    val = self._deep_copy_str(fn, val)
                else:
                    self.emit_retain_value(fn, elem, val)
                self.vec_push_val(fn, slot, elem, val, e)

            def body(idx):
                if method == "filter":
                    pred = call_elem(idx)
                    self._if(fn, pred,
                             lambda: push_item(idx),
                             hint="vecfilter")
                elif method == "takeWhile":
                    pred = call_elem(idx)
                    self._if(
                        fn, pred, lambda: push_item(idx),
                        lambda: fn.emit(
                            f"store i1 true, ptr {done}"),
                        hint="vectakewhile")
                else:
                    is_dropping = load_slot(dropping, "i1")

                    def check():
                        pred = call_elem(idx)

                        def keep():
                            fn.emit(f"store i1 false, "
                                    f"ptr {dropping}")
                            push_item(idx)

                        not_pred = fn.fresh()
                        fn.emit(f"{not_pred} = xor i1 "
                                f"{pred}, true")
                        self._if(fn, not_pred, keep,
                                 hint="vecdropwhile.keep")

                    self._if(fn, is_dropping, check,
                             lambda: push_item(idx),
                             hint="vecdropwhile")

            decided = (lambda: load_slot(done, "i1")) \
                if method == "takeWhile" else None
            self._vec_closure_loop(fn, vec_ptr, elem,
                                   "vec" + method, body,
                                   decided=decided)
            return load_out(slot)
        if method == "forEach":
            self._vec_closure_loop(
                fn, vec_ptr, elem, "vecforeach",
                lambda idx: call_elem(idx))
            return "0"
        if method in ("any", "all", "count"):
            irt = "i64" if method == "count" else "i1"
            init = {"any": "false", "all": "true",
                    "count": "0"}[method]
            slot = result_slot(irt, init)

            def body(idx):
                pred = call_elem(idx)
                if method == "count":
                    def inc():
                        cur = load_slot(slot, "i64")
                        nxt = fn.fresh()
                        fn.emit(f"{nxt} = add i64 {cur}, 1")
                        fn.emit(f"store i64 {nxt}, ptr {slot}")
                    self._if(fn, pred, inc, hint="veccount")
                elif method == "any":
                    self._if(fn, pred, lambda: fn.emit(
                        f"store i1 true, ptr {slot}"),
                        hint="vecany")
                else:
                    not_pred = fn.fresh()
                    fn.emit(f"{not_pred} = xor i1 {pred}, "
                            f"true")
                    self._if(fn, not_pred, lambda: fn.emit(
                        f"store i1 false, ptr {slot}"),
                        hint="vecall")

            decided = None
            if method == "any":
                decided = lambda: load_slot(slot, "i1")
            elif method == "all":
                def decided():
                    cur = load_slot(slot, "i1")
                    out = fn.fresh()
                    fn.emit(f"{out} = xor i1 {cur}, true")
                    return out
            self._vec_closure_loop(fn, vec_ptr, elem,
                                   "vec" + method, body,
                                   decided=decided)
            return load_slot(slot, irt)
        if method in ("find", "rfind", "position",
                      "rposition"):
            out_t = _base(e.get("type"))
            payload_t = _option_elem(out_t)
            found = result_slot("i1", "false")
            value = result_slot(
                self.field_ir_type(payload_t, e),
                self.default_val(payload_t))

            def body(idx):
                pred = call_elem(idx)

                def hit():
                    if method in ("position", "rposition"):
                        val = idx
                    else:
                        val = self._load_elem_at(
                            fn, vec_ptr, elem, idx, e)
                        if elem == "str":
                            val = self._deep_copy_str(fn, val)
                        else:
                            self.emit_retain_value(
                                fn, elem, val)
                    fn.emit(f"store "
                            f"{self.field_ir_type(payload_t, e)}"
                            f" {val}, ptr {value}")
                    fn.emit(f"store i1 true, ptr {found}")

                self._if(fn, pred, hit, hint="vecfind")

            self._vec_closure_loop(
                fn, vec_ptr, elem, "vec" + method, body,
                reverse=method in ("rfind", "rposition"),
                decided=lambda: load_slot(found, "i1"))
            tag = load_slot(found, "i1")
            val = load_slot(
                value, self.field_ir_type(payload_t, e))
            return self.make_tagged(fn, out_t, tag,
                                    [(1, payload_t, val)], e)
        if method == "partitionPoint":
            lo = result_slot("i64", "0")
            hi = result_slot("i64", self.vec_len(fn, vec_ptr))
            cond_l = fn.fresh_label("vecpp.cond")
            body_l = fn.fresh_label("vecpp.body")
            end_l = fn.fresh_label("vecpp.end")
            fn.branch(cond_l)
            fn.block(cond_l)
            lo_v = load_slot(lo, "i64")
            hi_v = load_slot(hi, "i64")
            go = fn.fresh()
            fn.emit(f"{go} = icmp slt i64 {lo_v}, {hi_v}")
            fn.emit(f"br i1 {go}, label %{body_l}, "
                    f"label %{end_l}")
            fn.terminated = True
            fn.block(body_l)
            span = fn.fresh()
            fn.emit(f"{span} = sub i64 {hi_v}, {lo_v}")
            half = fn.fresh()
            fn.emit(f"{half} = sdiv i64 {span}, 2")
            mid = fn.fresh()
            fn.emit(f"{mid} = add i64 {lo_v}, {half}")
            pred = call_elem(mid)

            def take_lo():
                nxt = fn.fresh()
                fn.emit(f"{nxt} = add i64 {mid}, 1")
                fn.emit(f"store i64 {nxt}, ptr {lo}")

            self._if(fn, pred, take_lo,
                     lambda: fn.emit(
                         f"store i64 {mid}, ptr {hi}"),
                     hint="vecpp")
            fn.branch(cond_l)
            fn.block(end_l)
            return load_slot(lo, "i64")
        if method == "fold":
            acc_t = e.get("acc_type") or fp[0][0]
            init = self.gen_expr(fn, args[0])
            init = self.coerce(fn, init,
                               self.expr_type(fn, args[0]),
                               _base(acc_t), e)
            slot = result_slot(self.ir_type(acc_t, e), init)

            def body(idx):
                acc = load_slot(slot, self.ir_type(acc_t, e))
                arg = self._elem_arg(fn, vec_ptr, elem, idx,
                                     param_t, e)
                val = self.call_closure_val(
                    fn, cl_val, cl_type,
                    [(self.ir_type(acc_t, e), acc), arg], e)
                fn.emit(f"store {self.ir_type(acc_t, e)} "
                        f"{val}, ptr {slot}")

            self._vec_closure_loop(fn, vec_ptr, elem,
                                   "vecfold", body)
            return load_slot(slot, self.ir_type(acc_t, e))
        if method == "retain":
            w = result_slot("i64", "0")

            def body(idx):
                pred = call_elem(idx)

                def keep():
                    w_v = load_slot(w, "i64")
                    same = fn.fresh()
                    fn.emit(f"{same} = icmp eq i64 {w_v}, "
                            f"{idx}")
                    not_same = fn.fresh()
                    fn.emit(f"{not_same} = xor i1 {same}, "
                            f"true")

                    def copy():
                        val = self._load_elem_at(
                            fn, vec_ptr, elem, idx, e)
                        dst = self._vec_elem_ptr_at(
                            fn, vec_ptr, elem, w_v, e)
                        fn.emit(
                            f"store "
                            f"{self.field_ir_type(elem, e)} "
                            f"{val}, ptr {dst}")

                    self._if(fn, not_same, copy,
                             hint="vecretain.copy")
                    nxt = fn.fresh()
                    fn.emit(f"{nxt} = add i64 {w_v}, 1")
                    fn.emit(f"store i64 {nxt}, ptr {w}")

                def drop_rejected():
                    if self.drop_enabled() and \
                            self.needs_drop(elem):
                        val = self._load_elem_at(
                            fn, vec_ptr, elem, idx, e)
                        self.emit_drop_value(fn, elem, val)

                self._if(fn, pred, keep, drop_rejected,
                         hint="vecretain")

            self._vec_closure_loop(fn, vec_ptr, elem,
                                   "vecretain", body)
            w_v = load_slot(w, "i64")
            # Slice 90: truncate zeroes the rejected tail
            # slots (stale copies retained them under GC).
            size = self.elem_size(fn, elem, e)
            fn.emit(f"call void @kat_llvm_vec_truncate"
                    f"(ptr {vec_ptr}, i64 {w_v}, "
                    f"i64 {size})")
            return "0"
        if method in ("sumBy", "productBy"):
            irt = self.ir_type(ret_t, e)
            init = "0" if method == "sumBy" else "1"
            if ret_t == "f64":
                init += ".0"
            slot = result_slot(irt, init)

            def body(idx):
                key = call_elem(idx)
                acc = load_slot(slot, irt)
                val = self.binop(
                    fn, "+" if method == "sumBy" else "*",
                    acc, key, ret_t, ret_t, e)
                fn.emit(f"store {irt} {val}, ptr {slot}")

            self._vec_closure_loop(fn, vec_ptr, elem,
                                   "vec" + method, body)
            return load_slot(slot, irt)
        if method in ("minBy", "maxBy"):
            out_t = _base(e.get("type"))
            length = self.vec_len(fn, vec_ptr)
            nonempty = fn.fresh()
            fn.emit(f"{nonempty} = icmp sgt i64 {length}, 0")
            key_irt = "ptr" if ret_t in ("str", "&str") \
                else self.ir_type(ret_t, e)

            def make_none():
                return self.make_tagged(
                    fn, out_t, "false", [], e)

            def make_some():
                best_i = result_slot("i64", "0")
                first_key = call_elem("0")
                best_k = result_slot(key_irt, first_key)

                def body(idx):
                    key = call_elem(idx)
                    cur = load_slot(best_k, key_irt)
                    if ret_t in ("str", "&str"):
                        c = fn.fresh()
                        fn.emit(f"{c} = call i32 @strcmp"
                                f"(ptr {key}, ptr {cur})")
                        better = fn.fresh()
                        pred = "slt" if method == "minBy" \
                            else "sgt"
                        fn.emit(f"{better} = icmp {pred} "
                                f"i32 {c}, 0")
                    elif ret_t == "f64":
                        better = fn.fresh()
                        pred = "olt" if method == "minBy" \
                            else "ogt"
                        fn.emit(f"{better} = fcmp {pred} "
                                f"double {key}, {cur}")
                    elif ret_t == "bool":
                        ki = fn.fresh()
                        fn.emit(f"{ki} = zext i1 {key} to i64")
                        ci = fn.fresh()
                        fn.emit(f"{ci} = zext i1 {cur} to i64")
                        better = fn.fresh()
                        pred = "slt" if method == "minBy" \
                            else "sgt"
                        fn.emit(f"{better} = icmp {pred} "
                                f"i64 {ki}, {ci}")
                    else:
                        better = fn.fresh()
                        pred = "slt" if method == "minBy" \
                            else "sgt"
                        fn.emit(f"{better} = icmp {pred} "
                                f"i64 {key}, {cur}")

                    def take():
                        # Slice 119: owned str keys drop
                        # (old best here, loser in else,
                        # final best after the loop).
                        if ret_t == "str":
                            self.emit_drop_value(
                                fn, "str", cur)
                        fn.emit(f"store {key_irt} {key}, "
                                f"ptr {best_k}")
                        fn.emit(f"store i64 {idx}, "
                                f"ptr {best_i}")

                    def lose():
                        if ret_t == "str":
                            self.emit_drop_value(
                                fn, "str", key)

                    self._if(fn, better, take, lose,
                             hint="vec" + method)

                self._vec_closure_loop(fn, vec_ptr, elem,
                                       "vec" + method, body,
                                       start="1")
                if ret_t == "str":
                    self.emit_drop_value(
                        fn, "str",
                        load_slot(best_k, key_irt))
                idx = load_slot(best_i, "i64")
                val = self._load_elem_at(fn, vec_ptr, elem,
                                         idx, e)
                if elem == "str":
                    val = self._deep_copy_str(fn, val)
                else:
                    self.emit_retain_value(fn, elem, val)
                return self.make_tagged(
                    fn, out_t, "true", [(1, elem, val)], e)

            return self.branch_phi(
                fn, nonempty, self.ir_type(out_t, e),
                make_some, make_none, "vec" + method)
        if method == "sortBy":
            length = self.vec_len(fn, vec_ptr)
            many = fn.fresh()
            fn.emit(f"{many} = icmp sgt i64 {length}, 1")
            key_irt = "ptr" if ret_t in ("str", "&str") \
                else self.ir_type(ret_t, e)

            def do_sort():
                # Keys computed once per element in order
                # (len <= 1 never calls the closure, like
                # C), indices sorted by key -- slice 51:
                # f64 NaN keys greatest, like C's total
                # order. Perf (2026-12-24): this was a
                # stable insertion sort, O(n^2) where the
                # C backend shell-sorts. Now: a presorted
                # scan that breaks at the first descent
                # (already-sorted input skips the sort in
                # O(n), random input pays ~2 compares),
                # insertion below 64 elements, and C's
                # shell sort (gap = len/2 halving, compare
                # (key, index) so equal keys keep original
                # order) above. Perf (2026-12-24): i64/f64
                # keys at >= 1024 now LSD-radix the indices
                # (stable scatter, like Vec.sort radix) and
                # bool keys counting-partition them; str
                # keys >= 64 stable-merge the indices
                # (shell measured 2-3x slower, C micro
                # 2026-12-24). A strictly-descending scan
                # hit reverses the indices in O(n) for
                # every key type (strict, so no equal
                # keys exist and stability is kept).
                # Final
                # order is identical to the old stable
                # insertion sort and to C in every case.
                ksize = self.elem_size(fn, ret_t
                                       if ret_t != "&str"
                                       else "str", e)
                kbytes = fn.fresh()
                fn.emit(f"{kbytes} = mul i64 {length}, "
                        f"{ksize}")
                keys = self._malloc_checked(fn, kbytes)
                ibytes = fn.fresh()
                fn.emit(f"{ibytes} = mul i64 {length}, 8")
                idxs = self._malloc_checked(fn, ibytes)

                def key_body(idx):
                    key = call_elem(idx)
                    kp = fn.fresh()
                    fn.emit(f"{kp} = getelementptr {key_irt},"
                            f" ptr {keys}, i64 {idx}")
                    fn.emit(f"store {key_irt} {key}, "
                            f"ptr {kp}")
                    ip = fn.fresh()
                    fn.emit(f"{ip} = getelementptr i64, "
                            f"ptr {idxs}, i64 {idx}")
                    fn.emit(f"store i64 {idx}, ptr {ip}")

                self._vec_closure_loop(
                    fn, vec_ptr, elem, "vecsortby.keys",
                    key_body, length=length)

                def load_idx(i):
                    ip = fn.fresh()
                    fn.emit(f"{ip} = getelementptr i64, "
                            f"ptr {idxs}, i64 {i}")
                    out = fn.fresh()
                    fn.emit(f"{out} = load i64, ptr {ip}")
                    return out

                def store_idx(i, v):
                    ip = fn.fresh()
                    fn.emit(f"{ip} = getelementptr i64, "
                            f"ptr {idxs}, i64 {i}")
                    fn.emit(f"store i64 {v}, ptr {ip}")

                def load_key(i):
                    kp = fn.fresh()
                    fn.emit(f"{kp} = getelementptr {key_irt},"
                            f" ptr {keys}, i64 {i}")
                    out = fn.fresh()
                    fn.emit(f"{out} = load {key_irt}, "
                            f"ptr {kp}")
                    return out

                def key_gt(a, b):
                    ka, kb = load_key(a), load_key(b)
                    if ret_t in ("str", "&str"):
                        c = fn.fresh()
                        fn.emit(f"{c} = call i32 @strcmp"
                                f"(ptr {ka}, ptr {kb})")
                        out = fn.fresh()
                        fn.emit(f"{out} = icmp sgt i32 {c}, 0")
                        return out
                    if ret_t == "f64":
                        # Slice 51: NaN key greatest.
                        gt = fn.fresh()
                        fn.emit(f"{gt} = fcmp ogt double "
                                f"{ka}, {kb}")
                        an = fn.fresh()
                        fn.emit(f"{an} = fcmp uno double "
                                f"{ka}, {ka}")
                        bord = fn.fresh()
                        fn.emit(f"{bord} = fcmp ord double "
                                f"{kb}, {kb}")
                        gtn = fn.fresh()
                        fn.emit(f"{gtn} = and i1 {an}, {bord}")
                        out = fn.fresh()
                        fn.emit(f"{out} = or i1 {gt}, {gtn}")
                        return out
                    if ret_t == "bool":
                        ai = fn.fresh()
                        fn.emit(f"{ai} = zext i1 {ka} to i64")
                        bi = fn.fresh()
                        fn.emit(f"{bi} = zext i1 {kb} to i64")
                        out = fn.fresh()
                        fn.emit(f"{out} = icmp sgt i64 {ai}, "
                                f"{bi}")
                        return out
                    out = fn.fresh()
                    fn.emit(f"{out} = icmp sgt i64 {ka}, {kb}")
                    return out

                def key_before(a, b):
                    # (key, index) order for the shell
                    # sort: a belongs after b when its key
                    # is greater, or keys are equal (f64:
                    # NaN == NaN, -0 == 0, slice 51) and
                    # a started later -- exactly C's
                    # tie-break, so the result is stable.
                    ka, kb = load_key(a), load_key(b)
                    later = fn.fresh()
                    fn.emit(f"{later} = icmp sgt i64 {a}, "
                            f"{b}")
                    if ret_t in ("str", "&str"):
                        c = fn.fresh()
                        fn.emit(f"{c} = call i32 @strcmp"
                                f"(ptr {ka}, ptr {kb})")
                        gt = fn.fresh()
                        fn.emit(f"{gt} = icmp sgt i32 {c}, 0")
                        eq = fn.fresh()
                        fn.emit(f"{eq} = icmp eq i32 {c}, 0")
                    elif ret_t == "f64":
                        ogt = fn.fresh()
                        fn.emit(f"{ogt} = fcmp ogt double "
                                f"{ka}, {kb}")
                        an = fn.fresh()
                        fn.emit(f"{an} = fcmp uno double "
                                f"{ka}, {ka}")
                        bord = fn.fresh()
                        fn.emit(f"{bord} = fcmp ord double "
                                f"{kb}, {kb}")
                        gtn = fn.fresh()
                        fn.emit(f"{gtn} = and i1 {an}, "
                                f"{bord}")
                        gt = fn.fresh()
                        fn.emit(f"{gt} = or i1 {ogt}, {gtn}")
                        oeq = fn.fresh()
                        fn.emit(f"{oeq} = fcmp oeq double "
                                f"{ka}, {kb}")
                        bn = fn.fresh()
                        fn.emit(f"{bn} = fcmp uno double "
                                f"{kb}, {kb}")
                        both_nan = fn.fresh()
                        fn.emit(f"{both_nan} = and i1 {an}, "
                                f"{bn}")
                        eq = fn.fresh()
                        fn.emit(f"{eq} = or i1 {oeq}, "
                                f"{both_nan}")
                    elif ret_t == "bool":
                        # i1 signed compare would put true
                        # (-1) before false; widen like
                        # key_gt does.
                        ai = fn.fresh()
                        fn.emit(f"{ai} = zext i1 {ka} "
                                f"to i64")
                        bi = fn.fresh()
                        fn.emit(f"{bi} = zext i1 {kb} "
                                f"to i64")
                        gt = fn.fresh()
                        fn.emit(f"{gt} = icmp sgt i64 "
                                f"{ai}, {bi}")
                        eq = fn.fresh()
                        fn.emit(f"{eq} = icmp eq i64 "
                                f"{ai}, {bi}")
                    else:
                        gt = fn.fresh()
                        fn.emit(f"{gt} = icmp sgt "
                                f"{key_irt} {ka}, {kb}")
                        eq = fn.fresh()
                        fn.emit(f"{eq} = icmp eq "
                                f"{key_irt} {ka}, {kb}")
                    tie = fn.fresh()
                    fn.emit(f"{tie} = and i1 {eq}, {later}")
                    out = fn.fresh()
                    fn.emit(f"{out} = or i1 {gt}, {tie}")
                    return out

                def emit_insertion_sort():
                    i_slot = result_slot("i64", "1")
                    cond_l = fn.fresh_label(
                        "vecsortby.cond")
                    body_l = fn.fresh_label(
                        "vecsortby.body")
                    end_l = fn.fresh_label("vecsortby.end")
                    fn.branch(cond_l)
                    fn.block(cond_l)
                    i_v = load_slot(i_slot, "i64")
                    go = fn.fresh()
                    fn.emit(f"{go} = icmp slt i64 {i_v}, "
                            f"{length}")
                    fn.emit(f"br i1 {go}, label %{body_l}, "
                            f"label %{end_l}")
                    fn.terminated = True
                    fn.block(body_l)
                    t_slot = result_slot(
                        "i64", load_idx(i_v))
                    j_slot = result_slot("i64", i_v)
                    wcond_l = fn.fresh_label(
                        "vecsortby.wcond")
                    wbody_l = fn.fresh_label(
                        "vecsortby.wbody")
                    wend_l = fn.fresh_label(
                        "vecsortby.wend")
                    fn.branch(wcond_l)
                    fn.block(wcond_l)
                    j_v = load_slot(j_slot, "i64")
                    pos = fn.fresh()
                    fn.emit(f"{pos} = icmp sgt i64 {j_v}, "
                            f"0")
                    # Short-circuit: key compare only
                    # when j > 0 (idxs[j-1] would read
                    # out of bounds).
                    def check_gt():
                        jm1 = fn.fresh()
                        fn.emit(f"{jm1} = sub i64 {j_v}, "
                                f"1")
                        prev = load_idx(jm1)
                        t_v = load_slot(t_slot, "i64")
                        return key_gt(prev, t_v)

                    gt = self.branch_phi(
                        fn, pos, "i1", check_gt,
                        lambda: "false", "vecsortby.gt")
                    fn.emit(f"br i1 {gt}, label "
                            f"%{wbody_l}, label "
                            f"%{wend_l}")
                    fn.terminated = True
                    fn.block(wbody_l)
                    j_v = load_slot(j_slot, "i64")
                    jm1 = fn.fresh()
                    fn.emit(f"{jm1} = sub i64 {j_v}, 1")
                    prev = load_idx(jm1)
                    store_idx(j_v, prev)
                    fn.emit(f"store i64 {jm1}, "
                            f"ptr {j_slot}")
                    fn.branch(wcond_l)
                    fn.block(wend_l)
                    j_v = load_slot(j_slot, "i64")
                    t_v = load_slot(t_slot, "i64")
                    store_idx(j_v, t_v)
                    i_v = load_slot(i_slot, "i64")
                    nxt = fn.fresh()
                    fn.emit(f"{nxt} = add i64 {i_v}, 1")
                    fn.emit(f"store i64 {nxt}, "
                            f"ptr {i_slot}")
                    fn.branch(cond_l)
                    fn.block(end_l)

                def emit_shell_sort():
                    gap0 = fn.fresh()
                    fn.emit(f"{gap0} = sdiv i64 {length}, "
                            f"2")
                    gap_slot = result_slot("i64", gap0)
                    gcond_l = fn.fresh_label(
                        "vecsortby.gcond")
                    gbody_l = fn.fresh_label(
                        "vecsortby.gbody")
                    gend_l = fn.fresh_label(
                        "vecsortby.gend")
                    fn.branch(gcond_l)
                    fn.block(gcond_l)
                    gap_v = load_slot(gap_slot, "i64")
                    go = fn.fresh()
                    fn.emit(f"{go} = icmp sgt i64 "
                            f"{gap_v}, 0")
                    fn.emit(f"br i1 {go}, label "
                            f"%{gbody_l}, label %{gend_l}")
                    fn.terminated = True
                    fn.block(gbody_l)
                    i_slot = result_slot(
                        "i64", load_slot(gap_slot, "i64"))
                    cond_l = fn.fresh_label(
                        "vecsortby.scond")
                    body_l = fn.fresh_label(
                        "vecsortby.sbody")
                    end_l = fn.fresh_label(
                        "vecsortby.send")
                    fn.branch(cond_l)
                    fn.block(cond_l)
                    i_v = load_slot(i_slot, "i64")
                    go = fn.fresh()
                    fn.emit(f"{go} = icmp slt i64 {i_v}, "
                            f"{length}")
                    fn.emit(f"br i1 {go}, label %{body_l}, "
                            f"label %{end_l}")
                    fn.terminated = True
                    fn.block(body_l)
                    t_slot = result_slot(
                        "i64", load_idx(i_v))
                    j_slot = result_slot("i64", i_v)
                    wcond_l = fn.fresh_label(
                        "vecsortby.swcond")
                    wbody_l = fn.fresh_label(
                        "vecsortby.swbody")
                    wend_l = fn.fresh_label(
                        "vecsortby.swend")
                    fn.branch(wcond_l)
                    fn.block(wcond_l)
                    j_v = load_slot(j_slot, "i64")
                    gap_v = load_slot(gap_slot, "i64")
                    ge = fn.fresh()
                    fn.emit(f"{ge} = icmp sge i64 {j_v}, "
                            f"{gap_v}")
                    # Short-circuit: compare only when
                    # j >= gap (idxs[j-gap] in bounds).
                    def check_before():
                        jm = fn.fresh()
                        fn.emit(f"{jm} = sub i64 {j_v}, "
                                f"{gap_v}")
                        prev = load_idx(jm)
                        t_v = load_slot(t_slot, "i64")
                        return key_before(prev, t_v)

                    before = self.branch_phi(
                        fn, ge, "i1", check_before,
                        lambda: "false", "vecsortby.before")
                    fn.emit(f"br i1 {before}, label "
                            f"%{wbody_l}, label "
                            f"%{wend_l}")
                    fn.terminated = True
                    fn.block(wbody_l)
                    j_v = load_slot(j_slot, "i64")
                    gap_v = load_slot(gap_slot, "i64")
                    jm = fn.fresh()
                    fn.emit(f"{jm} = sub i64 {j_v}, "
                            f"{gap_v}")
                    prev = load_idx(jm)
                    store_idx(j_v, prev)
                    fn.emit(f"store i64 {jm}, "
                            f"ptr {j_slot}")
                    fn.branch(wcond_l)
                    fn.block(wend_l)
                    j_v = load_slot(j_slot, "i64")
                    t_v = load_slot(t_slot, "i64")
                    store_idx(j_v, t_v)
                    i_v = load_slot(i_slot, "i64")
                    nxt = fn.fresh()
                    fn.emit(f"{nxt} = add i64 {i_v}, 1")
                    fn.emit(f"store i64 {nxt}, "
                            f"ptr {i_slot}")
                    fn.branch(cond_l)
                    fn.block(end_l)
                    gap_v = load_slot(gap_slot, "i64")
                    half = fn.fresh()
                    fn.emit(f"{half} = sdiv i64 {gap_v}, "
                            f"2")
                    fn.emit(f"store i64 {half}, "
                            f"ptr {gap_slot}")
                    fn.branch(gcond_l)
                    fn.block(gend_l)

                def emit_for(name, bound, body):
                    i_slot = result_slot("i64", "0")
                    cond_l = fn.fresh_label(name + ".c")
                    body_l = fn.fresh_label(name + ".b")
                    end_l = fn.fresh_label(name + ".e")
                    fn.branch(cond_l)
                    fn.block(cond_l)
                    i_v = load_slot(i_slot, "i64")
                    go = fn.fresh()
                    fn.emit(f"{go} = icmp slt i64 {i_v}, "
                            f"{bound}")
                    fn.emit(f"br i1 {go}, label %{body_l}, "
                            f"label %{end_l}")
                    fn.terminated = True
                    fn.block(body_l)
                    body(load_slot(i_slot, "i64"))
                    i_v = load_slot(i_slot, "i64")
                    nxt = fn.fresh()
                    fn.emit(f"{nxt} = add i64 {i_v}, 1")
                    fn.emit(f"store i64 {nxt}, ptr {i_slot}")
                    fn.branch(cond_l)
                    fn.block(end_l)

                def emit_radix_sortby():
                    # 11-bit LSD radix over the indices at
                    # len >= 1024 (same digit width Vec.sort
                    # measured best). Keys are first
                    # rewritten in place as order-preserving
                    # u64s (i64 sign flip; f64 NaN greatest,
                    # -0 == +0, slice 51), so each of the 6
                    # stable passes just loads keys[idx];
                    # stability keeps equal keys in input
                    # order, exactly the shell tie-break.
                    # 6 passes is even: result lands back
                    # in idxs. Aux + 2048 counts, one alloc.
                    def transform(i_v):
                        v = load_key(i_v)
                        if ret_t == "i64":
                            out = fn.fresh()
                            fn.emit(
                                f"{out} = xor i64 {v}, "
                                f"-9223372036854775808")
                        else:
                            bits = fn.fresh()
                            fn.emit(f"{bits} = bitcast "
                                    f"double {v} to i64")
                            ab = fn.fresh()
                            fn.emit(f"{ab} = and i64 {bits}, "
                                    f"9223372036854775807")
                            isnan = fn.fresh()
                            fn.emit(
                                f"{isnan} = icmp ugt i64 "
                                f"{ab}, 9218868437227405312")
                            iszero = fn.fresh()
                            fn.emit(f"{iszero} = icmp eq "
                                    f"i64 {ab}, 0")
                            sign = fn.fresh()
                            fn.emit(f"{sign} = icmp slt i64 "
                                    f"{bits}, 0")
                            flipped = fn.fresh()
                            fn.emit(f"{flipped} = xor i64 "
                                    f"{bits}, -1")
                            pos = fn.fresh()
                            fn.emit(
                                f"{pos} = or i64 {bits}, "
                                f"-9223372036854775808")
                            normal = fn.fresh()
                            fn.emit(f"{normal} = select i1 "
                                    f"{sign}, i64 {flipped}, "
                                    f"i64 {pos}")
                            canon = fn.fresh()
                            fn.emit(
                                f"{canon} = select i1 "
                                f"{iszero}, i64 "
                                f"-9223372036854775808, "
                                f"i64 {normal}")
                            out = fn.fresh()
                            fn.emit(f"{out} = select i1 "
                                    f"{isnan}, i64 -1, "
                                    f"i64 {canon}")
                        kp = fn.fresh()
                        fn.emit(f"{kp} = getelementptr i64, "
                                f"ptr {keys}, i64 {i_v}")
                        fn.emit(f"store i64 {out}, ptr {kp}")

                    emit_for("vecsortby.rtr", length,
                             transform)
                    abytes = fn.fresh()
                    fn.emit(f"{abytes} = mul i64 "
                            f"{length}, 8")
                    total = fn.fresh()
                    fn.emit(f"{total} = add i64 "
                            f"{abytes}, 16384")
                    aux = self._malloc_checked(fn, total)
                    counts = fn.fresh()
                    fn.emit(f"{counts} = getelementptr "
                            f"i8, ptr {aux}, i64 {abytes}")
                    src_slot = result_slot("ptr", idxs)
                    dst_slot = result_slot("ptr", aux)
                    shift_slot = result_slot("i64", "0")
                    run_slot = result_slot("i64", "0")

                    def digit(idx, shift):
                        kp = fn.fresh()
                        fn.emit(f"{kp} = getelementptr i64, "
                                f"ptr {keys}, i64 {idx}")
                        k = fn.fresh()
                        fn.emit(f"{k} = load i64, ptr {kp}")
                        sh = fn.fresh()
                        fn.emit(f"{sh} = lshr i64 {k}, "
                                f"{shift}")
                        out = fn.fresh()
                        fn.emit(f"{out} = and i64 {sh}, "
                                f"2047")
                        return out

                    def count_ptr(d):
                        q = fn.fresh()
                        fn.emit(f"{q} = getelementptr "
                                f"i64, ptr {counts}, "
                                f"i64 {d}")
                        return q

                    def load_from(base, i_v):
                        q = fn.fresh()
                        fn.emit(f"{q} = getelementptr i64, "
                                f"ptr {base}, i64 {i_v}")
                        out = fn.fresh()
                        fn.emit(f"{out} = load i64, ptr {q}")
                        return out

                    pcond = fn.fresh_label("vecsortby.rpc")
                    pbody = fn.fresh_label("vecsortby.rpb")
                    pend = fn.fresh_label("vecsortby.rpe")
                    fn.branch(pcond)
                    fn.block(pcond)
                    shift = load_slot(shift_slot, "i64")
                    go = fn.fresh()
                    fn.emit(f"{go} = icmp slt i64 "
                            f"{shift}, 64")
                    fn.emit(f"br i1 {go}, label "
                            f"%{pbody}, label %{pend}")
                    fn.terminated = True
                    fn.block(pbody)
                    fn.emit(f"call ptr @memset(ptr "
                            f"{counts}, i32 0, i64 16384)")

                    def count_body(i_v):
                        src = load_slot(src_slot, "ptr")
                        shift = load_slot(shift_slot, "i64")
                        idx = load_from(src, i_v)
                        cp = count_ptr(digit(idx, shift))
                        c = fn.fresh()
                        fn.emit(f"{c} = load i64, ptr {cp}")
                        nxt = fn.fresh()
                        fn.emit(f"{nxt} = add i64 {c}, 1")
                        fn.emit(f"store i64 {nxt}, "
                                f"ptr {cp}")

                    emit_for("vecsortby.rcnt", length,
                             count_body)
                    fn.emit(f"store i64 0, ptr {run_slot}")

                    def prefix_body(b_v):
                        cp = count_ptr(b_v)
                        c = fn.fresh()
                        fn.emit(f"{c} = load i64, ptr {cp}")
                        run = load_slot(run_slot, "i64")
                        fn.emit(f"store i64 {run}, "
                                f"ptr {cp}")
                        nxt = fn.fresh()
                        fn.emit(f"{nxt} = add i64 "
                                f"{run}, {c}")
                        fn.emit(f"store i64 {nxt}, "
                                f"ptr {run_slot}")

                    emit_for("vecsortby.rpre", "2048",
                             prefix_body)

                    def scatter_body(i_v):
                        src = load_slot(src_slot, "ptr")
                        dst = load_slot(dst_slot, "ptr")
                        shift = load_slot(shift_slot, "i64")
                        idx = load_from(src, i_v)
                        cp = count_ptr(digit(idx, shift))
                        pos = fn.fresh()
                        fn.emit(f"{pos} = load i64, ptr {cp}")
                        nxt = fn.fresh()
                        fn.emit(f"{nxt} = add i64 "
                                f"{pos}, 1")
                        fn.emit(f"store i64 {nxt}, "
                                f"ptr {cp}")
                        dp = fn.fresh()
                        fn.emit(f"{dp} = getelementptr i64, "
                                f"ptr {dst}, i64 {pos}")
                        fn.emit(f"store i64 {idx}, ptr {dp}")

                    emit_for("vecsortby.rsca", length,
                             scatter_body)
                    src = load_slot(src_slot, "ptr")
                    dst = load_slot(dst_slot, "ptr")
                    fn.emit(f"store ptr {dst}, "
                            f"ptr {src_slot}")
                    fn.emit(f"store ptr {src}, "
                            f"ptr {dst_slot}")
                    shift = load_slot(shift_slot, "i64")
                    nxt = fn.fresh()
                    fn.emit(f"{nxt} = add i64 {shift}, "
                            f"11")
                    fn.emit(f"store i64 {nxt}, "
                            f"ptr {shift_slot}")
                    fn.branch(pcond)
                    fn.block(pend)
                    fn.emit(f"call void @kat_gc_free"
                            f"(ptr {aux})")

                def emit_bool_count():
                    # Bool keys at len >= 1024: stable
                    # counting partition (falses first, in
                    # input order, then trues) instead of
                    # shell compares. One aux alloc.
                    abytes = fn.fresh()
                    fn.emit(f"{abytes} = mul i64 "
                            f"{length}, 8")
                    aux = self._malloc_checked(fn, abytes)
                    fpos_slot = result_slot("i64", "0")
                    tpos_slot = result_slot("i64", "0")

                    def count_body(i_v):
                        idx = load_idx(i_v)
                        flag = load_key(idx)
                        inc = fn.fresh()
                        fn.emit(f"{inc} = select i1 {flag}, "
                                f"i64 0, i64 1")
                        cur = load_slot(fpos_slot, "i64")
                        nxt = fn.fresh()
                        fn.emit(f"{nxt} = add i64 {cur}, "
                                f"{inc}")
                        fn.emit(f"store i64 {nxt}, "
                                f"ptr {fpos_slot}")

                    emit_for("vecsortby.bcnt", length,
                             count_body)
                    falses = load_slot(fpos_slot, "i64")
                    fn.emit(f"store i64 {falses}, "
                            f"ptr {tpos_slot}")
                    fn.emit(f"store i64 0, ptr {fpos_slot}")

                    def scatter_body(i_v):
                        idx = load_idx(i_v)
                        flag = load_key(idx)
                        fpos = load_slot(fpos_slot, "i64")
                        tpos = load_slot(tpos_slot, "i64")
                        pos = fn.fresh()
                        fn.emit(f"{pos} = select i1 {flag}, "
                                f"i64 {tpos}, i64 {fpos}")
                        dp = fn.fresh()
                        fn.emit(f"{dp} = getelementptr i64, "
                                f"ptr {aux}, i64 {pos}")
                        fn.emit(f"store i64 {idx}, ptr {dp}")
                        finc = fn.fresh()
                        fn.emit(f"{finc} = select i1 {flag}, "
                                f"i64 0, i64 1")
                        nf = fn.fresh()
                        fn.emit(f"{nf} = add i64 {fpos}, "
                                f"{finc}")
                        fn.emit(f"store i64 {nf}, "
                                f"ptr {fpos_slot}")
                        tinc = fn.fresh()
                        fn.emit(f"{tinc} = select i1 {flag}, "
                                f"i64 1, i64 0")
                        nt = fn.fresh()
                        fn.emit(f"{nt} = add i64 {tpos}, "
                                f"{tinc}")
                        fn.emit(f"store i64 {nt}, "
                                f"ptr {tpos_slot}")

                    emit_for("vecsortby.bsca", length,
                             scatter_body)
                    fn.emit(f"call ptr @memcpy(ptr {idxs}, "
                            f"ptr {aux}, i64 {abytes})")
                    fn.emit(f"call void @kat_gc_free"
                            f"(ptr {aux})")


                def emit_merge_sortby():
                    # Str keys >= 64: bottom-up stable
                    # merge over the indices, ping-pong
                    # with an aux buffer. C micro
                    # (2026-12-24, keys "k%lu" %5000):
                    # shell 13.70/291.28 ms at 20k/100k,
                    # merge 6.39/95.19 -- shell's strided
                    # compares thrash cache and repeat
                    # strcmp work. qsort_r was faster
                    # still in the C micro (6.38/40.97)
                    # but measured neutral in the real
                    # Kat shape (2026-12-24 perf loop:
                    # cpu within noise on 30x100k pooled
                    # keys and 10x100k built keys, sort
                    # is a minority of build+extract+
                    # permute), so merge stays; it keeps
                    # the (key, index) total order via
                    # key_before, identical to shell/C.
                    abytes = fn.fresh()
                    fn.emit(f"{abytes} = mul i64 "
                            f"{length}, 8")
                    aux = self._malloc_checked(fn, abytes)
                    src_slot = result_slot("ptr", idxs)
                    dst_slot = result_slot("ptr", aux)
                    width_slot = result_slot("i64", "1")
                    lo_slot = result_slot("i64", "0")
                    mid_slot = result_slot("i64", "0")
                    hi_slot = result_slot("i64", "0")
                    i_slot = result_slot("i64", "0")
                    j_slot = result_slot("i64", "0")
                    k_slot = result_slot("i64", "0")

                    def load_from(base, i):
                        q = fn.fresh()
                        fn.emit(f"{q} = getelementptr i64, "
                                f"ptr {base}, i64 {i}")
                        out = fn.fresh()
                        fn.emit(f"{out} = load i64, ptr {q}")
                        return out

                    def store_to(base, i, v):
                        q = fn.fresh()
                        fn.emit(f"{q} = getelementptr i64, "
                                f"ptr {base}, i64 {i}")
                        fn.emit(f"store i64 {v}, ptr {q}")

                    def clamp_len(v):
                        over = fn.fresh()
                        fn.emit(f"{over} = icmp sgt i64 "
                                f"{v}, {length}")
                        out = fn.fresh()
                        fn.emit(f"{out} = select i1 {over}, "
                                f"i64 {length}, i64 {v}")
                        return out

                    pcond = fn.fresh_label("vecsortby.mpc")
                    pbody = fn.fresh_label("vecsortby.mpb")
                    pend = fn.fresh_label("vecsortby.mpe")
                    fn.branch(pcond)
                    fn.block(pcond)
                    width = load_slot(width_slot, "i64")
                    go = fn.fresh()
                    fn.emit(f"{go} = icmp slt i64 "
                            f"{width}, {length}")
                    fn.emit(f"br i1 {go}, label %{pbody}, "
                            f"label %{pend}")
                    fn.terminated = True
                    fn.block(pbody)
                    fn.emit(f"store i64 0, ptr {lo_slot}")
                    scond2 = fn.fresh_label("vecsortby.msc")
                    sbody2 = fn.fresh_label("vecsortby.msb")
                    send2 = fn.fresh_label("vecsortby.mse")
                    fn.branch(scond2)
                    fn.block(scond2)
                    lo = load_slot(lo_slot, "i64")
                    go = fn.fresh()
                    fn.emit(f"{go} = icmp slt i64 {lo}, "
                            f"{length}")
                    fn.emit(f"br i1 {go}, label %{sbody2}, "
                            f"label %{send2}")
                    fn.terminated = True
                    fn.block(sbody2)
                    lo = load_slot(lo_slot, "i64")
                    width = load_slot(width_slot, "i64")
                    mid0 = fn.fresh()
                    fn.emit(f"{mid0} = add i64 {lo}, "
                            f"{width}")
                    mid = clamp_len(mid0)
                    fn.emit(f"store i64 {mid}, "
                            f"ptr {mid_slot}")
                    two_w = fn.fresh()
                    fn.emit(f"{two_w} = add i64 {width}, "
                            f"{width}")
                    hi0 = fn.fresh()
                    fn.emit(f"{hi0} = add i64 {lo}, "
                            f"{two_w}")
                    hi = clamp_len(hi0)
                    fn.emit(f"store i64 {hi}, ptr {hi_slot}")
                    fn.emit(f"store i64 {lo}, ptr {i_slot}")
                    fn.emit(f"store i64 {mid}, ptr {j_slot}")
                    fn.emit(f"store i64 {lo}, ptr {k_slot}")
                    mcond = fn.fresh_label("vecsortby.mmc")
                    mcmp = fn.fresh_label("vecsortby.mcmp")
                    mdrain = fn.fresh_label("vecsortby.mdr")
                    mleft = fn.fresh_label("vecsortby.mle")
                    mright = fn.fresh_label("vecsortby.mri")
                    mnext = fn.fresh_label("vecsortby.mnx")
                    fn.branch(mcond)
                    fn.block(mcond)
                    i_v = load_slot(i_slot, "i64")
                    mid = load_slot(mid_slot, "i64")
                    has_i = fn.fresh()
                    fn.emit(f"{has_i} = icmp slt i64 "
                            f"{i_v}, {mid}")
                    j_v = load_slot(j_slot, "i64")
                    hi = load_slot(hi_slot, "i64")
                    has_j = fn.fresh()
                    fn.emit(f"{has_j} = icmp slt i64 "
                            f"{j_v}, {hi}")
                    both = fn.fresh()
                    fn.emit(f"{both} = and i1 {has_i}, "
                            f"{has_j}")
                    fn.emit(f"br i1 {both}, label %{mcmp}, "
                            f"label %{mdrain}")
                    fn.terminated = True
                    fn.block(mcmp)
                    src = load_slot(src_slot, "ptr")
                    i_v = load_slot(i_slot, "i64")
                    j_v = load_slot(j_slot, "i64")
                    # Take left unless it belongs after
                    # right in (key, index) order.
                    after = key_before(
                        load_from(src, i_v),
                        load_from(src, j_v))
                    fn.emit(f"br i1 {after}, label "
                            f"%{mright}, label %{mleft}")
                    fn.terminated = True
                    fn.block(mleft)
                    src = load_slot(src_slot, "ptr")
                    dst = load_slot(dst_slot, "ptr")
                    i_v = load_slot(i_slot, "i64")
                    k_v = load_slot(k_slot, "i64")
                    store_to(dst, k_v, load_from(src, i_v))
                    nxt = fn.fresh()
                    fn.emit(f"{nxt} = add i64 {i_v}, 1")
                    fn.emit(f"store i64 {nxt}, ptr {i_slot}")
                    nxt = fn.fresh()
                    fn.emit(f"{nxt} = add i64 {k_v}, 1")
                    fn.emit(f"store i64 {nxt}, ptr {k_slot}")
                    fn.branch(mcond)
                    fn.block(mright)
                    src = load_slot(src_slot, "ptr")
                    dst = load_slot(dst_slot, "ptr")
                    j_v = load_slot(j_slot, "i64")
                    k_v = load_slot(k_slot, "i64")
                    store_to(dst, k_v, load_from(src, j_v))
                    nxt = fn.fresh()
                    fn.emit(f"{nxt} = add i64 {j_v}, 1")
                    fn.emit(f"store i64 {nxt}, ptr {j_slot}")
                    nxt = fn.fresh()
                    fn.emit(f"{nxt} = add i64 {k_v}, 1")
                    fn.emit(f"store i64 {nxt}, ptr {k_slot}")
                    fn.branch(mcond)
                    fn.block(mdrain)
                    i_v = load_slot(i_slot, "i64")
                    mid = load_slot(mid_slot, "i64")
                    has_i = fn.fresh()
                    fn.emit(f"{has_i} = icmp slt i64 "
                            f"{i_v}, {mid}")
                    fn.emit(f"br i1 {has_i}, label "
                            f"%{mleft}, label %{mnext}")
                    fn.terminated = True
                    fn.block(mnext)
                    j_v = load_slot(j_slot, "i64")
                    hi = load_slot(hi_slot, "i64")
                    has_j = fn.fresh()
                    fn.emit(f"{has_j} = icmp slt i64 "
                            f"{j_v}, {hi}")
                    segdone = fn.fresh_label(
                        "vecsortby.msd")
                    fn.emit(f"br i1 {has_j}, label "
                            f"%{mright}, label %{segdone}")
                    fn.terminated = True
                    fn.block(segdone)
                    lo = load_slot(lo_slot, "i64")
                    width = load_slot(width_slot, "i64")
                    two_w = fn.fresh()
                    fn.emit(f"{two_w} = add i64 {width}, "
                            f"{width}")
                    nxt = fn.fresh()
                    fn.emit(f"{nxt} = add i64 {lo}, "
                            f"{two_w}")
                    fn.emit(f"store i64 {nxt}, ptr {lo_slot}")
                    fn.branch(scond2)
                    fn.block(send2)
                    src = load_slot(src_slot, "ptr")
                    dst = load_slot(dst_slot, "ptr")
                    fn.emit(f"store ptr {dst}, "
                            f"ptr {src_slot}")
                    fn.emit(f"store ptr {src}, "
                            f"ptr {dst_slot}")
                    width = load_slot(width_slot, "i64")
                    nxt = fn.fresh()
                    fn.emit(f"{nxt} = add i64 {width}, "
                            f"{width}")
                    fn.emit(f"store i64 {nxt}, "
                            f"ptr {width_slot}")
                    fn.branch(pcond)
                    fn.block(pend)
                    src = load_slot(src_slot, "ptr")
                    in_aux = fn.fresh()
                    fn.emit(f"{in_aux} = icmp ne ptr "
                            f"{src}, {idxs}")

                    def copy_back():
                        fn.emit(f"call ptr @memcpy(ptr "
                                f"{idxs}, ptr {aux}, "
                                f"i64 {abytes})")

                    self._if(fn, in_aux, copy_back,
                             hint="vecsortby.mcopyback")
                    fn.emit(f"call void @kat_gc_free"
                            f"(ptr {aux})")

                # Presorted scan: tracks ascending and
                # strictly-descending at once, stopping
                # as soon as both die (random input pays
                # a couple of compares). Sorted skips
                # the sort; strictly descending reverses
                # the indices (strict means no equal
                # keys, so stability cannot break --
                # non-increasing with duplicates falls
                # through to the real sort). Sorted skips
                # the identity permute; cap = len either
                # way, like C.
                sorted_slot = result_slot("i1", "true")
                desc_slot = result_slot("i1", "true")
                si_slot = result_slot("i64", "1")
                scond_l = fn.fresh_label(
                    "vecsortby.pcond")
                sbody_l = fn.fresh_label(
                    "vecsortby.pbody")
                send_l = fn.fresh_label("vecsortby.pend")
                fn.branch(scond_l)
                fn.block(scond_l)
                si_v = load_slot(si_slot, "i64")
                lt = fn.fresh()
                fn.emit(f"{lt} = icmp slt i64 {si_v}, "
                        f"{length}")
                flag = load_slot(sorted_slot, "i1")
                dflag = load_slot(desc_slot, "i1")
                either = fn.fresh()
                fn.emit(f"{either} = or i1 {flag}, "
                        f"{dflag}")
                go = fn.fresh()
                fn.emit(f"{go} = and i1 {lt}, {either}")
                fn.emit(f"br i1 {go}, label %{sbody_l}, "
                        f"label %{send_l}")
                fn.terminated = True
                fn.block(sbody_l)
                si_v = load_slot(si_slot, "i64")
                sim1 = fn.fresh()
                fn.emit(f"{sim1} = sub i64 {si_v}, 1")
                prev = load_idx(sim1)
                cur = load_idx(si_v)
                gt = key_gt(prev, cur)
                not_gt = fn.fresh()
                fn.emit(f"{not_gt} = xor i1 {gt}, true")
                was_sorted = load_slot(sorted_slot, "i1")
                still = fn.fresh()
                fn.emit(f"{still} = and i1 {was_sorted}, "
                        f"{not_gt}")
                fn.emit(f"store i1 {still}, "
                        f"ptr {sorted_slot}")
                was_desc = load_slot(desc_slot, "i1")
                still_desc = fn.fresh()
                fn.emit(f"{still_desc} = and i1 "
                        f"{was_desc}, {gt}")
                fn.emit(f"store i1 {still_desc}, "
                        f"ptr {desc_slot}")
                nxt = fn.fresh()
                fn.emit(f"{nxt} = add i64 {si_v}, 1")
                fn.emit(f"store i64 {nxt}, ptr {si_slot}")
                fn.branch(scond_l)
                fn.block(send_l)
                is_sorted = load_slot(sorted_slot, "i1")
                is_desc = load_slot(desc_slot, "i1")

                def emit_unsorted():
                    def emit_rest():
                        small = fn.fresh()
                        fn.emit(f"{small} = icmp slt i64 "
                                f"{length}, 64")
                        self._if(
                            fn, small,
                            emit_insertion_sort,
                            emit_merge_sortby
                            if ret_t in ("str", "&str")
                            else emit_shell_sort,
                            hint="vecsortby.algo")

                    if ret_t in ("i64", "f64", "bool"):
                        big = fn.fresh()
                        fn.emit(f"{big} = icmp sge i64 "
                                f"{length}, 1024")
                        self._if(
                            fn, big,
                            emit_bool_count
                            if ret_t == "bool"
                            else emit_radix_sortby,
                            emit_rest,
                            hint="vecsortby.radix")
                    else:
                        emit_rest()

                def emit_free_scratch():
                    # Slice 119: owned str keys drop
                    # before their buffer (&str aliases
                    # elements -- never dropped).
                    if ret_t == "str":
                        def drop_key(idx):
                            self.emit_drop_value(
                                fn, "str", load_key(idx))

                        self._vec_closure_loop(
                            fn, vec_ptr, elem,
                            "vecsortby.dropkeys", drop_key,
                            length=length)
                    # Perf (2026-12-24): keys/idxs leaked
                    # on every sortBy (allocLive +2, plus
                    # the old buffer below = +3; C frees
                    # all three). kat_gc_free releases in
                    # #strict and is a no-op in #nonstrict,
                    # where the collector owns them.
                    fn.emit("call void @kat_gc_free"
                            f"(ptr {keys})")
                    fn.emit("call void @kat_gc_free"
                            f"(ptr {idxs})")

                # Static permute window (see the helper
                # comment): only 24-32 byte elements get
                # the outlined cycle permute + cap_len
                # helper. Other types emit exactly the
                # original inline code -- referencing
                # the helpers from a 16-byte-element
                # sortBy regressed its already-sorted
                # guard 32 -> 40 ms (measured, code
                # layout in the caller), so they must
                # not be referenced there at all.
                approx = self.approx_type_size(elem)
                in_window = approx is not None and \
                    24 <= approx <= 32

                def emit_cap_len():
                    if in_window:
                        esize = self.elem_size(
                            fn, elem, e)
                        fn.emit("call void "
                                "@kat_llvm_vec_cap_len"
                                f"(ptr {vec_ptr}, "
                                f"i64 {esize})")
                    else:
                        capp = self.vec_field(
                            fn, vec_ptr, 2)
                        fn.emit(f"store i64 {length}, "
                                f"ptr {capp}")

                def emit_sorted_done():
                    # Perf (2026-12-24): the permute is
                    # the identity here, so skip its
                    # malloc + full copy.
                    emit_cap_len()
                    emit_free_scratch()

                def emit_permute():
                    esize = self.elem_size(fn, elem, e)
                    if in_window:
                        # Outlined helper cycle-follows
                        # idxs in place at len >= 1024,
                        # fresh-buffer permutes below
                        # that; cap = len either way.
                        fn.emit("call void "
                                "@kat_llvm_vec_permute"
                                f"(ptr {vec_ptr}, "
                                f"ptr {idxs}, "
                                f"i64 {esize})")
                        emit_free_scratch()
                        return
                    # Fresh exact buffer, cap = len,
                    # old buffer freed (elements
                    # shallow-copied, buffer-only
                    # release): sequential writes and
                    # independent source loads beat
                    # cycle-following outside the
                    # measured window.
                    ebytes = fn.fresh()
                    fn.emit(f"{ebytes} = mul i64 "
                            f"{length}, {esize}")
                    new_data = self._malloc_checked(
                        fn, ebytes)
                    data = self.vec_data(fn, vec_ptr)

                    def permute(idx):
                        src_i = load_idx(idx)
                        src_off = fn.fresh()
                        fn.emit(f"{src_off} = mul i64 "
                                f"{src_i}, {esize}")
                        src = fn.fresh()
                        fn.emit(f"{src} = getelementptr "
                                f"i8, ptr {data}, "
                                f"i64 {src_off}")
                        dst_off = fn.fresh()
                        fn.emit(f"{dst_off} = mul i64 "
                                f"{idx}, {esize}")
                        dst = fn.fresh()
                        fn.emit(f"{dst} = getelementptr "
                                f"i8, ptr {new_data}, "
                                f"i64 {dst_off}")
                        fn.emit(f"call ptr @memcpy"
                                f"(ptr {dst}, ptr {src}, "
                                f"i64 {esize})")

                    self._vec_closure_loop(
                        fn, vec_ptr, elem,
                        "vecsortby.permute", permute,
                        length=length)
                    datap = self.vec_field(fn, vec_ptr, 0)
                    fn.emit(f"store ptr {new_data}, "
                            f"ptr {datap}")
                    capp = self.vec_field(fn, vec_ptr, 2)
                    fn.emit(f"store i64 {length}, "
                            f"ptr {capp}")
                    fn.emit("call void @kat_gc_free"
                            f"(ptr {data})")
                    emit_free_scratch()

                def emit_desc_done():
                    # Perf (2026-12-24): strictly
                    # descending needs no permute buffer
                    # either -- reverse the elements in
                    # place (the Vec.reverse helper),
                    # cap = len like C, free scratch.
                    esize = self.elem_size(fn, elem, e)
                    fn.emit("call void "
                            "@kat_llvm_vec_reverse"
                            f"(ptr {vec_ptr}, "
                            f"i64 {esize})")
                    emit_cap_len()
                    emit_free_scratch()

                def emit_unsorted_permute():
                    emit_unsorted()
                    emit_permute()

                def emit_not_sorted():
                    self._if(fn, is_desc, emit_desc_done,
                             emit_unsorted_permute,
                             hint="vecsortby.desc")

                self._if(fn, is_sorted, emit_sorted_done,
                         emit_not_sorted,
                         hint="vecsortby.presorted")

            self._if(fn, many, do_sort, hint="vecsortby")
            return "0"
        raise LlvmUnsupported(
            f"Vec.{method}() is not in the LLVM backend yet "
            f"(slices 1-68)", e.get("line"))

    def vec_elem_ptr(self, fn, e, vec_ptr):
        """Address of get(i)/first()/last() element, with the
        C panic messages on empty/out-of-bounds."""
        _, recv_t, method = e["method"]
        elem = _vec_elem(recv_t)
        if method == "get":
            idx = self.gen_expr(fn, e["args"][0])
            return self.vec_at(fn, vec_ptr, elem, idx, e)
        length = self.vec_len(fn, vec_ptr)
        empty = fn.fresh()
        fn.emit(f"{empty} = icmp eq i64 {length}, 0")
        bad_l = fn.fresh_label(f"vec.{method}.empty")
        ok_l = fn.fresh_label(f"vec.{method}.ok")
        fn.emit(f"br i1 {empty}, label %{bad_l}, label %{ok_l}")
        fn.terminated = True
        fn.block(bad_l)
        fn.emit(f"call void @kat_llvm_panic_at"
                f"(ptr @.kat.msg.{method}empty, "
                f"{self.loc_args(e)})")
        fn.emit("unreachable")
        fn.terminated = True
        fn.block(ok_l)
        if method == "first":
            idx = "0"
        else:
            idx = fn.fresh()
            fn.emit(f"{idx} = sub i64 {length}, 1")
        data = self.vec_data(fn, vec_ptr)
        out = fn.fresh()
        fn.emit(f"{out} = getelementptr "
                f"{self.ir_type(elem, e)}, ptr {data}, "
                f"i64 {idx}")
        return out

    def array_elem_ptr(self, fn, e, arr_ptr):
        """Slice 111: address of get(i)/first()/last() element.
        get panics located like indexing (kat_llvm_array_at);
        first/last on [T; 0] never reach here (checker)."""
        _, recv_t, method = e["method"]
        elem, count = _array_parts(recv_t)
        if method == "get":
            idx = self.gen_expr(fn, e["args"][0])
            size = self.elem_size(fn, elem, e)
            out = fn.fresh()
            fn.emit(f"{out} = call ptr @kat_llvm_array_at"
                    f"(ptr {arr_ptr}, i64 {idx}, i64 {count}, "
                    f"i64 {size}, {self.loc_args(e)})")
            return out
        idx = "0" if method == "first" else str(count - 1)
        out = fn.fresh()
        fn.emit(f"{out} = getelementptr "
                f"{self.field_ir_type(elem, e)}, "
                f"ptr {arr_ptr}, i64 {idx}")
        return out

    def array_scan(self, fn, e, arr_ptr, elem, count, method):
        """Slice 111: contains/indexOf/lastIndexOf/countOf
        over [T; N] storage -- vec_scan with a compile-time
        length and the array base as data pointer."""
        want = self.gen_expr(fn, e["args"][0])
        want = self.coerce(fn, want,
                           self.expr_type(fn, e["args"][0]),
                           elem, e)
        if self.is_fresh_owned(fn, e["args"][0]):
            self.track_temp(fn, elem, want)
        fn.tmp += 1
        idx_slot = f"%arr.scan.idx.{fn.tmp}"
        fn.emit(f"{idx_slot} = alloca i64")
        fn.emit(f"store i64 0, ptr {idx_slot}")
        res_slot = f"%arr.scan.res.{fn.tmp}"
        init = "false" if method == "contains" else \
            "0" if method == "countOf" else "-1"
        res_irt = "i1" if method == "contains" else "i64"
        fn.emit(f"{res_slot} = alloca {res_irt}")
        fn.emit(f"store {res_irt} {init}, ptr {res_slot}")
        cond_l = fn.fresh_label("arrscan.cond")
        body_l = fn.fresh_label("arrscan.body")
        inc_l = fn.fresh_label("arrscan.inc")
        end_l = fn.fresh_label("arrscan.end")
        fn.branch(cond_l)
        fn.block(cond_l)
        cur = fn.fresh()
        fn.emit(f"{cur} = load i64, ptr {idx_slot}")
        in_range = fn.fresh()
        fn.emit(f"{in_range} = icmp slt i64 {cur}, {count}")
        go = in_range
        if method in ("contains", "indexOf"):
            res = fn.fresh()
            fn.emit(f"{res} = load {res_irt}, ptr {res_slot}")
            not_found = fn.fresh()
            if method == "contains":
                fn.emit(f"{not_found} = xor i1 {res}, true")
            else:
                fn.emit(f"{not_found} = icmp eq i64 {res}, -1")
            go = fn.fresh()
            fn.emit(f"{go} = and i1 {in_range}, {not_found}")
        fn.emit(f"br i1 {go}, label %{body_l}, label %{end_l}")
        fn.terminated = True
        fn.block(body_l)
        ep = fn.fresh()
        fn.emit(f"{ep} = getelementptr "
                f"{self.field_ir_type(elem, e)}, "
                f"ptr {arr_ptr}, i64 {cur}")
        ev = fn.fresh()
        fn.emit(f"{ev} = load {self.field_ir_type(elem, e)}, "
                f"ptr {ep}")
        eq = self.value_eq(fn, elem, ev, want, e)
        hit_l = fn.fresh_label("arrscan.hit")
        fn.emit(f"br i1 {eq}, label %{hit_l}, label %{inc_l}")
        fn.terminated = True
        fn.block(hit_l)
        if method == "contains":
            fn.emit(f"store i1 true, ptr {res_slot}")
        elif method == "countOf":
            res = fn.fresh()
            fn.emit(f"{res} = load i64, ptr {res_slot}")
            nxt = fn.fresh()
            fn.emit(f"{nxt} = add i64 {res}, 1")
            fn.emit(f"store i64 {nxt}, ptr {res_slot}")
        else:
            fn.emit(f"store i64 {cur}, ptr {res_slot}")
        fn.branch(inc_l)
        fn.block(inc_l)
        nxt = fn.fresh()
        fn.emit(f"{nxt} = add i64 {cur}, 1")
        fn.emit(f"store i64 {nxt}, ptr {idx_slot}")
        fn.branch(cond_l)
        fn.block(end_l)
        out = fn.fresh()
        fn.emit(f"{out} = load {res_irt}, ptr {res_slot}")
        return out

    def gen_array_closure_method(self, fn, e, arr_ptr,
                                 elem, count, method):
        """Slice 114: [T; N] any/all/forEach and predicate
        count/find/rfind/position/rposition, exact Vec
        semantics over the array base with compile-time N:
        receiver then closure evaluate once, any/all/find/
        position short-circuit, rfind/rposition scan from
        the end, find/rfind str deep-copied. Slice 116
        adds map/filter/fold/partitionPoint (fold order:
        receiver, closure, init -- like Vec). Slice 118
        adds takeWhile/dropWhile/minBy/maxBy/sumBy with
        the Vec bodies over compile-time N."""
        cl_type = e.get("closure_type")
        fp = _fn_type_parts(cl_type)
        if fp is None:
            raise LlvmUnsupported(
                f"[{elem}; {count}].{method}() closure is "
                "not in the LLVM backend yet (slice 114)",
                e.get("line"))
        cl_arg = e["args"][1] if method == "fold" \
            else e["args"][0]
        cl_val = self.gen_expr(fn, cl_arg)
        param_t = fp[0][1] if method == "fold" \
            else fp[0][0]

        def elem_arg(idx):
            ep = fn.fresh()
            fn.emit(f"{ep} = getelementptr "
                    f"{self.field_ir_type(elem, e)}, "
                    f"ptr {arr_ptr}, i64 {idx}")
            if _is_ref_scalar(param_t):
                return ("ptr", ep)
            val = fn.fresh()
            fn.emit(f"{val} = load "
                    f"{self.field_ir_type(elem, e)}, "
                    f"ptr {ep}")
            self.emit_retain_value(fn, param_t, val)
            return (self.ir_type(param_t, e), val)

        def call_elem(idx):
            return self.call_closure_val(
                fn, cl_val, cl_type, [elem_arg(idx)], e)

        def result_slot(irt, init):
            fn.tmp += 1
            slot = f"%arr.cl.res.{fn.tmp}"
            fn.emit(f"{slot} = alloca {irt}")
            fn.emit(f"store {irt} {init}, ptr {slot}")
            return slot

        def load_slot(slot, irt):
            out = fn.fresh()
            fn.emit(f"{out} = load {irt}, ptr {slot}")
            return out

        def loop(body, reverse=False, decided=None,
                 start=0):
            fn.tmp += 1
            idx_slot = f"%arr.cl.idx.{fn.tmp}"
            fn.emit(f"{idx_slot} = alloca i64")
            fn.emit(f"store i64 "
                    f"{count - 1 if reverse else start}, "
                    f"ptr {idx_slot}")
            cond_l = fn.fresh_label("arrcl.cond")
            body_l = fn.fresh_label("arrcl.body")
            inc_l = fn.fresh_label("arrcl.inc")
            end_l = fn.fresh_label("arrcl.end")
            fn.branch(cond_l)
            fn.block(cond_l)
            cur = fn.fresh()
            fn.emit(f"{cur} = load i64, ptr {idx_slot}")
            in_range = fn.fresh()
            if reverse:
                fn.emit(f"{in_range} = icmp sge i64 "
                        f"{cur}, 0")
            else:
                fn.emit(f"{in_range} = icmp slt i64 "
                        f"{cur}, {count}")
            go = in_range
            if decided is not None:
                stop = decided()
                not_stop = fn.fresh()
                fn.emit(f"{not_stop} = xor i1 {stop}, true")
                go = fn.fresh()
                fn.emit(f"{go} = and i1 {in_range}, "
                        f"{not_stop}")
            fn.emit(f"br i1 {go}, label %{body_l}, "
                    f"label %{end_l}")
            fn.terminated = True
            fn.block(body_l)
            body(cur)
            fn.branch(inc_l)
            fn.block(inc_l)
            cur = fn.fresh()
            fn.emit(f"{cur} = load i64, ptr {idx_slot}")
            nxt = fn.fresh()
            fn.emit(f"{nxt} = "
                    f"{'sub' if reverse else 'add'} "
                    f"i64 {cur}, 1")
            fn.emit(f"store i64 {nxt}, ptr {idx_slot}")
            fn.branch(cond_l)
            fn.block(end_l)

        if method in ("map", "filter"):
            fn.tmp += 1
            slot = f"%arr.cl.out.{fn.tmp}"
            fn.emit(f"{slot} = alloca %kat.vec")
            fn.emit(f"store %kat.vec zeroinitializer, "
                    f"ptr {slot}")
            if method == "map":
                def body(idx):
                    val = call_elem(idx)
                    self.vec_push_val(
                        fn, slot, fp[1], val, e)
            else:
                def body(idx):
                    pred = call_elem(idx)

                    def push_item():
                        ep = fn.fresh()
                        fn.emit(
                            f"{ep} = getelementptr "
                            f"{self.field_ir_type(elem, e)}"
                            f", ptr {arr_ptr}, i64 {idx}")
                        val = fn.fresh()
                        fn.emit(
                            f"{val} = load "
                            f"{self.field_ir_type(elem, e)}"
                            f", ptr {ep}")
                        self.emit_retain_value(
                            fn, elem, val)
                        self.vec_push_val(
                            fn, slot, elem, val, e)

                    self._if(fn, pred, push_item,
                             hint="arrfilter")

            loop(body)
            out = fn.fresh()
            fn.emit(f"{out} = load %kat.vec, ptr {slot}")
            return out
        if method in ("takeWhile", "dropWhile"):
            # Slice 118: Vec body -- predicate stops at
            # first false, str elements deep-copied.
            fn.tmp += 1
            slot = f"%arr.cl.out.{fn.tmp}"
            fn.emit(f"{slot} = alloca %kat.vec")
            fn.emit(f"store %kat.vec zeroinitializer, "
                    f"ptr {slot}")
            done = result_slot("i1", "false") \
                if method == "takeWhile" else None
            dropping = result_slot("i1", "true") \
                if method == "dropWhile" else None

            def push_item(idx):
                ep = fn.fresh()
                fn.emit(f"{ep} = getelementptr "
                        f"{self.field_ir_type(elem, e)}, "
                        f"ptr {arr_ptr}, i64 {idx}")
                val = fn.fresh()
                fn.emit(f"{val} = load "
                        f"{self.field_ir_type(elem, e)}, "
                        f"ptr {ep}")
                if elem == "str":
                    val = self._deep_copy_str(fn, val)
                else:
                    self.emit_retain_value(fn, elem, val)
                self.vec_push_val(fn, slot, elem, val, e)

            def body(idx):
                if method == "takeWhile":
                    pred = call_elem(idx)
                    self._if(
                        fn, pred, lambda: push_item(idx),
                        lambda: fn.emit(
                            f"store i1 true, ptr {done}"),
                        hint="arrtakewhile")
                else:
                    is_dropping = load_slot(dropping, "i1")

                    def check():
                        pred = call_elem(idx)

                        def keep():
                            fn.emit(f"store i1 false, "
                                    f"ptr {dropping}")
                            push_item(idx)

                        not_pred = fn.fresh()
                        fn.emit(f"{not_pred} = xor i1 "
                                f"{pred}, true")
                        self._if(fn, not_pred, keep,
                                 hint="arrdropwhile.keep")

                    self._if(fn, is_dropping, check,
                             lambda: push_item(idx),
                             hint="arrdropwhile")

            decided = (lambda: load_slot(done, "i1")) \
                if method == "takeWhile" else None
            loop(body, decided=decided)
            out = fn.fresh()
            fn.emit(f"{out} = load %kat.vec, ptr {slot}")
            return out
        if method in ("sumBy", "productBy"):
            # Slice 118/120: Vec body, i64 wrap via
            # binop; identity 0/1 (0.0/1.0 for f64).
            irt = self.ir_type(fp[1], e)
            if method == "sumBy":
                init = "0" if fp[1] == "i64" else "0.0"
            else:
                init = "1" if fp[1] == "i64" else "1.0"
            slot = result_slot(irt, init)

            def body(idx):
                key = call_elem(idx)
                acc = load_slot(slot, irt)
                val = self.binop(
                    fn, "+" if method == "sumBy" else "*",
                    acc, key, fp[1], fp[1], e)
                fn.emit(f"store {irt} {val}, ptr {slot}")

            loop(body)
            return load_slot(slot, irt)
        if method == "avgBy":
            # Slice 120: Vec body -- incremental f64
            # mean, empty None, NaN poisons.
            out_t = _base(e.get("type"))
            slot = result_slot("double", "0.0")

            def body(idx):
                key = call_elem(idx)
                if fp[1] == "i64":
                    kd = fn.fresh()
                    fn.emit(f"{kd} = sitofp i64 {key} "
                            f"to double")
                    key = kd
                mean = load_slot(slot, "double")
                diff = fn.fresh()
                fn.emit(f"{diff} = fsub double {key}, "
                        f"{mean}")
                ip1 = fn.fresh()
                fn.emit(f"{ip1} = add i64 {idx}, 1")
                denom = fn.fresh()
                fn.emit(f"{denom} = sitofp i64 {ip1} "
                        f"to double")
                step = fn.fresh()
                fn.emit(f"{step} = fdiv double {diff}, "
                        f"{denom}")
                nxt = fn.fresh()
                fn.emit(f"{nxt} = fadd double {mean}, "
                        f"{step}")
                fn.emit(f"store double {nxt}, ptr {slot}")

            loop(body)
            nonempty = fn.fresh()
            fn.emit(f"{nonempty} = icmp sgt i64 "
                    f"{count}, 0")
            return self.branch_phi(
                fn, nonempty, self.ir_type(out_t, e),
                lambda: self.make_tagged(
                    fn, out_t, "true",
                    [(1, "f64",
                      load_slot(slot, "double"))], e),
                lambda: self.make_tagged(
                    fn, out_t, "false", [], e),
                "arravgBy")
        if method in ("minBy", "maxBy"):
            # Slice 118: Vec body -- first wins ties,
            # NaN never replaces, str winner deep copy.
            out_t = _base(e.get("type"))
            nonempty = fn.fresh()
            fn.emit(f"{nonempty} = icmp sgt i64 "
                    f"{count}, 0")
            key_irt = "ptr" if fp[1] in ("str", "&str") \
                else self.ir_type(fp[1], e)

            def make_none():
                return self.make_tagged(
                    fn, out_t, "false", [], e)

            def make_some():
                best_i = result_slot("i64", "0")
                first_key = call_elem("0")
                best_k = result_slot(key_irt, first_key)

                def body(idx):
                    key = call_elem(idx)
                    cur = load_slot(best_k, key_irt)
                    if fp[1] in ("str", "&str"):
                        c = fn.fresh()
                        fn.emit(f"{c} = call i32 @strcmp"
                                f"(ptr {key}, ptr {cur})")
                        better = fn.fresh()
                        pred = "slt" if method == "minBy" \
                            else "sgt"
                        fn.emit(f"{better} = icmp {pred} "
                                f"i32 {c}, 0")
                    elif fp[1] == "f64":
                        better = fn.fresh()
                        pred = "olt" if method == "minBy" \
                            else "ogt"
                        fn.emit(f"{better} = fcmp {pred} "
                                f"double {key}, {cur}")
                    elif fp[1] == "bool":
                        ki = fn.fresh()
                        fn.emit(f"{ki} = zext i1 {key} "
                                f"to i64")
                        ci = fn.fresh()
                        fn.emit(f"{ci} = zext i1 {cur} "
                                f"to i64")
                        better = fn.fresh()
                        pred = "slt" if method == "minBy" \
                            else "sgt"
                        fn.emit(f"{better} = icmp {pred} "
                                f"i64 {ki}, {ci}")
                    else:
                        better = fn.fresh()
                        pred = "slt" if method == "minBy" \
                            else "sgt"
                        fn.emit(f"{better} = icmp {pred} "
                                f"i64 {key}, {cur}")

                    def take():
                        # Slice 119: owned str key drops,
                        # Vec body.
                        if fp[1] == "str":
                            self.emit_drop_value(
                                fn, "str", cur)
                        fn.emit(f"store {key_irt} {key}, "
                                f"ptr {best_k}")
                        fn.emit(f"store i64 {idx}, "
                                f"ptr {best_i}")

                    def lose():
                        if fp[1] == "str":
                            self.emit_drop_value(
                                fn, "str", key)

                    self._if(fn, better, take, lose,
                             hint="arr" + method)

                loop(body, start=1)
                if fp[1] == "str":
                    self.emit_drop_value(
                        fn, "str",
                        load_slot(best_k, key_irt))
                idx = load_slot(best_i, "i64")
                ep = fn.fresh()
                fn.emit(f"{ep} = getelementptr "
                        f"{self.field_ir_type(elem, e)}, "
                        f"ptr {arr_ptr}, i64 {idx}")
                val = fn.fresh()
                fn.emit(f"{val} = load "
                        f"{self.field_ir_type(elem, e)}, "
                        f"ptr {ep}")
                if elem == "str":
                    val = self._deep_copy_str(fn, val)
                else:
                    self.emit_retain_value(fn, elem, val)
                return self.make_tagged(
                    fn, out_t, "true", [(1, elem, val)], e)

            return self.branch_phi(
                fn, nonempty, self.ir_type(out_t, e),
                make_some, make_none, "arr" + method)
        if method == "partitionPoint":
            lo = result_slot("i64", "0")
            hi = result_slot("i64", str(count))
            cond_l = fn.fresh_label("arrpp.cond")
            body_l = fn.fresh_label("arrpp.body")
            end_l = fn.fresh_label("arrpp.end")
            fn.branch(cond_l)
            fn.block(cond_l)
            lo_v = load_slot(lo, "i64")
            hi_v = load_slot(hi, "i64")
            go = fn.fresh()
            fn.emit(f"{go} = icmp slt i64 {lo_v}, {hi_v}")
            fn.emit(f"br i1 {go}, label %{body_l}, "
                    f"label %{end_l}")
            fn.terminated = True
            fn.block(body_l)
            span = fn.fresh()
            fn.emit(f"{span} = sub i64 {hi_v}, {lo_v}")
            half = fn.fresh()
            fn.emit(f"{half} = sdiv i64 {span}, 2")
            mid = fn.fresh()
            fn.emit(f"{mid} = add i64 {lo_v}, {half}")
            pred = call_elem(mid)

            def take_lo():
                nxt = fn.fresh()
                fn.emit(f"{nxt} = add i64 {mid}, 1")
                fn.emit(f"store i64 {nxt}, ptr {lo}")

            self._if(fn, pred, take_lo,
                     lambda: fn.emit(
                         f"store i64 {mid}, ptr {hi}"),
                     hint="arrpp")
            fn.branch(cond_l)
            fn.block(end_l)
            return load_slot(lo, "i64")
        if method == "fold":
            acc_t = e.get("acc_type") or fp[0][0]
            init = self.gen_expr(fn, e["args"][0])
            init = self.coerce(
                fn, init,
                self.expr_type(fn, e["args"][0]),
                _base(acc_t), e)
            slot = result_slot(
                self.ir_type(acc_t, e), init)

            def body(idx):
                acc = load_slot(
                    slot, self.ir_type(acc_t, e))
                val = self.call_closure_val(
                    fn, cl_val, cl_type,
                    [(self.ir_type(acc_t, e), acc),
                     elem_arg(idx)], e)
                fn.emit(f"store {self.ir_type(acc_t, e)} "
                        f"{val}, ptr {slot}")

            loop(body)
            return load_slot(slot, self.ir_type(acc_t, e))
        if method == "forEach":
            loop(lambda idx: call_elem(idx))
            return "0"
        if method in ("any", "all", "count"):
            irt = "i64" if method == "count" else "i1"
            init = {"any": "false", "all": "true",
                    "count": "0"}[method]
            slot = result_slot(irt, init)

            def body(idx):
                pred = call_elem(idx)
                if method == "count":
                    def inc():
                        cur = load_slot(slot, "i64")
                        nxt = fn.fresh()
                        fn.emit(f"{nxt} = add i64 {cur}, 1")
                        fn.emit(f"store i64 {nxt}, "
                                f"ptr {slot}")
                    self._if(fn, pred, inc, hint="arrcount")
                elif method == "any":
                    self._if(fn, pred, lambda: fn.emit(
                        f"store i1 true, ptr {slot}"),
                        hint="arrany")
                else:
                    not_pred = fn.fresh()
                    fn.emit(f"{not_pred} = xor i1 {pred}, "
                            "true")
                    self._if(fn, not_pred, lambda: fn.emit(
                        f"store i1 false, ptr {slot}"),
                        hint="arrall")

            decided = None
            if method == "any":
                decided = lambda: load_slot(slot, "i1")
            elif method == "all":
                def decided():
                    cur = load_slot(slot, "i1")
                    out = fn.fresh()
                    fn.emit(f"{out} = xor i1 {cur}, true")
                    return out
            loop(body, decided=decided)
            return load_slot(slot, irt)
        # find/rfind/position/rposition
        out_t = _base(e.get("type"))
        payload_t = _option_elem(out_t)
        found = result_slot("i1", "false")
        value = result_slot(
            self.field_ir_type(payload_t, e),
            self.default_val(payload_t))

        def body(idx):
            pred = call_elem(idx)

            def hit():
                if method in ("position", "rposition"):
                    val = idx
                else:
                    ep = fn.fresh()
                    fn.emit(
                        f"{ep} = getelementptr "
                        f"{self.field_ir_type(elem, e)}, "
                        f"ptr {arr_ptr}, i64 {idx}")
                    val = fn.fresh()
                    fn.emit(
                        f"{val} = load "
                        f"{self.field_ir_type(elem, e)}, "
                        f"ptr {ep}")
                    if elem == "str":
                        val = self._deep_copy_str(fn, val)
                    else:
                        self.emit_retain_value(
                            fn, elem, val)
                fn.emit(f"store "
                        f"{self.field_ir_type(payload_t, e)}"
                        f" {val}, ptr {value}")
                fn.emit(f"store i1 true, ptr {found}")

            self._if(fn, pred, hit, hint="arrfind")

        loop(body, reverse=method in ("rfind", "rposition"),
             decided=lambda: load_slot(found, "i1"))
        tag = load_slot(found, "i1")
        val = load_slot(
            value, self.field_ir_type(payload_t, e))
        return self.make_tagged(fn, out_t, tag,
                                [(1, payload_t, val)], e)

    def gen_array_method(self, fn, e):
        """Slice 111: [T; N] read/search, Vec parity, no alloc."""
        _, recv_t, method = e["method"]
        elem, count = _array_parts(recv_t)
        arr_ptr, _ = self.gen_place(
            fn, e["fn"]["e"], track_fresh=True)
        if method == "isEmpty":
            return "true" if count == 0 else "false"
        if method in ("get", "first", "last"):
            ptr = self.array_elem_ptr(fn, e, arr_ptr)
            if _is_ref_scalar(e.get("type")):
                return ptr
            out = fn.fresh()
            fn.emit(f"{out} = load "
                    f"{self.field_ir_type(elem, e)}, ptr {ptr}")
            self.emit_retain_value(fn, elem, out)
            return out
        if e.get("predicate_form"):
            return self.gen_array_closure_method(
                fn, e, arr_ptr, elem, count, method)
        if method in ("isSorted", "binarySearch"):
            # Slice 115: Vec order scan over the array base
            # with compile-time N, like slice-111 search.
            return self.vec_order_method(
                fn, e, arr_ptr, elem, method,
                data=arr_ptr, length=str(count))
        if method in ("reverse", "swap"):
            # Slice 115: owned values trade slots, nothing
            # drops; swap bounds panic located via
            # kat_llvm_array_at like get, i == j no-op.
            irt = self.field_ir_type(elem, e)
            size = self.elem_size(fn, elem, e)

            def elem_ptr(idx):
                out = fn.fresh()
                fn.emit(f"{out} = getelementptr {irt}, "
                        f"ptr {arr_ptr}, i64 {idx}")
                return out

            def trade(pa, pb):
                va = fn.fresh()
                fn.emit(f"{va} = load {irt}, ptr {pa}")
                vb = fn.fresh()
                fn.emit(f"{vb} = load {irt}, ptr {pb}")
                fn.emit(f"store {irt} {vb}, ptr {pa}")
                fn.emit(f"store {irt} {va}, ptr {pb}")

            if method == "swap":
                ptrs = []
                for arg in e["args"]:
                    idx = self.gen_expr(fn, arg)
                    ptr = fn.fresh()
                    fn.emit(
                        f"{ptr} = call ptr "
                        f"@kat_llvm_array_at(ptr {arr_ptr}, "
                        f"i64 {idx}, i64 {count}, "
                        f"i64 {size}, {self.loc_args(e)})")
                    ptrs.append(ptr)
                trade(ptrs[0], ptrs[1])
                return "0"
            fn.tmp += 1
            idx_slot = f"%arr.rev.idx.{fn.tmp}"
            fn.emit(f"{idx_slot} = alloca i64")
            fn.emit(f"store i64 0, ptr {idx_slot}")
            cond_l = fn.fresh_label("arrrev.cond")
            body_l = fn.fresh_label("arrrev.body")
            inc_l = fn.fresh_label("arrrev.inc")
            end_l = fn.fresh_label("arrrev.end")
            fn.branch(cond_l)
            fn.block(cond_l)
            cur = fn.fresh()
            fn.emit(f"{cur} = load i64, ptr {idx_slot}")
            in_range = fn.fresh()
            fn.emit(f"{in_range} = icmp slt i64 {cur}, "
                    f"{count // 2}")
            fn.emit(f"br i1 {in_range}, label %{body_l}, "
                    f"label %{end_l}")
            fn.terminated = True
            fn.block(body_l)
            mirror = fn.fresh()
            fn.emit(f"{mirror} = sub i64 {count - 1}, "
                    f"{cur}")
            trade(elem_ptr(cur), elem_ptr(mirror))
            fn.branch(inc_l)
            fn.block(inc_l)
            nxt = fn.fresh()
            fn.emit(f"{nxt} = add i64 {cur}, 1")
            fn.emit(f"store i64 {nxt}, ptr {idx_slot}")
            fn.branch(cond_l)
            fn.block(end_l)
            return "0"
        if method in ("min", "max"):
            return self.min_max_scan(
                fn, e, arr_ptr, str(count), elem, method)
        if method in ("sum", "product"):
            return self.sum_product_scan(
                fn, e, arr_ptr, str(count), elem, method)
        if method == "avg":
            return self.avg_scan(
                fn, e, arr_ptr, str(count), elem)
        if e.get("value_form"):
            scan = ("lastIndexOf" if method in
                    ("rfind", "rposition") else "indexOf")
            idx = self.array_scan(
                fn, e, arr_ptr, elem, count, scan)
            out_t = _base(e.get("type"))
            payload_t = _option_elem(out_t)
            found = fn.fresh()
            fn.emit(f"{found} = icmp sge i64 {idx}, 0")

            def some():
                if method in ("position", "rposition"):
                    val = idx
                else:
                    ep = fn.fresh()
                    fn.emit(
                        f"{ep} = getelementptr "
                        f"{self.field_ir_type(elem, e)}, "
                        f"ptr {arr_ptr}, i64 {idx}")
                    val = fn.fresh()
                    fn.emit(
                        f"{val} = load "
                        f"{self.field_ir_type(elem, e)}, "
                        f"ptr {ep}")
                    if elem == "str":
                        val = self._deep_copy_str(fn, val)
                    else:
                        self.emit_retain_value(fn, elem, val)
                return self.make_tagged(
                    fn, out_t, "true",
                    [(1, payload_t, val)], e)

            return self.branch_phi(
                fn, found, self.ir_type(out_t, e), some,
                lambda: self.make_tagged(
                    fn, out_t, "false", [], e),
                "arrvaluefind")
        return self.array_scan(
            fn, e, arr_ptr, elem, count, method)

    def gen_vec_method(self, fn, e):
        _, recv_t, method = e["method"]
        args = e.get("args", [])
        if method == "new":
            self.ir_type(e.get("type"), e)  # validate element
            return "zeroinitializer"
        elem = _vec_elem(recv_t)
        if elem is None:
            raise LlvmUnsupported(
                f"Vec method on {recv_t} is not in the LLVM "
                f"backend yet", e.get("line"))
        irt = self.ir_type(elem, e)
        vec_ptr, _ = self.gen_place(
            fn, e["fn"]["e"], track_fresh=True)
        if e.get("value_form"):
            # Slice 107: xs.find(v) / rfind / position /
            # rposition by equality, over the same scan
            # contains/indexOf use (value_eq, Eq impls, NaN
            # never matches); probe borrowed, evaluated once.
            scan = ("lastIndexOf" if method in
                    ("rfind", "rposition") else "indexOf")
            idx = self.vec_scan(fn, e, vec_ptr, elem, scan)
            out_t = _base(e.get("type"))
            payload_t = _option_elem(out_t)
            found = fn.fresh()
            fn.emit(f"{found} = icmp sge i64 {idx}, 0")

            def some():
                if method in ("position", "rposition"):
                    val = idx
                else:
                    val = self._load_elem_at(
                        fn, vec_ptr, elem, idx, e)
                    if elem == "str":
                        val = self._deep_copy_str(fn, val)
                    else:
                        self.emit_retain_value(fn, elem, val)
                return self.make_tagged(
                    fn, out_t, "true",
                    [(1, payload_t, val)], e)

            return self.branch_phi(
                fn, found, self.ir_type(out_t, e), some,
                lambda: self.make_tagged(
                    fn, out_t, "false", [], e),
                "vecvaluefind")
        if method in ("map", "filter", "fold", "any", "all",
                      "count", "find", "rfind", "position",
                      "rposition", "partitionPoint", "retain",
                      "takeWhile", "dropWhile", "forEach",
                      "sortBy", "minBy", "maxBy", "sumBy",
                      "productBy") or \
                method in self._VEC_BY_STATS:
            return self.gen_vec_closure_method(
                fn, e, vec_ptr, elem, method)
        if method == "len":
            return self.vec_len(fn, vec_ptr)
        if method == "capacity":
            p = self.vec_field(fn, vec_ptr, 2)
            out = fn.fresh()
            fn.emit(f"{out} = load i64, ptr {p}")
            return out
        if method == "isEmpty":
            length = self.vec_len(fn, vec_ptr)
            out = fn.fresh()
            fn.emit(f"{out} = icmp eq i64 {length}, 0")
            return out
        if method == "clear":
            self.drop_vec_tail(fn, vec_ptr, elem, "0")
            # Slice 90: zero the dead slots (truncate memsets
            # the tail) so GC scanning the buffer does not
            # retain cleared elements.
            size = self.elem_size(fn, elem, e)
            fn.emit(f"call void @kat_llvm_vec_truncate"
                    f"(ptr {vec_ptr}, i64 0, i64 {size})")
            return "0"
        if method == "push":
            val = self.gen_value_as(fn, args[0], elem)
            val = self.coerce(fn, val,
                              self.expr_type(fn, args[0]),
                              elem, e)
            self.vec_push_val(fn, vec_ptr, elem, val, e)
            return "0"
        if method == "pop":
            new_len = fn.fresh()
            fn.emit(f"{new_len} = call i64 "
                    f"@kat_llvm_vec_pop_len(ptr {vec_ptr}, "
                    f"{self.loc_args(e)})")
            data = self.vec_data(fn, vec_ptr)
            ep = fn.fresh()
            fn.emit(f"{ep} = getelementptr {irt}, ptr {data}, "
                    f"i64 {new_len}")
            out = fn.fresh()
            fn.emit(f"{out} = load {irt}, ptr {ep}")
            # Slice 90: zero the popped slot; a stale copy
            # retained the element under GC.
            fn.emit(f"store {irt} {self.default_val(elem)}, "
                    f"ptr {ep}")
            return out
        if method in ("get", "first", "last"):
            ptr = self.vec_elem_ptr(fn, e, vec_ptr)
            if _is_ref_scalar(e.get("type")):
                return ptr  # &T: caller derefs through place
            out = fn.fresh()
            fn.emit(f"{out} = load {irt}, ptr {ptr}")
            self.emit_retain_value(fn, elem, out)
            return out
        if method == "set":
            idx = self.gen_expr(fn, args[0])
            ptr = self.vec_at(fn, vec_ptr, elem, idx, e)
            val = self.gen_value_as(fn, args[1], elem)
            val = self.coerce(fn, val,
                              self.expr_type(fn, args[1]),
                              elem, e)
            if self.drop_enabled() and \
                    self.needs_drop(elem):
                old = fn.fresh()
                fn.emit(f"{old} = load {irt}, ptr {ptr}")
                self.emit_drop_value(fn, elem, old)
            fn.emit(f"store {irt} {val}, ptr {ptr}")
            return "0"
        if method == "insert":
            idx = self.gen_expr(fn, args[0])
            val = self.gen_value_as(fn, args[1], elem)
            val = self.coerce(fn, val,
                              self.expr_type(fn, args[1]),
                              elem, e)
            fn.tmp += 1
            slot = f"%vec.insert.{fn.tmp}"
            fn.emit(f"{slot} = alloca {irt}")
            fn.emit(f"store {irt} {val}, ptr {slot}")
            size = self.elem_size(fn, elem, e)
            fn.emit(f"call void @kat_llvm_vec_insert"
                    f"(ptr {vec_ptr}, i64 {idx}, ptr {slot}, "
                    f"i64 {size}, {self.loc_args(e)})")
            return "0"
        if method in ("remove", "swapRemove"):
            idx = self.gen_expr(fn, args[0])
            ptr = self.vec_at(fn, vec_ptr, elem, idx, e)
            out = fn.fresh()
            fn.emit(f"{out} = load {irt}, ptr {ptr}")
            size = self.elem_size(fn, elem, e)
            helper = ("@kat_llvm_vec_remove"
                      if method == "remove"
                      else "@kat_llvm_vec_swap_remove")
            fn.emit(f"call void {helper}(ptr {vec_ptr}, "
                    f"i64 {idx}, i64 {size})")
            return out
        if method == "extend":
            other = self.gen_expr(fn, args[0])
            fn.tmp += 1
            slot = f"%vec.extend.{fn.tmp}"
            fn.emit(f"{slot} = alloca %kat.vec")
            fn.emit(f"store %kat.vec {other}, ptr {slot}")
            size = self.elem_size(fn, elem, e)
            fn.emit(f"call void @kat_llvm_vec_extend"
                    f"(ptr {vec_ptr}, ptr {slot}, i64 {size})")
            if self.drop_enabled():
                # Source moved in; its buffer drops (but
                # never the receiver's own buffer).
                odata = self.vec_data(fn, slot)
                rdata = self.vec_data(fn, vec_ptr)
                same = fn.fresh()
                fn.emit(f"{same} = icmp eq ptr {odata}, "
                        f"{rdata}")
                diff = fn.fresh()
                fn.emit(f"{diff} = xor i1 {same}, true")
                self._if(fn, diff, lambda: fn.emit(
                    "call void @kat_llvm_drop_ptr"
                    f"(ptr {odata})"), hint="vecextend.drop")
            return "0"
        if method in ("clone", "take", "drop", "slice"):
            # Slice 36: clone/take/drop/slice collect clones
            # of the kept elements (bounds clamp to 0..len,
            # slice hi <= lo is empty), like C. take/drop/
            # slice were missing from this backend entirely.
            length = self.vec_len(fn, vec_ptr)
            data = self.vec_data(fn, vec_ptr)

            def clamp(v):
                neg = fn.fresh()
                fn.emit(f"{neg} = icmp slt i64 {v}, 0")
                lo = fn.fresh()
                fn.emit(f"{lo} = select i1 {neg}, i64 0, "
                        f"i64 {v}")
                over = fn.fresh()
                fn.emit(f"{over} = icmp sgt i64 {lo}, "
                        f"{length}")
                out = fn.fresh()
                fn.emit(f"{out} = select i1 {over}, "
                        f"i64 {length}, i64 {lo}")
                return out

            if method == "clone":
                start, end = "0", length
            elif method == "slice":
                start = clamp(self.gen_expr(fn, args[0]))
                end = clamp(self.gen_expr(fn, args[1]))
            else:
                k = clamp(self.gen_expr(fn, args[0]))
                start = "0" if method == "take" else k
                end = k if method == "take" else length
            fn.tmp += 1
            slot = f"%vec.{method}.{fn.tmp}"
            fn.emit(f"{slot} = alloca %kat.vec")
            fn.emit(f"store %kat.vec zeroinitializer, "
                    f"ptr {slot}")
            irt = self.field_ir_type(elem, e)

            def collect(ep):
                ev = fn.fresh()
                fn.emit(f"{ev} = load {irt}, ptr {ep}")
                cv = self.emit_clone_value(fn, elem, ev, e)
                self.vec_push_val(fn, slot, elem, cv, e)

            # _drop_loop counts start..end via its index slot;
            # length arg is the exclusive end.
            self._drop_loop(fn, data, end, irt, collect,
                            by_ptr=True, start=start)
            out = fn.fresh()
            fn.emit(f"{out} = load %kat.vec, ptr {slot}")
            return out
        if method == "sort":
            cmp_fn = {"i64": "@kat_llvm_cmp_i64",
                      "f64": "@kat_llvm_cmp_f64",
                      "bool": "@kat_llvm_cmp_bool",
                      "str": "@kat_llvm_cmp_str"}.get(elem)
            if cmp_fn is None and \
                    self.trait_fn_name(elem, "Ord", "cmp"):
                self.qcmp_types.add(elem)
                cmp_fn = f"@kat_llvm_qcmp_{_mangle_type(elem)}"
            if cmp_fn is None:
                raise LlvmUnsupported(
                    f"Vec<{elem}>.sort() is not in the LLVM "
                    f"backend yet (slice 3: i64/f64/bool/str, "
                    f"slice 32: Ord elements)",
                    e.get("line"))
            data = self.vec_data(fn, vec_ptr)
            length = self.vec_len(fn, vec_ptr)
            if elem in ("i64", "f64", "bool"):
                # Perf (2026-12-24): libc qsort pays an
                # indirect comparator call per compare.
                # Emit directly on the elements: presorted
                # scan breaking at the first descent,
                # insertion below 64, bottom-up merge
                # (ping-pong aux, stable) to 1023, 11-bit
                # LSD radix for i64/f64 at >= 1024 -- shell
                # sort measured slower than glibc qsort
                # on large random input. Order matches
                # the qsort
                # comparator exactly: f64 NaN greatest
                # (slice 51 total order), bool false < true
                # widened (i1 signed compare would invert).
                # Ord keeps qsort (user cmp dominates);
                # str gets the scan/reverse hybrid below.
                sirt = self.ir_type(elem, e)

                def slot(irt, init):
                    fn.tmp += 1
                    p = f"%vec.sort.{fn.tmp}"
                    fn.emit(f"{p} = alloca {irt}")
                    fn.emit(f"store {irt} {init}, ptr {p}")
                    return p

                def load(p, irt):
                    out = fn.fresh()
                    fn.emit(f"{out} = load {irt}, ptr {p}")
                    return out

                def load_at(i):
                    p = fn.fresh()
                    fn.emit(f"{p} = getelementptr {sirt}, "
                            f"ptr {data}, i64 {i}")
                    return load(p, sirt)

                def store_at(i, v):
                    p = fn.fresh()
                    fn.emit(f"{p} = getelementptr {sirt}, "
                            f"ptr {data}, i64 {i}")
                    fn.emit(f"store {sirt} {v}, ptr {p}")

                def val_gt(a, b):
                    if elem == "f64":
                        gt = fn.fresh()
                        fn.emit(f"{gt} = fcmp ogt double "
                                f"{a}, {b}")
                        an = fn.fresh()
                        fn.emit(f"{an} = fcmp uno double "
                                f"{a}, {a}")
                        bord = fn.fresh()
                        fn.emit(f"{bord} = fcmp ord double "
                                f"{b}, {b}")
                        gtn = fn.fresh()
                        fn.emit(f"{gtn} = and i1 {an}, "
                                f"{bord}")
                        out = fn.fresh()
                        fn.emit(f"{out} = or i1 {gt}, {gtn}")
                        return out
                    if elem == "bool":
                        ai = fn.fresh()
                        fn.emit(f"{ai} = zext i1 {a} to i64")
                        bi = fn.fresh()
                        fn.emit(f"{bi} = zext i1 {b} to i64")
                        out = fn.fresh()
                        fn.emit(f"{out} = icmp sgt i64 {ai}, "
                                f"{bi}")
                        return out
                    out = fn.fresh()
                    fn.emit(f"{out} = icmp sgt i64 {a}, {b}")
                    return out

                many = fn.fresh()
                fn.emit(f"{many} = icmp sgt i64 {length}, 1")

                def do_sort():
                    # Presorted scan (breaks at first
                    # descent, like sortBy).
                    sorted_slot = slot("i1", "true")
                    si_slot = slot("i64", "1")
                    scond = fn.fresh_label("vecsort.pcond")
                    sbody = fn.fresh_label("vecsort.pbody")
                    send = fn.fresh_label("vecsort.pend")
                    fn.branch(scond)
                    fn.block(scond)
                    si = load(si_slot, "i64")
                    lt = fn.fresh()
                    fn.emit(f"{lt} = icmp slt i64 {si}, "
                            f"{length}")
                    flag = load(sorted_slot, "i1")
                    go = fn.fresh()
                    fn.emit(f"{go} = and i1 {lt}, {flag}")
                    fn.emit(f"br i1 {go}, label %{sbody}, "
                            f"label %{send}")
                    fn.terminated = True
                    fn.block(sbody)
                    si = load(si_slot, "i64")
                    sim1 = fn.fresh()
                    fn.emit(f"{sim1} = sub i64 {si}, 1")
                    gt = val_gt(load_at(sim1), load_at(si))
                    still = fn.fresh()
                    fn.emit(f"{still} = xor i1 {gt}, true")
                    fn.emit(f"store i1 {still}, "
                            f"ptr {sorted_slot}")
                    nxt = fn.fresh()
                    fn.emit(f"{nxt} = add i64 {si}, 1")
                    fn.emit(f"store i64 {nxt}, ptr {si_slot}")
                    fn.branch(scond)
                    fn.block(send)
                    is_sorted = load(sorted_slot, "i1")

                    def emit_shell():
                        half = fn.fresh()
                        fn.emit(f"{half} = sdiv i64 "
                                f"{length}, 2")
                        small = fn.fresh()
                        fn.emit(f"{small} = icmp slt i64 "
                                f"{length}, 64")
                        gap0 = fn.fresh()
                        fn.emit(f"{gap0} = select i1 "
                                f"{small}, i64 1, i64 {half}")
                        gap_slot = slot("i64", gap0)
                        i_slot = slot("i64", "0")
                        j_slot = slot("i64", "0")
                        t_slot = slot(sirt,
                                      "0" if elem != "f64"
                                      else "0.0")
                        gcond = fn.fresh_label(
                            "vecsort.gcond")
                        gbody = fn.fresh_label(
                            "vecsort.gbody")
                        gend = fn.fresh_label("vecsort.gend")
                        fn.branch(gcond)
                        fn.block(gcond)
                        gap = load(gap_slot, "i64")
                        go = fn.fresh()
                        fn.emit(f"{go} = icmp sgt i64 "
                                f"{gap}, 0")
                        fn.emit(f"br i1 {go}, label "
                                f"%{gbody}, label %{gend}")
                        fn.terminated = True
                        fn.block(gbody)
                        gap = load(gap_slot, "i64")
                        fn.emit(f"store i64 {gap}, "
                                f"ptr {i_slot}")
                        cond = fn.fresh_label(
                            "vecsort.scond")
                        body = fn.fresh_label(
                            "vecsort.sbody")
                        end = fn.fresh_label("vecsort.send")
                        fn.branch(cond)
                        fn.block(cond)
                        i_v = load(i_slot, "i64")
                        go = fn.fresh()
                        fn.emit(f"{go} = icmp slt i64 "
                                f"{i_v}, {length}")
                        fn.emit(f"br i1 {go}, label "
                                f"%{body}, label %{end}")
                        fn.terminated = True
                        fn.block(body)
                        i_v = load(i_slot, "i64")
                        fn.emit(f"store {sirt} "
                                f"{load_at(i_v)}, "
                                f"ptr {t_slot}")
                        fn.emit(f"store i64 {i_v}, "
                                f"ptr {j_slot}")
                        wcond = fn.fresh_label(
                            "vecsort.wcond")
                        wbody = fn.fresh_label(
                            "vecsort.wbody")
                        wend = fn.fresh_label(
                            "vecsort.wend")
                        fn.branch(wcond)
                        fn.block(wcond)
                        j_v = load(j_slot, "i64")
                        gap = load(gap_slot, "i64")
                        ge = fn.fresh()
                        fn.emit(f"{ge} = icmp sge i64 "
                                f"{j_v}, {gap}")

                        def check_gt():
                            jm = fn.fresh()
                            fn.emit(f"{jm} = sub i64 "
                                    f"{j_v}, {gap}")
                            return val_gt(
                                load_at(jm),
                                load(t_slot, sirt))

                        gt = self.branch_phi(
                            fn, ge, "i1", check_gt,
                            lambda: "false", "vecsort.gt")
                        fn.emit(f"br i1 {gt}, label "
                                f"%{wbody}, label %{wend}")
                        fn.terminated = True
                        fn.block(wbody)
                        j_v = load(j_slot, "i64")
                        gap = load(gap_slot, "i64")
                        jm = fn.fresh()
                        fn.emit(f"{jm} = sub i64 {j_v}, "
                                f"{gap}")
                        store_at(j_v, load_at(jm))
                        fn.emit(f"store i64 {jm}, "
                                f"ptr {j_slot}")
                        fn.branch(wcond)
                        fn.block(wend)
                        j_v = load(j_slot, "i64")
                        store_at(j_v, load(t_slot, sirt))
                        i_v = load(i_slot, "i64")
                        nxt = fn.fresh()
                        fn.emit(f"{nxt} = add i64 {i_v}, 1")
                        fn.emit(f"store i64 {nxt}, "
                                f"ptr {i_slot}")
                        fn.branch(cond)
                        fn.block(end)
                        gap = load(gap_slot, "i64")
                        half = fn.fresh()
                        fn.emit(f"{half} = sdiv i64 {gap}, "
                                f"2")
                        fn.emit(f"store i64 {half}, "
                                f"ptr {gap_slot}")
                        fn.branch(gcond)
                        fn.block(gend)

                    def emit_merge():
                        # Bottom-up merge for len >= 64:
                        # measured shell sort LOSES to
                        # glibc qsort on large random input
                        # (its mergesort is sequential; the
                        # callback is not the whole cost),
                        # so large sorts merge ping-pong
                        # between data and an aux buffer
                        # with the compare inlined -- same
                        # sequential shape, no callback,
                        # stable. Aux freed after (scalar
                        # elements, nothing to drop).
                        esize = self.elem_size(fn, elem, e)
                        abytes = fn.fresh()
                        fn.emit(f"{abytes} = mul i64 "
                                f"{length}, {esize}")
                        aux = self._malloc_checked(fn, abytes)
                        src_slot = slot("ptr", data)
                        dst_slot = slot("ptr", aux)
                        width_slot = slot("i64", "1")
                        lo_slot = slot("i64", "0")
                        mid_slot = slot("i64", "0")
                        hi_slot = slot("i64", "0")
                        i_slot = slot("i64", "0")
                        j_slot = slot("i64", "0")
                        k_slot = slot("i64", "0")

                        def load_from(base, i):
                            p = fn.fresh()
                            fn.emit(f"{p} = getelementptr "
                                    f"{sirt}, ptr {base}, "
                                    f"i64 {i}")
                            return load(p, sirt)

                        def store_to(base, i, v):
                            p = fn.fresh()
                            fn.emit(f"{p} = getelementptr "
                                    f"{sirt}, ptr {base}, "
                                    f"i64 {i}")
                            fn.emit(f"store {sirt} {v}, "
                                    f"ptr {p}")

                        def clamp_len(v):
                            over = fn.fresh()
                            fn.emit(f"{over} = icmp sgt i64 "
                                    f"{v}, {length}")
                            out = fn.fresh()
                            fn.emit(f"{out} = select i1 "
                                    f"{over}, i64 {length}, "
                                    f"i64 {v}")
                            return out

                        pcond = fn.fresh_label("vecsort.mpc")
                        pbody = fn.fresh_label("vecsort.mpb")
                        pend = fn.fresh_label("vecsort.mpe")
                        fn.branch(pcond)
                        fn.block(pcond)
                        width = load(width_slot, "i64")
                        go = fn.fresh()
                        fn.emit(f"{go} = icmp slt i64 "
                                f"{width}, {length}")
                        fn.emit(f"br i1 {go}, label "
                                f"%{pbody}, label %{pend}")
                        fn.terminated = True
                        fn.block(pbody)
                        fn.emit(f"store i64 0, ptr {lo_slot}")
                        scond2 = fn.fresh_label("vecsort.msc")
                        sbody2 = fn.fresh_label("vecsort.msb")
                        send2 = fn.fresh_label("vecsort.mse")
                        fn.branch(scond2)
                        fn.block(scond2)
                        lo = load(lo_slot, "i64")
                        go = fn.fresh()
                        fn.emit(f"{go} = icmp slt i64 {lo}, "
                                f"{length}")
                        fn.emit(f"br i1 {go}, label "
                                f"%{sbody2}, label %{send2}")
                        fn.terminated = True
                        fn.block(sbody2)
                        lo = load(lo_slot, "i64")
                        width = load(width_slot, "i64")
                        mid0 = fn.fresh()
                        fn.emit(f"{mid0} = add i64 {lo}, "
                                f"{width}")
                        mid = clamp_len(mid0)
                        fn.emit(f"store i64 {mid}, "
                                f"ptr {mid_slot}")
                        two_w = fn.fresh()
                        fn.emit(f"{two_w} = add i64 "
                                f"{width}, {width}")
                        hi0 = fn.fresh()
                        fn.emit(f"{hi0} = add i64 {lo}, "
                                f"{two_w}")
                        hi = clamp_len(hi0)
                        fn.emit(f"store i64 {hi}, "
                                f"ptr {hi_slot}")
                        fn.emit(f"store i64 {lo}, "
                                f"ptr {i_slot}")
                        fn.emit(f"store i64 {mid}, "
                                f"ptr {j_slot}")
                        fn.emit(f"store i64 {lo}, "
                                f"ptr {k_slot}")
                        mcond = fn.fresh_label("vecsort.mmc")
                        mcmp = fn.fresh_label("vecsort.mcmp")
                        mdrain = fn.fresh_label("vecsort.mdr")
                        mleft = fn.fresh_label("vecsort.mle")
                        mright = fn.fresh_label("vecsort.mri")
                        mnext = fn.fresh_label("vecsort.mnx")
                        fn.branch(mcond)
                        fn.block(mcond)
                        i_v = load(i_slot, "i64")
                        mid = load(mid_slot, "i64")
                        has_i = fn.fresh()
                        fn.emit(f"{has_i} = icmp slt i64 "
                                f"{i_v}, {mid}")
                        j_v = load(j_slot, "i64")
                        hi = load(hi_slot, "i64")
                        has_j = fn.fresh()
                        fn.emit(f"{has_j} = icmp slt i64 "
                                f"{j_v}, {hi}")
                        both = fn.fresh()
                        fn.emit(f"{both} = and i1 {has_i}, "
                                f"{has_j}")
                        fn.emit(f"br i1 {both}, label "
                                f"%{mcmp}, label %{mdrain}")
                        fn.terminated = True
                        fn.block(mcmp)
                        src = load(src_slot, "ptr")
                        i_v = load(i_slot, "i64")
                        j_v = load(j_slot, "i64")
                        # Take left unless left > right:
                        # equal keys keep order (stable).
                        gt = val_gt(load_from(src, i_v),
                                    load_from(src, j_v))
                        fn.emit(f"br i1 {gt}, label "
                                f"%{mright}, label %{mleft}")
                        fn.terminated = True
                        fn.block(mleft)
                        src = load(src_slot, "ptr")
                        dst = load(dst_slot, "ptr")
                        i_v = load(i_slot, "i64")
                        k_v = load(k_slot, "i64")
                        store_to(dst, k_v,
                                 load_from(src, i_v))
                        nxt = fn.fresh()
                        fn.emit(f"{nxt} = add i64 {i_v}, 1")
                        fn.emit(f"store i64 {nxt}, "
                                f"ptr {i_slot}")
                        nxt = fn.fresh()
                        fn.emit(f"{nxt} = add i64 {k_v}, 1")
                        fn.emit(f"store i64 {nxt}, "
                                f"ptr {k_slot}")
                        fn.branch(mcond)
                        fn.block(mright)
                        src = load(src_slot, "ptr")
                        dst = load(dst_slot, "ptr")
                        j_v = load(j_slot, "i64")
                        k_v = load(k_slot, "i64")
                        store_to(dst, k_v,
                                 load_from(src, j_v))
                        nxt = fn.fresh()
                        fn.emit(f"{nxt} = add i64 {j_v}, 1")
                        fn.emit(f"store i64 {nxt}, "
                                f"ptr {j_slot}")
                        nxt = fn.fresh()
                        fn.emit(f"{nxt} = add i64 {k_v}, 1")
                        fn.emit(f"store i64 {nxt}, "
                                f"ptr {k_slot}")
                        fn.branch(mcond)
                        fn.block(mdrain)
                        i_v = load(i_slot, "i64")
                        mid = load(mid_slot, "i64")
                        has_i = fn.fresh()
                        fn.emit(f"{has_i} = icmp slt i64 "
                                f"{i_v}, {mid}")
                        j_v = load(j_slot, "i64")
                        hi = load(hi_slot, "i64")
                        has_j = fn.fresh()
                        fn.emit(f"{has_j} = icmp slt i64 "
                                f"{j_v}, {hi}")
                        fn.emit(f"br i1 {has_i}, label "
                                f"%{mleft}, label %{mnext}")
                        fn.terminated = True
                        # mnext doubles as the has_j check:
                        # reached with has_i false; if the
                        # right side remains, take from it.
                        fn.block(mnext)
                        j_v = load(j_slot, "i64")
                        hi = load(hi_slot, "i64")
                        has_j = fn.fresh()
                        fn.emit(f"{has_j} = icmp slt i64 "
                                f"{j_v}, {hi}")
                        segdone = fn.fresh_label(
                            "vecsort.msd")
                        fn.emit(f"br i1 {has_j}, label "
                                f"%{mright}, label "
                                f"%{segdone}")
                        fn.terminated = True
                        fn.block(segdone)
                        lo = load(lo_slot, "i64")
                        width = load(width_slot, "i64")
                        two_w = fn.fresh()
                        fn.emit(f"{two_w} = add i64 "
                                f"{width}, {width}")
                        nxt = fn.fresh()
                        fn.emit(f"{nxt} = add i64 {lo}, "
                                f"{two_w}")
                        fn.emit(f"store i64 {nxt}, "
                                f"ptr {lo_slot}")
                        fn.branch(scond2)
                        fn.block(send2)
                        src = load(src_slot, "ptr")
                        dst = load(dst_slot, "ptr")
                        fn.emit(f"store ptr {dst}, "
                                f"ptr {src_slot}")
                        fn.emit(f"store ptr {src}, "
                                f"ptr {dst_slot}")
                        width = load(width_slot, "i64")
                        nxt = fn.fresh()
                        fn.emit(f"{nxt} = add i64 {width}, "
                                f"{width}")
                        fn.emit(f"store i64 {nxt}, "
                                f"ptr {width_slot}")
                        fn.branch(pcond)
                        fn.block(pend)
                        src = load(src_slot, "ptr")
                        in_aux = fn.fresh()
                        fn.emit(f"{in_aux} = icmp ne ptr "
                                f"{src}, {data}")

                        def copy_back():
                            fn.emit(
                                f"call ptr @memcpy(ptr "
                                f"{data}, ptr {aux}, "
                                f"i64 {abytes})")

                        self._if(fn, in_aux, copy_back,
                                 hint="vecsort.copyback")
                        fn.emit(f"call void @kat_gc_free"
                                f"(ptr {aux})")

                    def emit_radix():
                        # LSD radix for i64/f64 len >= 1024:
                        # 11-bit digits, 6 passes (even, so
                        # the result lands back in data, no
                        # copy-back), stable scatter. C micro
                        # (2026-12-24): 100k random 1.97 ms
                        # vs qsort 19.96, and already faster
                        # at n=1024 (0.020 vs 0.037); 8/13/16
                        # -bit digits all measured worse.
                        # Order-preserving u64 key: i64 flips
                        # the sign bit; f64 canonicalizes
                        # NaN to greatest and -0.0 == +0.0
                        # (slice 51 total order, equal keys
                        # keep input order like the merge),
                        # else sign ? ~bits : bits|sign.
                        # Aux + 2048 i64 counts in one alloc.
                        abytes = fn.fresh()
                        fn.emit(f"{abytes} = mul i64 "
                                f"{length}, 8")
                        total = fn.fresh()
                        fn.emit(f"{total} = add i64 "
                                f"{abytes}, 16384")
                        aux = self._malloc_checked(fn, total)
                        counts = fn.fresh()
                        fn.emit(f"{counts} = getelementptr "
                                f"i8, ptr {aux}, i64 {abytes}")
                        src_slot = slot("ptr", data)
                        dst_slot = slot("ptr", aux)
                        shift_slot = slot("i64", "0")
                        run_slot = slot("i64", "0")

                        def load_from(base, i):
                            q = fn.fresh()
                            fn.emit(f"{q} = getelementptr "
                                    f"{sirt}, ptr {base}, "
                                    f"i64 {i}")
                            return load(q, sirt)

                        def store_to(base, i, v):
                            q = fn.fresh()
                            fn.emit(f"{q} = getelementptr "
                                    f"{sirt}, ptr {base}, "
                                    f"i64 {i}")
                            fn.emit(f"store {sirt} {v}, "
                                    f"ptr {q}")

                        def key_of(v):
                            if elem == "i64":
                                out = fn.fresh()
                                fn.emit(
                                    f"{out} = xor i64 {v}, "
                                    f"-9223372036854775808")
                                return out
                            bits = fn.fresh()
                            fn.emit(f"{bits} = bitcast "
                                    f"double {v} to i64")
                            ab = fn.fresh()
                            fn.emit(f"{ab} = and i64 {bits}, "
                                    f"9223372036854775807")
                            isnan = fn.fresh()
                            fn.emit(
                                f"{isnan} = icmp ugt i64 "
                                f"{ab}, 9218868437227405312")
                            iszero = fn.fresh()
                            fn.emit(f"{iszero} = icmp eq "
                                    f"i64 {ab}, 0")
                            sign = fn.fresh()
                            fn.emit(f"{sign} = icmp slt i64 "
                                    f"{bits}, 0")
                            flipped = fn.fresh()
                            fn.emit(f"{flipped} = xor i64 "
                                    f"{bits}, -1")
                            pos = fn.fresh()
                            fn.emit(
                                f"{pos} = or i64 {bits}, "
                                f"-9223372036854775808")
                            normal = fn.fresh()
                            fn.emit(f"{normal} = select i1 "
                                    f"{sign}, i64 {flipped}, "
                                    f"i64 {pos}")
                            canon = fn.fresh()
                            fn.emit(
                                f"{canon} = select i1 "
                                f"{iszero}, i64 "
                                f"-9223372036854775808, "
                                f"i64 {normal}")
                            out = fn.fresh()
                            fn.emit(f"{out} = select i1 "
                                    f"{isnan}, i64 -1, "
                                    f"i64 {canon}")
                            return out

                        def digit(v, shift):
                            key = key_of(v)
                            sh = fn.fresh()
                            fn.emit(f"{sh} = lshr i64 {key}, "
                                    f"{shift}")
                            out = fn.fresh()
                            fn.emit(f"{out} = and i64 {sh}, "
                                    f"2047")
                            return out

                        def count_ptr(d):
                            q = fn.fresh()
                            fn.emit(f"{q} = getelementptr "
                                    f"i64, ptr {counts}, "
                                    f"i64 {d}")
                            return q

                        def emit_for(name, bound, body):
                            i_slot = slot("i64", "0")
                            cond = fn.fresh_label(name + ".c")
                            bod = fn.fresh_label(name + ".b")
                            end = fn.fresh_label(name + ".e")
                            fn.branch(cond)
                            fn.block(cond)
                            i_v = load(i_slot, "i64")
                            go = fn.fresh()
                            fn.emit(f"{go} = icmp slt i64 "
                                    f"{i_v}, {bound}")
                            fn.emit(f"br i1 {go}, label "
                                    f"%{bod}, label %{end}")
                            fn.terminated = True
                            fn.block(bod)
                            body(load(i_slot, "i64"))
                            i_v = load(i_slot, "i64")
                            nxt = fn.fresh()
                            fn.emit(f"{nxt} = add i64 "
                                    f"{i_v}, 1")
                            fn.emit(f"store i64 {nxt}, "
                                    f"ptr {i_slot}")
                            fn.branch(cond)
                            fn.block(end)

                        pcond = fn.fresh_label("vecsort.rpc")
                        pbody = fn.fresh_label("vecsort.rpb")
                        pend = fn.fresh_label("vecsort.rpe")
                        fn.branch(pcond)
                        fn.block(pcond)
                        shift = load(shift_slot, "i64")
                        go = fn.fresh()
                        fn.emit(f"{go} = icmp slt i64 "
                                f"{shift}, 64")
                        fn.emit(f"br i1 {go}, label "
                                f"%{pbody}, label %{pend}")
                        fn.terminated = True
                        fn.block(pbody)
                        fn.emit(f"call ptr @memset(ptr "
                                f"{counts}, i32 0, i64 16384)")

                        def count_body(i_v):
                            src = load(src_slot, "ptr")
                            shift = load(shift_slot, "i64")
                            d = digit(load_from(src, i_v),
                                      shift)
                            cp = count_ptr(d)
                            c = load(cp, "i64")
                            nxt = fn.fresh()
                            fn.emit(f"{nxt} = add i64 {c}, 1")
                            fn.emit(f"store i64 {nxt}, "
                                    f"ptr {cp}")

                        emit_for("vecsort.rcnt", length,
                                 count_body)
                        fn.emit(f"store i64 0, ptr {run_slot}")

                        def prefix_body(b_v):
                            cp = count_ptr(b_v)
                            c = load(cp, "i64")
                            run = load(run_slot, "i64")
                            fn.emit(f"store i64 {run}, "
                                    f"ptr {cp}")
                            nxt = fn.fresh()
                            fn.emit(f"{nxt} = add i64 "
                                    f"{run}, {c}")
                            fn.emit(f"store i64 {nxt}, "
                                    f"ptr {run_slot}")

                        emit_for("vecsort.rpre", "2048",
                                 prefix_body)

                        def scatter_body(i_v):
                            src = load(src_slot, "ptr")
                            dst = load(dst_slot, "ptr")
                            shift = load(shift_slot, "i64")
                            v = load_from(src, i_v)
                            cp = count_ptr(digit(v, shift))
                            pos = load(cp, "i64")
                            nxt = fn.fresh()
                            fn.emit(f"{nxt} = add i64 "
                                    f"{pos}, 1")
                            fn.emit(f"store i64 {nxt}, "
                                    f"ptr {cp}")
                            store_to(dst, pos, v)

                        emit_for("vecsort.rsca", length,
                                 scatter_body)
                        src = load(src_slot, "ptr")
                        dst = load(dst_slot, "ptr")
                        fn.emit(f"store ptr {dst}, "
                                f"ptr {src_slot}")
                        fn.emit(f"store ptr {src}, "
                                f"ptr {dst_slot}")
                        shift = load(shift_slot, "i64")
                        nxt = fn.fresh()
                        fn.emit(f"{nxt} = add i64 {shift}, "
                                f"11")
                        fn.emit(f"store i64 {nxt}, "
                                f"ptr {shift_slot}")
                        fn.branch(pcond)
                        fn.block(pend)
                        fn.emit(f"call void @kat_gc_free"
                                f"(ptr {aux})")

                    def emit_unsorted():
                        def emit_rest():
                            small = fn.fresh()
                            fn.emit(f"{small} = icmp slt "
                                    f"i64 {length}, 64")
                            self._if(fn, small, emit_shell,
                                     emit_merge,
                                     hint="vecsort.algo")
                        if elem in ("i64", "f64"):
                            big = fn.fresh()
                            fn.emit(f"{big} = icmp sge i64 "
                                    f"{length}, 1024")
                            self._if(fn, big, emit_radix,
                                     emit_rest,
                                     hint="vecsort.radix")
                        else:
                            emit_rest()

                    self._if(fn, is_sorted, lambda: None,
                             emit_unsorted,
                             hint="vecsort.presorted")

                self._if(fn, many, do_sort, hint="vecsort")
                return "0"
            if elem == "str":
                # Perf (2026-12-24): Vec<str>.sort() kept
                # libc qsort on the unmeasured assumption
                # strcmp dominates the callback. C micro
                # (100k "key%08u"): inline bottom-up merge
                # 48.4 ms and top-down merge 38.5 both LOSE
                # to glibc qsort 33.8 on random input, but
                # qsort has no run detection -- already
                # sorted costs it 5.33 ms and descending
                # 6.02, where one adjacent scan (breaking
                # as soon as both orders die, ~2 compares
                # on random data) plus a reverse for the
                # descending case costs 0.35/0.39. So:
                # scan, reverse if non-increasing (equal
                # strs are indistinguishable, stability
                # is unobservable), insertion below 64,
                # glibc qsort otherwise. Ord keeps qsort.
                def sslot(irt, init):
                    fn.tmp += 1
                    p = f"%vec.strsort.{fn.tmp}"
                    fn.emit(f"{p} = alloca {irt}")
                    fn.emit(f"store {irt} {init}, ptr {p}")
                    return p

                def sload(p, irt):
                    out = fn.fresh()
                    fn.emit(f"{out} = load {irt}, ptr {p}")
                    return out

                def sptr(i):
                    p = fn.fresh()
                    fn.emit(f"{p} = getelementptr ptr, "
                            f"ptr {data}, i64 {i}")
                    return p

                def sget(i):
                    return sload(sptr(i), "ptr")

                def sput(i, v):
                    fn.emit(f"store ptr {v}, ptr {sptr(i)}")

                def scmp_gt(a, b):
                    c = fn.fresh()
                    fn.emit(f"{c} = call i32 @strcmp"
                            f"(ptr {a}, ptr {b})")
                    out = fn.fresh()
                    fn.emit(f"{out} = icmp sgt i32 {c}, 0")
                    return out

                def do_strsort():
                    asc_slot = sslot("i1", "true")
                    desc_slot = sslot("i1", "true")
                    i_slot = sslot("i64", "1")
                    cond = fn.fresh_label("strsort.scond")
                    body = fn.fresh_label("strsort.sbody")
                    end = fn.fresh_label("strsort.send")
                    fn.branch(cond)
                    fn.block(cond)
                    i_v = sload(i_slot, "i64")
                    lt = fn.fresh()
                    fn.emit(f"{lt} = icmp slt i64 {i_v}, "
                            f"{length}")
                    either = fn.fresh()
                    fn.emit(f"{either} = or i1 "
                            f"{sload(asc_slot, 'i1')}, "
                            f"{sload(desc_slot, 'i1')}")
                    go = fn.fresh()
                    fn.emit(f"{go} = and i1 {lt}, {either}")
                    fn.emit(f"br i1 {go}, label %{body}, "
                            f"label %{end}")
                    fn.terminated = True
                    fn.block(body)
                    i_v = sload(i_slot, "i64")
                    im1 = fn.fresh()
                    fn.emit(f"{im1} = sub i64 {i_v}, 1")
                    c = fn.fresh()
                    fn.emit(f"{c} = call i32 @strcmp"
                            f"(ptr {sget(im1)}, "
                            f"ptr {sget(i_v)})")
                    le = fn.fresh()
                    fn.emit(f"{le} = icmp sle i32 {c}, 0")
                    asc = fn.fresh()
                    fn.emit(f"{asc} = and i1 "
                            f"{sload(asc_slot, 'i1')}, {le}")
                    fn.emit(f"store i1 {asc}, "
                            f"ptr {asc_slot}")
                    ge = fn.fresh()
                    fn.emit(f"{ge} = icmp sge i32 {c}, 0")
                    desc = fn.fresh()
                    fn.emit(f"{desc} = and i1 "
                            f"{sload(desc_slot, 'i1')}, {ge}")
                    fn.emit(f"store i1 {desc}, "
                            f"ptr {desc_slot}")
                    nxt = fn.fresh()
                    fn.emit(f"{nxt} = add i64 {i_v}, 1")
                    fn.emit(f"store i64 {nxt}, ptr {i_slot}")
                    fn.branch(cond)
                    fn.block(end)

                    def do_reverse():
                        lo_slot = sslot("i64", "0")
                        lenm1 = fn.fresh()
                        fn.emit(f"{lenm1} = sub i64 "
                                f"{length}, 1")
                        hi_slot = sslot("i64", lenm1)
                        rcond = fn.fresh_label(
                            "strsort.rcond")
                        rbody = fn.fresh_label(
                            "strsort.rbody")
                        rend = fn.fresh_label("strsort.rend")
                        fn.branch(rcond)
                        fn.block(rcond)
                        go = fn.fresh()
                        fn.emit(f"{go} = icmp slt i64 "
                                f"{sload(lo_slot, 'i64')}, "
                                f"{sload(hi_slot, 'i64')}")
                        fn.emit(f"br i1 {go}, label %{rbody},"
                                f" label %{rend}")
                        fn.terminated = True
                        fn.block(rbody)
                        lo = sload(lo_slot, "i64")
                        hi = sload(hi_slot, "i64")
                        a = sget(lo)
                        sput(lo, sget(hi))
                        sput(hi, a)
                        nxt = fn.fresh()
                        fn.emit(f"{nxt} = add i64 {lo}, 1")
                        fn.emit(f"store i64 {nxt}, "
                                f"ptr {lo_slot}")
                        prv = fn.fresh()
                        fn.emit(f"{prv} = sub i64 {hi}, 1")
                        fn.emit(f"store i64 {prv}, "
                                f"ptr {hi_slot}")
                        fn.branch(rcond)
                        fn.block(rend)

                    def do_insertion():
                        i2_slot = sslot("i64", "1")
                        j_slot = sslot("i64", "0")
                        t_slot = sslot("ptr", "null")
                        icond = fn.fresh_label(
                            "strsort.icond")
                        ibody = fn.fresh_label(
                            "strsort.ibody")
                        iend = fn.fresh_label("strsort.iend")
                        fn.branch(icond)
                        fn.block(icond)
                        go = fn.fresh()
                        fn.emit(f"{go} = icmp slt i64 "
                                f"{sload(i2_slot, 'i64')}, "
                                f"{length}")
                        fn.emit(f"br i1 {go}, label %{ibody},"
                                f" label %{iend}")
                        fn.terminated = True
                        fn.block(ibody)
                        i_v = sload(i2_slot, "i64")
                        fn.emit(f"store ptr {sget(i_v)}, "
                                f"ptr {t_slot}")
                        jm1 = fn.fresh()
                        fn.emit(f"{jm1} = sub i64 {i_v}, 1")
                        fn.emit(f"store i64 {jm1}, "
                                f"ptr {j_slot}")
                        wcond = fn.fresh_label(
                            "strsort.wcond")
                        wcmp = fn.fresh_label("strsort.wcmp")
                        wbody = fn.fresh_label(
                            "strsort.wbody")
                        wend = fn.fresh_label("strsort.wend")
                        fn.branch(wcond)
                        fn.block(wcond)
                        go = fn.fresh()
                        fn.emit(f"{go} = icmp sge i64 "
                                f"{sload(j_slot, 'i64')}, 0")
                        fn.emit(f"br i1 {go}, label %{wcmp},"
                                f" label %{wend}")
                        fn.terminated = True
                        fn.block(wcmp)
                        gt = scmp_gt(
                            sget(sload(j_slot, "i64")),
                            sload(t_slot, "ptr"))
                        fn.emit(f"br i1 {gt}, label %{wbody},"
                                f" label %{wend}")
                        fn.terminated = True
                        fn.block(wbody)
                        j_v = sload(j_slot, "i64")
                        jp1 = fn.fresh()
                        fn.emit(f"{jp1} = add i64 {j_v}, 1")
                        sput(jp1, sget(j_v))
                        prv = fn.fresh()
                        fn.emit(f"{prv} = sub i64 {j_v}, 1")
                        fn.emit(f"store i64 {prv}, "
                                f"ptr {j_slot}")
                        fn.branch(wcond)
                        fn.block(wend)
                        jp1 = fn.fresh()
                        fn.emit(f"{jp1} = add i64 "
                                f"{sload(j_slot, 'i64')}, 1")
                        sput(jp1, sload(t_slot, "ptr"))
                        nxt = fn.fresh()
                        fn.emit(f"{nxt} = add i64 "
                                f"{sload(i2_slot, 'i64')}, 1")
                        fn.emit(f"store i64 {nxt}, "
                                f"ptr {i2_slot}")
                        fn.branch(icond)
                        fn.block(iend)

                    def do_qsort():
                        fn.emit(f"call void @qsort"
                                f"(ptr {data}, i64 {length},"
                                f" i64 8, ptr {cmp_fn})")

                    def do_rest():
                        small = fn.fresh()
                        fn.emit(f"{small} = icmp slt i64 "
                                f"{length}, 64")
                        self._if(fn, small, do_insertion,
                                 do_qsort,
                                 hint="strsort.algo")

                    def do_not_asc():
                        self._if(fn, sload(desc_slot, "i1"),
                                 do_reverse, do_rest,
                                 hint="strsort.desc")

                    self._if(fn, sload(asc_slot, "i1"),
                             lambda: None, do_not_asc,
                             hint="strsort.asc")

                many = fn.fresh()
                fn.emit(f"{many} = icmp sgt i64 {length}, 1")
                self._if(fn, many, do_strsort,
                         hint="strsort")
                return "0"
            size = self.elem_size(fn, elem, e)
            fn.emit(f"call void @qsort(ptr {data}, "
                    f"i64 {length}, i64 {size}, ptr {cmp_fn})")
            return "0"
        if method in ("reverse", "shrinkToFit"):
            size = self.elem_size(fn, elem, e)
            helper = ("@kat_llvm_vec_reverse"
                      if method == "reverse"
                      else "@kat_llvm_vec_shrink")
            fn.emit(f"call void {helper}(ptr {vec_ptr}, "
                    f"i64 {size})")
            return "0"
        if method in ("truncate", "reserve"):
            n = self.gen_expr(fn, args[0])
            if method == "truncate":
                if self.drop_enabled() and \
                        self.needs_drop(elem):
                    length = self.vec_len(fn, vec_ptr)
                    neg = fn.fresh()
                    fn.emit(f"{neg} = icmp slt i64 {n}, 0")
                    clamped = fn.fresh()
                    fn.emit(f"{clamped} = select i1 {neg}, "
                            f"i64 0, i64 {n}")
                    over = fn.fresh()
                    fn.emit(f"{over} = icmp sgt i64 "
                            f"{clamped}, {length}")
                    start = fn.fresh()
                    fn.emit(f"{start} = select i1 {over}, "
                            f"i64 {length}, i64 {clamped}")
                    self.drop_vec_tail(fn, vec_ptr, elem,
                                       start)
                size = self.elem_size(fn, elem, e)
                fn.emit(f"call void @kat_llvm_vec_truncate"
                        f"(ptr {vec_ptr}, i64 {n}, "
                        f"i64 {size})")
            else:
                size = self.elem_size(fn, elem, e)
                fn.emit(f"call void @kat_llvm_vec_reserve"
                        f"(ptr {vec_ptr}, i64 {n}, i64 {size})")
            return "0"
        if method == "swap":
            i = self.gen_expr(fn, args[0])
            j = self.gen_expr(fn, args[1])
            size = self.elem_size(fn, elem, e)
            fn.emit(f"call void @kat_llvm_vec_swap"
                    f"(ptr {vec_ptr}, i64 {i}, i64 {j}, "
                    f"i64 {size}, {self.loc_args(e)})")
            return "0"
        if method in ("contains", "indexOf", "lastIndexOf",
                      "countOf"):
            return self.vec_scan(fn, e, vec_ptr, elem, method)
        if method in ("isSorted", "binarySearch", "dedup",
                      "startsWith", "endsWith"):
            return self.vec_order_method(
                fn, e, vec_ptr, elem, method)
        if method == "join":
            if elem != "str":
                raise LlvmUnsupported(
                    f"Vec<{elem}>.join() is not in the LLVM "
                    f"backend yet (slice 3: Vec<str>)",
                    e.get("line"))
            sep = self.gen_expr(fn, args[0])
            out = fn.fresh()
            fn.emit(f"{out} = call ptr @kat_llvm_vec_join"
                    f"(ptr {vec_ptr}, ptr {sep})")
            return out
        if method in self._STAT_OPS:
            return self.gen_vec_stat(fn, e, vec_ptr, elem,
                                     method, by=False)
        if method in ("sum", "product"):
            return self.vec_sum_product(fn, e, vec_ptr, elem,
                                        method)
        if method in ("min", "max"):
            return self.vec_min_max(fn, e, vec_ptr, elem,
                                    method)
        if method in ("rotateLeft", "rotateRight",
                      "shuffle"):
            # Slice 47: the last Vec methods missing here.
            # Rotate/shuffle trade slots by memcpy (any
            # element type, nothing drops), like C.
            size = self.elem_size(fn, elem, e)
            if method == "shuffle":
                fn.emit(f"call void @kat_llvm_vec_shuffle"
                        f"(ptr {vec_ptr}, i64 {size})")
            else:
                n = self.gen_expr(fn, args[0])
                right = "1" if method == "rotateRight" \
                    else "0"
                fn.emit(f"call void @kat_llvm_vec_rotate"
                        f"(ptr {vec_ptr}, i64 {n}, "
                        f"i64 {size}, i64 {right})")
            return "0"
        if method in ("resize", "fill"):
            # Slice 47. Checker proved copy/str elements.
            # The value is borrowed (stays usable; a fresh
            # one drops at statement end like C's spill),
            # and every slot gets C's ecopy: str deep copy,
            # refcounted copy retained, else bitwise.
            if method == "resize":
                n = self.gen_expr(fn, args[0])
                val_node = args[1]
            else:
                n = None
                val_node = args[0]
            val = self.gen_expr(fn, val_node)
            val = self.coerce(fn, val,
                              self.expr_type(fn, val_node),
                              elem, e)
            if self.is_fresh_owned(fn, val_node):
                self.track_temp(fn, elem, val)
            irt = self.field_ir_type(elem, e)

            def ecopy(v):
                if elem == "str":
                    return self._deep_copy_str(fn, v)
                self.emit_retain_value(fn, elem, v)
                return v

            if method == "fill":
                # Copy first: the value may alias an element
                # the loop drops (C does the same), and the
                # copy drops after, even when empty.
                owned = ecopy(val)
                length = self.vec_len(fn, vec_ptr)
                data = self.vec_data(fn, vec_ptr)

                def fill_slot(ep):
                    if self.drop_enabled() and \
                            self.needs_drop(elem):
                        old = fn.fresh()
                        fn.emit(f"{old} = load {irt}, "
                                f"ptr {ep}")
                        self.emit_drop_value(fn, elem, old)
                    cv = ecopy(owned)
                    fn.emit(f"store {irt} {cv}, ptr {ep}")

                self._drop_loop(fn, data, length, irt,
                                fill_slot, by_ptr=True)
                self.emit_drop_value(fn, elem, owned)
                return "0"
            length = self.vec_len(fn, vec_ptr)
            neg = fn.fresh()
            fn.emit(f"{neg} = icmp slt i64 {n}, 0")
            target = fn.fresh()
            fn.emit(f"{target} = select i1 {neg}, i64 0, "
                    f"i64 {n}")
            shrink = fn.fresh()
            fn.emit(f"{shrink} = icmp slt i64 {target}, "
                    f"{length}")

            def do_shrink():
                self.drop_vec_tail(fn, vec_ptr, elem,
                                   target)
                size = self.elem_size(fn, elem, e)
                fn.emit(f"call void @kat_llvm_vec_truncate"
                        f"(ptr {vec_ptr}, i64 {target}, "
                        f"i64 {size})")

            def do_grow():
                size = self.elem_size(fn, elem, e)
                fn.emit(f"call void @kat_llvm_vec_ensure"
                        f"(ptr {vec_ptr}, i64 {target}, "
                        f"i64 {size})")
                data = self.vec_data(fn, vec_ptr)

                def grow_slot(ep):
                    cv = ecopy(val)
                    fn.emit(f"store {irt} {cv}, ptr {ep}")

                self._drop_loop(fn, data, target, irt,
                                grow_slot, by_ptr=True,
                                start=length)
                lp = self.vec_field(fn, vec_ptr, 1)
                fn.emit(f"store i64 {target}, ptr {lp}")

            self._if(fn, shrink, do_shrink, do_grow,
                     hint="vecresize")
            return "0"
        raise LlvmUnsupported(
            f"Vec.{method}() is not in the LLVM backend yet "
            f"(slices 3+9+47: push/pop/get/set/len/isEmpty/"
            f"clear/first/last/insert/remove/swapRemove/extend/"
            f"clone/sort/reverse/swap/contains/indexOf/sum/"
            f"product/join/capacity/reserve/shrinkToFit/"
            f"truncate/min/max/rotateLeft/rotateRight/shuffle/"
            f"resize/fill + closure map/filter/fold/any/all/"
            f"count/find/position/retain/takeWhile/dropWhile/"
            f"forEach/sortBy/minBy/maxBy/sumBy/productBy)",
            e.get("line"))

    def vec_scan(self, fn, e, vec_ptr, elem, method):
        want = self.gen_expr(fn, e["args"][0])
        want = self.coerce(fn, want,
                           self.expr_type(fn, e["args"][0]),
                           elem, e)
        if self.is_fresh_owned(fn, e["args"][0]):
            # Borrowed probe: fresh value drops after statement.
            self.track_temp(fn, elem, want)
        length = self.vec_len(fn, vec_ptr)
        fn.tmp += 1
        idx_slot = f"%vec.scan.idx.{fn.tmp}"
        fn.emit(f"{idx_slot} = alloca i64")
        fn.emit(f"store i64 0, ptr {idx_slot}")
        res_slot = f"%vec.scan.res.{fn.tmp}"
        init = "false" if method == "contains" else \
            "0" if method == "countOf" else "-1"
        res_irt = "i1" if method == "contains" else "i64"
        fn.emit(f"{res_slot} = alloca {res_irt}")
        fn.emit(f"store {res_irt} {init}, ptr {res_slot}")
        cond_l = fn.fresh_label("vecscan.cond")
        body_l = fn.fresh_label("vecscan.body")
        inc_l = fn.fresh_label("vecscan.inc")
        end_l = fn.fresh_label("vecscan.end")
        fn.branch(cond_l)
        fn.block(cond_l)
        cur = fn.fresh()
        fn.emit(f"{cur} = load i64, ptr {idx_slot}")
        in_range = fn.fresh()
        fn.emit(f"{in_range} = icmp slt i64 {cur}, {length}")
        go = in_range
        if method in ("contains", "indexOf"):
            # Short-circuit at the first hit, like C indexOf.
            res = fn.fresh()
            fn.emit(f"{res} = load {res_irt}, ptr {res_slot}")
            not_found = fn.fresh()
            if method == "contains":
                fn.emit(f"{not_found} = xor i1 {res}, true")
            else:
                fn.emit(f"{not_found} = icmp eq i64 {res}, -1")
            go = fn.fresh()
            fn.emit(f"{go} = and i1 {in_range}, {not_found}")
        fn.emit(f"br i1 {go}, label %{body_l}, label %{end_l}")
        fn.terminated = True
        fn.block(body_l)
        data = self.vec_data(fn, vec_ptr)
        ep = fn.fresh()
        fn.emit(f"{ep} = getelementptr "
                f"{self.ir_type(elem, e)}, ptr {data}, "
                f"i64 {cur}")
        ev = fn.fresh()
        fn.emit(f"{ev} = load {self.ir_type(elem, e)}, "
                f"ptr {ep}")
        eq = self.value_eq(fn, elem, ev, want, e)
        hit_l = fn.fresh_label("vecscan.hit")
        fn.emit(f"br i1 {eq}, label %{hit_l}, label %{inc_l}")
        fn.terminated = True
        fn.block(hit_l)
        if method == "contains":
            fn.emit(f"store i1 true, ptr {res_slot}")
        elif method == "countOf":
            res = fn.fresh()
            fn.emit(f"{res} = load i64, ptr {res_slot}")
            nxt = fn.fresh()
            fn.emit(f"{nxt} = add i64 {res}, 1")
            fn.emit(f"store i64 {nxt}, ptr {res_slot}")
        else:
            fn.emit(f"store i64 {cur}, ptr {res_slot}")
        fn.branch(inc_l)
        fn.block(inc_l)
        nxt = fn.fresh()
        fn.emit(f"{nxt} = add i64 {cur}, 1")
        fn.emit(f"store i64 {nxt}, ptr {idx_slot}")
        fn.branch(cond_l)
        fn.block(end_l)
        out = fn.fresh()
        fn.emit(f"{out} = load {res_irt}, ptr {res_slot}")
        return out

    def vec_order_method(self, fn, e, vec_ptr, elem, method,
                         data=None, length=None):
        """Slice 32: isSorted/binarySearch (Ord or scalar cmp),
        dedup/startsWith/endsWith (Eq or structural eq) -- the
        C collection helpers, in IR. Slice 115: [T; N] passes
        its base + compile-time count for isSorted/
        binarySearch (vec_ptr unused then)."""
        irt = self.ir_type(elem, e)
        if data is None:
            data = self.vec_data(fn, vec_ptr)
            length = self.vec_len(fn, vec_ptr)
        if method == "dedup":
            # w = write index; drop consecutive duplicates.
            fn.tmp += 1
            w_slot = f"%vec.dedup.w.{fn.tmp}"
            i_slot = f"%vec.dedup.i.{fn.tmp}"
            fn.emit(f"{w_slot} = alloca i64")
            fn.emit(f"{i_slot} = alloca i64")
            two = fn.fresh()
            fn.emit(f"{two} = icmp slt i64 {length}, 2")
            def do_dedup():
                fn.emit(f"store i64 1, ptr {w_slot}")
                fn.emit(f"store i64 1, ptr {i_slot}")
                cond_l = fn.fresh_label("vecdedup.cond")
                body_l = fn.fresh_label("vecdedup.body")
                keep_l = fn.fresh_label("vecdedup.keep")
                inc_l = fn.fresh_label("vecdedup.inc")
                end_l = fn.fresh_label("vecdedup.end")
                fn.branch(cond_l)
                fn.block(cond_l)
                i = fn.fresh()
                fn.emit(f"{i} = load i64, ptr {i_slot}")
                inr = fn.fresh()
                fn.emit(f"{inr} = icmp slt i64 {i}, {length}")
                fn.emit(f"br i1 {inr}, label %{body_l}, "
                        f"label %{end_l}")
                fn.terminated = True
                fn.block(body_l)
                w = fn.fresh()
                fn.emit(f"{w} = load i64, ptr {w_slot}")
                wm1 = fn.fresh()
                fn.emit(f"{wm1} = sub i64 {w}, 1")
                pp = fn.fresh()
                fn.emit(f"{pp} = getelementptr {irt}, ptr {data}, "
                        f"i64 {wm1}")
                prev = fn.fresh()
                fn.emit(f"{prev} = load {irt}, ptr {pp}")
                cp = fn.fresh()
                fn.emit(f"{cp} = getelementptr {irt}, ptr {data}, "
                        f"i64 {i}")
                cur = fn.fresh()
                fn.emit(f"{cur} = load {irt}, ptr {cp}")
                eq = self.value_eq(fn, elem, prev, cur, e)
                fn.emit(f"br i1 {eq}, label %{inc_l}, "
                        f"label %{keep_l}")
                fn.terminated = True
                fn.block(inc_l)
                # duplicate: drop it in #strict (C dedup does)
                if self.drop_enabled() and self.needs_drop(elem):
                    self.emit_drop_value(fn, elem, cur)
                nxt = fn.fresh()
                fn.emit(f"{nxt} = add i64 {i}, 1")
                fn.emit(f"store i64 {nxt}, ptr {i_slot}")
                fn.branch(cond_l)
                fn.block(keep_l)
                same = fn.fresh()
                fn.emit(f"{same} = icmp eq i64 {w}, {i}")
                def move_it():
                    wp = fn.fresh()
                    fn.emit(f"{wp} = getelementptr {irt}, "
                            f"ptr {data}, i64 {w}")
                    fn.emit(f"store {irt} {cur}, ptr {wp}")
                diff = fn.fresh()
                fn.emit(f"{diff} = xor i1 {same}, true")
                self._if(fn, diff, move_it, hint="vecdedup.move")
                w1 = fn.fresh()
                fn.emit(f"{w1} = add i64 {w}, 1")
                fn.emit(f"store i64 {w1}, ptr {w_slot}")
                nxt2 = fn.fresh()
                fn.emit(f"{nxt2} = add i64 {i}, 1")
                fn.emit(f"store i64 {nxt2}, ptr {i_slot}")
                fn.branch(cond_l)
                fn.block(end_l)
                wend = fn.fresh()
                fn.emit(f"{wend} = load i64, ptr {w_slot}")
                # Slice 90: truncate zeroes the duplicate
                # tail slots (stale copies retained them).
                size = self.elem_size(fn, elem, e)
                fn.emit(f"call void @kat_llvm_vec_truncate"
                        f"(ptr {vec_ptr}, i64 {wend}, "
                        f"i64 {size})")
            ntwo = fn.fresh()
            fn.emit(f"{ntwo} = xor i1 {two}, true")
            self._if(fn, ntwo, do_dedup, hint="vecdedup")
            return "0"
        if method in ("startsWith", "endsWith"):
            other_ptr, _ = self.gen_place(
                fn, e["args"][0], track_fresh=True)
            odata = self.vec_data(fn, other_ptr)
            olen = self.vec_len(fn, other_ptr)
            fn.tmp += 1
            res_slot = f"%vec.prefix.res.{fn.tmp}"
            fn.emit(f"{res_slot} = alloca i1")
            fits = fn.fresh()
            fn.emit(f"{fits} = icmp sle i64 {olen}, {length}")
            fn.emit(f"store i1 {fits}, ptr {res_slot}")
            base = "0"
            if method == "endsWith":
                base = fn.fresh()
                fn.emit(f"{base} = sub i64 {length}, {olen}")
            def scan():
                idx_slot = f"%vec.prefix.i.{fn.tmp}"
                fn.emit(f"{idx_slot} = alloca i64")
                fn.emit(f"store i64 0, ptr {idx_slot}")
                cond_l = fn.fresh_label("vecprefix.cond")
                body_l = fn.fresh_label("vecprefix.body")
                end_l = fn.fresh_label("vecprefix.end")
                fn.branch(cond_l)
                fn.block(cond_l)
                i = fn.fresh()
                fn.emit(f"{i} = load i64, ptr {idx_slot}")
                inr = fn.fresh()
                fn.emit(f"{inr} = icmp slt i64 {i}, {olen}")
                res = fn.fresh()
                fn.emit(f"{res} = load i1, ptr {res_slot}")
                go = fn.fresh()
                fn.emit(f"{go} = and i1 {inr}, {res}")
                fn.emit(f"br i1 {go}, label %{body_l}, "
                        f"label %{end_l}")
                fn.terminated = True
                fn.block(body_l)
                vi = fn.fresh()
                fn.emit(f"{vi} = add i64 {base}, {i}")
                vp = fn.fresh()
                fn.emit(f"{vp} = getelementptr {irt}, ptr {data}, "
                        f"i64 {vi}")
                vv = fn.fresh()
                fn.emit(f"{vv} = load {irt}, ptr {vp}")
                op = fn.fresh()
                fn.emit(f"{op} = getelementptr {irt}, ptr {odata}, "
                        f"i64 {i}")
                ov = fn.fresh()
                fn.emit(f"{ov} = load {irt}, ptr {op}")
                eq = self.value_eq(fn, elem, vv, ov, e)
                fn.emit(f"store i1 {eq}, ptr {res_slot}")
                nxt = fn.fresh()
                fn.emit(f"{nxt} = add i64 {i}, 1")
                fn.emit(f"store i64 {nxt}, ptr {idx_slot}")
                fn.branch(cond_l)
                fn.block(end_l)
            self._if(fn, fits, scan, hint="vecprefix")
            out = fn.fresh()
            fn.emit(f"{out} = load i1, ptr {res_slot}")
            return out
        if method == "isSorted":
            fn.tmp += 1
            res_slot = f"%vec.sorted.res.{fn.tmp}"
            idx_slot = f"%vec.sorted.i.{fn.tmp}"
            fn.emit(f"{res_slot} = alloca i1")
            fn.emit(f"store i1 true, ptr {res_slot}")
            fn.emit(f"{idx_slot} = alloca i64")
            fn.emit(f"store i64 1, ptr {idx_slot}")
            cond_l = fn.fresh_label("vecsorted.cond")
            body_l = fn.fresh_label("vecsorted.body")
            end_l = fn.fresh_label("vecsorted.end")
            fn.branch(cond_l)
            fn.block(cond_l)
            i = fn.fresh()
            fn.emit(f"{i} = load i64, ptr {idx_slot}")
            inr = fn.fresh()
            fn.emit(f"{inr} = icmp slt i64 {i}, {length}")
            res = fn.fresh()
            fn.emit(f"{res} = load i1, ptr {res_slot}")
            go = fn.fresh()
            fn.emit(f"{go} = and i1 {inr}, {res}")
            fn.emit(f"br i1 {go}, label %{body_l}, label %{end_l}")
            fn.terminated = True
            fn.block(body_l)
            im1 = fn.fresh()
            fn.emit(f"{im1} = sub i64 {i}, 1")
            pp = fn.fresh()
            fn.emit(f"{pp} = getelementptr {irt}, ptr {data}, "
                    f"i64 {im1}")
            prev = fn.fresh()
            fn.emit(f"{prev} = load {irt}, ptr {pp}")
            cp = fn.fresh()
            fn.emit(f"{cp} = getelementptr {irt}, ptr {data}, "
                    f"i64 {i}")
            cur = fn.fresh()
            fn.emit(f"{cur} = load {irt}, ptr {cp}")
            c = self.value_cmp(fn, elem, prev, cur, e)
            ok = fn.fresh()
            fn.emit(f"{ok} = icmp sle i64 {c}, 0")
            fn.emit(f"store i1 {ok}, ptr {res_slot}")
            nxt = fn.fresh()
            fn.emit(f"{nxt} = add i64 {i}, 1")
            fn.emit(f"store i64 {nxt}, ptr {idx_slot}")
            fn.branch(cond_l)
            fn.block(end_l)
            out = fn.fresh()
            fn.emit(f"{out} = load i1, ptr {res_slot}")
            return out
        # binarySearch: leftmost match like C, Option<i64>
        want = self.gen_expr(fn, e["args"][0])
        want = self.coerce(fn, want,
                           self.expr_type(fn, e["args"][0]),
                           elem, e)
        if self.is_fresh_owned(fn, e["args"][0]):
            self.track_temp(fn, elem, want)
        fn.tmp += 1
        lo_slot = f"%vec.bsearch.lo.{fn.tmp}"
        hi_slot = f"%vec.bsearch.hi.{fn.tmp}"
        fn.emit(f"{lo_slot} = alloca i64")
        fn.emit(f"{hi_slot} = alloca i64")
        fn.emit(f"store i64 0, ptr {lo_slot}")
        fn.emit(f"store i64 {length}, ptr {hi_slot}")
        cond_l = fn.fresh_label("vecbsearch.cond")
        body_l = fn.fresh_label("vecbsearch.body")
        end_l = fn.fresh_label("vecbsearch.end")
        fn.branch(cond_l)
        fn.block(cond_l)
        lo = fn.fresh()
        fn.emit(f"{lo} = load i64, ptr {lo_slot}")
        hi = fn.fresh()
        fn.emit(f"{hi} = load i64, ptr {hi_slot}")
        go = fn.fresh()
        fn.emit(f"{go} = icmp slt i64 {lo}, {hi}")
        fn.emit(f"br i1 {go}, label %{body_l}, label %{end_l}")
        fn.terminated = True
        fn.block(body_l)
        span = fn.fresh()
        fn.emit(f"{span} = sub i64 {hi}, {lo}")
        half = fn.fresh()
        fn.emit(f"{half} = sdiv i64 {span}, 2")
        mid = fn.fresh()
        fn.emit(f"{mid} = add i64 {lo}, {half}")
        mp = fn.fresh()
        fn.emit(f"{mp} = getelementptr {irt}, ptr {data}, "
                f"i64 {mid}")
        mv = fn.fresh()
        fn.emit(f"{mv} = load {irt}, ptr {mp}")
        c = self.value_cmp(fn, elem, mv, want, e)
        less = fn.fresh()
        fn.emit(f"{less} = icmp slt i64 {c}, 0")
        mid1 = fn.fresh()
        fn.emit(f"{mid1} = add i64 {mid}, 1")
        new_lo = fn.fresh()
        fn.emit(f"{new_lo} = select i1 {less}, i64 {mid1}, "
                f"i64 {lo}")
        new_hi = fn.fresh()
        fn.emit(f"{new_hi} = select i1 {less}, i64 {hi}, "
                f"i64 {mid}")
        fn.emit(f"store i64 {new_lo}, ptr {lo_slot}")
        fn.emit(f"store i64 {new_hi}, ptr {hi_slot}")
        fn.branch(cond_l)
        fn.block(end_l)
        lo = fn.fresh()
        fn.emit(f"{lo} = load i64, ptr {lo_slot}")
        inr = fn.fresh()
        fn.emit(f"{inr} = icmp slt i64 {lo}, {length}")
        def hit():
            ep = fn.fresh()
            fn.emit(f"{ep} = getelementptr {irt}, ptr {data}, "
                    f"i64 {lo}")
            ev = fn.fresh()
            fn.emit(f"{ev} = load {irt}, ptr {ep}")
            return self.value_eq(fn, elem, ev, want, e)
        found = self.branch_phi(fn, inr, "i1", hit,
                                lambda: "false", "vecbsearch.hit")
        result_t = e.get("type") or "Option<i64>"
        return self.branch_phi(
            fn, found, self.ir_type(result_t, e),
            lambda: self.make_tagged(
                fn, result_t, "true", [(1, "i64", lo)], e),
            lambda: self.make_tagged(fn, result_t, "false", [], e),
            "vecbsearch.out")

    def vec_sum_product(self, fn, e, vec_ptr, elem, method):
        return self.sum_product_scan(
            fn, e, self.vec_data(fn, vec_ptr),
            self.vec_len(fn, vec_ptr), elem, method)

    def sum_product_scan(self, fn, e, data, length, elem,
                         method):
        # Vec (slice 3) and [T; N] (slice 113) share the fold:
        # i64 wraps via binop, f64 plain; data/length are SSA
        # values (array passes base + compile-time count).
        if elem not in ("i64", "f64"):
            raise LlvmUnsupported(
                f"{method}() on {elem} is not in the LLVM "
                f"backend yet (slice 3: i64/f64)", e.get("line"))
        irt = self.ir_type(elem, e)
        fn.tmp += 1
        idx_slot = f"%vec.fold.idx.{fn.tmp}"
        fn.emit(f"{idx_slot} = alloca i64")
        fn.emit(f"store i64 0, ptr {idx_slot}")
        acc_slot = f"%vec.fold.acc.{fn.tmp}"
        fn.emit(f"{acc_slot} = alloca {irt}")
        init = {"sum": "0", "product": "1"}[method]
        if elem == "f64":
            init += ".0"
        fn.emit(f"store {irt} {init}, ptr {acc_slot}")
        cond_l = fn.fresh_label("vecfold.cond")
        body_l = fn.fresh_label("vecfold.body")
        end_l = fn.fresh_label("vecfold.end")
        fn.branch(cond_l)
        fn.block(cond_l)
        cur = fn.fresh()
        fn.emit(f"{cur} = load i64, ptr {idx_slot}")
        in_range = fn.fresh()
        fn.emit(f"{in_range} = icmp slt i64 {cur}, {length}")
        fn.emit(f"br i1 {in_range}, label %{body_l}, "
                f"label %{end_l}")
        fn.terminated = True
        fn.block(body_l)
        ep = fn.fresh()
        fn.emit(f"{ep} = getelementptr {irt}, ptr {data}, "
                f"i64 {cur}")
        ev = fn.fresh()
        fn.emit(f"{ev} = load {irt}, ptr {ep}")
        acc = fn.fresh()
        fn.emit(f"{acc} = load {irt}, ptr {acc_slot}")
        nxt_acc = self.binop(
            fn, "+" if method == "sum" else "*",
            acc, ev, elem, elem, e)
        fn.emit(f"store {irt} {nxt_acc}, ptr {acc_slot}")
        nxt = fn.fresh()
        fn.emit(f"{nxt} = add i64 {cur}, 1")
        fn.emit(f"store i64 {nxt}, ptr {idx_slot}")
        fn.branch(cond_l)
        fn.block(end_l)
        out = fn.fresh()
        fn.emit(f"{out} = load {irt}, ptr {acc_slot}")
        return out

    def vec_min_max(self, fn, e, vec_ptr, elem, method):
        return self.min_max_scan(
            fn, e, self.vec_data(fn, vec_ptr),
            self.vec_len(fn, vec_ptr), elem, method)

    def min_max_scan(self, fn, e, data, length, elem, method):
        """min()/max() -> Option<T> for Vec and [T; N]
        (slice 113): empty is None; scan keeps the first
        element and replaces only on a strict improvement,
        so a leading NaN sticks and later NaNs are ignored
        -- exactly C's scan. A str winner deep-copies (C
        does; the old Vec form aliased the element pointer,
        so the Option dangled once the Vec dropped)."""
        if elem not in ("i64", "f64", "str"):
            raise LlvmUnsupported(
                f"{method}() on {elem} is not in the LLVM "
                f"backend yet (slice 5: i64/f64/str)",
                e.get("line"))
        irt = self.ir_type(elem, e)
        fn.tmp += 1
        idx_slot = f"%vec.mm.idx.{fn.tmp}"
        fn.emit(f"{idx_slot} = alloca i64")
        fn.emit(f"store i64 0, ptr {idx_slot}")
        acc_slot = f"%vec.mm.acc.{fn.tmp}"
        fn.emit(f"{acc_slot} = alloca {irt}")
        # str acc starts at "" not null: the scan compares
        # eagerly (strcmp) even on the first element, where
        # `first` wins -- strcmp(ev, null) segfaulted.
        init = self.str_const("") if elem == "str" \
            else self.default_val(elem)
        fn.emit(f"store {irt} {init}, ptr {acc_slot}")
        cond_l = fn.fresh_label("vecmm.cond")
        body_l = fn.fresh_label("vecmm.body")
        take_l = fn.fresh_label("vecmm.take")
        inc_l = fn.fresh_label("vecmm.inc")
        end_l = fn.fresh_label("vecmm.end")
        fn.branch(cond_l)
        fn.block(cond_l)
        cur = fn.fresh()
        fn.emit(f"{cur} = load i64, ptr {idx_slot}")
        in_range = fn.fresh()
        fn.emit(f"{in_range} = icmp slt i64 {cur}, {length}")
        fn.emit(f"br i1 {in_range}, label %{body_l}, "
                f"label %{end_l}")
        fn.terminated = True
        fn.block(body_l)
        ep = fn.fresh()
        fn.emit(f"{ep} = getelementptr {irt}, ptr {data}, "
                f"i64 {cur}")
        ev = fn.fresh()
        fn.emit(f"{ev} = load {irt}, ptr {ep}")
        acc = fn.fresh()
        fn.emit(f"{acc} = load {irt}, ptr {acc_slot}")
        first = fn.fresh()
        fn.emit(f"{first} = icmp eq i64 {cur}, 0")
        if elem == "str":
            c = fn.fresh()
            fn.emit(f"{c} = call i32 @strcmp(ptr {ev}, "
                    f"ptr {acc})")
            better = fn.fresh()
            pred = "slt" if method == "min" else "sgt"
            fn.emit(f"{better} = icmp {pred} i32 {c}, 0")
        elif elem == "f64":
            better = fn.fresh()
            pred = "olt" if method == "min" else "ogt"
            fn.emit(f"{better} = fcmp {pred} double {ev}, "
                    f"{acc}")
        else:
            better = fn.fresh()
            pred = "slt" if method == "min" else "sgt"
            fn.emit(f"{better} = icmp {pred} i64 {ev}, {acc}")
        take = fn.fresh()
        fn.emit(f"{take} = or i1 {first}, {better}")
        fn.emit(f"br i1 {take}, label %{take_l}, "
                f"label %{inc_l}")
        fn.terminated = True
        fn.block(take_l)
        fn.emit(f"store {irt} {ev}, ptr {acc_slot}")
        fn.branch(inc_l)
        fn.block(inc_l)
        nxt = fn.fresh()
        fn.emit(f"{nxt} = add i64 {cur}, 1")
        fn.emit(f"store i64 {nxt}, ptr {idx_slot}")
        fn.branch(cond_l)
        fn.block(end_l)
        acc = fn.fresh()
        fn.emit(f"{acc} = load {irt}, ptr {acc_slot}")
        nonempty = fn.fresh()
        fn.emit(f"{nonempty} = icmp sgt i64 {length}, 0")
        if elem == "str":
            # Copy only on Some: copying the "" seed on the
            # empty path would leak (None payload never
            # drops).
            return self.branch_phi(
                fn, nonempty,
                self.ir_type("Option<str>", e),
                lambda: self.make_tagged(
                    fn, "Option<str>", "true",
                    [(1, "str",
                      self._deep_copy_str(fn, acc))], e),
                lambda: self.make_tagged(
                    fn, "Option<str>", "false", [], e),
                "minmaxstr")
        return self.make_tagged(fn, f"Option<{elem}>",
                                nonempty, [(1, elem, acc)], e)

    def avg_scan(self, fn, e, data, length, elem):
        """[T; N].avg() -> Option<f64> (slice 113): C's
        incremental mean, empty is None. Vec avg goes
        through the stat runtime instead; same formula."""
        irt = self.ir_type(elem, e)
        fn.tmp += 1
        idx_slot = f"%arr.avg.idx.{fn.tmp}"
        fn.emit(f"{idx_slot} = alloca i64")
        fn.emit(f"store i64 0, ptr {idx_slot}")
        acc_slot = f"%arr.avg.acc.{fn.tmp}"
        fn.emit(f"{acc_slot} = alloca double")
        fn.emit(f"store double 0.0, ptr {acc_slot}")
        cond_l = fn.fresh_label("arravg.cond")
        body_l = fn.fresh_label("arravg.body")
        end_l = fn.fresh_label("arravg.end")
        fn.branch(cond_l)
        fn.block(cond_l)
        cur = fn.fresh()
        fn.emit(f"{cur} = load i64, ptr {idx_slot}")
        in_range = fn.fresh()
        fn.emit(f"{in_range} = icmp slt i64 {cur}, {length}")
        fn.emit(f"br i1 {in_range}, label %{body_l}, "
                f"label %{end_l}")
        fn.terminated = True
        fn.block(body_l)
        ep = fn.fresh()
        fn.emit(f"{ep} = getelementptr {irt}, ptr {data}, "
                f"i64 {cur}")
        ev = fn.fresh()
        fn.emit(f"{ev} = load {irt}, ptr {ep}")
        if elem == "i64":
            evf = fn.fresh()
            fn.emit(f"{evf} = sitofp i64 {ev} to double")
            ev = evf
        acc = fn.fresh()
        fn.emit(f"{acc} = load double, ptr {acc_slot}")
        diff = fn.fresh()
        fn.emit(f"{diff} = fsub double {ev}, {acc}")
        nxt_i = fn.fresh()
        fn.emit(f"{nxt_i} = add i64 {cur}, 1")
        denom = fn.fresh()
        fn.emit(f"{denom} = sitofp i64 {nxt_i} to double")
        step = fn.fresh()
        fn.emit(f"{step} = fdiv double {diff}, {denom}")
        nxt_acc = fn.fresh()
        fn.emit(f"{nxt_acc} = fadd double {acc}, {step}")
        fn.emit(f"store double {nxt_acc}, ptr {acc_slot}")
        fn.emit(f"store i64 {nxt_i}, ptr {idx_slot}")
        fn.branch(cond_l)
        fn.block(end_l)
        acc = fn.fresh()
        fn.emit(f"{acc} = load double, ptr {acc_slot}")
        nonempty = fn.fresh()
        fn.emit(f"{nonempty} = icmp sgt i64 {length}, 0")
        return self.make_tagged(fn, "Option<f64>", nonempty,
                                [(1, "f64", acc)], e)

    def gen_trait_call(self, fn, e):
        """Trait-bound method (v.show() where v: T: Show):
        after monomorphization recv_type is concrete, so this
        is a plain call to Type__method -- exactly the C
        backend's resolution. display() on scalars is the
        builtin conversion."""
        recv = e["fn"]["e"]
        concrete = _base(e.get("display_method")
                         or e.get("recv_type")
                         or self.expr_type(fn, recv))
        if e.get("display_method") or \
                (e["trait_method"][1] == "display" and concrete
                 in ("i64", "f64", "bool", "str")):
            val = self.gen_expr(fn, recv)
            return self.to_str_val(fn, concrete, val, e)
        _trait, method, kind = e["trait_method"]
        gp = _generic_parts(concrete)
        base = (gp[0] if gp else concrete).split(".")[-1]
        name = f"{base}__{method}"
        if gp and name in self.generic_fn_names:
            name = _mono_name(name, gp[1])
        decl = self.fns.get(name)
        if decl is None:
            raise LlvmUnsupported(
                f"trait method {method} on {concrete} is not "
                f"in the LLVM backend yet", e.get("line"))
        if kind in ("borrow", "mut"):
            ptr, _ = self.gen_place(
                fn, recv,
                track_fresh=not (e.get("type") or "")
                .startswith("&"))
            head = [f"ptr {ptr}"]
        elif kind == "move":
            val = self.gen_expr(fn, recv)
            head = [f"{self.ir_type(decl['params'][0][1], e)} "
                    f"{val}"]
        else:
            raise LlvmUnsupported(
                f"trait method self kind {kind} is not in the "
                f"LLVM backend yet", e.get("line"))
        return self.emit_call(fn, e, name, decl,
                              e.get("args", []), head=head,
                              skip=1)

    def gen_method_call(self, fn, e):
        name, kind = e["method_fn"]
        if e.get("generic_fn"):
            name = _mono_name(e["generic_fn"], e["type_args"])
        decl = self.fns.get(name)
        if decl is None:
            raise LlvmUnsupported(
                f"method {name} is not in the LLVM backend yet",
                e.get("line"))
        args = e.get("args", [])
        if kind is None:
            # Associated fn: Point.make(3) -- no receiver arg.
            return self.emit_call(fn, e, name, decl, args)
        params = decl.get("params", [])
        if not params:
            raise LlvmUnsupported(
                f"method {name} has no self in the LLVM "
                f"backend", e.get("line"))
        recv = e["fn"]["e"]
        if kind in ("borrow", "mut"):
            ptr, _ = self.gen_place(
                fn, recv,
                track_fresh=not (e.get("type") or "")
                .startswith("&"))
            head = [f"ptr {ptr}"]
        elif kind == "move":
            val = self.gen_expr(fn, recv)
            head = [f"{self.ir_type(params[0][1], e)} {val}"]
        else:
            raise LlvmUnsupported(
                f"method self kind {kind} is not in the LLVM "
                f"backend yet", e.get("line"))
        return self.emit_call(fn, e, name, decl, args,
                              head=head, skip=1)

    def emit_call(self, fn, e, name, decl, args, head=(),
                  skip=0):
        params = decl.get("params", [])[skip:]
        vals = list(head)
        for arg, (_, pt) in zip(args, params):
            if pt == "&str" and self.is_fresh_owned(fn, arg):
                # Borrowed fresh str temp (show(makeStr())):
                # the callee only borrows, so the caller drops
                # it at statement end. &T temps (slice 102)
                # spill through gen_borrow_ptr below, which
                # also covers no-drop types track_temp
                # returned None for (ptr None in the IR).
                v = self.gen_expr(fn, arg)
                self.track_temp(fn, "str", v)
                vals.append(f"ptr {v}")
                continue
            if _is_ref_scalar(pt):
                v = self.gen_borrow_ptr(fn, arg)
                vals.append(f"ptr {v}")
                continue
            v = self.gen_value_as(fn, arg, _base(pt))
            v = self.coerce(fn, v, self.expr_type(fn, arg),
                            _base(pt), e)
            vals.append(f"{self.ir_type(pt, e)} {v}")
        ret_raw = decl.get("ret") or "void"
        ret = _base(ret_raw)
        ret_irt = "ptr" if _is_ref_scalar(ret_raw) \
            else self.ir_type(ret, e)
        symbol = decl.get("extern")
        if symbol and symbol in _RUNTIME_SIGS:
            # Call through the runtime's declaration, converting
            # integer widths to/from the Kat signature.
            rt_ret, rt_params = _RUNTIME_SIGS[symbol]
            if len(rt_params) != len(vals):
                raise LlvmUnsupported(
                    f"extern {symbol} with {len(vals)} params "
                    f"clashes with the LLVM runtime declaration "
                    f"({len(rt_params)} params)", e.get("line"))
            conv = []
            for v, want in zip(vals, rt_params):
                got_irt, _, vval = v.partition(" ")
                conv.append(f"{want} "
                            f"{self._convert_width(fn, vval, got_irt, want, e)}")
            if rt_ret == "void":
                fn.emit(f"call void @{symbol}"
                        f"({', '.join(conv)})")
                return "0"
            raw = fn.fresh()
            fn.emit(f"{raw} = call {rt_ret} @{symbol}"
                    f"({', '.join(conv)})")
            return self._convert_width(fn, raw, rt_ret,
                                       ret_irt, e)
        callee = f"@{symbol}" if symbol else f"@kat_fn_{name}"
        call = f"call {ret_irt} {callee}({', '.join(vals)})"
        if ret == "void":
            fn.emit(call)
            return "0"
        out = fn.fresh()
        fn.emit(f"{out} = {call}")
        return out

    def _convert_width(self, fn, val, got, want, node=None):
        if got == want:
            return val
        widths = {"i1": 1, "i32": 32, "i64": 64}
        if got in widths and want in widths:
            out = fn.fresh()
            ins = "sext" if widths[want] > widths[got] \
                else "trunc"
            fn.emit(f"{out} = {ins} {got} {val} to {want}")
            return out
        raise LlvmUnsupported(
            f"extern conversion {got} -> {want} is not in "
            f"the LLVM backend", (node or {}).get("line"))

    def gen_print(self, fn, e, name):
        newline = name.endswith("println")
        err = name.startswith("e")
        stream = fn.fresh()
        fn.emit(f"{stream} = load ptr, ptr "
                f"{'@stderr' if err else '@stdout'}")
        args = e.get("args", [])
        if not args:
            if newline:
                fn.emit(f"call i32 @fputs(ptr "
                        f"{self.str_const(chr(10))}, "
                        f"ptr {stream})")
            return "0"
        arg = args[0]
        t = _base(e.get("arg_type")) or \
            self.expr_type(fn, arg)
        if arg.get("display_type") and \
                self.display_fn_name(t):
            # Slice 31: Display impl returns owned str.
            val = self.gen_display(fn, arg, t)
            self.track_temp(fn, "str", val)
            t = "str"
            if newline and not err:
                fn.emit(f"call i32 @puts(ptr {val})")
            else:
                fn.emit(f"call i32 @fputs(ptr {val}, "
                        f"ptr {stream})")
                if newline:
                    fn.emit(f"call i32 @fputs(ptr "
                            f"{self.str_const(chr(10))}, "
                            f"ptr {stream})")
            return "0"
        val = self.gen_expr(fn, arg)
        if self.is_fresh_owned(fn, arg):
            # println(makeStr()): print borrows, caller drops.
            self.track_temp(fn, t, val)
        if t not in ("i64", "f64", "bool", "str"):
            # Enum/Option/Result and slice-88 aggregates
            # render to an owned str first.
            val = self.to_str_val(fn, t, val, e)
            # The rendered string is a fresh temp too.
            self.track_temp(fn, "str", val)
            t = "str"
        if t == "str":
            if newline and not err:
                fn.emit(f"call i32 @puts(ptr {val})")
            else:
                fn.emit(f"call i32 @fputs(ptr {val}, "
                        f"ptr {stream})")
                if newline:
                    fn.emit(f"call i32 @fputs(ptr "
                            f"{self.str_const(chr(10))}, "
                            f"ptr {stream})")
        elif t == "i64":
            fmt = self.str_const("%lld\n" if newline else "%lld")
            fn.emit(f"call i32 (ptr, ...) @fprintf"
                    f"(ptr {stream}, ptr {fmt}, i64 {val})")
        elif t == "f64":
            s = fn.fresh()
            fn.emit(f"{s} = call ptr @kat_llvm_f64_str"
                    f"(double {val})")
            self.track_temp(fn, "str", s)
            fn.emit(f"call i32 @fputs(ptr {s}, ptr {stream})")
            if newline:
                fn.emit(f"call i32 @fputs(ptr "
                        f"{self.str_const(chr(10))}, "
                        f"ptr {stream})")
        elif t == "bool":
            s = fn.fresh()
            fn.emit(f"{s} = select i1 {val}, "
                    f"ptr {self.str_const('true')}, "
                    f"ptr {self.str_const('false')}")
            fn.emit(f"call i32 @fputs(ptr {s}, ptr {stream})")
            if newline:
                fn.emit(f"call i32 @fputs(ptr "
                        f"{self.str_const(chr(10))}, "
                        f"ptr {stream})")
        else:
            raise LlvmUnsupported(
                f"printing {t} is not in the LLVM backend yet "
                f"(slices 1-68: i64/f64/bool/str/Option/Result/enum)",
                e.get("line"))
        return "0"


# Runtime helpers emitted in IR; libc called directly. Panic
# message/exit code match the C runtime (kat: panic: <msg>, 101).
_RUNTIME = r"""
@stdout = external global ptr
@stderr = external global ptr

declare i32 @puts(ptr)
declare i32 @fputs(ptr, ptr)
declare i32 @fprintf(ptr, ptr, ...)
declare i32 @snprintf(ptr, i64, ptr, ...)
declare ptr @malloc(i64)
declare ptr @realloc(ptr, i64)
declare void @free(ptr)
declare ptr @memmove(ptr, ptr, i64)
declare void @qsort(ptr, i64, i64, ptr)
declare i64 @strlen(ptr)
declare i64 @strnlen(ptr, i64)
declare i32 @strcmp(ptr, ptr)
declare ptr @memcpy(ptr, ptr, i64)
declare ptr @memset(ptr, i32, i64)
declare ptr @strcat(ptr, ptr)
declare ptr @stpcpy(ptr, ptr)
declare ptr @strchr(ptr, i32)
declare void @exit(i32) noreturn
declare i32 @fflush(ptr)
declare i32 @pthread_mutex_destroy(ptr)
declare i32 @pthread_rwlock_destroy(ptr)
declare i32 @pthread_cond_destroy(ptr)
declare i32 @pthread_mutex_init(ptr, ptr)
declare i32 @pthread_mutex_lock(ptr)
declare i32 @pthread_mutex_unlock(ptr)
declare i32 @pthread_rwlock_init(ptr, ptr)
declare i32 @pthread_rwlock_rdlock(ptr)
declare i32 @pthread_rwlock_wrlock(ptr)
declare i32 @pthread_rwlock_unlock(ptr)
declare double @llvm.sqrt.f64(double)
declare double @llvm.floor.f64(double)
declare double @llvm.ceil.f64(double)
declare double @llvm.round.f64(double)
declare double @llvm.trunc.f64(double)
declare double @llvm.fabs.f64(double)
declare i64 @llvm.ctpop.i64(i64)

@.kat.fmt.panic = private unnamed_addr constant [16 x i8] c"kat: panic: %s\0A\00"
@.kat.fmt.panic.at = private unnamed_addr constant [25 x i8] c"kat: panic: %s:%lld: %s\0A\00"
@.kat.fmt.error = private unnamed_addr constant [11 x i8] c"error: %s\0A\00"
@.kat.fmt.caused = private unnamed_addr constant [15 x i8] c"caused by: %s\0A\00"
@.kat.str.error = private unnamed_addr constant [7 x i8] c"error\0A\00"
@.kat.fmt.i64 = private unnamed_addr constant [5 x i8] c"%lld\00"
@.kat.fmt.f64 = private unnamed_addr constant [6 x i8] c"%.10g\00"
@.kat.str.dot0 = private unnamed_addr constant [3 x i8] c".0\00"
@.kat.msg.div0 = private unnamed_addr constant [17 x i8] c"division by zero\00"
@.kat.msg.mod0 = private unnamed_addr constant [15 x i8] c"modulo by zero\00"
@.kat.msg.divovf = private unnamed_addr constant [34 x i8] c"division overflow: INT64_MIN / -1\00"
@.kat.msg.modovf = private unnamed_addr constant [32 x i8] c"modulo overflow: INT64_MIN % -1\00"
@.kat.msg.shift = private unnamed_addr constant [34 x i8] c"shift count out of range (0..=63)\00"
@.kat.fmt.index = private unnamed_addr constant [63 x i8] c"kat: panic: index %lld out of bounds for array of length %lld\0A\00"
@.kat.fmt.index.at = private unnamed_addr constant [72 x i8] c"kat: panic: %s:%lld: index %lld out of bounds for array of length %lld\0A\00"
@.kat.msg.popempty = private unnamed_addr constant [19 x i8] c"pop from empty Vec\00"
@.kat.msg.firstempty = private unnamed_addr constant [19 x i8] c"first of empty Vec\00"
@.kat.msg.lastempty = private unnamed_addr constant [18 x i8] c"last of empty Vec\00"
@.kat.msg.insert = private unnamed_addr constant [35 x i8] c"insert index out of bounds for Vec\00"
@.kat.msg.oom = private unnamed_addr constant [14 x i8] c"out of memory\00"
@.kat.msg.mapkey = private unnamed_addr constant [18 x i8] c"Map key not found\00"

; Mutex/RwLock impl (slice 11): 64-byte opaque pthread lock
; (x86_64 glibc pthread_mutex_t is 40 bytes, pthread_rwlock_t
; 56) then the payload pointer at offset 64, like C's
; KatMutexImpl { mu, data }. Cross targets must revisit the
; buffer size. Handles/payloads leak like slice 1-10 buffers.
define ptr @kat_llvm_lock_new(i64 %n, ptr %init, i1 %rw) {
entry:
  %impl = call ptr @kat_gc_malloc(i64 72)
  %data = call ptr @kat_gc_malloc(i64 %n)
  call ptr @memcpy(ptr %data, ptr %init, i64 %n)
  %slot = getelementptr i8, ptr %impl, i64 64
  store ptr %data, ptr %slot
  br i1 %rw, label %rwlock, label %mutex
mutex:
  call i32 @pthread_mutex_init(ptr %impl, ptr null)
  ret ptr %impl
rwlock:
  call i32 @pthread_rwlock_init(ptr %impl, ptr null)
  ret ptr %impl
}

define ptr @kat_llvm_mutex_new(i64 %n, ptr %init) {
entry:
  %r = call ptr @kat_llvm_lock_new(i64 %n, ptr %init, i1 false)
  ret ptr %r
}

define ptr @kat_llvm_rwlock_new(i64 %n, ptr %init) {
entry:
  %r = call ptr @kat_llvm_lock_new(i64 %n, ptr %init, i1 true)
  ret ptr %r
}

; Held-lock tracking (slice 63), mirroring C: a thread-local
; list of {impl, mode, next} nodes (mode 0=mutex, 1=read,
; 2=write) checked before acquiring, so same-thread Mutex
; re-entry / RwLock upgrade / read-inside-write panics
; pointedly instead of deadlocking silently. Recursive
; read locks stay legal; other threads never touch the
; list, so legit contention is unaffected.
@kat.held.locks = thread_local global ptr null
@.kat.msg.mutexreenter = private unnamed_addr constant [117 x i8] c"Mutex locked again by the same thread (deadlock): restructure so the inner lock is not taken while the outer is held\00"
@.kat.msg.rwupgrade = private unnamed_addr constant [121 x i8] c"RwLock write lock while this thread already holds it (deadlock): read-to-write upgrade and write re-entry cannot proceed\00"
@.kat.msg.rwreadinwrite = private unnamed_addr constant [67 x i8] c"RwLock read lock while this thread holds the write lock (deadlock)\00"

define void @kat_llvm_held_check(ptr %impl, i64 %mode, ptr %file, i64 %line) {
entry:
  %head = load ptr, ptr @kat.held.locks
  br label %loop
loop:
  %h = phi ptr [%head, %entry], [%next, %advance]
  %isnull = icmp eq ptr %h, null
  br i1 %isnull, label %done, label %check
check:
  %him = load ptr, ptr %h
  %same = icmp eq ptr %him, %impl
  br i1 %same, label %conflict, label %advance
conflict:
  %hmode.slot = getelementptr i8, ptr %h, i64 8
  %hmode = load i64, ptr %hmode.slot
  %is.mutex = icmp eq i64 %mode, 0
  br i1 %is.mutex, label %panic.mutex, label %notmutex
notmutex:
  %is.write = icmp eq i64 %mode, 2
  br i1 %is.write, label %panic.upgrade, label %readcheck
readcheck:
  %held.write = icmp eq i64 %hmode, 2
  br i1 %held.write, label %panic.readinwrite, label %advance
panic.mutex:
  call void @kat_llvm_panic_at(ptr @.kat.msg.mutexreenter, ptr %file, i64 %line)
  unreachable
panic.upgrade:
  call void @kat_llvm_panic_at(ptr @.kat.msg.rwupgrade, ptr %file, i64 %line)
  unreachable
panic.readinwrite:
  call void @kat_llvm_panic_at(ptr @.kat.msg.rwreadinwrite, ptr %file, i64 %line)
  unreachable
advance:
  %next.slot = getelementptr i8, ptr %h, i64 16
  %next = load ptr, ptr %next.slot
  br label %loop
done:
  ret void
}

define void @kat_llvm_held_push(ptr %impl, i64 %mode) {
entry:
  %h = call ptr @malloc(i64 24)
  %isnull = icmp eq ptr %h, null
  br i1 %isnull, label %oom, label %fill
oom:
  call void @kat_llvm_panic(ptr @.kat.msg.oom)
  unreachable
fill:
  store ptr %impl, ptr %h
  %mode.slot = getelementptr i8, ptr %h, i64 8
  store i64 %mode, ptr %mode.slot
  %head = load ptr, ptr @kat.held.locks
  %next.slot = getelementptr i8, ptr %h, i64 16
  store ptr %head, ptr %next.slot
  store ptr %h, ptr @kat.held.locks
  ret void
}

define void @kat_llvm_held_pop(ptr %impl) {
entry:
  %head = load ptr, ptr @kat.held.locks
  br label %loop
loop:
  %h = phi ptr [%head, %entry], [%next, %advance]
  %prev = phi ptr [null, %entry], [%h, %advance]
  %isnull = icmp eq ptr %h, null
  br i1 %isnull, label %done, label %check
check:
  %him = load ptr, ptr %h
  %same = icmp eq ptr %him, %impl
  br i1 %same, label %unlink, label %advance
advance:
  %next.slot = getelementptr i8, ptr %h, i64 16
  %next = load ptr, ptr %next.slot
  br label %loop
unlink:
  %next.slot2 = getelementptr i8, ptr %h, i64 16
  %next2 = load ptr, ptr %next.slot2
  %ishead = icmp eq ptr %prev, null
  br i1 %ishead, label %sethead, label %setprev
sethead:
  store ptr %next2, ptr @kat.held.locks
  br label %free
setprev:
  %prev.next = getelementptr i8, ptr %prev, i64 16
  store ptr %next2, ptr %prev.next
  br label %free
free:
  call void @free(ptr %h)
  br label %done
done:
  ret void
}

define void @kat_llvm_mutex_lock(ptr %impl, ptr %file, i64 %line) {
entry:
  call void @kat_llvm_held_check(ptr %impl, i64 0, ptr %file, i64 %line)
  call i32 @pthread_mutex_lock(ptr %impl)
  call void @kat_llvm_held_push(ptr %impl, i64 0)
  ret void
}

define void @kat_llvm_mutex_unlock(ptr %impl) {
entry:
  call void @kat_llvm_held_pop(ptr %impl)
  call i32 @pthread_mutex_unlock(ptr %impl)
  ret void
}

define void @kat_llvm_rwlock_read(ptr %impl, ptr %file, i64 %line) {
entry:
  call void @kat_llvm_held_check(ptr %impl, i64 1, ptr %file, i64 %line)
  call i32 @pthread_rwlock_rdlock(ptr %impl)
  call void @kat_llvm_held_push(ptr %impl, i64 1)
  ret void
}

define void @kat_llvm_rwlock_write(ptr %impl, ptr %file, i64 %line) {
entry:
  call void @kat_llvm_held_check(ptr %impl, i64 2, ptr %file, i64 %line)
  call i32 @pthread_rwlock_wrlock(ptr %impl)
  call void @kat_llvm_held_push(ptr %impl, i64 2)
  ret void
}

define void @kat_llvm_rwlock_unlock(ptr %impl) {
entry:
  call void @kat_llvm_held_pop(ptr %impl)
  call i32 @pthread_rwlock_unlock(ptr %impl)
  ret void
}

define ptr @kat_llvm_lock_data(ptr %impl) {
entry:
  %slot = getelementptr i8, ptr %impl, i64 64
  %data = load ptr, ptr %slot
  ret ptr %data
}

declare i32 @pthread_cond_init(ptr, ptr)
declare i32 @pthread_cond_wait(ptr, ptr)
declare i32 @pthread_cond_broadcast(ptr)
declare i32 @pthread_create(ptr, ptr, ptr, ptr)
declare i32 @pthread_detach(i64)
declare i32 @nanosleep(ptr, ptr)

@.kat.msg.sendclosed = private unnamed_addr constant [23 x i8] c"send on closed channel\00"
@.kat.msg.recvclosed = private unnamed_addr constant [25 x i8] c"recv from closed channel\00"
@.kat.msg.negcap = private unnamed_addr constant [33 x i8] c"chan capacity cannot be negative\00"
@.kat.msg.chanlarge = private unnamed_addr constant [24 x i8] c"chan capacity too large\00"
@.kat.msg.spawnfail = private unnamed_addr constant [23 x i8] c"could not spawn thread\00"
@.kat.msg.selectclosed = private unnamed_addr constant [28 x i8] c"select: all channels closed\00"

; Chan impl (slice 12), mirroring C's KatChan: 64-byte opaque
; pthread_mutex_t at 0, pthread_cond_t ne at 64, nf at 128
; (x86_64 glibc cond is 48 bytes), then buf/cap/head/len/elem/
; closed i64s at 192/200/208/216/224/232; 240 bytes total.
; Cross targets must revisit the opaque sizes. Handles,
; buffers and payloads leak like slice 1-11 buffers.
define void @kat_llvm_chan_wake(ptr %c) {
entry:
  %ne = getelementptr i8, ptr %c, i64 64
  call i32 @pthread_cond_broadcast(ptr %ne)
  %nf = getelementptr i8, ptr %c, i64 128
  call i32 @pthread_cond_broadcast(ptr %nf)
  ret void
}

define ptr @kat_llvm_chan_new(i64 %elem, i64 %cap, ptr %file, i64 %line) {
entry:
  %neg = icmp slt i64 %cap, 0
  br i1 %neg, label %badcap, label %okcap
badcap:
  call void @kat_llvm_panic_at(ptr @.kat.msg.negcap, ptr %file, i64 %line)
  unreachable
okcap:
  %esz0 = icmp eq i64 %elem, 0
  %esz = select i1 %esz0, i64 1, i64 %elem
  %limit = sdiv i64 268435456, %esz
  %toobig = icmp sgt i64 %cap, %limit
  br i1 %toobig, label %bigcap, label %alloc
bigcap:
  call void @kat_llvm_panic_at(ptr @.kat.msg.chanlarge, ptr %file, i64 %line)
  unreachable
alloc:
  %c = call ptr @kat_gc_malloc(i64 240)
  %cnull = icmp eq ptr %c, null
  br i1 %cnull, label %oom, label %init
oom:
  call void @kat_llvm_panic(ptr @.kat.msg.oom)
  unreachable
init:
  call ptr @memset(ptr %c, i32 0, i64 240)
  call i32 @pthread_mutex_init(ptr %c, ptr null)
  %ne = getelementptr i8, ptr %c, i64 64
  call i32 @pthread_cond_init(ptr %ne, ptr null)
  %nf = getelementptr i8, ptr %c, i64 128
  call i32 @pthread_cond_init(ptr %nf, ptr null)
  %capslot = getelementptr i8, ptr %c, i64 200
  store i64 %cap, ptr %capslot
  %elemslot = getelementptr i8, ptr %c, i64 224
  store i64 %elem, ptr %elemslot
  %isbuf = icmp sgt i64 %cap, 0
  %slots = select i1 %isbuf, i64 %cap, i64 1
  %bytes = mul i64 %slots, %esz
  %buf = call ptr @kat_gc_malloc(i64 %bytes)
  %bnull = icmp eq ptr %buf, null
  br i1 %bnull, label %oom, label %storebuf
storebuf:
  %bufslot = getelementptr i8, ptr %c, i64 192
  store ptr %buf, ptr %bufslot
  ret ptr %c
}

define void @kat_llvm_chan_send(ptr %c, ptr %val, ptr %file, i64 %line) {
entry:
  call i32 @pthread_mutex_lock(ptr %c)
  %closedslot = getelementptr i8, ptr %c, i64 232
  %closed = load i64, ptr %closedslot
  %isclosed = icmp ne i64 %closed, 0
  br i1 %isclosed, label %panicclosed, label %capcheck
panicclosed:
  call i32 @pthread_mutex_unlock(ptr %c)
  call void @kat_llvm_panic_at(ptr @.kat.msg.sendclosed, ptr %file, i64 %line)
  unreachable
capcheck:
  %capslot = getelementptr i8, ptr %c, i64 200
  %cap = load i64, ptr %capslot
  %unbuf = icmp eq i64 %cap, 0
  br i1 %unbuf, label %rwait, label %bwait
rwait:
  %lenslot = getelementptr i8, ptr %c, i64 216
  %len = load i64, ptr %lenslot
  %cl = load i64, ptr %closedslot
  %busy = icmp sgt i64 %len, 0
  %open = icmp eq i64 %cl, 0
  %w = and i1 %busy, %open
  br i1 %w, label %rwaitbody, label %rput
rwaitbody:
  %nf = getelementptr i8, ptr %c, i64 128
  call i32 @pthread_cond_wait(ptr %nf, ptr %c)
  br label %rwait
rput:
  %cl2 = load i64, ptr %closedslot
  %iscl2 = icmp ne i64 %cl2, 0
  br i1 %iscl2, label %panicclosed, label %rcopy
rcopy:
  %bufslot = getelementptr i8, ptr %c, i64 192
  %buf = load ptr, ptr %bufslot
  %elemslot = getelementptr i8, ptr %c, i64 224
  %elem = load i64, ptr %elemslot
  call ptr @memcpy(ptr %buf, ptr %val, i64 %elem)
  %lenslot2 = getelementptr i8, ptr %c, i64 216
  store i64 1, ptr %lenslot2
  call void @kat_llvm_chan_wake(ptr %c)
  br label %rdonewait
rdonewait:
  %lenslot3 = getelementptr i8, ptr %c, i64 216
  %len3 = load i64, ptr %lenslot3
  %cl3 = load i64, ptr %closedslot
  %busy3 = icmp sgt i64 %len3, 0
  %open3 = icmp eq i64 %cl3, 0
  %w3 = and i1 %busy3, %open3
  br i1 %w3, label %rdonebody, label %done
rdonebody:
  %nf3 = getelementptr i8, ptr %c, i64 128
  call i32 @pthread_cond_wait(ptr %nf3, ptr %c)
  br label %rdonewait
bwait:
  %blenslot = getelementptr i8, ptr %c, i64 216
  %blen = load i64, ptr %blenslot
  %bcapslot = getelementptr i8, ptr %c, i64 200
  %bcap = load i64, ptr %bcapslot
  %bcl = load i64, ptr %closedslot
  %full = icmp sge i64 %blen, %bcap
  %bopen = icmp eq i64 %bcl, 0
  %bw = and i1 %full, %bopen
  br i1 %bw, label %bwaitbody, label %bput
bwaitbody:
  %bnf = getelementptr i8, ptr %c, i64 128
  call i32 @pthread_cond_wait(ptr %bnf, ptr %c)
  br label %bwait
bput:
  %bcl2 = load i64, ptr %closedslot
  %biscl2 = icmp ne i64 %bcl2, 0
  br i1 %biscl2, label %panicclosed, label %bcopy
bcopy:
  %headslot = getelementptr i8, ptr %c, i64 208
  %head = load i64, ptr %headslot
  %blenslot2 = getelementptr i8, ptr %c, i64 216
  %blen2 = load i64, ptr %blenslot2
  %bcapslot2 = getelementptr i8, ptr %c, i64 200
  %bcap2 = load i64, ptr %bcapslot2
  %sum = add i64 %head, %blen2
  %tail = srem i64 %sum, %bcap2
  %belemslot = getelementptr i8, ptr %c, i64 224
  %belem = load i64, ptr %belemslot
  %off = mul i64 %tail, %belem
  %bbufslot = getelementptr i8, ptr %c, i64 192
  %bbuf = load ptr, ptr %bbufslot
  %dst = getelementptr i8, ptr %bbuf, i64 %off
  call ptr @memcpy(ptr %dst, ptr %val, i64 %belem)
  %blen3 = add i64 %blen2, 1
  store i64 %blen3, ptr %blenslot2
  call void @kat_llvm_chan_wake(ptr %c)
  br label %done
done:
  call i32 @pthread_mutex_unlock(ptr %c)
  ret void
}

define i1 @kat_llvm_chan_recv(ptr %c, ptr %out) {
entry:
  call i32 @pthread_mutex_lock(ptr %c)
  br label %wait
wait:
  %lenslot = getelementptr i8, ptr %c, i64 216
  %len = load i64, ptr %lenslot
  %closedslot = getelementptr i8, ptr %c, i64 232
  %cl = load i64, ptr %closedslot
  %empty = icmp eq i64 %len, 0
  %open = icmp eq i64 %cl, 0
  %w = and i1 %empty, %open
  br i1 %w, label %waitbody, label %have
waitbody:
  %ne = getelementptr i8, ptr %c, i64 64
  call i32 @pthread_cond_wait(ptr %ne, ptr %c)
  br label %wait
have:
  %lenslot2 = getelementptr i8, ptr %c, i64 216
  %len2 = load i64, ptr %lenslot2
  %empty2 = icmp eq i64 %len2, 0
  br i1 %empty2, label %drained, label %copy
drained:
  call i32 @pthread_mutex_unlock(ptr %c)
  ret i1 false
copy:
  %capslot = getelementptr i8, ptr %c, i64 200
  %cap = load i64, ptr %capslot
  %unbuf = icmp eq i64 %cap, 0
  br i1 %unbuf, label %rcopy, label %bcopy
rcopy:
  %bufslot = getelementptr i8, ptr %c, i64 192
  %buf = load ptr, ptr %bufslot
  %elemslot = getelementptr i8, ptr %c, i64 224
  %elem = load i64, ptr %elemslot
  call ptr @memcpy(ptr %out, ptr %buf, i64 %elem)
  %lenslot3 = getelementptr i8, ptr %c, i64 216
  store i64 0, ptr %lenslot3
  br label %finish
bcopy:
  %headslot = getelementptr i8, ptr %c, i64 208
  %head = load i64, ptr %headslot
  %belemslot = getelementptr i8, ptr %c, i64 224
  %belem = load i64, ptr %belemslot
  %off = mul i64 %head, %belem
  %bbufslot = getelementptr i8, ptr %c, i64 192
  %bbuf = load ptr, ptr %bbufslot
  %src = getelementptr i8, ptr %bbuf, i64 %off
  call ptr @memcpy(ptr %out, ptr %src, i64 %belem)
  %bcapslot = getelementptr i8, ptr %c, i64 200
  %bcap = load i64, ptr %bcapslot
  %head1 = add i64 %head, 1
  %nhead = srem i64 %head1, %bcap
  store i64 %nhead, ptr %headslot
  %blenslot = getelementptr i8, ptr %c, i64 216
  %blen = load i64, ptr %blenslot
  %blen1 = sub i64 %blen, 1
  store i64 %blen1, ptr %blenslot
  br label %finish
finish:
  call void @kat_llvm_chan_wake(ptr %c)
  call i32 @pthread_mutex_unlock(ptr %c)
  ret i1 true
}

define i1 @kat_llvm_chan_try_recv(ptr %c, ptr %out) {
entry:
  call i32 @pthread_mutex_lock(ptr %c)
  %lenslot = getelementptr i8, ptr %c, i64 216
  %len = load i64, ptr %lenslot
  %empty = icmp eq i64 %len, 0
  br i1 %empty, label %none, label %copy
none:
  call i32 @pthread_mutex_unlock(ptr %c)
  ret i1 false
copy:
  %capslot = getelementptr i8, ptr %c, i64 200
  %cap = load i64, ptr %capslot
  %unbuf = icmp eq i64 %cap, 0
  br i1 %unbuf, label %rcopy, label %bcopy
rcopy:
  %bufslot = getelementptr i8, ptr %c, i64 192
  %buf = load ptr, ptr %bufslot
  %elemslot = getelementptr i8, ptr %c, i64 224
  %elem = load i64, ptr %elemslot
  call ptr @memcpy(ptr %out, ptr %buf, i64 %elem)
  %lenslot2 = getelementptr i8, ptr %c, i64 216
  store i64 0, ptr %lenslot2
  br label %finish
bcopy:
  %headslot = getelementptr i8, ptr %c, i64 208
  %head = load i64, ptr %headslot
  %belemslot = getelementptr i8, ptr %c, i64 224
  %belem = load i64, ptr %belemslot
  %off = mul i64 %head, %belem
  %bbufslot = getelementptr i8, ptr %c, i64 192
  %bbuf = load ptr, ptr %bbufslot
  %src = getelementptr i8, ptr %bbuf, i64 %off
  call ptr @memcpy(ptr %out, ptr %src, i64 %belem)
  %bcapslot = getelementptr i8, ptr %c, i64 200
  %bcap = load i64, ptr %bcapslot
  %head1 = add i64 %head, 1
  %nhead = srem i64 %head1, %bcap
  store i64 %nhead, ptr %headslot
  %blenslot = getelementptr i8, ptr %c, i64 216
  %blen = load i64, ptr %blenslot
  %blen1 = sub i64 %blen, 1
  store i64 %blen1, ptr %blenslot
  br label %finish
finish:
  call void @kat_llvm_chan_wake(ptr %c)
  call i32 @pthread_mutex_unlock(ptr %c)
  ret i1 true
}

define i1 @kat_llvm_chan_is_closed_drained(ptr %c) {
entry:
  call i32 @pthread_mutex_lock(ptr %c)
  %closedslot = getelementptr i8, ptr %c, i64 232
  %cl = load i64, ptr %closedslot
  %lenslot = getelementptr i8, ptr %c, i64 216
  %len = load i64, ptr %lenslot
  call i32 @pthread_mutex_unlock(ptr %c)
  %iscl = icmp ne i64 %cl, 0
  %empty = icmp eq i64 %len, 0
  %r = and i1 %iscl, %empty
  ret i1 %r
}

define void @kat_llvm_chan_close(ptr %c) {
entry:
  call i32 @pthread_mutex_lock(ptr %c)
  %closedslot = getelementptr i8, ptr %c, i64 232
  store i64 1, ptr %closedslot
  call void @kat_llvm_chan_wake(ptr %c)
  call i32 @pthread_mutex_unlock(ptr %c)
  ret void
}

define i64 @kat_llvm_chan_len(ptr %c) {
entry:
  call i32 @pthread_mutex_lock(ptr %c)
  %lenslot = getelementptr i8, ptr %c, i64 216
  %len = load i64, ptr %lenslot
  call i32 @pthread_mutex_unlock(ptr %c)
  ret i64 %len
}

define ptr @kat_llvm_spawn_entry(ptr %p) {
entry:
  %fn = load ptr, ptr %p
  %envslot = getelementptr i8, ptr %p, i64 8
  %env = load ptr, ptr %envslot
  %gcslot = getelementptr i8, ptr %p, i64 16
  %slot = load ptr, ptr %gcslot
  %dropslot = getelementptr i8, ptr %p, i64 24
  %drop = load i64, ptr %dropslot
  call void @kat_gc_thread_register(ptr %slot)
  call void @kat_gc_free(ptr %p)
  call void %fn(ptr %env)
  %dodrop = icmp ne i64 %drop, 0
  br i1 %dodrop, label %dropenv, label %done
dropenv:
  call void @kat_llvm_drop_ptr(ptr %env)
  br label %done
done:
  call void @kat_gc_thread_exit()
  ret ptr null
}

define void @kat_llvm_spawn(ptr %fn, ptr %env, i64 %drop) {
entry:
  %arg = call ptr @kat_gc_malloc(i64 32)
  %anull = icmp eq ptr %arg, null
  br i1 %anull, label %oom, label %init
oom:
  call void @kat_llvm_panic(ptr @.kat.msg.oom)
  unreachable
init:
  store ptr %fn, ptr %arg
  %envslot = getelementptr i8, ptr %arg, i64 8
  store ptr %env, ptr %envslot
  %slot = call ptr @kat_gc_thread_enter()
  %gcslot = getelementptr i8, ptr %arg, i64 16
  store ptr %slot, ptr %gcslot
  %dropslot = getelementptr i8, ptr %arg, i64 24
  store i64 %drop, ptr %dropslot
  %th = alloca i64
  %rc = call i32 @pthread_create(ptr %th, ptr null, ptr @kat_llvm_spawn_entry, ptr %arg)
  %bad = icmp ne i32 %rc, 0
  br i1 %bad, label %fail, label %ok
fail:
  call void @kat_llvm_panic(ptr @.kat.msg.spawnfail)
  unreachable
ok:
  %tid = load i64, ptr %th
  call i32 @pthread_detach(i64 %tid)
  ret void
}

define void @kat_llvm_sleep_1ms() {
entry:
  %ts = alloca i64, i64 2
  store i64 0, ptr %ts
  %ns = getelementptr i64, ptr %ts, i64 1
  store i64 1000000, ptr %ns
  call i32 @nanosleep(ptr %ts, ptr null)
  ret void
}

define void @kat_llvm_panic(ptr %msg) noreturn {
entry:
  %err = load ptr, ptr @stderr
  call i32 (ptr, ptr, ...) @fprintf(ptr %err, ptr @.kat.fmt.panic, ptr %msg)
  call i32 @fflush(ptr %err)
  call void @exit(i32 101)
  unreachable
}

; Located panic (slice 64): same text as C kat_panic_at.
; %file null is the plain form for runtime-internal callers.
define void @kat_llvm_panic_at(ptr %msg, ptr %file, i64 %line) noreturn {
entry:
  %has = icmp ne ptr %file, null
  br i1 %has, label %located, label %plain
located:
  %err = load ptr, ptr @stderr
  call i32 (ptr, ptr, ...) @fprintf(ptr %err, ptr @.kat.fmt.panic.at, ptr %file, i64 %line, ptr %msg)
  call i32 @fflush(ptr %err)
  call void @exit(i32 101)
  unreachable
plain:
  call void @kat_llvm_panic(ptr %msg)
  unreachable
}

define ptr @kat_llvm_concat(ptr %a, ptr %b) {
entry:
  %la = call i64 @strlen(ptr %a)
  %lb = call i64 @strlen(ptr %b)
  %sum = add i64 %la, %lb
  %cap = add i64 %sum, 1
  %buf = call ptr @kat_gc_malloc(i64 %cap)
  call ptr @memcpy(ptr %buf, ptr %a, i64 %la)
  %tail = getelementptr i8, ptr %buf, i64 %la
  %lb1 = add i64 %lb, 1
  call ptr @memcpy(ptr %tail, ptr %b, i64 %lb1)
  ret ptr %buf
}

; Map hashing, bit-identical to the C runtime (kat_hash_str
; FNV-1a, kat_hash_i64 splitmix64 finalizer) so slot order and
; keys()/values() order match C. i64 arithmetic wraps like u64.
define i64 @kat_llvm_hash_str(ptr %s) {
entry:
  br label %loop
loop:
  %h = phi i64 [1469598103934665603, %entry], [%h2, %body]
  %p = phi ptr [%s, %entry], [%p2, %body]
  %c = load i8, ptr %p
  %done = icmp eq i8 %c, 0
  br i1 %done, label %ret, label %body
body:
  %ci = zext i8 %c to i64
  %hx = xor i64 %h, %ci
  %h2 = mul i64 %hx, 1099511628211
  %p2 = getelementptr i8, ptr %p, i64 1
  br label %loop
ret:
  ret i64 %h
}

define i64 @kat_llvm_hash_i64(i64 %v) {
entry:
  %h0 = add i64 %v, -7046029254386353131
  %s1 = lshr i64 %h0, 30
  %x1 = xor i64 %h0, %s1
  %h1 = mul i64 %x1, -4658895280553007687
  %s2 = lshr i64 %h1, 27
  %x2 = xor i64 %h1, %s2
  %h2 = mul i64 %x2, -7723592293110705685
  %s3 = lshr i64 %h2, 31
  %r = xor i64 %h2, %s3
  ret i64 %r
}

; Perf loop 2026-12-23: manual i64 digits, mirroring C's
; kat_i64_str / kat_cat_lit_i64. The old form paid snprintf
; plus a fixed 32-byte alloc per strOf(i64); concat of a
; strOf(i64) paid a second alloc + registry insert/free for
; the intermediate. kat_llvm_i64_rev writes digits reversed
; into a caller tmp and returns the digit count (sign not
; included); INT64_MIN is handled via -(v+1)+1 in unsigned.
define i64 @kat_llvm_i64_rev(i64 %v, ptr %tmp) {
entry:
  %neg = icmp slt i64 %v, 0
  %v1 = add i64 %v, 1
  %u0 = sub i64 0, %v1
  %u1 = add i64 %u0, 1
  %u = select i1 %neg, i64 %u1, i64 %v
  br label %loop
loop:
  %i = phi i64 [0, %entry], [%i2, %loop]
  %uu = phi i64 [%u, %entry], [%u2, %loop]
  %d = urem i64 %uu, 10
  %dc = add i64 %d, 48
  %ch = trunc i64 %dc to i8
  %tp = getelementptr i8, ptr %tmp, i64 %i
  store i8 %ch, ptr %tp
  %u2 = udiv i64 %uu, 10
  %i2 = add i64 %i, 1
  %more = icmp ne i64 %u2, 0
  br i1 %more, label %loop, label %done
done:
  ret i64 %i2
}

; Copy %n reversed digits from %tmp to %dst (forward order).
define void @kat_llvm_i64_copy(ptr %dst, ptr %tmp, i64 %n) {
entry:
  br label %loop
loop:
  %j = phi i64 [0, %entry], [%j2, %body]
  %in = icmp slt i64 %j, %n
  br i1 %in, label %body, label %done
body:
  %src = sub i64 %n, 1
  %src2 = sub i64 %src, %j
  %sp = getelementptr i8, ptr %tmp, i64 %src2
  %ch = load i8, ptr %sp
  %dp = getelementptr i8, ptr %dst, i64 %j
  store i8 %ch, ptr %dp
  %j2 = add i64 %j, 1
  br label %loop
done:
  ret void
}

define ptr @kat_llvm_i64_str(i64 %v) {
entry:
  %tmp = alloca [32 x i8]
  %n = call i64 @kat_llvm_i64_rev(i64 %v, ptr %tmp)
  %neg = icmp slt i64 %v, 0
  %sign = zext i1 %neg to i64
  %digits = add i64 %n, %sign
  %cap = add i64 %digits, 1
  %buf = call ptr @kat_gc_malloc(i64 %cap)
  store i8 45, ptr %buf
  %dst = getelementptr i8, ptr %buf, i64 %sign
  call void @kat_llvm_i64_copy(ptr %dst, ptr %tmp, i64 %n)
  %end = getelementptr i8, ptr %buf, i64 %digits
  store i8 0, ptr %end
  ret ptr %buf
}

; a + strOf(v) in ONE allocation (C: kat_cat_lit_i64, here
; for any left string, literal or not).
define ptr @kat_llvm_concat_i64(ptr %a, i64 %v) {
entry:
  %tmp = alloca [32 x i8]
  %la = call i64 @strlen(ptr %a)
  %n = call i64 @kat_llvm_i64_rev(i64 %v, ptr %tmp)
  %neg = icmp slt i64 %v, 0
  %sign = zext i1 %neg to i64
  %digits = add i64 %n, %sign
  %sum = add i64 %la, %digits
  %cap = add i64 %sum, 1
  %buf = call ptr @kat_gc_malloc(i64 %cap)
  call ptr @memcpy(ptr %buf, ptr %a, i64 %la)
  %signp = getelementptr i8, ptr %buf, i64 %la
  store i8 45, ptr %signp
  %off = add i64 %la, %sign
  %dst = getelementptr i8, ptr %buf, i64 %off
  call void @kat_llvm_i64_copy(ptr %dst, ptr %tmp, i64 %n)
  %end = getelementptr i8, ptr %buf, i64 %sum
  store i8 0, ptr %end
  ret ptr %buf
}

; strOf(v) + b in ONE allocation.
define ptr @kat_llvm_i64_concat(i64 %v, ptr %b) {
entry:
  %tmp = alloca [32 x i8]
  %lb = call i64 @strlen(ptr %b)
  %n = call i64 @kat_llvm_i64_rev(i64 %v, ptr %tmp)
  %neg = icmp slt i64 %v, 0
  %sign = zext i1 %neg to i64
  %digits = add i64 %n, %sign
  %sum = add i64 %digits, %lb
  %cap = add i64 %sum, 1
  %buf = call ptr @kat_gc_malloc(i64 %cap)
  store i8 45, ptr %buf
  %dst = getelementptr i8, ptr %buf, i64 %sign
  call void @kat_llvm_i64_copy(ptr %dst, ptr %tmp, i64 %n)
  %tail = getelementptr i8, ptr %buf, i64 %digits
  %lb1 = add i64 %lb, 1
  call ptr @memcpy(ptr %tail, ptr %b, i64 %lb1)
  ret ptr %buf
}

define ptr @kat_llvm_f64_str(double %v) {
entry:
  %buf = call ptr @kat_gc_malloc(i64 64)
  call i32 (ptr, i64, ptr, ...) @snprintf(ptr %buf, i64 64, ptr @.kat.fmt.f64, double %v)
  %dot = call ptr @strchr(ptr %buf, i32 46)
  %has.dot = icmp ne ptr %dot, null
  br i1 %has.dot, label %done, label %check.e
check.e:
  %e = call ptr @strchr(ptr %buf, i32 101)
  %has.e = icmp ne ptr %e, null
  br i1 %has.e, label %done, label %check.n
check.n:
  %n = call ptr @strchr(ptr %buf, i32 110)
  %has.n = icmp ne ptr %n, null
  br i1 %has.n, label %done, label %check.i
check.i:
  %i = call ptr @strchr(ptr %buf, i32 105)
  %has.i = icmp ne ptr %i, null
  br i1 %has.i, label %done, label %append
append:
  call ptr @strcat(ptr %buf, ptr @.kat.str.dot0)
  br label %done
done:
  ret ptr %buf
}

define i64 @kat_llvm_div(i64 %a, i64 %b, ptr %file, i64 %line) {
entry:
  %zero = icmp eq i64 %b, 0
  br i1 %zero, label %panic.zero, label %check.ovf
panic.zero:
  call void @kat_llvm_panic_at(ptr @.kat.msg.div0, ptr %file, i64 %line)
  unreachable
check.ovf:
  %is.min = icmp eq i64 %a, -9223372036854775808
  %is.neg1 = icmp eq i64 %b, -1
  %ovf = and i1 %is.min, %is.neg1
  br i1 %ovf, label %panic.ovf, label %ok
panic.ovf:
  call void @kat_llvm_panic_at(ptr @.kat.msg.divovf, ptr %file, i64 %line)
  unreachable
ok:
  %r = sdiv i64 %a, %b
  ret i64 %r
}

define i64 @kat_llvm_mod(i64 %a, i64 %b, ptr %file, i64 %line) {
entry:
  %zero = icmp eq i64 %b, 0
  br i1 %zero, label %panic.zero, label %check.ovf
panic.zero:
  call void @kat_llvm_panic_at(ptr @.kat.msg.mod0, ptr %file, i64 %line)
  unreachable
check.ovf:
  %is.min = icmp eq i64 %a, -9223372036854775808
  %is.neg1 = icmp eq i64 %b, -1
  %ovf = and i1 %is.min, %is.neg1
  br i1 %ovf, label %panic.ovf, label %ok
panic.ovf:
  call void @kat_llvm_panic_at(ptr @.kat.msg.modovf, ptr %file, i64 %line)
  unreachable
ok:
  %r = srem i64 %a, %b
  ret i64 %r
}

define i64 @kat_llvm_shl(i64 %a, i64 %b, ptr %file, i64 %line) {
entry:
  %bad = icmp ugt i64 %b, 63
  br i1 %bad, label %panic, label %ok
panic:
  call void @kat_llvm_panic_at(ptr @.kat.msg.shift, ptr %file, i64 %line)
  unreachable
ok:
  %r = shl i64 %a, %b
  ret i64 %r
}

define i64 @kat_llvm_shr(i64 %a, i64 %b, ptr %file, i64 %line) {
entry:
  %bad = icmp ugt i64 %b, 63
  br i1 %bad, label %panic, label %ok
panic:
  call void @kat_llvm_panic_at(ptr @.kat.msg.shift, ptr %file, i64 %line)
  unreachable
ok:
  %r = ashr i64 %a, %b
  ret i64 %r
}

define void @kat_llvm_index_panic(i64 %i, i64 %n, ptr %file, i64 %line) noreturn {
entry:
  %has = icmp ne ptr %file, null
  br i1 %has, label %located, label %plain
located:
  %err = load ptr, ptr @stderr
  call i32 (ptr, ptr, ...) @fprintf(ptr %err, ptr @.kat.fmt.index.at, ptr %file, i64 %line, i64 %i, i64 %n)
  call i32 @fflush(ptr %err)
  call void @exit(i32 101)
  unreachable
plain:
  %err2 = load ptr, ptr @stderr
  call i32 (ptr, ptr, ...) @fprintf(ptr %err2, ptr @.kat.fmt.index, i64 %i, i64 %n)
  call i32 @fflush(ptr %err2)
  call void @exit(i32 101)
  unreachable
}

define ptr @kat_llvm_vec_at(ptr %v, i64 %i, i64 %size, ptr %file, i64 %line) {
entry:
  %lenp = getelementptr %kat.vec, ptr %v, i32 0, i32 1
  %len = load i64, ptr %lenp
  %bad = icmp uge i64 %i, %len
  br i1 %bad, label %panic, label %ok
panic:
  call void @kat_llvm_index_panic(i64 %i, i64 %len, ptr %file, i64 %line)
  unreachable
ok:
  %datap = getelementptr %kat.vec, ptr %v, i32 0, i32 0
  %data = load ptr, ptr %datap
  %off = mul i64 %i, %size
  %out = getelementptr i8, ptr %data, i64 %off
  ret ptr %out
}

define ptr @kat_llvm_array_at(ptr %base, i64 %i, i64 %n, i64 %size, ptr %file, i64 %line) {
entry:
  %bad = icmp uge i64 %i, %n
  br i1 %bad, label %panic, label %ok
panic:
  call void @kat_llvm_index_panic(i64 %i, i64 %n, ptr %file, i64 %line)
  unreachable
ok:
  %off = mul i64 %i, %size
  %out = getelementptr i8, ptr %base, i64 %off
  ret ptr %out
}

define void @kat_llvm_vec_ensure(ptr %v, i64 %need, i64 %size) {
entry:
  %capp = getelementptr %kat.vec, ptr %v, i32 0, i32 2
  %cap = load i64, ptr %capp
  %enough = icmp uge i64 %cap, %need
  br i1 %enough, label %done, label %grow.init
grow.init:
  %has = icmp ne i64 %cap, 0
  %start = select i1 %has, i64 %cap, i64 8
  br label %grow.loop
grow.loop:
  %nc = phi i64 [%start, %grow.init], [%nc2, %grow.double]
  %small = icmp ult i64 %nc, %need
  br i1 %small, label %grow.step, label %grow.alloc
grow.step:
  %huge = icmp ugt i64 %nc, 2305843009213693952
  br i1 %huge, label %oom, label %grow.double
grow.double:
  %nc2 = shl i64 %nc, 1
  br label %grow.loop
grow.alloc:
  %maxn = udiv i64 4611686018427387904, %size
  %toobig = icmp ugt i64 %nc, %maxn
  br i1 %toobig, label %oom, label %grow.realloc
grow.realloc:
  %datap = getelementptr %kat.vec, ptr %v, i32 0, i32 0
  %data = load ptr, ptr %datap
  %bytes = mul i64 %nc, %size
  %nd = call ptr @kat_gc_realloc(ptr %data, i64 %bytes)
  %null = icmp eq ptr %nd, null
  br i1 %null, label %oom, label %grow.store
grow.store:
  store ptr %nd, ptr %datap
  store i64 %nc, ptr %capp
  br label %done
oom:
  call void @kat_llvm_panic(ptr @.kat.msg.oom)
  unreachable
done:
  ret void
}

define void @kat_llvm_vec_grow(ptr %v, i64 %size) {
entry:
  %lenp = getelementptr %kat.vec, ptr %v, i32 0, i32 1
  %len = load i64, ptr %lenp
  %need = add i64 %len, 1
  call void @kat_llvm_vec_ensure(ptr %v, i64 %need, i64 %size)
  ret void
}

define void @kat_llvm_vec_reserve(ptr %v, i64 %n, i64 %size) {
entry:
  %pos = icmp sgt i64 %n, 0
  br i1 %pos, label %go, label %done
go:
  %lenp = getelementptr %kat.vec, ptr %v, i32 0, i32 1
  %len = load i64, ptr %lenp
  %room = sub i64 4611686018427387904, %len
  %toobig = icmp ugt i64 %n, %room
  br i1 %toobig, label %oom, label %ensure
ensure:
  %need = add i64 %len, %n
  call void @kat_llvm_vec_ensure(ptr %v, i64 %need, i64 %size)
  br label %done
oom:
  call void @kat_llvm_panic(ptr @.kat.msg.oom)
  unreachable
done:
  ret void
}

define i64 @kat_llvm_vec_pop_len(ptr %v, ptr %file, i64 %line) {
entry:
  %lenp = getelementptr %kat.vec, ptr %v, i32 0, i32 1
  %len = load i64, ptr %lenp
  %empty = icmp eq i64 %len, 0
  br i1 %empty, label %panic, label %ok
panic:
  call void @kat_llvm_panic_at(ptr @.kat.msg.popempty, ptr %file, i64 %line)
  unreachable
ok:
  %nl = sub i64 %len, 1
  store i64 %nl, ptr %lenp
  ret i64 %nl
}

define void @kat_llvm_vec_insert(ptr %v, i64 %i, ptr %elem, i64 %size, ptr %file, i64 %line) {
entry:
  %lenp = getelementptr %kat.vec, ptr %v, i32 0, i32 1
  %len = load i64, ptr %lenp
  %bad = icmp ugt i64 %i, %len
  br i1 %bad, label %panic, label %grow
panic:
  call void @kat_llvm_panic_at(ptr @.kat.msg.insert, ptr %file, i64 %line)
  unreachable
grow:
  call void @kat_llvm_vec_grow(ptr %v, i64 %size)
  %datap = getelementptr %kat.vec, ptr %v, i32 0, i32 0
  %data = load ptr, ptr %datap
  %off = mul i64 %i, %size
  %dst = getelementptr i8, ptr %data, i64 %off
  %tailn = sub i64 %len, %i
  %tailbytes = mul i64 %tailn, %size
  %dst2 = getelementptr i8, ptr %dst, i64 %size
  call ptr @memmove(ptr %dst2, ptr %dst, i64 %tailbytes)
  call ptr @memcpy(ptr %dst, ptr %elem, i64 %size)
  %nl = add i64 %len, 1
  store i64 %nl, ptr %lenp
  ret void
}

define void @kat_llvm_vec_remove(ptr %v, i64 %i, i64 %size) {
entry:
  %lenp = getelementptr %kat.vec, ptr %v, i32 0, i32 1
  %len = load i64, ptr %lenp
  %datap = getelementptr %kat.vec, ptr %v, i32 0, i32 0
  %data = load ptr, ptr %datap
  %off = mul i64 %i, %size
  %dst = getelementptr i8, ptr %data, i64 %off
  %src = getelementptr i8, ptr %dst, i64 %size
  %tailn = sub i64 %len, %i
  %tailn2 = sub i64 %tailn, 1
  %tailbytes = mul i64 %tailn2, %size
  call ptr @memmove(ptr %dst, ptr %src, i64 %tailbytes)
  %nl = sub i64 %len, 1
  ; Slice 90: zero the duplicated last slot (GC retention).
  %zoff = mul i64 %nl, %size
  %zdst = getelementptr i8, ptr %data, i64 %zoff
  call ptr @memset(ptr %zdst, i32 0, i64 %size)
  store i64 %nl, ptr %lenp
  ret void
}

define void @kat_llvm_vec_swap_remove(ptr %v, i64 %i, i64 %size) {
entry:
  %lenp = getelementptr %kat.vec, ptr %v, i32 0, i32 1
  %len = load i64, ptr %lenp
  %nl = sub i64 %len, 1
  %datap = getelementptr %kat.vec, ptr %v, i32 0, i32 0
  %data = load ptr, ptr %datap
  %islast = icmp eq i64 %i, %nl
  br i1 %islast, label %zero, label %copy
copy:
  %doff = mul i64 %i, %size
  %dst = getelementptr i8, ptr %data, i64 %doff
  %soff = mul i64 %nl, %size
  %src = getelementptr i8, ptr %data, i64 %soff
  call ptr @memcpy(ptr %dst, ptr %src, i64 %size)
  br label %zero
zero:
  ; Slice 90: zero the vacated last slot (GC retention).
  %zoff = mul i64 %nl, %size
  %zdst = getelementptr i8, ptr %data, i64 %zoff
  call ptr @memset(ptr %zdst, i32 0, i64 %size)
  store i64 %nl, ptr %lenp
  ret void
}

define void @kat_llvm_vec_extend(ptr %v, ptr %other, i64 %size) {
entry:
  %olenp = getelementptr %kat.vec, ptr %other, i32 0, i32 1
  %olen = load i64, ptr %olenp
  %empty = icmp eq i64 %olen, 0
  br i1 %empty, label %done, label %go
go:
  %lenp = getelementptr %kat.vec, ptr %v, i32 0, i32 1
  %len = load i64, ptr %lenp
  %need = add i64 %len, %olen
  call void @kat_llvm_vec_ensure(ptr %v, i64 %need, i64 %size)
  %datap = getelementptr %kat.vec, ptr %v, i32 0, i32 0
  %data = load ptr, ptr %datap
  %odp = getelementptr %kat.vec, ptr %other, i32 0, i32 0
  %odata = load ptr, ptr %odp
  %off = mul i64 %len, %size
  %dst = getelementptr i8, ptr %data, i64 %off
  %bytes = mul i64 %olen, %size
  call ptr @memcpy(ptr %dst, ptr %odata, i64 %bytes)
  store i64 %need, ptr %lenp
  br label %done
done:
  ret void
}

define %kat.vec @kat_llvm_vec_clone(ptr %v, i64 %size) {
entry:
  %datap = getelementptr %kat.vec, ptr %v, i32 0, i32 0
  %data = load ptr, ptr %datap
  %lenp = getelementptr %kat.vec, ptr %v, i32 0, i32 1
  %len = load i64, ptr %lenp
  %capp = getelementptr %kat.vec, ptr %v, i32 0, i32 2
  %cap = load i64, ptr %capp
  %has = icmp ne i64 %cap, 0
  br i1 %has, label %alloc, label %build.null
alloc:
  %bytes = mul i64 %cap, %size
  %nd = call ptr @kat_gc_malloc(i64 %bytes)
  %null = icmp eq ptr %nd, null
  br i1 %null, label %oom, label %copy
copy:
  %lbytes = mul i64 %len, %size
  call ptr @memcpy(ptr %nd, ptr %data, i64 %lbytes)
  br label %build
oom:
  call void @kat_llvm_panic(ptr @.kat.msg.oom)
  unreachable
build.null:
  br label %build
build:
  %ndata = phi ptr [%nd, %copy], [null, %build.null]
  %r0 = insertvalue %kat.vec zeroinitializer, ptr %ndata, 0
  %r1 = insertvalue %kat.vec %r0, i64 %len, 1
  %r2 = insertvalue %kat.vec %r1, i64 %cap, 2
  ret %kat.vec %r2
}

; Slice 90: shrinking zeroes the dead tail slots -- the
; buffer stays GC-scanned at capacity, so stale element
; copies retained everything clear/truncate/retain/dedup
; removed. clear/retain/dedup/resize shrink route here.
define void @kat_llvm_vec_truncate(ptr %v, i64 %n, i64 %size) {
entry:
  %lenp = getelementptr %kat.vec, ptr %v, i32 0, i32 1
  %len = load i64, ptr %lenp
  %neg = icmp slt i64 %n, 0
  %clamped = select i1 %neg, i64 0, i64 %n
  %smaller = icmp slt i64 %clamped, %len
  br i1 %smaller, label %zero, label %done
zero:
  %datap = getelementptr %kat.vec, ptr %v, i32 0, i32 0
  %data = load ptr, ptr %datap
  %off = mul i64 %clamped, %size
  %dst = getelementptr i8, ptr %data, i64 %off
  %tailn = sub i64 %len, %clamped
  %bytes = mul i64 %tailn, %size
  call ptr @memset(ptr %dst, i32 0, i64 %bytes)
  store i64 %clamped, ptr %lenp
  br label %done
done:
  ret void
}

define void @kat_llvm_vec_shrink(ptr %v, i64 %size) {
entry:
  %datap = getelementptr %kat.vec, ptr %v, i32 0, i32 0
  %data = load ptr, ptr %datap
  %lenp = getelementptr %kat.vec, ptr %v, i32 0, i32 1
  %len = load i64, ptr %lenp
  %capp = getelementptr %kat.vec, ptr %v, i32 0, i32 2
  %cap = load i64, ptr %capp
  %same = icmp eq i64 %cap, %len
  br i1 %same, label %done, label %check.empty
check.empty:
  %empty = icmp eq i64 %len, 0
  br i1 %empty, label %freeit, label %realloc
freeit:
  call void @kat_gc_free(ptr %data)
  store ptr null, ptr %datap
  store i64 0, ptr %capp
  br label %done
realloc:
  %bytes = mul i64 %len, %size
  %nd = call ptr @kat_gc_realloc(ptr %data, i64 %bytes)
  %null = icmp eq ptr %nd, null
  br i1 %null, label %oom, label %store
store:
  store ptr %nd, ptr %datap
  store i64 %len, ptr %capp
  br label %done
oom:
  call void @kat_llvm_panic(ptr @.kat.msg.oom)
  unreachable
done:
  ret void
}

define void @kat_llvm_vec_swap(ptr %v, i64 %i, i64 %j, i64 %size, ptr %file, i64 %line) {
entry:
  %tmp = alloca i8, i64 %size
  %a = call ptr @kat_llvm_vec_at(ptr %v, i64 %i, i64 %size, ptr %file, i64 %line)
  %b = call ptr @kat_llvm_vec_at(ptr %v, i64 %j, i64 %size, ptr %file, i64 %line)
  call ptr @memcpy(ptr %tmp, ptr %a, i64 %size)
  call ptr @memcpy(ptr %a, ptr %b, i64 %size)
  call ptr @memcpy(ptr %b, ptr %tmp, i64 %size)
  ret void
}

; Perf (2026-12-24): shared reversal range with word-size
; swap loops. 8-byte reverse already vectorized via the
; call-site constant size, but 16-byte elements swapped
; through three runtime-size memcpy calls per pair
; (100k Pair x200: 14.4 -> 10.4 ms with an i128 loop).
; One range helper: index loops with 8/16-byte load/store
; swaps, generic memcpy loop for other sizes, used by
; reverse only -- rotate's large-k fallback keeps its
; own inlined triple reversal, because this helper's
; loop does not vectorize with runtime lo/hi bounds
; (rotate-by-half regressed 6.8 -> 17.3 ms through it).
; (A pointer-induction 8-byte loop measured 2x slower --
; the index form is what the vectorizer wants.)
define void @kat_llvm_reverse_range(ptr noalias align 16 %data, i64 %lo, i64 %hi, i64 %size) {
entry:
  %is8 = icmp eq i64 %size, 8
  br i1 %is8, label %w8.init, label %check16
check16:
  %is16 = icmp eq i64 %size, 16
  br i1 %is16, label %w16.init, label %gen.init
w8.init:
  %last8 = sub i64 %hi, 1
  br label %w8.loop
w8.loop:
  %i8 = phi i64 [%lo, %w8.init], [%i8.next, %w8.body]
  %j8 = phi i64 [%last8, %w8.init], [%j8.next, %w8.body]
  %go8 = icmp slt i64 %i8, %j8
  br i1 %go8, label %w8.body, label %done
w8.body:
  %a8 = getelementptr i64, ptr %data, i64 %i8
  %b8 = getelementptr i64, ptr %data, i64 %j8
  %va8 = load i64, ptr %a8, align 8
  %vb8 = load i64, ptr %b8, align 8
  store i64 %vb8, ptr %a8, align 8
  store i64 %va8, ptr %b8, align 8
  %i8.next = add i64 %i8, 1
  %j8.next = sub i64 %j8, 1
  br label %w8.loop
w16.init:
  %lo16 = shl i64 %lo, 1
  %a16.start = getelementptr i64, ptr %data, i64 %lo16
  %hi16m1 = sub i64 %hi, 1
  %hi16 = shl i64 %hi16m1, 1
  %b16.start = getelementptr i64, ptr %data, i64 %hi16
  br label %w16.loop
w16.loop:
  %a16 = phi ptr [%a16.start, %w16.init], [%a16.next, %w16.body]
  %b16 = phi ptr [%b16.start, %w16.init], [%b16.next, %w16.body]
  %ai16 = ptrtoint ptr %a16 to i64
  %bi16 = ptrtoint ptr %b16 to i64
  %go16 = icmp slt i64 %ai16, %bi16
  br i1 %go16, label %w16.body, label %done
w16.body:
  %va16 = load i128, ptr %a16, align 8
  %vb16 = load i128, ptr %b16, align 8
  store i128 %vb16, ptr %a16, align 8
  store i128 %va16, ptr %b16, align 8
  %a16.next = getelementptr i64, ptr %a16, i64 2
  %b16.next = getelementptr i64, ptr %b16, i64 -2
  br label %w16.loop
gen.init:
  %tmp = alloca i8, i64 %size
  %last = sub i64 %hi, 1
  br label %gen.loop
gen.loop:
  %i = phi i64 [%lo, %gen.init], [%i2, %gen.body]
  %j = phi i64 [%last, %gen.init], [%j2, %gen.body]
  %go = icmp slt i64 %i, %j
  br i1 %go, label %gen.body, label %done
gen.body:
  %ioff = mul i64 %i, %size
  %a = getelementptr i8, ptr %data, i64 %ioff
  %joff = mul i64 %j, %size
  %b = getelementptr i8, ptr %data, i64 %joff
  call ptr @memcpy(ptr %tmp, ptr %a, i64 %size)
  call ptr @memcpy(ptr %a, ptr %b, i64 %size)
  call ptr @memcpy(ptr %b, ptr %tmp, i64 %size)
  %i2 = add i64 %i, 1
  %j2 = sub i64 %j, 1
  br label %gen.loop
done:
  ret void
}

define void @kat_llvm_vec_reverse(ptr %v, i64 %size) {
entry:
  %datap = getelementptr %kat.vec, ptr %v, i32 0, i32 0
  %data = load ptr, ptr %datap
  %lenp = getelementptr %kat.vec, ptr %v, i32 0, i32 1
  %len = load i64, ptr %lenp
  call void @kat_llvm_reverse_range(ptr %data, i64 0, i64 %len, i64 %size)
  ret void
}

; Perf (2026-12-24): sortBy cap = len. capacity() is
; observable and C reports len after sortBy. The in-place
; paths keep the buffer (the next push sees cap == len and
; reallocs, exactly as after C's fresh exact buffer), except
; a gross over-reserve (cap >= 4*len) shrinks for real so
; sortBy does not pin spare pages C would have freed.
define void @kat_llvm_vec_cap_len(ptr %v, i64 %size) noinline {
entry:
  %lenp = getelementptr %kat.vec, ptr %v, i32 0, i32 1
  %len = load i64, ptr %lenp
  %capp = getelementptr %kat.vec, ptr %v, i32 0, i32 2
  %cap = load i64, ptr %capp
  %quarter = lshr i64 %cap, 2
  %gross = icmp sge i64 %quarter, %len
  br i1 %gross, label %shrink, label %store
shrink:
  call void @kat_llvm_vec_shrink(ptr %v, i64 %size)
  ret void
store:
  store i64 %len, ptr %capp
  ret void
}

; Perf (2026-12-24): sortBy permute, idxs[i] = source index
; for position i. Two shapes, gated by measurement:
; cycle-following in place (one element temp, visited idxs
; slots marked -1 in the scratch, freed right after) is a
; serial dependency chain -- each step loads idxs[j] to find
; the next -- so it loses at 8/16-byte elements (100k random
; sortBy: 76.7 -> 110.5 ms at 8B, 95.0 -> 127.2 at 16B), at
; 64B (73.7 -> 104.5), and at n=40. It wins only for 24-32
; byte elements at len >= 1024, where the fresh buffer's
; alloc/copy/free dominates (100k random: 115.7 -> 97.7 ms
; at 24B, 133.5 -> 102.0 at 32B, persisting over 200 rounds
; in one process). Outside that window: permute into a
; fresh exact buffer (sequential writes, independent source
; loads), cap = len, old buffer freed. No allocation runs
; during the cycle permute, so no GC cycle can observe the
; transient duplicate elements.
define void @kat_llvm_vec_permute(ptr %v, ptr %idxs, i64 %size) noinline {
entry:
  %tmp = alloca i8, i64 %size
  %datap = getelementptr %kat.vec, ptr %v, i32 0, i32 0
  %data = load ptr, ptr %datap
  %lenp = getelementptr %kat.vec, ptr %v, i32 0, i32 1
  %len = load i64, ptr %lenp
  %lo = icmp sge i64 %size, 24
  %hi = icmp sle i64 %size, 32
  %window = and i1 %lo, %hi
  %big = icmp sge i64 %len, 1024
  %usecycle = and i1 %window, %big
  br i1 %usecycle, label %outer, label %fresh.init
fresh.init:
  %bytes = mul i64 %len, %size
  %nd = call ptr @kat_gc_malloc(i64 %bytes)
  %null = icmp eq ptr %nd, null
  br i1 %null, label %oom, label %fresh.loop
oom:
  call void @kat_llvm_panic(ptr @.kat.msg.oom)
  unreachable
fresh.loop:
  %fi = phi i64 [0, %fresh.init], [%fi2, %fresh.body]
  %fgo = icmp slt i64 %fi, %len
  br i1 %fgo, label %fresh.body, label %fresh.done
fresh.body:
  %fip = getelementptr i64, ptr %idxs, i64 %fi
  %fsrc = load i64, ptr %fip
  %fsoff = mul i64 %fsrc, %size
  %fsptr = getelementptr i8, ptr %data, i64 %fsoff
  %fdoff = mul i64 %fi, %size
  %fdptr = getelementptr i8, ptr %nd, i64 %fdoff
  call ptr @memcpy(ptr %fdptr, ptr %fsptr, i64 %size)
  %fi2 = add i64 %fi, 1
  br label %fresh.loop
fresh.done:
  store ptr %nd, ptr %datap
  %capp = getelementptr %kat.vec, ptr %v, i32 0, i32 2
  store i64 %len, ptr %capp
  call void @kat_gc_free(ptr %data)
  ret void
outer:
  %i = phi i64 [0, %entry], [%i2, %next]
  %go = icmp slt i64 %i, %len
  br i1 %go, label %check, label %cap
check:
  %ip = getelementptr i64, ptr %idxs, i64 %i
  %src0 = load i64, ptr %ip
  %visited = icmp slt i64 %src0, 0
  %fixed = icmp eq i64 %src0, %i
  %skip = or i1 %visited, %fixed
  br i1 %skip, label %next, label %cycle.init
cycle.init:
  %ioff = mul i64 %i, %size
  %a = getelementptr i8, ptr %data, i64 %ioff
  call ptr @memcpy(ptr %tmp, ptr %a, i64 %size)
  br label %cycle
cycle:
  %j = phi i64 [%i, %cycle.init], [%src, %cycle.body]
  %jp = getelementptr i64, ptr %idxs, i64 %j
  %src = load i64, ptr %jp
  store i64 -1, ptr %jp
  %close = icmp eq i64 %src, %i
  br i1 %close, label %cycle.close, label %cycle.body
cycle.body:
  %joff = mul i64 %j, %size
  %dst = getelementptr i8, ptr %data, i64 %joff
  %soff = mul i64 %src, %size
  %sptr = getelementptr i8, ptr %data, i64 %soff
  call ptr @memcpy(ptr %dst, ptr %sptr, i64 %size)
  br label %cycle
cycle.close:
  %joff2 = mul i64 %j, %size
  %dst2 = getelementptr i8, ptr %data, i64 %joff2
  call ptr @memcpy(ptr %dst2, ptr %tmp, i64 %size)
  br label %next
next:
  %i2 = add i64 %i, 1
  br label %outer
cap:
  call void @kat_llvm_vec_cap_len(ptr %v, i64 %size)
  ret void
}

; Slice 47: rotate by triple reversal like C; n wraps modulo
; len (negative rotates the other way), right=1 mirrors.
; Perf (2026-12-24): small-side rotate via memmove.
; Triple reversal does ~len swaps (2x a reverse) with
; both-ends access; when the smaller side is <= 64 KiB,
; one sequential memmove of the rest plus two tmp copies
; (stack tmp <= 8 KiB, registered heap tmp above that,
; freed before return so allocLive balances) moves the
; same bytes in order: rotateLeft/Right(1) on 100k i64
; 9.4 -> 4.5 ms, Pair 26.0 -> 7.7 ms. No allocation runs
; while elements are duplicated into the tmp, so no GC
; cycle can observe the duplication. This lives out of
; line and vec_rotate only branches to it: inlining the
; memmove paths into vec_rotate stopped it inlining into
; callers, %size stopped being a call-site constant, and
; large-k triple reversal regressed 6.8 -> 17.1 ms
; (runtime-size memcpy swaps; an out-of-line reversal
; loop with runtime bounds does not vectorize either).
define void @kat_llvm_vec_rotate_small(ptr %data, i64 %len, i64 %k, i64 %size) noinline {
entry:
  %r = sub i64 %len, %k
  %kmin = icmp ule i64 %k, %r
  %kb = mul i64 %k, %size
  %rb = mul i64 %r, %size
  %minbytes = select i1 %kmin, i64 %kb, i64 %rb
  %stackfits = icmp ule i64 %minbytes, 8192
  br i1 %kmin, label %left.pick, label %right.pick
left.pick:
  br i1 %stackfits, label %left.stack, label %left.heap
left.stack:
  %tmp = alloca i8, i64 %kb
  call ptr @memcpy(ptr %tmp, ptr %data, i64 %kb)
  %restb = mul i64 %r, %size
  %src = getelementptr i8, ptr %data, i64 %kb
  call ptr @memmove(ptr %data, ptr %src, i64 %restb)
  %dst = getelementptr i8, ptr %data, i64 %restb
  call ptr @memcpy(ptr %dst, ptr %tmp, i64 %kb)
  ret void
left.heap:
  %htmp = call ptr @kat_gc_malloc(i64 %kb)
  %hnull = icmp eq ptr %htmp, null
  br i1 %hnull, label %oom, label %left.heap.copy
left.heap.copy:
  call ptr @memcpy(ptr %htmp, ptr %data, i64 %kb)
  %hrestb = mul i64 %r, %size
  %hsrc = getelementptr i8, ptr %data, i64 %kb
  call ptr @memmove(ptr %data, ptr %hsrc, i64 %hrestb)
  %hdst = getelementptr i8, ptr %data, i64 %hrestb
  call ptr @memcpy(ptr %hdst, ptr %htmp, i64 %kb)
  call void @kat_gc_free(ptr %htmp)
  ret void
right.pick:
  br i1 %stackfits, label %right.stack, label %right.heap
right.stack:
  %rtmp = alloca i8, i64 %rb
  %rkeep = mul i64 %k, %size
  %rsrc = getelementptr i8, ptr %data, i64 %rkeep
  call ptr @memcpy(ptr %rtmp, ptr %rsrc, i64 %rb)
  %rdst = getelementptr i8, ptr %data, i64 %rb
  call ptr @memmove(ptr %rdst, ptr %data, i64 %rkeep)
  call ptr @memcpy(ptr %data, ptr %rtmp, i64 %rb)
  ret void
right.heap:
  %hrtmp = call ptr @kat_gc_malloc(i64 %rb)
  %hrnull = icmp eq ptr %hrtmp, null
  br i1 %hrnull, label %oom, label %right.heap.copy
right.heap.copy:
  %hrkeep = mul i64 %k, %size
  %hrsrc = getelementptr i8, ptr %data, i64 %hrkeep
  call ptr @memcpy(ptr %hrtmp, ptr %hrsrc, i64 %rb)
  %hrdst = getelementptr i8, ptr %data, i64 %rb
  call ptr @memmove(ptr %hrdst, ptr %data, i64 %hrkeep)
  call ptr @memcpy(ptr %data, ptr %hrtmp, i64 %rb)
  call void @kat_gc_free(ptr %hrtmp)
  ret void
oom:
  call void @kat_llvm_panic(ptr @.kat.msg.oom)
  unreachable
}

define void @kat_llvm_vec_rotate(ptr %v, i64 %n, i64 %size, i64 %right) {
entry:
  %tmp = alloca i8, i64 %size
  %datap = getelementptr %kat.vec, ptr %v, i32 0, i32 0
  %data = load ptr, ptr %datap
  %lenp = getelementptr %kat.vec, ptr %v, i32 0, i32 1
  %len = load i64, ptr %lenp
  %small = icmp slt i64 %len, 2
  br i1 %small, label %done, label %norm
norm:
  %k0 = srem i64 %n, %len
  %neg = icmp slt i64 %k0, 0
  %k1 = add i64 %k0, %len
  %k2 = select i1 %neg, i64 %k1, i64 %k0
  %isright = icmp ne i64 %right, 0
  %nonzero = icmp ne i64 %k2, 0
  %flip = and i1 %isright, %nonzero
  %kflip = sub i64 %len, %k2
  %k = select i1 %flip, i64 %kflip, i64 %k2
  %zero = icmp eq i64 %k, 0
  br i1 %zero, label %done, label %pick
pick:
  %r = sub i64 %len, %k
  %kmin = icmp ule i64 %k, %r
  %minside = select i1 %kmin, i64 %k, i64 %r
  %maxk = udiv i64 65536, %size
  %smallside = icmp ule i64 %minside, %maxk
  br i1 %smallside, label %small.call, label %rev1.init
small.call:
  call void @kat_llvm_vec_rotate_small(ptr %data, i64 %len, i64 %k, i64 %size)
  br label %done
rev1.init:
  %jstart1 = sub i64 %k, 1
  br label %rev1.loop
rev1.loop:
  %i1 = phi i64 [0, %rev1.init], [%i1b, %rev1.body]
  %j1 = phi i64 [%jstart1, %rev1.init], [%j1b, %rev1.body]
  %go1 = icmp slt i64 %i1, %j1
  br i1 %go1, label %rev1.body, label %rev2.init
rev1.body:
  %ioff1 = mul i64 %i1, %size
  %a1 = getelementptr i8, ptr %data, i64 %ioff1
  %joff1 = mul i64 %j1, %size
  %b1 = getelementptr i8, ptr %data, i64 %joff1
  call ptr @memcpy(ptr %tmp, ptr %a1, i64 %size)
  call ptr @memcpy(ptr %a1, ptr %b1, i64 %size)
  call ptr @memcpy(ptr %b1, ptr %tmp, i64 %size)
  %i1b = add i64 %i1, 1
  %j1b = sub i64 %j1, 1
  br label %rev1.loop
rev2.init:
  %jstart2 = sub i64 %len, 1
  br label %rev2.loop
rev2.loop:
  %i2 = phi i64 [%k, %rev2.init], [%i2b, %rev2.body]
  %j2 = phi i64 [%jstart2, %rev2.init], [%j2b, %rev2.body]
  %go2 = icmp slt i64 %i2, %j2
  br i1 %go2, label %rev2.body, label %rev3.init
rev2.body:
  %ioff2 = mul i64 %i2, %size
  %a2 = getelementptr i8, ptr %data, i64 %ioff2
  %joff2 = mul i64 %j2, %size
  %b2 = getelementptr i8, ptr %data, i64 %joff2
  call ptr @memcpy(ptr %tmp, ptr %a2, i64 %size)
  call ptr @memcpy(ptr %a2, ptr %b2, i64 %size)
  call ptr @memcpy(ptr %b2, ptr %tmp, i64 %size)
  %i2b = add i64 %i2, 1
  %j2b = sub i64 %j2, 1
  br label %rev2.loop
rev3.init:
  %jstart3 = sub i64 %len, 1
  br label %rev3.loop
rev3.loop:
  %i3 = phi i64 [0, %rev3.init], [%i3b, %rev3.body]
  %j3 = phi i64 [%jstart3, %rev3.init], [%j3b, %rev3.body]
  %go3 = icmp slt i64 %i3, %j3
  br i1 %go3, label %rev3.body, label %done
rev3.body:
  %ioff3 = mul i64 %i3, %size
  %a3 = getelementptr i8, ptr %data, i64 %ioff3
  %joff3 = mul i64 %j3, %size
  %b3 = getelementptr i8, ptr %data, i64 %joff3
  call ptr @memcpy(ptr %tmp, ptr %a3, i64 %size)
  call ptr @memcpy(ptr %a3, ptr %b3, i64 %size)
  call ptr @memcpy(ptr %b3, ptr %tmp, i64 %size)
  %i3b = add i64 %i3, 1
  %j3b = sub i64 %j3, 1
  br label %rev3.loop
done:
  ret void
}

; Slice 47: Fisher-Yates like C, randomI64(0, i) per step.
; Perf (2026-12-24): the draw is inlined specialized for
; lo = 0 -- seed check hoisted before the loop (only when
; len > 1, so empty/singleton shuffles still never seed,
; exactly as before) -- and span = i + 1 <= 2^31 takes a
; single-rand multiply-high draw, j = (r1 * span) >> 31,
; instead of 2x rand() + urem. Measured: inlining alone
; and mulhu alone were both ~neutral (glibc rand() at
; ~25 ns/call is the cost), halving the rand() calls is
; the win. Larger spans keep 2 draws + mulhu(r << 1,
; span) (r << 1 because rand() is 31-bit, r < 2^63).
; kat_llvm_random_i64 uses the same draw. Seed is still
; time^pid, no deterministic sequence is promised, bias
; < span / 2^31 on the fast path. Swap stays three
; memcpy: element size is a call-site constant and
; 8/16/24-byte shuffles measured identical.
define void @kat_llvm_vec_shuffle(ptr %v, i64 %size) {
entry:
  %tmp = alloca i8, i64 %size
  %datap = getelementptr %kat.vec, ptr %v, i32 0, i32 0
  %data = load ptr, ptr %datap
  %lenp = getelementptr %kat.vec, ptr %v, i32 0, i32 1
  %len = load i64, ptr %lenp
  %start = sub i64 %len, 1
  %go0 = icmp sgt i64 %start, 0
  br i1 %go0, label %seed.check, label %done
seed.check:
  %seeded = load i64, ptr @kat_llvm_rand_seeded
  %isseeded = icmp ne i64 %seeded, 0
  br i1 %isseeded, label %loop, label %seed
seed:
  store i64 1, ptr @kat_llvm_rand_seeded
  %now = call i64 @kat_llvm_now_ms()
  %pid = call i64 @kat_llvm_pid()
  %mix = xor i64 %now, %pid
  %seedv = trunc i64 %mix to i32
  call void @srand(i32 %seedv)
  br label %loop
loop:
  %i = phi i64 [%start, %seed.check], [%start, %seed],
    [%i2, %swap]
  %go = icmp sgt i64 %i, 0
  br i1 %go, label %body, label %done
body:
  %span = add i64 %i, 1
  %small = icmp ule i64 %span, 2147483648
  br i1 %small, label %draw.small, label %draw.big
draw.small:
  ; One 31-bit rand() is enough entropy for span <= 2^31:
  ; j = (r1 * span) >> 31 uses the high bits, bias
  ; < span / 2^31. glibc rand() (~25 ns, locked) was the
  ; shuffle cost, not the divide.
  %sr1 = call i32 @rand()
  %sra = zext i32 %sr1 to i64
  %sprod = mul i64 %sra, %span
  %sj = lshr i64 %sprod, 31
  br label %swap
draw.big:
  %r1 = call i32 @rand()
  %r2 = call i32 @rand()
  %ra = zext i32 %r1 to i64
  %rb = zext i32 %r2 to i64
  %rash = shl i64 %ra, 32
  %r = or i64 %rash, %rb
  %rsh = shl i64 %r, 1
  %r128 = zext i64 %rsh to i128
  %span128 = zext i64 %span to i128
  %prod = mul i128 %r128, %span128
  %hi128 = lshr i128 %prod, 64
  %bj = trunc i128 %hi128 to i64
  br label %swap
swap:
  %j = phi i64 [%sj, %draw.small], [%bj, %draw.big]
  %ioff = mul i64 %i, %size
  %a = getelementptr i8, ptr %data, i64 %ioff
  %joff = mul i64 %j, %size
  %b = getelementptr i8, ptr %data, i64 %joff
  call ptr @memcpy(ptr %tmp, ptr %a, i64 %size)
  call ptr @memcpy(ptr %a, ptr %b, i64 %size)
  call ptr @memcpy(ptr %b, ptr %tmp, i64 %size)
  %i2 = sub i64 %i, 1
  br label %loop
done:
  ret void
}

define i32 @kat_llvm_cmp_i64(ptr %a, ptr %b) {
entry:
  %x = load i64, ptr %a
  %y = load i64, ptr %b
  %gt = icmp sgt i64 %x, %y
  %lt = icmp slt i64 %x, %y
  %g = zext i1 %gt to i32
  %l = zext i1 %lt to i32
  %r = sub i32 %g, %l
  ret i32 %r
}

define i32 @kat_llvm_cmp_f64(ptr %a, ptr %b) {
entry:
  %x = load double, ptr %a
  %y = load double, ptr %b
  ; Slice 51: total order, NaN greatest (like C99 cmp).
  %xn = fcmp uno double %x, %x
  %yn = fcmp uno double %y, %y
  %gt0 = fcmp ogt double %x, %y
  %lt0 = fcmp olt double %x, %y
  %ynot = xor i1 %yn, true
  %xnot = xor i1 %xn, true
  %gtn = and i1 %xn, %ynot
  %ltn = and i1 %yn, %xnot
  %gt = or i1 %gt0, %gtn
  %lt = or i1 %lt0, %ltn
  %g = zext i1 %gt to i32
  %l = zext i1 %lt to i32
  %r = sub i32 %g, %l
  ret i32 %r
}

define i32 @kat_llvm_cmp_bool(ptr %a, ptr %b) {
entry:
  %x = load i1, ptr %a
  %y = load i1, ptr %b
  %xi = zext i1 %x to i32
  %yi = zext i1 %y to i32
  %r = sub i32 %xi, %yi
  ret i32 %r
}

define i32 @kat_llvm_cmp_str(ptr %a, ptr %b) {
entry:
  %x = load ptr, ptr %a
  %y = load ptr, ptr %b
  %r = call i32 @strcmp(ptr %x, ptr %y)
  ret i32 %r
}

define ptr @kat_llvm_vec_join(ptr %v, ptr %sep) {
entry:
  %datap = getelementptr %kat.vec, ptr %v, i32 0, i32 0
  %data = load ptr, ptr %datap
  %lenp = getelementptr %kat.vec, ptr %v, i32 0, i32 1
  %len = load i64, ptr %lenp
  %seplen = call i64 @strlen(ptr %sep)
  br label %measure
measure:
  %i = phi i64 [0, %entry], [%i2, %measure.body]
  %total = phi i64 [0, %entry], [%total2, %measure.body]
  %go = icmp slt i64 %i, %len
  br i1 %go, label %measure.body, label %alloc
measure.body:
  %ep = getelementptr ptr, ptr %data, i64 %i
  %elem = load ptr, ptr %ep
  %elen = call i64 @strlen(ptr %elem)
  %with.sep = add i64 %total, %seplen
  %first = icmp eq i64 %i, 0
  %base = select i1 %first, i64 %total, i64 %with.sep
  %total2 = add i64 %base, %elen
  %i2 = add i64 %i, 1
  br label %measure
alloc:
  %cap = add i64 %total, 1
  %buf = call ptr @kat_gc_malloc(i64 %cap)
  %null = icmp eq ptr %buf, null
  br i1 %null, label %oom, label %copy.init
oom:
  call void @kat_llvm_panic(ptr @.kat.msg.oom)
  unreachable
copy.init:
  br label %copy
copy:
  %j = phi i64 [0, %copy.init], [%j2, %copy.body]
  %dst = phi ptr [%buf, %copy.init], [%dst2, %copy.body]
  %go2 = icmp slt i64 %j, %len
  br i1 %go2, label %copy.body, label %done
copy.body:
  %ep2 = getelementptr ptr, ptr %data, i64 %j
  %elem2 = load ptr, ptr %ep2
  %first2 = icmp eq i64 %j, 0
  %sepn = select i1 %first2, i64 0, i64 %seplen
  call ptr @memcpy(ptr %dst, ptr %sep, i64 %sepn)
  %dst.sep = getelementptr i8, ptr %dst, i64 %sepn
  %dst2 = call ptr @stpcpy(ptr %dst.sep, ptr %elem2)
  %j2 = add i64 %j, 1
  br label %copy
done:
  store i8 0, ptr %dst
  ret ptr %buf
}

; Native stdlib core (slice 13): args/env/file/time/string,
; mirroring the C runtime's kat_os_* semantics exactly (same
; clamping, saturation, UTF-8 snapping, panic texts). libc is
; called directly; buffers leak like slice 1-12 strings.
@stdin = external global ptr
@kat_llvm_argc = global i64 0
@kat_llvm_argv = global ptr null
@kat_llvm_rand_seeded = global i64 0

declare ptr @getenv(ptr)
declare i32 @setenv(ptr, ptr, i32)
declare ptr @getcwd(ptr, i64)
declare i32 @getpid()
declare i32 @system(ptr)
declare ptr @fopen(ptr, ptr)
declare i32 @fclose(ptr)
declare i32 @fseek(ptr, i64, i32)
declare i64 @ftell(ptr)
declare i64 @fread(ptr, i64, i64, ptr)
declare i64 @fwrite(ptr, i64, i64, ptr)
declare i32 @remove(ptr)
declare i32 @fgetc(ptr)
declare i32 @clock_gettime(i32, ptr)
declare void @srand(i32)
declare i32 @rand()
declare ptr @strstr(ptr, ptr)
declare i32 @strncmp(ptr, ptr, i64)
declare double @strtod(ptr, ptr)
declare ptr @localtime_r(ptr, ptr)

@.kat.str.empty = private unnamed_addr constant [1 x i8] c"\00"
@.kat.str.linux = private unnamed_addr constant [6 x i8] c"linux\00"
@.kat.str.rb = private unnamed_addr constant [3 x i8] c"rb\00"
@.kat.str.wb = private unnamed_addr constant [3 x i8] c"wb\00"
@.kat.str.ab = private unnamed_addr constant [3 x i8] c"ab\00"
@.kat.fmt.date = private unnamed_addr constant [15 x i8] c"%04d-%02d-%02d\00"
@.kat.fmt.time = private unnamed_addr constant [15 x i8] c"%02d:%02d:%02d\00"
@.kat.msg.replacelarge = private unnamed_addr constant [25 x i8] c"replace result too large\00"
@.kat.msg.repeatlarge = private unnamed_addr constant [24 x i8] c"repeat result too large\00"
@.kat.msg.padlarge = private unnamed_addr constant [21 x i8] c"pad result too large\00"

define i64 @kat_llvm_arg_count() {
entry:
  %n = load i64, ptr @kat_llvm_argc
  ret i64 %n
}

define ptr @kat_llvm_arg(i64 %i) {
entry:
  %argc = load i64, ptr @kat_llvm_argc
  %argv = load ptr, ptr @kat_llvm_argv
  %neg = icmp slt i64 %i, 0
  %big = icmp sge i64 %i, %argc
  %null = icmp eq ptr %argv, null
  %bad1 = or i1 %neg, %big
  %bad = or i1 %bad1, %null
  br i1 %bad, label %empty, label %ok
empty:
  ret ptr @.kat.str.empty
ok:
  %slot = getelementptr ptr, ptr %argv, i64 %i
  %v = load ptr, ptr %slot
  ret ptr %v
}

define ptr @kat_llvm_env_get(ptr %n) {
entry:
  %v = call ptr @getenv(ptr %n)
  ret ptr %v
}

define i1 @kat_llvm_env_has(ptr %n) {
entry:
  %v = call ptr @getenv(ptr %n)
  %has = icmp ne ptr %v, null
  ret i1 %has
}

define i1 @kat_llvm_env_set(ptr %n, ptr %v) {
entry:
  %r = call i32 @setenv(ptr %n, ptr %v, i32 1)
  %ok = icmp eq i32 %r, 0
  ret i1 %ok
}

define ptr @kat_llvm_cwd() {
entry:
  %buf = call ptr @kat_gc_malloc(i64 4096)
  %r = call ptr @getcwd(ptr %buf, i64 4096)
  %null = icmp eq ptr %r, null
  %out = select i1 %null, ptr @.kat.str.empty, ptr %buf
  ret ptr %out
}

define i64 @kat_llvm_pid() {
entry:
  %p = call i32 @getpid()
  %v = sext i32 %p to i64
  ret i64 %v
}

define ptr @kat_llvm_os_name() {
entry:
  ret ptr @.kat.str.linux
}

define i64 @kat_llvm_exec(ptr %c) {
entry:
  %st = call i32 @system(ptr %c)
  %spawnfail = icmp eq i32 %st, -1
  br i1 %spawnfail, label %neg, label %decode
neg:
  ret i64 -1
decode:
  %low = and i32 %st, 127
  %exited = icmp eq i32 %low, 0
  br i1 %exited, label %exitcode, label %sigcheck
exitcode:
  %shifted = lshr i32 %st, 8
  %code = and i32 %shifted, 255
  %v = zext i32 %code to i64
  ret i64 %v
sigcheck:
  %stopped = icmp eq i32 %low, 127
  br i1 %stopped, label %neg, label %signal
signal:
  %sig = zext i32 %low to i64
  %r = add i64 128, %sig
  ret i64 %r
}

define ptr @kat_llvm_read_file(ptr %path) {
entry:
  %f = call ptr @fopen(ptr %path, ptr @.kat.str.rb)
  %null = icmp eq ptr %f, null
  br i1 %null, label %empty, label %seek
empty:
  ret ptr @.kat.str.empty
seek:
  call i32 @fseek(ptr %f, i64 0, i32 2)
  %n = call i64 @ftell(ptr %f)
  call i32 @fseek(ptr %f, i64 0, i32 0)
  %badn = icmp slt i64 %n, 0
  br i1 %badn, label %close.empty, label %read
close.empty:
  call i32 @fclose(ptr %f)
  ret ptr @.kat.str.empty
read:
  %cap = add i64 %n, 1
  %buf = call ptr @kat_gc_malloc(i64 %cap)
  %got = call i64 @fread(ptr %buf, i64 1, i64 %n, ptr %f)
  call i32 @fclose(ptr %f)
  %end = getelementptr i8, ptr %buf, i64 %got
  store i8 0, ptr %end
  ret ptr %buf
}

define i1 @kat_llvm_write_mode(ptr %path, ptr %data, ptr %mode) {
entry:
  %f = call ptr @fopen(ptr %path, ptr %mode)
  %null = icmp eq ptr %f, null
  br i1 %null, label %fail, label %write
fail:
  ret i1 false
write:
  %n = call i64 @strlen(ptr %data)
  %wrote = call i64 @fwrite(ptr %data, i64 1, i64 %n, ptr %f)
  %okw = icmp eq i64 %wrote, %n
  %closed = call i32 @fclose(ptr %f)
  %okc = icmp eq i32 %closed, 0
  %ok = and i1 %okc, %okw
  ret i1 %ok
}

define i1 @kat_llvm_write_file(ptr %p, ptr %d) {
entry:
  %r = call i1 @kat_llvm_write_mode(ptr %p, ptr %d, ptr @.kat.str.wb)
  ret i1 %r
}

define i1 @kat_llvm_append_file(ptr %p, ptr %d) {
entry:
  %r = call i1 @kat_llvm_write_mode(ptr %p, ptr %d, ptr @.kat.str.ab)
  ret i1 %r
}

define i1 @kat_llvm_file_exists(ptr %p) {
entry:
  %f = call ptr @fopen(ptr %p, ptr @.kat.str.rb)
  %null = icmp eq ptr %f, null
  br i1 %null, label %no, label %yes
no:
  ret i1 false
yes:
  call i32 @fclose(ptr %f)
  ret i1 true
}

define i1 @kat_llvm_delete_file(ptr %p) {
entry:
  %r = call i32 @remove(ptr %p)
  %ok = icmp eq i32 %r, 0
  ret i1 %ok
}

define ptr @kat_llvm_read_line() {
entry:
  %cap = alloca i64
  %len = alloca i64
  %buf = alloca ptr
  %out = load ptr, ptr @stdout
  call i32 @fflush(ptr %out)
  store i64 256, ptr %cap
  store i64 0, ptr %len
  %b0 = call ptr @kat_gc_malloc(i64 256)
  store ptr %b0, ptr %buf
  br label %loop
loop:
  %in = load ptr, ptr @stdin
  %ch = call i32 @fgetc(ptr %in)
  %eof = icmp eq i32 %ch, -1
  %nl = icmp eq i32 %ch, 10
  %done = or i1 %eof, %nl
  br i1 %done, label %finish, label %growcheck
growcheck:
  %l = load i64, ptr %len
  %c = load i64, ptr %cap
  %need = add i64 %l, 2
  %grow = icmp sgt i64 %need, %c
  br i1 %grow, label %growbuf, label %store
growbuf:
  %nc = mul i64 %c, 2
  store i64 %nc, ptr %cap
  %nb = call ptr @kat_gc_malloc(i64 %nc)
  %ob = load ptr, ptr %buf
  call ptr @memcpy(ptr %nb, ptr %ob, i64 %l)
  store ptr %nb, ptr %buf
  br label %store
store:
  %l2 = load i64, ptr %len
  %b2 = load ptr, ptr %buf
  %slot = getelementptr i8, ptr %b2, i64 %l2
  %byte = trunc i32 %ch to i8
  store i8 %byte, ptr %slot
  %l3 = add i64 %l2, 1
  store i64 %l3, ptr %len
  br label %loop
finish:
  %l4 = load i64, ptr %len
  %b4 = load ptr, ptr %buf
  %pos = icmp sgt i64 %l4, 0
  br i1 %pos, label %crcheck, label %term
crcheck:
  %lasti = sub i64 %l4, 1
  %lastp = getelementptr i8, ptr %b4, i64 %lasti
  %last = load i8, ptr %lastp
  %iscr = icmp eq i8 %last, 13
  br i1 %iscr, label %strip, label %term
strip:
  store i64 %lasti, ptr %len
  br label %term
term:
  %l5 = load i64, ptr %len
  %end = getelementptr i8, ptr %b4, i64 %l5
  store i8 0, ptr %end
  ret ptr %b4
}

define ptr @kat_llvm_input(ptr %prompt) {
entry:
  %out = load ptr, ptr @stdout
  call i32 @fputs(ptr %prompt, ptr %out)
  call i32 @fflush(ptr %out)
  %r = call ptr @kat_llvm_read_line()
  ret ptr %r
}

define ptr @kat_llvm_date_time_str(i64 %ms, i1 %date) {
entry:
  %t = alloca i64
  %tm = alloca i8, i64 128
  %sec = sdiv i64 %ms, 1000
  store i64 %sec, ptr %t
  call ptr @memset(ptr %tm, i32 0, i64 128)
  call ptr @localtime_r(ptr %t, ptr %tm)
  %buf = call ptr @kat_gc_malloc(i64 32)
  br i1 %date, label %datefmt, label %timefmt
datefmt:
  %yp = getelementptr i8, ptr %tm, i64 20
  %year = load i32, ptr %yp
  %y = add i32 %year, 1900
  %mp = getelementptr i8, ptr %tm, i64 16
  %mon = load i32, ptr %mp
  %m = add i32 %mon, 1
  %dp = getelementptr i8, ptr %tm, i64 12
  %day0 = load i32, ptr %dp
  %dayz = icmp eq i32 %day0, 0
  %day = select i1 %dayz, i32 1, i32 %day0
  call i32 (ptr, i64, ptr, ...) @snprintf(ptr %buf, i64 32, ptr @.kat.fmt.date, i32 %y, i32 %m, i32 %day)
  ret ptr %buf
timefmt:
  %hp = getelementptr i8, ptr %tm, i64 8
  %hour = load i32, ptr %hp
  %mip = getelementptr i8, ptr %tm, i64 4
  %min = load i32, ptr %mip
  %sp = getelementptr i8, ptr %tm, i64 0
  %s = load i32, ptr %sp
  call i32 (ptr, i64, ptr, ...) @snprintf(ptr %buf, i64 32, ptr @.kat.fmt.time, i32 %hour, i32 %min, i32 %s)
  ret ptr %buf
}

define ptr @kat_llvm_date_str(i64 %ms) {
entry:
  %r = call ptr @kat_llvm_date_time_str(i64 %ms, i1 true)
  ret ptr %r
}

define ptr @kat_llvm_time_str(i64 %ms) {
entry:
  %r = call ptr @kat_llvm_date_time_str(i64 %ms, i1 false)
  ret ptr %r
}

define i64 @kat_llvm_clock_ms(i32 %id) {
entry:
  %ts = alloca i64, i64 2
  call i32 @clock_gettime(i32 %id, ptr %ts)
  %sec = load i64, ptr %ts
  %nsp = getelementptr i64, ptr %ts, i64 1
  %ns = load i64, ptr %nsp
  %secms = mul i64 %sec, 1000
  %nsms = sdiv i64 %ns, 1000000
  %r = add i64 %secms, %nsms
  ret i64 %r
}

define i64 @kat_llvm_now_ms() {
entry:
  %r = call i64 @kat_llvm_clock_ms(i32 0)
  ret i64 %r
}

define i64 @kat_llvm_monotonic_ms() {
entry:
  %r = call i64 @kat_llvm_clock_ms(i32 1)
  ret i64 %r
}

define void @kat_llvm_sleep_ms(i64 %ms) {
entry:
  %pos = icmp sgt i64 %ms, 0
  br i1 %pos, label %sleep, label %done
sleep:
  %ts = alloca i64, i64 2
  %sec = sdiv i64 %ms, 1000
  store i64 %sec, ptr %ts
  %rem = srem i64 %ms, 1000
  %ns = mul i64 %rem, 1000000
  %nsp = getelementptr i64, ptr %ts, i64 1
  store i64 %ns, ptr %nsp
  call i32 @nanosleep(ptr %ts, ptr null)
  br label %done
done:
  ret void
}

define i64 @kat_llvm_random_i64(i64 %lo0, i64 %hi0) {
entry:
  %swap = icmp slt i64 %hi0, %lo0
  %lo = select i1 %swap, i64 %hi0, i64 %lo0
  %hi = select i1 %swap, i64 %lo0, i64 %hi0
  %seeded = load i64, ptr @kat_llvm_rand_seeded
  %isseeded = icmp ne i64 %seeded, 0
  br i1 %isseeded, label %draw, label %seed
seed:
  store i64 1, ptr @kat_llvm_rand_seeded
  %now = call i64 @kat_llvm_now_ms()
  %pid = call i64 @kat_llvm_pid()
  %mix = xor i64 %now, %pid
  %seedv = trunc i64 %mix to i32
  call void @srand(i32 %seedv)
  br label %draw
draw:
  %diff = sub i64 %hi, %lo
  %span = add i64 %diff, 1
  %full = icmp eq i64 %span, 0
  br i1 %full, label %draw.big, label %span.check
span.check:
  %small = icmp ule i64 %span, 2147483648
  br i1 %small, label %draw.small, label %draw.big
draw.small:
  ; Perf (2026-12-24): one 31-bit rand() for span
  ; <= 2^31, m = (r1 * span) >> 31 (high bits, bias
  ; < span / 2^31), same draw as vec_shuffle. glibc
  ; rand() was the cost; seed is time^pid and no
  ; deterministic sequence is promised.
  %sr1 = call i32 @rand()
  %sra = zext i32 %sr1 to i64
  %sprod = mul i64 %sra, %span
  %sm = lshr i64 %sprod, 31
  %sv = add i64 %lo, %sm
  ret i64 %sv
draw.big:
  %r1 = call i32 @rand()
  %r2 = call i32 @rand()
  %a = zext i32 %r1 to i64
  %b = zext i32 %r2 to i64
  %ash = shl i64 %a, 32
  %r = or i64 %ash, %b
  br i1 %full, label %fullrange, label %modrange
fullrange:
  %v = add i64 %lo, %r
  ret i64 %v
modrange:
  ; Lemire multiply-high instead of urem. r << 1 first:
  ; rand() is 31-bit so r < 2^63. m = mulhu(r << 1, span)
  ; is in [0, span) for every span >= 1, bias
  ; < span / 2^64 (below the old modulo bias).
  %rsh = shl i64 %r, 1
  %r128 = zext i64 %rsh to i128
  %span128 = zext i64 %span to i128
  %prod = mul i128 %r128, %span128
  %hi128 = lshr i128 %prod, 64
  %m = trunc i128 %hi128 to i64
  %v2 = add i64 %lo, %m
  ret i64 %v2
}

define i1 @kat_llvm_contains(ptr %s, ptr %sub) {
entry:
  %p = call ptr @strstr(ptr %s, ptr %sub)
  %found = icmp ne ptr %p, null
  ret i1 %found
}

define i64 @kat_llvm_index_of(ptr %s, ptr %sub) {
entry:
  %p = call ptr @strstr(ptr %s, ptr %sub)
  %null = icmp eq ptr %p, null
  br i1 %null, label %missing, label %found
missing:
  ret i64 -1
found:
  %pi = ptrtoint ptr %p to i64
  %si = ptrtoint ptr %s to i64
  %idx = sub i64 %pi, %si
  ret i64 %idx
}

; Perf (2026-12-24): early-mismatch startsWith. The old
; form strlen'd the whole prefix before strncmp could
; look at byte 0, so a 600 KB prefix differing at the
; first byte cost a 600 KB scan to answer false. A
; loop-free first-byte gate answers that case (and the
; empty prefix) inline; everything else keeps the old
; strlen+strncmp exactly, so the body stays inlinable
; and a loop-invariant prefix length still hoists.
; (Scalar-head and chunked variants were measured and
; rejected: the loop blocked inlining/LICM, +18% long
; match, +31%..3x on a 100-byte prefix; chunked
; strnlen/strncmp +31% long match.) Semantics: true
; iff every prefix byte matches (empty prefix true).
define i1 @kat_llvm_starts_with(ptr %s, ptr %pre) {
entry:
  %pb = load i8, ptr %pre
  %pend = icmp eq i8 %pb, 0
  br i1 %pend, label %yes, label %gate
gate:
  %sb = load i8, ptr %s
  %diff = icmp ne i8 %sb, %pb
  br i1 %diff, label %no, label %full
full:
  %n = call i64 @strlen(ptr %pre)
  %r = call i32 @strncmp(ptr %s, ptr %pre, i64 %n)
  %ok = icmp eq i32 %r, 0
  br i1 %ok, label %yes, label %no
yes:
  ret i1 true
no:
  ret i1 false
}

; Perf (2026-12-24): bounded endsWith. The old form
; strlen'd both strings then strcmp'd the tail, so
; endsWith(short, hugeSuffix) scanned the whole suffix
; to answer false and endsWith(huge, "") scanned the
; whole string to answer true. A first-byte gate
; answers the empty suffix inline; strnlen(suf, ls + 1)
; caps the suffix scan (a capped lf = ls + 1 still
; proves lf > ls, and lf <= ls is exact); strncmp with
; the known lf replaces strcmp (neither side has a NUL
; inside lf bytes, so the compares decide identically).
; Semantics: true iff s ends with every suffix byte
; (empty suffix true).
define i1 @kat_llvm_ends_with(ptr %s, ptr %suf) {
entry:
  %fb = load i8, ptr %suf
  %empty = icmp eq i8 %fb, 0
  br i1 %empty, label %yes, label %scan
scan:
  %ls = call i64 @strlen(ptr %s)
  %bound = add i64 %ls, 1
  %lf = call i64 @strnlen(ptr %suf, i64 %bound)
  %longer = icmp sgt i64 %lf, %ls
  br i1 %longer, label %no, label %cmp
cmp:
  %off = sub i64 %ls, %lf
  %tail = getelementptr i8, ptr %s, i64 %off
  %r = call i32 @strncmp(ptr %tail, ptr %suf, i64 %lf)
  %ok = icmp eq i32 %r, 0
  br i1 %ok, label %yes, label %no
yes:
  ret i1 true
no:
  ret i1 false
}

define i1 @kat_llvm_utf8_cont(i64 %c) {
entry:
  %m = and i64 %c, 192
  %is = icmp eq i64 %m, 128
  ret i1 %is
}

define i64 @kat_llvm_utf8_decode(ptr %s, i64 %ls, i64 %i, ptr %cpout) {
entry:
  %n = alloca i64
  %v = alloca i64
  %minv = alloca i64
  %p = getelementptr i8, ptr %s, i64 %i
  %cb = load i8, ptr %p
  %c = zext i8 %cb to i64
  %ascii = icmp ult i64 %c, 128
  br i1 %ascii, label %ascii.ret, label %lead
ascii.ret:
  store i64 %c, ptr %cpout
  ret i64 1
lead:
  %m2 = and i64 %c, 224
  %is2 = icmp eq i64 %m2, 192
  br i1 %is2, label %len2, label %check3
len2:
  store i64 2, ptr %n
  %v2 = and i64 %c, 31
  store i64 %v2, ptr %v
  store i64 128, ptr %minv
  br label %cont
check3:
  %m3 = and i64 %c, 240
  %is3 = icmp eq i64 %m3, 224
  br i1 %is3, label %len3, label %check4
len3:
  store i64 3, ptr %n
  %v3 = and i64 %c, 15
  store i64 %v3, ptr %v
  store i64 2048, ptr %minv
  br label %cont
check4:
  %m4 = and i64 %c, 248
  %is4 = icmp eq i64 %m4, 240
  br i1 %is4, label %len4, label %invalid
len4:
  store i64 4, ptr %n
  %v4 = and i64 %c, 7
  store i64 %v4, ptr %v
  store i64 65536, ptr %minv
  br label %cont
invalid:
  ret i64 0
cont:
  %nv = load i64, ptr %n
  %end = add i64 %i, %nv
  %trunc = icmp sgt i64 %end, %ls
  br i1 %trunc, label %invalid, label %loop.init
loop.init:
  %k = alloca i64
  store i64 1, ptr %k
  br label %loop
loop:
  %kv = load i64, ptr %k
  %nv2 = load i64, ptr %n
  %go = icmp slt i64 %kv, %nv2
  br i1 %go, label %body, label %validate
body:
  %idx = add i64 %i, %kv
  %pp = getelementptr i8, ptr %s, i64 %idx
  %ccb = load i8, ptr %pp
  %cc = zext i8 %ccb to i64
  %iscont = call i1 @kat_llvm_utf8_cont(i64 %cc)
  br i1 %iscont, label %accum, label %invalid
accum:
  %vv = load i64, ptr %v
  %sh = shl i64 %vv, 6
  %bits = and i64 %cc, 63
  %nv3 = or i64 %sh, %bits
  store i64 %nv3, ptr %v
  %kv2 = add i64 %kv, 1
  store i64 %kv2, ptr %k
  br label %loop
validate:
  %vf = load i64, ptr %v
  %minf = load i64, ptr %minv
  %overlong = icmp slt i64 %vf, %minf
  %toobig = icmp sgt i64 %vf, 1114111
  %surr.lo = icmp sge i64 %vf, 55296
  %surr.hi = icmp sle i64 %vf, 57343
  %surr = and i1 %surr.lo, %surr.hi
  %bad1 = or i1 %overlong, %toobig
  %bad = or i1 %bad1, %surr
  br i1 %bad, label %invalid, label %ok
ok:
  store i64 %vf, ptr %cpout
  %nret = load i64, ptr %n
  ret i64 %nret
}

define i64 @kat_llvm_utf8_encode(ptr %out, i64 %cp) {
entry:
  %b1 = icmp slt i64 %cp, 128
  br i1 %b1, label %enc1, label %check2
enc1:
  %c1 = trunc i64 %cp to i8
  store i8 %c1, ptr %out
  ret i64 1
check2:
  %b2 = icmp slt i64 %cp, 2048
  br i1 %b2, label %enc2, label %check3
enc2:
  %sh2 = lshr i64 %cp, 6
  %h2 = or i64 %sh2, 192
  %h2b = trunc i64 %h2 to i8
  store i8 %h2b, ptr %out
  %p2 = getelementptr i8, ptr %out, i64 1
  %t2 = and i64 %cp, 63
  %t2o = or i64 %t2, 128
  %t2b = trunc i64 %t2o to i8
  store i8 %t2b, ptr %p2
  ret i64 2
check3:
  %b3 = icmp slt i64 %cp, 65536
  br i1 %b3, label %enc3, label %enc4
enc3:
  %sh3 = lshr i64 %cp, 12
  %h3 = or i64 %sh3, 224
  %h3b = trunc i64 %h3 to i8
  store i8 %h3b, ptr %out
  %p3a = getelementptr i8, ptr %out, i64 1
  %sh3b = lshr i64 %cp, 6
  %t3a = and i64 %sh3b, 63
  %t3ao = or i64 %t3a, 128
  %t3ab = trunc i64 %t3ao to i8
  store i8 %t3ab, ptr %p3a
  %p3b = getelementptr i8, ptr %out, i64 2
  %t3b = and i64 %cp, 63
  %t3bo = or i64 %t3b, 128
  %t3bb = trunc i64 %t3bo to i8
  store i8 %t3bb, ptr %p3b
  ret i64 3
enc4:
  %sh4 = lshr i64 %cp, 18
  %h4 = or i64 %sh4, 240
  %h4b = trunc i64 %h4 to i8
  store i8 %h4b, ptr %out
  %p4a = getelementptr i8, ptr %out, i64 1
  %sh4b = lshr i64 %cp, 12
  %t4a = and i64 %sh4b, 63
  %t4ao = or i64 %t4a, 128
  %t4ab = trunc i64 %t4ao to i8
  store i8 %t4ab, ptr %p4a
  %p4b = getelementptr i8, ptr %out, i64 2
  %sh4c = lshr i64 %cp, 6
  %t4b = and i64 %sh4c, 63
  %t4bo = or i64 %t4b, 128
  %t4bb = trunc i64 %t4bo to i8
  store i8 %t4bb, ptr %p4b
  %p4c = getelementptr i8, ptr %out, i64 3
  %t4c = and i64 %cp, 63
  %t4co = or i64 %t4c, 128
  %t4cb = trunc i64 %t4co to i8
  store i8 %t4cb, ptr %p4c
  ret i64 4
}

define ptr @kat_llvm_chr(i64 %c) {
entry:
  %buf = call ptr @kat_gc_malloc(i64 5)
  %nonpos = icmp sle i64 %c, 0
  %toobig = icmp sgt i64 %c, 1114111
  %surr.lo = icmp sge i64 %c, 55296
  %surr.hi = icmp sle i64 %c, 57343
  %surr = and i1 %surr.lo, %surr.hi
  %bad1 = or i1 %nonpos, %toobig
  %bad = or i1 %bad1, %surr
  br i1 %bad, label %emptyret, label %enc
emptyret:
  store i8 0, ptr %buf
  ret ptr %buf
enc:
  %n = call i64 @kat_llvm_utf8_encode(ptr %buf, i64 %c)
  %end = getelementptr i8, ptr %buf, i64 %n
  store i8 0, ptr %end
  ret ptr %buf
}

; Perf (2026-12-24): bounded length scan. byteAt(big, 0)
; strlen'd the whole string just to decide i < ls. The
; bound is a FIXED 4096, not i + 1: a varying bound cannot
; hoist out of a caller loop (measured: tail-index loop
; 1.6 -> 275 ms when strnlen(s, i + 1) replaced the
; LICM-hoisted strlen), while strnlen(s, 4096) and strlen
; are both loop-invariant and hoist exactly as before.
; Negative i returns 0 unscanned. i < 4096: ls' =
; strnlen(s, 4096) is exact when ls < 4096 and 4096 > i
; when ls >= 4096, so i >= ls' decides identically.
; i >= 4096 keeps the full strlen (also covers INT64_MAX).
define i64 @kat_llvm_byte_at(ptr %s, i64 %i) {
entry:
  %neg = icmp slt i64 %i, 0
  br i1 %neg, label %zero, label %bound.check
bound.check:
  %small = icmp slt i64 %i, 4096
  br i1 %small, label %ls.bound, label %ls.full
ls.bound:
  %lsb = call i64 @strnlen(ptr %s, i64 4096)
  br label %ls.done
ls.full:
  %lsf = call i64 @strlen(ptr %s)
  br label %ls.done
ls.done:
  %ls = phi i64 [%lsb, %ls.bound], [%lsf, %ls.full]
  %big = icmp sge i64 %i, %ls
  br i1 %big, label %zero, label %ok
zero:
  ret i64 0
ok:
  %p = getelementptr i8, ptr %s, i64 %i
  %b = load i8, ptr %p
  %v = zext i8 %b to i64
  ret i64 %v
}

; Perf (2026-12-24): SWAR charCount. The old loop called
; kat_llvm_utf8_cont per byte (LLVM auto-vectorized it, so a
; plain 8-byte SWAR loop measured 2.3x SLOWER). Continuation
; bytes are 10xxxxxx, so in an 8-byte word the mask
; w & ~(w << 1) & 0x8080.. has 0x80 exactly at continuation
; bytes (bit 7 of w << 1 is the same byte's bit 6; the
; cross-byte bit lands at bit 0 and is masked out), and the
; word contributes 8 - popcount(mask) chars. The wide half
; processes four independent words per iteration (ILP; LLVM
; folds them to vpopcntq where available), then one word,
; then a scalar tail. Semantics unchanged: any byte that is
; not continuation-shaped counts as one char, invalid UTF-8
; included, no allocation.
define i64 @kat_llvm_char_count(ptr %s) {
entry:
  %ls = call i64 @strlen(ptr %s)
  %small = icmp ult i64 %ls, 32
  br i1 %small, label %scalar, label %wide.call
scalar:
  %siv = phi i64 [0, %entry], [%siv.next, %scalar.body]
  %snv = phi i64 [0, %entry], [%snv.next, %scalar.body]
  %sgo = icmp slt i64 %siv, %ls
  br i1 %sgo, label %scalar.body, label %scalar.done
scalar.body:
  %sp = getelementptr i8, ptr %s, i64 %siv
  %sb = load i8, ptr %sp
  %sc = zext i8 %sb to i64
  %scm = and i64 %sc, 192
  %scont = icmp eq i64 %scm, 128
  %sadd = select i1 %scont, i64 0, i64 1
  %snv.next = add i64 %snv, %sadd
  %siv.next = add i64 %siv, 1
  br label %scalar
scalar.done:
  ret i64 %snv
wide.call:
  %wr = call i64 @kat_llvm_char_count_wide(ptr %s, i64 %ls)
  ret i64 %wr
}

; Wide half of charCount (len >= 32), split out so the
; wrapper above stays small enough for LLVM to inline at
; call sites (the fused SWAR body stopped inlining and
; small-string calls regressed ~60%).
define i64 @kat_llvm_char_count_wide(ptr %s, i64 %ls) {
entry:
  br label %loop
loop:
  %iv = phi i64 [0, %entry], [%iv.wide, %wide], [%iv.next, %tail], [%iv.w32, %wide32]
  %nv = phi i64 [0, %entry], [%nv.wide, %wide], [%nv.next, %tail], [%nv.w32, %wide32]
  %remain = sub i64 %ls, %iv
  %w32.ok = icmp sge i64 %remain, 32
  br i1 %w32.ok, label %wide32, label %wide.check
wide32:
  %wp0 = getelementptr i8, ptr %s, i64 %iv
  %wp1 = getelementptr i8, ptr %wp0, i64 8
  %wp2 = getelementptr i8, ptr %wp0, i64 16
  %wp3 = getelementptr i8, ptr %wp0, i64 24
  %w0 = load i64, ptr %wp0, align 1
  %w1 = load i64, ptr %wp1, align 1
  %w2 = load i64, ptr %wp2, align 1
  %w3 = load i64, ptr %wp3, align 1
  %sh0 = shl i64 %w0, 1
  %sh1 = shl i64 %w1, 1
  %sh2 = shl i64 %w2, 1
  %sh3 = shl i64 %w3, 1
  %nsh0 = xor i64 %sh0, -1
  %nsh1 = xor i64 %sh1, -1
  %nsh2 = xor i64 %sh2, -1
  %nsh3 = xor i64 %sh3, -1
  %m00 = and i64 %w0, %nsh0
  %m01 = and i64 %w1, %nsh1
  %m02 = and i64 %w2, %nsh2
  %m03 = and i64 %w3, %nsh3
  %mask0 = and i64 %m00, -9187201950435737472
  %mask1 = and i64 %m01, -9187201950435737472
  %mask2 = and i64 %m02, -9187201950435737472
  %mask3 = and i64 %m03, -9187201950435737472
  %cont0 = call i64 @llvm.ctpop.i64(i64 %mask0)
  %cont1 = call i64 @llvm.ctpop.i64(i64 %mask1)
  %cont2 = call i64 @llvm.ctpop.i64(i64 %mask2)
  %cont3 = call i64 @llvm.ctpop.i64(i64 %mask3)
  %cs01 = add i64 %cont0, %cont1
  %cs23 = add i64 %cont2, %cont3
  %csum = add i64 %cs01, %cs23
  %chars32 = sub i64 32, %csum
  %nv.w32 = add i64 %nv, %chars32
  %iv.w32 = add i64 %iv, 32
  br label %loop
wide.check:
  %wide.ok = icmp sge i64 %remain, 8
  br i1 %wide.ok, label %wide, label %tail.check
wide:
  %wp = getelementptr i8, ptr %s, i64 %iv
  %w = load i64, ptr %wp, align 1
  %sh = shl i64 %w, 1
  %nsh = xor i64 %sh, -1
  %m0 = and i64 %w, %nsh
  %mask = and i64 %m0, -9187201950435737472
  %conts = call i64 @llvm.ctpop.i64(i64 %mask)
  %chars = sub i64 8, %conts
  %nv.wide = add i64 %nv, %chars
  %iv.wide = add i64 %iv, 8
  br label %loop
tail.check:
  %go = icmp slt i64 %iv, %ls
  br i1 %go, label %tail, label %done
tail:
  %p = getelementptr i8, ptr %s, i64 %iv
  %b = load i8, ptr %p
  %c = zext i8 %b to i64
  %cm = and i64 %c, 192
  %cont = icmp eq i64 %cm, 128
  %add = select i1 %cont, i64 0, i64 1
  %nv.next = add i64 %nv, %add
  %iv.next = add i64 %iv, 1
  br label %loop
done:
  ret i64 %nv
}

; Perf (2026-12-24): bounded length scan, fixed bound for
; the same hoisting reason as byteAt above. utf8_decode
; needs ls only for its truncation check i + n <= ls with
; n <= 4. Negative i returns -1 unscanned. i <= 4092:
; ls' = strnlen(s, 4096) is exact when ls < 4096 and caps
; at 4096 >= i + 4 when ls >= 4096, where every n <= 4
; passes truncation either way; the i >= ls' gate also
; decides identically (ls' > i exactly when ls > i).
; Larger i keeps the full strlen (covers INT64_MAX).
define i64 @kat_llvm_codepoint_at(ptr %s, i64 %i) {
entry:
  %cp = alloca i64
  %neg = icmp slt i64 %i, 0
  br i1 %neg, label %invalid, label %bound.check
bound.check:
  %small = icmp sle i64 %i, 4092
  br i1 %small, label %ls.bound, label %ls.full
ls.bound:
  %lsb = call i64 @strnlen(ptr %s, i64 4096)
  br label %ls.done
ls.full:
  %lsf = call i64 @strlen(ptr %s)
  br label %ls.done
ls.done:
  %ls = phi i64 [%lsb, %ls.bound], [%lsf, %ls.full]
  %big = icmp sge i64 %i, %ls
  br i1 %big, label %invalid, label %decode
invalid:
  ret i64 -1
decode:
  %w = call i64 @kat_llvm_utf8_decode(ptr %s, i64 %ls, i64 %i, ptr %cp)
  %isbad = icmp eq i64 %w, 0
  br i1 %isbad, label %invalid, label %ok
ok:
  %r = load i64, ptr %cp
  ret i64 %r
}

; Perf (2026-12-24): bounded length scan. substring(big, 0, 12)
; used to strlen the whole string. When len >= 0 and
; clampedStart + len + 1 cannot overflow, strnlen(s, end + 1)
; is enough: if the real length ls <= end it is exact, and if
; ls > end then ls' = end + 1 leaves every later decision
; unchanged (start < ls', room = len + 1 > len so len is not
; clamped, and the snap-end check still reads the real byte at
; end because end < ls). Negative len (means "to the end") and
; overflow-risk start/len keep the full strlen.
define ptr @kat_llvm_substring(ptr %s, i64 %start0, i64 %len0) {
entry:
  %start = alloca i64
  %len = alloca i64
  %neglen0 = icmp slt i64 %len0, 0
  %negstart0 = icmp slt i64 %start0, 0
  %startc = select i1 %negstart0, i64 0, i64 %start0
  %limit = sub i64 9223372036854775806, %len0
  %ovf = icmp sgt i64 %startc, %limit
  %full = or i1 %neglen0, %ovf
  br i1 %full, label %ls.full, label %ls.bound
ls.bound:
  %endb = add i64 %startc, %len0
  %bound = add i64 %endb, 1
  %lsb = call i64 @strnlen(ptr %s, i64 %bound)
  br label %ls.done
ls.full:
  %lsf = call i64 @strlen(ptr %s)
  br label %ls.done
ls.done:
  %ls = phi i64 [%lsb, %ls.bound], [%lsf, %ls.full]
  store i64 %start0, ptr %start
  %negstart = icmp slt i64 %start0, 0
  br i1 %negstart, label %clamp.lo, label %clamp.hi
clamp.lo:
  store i64 0, ptr %start
  br label %clamp.hi
clamp.hi:
  %sv = load i64, ptr %start
  %bigstart = icmp sgt i64 %sv, %ls
  br i1 %bigstart, label %clamp.hi.set, label %len.clamp
clamp.hi.set:
  store i64 %ls, ptr %start
  br label %len.clamp
len.clamp:
  %sv2 = load i64, ptr %start
  %room = sub i64 %ls, %sv2
  %neglen = icmp slt i64 %len0, 0
  %biglen = icmp sgt i64 %len0, %room
  %badlen = or i1 %neglen, %biglen
  %lv = select i1 %badlen, i64 %room, i64 %len0
  store i64 %lv, ptr %len
  %end = alloca i64
  %endv = add i64 %sv2, %lv
  store i64 %endv, ptr %end
  br label %snap.start
snap.start:
  %sv3 = load i64, ptr %start
  %ev = load i64, ptr %end
  %lt = icmp slt i64 %sv3, %ev
  br i1 %lt, label %snap.start.check, label %snap.end
snap.start.check:
  %p = getelementptr i8, ptr %s, i64 %sv3
  %b = load i8, ptr %p
  %c = zext i8 %b to i64
  %cont = call i1 @kat_llvm_utf8_cont(i64 %c)
  br i1 %cont, label %snap.start.step, label %snap.end
snap.start.step:
  %sv4 = add i64 %sv3, 1
  store i64 %sv4, ptr %start
  br label %snap.start
snap.end:
  %ev2 = load i64, ptr %end
  %sv5 = load i64, ptr %start
  %gt = icmp sgt i64 %ev2, %sv5
  %inrange = icmp slt i64 %ev2, %ls
  %both = and i1 %gt, %inrange
  br i1 %both, label %snap.end.check, label %copy
snap.end.check:
  %p2 = getelementptr i8, ptr %s, i64 %ev2
  %b2 = load i8, ptr %p2
  %c2 = zext i8 %b2 to i64
  %cont2 = call i1 @kat_llvm_utf8_cont(i64 %c2)
  br i1 %cont2, label %snap.end.step, label %copy
snap.end.step:
  %ev3 = sub i64 %ev2, 1
  store i64 %ev3, ptr %end
  br label %snap.end
copy:
  %sv6 = load i64, ptr %start
  %ev4 = load i64, ptr %end
  %n = sub i64 %ev4, %sv6
  %cap = add i64 %n, 1
  %buf = call ptr @kat_gc_malloc(i64 %cap)
  %src = getelementptr i8, ptr %s, i64 %sv6
  call ptr @memcpy(ptr %buf, ptr %src, i64 %n)
  %dst = getelementptr i8, ptr %buf, i64 %n
  store i8 0, ptr %dst
  ret ptr %buf
}

define i64 @kat_llvm_case_map(i64 %cp, i1 %up) {
entry:
  %r = alloca i64
  store i64 %cp, ptr %r
  br i1 %up, label %up.ascii, label %down.ascii
up.ascii:
  %a1 = icmp sge i64 %cp, 97
  %a2 = icmp sle i64 %cp, 122
  %a = and i1 %a1, %a2
  br i1 %a, label %sub32, label %up.latin
up.latin:
  %b1 = icmp sge i64 %cp, 224
  %b2 = icmp sle i64 %cp, 254
  %b3 = icmp ne i64 %cp, 247
  %b12 = and i1 %b1, %b2
  %b = and i1 %b12, %b3
  br i1 %b, label %sub32, label %up.y
up.y:
  %c = icmp eq i64 %cp, 255
  br i1 %c, label %to376, label %up.greek1
up.greek1:
  %d1 = icmp sge i64 %cp, 945
  %d2 = icmp sle i64 %cp, 961
  %d = and i1 %d1, %d2
  br i1 %d, label %sub32, label %up.greek2
up.greek2:
  %e1 = icmp sge i64 %cp, 963
  %e2 = icmp sle i64 %cp, 971
  %e = and i1 %e1, %e2
  br i1 %e, label %sub32, label %up.sigma
up.sigma:
  %f = icmp eq i64 %cp, 962
  br i1 %f, label %to931, label %up.cyr1
up.cyr1:
  %g1 = icmp sge i64 %cp, 1072
  %g2 = icmp sle i64 %cp, 1103
  %g = and i1 %g1, %g2
  br i1 %g, label %sub32, label %up.cyr2
up.cyr2:
  %h1 = icmp sge i64 %cp, 1104
  %h2 = icmp sle i64 %cp, 1119
  %h = and i1 %h1, %h2
  br i1 %h, label %sub80, label %done
down.ascii:
  %i1 = icmp sge i64 %cp, 65
  %i2 = icmp sle i64 %cp, 90
  %i = and i1 %i1, %i2
  br i1 %i, label %add32, label %down.latin
down.latin:
  %j1 = icmp sge i64 %cp, 192
  %j2 = icmp sle i64 %cp, 222
  %j3 = icmp ne i64 %cp, 215
  %j12 = and i1 %j1, %j2
  %j = and i1 %j12, %j3
  br i1 %j, label %add32, label %down.y
down.y:
  %k = icmp eq i64 %cp, 376
  br i1 %k, label %to255, label %down.greek1
down.greek1:
  %l1 = icmp sge i64 %cp, 913
  %l2 = icmp sle i64 %cp, 929
  %l = and i1 %l1, %l2
  br i1 %l, label %add32, label %down.greek2
down.greek2:
  %m1 = icmp sge i64 %cp, 931
  %m2 = icmp sle i64 %cp, 939
  %m = and i1 %m1, %m2
  br i1 %m, label %add32, label %down.cyr1
down.cyr1:
  %o1 = icmp sge i64 %cp, 1040
  %o2 = icmp sle i64 %cp, 1071
  %o = and i1 %o1, %o2
  br i1 %o, label %add32, label %down.cyr2
down.cyr2:
  %q1 = icmp sge i64 %cp, 1024
  %q2 = icmp sle i64 %cp, 1039
  %q = and i1 %q1, %q2
  br i1 %q, label %add80, label %done
sub32:
  %v1 = sub i64 %cp, 32
  store i64 %v1, ptr %r
  br label %done
add32:
  %v2 = add i64 %cp, 32
  store i64 %v2, ptr %r
  br label %done
sub80:
  %v3 = sub i64 %cp, 80
  store i64 %v3, ptr %r
  br label %done
add80:
  %v4 = add i64 %cp, 80
  store i64 %v4, ptr %r
  br label %done
to376:
  store i64 376, ptr %r
  br label %done
to931:
  store i64 931, ptr %r
  br label %done
to255:
  store i64 255, ptr %r
  br label %done
done:
  %out = load i64, ptr %r
  ret i64 %out
}

define ptr @kat_llvm_case(ptr %s, i1 %up) {
entry:
  %n = call i64 @strlen(ptr %s)
  %cap = add i64 %n, 1
  %buf = call ptr @kat_gc_malloc(i64 %cap)
  call ptr @memcpy(ptr %buf, ptr %s, i64 %cap)
  %cp = alloca i64
  %base = select i1 %up, i64 97, i64 65
  %delta = select i1 %up, i64 -32, i64 32
  %wbase = select i1 %up, i64 7016996765293437281, i64 4702111234474983745
  %wbeyond = select i1 %up, i64 8897841259083430779, i64 6582955728264977243
  br label %ascii
ascii:
  %iv = phi i64 [0, %entry], [%iv.next, %flip], [%iv.skip, %skip], [%iv.adv, %advance], [%iv.wide, %wide]
  %go = icmp slt i64 %iv, %n
  br i1 %go, label %wide.check, label %done
wide.check:
  %remain = sub i64 %n, %iv
  %wide.ok = icmp sge i64 %remain, 8
  br i1 %wide.ok, label %wide.load, label %ascii.body
wide.load:
  %wp = getelementptr i8, ptr %buf, i64 %iv
  %w0 = load i64, ptr %wp, align 1
  %hi.bits = and i64 %w0, -9187201950435737472
  %any.hi = icmp ne i64 %hi.bits, 0
  br i1 %any.hi, label %ascii.body, label %wide
wide:
  %w.or = or i64 %w0, -9187201950435737472
  %ge.base = sub i64 %w.or, %wbase
  %ge.beyond = sub i64 %w.or, %wbeyond
  %in.hi = and i64 %ge.base, -9187201950435737472
  %beyond.hi = and i64 %ge.beyond, -9187201950435737472
  %not.beyond = xor i64 %beyond.hi, -9187201950435737472
  %mask.hi = and i64 %in.hi, %not.beyond
  %flip.mask = lshr i64 %mask.hi, 2
  %w1 = xor i64 %w0, %flip.mask
  store i64 %w1, ptr %wp, align 1
  %iv.wide = add i64 %iv, 8
  br label %ascii
ascii.body:
  %p = getelementptr i8, ptr %buf, i64 %iv
  %byte = load i8, ptr %p
  %c = zext i8 %byte to i64
  %hi = icmp uge i64 %c, 128
  br i1 %hi, label %slow, label %flip
flip:
  %diff = sub i64 %c, %base
  %in = icmp ult i64 %diff, 26
  %d = select i1 %in, i64 %delta, i64 0
  %nc = add i64 %c, %d
  %nb = trunc i64 %nc to i8
  store i8 %nb, ptr %p
  %iv.next = add i64 %iv, 1
  br label %ascii
slow:
  %w = call i64 @kat_llvm_utf8_decode(ptr %buf, i64 %n, i64 %iv, ptr %cp)
  %bad = icmp eq i64 %w, 0
  br i1 %bad, label %skip, label %map
skip:
  %iv.skip = add i64 %iv, 1
  br label %ascii
map:
  %cpv = load i64, ptr %cp
  %mapped = call i64 @kat_llvm_case_map(i64 %cpv, i1 %up)
  %changed = icmp ne i64 %mapped, %cpv
  br i1 %changed, label %rewrite, label %advance
rewrite:
  %dst = getelementptr i8, ptr %buf, i64 %iv
  call i64 @kat_llvm_utf8_encode(ptr %dst, i64 %mapped)
  br label %advance
advance:
  %iv.adv = add i64 %iv, %w
  br label %ascii
done:
  ret ptr %buf
}

define ptr @kat_llvm_to_upper(ptr %s) {
entry:
  %r = call ptr @kat_llvm_case(ptr %s, i1 true)
  ret ptr %r
}

define ptr @kat_llvm_to_lower(ptr %s) {
entry:
  %r = call ptr @kat_llvm_case(ptr %s, i1 false)
  ret ptr %r
}

define i1 @kat_llvm_is_space(i64 %c) {
entry:
  %a = icmp eq i64 %c, 32
  %b = icmp eq i64 %c, 9
  %d = icmp eq i64 %c, 10
  %e = icmp eq i64 %c, 13
  %f = icmp eq i64 %c, 11
  %g = icmp eq i64 %c, 12
  %ab = or i1 %a, %b
  %de = or i1 %d, %e
  %fg = or i1 %f, %g
  %abde = or i1 %ab, %de
  %r = or i1 %abde, %fg
  ret i1 %r
}

; Perf (2026-12-24): trim scans once and copies directly.
; The old form scalar-scanned front/back calling
; kat_llvm_is_space per byte, then kat_llvm_substring
; rescanned (bounded strnlen) before copying -- three
; passes over padded input. Now: inline space test
; (c == 32 or c - 9 ule 4), phi loops, and a direct
; alloc+memcpy of the trimmed span (both boundaries sit
; next to ASCII space bytes or the string ends, so
; substring's UTF-8 snap was always a no-op here).
; Strings >= 32 bytes go to the wide half, which skips
; all-whitespace 8-byte words (four at a time) with a
; SWAR mask: eq-32 haszero mask OR range mask for
; 9..13 -- y = (w|0x8080..) - 0x0909.. puts 9..13 at
; 0x80..0x84 with no per-byte borrow, z = y ^ 0x8080..
; puts them at 0..4, and ~((z|0x8080..) - 0x0505..)
; marks z <= 4; AND ~w drops the >= 0x80 aliases
; (137..141). Formula verified exhaustively per
; position/byte/fill plus 2M biased random words.
; The scalar wrapper stays small enough to inline.
define i1 @kat_llvm_all_space_word(i64 %w) {
entry:
  %x = xor i64 %w, 2314885530818453536
  %xa = and i64 %x, 9187201950435737471
  %xp = add i64 %xa, 9187201950435737471
  %xo = or i64 %xp, %x
  %xn = xor i64 %xo, -1
  %m32 = and i64 %xn, -9187201950435737472
  %wo = or i64 %w, -9187201950435737472
  %y = sub i64 %wo, 651061555542690057
  %z = xor i64 %y, -9187201950435737472
  %zo = or i64 %z, -9187201950435737472
  %t = sub i64 %zo, 361700864190383365
  %tn = xor i64 %t, -1
  %mr0 = and i64 %tn, -9187201950435737472
  %wn = xor i64 %w, -1
  %mr = and i64 %mr0, %wn
  %m = or i64 %m32, %mr
  %ok = icmp eq i64 %m, -9187201950435737472
  ret i1 %ok
}

define ptr @kat_llvm_trim(ptr %s) {
entry:
  %ls = call i64 @strlen(ptr %s)
  %wide.ok = icmp sge i64 %ls, 32
  br i1 %wide.ok, label %wide.call, label %front
wide.call:
  %wr = call ptr @kat_llvm_trim_wide(ptr %s, i64 %ls)
  ret ptr %wr
front:
  %a = phi i64 [0, %entry], [%a2, %front.step]
  %lt = icmp slt i64 %a, %ls
  br i1 %lt, label %front.body, label %back
front.body:
  %p = getelementptr i8, ptr %s, i64 %a
  %byte = load i8, ptr %p
  %c = zext i8 %byte to i64
  %d = sub i64 %c, 9
  %inrange = icmp ule i64 %d, 4
  %is32 = icmp eq i64 %c, 32
  %sp = or i1 %inrange, %is32
  br i1 %sp, label %front.step, label %back
front.step:
  %a2 = add i64 %a, 1
  br label %front
back:
  %b = phi i64 [%ls, %front], [%ls, %front.body], [%b2, %back.step]
  %gt = icmp sgt i64 %b, %a
  br i1 %gt, label %back.body, label %copy
back.body:
  %lasti = sub i64 %b, 1
  %p2 = getelementptr i8, ptr %s, i64 %lasti
  %byte2 = load i8, ptr %p2
  %c2 = zext i8 %byte2 to i64
  %d2 = sub i64 %c2, 9
  %inrange2 = icmp ule i64 %d2, 4
  %is322 = icmp eq i64 %c2, 32
  %sp2 = or i1 %inrange2, %is322
  br i1 %sp2, label %back.step, label %copy
back.step:
  %b2 = sub i64 %b, 1
  br label %back
copy:
  %bf = phi i64 [%b, %back], [%b, %back.body]
  %n = sub i64 %bf, %a
  %cap = add i64 %n, 1
  %buf = call ptr @kat_gc_malloc(i64 %cap)
  %src = getelementptr i8, ptr %s, i64 %a
  call ptr @memcpy(ptr %buf, ptr %src, i64 %n)
  %endp = getelementptr i8, ptr %buf, i64 %n
  store i8 0, ptr %endp
  ret ptr %buf
}

define ptr @kat_llvm_trim_wide(ptr %s, i64 %ls) {
entry:
  br label %front32
front32:
  %a = phi i64 [0, %entry], [%a32, %front32.step]
  %remain = sub i64 %ls, %a
  %ok32 = icmp sge i64 %remain, 32
  br i1 %ok32, label %front32.body, label %front8
front32.body:
  %fp0 = getelementptr i8, ptr %s, i64 %a
  %fp1 = getelementptr i8, ptr %fp0, i64 8
  %fp2 = getelementptr i8, ptr %fp0, i64 16
  %fp3 = getelementptr i8, ptr %fp0, i64 24
  %fw0 = load i64, ptr %fp0, align 1
  %fw1 = load i64, ptr %fp1, align 1
  %fw2 = load i64, ptr %fp2, align 1
  %fw3 = load i64, ptr %fp3, align 1
  %fs0 = call i1 @kat_llvm_all_space_word(i64 %fw0)
  %fs1 = call i1 @kat_llvm_all_space_word(i64 %fw1)
  %fs2 = call i1 @kat_llvm_all_space_word(i64 %fw2)
  %fs3 = call i1 @kat_llvm_all_space_word(i64 %fw3)
  %fs01 = and i1 %fs0, %fs1
  %fs23 = and i1 %fs2, %fs3
  %fsall = and i1 %fs01, %fs23
  br i1 %fsall, label %front32.step, label %front8
front32.step:
  %a32 = add i64 %a, 32
  br label %front32
front8:
  %a8 = phi i64 [%a, %front32], [%a, %front32.body], [%a8n, %front8.step]
  %remain8 = sub i64 %ls, %a8
  %ok8 = icmp sge i64 %remain8, 8
  br i1 %ok8, label %front8.body, label %front
front8.body:
  %fp = getelementptr i8, ptr %s, i64 %a8
  %fw = load i64, ptr %fp, align 1
  %fsp = call i1 @kat_llvm_all_space_word(i64 %fw)
  br i1 %fsp, label %front8.step, label %front
front8.step:
  %a8n = add i64 %a8, 8
  br label %front8
front:
  %af = phi i64 [%a8, %front8], [%a8, %front8.body], [%afn, %front.step]
  %lt = icmp slt i64 %af, %ls
  br i1 %lt, label %front.body, label %back32
front.body:
  %p = getelementptr i8, ptr %s, i64 %af
  %byte = load i8, ptr %p
  %c = zext i8 %byte to i64
  %d = sub i64 %c, 9
  %inrange = icmp ule i64 %d, 4
  %is32 = icmp eq i64 %c, 32
  %sp = or i1 %inrange, %is32
  br i1 %sp, label %front.step, label %back32
front.step:
  %afn = add i64 %af, 1
  br label %front
back32:
  %b = phi i64 [%ls, %front], [%ls, %front.body], [%b32, %back32.step]
  %span = sub i64 %b, %af
  %bok32 = icmp sge i64 %span, 32
  br i1 %bok32, label %back32.body, label %back8
back32.body:
  %bp0i = sub i64 %b, 32
  %bp0 = getelementptr i8, ptr %s, i64 %bp0i
  %bp1 = getelementptr i8, ptr %bp0, i64 8
  %bp2 = getelementptr i8, ptr %bp0, i64 16
  %bp3 = getelementptr i8, ptr %bp0, i64 24
  %bw0 = load i64, ptr %bp0, align 1
  %bw1 = load i64, ptr %bp1, align 1
  %bw2 = load i64, ptr %bp2, align 1
  %bw3 = load i64, ptr %bp3, align 1
  %bs0 = call i1 @kat_llvm_all_space_word(i64 %bw0)
  %bs1 = call i1 @kat_llvm_all_space_word(i64 %bw1)
  %bs2 = call i1 @kat_llvm_all_space_word(i64 %bw2)
  %bs3 = call i1 @kat_llvm_all_space_word(i64 %bw3)
  %bs01 = and i1 %bs0, %bs1
  %bs23 = and i1 %bs2, %bs3
  %bsall = and i1 %bs01, %bs23
  br i1 %bsall, label %back32.step, label %back8
back32.step:
  %b32 = sub i64 %b, 32
  br label %back32
back8:
  %b8 = phi i64 [%b, %back32], [%b, %back32.body], [%b8n, %back8.step]
  %span8 = sub i64 %b8, %af
  %bok8 = icmp sge i64 %span8, 8
  br i1 %bok8, label %back8.body, label %back
back8.body:
  %bpi = sub i64 %b8, 8
  %bp = getelementptr i8, ptr %s, i64 %bpi
  %bw = load i64, ptr %bp, align 1
  %bsp = call i1 @kat_llvm_all_space_word(i64 %bw)
  br i1 %bsp, label %back8.step, label %back
back8.step:
  %b8n = sub i64 %b8, 8
  br label %back8
back:
  %bf0 = phi i64 [%b8, %back8], [%b8, %back8.body], [%bfn, %back.step]
  %gt = icmp sgt i64 %bf0, %af
  br i1 %gt, label %back.body, label %copy
back.body:
  %lasti = sub i64 %bf0, 1
  %p2 = getelementptr i8, ptr %s, i64 %lasti
  %byte2 = load i8, ptr %p2
  %c2 = zext i8 %byte2 to i64
  %d2 = sub i64 %c2, 9
  %inrange2 = icmp ule i64 %d2, 4
  %is322 = icmp eq i64 %c2, 32
  %sp2 = or i1 %inrange2, %is322
  br i1 %sp2, label %back.step, label %copy
back.step:
  %bfn = sub i64 %bf0, 1
  br label %back
copy:
  %bf = phi i64 [%bf0, %back], [%bf0, %back.body]
  %n = sub i64 %bf, %af
  %cap = add i64 %n, 1
  %buf = call ptr @kat_gc_malloc(i64 %cap)
  %src = getelementptr i8, ptr %s, i64 %af
  call ptr @memcpy(ptr %buf, ptr %src, i64 %n)
  %endp = getelementptr i8, ptr %buf, i64 %n
  store i8 0, ptr %endp
  ret ptr %buf
}

; Perf (2026-12-24): parseI64 digit check is one sub+ule.
; The saturation udiv is by constant 10, so the optimizer
; already turns it into a magic multiply; a fixed-threshold
; compare (v > 922337203685477580 / == and digit > rem)
; measured ~19% SLOWER on 18-digit inputs and was rejected.
define i64 @kat_llvm_parse_i64(ptr %s) {
entry:
  %i = alloca i64
  %neg = alloca i1
  %v = alloca i64
  %cap = alloca i64
  store i64 0, ptr %i
  store i1 false, ptr %neg
  store i64 0, ptr %v
  br label %skip
skip:
  %iv = load i64, ptr %i
  %p = getelementptr i8, ptr %s, i64 %iv
  %byte = load i8, ptr %p
  %c = zext i8 %byte to i64
  %issp = icmp eq i64 %c, 32
  %istab = icmp eq i64 %c, 9
  %ws = or i1 %issp, %istab
  br i1 %ws, label %skip.step, label %sign
skip.step:
  %iv2 = add i64 %iv, 1
  store i64 %iv2, ptr %i
  br label %skip
sign:
  %iv3 = load i64, ptr %i
  %p2 = getelementptr i8, ptr %s, i64 %iv3
  %byte2 = load i8, ptr %p2
  %c2 = zext i8 %byte2 to i64
  %isminus = icmp eq i64 %c2, 45
  %isplus = icmp eq i64 %c2, 43
  br i1 %isminus, label %minus, label %pluscheck
minus:
  store i1 true, ptr %neg
  %iv4 = add i64 %iv3, 1
  store i64 %iv4, ptr %i
  br label %capset
pluscheck:
  br i1 %isplus, label %plus, label %capset
plus:
  %iv5 = add i64 %iv3, 1
  store i64 %iv5, ptr %i
  br label %capset
capset:
  %negv = load i1, ptr %neg
  %capv = select i1 %negv, i64 -9223372036854775808, i64 9223372036854775807
  store i64 %capv, ptr %cap
  br label %digits
digits:
  %iv6 = load i64, ptr %i
  %p3 = getelementptr i8, ptr %s, i64 %iv6
  %byte3 = load i8, ptr %p3
  %c3 = zext i8 %byte3 to i64
  %d = sub i64 %c3, 48
  %isdigit = icmp ule i64 %d, 9
  br i1 %isdigit, label %accum, label %finish
accum:
  %vv = load i64, ptr %v
  %capv2 = load i64, ptr %cap
  %capmd = sub i64 %capv2, %d
  %limit = udiv i64 %capmd, 10
  %over = icmp ugt i64 %vv, %limit
  br i1 %over, label %saturate, label %grow
saturate:
  store i64 %capv2, ptr %v
  br label %advance
grow:
  %v10 = mul i64 %vv, 10
  %nv = add i64 %v10, %d
  store i64 %nv, ptr %v
  br label %advance
advance:
  %iv7 = add i64 %iv6, 1
  store i64 %iv7, ptr %i
  br label %digits
finish:
  %vf = load i64, ptr %v
  %negf = load i1, ptr %neg
  %negated = sub i64 0, %vf
  %r = select i1 %negf, i64 %negated, i64 %vf
  ret i64 %r
}

define double @kat_llvm_parse_f64(ptr %s) {
entry:
  %r = call double @strtod(ptr %s, ptr null)
  ret double %r
}

define ptr @kat_llvm_copy_str(ptr %s) {
entry:
  %n = call i64 @strlen(ptr %s)
  %cap = add i64 %n, 1
  %buf = call ptr @kat_gc_malloc(i64 %cap)
  call ptr @memcpy(ptr %buf, ptr %s, i64 %cap)
  ret ptr %buf
}

; Perf (2026-12-24): strstr-driven replace. The old count
; and fill loops strncmp'd at every byte offset and copied
; non-match bytes one by one. Both phases now jump hit to
; hit with glibc strstr (vectorized search); fill memcpy's
; the span between hits plus the replacement. Semantics
; unchanged: non-overlapping left-to-right, empty/overlong
; `from` copies, no match copies, 256MiB ceiling, one alloc.
define ptr @kat_llvm_replace(ptr %s, ptr %from, ptr %to, ptr %file, i64 %line) {
entry:
  %cur = alloca ptr
  %count = alloca i64
  %mark = alloca ptr
  %markc = alloca i64
  %i = alloca i64
  %o = alloca i64
  %fi = alloca i64
  %ls = call i64 @strlen(ptr %s)
  %lf = call i64 @strlen(ptr %from)
  %lt = call i64 @strlen(ptr %to)
  %emptyfrom = icmp eq i64 %lf, 0
  %longfrom = icmp sgt i64 %lf, %ls
  %copy1 = or i1 %emptyfrom, %longfrom
  br i1 %copy1, label %copy, label %count.init
copy:
  %cp = call ptr @kat_llvm_copy_str(ptr %s)
  ret ptr %cp
count.init:
  store ptr %s, ptr %cur
  store i64 0, ptr %count
  store ptr %s, ptr %mark
  store i64 0, ptr %markc
  br label %count.loop
count.loop:
  %curv = load ptr, ptr %cur
  %hit = call ptr @strstr(ptr %curv, ptr %from)
  %miss = icmp eq ptr %hit, null
  br i1 %miss, label %count.done, label %count.hit
count.hit:
  %cv = load i64, ptr %count
  %cv2 = add i64 %cv, 1
  store i64 %cv2, ptr %count
  %next = getelementptr i8, ptr %hit, i64 %lf
  store ptr %next, ptr %cur
  ; Dense hits make strstr call overhead dominate (measured
  ; 9 -> 87 ms on "ab" x60k): at power-of-two hit counts
  ; (>= 16) check the window since the last check; average
  ; gap under 16 bytes restarts counting with the byte loop
  ; below. Dense text triggers at 16 hits (bounded restart
  ; cost); a sparse head turning dense is caught at the
  ; next power of two; sparse/no-match never triggers.
  %many = icmp sge i64 %cv2, 16
  %m1 = sub i64 %cv2, 1
  %powbits = and i64 %cv2, %m1
  %ispow = icmp eq i64 %powbits, 0
  %check = and i1 %many, %ispow
  br i1 %check, label %count.density, label %count.loop
count.density:
  %markv = load ptr, ptr %mark
  %markcv = load i64, ptr %markc
  %hiti0 = ptrtoint ptr %hit to i64
  %marki = ptrtoint ptr %markv to i64
  %scanned = sub i64 %hiti0, %marki
  %window.hits = sub i64 %cv2, %markcv
  %dense.limit = mul i64 %window.hits, 16
  %dense = icmp slt i64 %scanned, %dense.limit
  br i1 %dense, label %count.byte.init, label %count.remark
count.remark:
  store ptr %hit, ptr %mark
  store i64 %cv2, ptr %markc
  br label %count.loop
count.byte.init:
  store i64 0, ptr %i
  store i64 0, ptr %count
  br label %count.byte.loop
count.byte.loop:
  %iv = load i64, ptr %i
  %end = add i64 %iv, %lf
  %go = icmp sle i64 %end, %ls
  br i1 %go, label %count.byte.check, label %count.done
count.byte.check:
  %bp = getelementptr i8, ptr %s, i64 %iv
  %cmp = call i32 @strncmp(ptr %bp, ptr %from, i64 %lf)
  %match = icmp eq i32 %cmp, 0
  br i1 %match, label %count.byte.hit, label %count.byte.step
count.byte.hit:
  %bcv = load i64, ptr %count
  %bcv2 = add i64 %bcv, 1
  store i64 %bcv2, ptr %count
  %iv2 = add i64 %iv, %lf
  store i64 %iv2, ptr %i
  br label %count.byte.loop
count.byte.step:
  %iv3 = add i64 %iv, 1
  store i64 %iv3, ptr %i
  br label %count.byte.loop
count.done:
  %countv = load i64, ptr %count
  %none = icmp eq i64 %countv, 0
  br i1 %none, label %copy, label %sizecheck
sizecheck:
  %ltpos = icmp sgt i64 %lt, 0
  br i1 %ltpos, label %sizecheck2, label %total
sizecheck2:
  %limit = udiv i64 268435456, %lt
  %over = icmp ugt i64 %countv, %limit
  br i1 %over, label %toolarge, label %total
toolarge:
  call void @kat_llvm_panic_at(ptr @.kat.msg.replacelarge, ptr %file, i64 %line)
  unreachable
total:
  %removed = mul i64 %countv, %lf
  %added = mul i64 %countv, %lt
  %shrunk = sub i64 %ls, %removed
  %totalv = add i64 %shrunk, %added
  %toobig = icmp ugt i64 %totalv, 268435456
  br i1 %toobig, label %toolarge, label %fill.init
fill.init:
  %cap = add i64 %totalv, 1
  %buf = call ptr @kat_gc_malloc(i64 %cap)
  store ptr %s, ptr %cur
  store i64 0, ptr %o
  %fill.limit = mul i64 %countv, 16
  %fill.dense = icmp slt i64 %ls, %fill.limit
  br i1 %fill.dense, label %fill.byte.init, label %fill.loop
fill.byte.init:
  store i64 0, ptr %fi
  br label %fill.byte.loop
fill.byte.loop:
  %fiv = load i64, ptr %fi
  %fgo = icmp slt i64 %fiv, %ls
  br i1 %fgo, label %fill.byte.check, label %fill.byte.done
fill.byte.check:
  %fend = add i64 %fiv, %lf
  %ffits = icmp sle i64 %fend, %ls
  br i1 %ffits, label %fill.byte.cmp, label %fill.byte.one
fill.byte.cmp:
  %fp = getelementptr i8, ptr %s, i64 %fiv
  %fcmp = call i32 @strncmp(ptr %fp, ptr %from, i64 %lf)
  %fmatch = icmp eq i32 %fcmp, 0
  br i1 %fmatch, label %fill.byte.repl, label %fill.byte.one
fill.byte.repl:
  %fov = load i64, ptr %o
  %fdst = getelementptr i8, ptr %buf, i64 %fov
  call ptr @memcpy(ptr %fdst, ptr %to, i64 %lt)
  %fov2 = add i64 %fov, %lt
  store i64 %fov2, ptr %o
  %fiv2 = add i64 %fiv, %lf
  store i64 %fiv2, ptr %fi
  br label %fill.byte.loop
fill.byte.one:
  %fov3 = load i64, ptr %o
  %fsrc = getelementptr i8, ptr %s, i64 %fiv
  %fbyte = load i8, ptr %fsrc
  %fdst2 = getelementptr i8, ptr %buf, i64 %fov3
  store i8 %fbyte, ptr %fdst2
  %fov4 = add i64 %fov3, 1
  store i64 %fov4, ptr %o
  %fiv3 = add i64 %fiv, 1
  store i64 %fiv3, ptr %fi
  br label %fill.byte.loop
fill.byte.done:
  %fov5 = load i64, ptr %o
  %fendp = getelementptr i8, ptr %buf, i64 %fov5
  store i8 0, ptr %fendp
  ret ptr %buf
fill.loop:
  %curv2 = load ptr, ptr %cur
  %hit2 = call ptr @strstr(ptr %curv2, ptr %from)
  %miss2 = icmp eq ptr %hit2, null
  br i1 %miss2, label %fill.tail, label %fill.hit
fill.hit:
  %hiti = ptrtoint ptr %hit2 to i64
  %curi = ptrtoint ptr %curv2 to i64
  %span = sub i64 %hiti, %curi
  %ov = load i64, ptr %o
  %dst = getelementptr i8, ptr %buf, i64 %ov
  call ptr @memcpy(ptr %dst, ptr %curv2, i64 %span)
  %ov2 = add i64 %ov, %span
  %dst2 = getelementptr i8, ptr %buf, i64 %ov2
  call ptr @memcpy(ptr %dst2, ptr %to, i64 %lt)
  %ov3 = add i64 %ov2, %lt
  store i64 %ov3, ptr %o
  %next2 = getelementptr i8, ptr %hit2, i64 %lf
  store ptr %next2, ptr %cur
  br label %fill.loop
fill.tail:
  %send = getelementptr i8, ptr %s, i64 %ls
  %sendi = ptrtoint ptr %send to i64
  %curi2 = ptrtoint ptr %curv2 to i64
  %tailspan = sub i64 %sendi, %curi2
  %ov4 = load i64, ptr %o
  %dst3 = getelementptr i8, ptr %buf, i64 %ov4
  call ptr @memcpy(ptr %dst3, ptr %curv2, i64 %tailspan)
  %ov5 = add i64 %ov4, %tailspan
  %endp = getelementptr i8, ptr %buf, i64 %ov5
  store i8 0, ptr %endp
  ret ptr %buf
}

define ptr @kat_llvm_repeat(ptr %s, i64 %n, ptr %file, i64 %line) {
entry:
  %filled = alloca i64
  %ls = call i64 @strlen(ptr %s)
  %nonpos = icmp sle i64 %n, 0
  %empty = icmp eq i64 %ls, 0
  %blank = or i1 %nonpos, %empty
  br i1 %blank, label %emptyret, label %sizecheck
emptyret:
  %ebuf = call ptr @kat_gc_malloc(i64 1)
  store i8 0, ptr %ebuf
  ret ptr %ebuf
sizecheck:
  %limit = udiv i64 268435456, %ls
  %over = icmp ugt i64 %n, %limit
  br i1 %over, label %toolarge, label %fill.init
toolarge:
  call void @kat_llvm_panic_at(ptr @.kat.msg.repeatlarge, ptr %file, i64 %line)
  unreachable
fill.init:
  %total = mul i64 %ls, %n
  %cap = add i64 %total, 1
  %buf = call ptr @kat_gc_malloc(i64 %cap)
  call ptr @memcpy(ptr %buf, ptr %s, i64 %ls)
  store i64 %ls, ptr %filled
  br label %loop
loop:
  %fv = load i64, ptr %filled
  %go = icmp ult i64 %fv, %total
  br i1 %go, label %body, label %done
body:
  %rem = sub i64 %total, %fv
  %dbl = icmp ult i64 %fv, %rem
  %chunk = select i1 %dbl, i64 %fv, i64 %rem
  %dst = getelementptr i8, ptr %buf, i64 %fv
  call ptr @memcpy(ptr %dst, ptr %buf, i64 %chunk)
  %fv2 = add i64 %fv, %chunk
  store i64 %fv2, ptr %filled
  br label %loop
done:
  %end = getelementptr i8, ptr %buf, i64 %total
  store i8 0, ptr %end
  ret ptr %buf
}

; Slice 46: one allocation, O(width) fill, 256MiB ceiling.
; The old loop re-concatenated per pad copy (O(width^2),
; leaking every intermediate) with no ceiling.
define ptr @kat_llvm_pad(ptr %s, i64 %width, ptr %pad, i1 %start, ptr %file, i64 %line) {
entry:
  %filled = alloca i64
  %len = call i64 @strlen(ptr %s)
  %lp = call i64 @strlen(ptr %pad)
  %wide = icmp sge i64 %len, %width
  %emptypad = icmp eq i64 %lp, 0
  %asis = or i1 %wide, %emptypad
  br i1 %asis, label %asis.ret, label %sizecheck
asis.ret:
  %copy = call ptr @kat_llvm_concat(ptr %s, ptr @.kat.str.empty)
  ret ptr %copy
sizecheck:
  %over = icmp sgt i64 %width, 268435456
  br i1 %over, label %toolarge, label %fill.init
toolarge:
  call void @kat_llvm_panic_at(ptr @.kat.msg.padlarge, ptr %file, i64 %line)
  unreachable
fill.init:
  %need = sub i64 %width, %len
  %need2 = add i64 %need, %lp
  %need3 = sub i64 %need2, 1
  %reps = sdiv i64 %need3, %lp
  %padbytes = mul i64 %reps, %lp
  %total = add i64 %padbytes, %len
  %cap = add i64 %total, 1
  %buf = call ptr @kat_gc_malloc(i64 %cap)
  %padoff = select i1 %start, i64 0, i64 %len
  %soff = select i1 %start, i64 %padbytes, i64 0
  %padbase = getelementptr i8, ptr %buf, i64 %padoff
  %firstlt = icmp ult i64 %lp, %padbytes
  %first = select i1 %firstlt, i64 %lp, i64 %padbytes
  call ptr @memcpy(ptr %padbase, ptr %pad, i64 %first)
  store i64 %first, ptr %filled
  br label %padloop
padloop:
  %fv = load i64, ptr %filled
  %go = icmp ult i64 %fv, %padbytes
  br i1 %go, label %padbody, label %paddone
padbody:
  %rem = sub i64 %padbytes, %fv
  %dbl = icmp ult i64 %fv, %rem
  %chunk = select i1 %dbl, i64 %fv, i64 %rem
  %dst = getelementptr i8, ptr %padbase, i64 %fv
  call ptr @memcpy(ptr %dst, ptr %padbase, i64 %chunk)
  %fv2 = add i64 %fv, %chunk
  store i64 %fv2, ptr %filled
  br label %padloop
paddone:
  %sdst = getelementptr i8, ptr %buf, i64 %soff
  call ptr @memcpy(ptr %sdst, ptr %s, i64 %len)
  %endp = getelementptr i8, ptr %buf, i64 %total
  store i8 0, ptr %endp
  %exact = icmp eq i64 %total, %width
  br i1 %exact, label %retbuf, label %slice
retbuf:
  ret ptr %buf
slice:
  %excess = sub i64 %total, %width
  %off = select i1 %start, i64 %excess, i64 0
  %r = call ptr @kat_llvm_substring(ptr %buf, i64 %off, i64 %width)
  call void @kat_gc_free(ptr %buf)
  ret ptr %r
}

define ptr @kat_llvm_pad_start(ptr %s, i64 %w, ptr %pad, ptr %file, i64 %line) {
entry:
  %r = call ptr @kat_llvm_pad(ptr %s, i64 %w, ptr %pad, i1 true, ptr %file, i64 %line)
  ret ptr %r
}

define ptr @kat_llvm_pad_end(ptr %s, i64 %w, ptr %pad, ptr %file, i64 %line) {
entry:
  %r = call ptr @kat_llvm_pad(ptr %s, i64 %w, ptr %pad, i1 false, ptr %file, i64 %line)
  ret ptr %r
}

define i64 @kat_llvm_split_count(ptr %s, ptr %sep) {
entry:
  %sep0 = load i8, ptr %sep
  %empty = icmp eq i8 %sep0, 0
  br i1 %empty, label %emptyret, label %scan.init
emptyret:
  %ls = call i64 @strlen(ptr %s)
  %r = add i64 %ls, 1
  ret i64 %r
scan.init:
  %sl = call i64 @strlen(ptr %sep)
  %count = alloca i64
  %p = alloca ptr
  store i64 1, ptr %count
  store ptr %s, ptr %p
  br label %loop
loop:
  %pv = load ptr, ptr %p
  %byte = load i8, ptr %pv
  %done = icmp eq i8 %byte, 0
  br i1 %done, label %finish, label %check
check:
  %cmp = call i32 @strncmp(ptr %pv, ptr %sep, i64 %sl)
  %match = icmp eq i32 %cmp, 0
  br i1 %match, label %hit, label %step
hit:
  %cv = load i64, ptr %count
  %cv2 = add i64 %cv, 1
  store i64 %cv2, ptr %count
  %skip = sub i64 %sl, 1
  %np = getelementptr i8, ptr %pv, i64 %skip
  store ptr %np, ptr %p
  br label %step
step:
  %pv2 = load ptr, ptr %p
  %np2 = getelementptr i8, ptr %pv2, i64 1
  store ptr %np2, ptr %p
  br label %loop
finish:
  %r2 = load i64, ptr %count
  ret i64 %r2
}

define ptr @kat_llvm_split_part(ptr %s, ptr %sep, i64 %idx) {
entry:
  %sep0 = load i8, ptr %sep
  %empty = icmp eq i8 %sep0, 0
  br i1 %empty, label %emptysep, label %scan.init
emptysep:
  %ls = call i64 @strlen(ptr %s)
  %past = icmp sge i64 %idx, %ls
  br i1 %past, label %emptyret, label %onechar
emptyret:
  ret ptr @.kat.str.empty
onechar:
  %r = call ptr @kat_llvm_substring(ptr %s, i64 %idx, i64 1)
  ret ptr %r
scan.init:
  %sl = call i64 @strlen(ptr %sep)
  %start = alloca ptr
  %cur = alloca i64
  %p = alloca ptr
  store ptr %s, ptr %start
  store i64 0, ptr %cur
  store ptr %s, ptr %p
  br label %loop
loop:
  %pv = load ptr, ptr %p
  %cmp = call i32 @strncmp(ptr %pv, ptr %sep, i64 %sl)
  %match = icmp eq i32 %cmp, 0
  %byte = load i8, ptr %pv
  %atend = icmp eq i8 %byte, 0
  %boundary = or i1 %match, %atend
  br i1 %boundary, label %boundary.hit, label %step
boundary.hit:
  %curv = load i64, ptr %cur
  %want = icmp eq i64 %curv, %idx
  br i1 %want, label %slice, label %advancecheck
slice:
  %startv = load ptr, ptr %start
  %pi = ptrtoint ptr %pv to i64
  %si = ptrtoint ptr %startv to i64
  %n = sub i64 %pi, %si
  %r2 = call ptr @kat_llvm_substring(ptr %startv, i64 0, i64 %n)
  ret ptr %r2
advancecheck:
  br i1 %atend, label %emptyret, label %advance
advance:
  %curv2 = add i64 %curv, 1
  store i64 %curv2, ptr %cur
  %skip = sub i64 %sl, 1
  %np = getelementptr i8, ptr %pv, i64 %skip
  store ptr %np, ptr %p
  %nstart = getelementptr i8, ptr %np, i64 1
  store ptr %nstart, ptr %start
  br label %step
step:
  %pv2 = load ptr, ptr %p
  %np2 = getelementptr i8, ptr %pv2, i64 1
  store ptr %np2, ptr %p
  br label %loop
}
; Slice 92: lines() -- Rust semantics, mirroring the C
; kat_lines_count/kat_lines_part exactly (split at \n or
; \r\n, no final empty line, "" has zero lines).
define i64 @kat_llvm_lines_count(ptr %s) {
entry:
  %b0 = load i8, ptr %s
  %empty = icmp eq i8 %b0, 0
  br i1 %empty, label %emptyret, label %scan.init
emptyret:
  ret i64 0
scan.init:
  %len = call i64 @strlen(ptr %s)
  %count = alloca i64
  %i = alloca i64
  store i64 1, ptr %count
  store i64 0, ptr %i
  br label %loop
loop:
  %iv = load i64, ptr %i
  %done = icmp sge i64 %iv, %len
  br i1 %done, label %finish, label %check
check:
  %p = getelementptr i8, ptr %s, i64 %iv
  %byte = load i8, ptr %p
  %isnl = icmp eq i8 %byte, 10
  br i1 %isnl, label %hit, label %step
hit:
  %cv = load i64, ptr %count
  %cv2 = add i64 %cv, 1
  store i64 %cv2, ptr %count
  br label %step
step:
  %iv2 = add i64 %iv, 1
  store i64 %iv2, ptr %i
  br label %loop
finish:
  %lasti = sub i64 %len, 1
  %lastp = getelementptr i8, ptr %s, i64 %lasti
  %lastb = load i8, ptr %lastp
  %trail = icmp eq i8 %lastb, 10
  %cv3 = load i64, ptr %count
  %dec = sub i64 %cv3, 1
  %r = select i1 %trail, i64 %dec, i64 %cv3
  ret i64 %r
}

define ptr @kat_llvm_lines_part(ptr %s, i64 %idx) {
entry:
  %start = alloca ptr
  %cur = alloca i64
  %p = alloca ptr
  store ptr %s, ptr %start
  store i64 0, ptr %cur
  store ptr %s, ptr %p
  br label %loop
loop:
  %pv = load ptr, ptr %p
  %byte = load i8, ptr %pv
  %isnl = icmp eq i8 %byte, 10
  %atend = icmp eq i8 %byte, 0
  %boundary = or i1 %isnl, %atend
  br i1 %boundary, label %boundary.hit, label %step
boundary.hit:
  %curv = load i64, ptr %cur
  %want = icmp eq i64 %curv, %idx
  br i1 %want, label %slice, label %advancecheck
slice:
  %startv = load ptr, ptr %start
  %pi = ptrtoint ptr %pv to i64
  %si = ptrtoint ptr %startv to i64
  %n0 = sub i64 %pi, %si
  %has = icmp sgt i64 %n0, 0
  %lasti0 = sub i64 %n0, 1
  %lasti = select i1 %has, i64 %lasti0, i64 0
  %lastp = getelementptr i8, ptr %startv, i64 %lasti
  %lastb = load i8, ptr %lastp
  %iscr = icmp eq i8 %lastb, 13
  %strip = and i1 %isnl, %iscr
  %strip2 = and i1 %strip, %has
  %dec = sub i64 %n0, 1
  %n = select i1 %strip2, i64 %dec, i64 %n0
  %r = call ptr @kat_llvm_substring(ptr %startv, i64 0, i64 %n)
  ret ptr %r
advancecheck:
  br i1 %atend, label %emptyret, label %advance
emptyret:
  ret ptr @.kat.str.empty
advance:
  %curv2 = add i64 %curv, 1
  store i64 %curv2, ptr %cur
  %nstart = getelementptr i8, ptr %pv, i64 1
  store ptr %nstart, ptr %start
  store ptr %nstart, ptr %p
  br label %loop
step:
  %pv2 = load ptr, ptr %p
  %np = getelementptr i8, ptr %pv2, i64 1
  store ptr %np, ptr %p
  br label %loop
}
; Perf loop 2026-12-24: single-pass split/lines.
; kat_llvm_part_copy is kat_llvm_substring(%start, 0, %n)
; with the tail length %rem passed in instead of strlen
; of the whole remaining text per piece; the UTF-8
; start/end snapping is replicated exactly (start snaps
; forward over continuation bytes, end snaps back while
; the byte at end is a continuation and end < rem).
define ptr @kat_llvm_part_copy(ptr %start, i64 %n, i64 %rem) {
entry:
  %s = alloca i64
  %e = alloca i64
  store i64 0, ptr %s
  store i64 %n, ptr %e
  br label %snap.start
snap.start:
  %sv = load i64, ptr %s
  %lt = icmp slt i64 %sv, %n
  br i1 %lt, label %snap.start.check, label %snap.end
snap.start.check:
  %p = getelementptr i8, ptr %start, i64 %sv
  %b = load i8, ptr %p
  %c = zext i8 %b to i64
  %cont = call i1 @kat_llvm_utf8_cont(i64 %c)
  br i1 %cont, label %snap.start.step, label %snap.end
snap.start.step:
  %sv2 = add i64 %sv, 1
  store i64 %sv2, ptr %s
  br label %snap.start
snap.end:
  %ev = load i64, ptr %e
  %sv3 = load i64, ptr %s
  %gt = icmp sgt i64 %ev, %sv3
  %inrange = icmp slt i64 %ev, %rem
  %both = and i1 %gt, %inrange
  br i1 %both, label %snap.end.check, label %copy
snap.end.check:
  %p2 = getelementptr i8, ptr %start, i64 %ev
  %b2 = load i8, ptr %p2
  %c2 = zext i8 %b2 to i64
  %cont2 = call i1 @kat_llvm_utf8_cont(i64 %c2)
  br i1 %cont2, label %snap.end.step, label %copy
snap.end.step:
  %ev2 = sub i64 %ev, 1
  store i64 %ev2, ptr %e
  br label %snap.end
copy:
  %sv4 = load i64, ptr %s
  %ev3 = load i64, ptr %e
  %len = sub i64 %ev3, %sv4
  %cap = add i64 %len, 1
  %buf = call ptr @kat_gc_malloc(i64 %cap)
  %src = getelementptr i8, ptr %start, i64 %sv4
  call ptr @memcpy(ptr %buf, ptr %src, i64 %len)
  %dst = getelementptr i8, ptr %buf, i64 %len
  store i8 0, ptr %dst
  ret ptr %buf
}

; Push one str onto a Vec<str> under construction: same
; growth (kat_llvm_vec_grow) and len-incremental store
; as the old gen loop's vec_push_val, so capacity and
; the GC-visible vec state match at every allocation.
define void @kat_llvm_vec_push_str(ptr %v, ptr %elem) {
entry:
  %lenp = getelementptr %kat.vec, ptr %v, i32 0, i32 1
  %len = load i64, ptr %lenp
  %capp = getelementptr %kat.vec, ptr %v, i32 0, i32 2
  %cap = load i64, ptr %capp
  %room = icmp ult i64 %len, %cap
  br i1 %room, label %store, label %grow
grow:
  call void @kat_llvm_vec_grow(ptr %v, i64 8)
  br label %store
store:
  %datap = getelementptr %kat.vec, ptr %v, i32 0, i32 0
  %data = load ptr, ptr %datap
  %ep = getelementptr ptr, ptr %data, i64 %len
  store ptr %elem, ptr %ep
  %nl = add i64 %len, 1
  store i64 %nl, ptr %lenp
  ret void
}

; split(): strstr finds each non-overlapping separator
; left to right -- the same pieces kat_split_part
; returned, in one pass. Empty sep keeps the old
; per-byte pieces plus the trailing "" constant.
define void @kat_llvm_split_into(ptr %out, ptr %s, ptr %sep) {
entry:
  %sep0 = load i8, ptr %sep
  %empty = icmp eq i8 %sep0, 0
  %ls = call i64 @strlen(ptr %s)
  %end = getelementptr i8, ptr %s, i64 %ls
  br i1 %empty, label %empty.init, label %scan.init
empty.init:
  %i = alloca i64
  store i64 0, ptr %i
  br label %empty.loop
empty.loop:
  %iv = load i64, ptr %i
  %more = icmp slt i64 %iv, %ls
  br i1 %more, label %empty.body, label %empty.tail
empty.body:
  %ep = getelementptr i8, ptr %s, i64 %iv
  %rem = sub i64 %ls, %iv
  %part = call ptr @kat_llvm_part_copy(ptr %ep, i64 1, i64 %rem)
  call void @kat_llvm_vec_push_str(ptr %out, ptr %part)
  %iv2 = add i64 %iv, 1
  store i64 %iv2, ptr %i
  br label %empty.loop
empty.tail:
  call void @kat_llvm_vec_push_str(ptr %out, ptr @.kat.str.empty)
  ret void
scan.init:
  %sl = call i64 @strlen(ptr %sep)
  %start = alloca ptr
  store ptr %s, ptr %start
  br label %scan.loop
scan.loop:
  %stv = load ptr, ptr %start
  %hit = call ptr @strstr(ptr %stv, ptr %sep)
  %found = icmp ne ptr %hit, null
  br i1 %found, label %scan.hit, label %scan.tail
scan.hit:
  %hi = ptrtoint ptr %hit to i64
  %si = ptrtoint ptr %stv to i64
  %ei = ptrtoint ptr %end to i64
  %n = sub i64 %hi, %si
  %rem2 = sub i64 %ei, %si
  %part2 = call ptr @kat_llvm_part_copy(ptr %stv, i64 %n, i64 %rem2)
  call void @kat_llvm_vec_push_str(ptr %out, ptr %part2)
  %next = getelementptr i8, ptr %hit, i64 %sl
  store ptr %next, ptr %start
  br label %scan.loop
scan.tail:
  %si2 = ptrtoint ptr %stv to i64
  %ei2 = ptrtoint ptr %end to i64
  %n2 = sub i64 %ei2, %si2
  %part3 = call ptr @kat_llvm_part_copy(ptr %stv, i64 %n2, i64 %n2)
  call void @kat_llvm_vec_push_str(ptr %out, ptr %part3)
  ret void
}

; lines(): strchr per line, \\r stripped before \\n, no
; final empty line, "" has zero lines -- kat_lines_part
; semantics in one pass.
define void @kat_llvm_lines_into(ptr %out, ptr %s) {
entry:
  %b0 = load i8, ptr %s
  %empty = icmp eq i8 %b0, 0
  br i1 %empty, label %done, label %scan.init
done:
  ret void
scan.init:
  %ls = call i64 @strlen(ptr %s)
  %end = getelementptr i8, ptr %s, i64 %ls
  %start = alloca ptr
  store ptr %s, ptr %start
  br label %scan.loop
scan.loop:
  %stv = load ptr, ptr %start
  %hit = call ptr @strchr(ptr %stv, i32 10)
  %found = icmp ne ptr %hit, null
  br i1 %found, label %scan.hit, label %scan.tail
scan.hit:
  %hi = ptrtoint ptr %hit to i64
  %si = ptrtoint ptr %stv to i64
  %ei = ptrtoint ptr %end to i64
  %n0 = sub i64 %hi, %si
  %has = icmp sgt i64 %n0, 0
  %lasti0 = sub i64 %n0, 1
  %lasti = select i1 %has, i64 %lasti0, i64 0
  %lastp = getelementptr i8, ptr %stv, i64 %lasti
  %lastb = load i8, ptr %lastp
  %iscr = icmp eq i8 %lastb, 13
  %strip = and i1 %iscr, %has
  %dec = sub i64 %n0, 1
  %n = select i1 %strip, i64 %dec, i64 %n0
  %rem = sub i64 %ei, %si
  %part = call ptr @kat_llvm_part_copy(ptr %stv, i64 %n, i64 %rem)
  call void @kat_llvm_vec_push_str(ptr %out, ptr %part)
  %next = getelementptr i8, ptr %hit, i64 1
  store ptr %next, ptr %start
  br label %scan.loop
scan.tail:
  %si2 = ptrtoint ptr %stv to i64
  %ei2 = ptrtoint ptr %end to i64
  %n2 = sub i64 %ei2, %si2
  %more = icmp sgt i64 %n2, 0
  br i1 %more, label %scan.last, label %done2
scan.last:
  %part2 = call ptr @kat_llvm_part_copy(ptr %stv, i64 %n2, i64 %n2)
  call void @kat_llvm_vec_push_str(ptr %out, ptr %part2)
  ret void
done2:
  ret void
}

; TCP / binary buffers / fd events / processes / terminal
; (slice 14), mirroring the C runtime's kat_os_* exactly:
; fds are i64 handles (-1 on error), a buf handle is the
; KatBuf pointer as i64 ({i64 cap, data...}, data at +8),
; poll masks 1/2/4/8 (+16/32 writable in fdPoll2),
; bufSendPart -2 = would-block. x86_64 Linux constants and
; struct layouts (addrinfo, pollfd, termios, winsize) like
; the slice 11/12 opaque pthread sizes; cross targets must
; revisit. Buffers leak unless bufFree'd, exactly like C.
declare i32 @socket(i32, i32, i32)
declare i32 @setsockopt(i32, i32, i32, ptr, i32)
declare i32 @bind(i32, ptr, i32)
declare i32 @listen(i32, i32)
declare i32 @accept(i32, ptr, ptr)
declare i32 @getsockname(i32, ptr, ptr)
declare i64 @send(i32, ptr, i64, i32)
declare i64 @recv(i32, ptr, i64, i32)
declare i32 @close(i32)
declare i32 @connect(i32, ptr, i32)
declare i32 @getaddrinfo(ptr, ptr, ptr, ptr)
declare void @freeaddrinfo(ptr)
declare i64 @sendto(i32, ptr, i64, i32, ptr, i32)
declare i64 @recvfrom(i32, ptr, i64, i32, ptr, ptr)
declare i32 @getpeername(i32, ptr, ptr)
declare ptr @inet_ntop(i32, ptr, ptr, i32)
; Slice 40 UDP: last-sender globals, like the C runtime.
@kat_llvm_udp_from_host_buf = internal global [64 x i8] zeroinitializer
@kat_llvm_udp_from_port_v = internal global i64 -1
declare i32 @shutdown(i32, i32)
declare i32 @poll(ptr, i64, i32)
declare i32 @fcntl(i32, i32, ...)
declare ptr @__errno_location()
declare i32 @fork()
declare i32 @execl(ptr, ptr, ...)
declare void @_exit(i32) noreturn
declare i32 @waitpid(i32, ptr, i32)
declare i32 @kill(i32, i32)
declare ptr @signal(i32, ptr)
declare ptr @dlopen(ptr, i32)
declare ptr @dlsym(ptr, ptr)
declare ptr @fgets(ptr, i32, ptr)
declare i64 @strtoll(ptr, ptr, i32)
declare i32 @tcgetattr(i32, ptr)
declare i32 @tcsetattr(i32, i32, ptr)
declare i32 @ioctl(i32, i64, ...)
declare i64 @read(i32, ptr, i64)

@.kat.fmt.port = private unnamed_addr constant [5 x i8] c"%lld\00"
@.kat.str.sh = private unnamed_addr constant [8 x i8] c"/bin/sh\00"
@.kat.str.shname = private unnamed_addr constant [3 x i8] c"sh\00"
@.kat.str.dashc = private unnamed_addr constant [3 x i8] c"-c\00"
@.kat.str.procstatus = private unnamed_addr constant [18 x i8] c"/proc/self/status\00"
@.kat.str.r = private unnamed_addr constant [2 x i8] c"r\00"
@.kat.str.vmrss = private unnamed_addr constant [7 x i8] c"VmRSS:\00"
@.kat.str.libz1 = private unnamed_addr constant [10 x i8] c"libz.so.1\00"
@.kat.str.libz = private unnamed_addr constant [8 x i8] c"libz.so\00"
@.kat.str.libzdylib = private unnamed_addr constant [11 x i8] c"libz.dylib\00"
@.kat.str.uncompress = private unnamed_addr constant [11 x i8] c"uncompress\00"
@.kat.str.compressbound = private unnamed_addr constant [14 x i8] c"compressBound\00"
@.kat.str.compress2 = private unnamed_addr constant [10 x i8] c"compress2\00"
@kat_llvm_zlib_lib = global ptr null
@kat_llvm_zlib_tried = global i64 0
@kat_llvm_term_saved = global [128 x i8] zeroinitializer
@kat_llvm_term_raw_on = global i64 0
; Slice 15: gui (X11 dlopen) + https (OpenSSL dlopen).
@.kat.str.libx116 = private unnamed_addr constant [12 x i8] c"libX11.so.6\00"
@.kat.str.libx11 = private unnamed_addr constant [10 x i8] c"libX11.so\00"
@.kat.str.wmdelete = private unnamed_addr constant [17 x i8] c"WM_DELETE_WINDOW\00"
@.kat.str.libssl3 = private unnamed_addr constant [12 x i8] c"libssl.so.3\00"
@.kat.str.libssl = private unnamed_addr constant [10 x i8] c"libssl.so\00"
@.kat.str.libssldylib = private unnamed_addr constant [13 x i8] c"libssl.dylib\00"
@.kat.fmt.str = private unnamed_addr constant [3 x i8] c"%s\00"
@.kat.fmt.https = private unnamed_addr constant [72 x i8] c"%s %s HTTP/1.1\0D\0AHost: %s\0D\0A%sContent-Length: %lld\0D\0AConnection: close\0D\0A\0D\0A\00"
@.kat.str.x.XOpenDisplay = private unnamed_addr constant [13 x i8] c"XOpenDisplay\00"
@.kat.str.x.XDefaultScreen = private unnamed_addr constant [15 x i8] c"XDefaultScreen\00"
@.kat.str.x.XRootWindow = private unnamed_addr constant [12 x i8] c"XRootWindow\00"
@.kat.str.x.XCreateSimpleWindow = private unnamed_addr constant [20 x i8] c"XCreateSimpleWindow\00"
@.kat.str.x.XMapWindow = private unnamed_addr constant [11 x i8] c"XMapWindow\00"
@.kat.str.x.XStoreName = private unnamed_addr constant [11 x i8] c"XStoreName\00"
@.kat.str.x.XSelectInput = private unnamed_addr constant [13 x i8] c"XSelectInput\00"
@.kat.str.x.XCreateGC = private unnamed_addr constant [10 x i8] c"XCreateGC\00"
@.kat.str.x.XSetForeground = private unnamed_addr constant [15 x i8] c"XSetForeground\00"
@.kat.str.x.XFillRectangle = private unnamed_addr constant [15 x i8] c"XFillRectangle\00"
@.kat.str.x.XDrawString = private unnamed_addr constant [12 x i8] c"XDrawString\00"
@.kat.str.x.XFlush = private unnamed_addr constant [7 x i8] c"XFlush\00"
@.kat.str.x.XPending = private unnamed_addr constant [9 x i8] c"XPending\00"
@.kat.str.x.XNextEvent = private unnamed_addr constant [11 x i8] c"XNextEvent\00"
@.kat.str.x.XInternAtom = private unnamed_addr constant [12 x i8] c"XInternAtom\00"
@.kat.str.x.XSetWMProtocols = private unnamed_addr constant [16 x i8] c"XSetWMProtocols\00"
@.kat.str.x.XLookupKeysym = private unnamed_addr constant [14 x i8] c"XLookupKeysym\00"
@.kat.str.x.XCloseDisplay = private unnamed_addr constant [14 x i8] c"XCloseDisplay\00"
@.kat.str.ssl.TLS_client_method = private unnamed_addr constant [18 x i8] c"TLS_client_method\00"
@.kat.str.ssl.SSL_CTX_new = private unnamed_addr constant [12 x i8] c"SSL_CTX_new\00"
@.kat.str.ssl.SSL_new = private unnamed_addr constant [8 x i8] c"SSL_new\00"
@.kat.str.ssl.SSL_set_fd = private unnamed_addr constant [11 x i8] c"SSL_set_fd\00"
@.kat.str.ssl.SSL_connect = private unnamed_addr constant [12 x i8] c"SSL_connect\00"
@.kat.str.ssl.SSL_write = private unnamed_addr constant [10 x i8] c"SSL_write\00"
@.kat.str.ssl.SSL_read = private unnamed_addr constant [9 x i8] c"SSL_read\00"
@.kat.str.ssl.SSL_shutdown = private unnamed_addr constant [13 x i8] c"SSL_shutdown\00"
@.kat.str.ssl.SSL_free = private unnamed_addr constant [9 x i8] c"SSL_free\00"
@.kat.str.ssl.SSL_CTX_free = private unnamed_addr constant [13 x i8] c"SSL_CTX_free\00"
@.kat.str.ssl.SSL_ctrl = private unnamed_addr constant [9 x i8] c"SSL_ctrl\00"
@.kat.str.ssl.SSL_CTX_set_default_verify_paths = private unnamed_addr constant [33 x i8] c"SSL_CTX_set_default_verify_paths\00"
@.kat.str.ssl.SSL_CTX_set_verify = private unnamed_addr constant [19 x i8] c"SSL_CTX_set_verify\00"
@.kat.str.ssl.SSL_set1_host = private unnamed_addr constant [14 x i8] c"SSL_set1_host\00"
@kat_llvm_gui_dpy = global ptr null
@kat_llvm_gui_win = global i64 0
@kat_llvm_gui_gc = global ptr null
@kat_llvm_gui_wm_delete = global i64 0
@kat_llvm_gui_mx = global i64 0
@kat_llvm_gui_my = global i64 0
@kat_llvm_gui_w = global i64 0
@kat_llvm_gui_h = global i64 0
@kat_llvm_gui_XOpenDisplay = global ptr null
@kat_llvm_gui_XDefaultScreen = global ptr null
@kat_llvm_gui_XRootWindow = global ptr null
@kat_llvm_gui_XCreateSimpleWindow = global ptr null
@kat_llvm_gui_XMapWindow = global ptr null
@kat_llvm_gui_XStoreName = global ptr null
@kat_llvm_gui_XSelectInput = global ptr null
@kat_llvm_gui_XCreateGC = global ptr null
@kat_llvm_gui_XSetForeground = global ptr null
@kat_llvm_gui_XFillRectangle = global ptr null
@kat_llvm_gui_XDrawString = global ptr null
@kat_llvm_gui_XFlush = global ptr null
@kat_llvm_gui_XPending = global ptr null
@kat_llvm_gui_XNextEvent = global ptr null
@kat_llvm_gui_XInternAtom = global ptr null
@kat_llvm_gui_XSetWMProtocols = global ptr null
@kat_llvm_gui_XLookupKeysym = global ptr null
@kat_llvm_gui_XCloseDisplay = global ptr null

define i64 @kat_llvm_tcp_listen(i64 %port) {
entry:
  %pneg = icmp slt i64 %port, 0
  %pbig = icmp sgt i64 %port, 65535
  %pbad = or i1 %pneg, %pbig
  br i1 %pbad, label %pfail, label %pgo
pfail:
  ret i64 -1
pgo:
  %s = call i32 @socket(i32 2, i32 1, i32 0)
  %bad = icmp slt i32 %s, 0
  br i1 %bad, label %fail, label %opts
fail:
  ret i64 -1
opts:
  %yes = alloca i32
  store i32 1, ptr %yes
  call i32 @setsockopt(i32 %s, i32 1, i32 2, ptr %yes, i32 4)
  %addr = alloca [16 x i8]
  call ptr @memset(ptr %addr, i32 0, i64 16)
  store i16 2, ptr %addr
  %p32 = trunc i64 %port to i32
  %lo = and i32 %p32, 255
  %hi = lshr i32 %p32, 8
  %hi8 = and i32 %hi, 255
  %sw1 = shl i32 %lo, 8
  %sw = or i32 %sw1, %hi8
  %sw16 = trunc i32 %sw to i16
  %portp = getelementptr i8, ptr %addr, i64 2
  store i16 %sw16, ptr %portp
  %br = call i32 @bind(i32 %s, ptr %addr, i32 16)
  %bok = icmp eq i32 %br, 0
  br i1 %bok, label %listen, label %closefail
listen:
  %lr = call i32 @listen(i32 %s, i32 16)
  %lok = icmp eq i32 %lr, 0
  br i1 %lok, label %ok, label %closefail
closefail:
  call i32 @close(i32 %s)
  ret i64 -1
ok:
  %v = sext i32 %s to i64
  %t = call i64 @kat_fd_track(i64 %v)
  ret i64 %t
}

define i64 @kat_llvm_tcp_accept(i64 %fd) {
entry:
  %live = call i1 @kat_llvm_fd_live(i64 %fd)
  br i1 %live, label %doaccept, label %fail
doaccept:
  %f = trunc i64 %fd to i32
  %s = call i32 @accept(i32 %f, ptr null, ptr null)
  %bad = icmp slt i32 %s, 0
  br i1 %bad, label %fail, label %ok
fail:
  ret i64 -1
ok:
  %v = sext i32 %s to i64
  %t = call i64 @kat_fd_track(i64 %v)
  ret i64 %t
}

define i64 @kat_llvm_tcp_port(i64 %fd) {
entry:
  %live = call i1 @kat_llvm_fd_live(i64 %fd)
  br i1 %live, label %doport, label %fail
doport:
  %addr = alloca [16 x i8]
  %lenp = alloca i32
  store i32 16, ptr %lenp
  %f = trunc i64 %fd to i32
  %r = call i32 @getsockname(i32 %f, ptr %addr, ptr %lenp)
  %bad = icmp ne i32 %r, 0
  br i1 %bad, label %fail, label %ok
fail:
  ret i64 -1
ok:
  %portp = getelementptr i8, ptr %addr, i64 2
  %sw16 = load i16, ptr %portp
  %sw = zext i16 %sw16 to i32
  %lo = and i32 %sw, 255
  %hi = lshr i32 %sw, 8
  %p1 = shl i32 %lo, 8
  %p = or i32 %p1, %hi
  %v = zext i32 %p to i64
  ret i64 %v
}

define i1 @kat_llvm_tcp_send(i64 %fd, ptr %data) {
entry:
  %live = call i1 @kat_llvm_fd_live(i64 %fd)
  br i1 %live, label %dosend, label %fail
dosend:
  %n = call i64 @strlen(ptr %data)
  %sentp = alloca i64
  store i64 0, ptr %sentp
  br label %loop
loop:
  %sent = load i64, ptr %sentp
  %done = icmp sge i64 %sent, %n
  br i1 %done, label %ok, label %send
send:
  %f = trunc i64 %fd to i32
  %src = getelementptr i8, ptr %data, i64 %sent
  %left = sub i64 %n, %sent
  %r = call i64 @send(i32 %f, ptr %src, i64 %left, i32 0)
  %bad = icmp sle i64 %r, 0
  br i1 %bad, label %fail, label %step
step:
  %ns = add i64 %sent, %r
  store i64 %ns, ptr %sentp
  br label %loop
ok:
  ret i1 true
fail:
  ret i1 false
}

; Slice 45: recv max capped at 64MiB (i64-max overflowed the
; alloc and segfaulted), fd validated before allocating.
define ptr @kat_llvm_tcp_recv(i64 %fd, i64 %max) {
entry:
  %small = icmp sle i64 %max, 0
  %cap0 = select i1 %small, i64 4096, i64 %max
  %big = icmp sgt i64 %cap0, 67108864
  %cap = select i1 %big, i64 67108864, i64 %cap0
  %live = call i1 @kat_llvm_fd_live(i64 %fd)
  br i1 %live, label %dorecv, label %dead
dead:
  %empty = call ptr @kat_gc_malloc(i64 1)
  store i8 0, ptr %empty
  ret ptr %empty
dorecv:
  %alloc = add i64 %cap, 1
  %buf = call ptr @kat_gc_malloc(i64 %alloc)
  %f = trunc i64 %fd to i32
  %r = call i64 @recv(i32 %f, ptr %buf, i64 %cap, i32 0)
  %neg = icmp slt i64 %r, 0
  %n = select i1 %neg, i64 0, i64 %r
  %end = getelementptr i8, ptr %buf, i64 %n
  store i8 0, ptr %end
  ret ptr %buf
}

define void @kat_llvm_tcp_close(i64 %fd) {
entry:
  %was = call i64 @kat_fd_untrack(i64 %fd)
  %neg = icmp eq i64 %was, 0
  br i1 %neg, label %done, label %doclose
doclose:
  %f = trunc i64 %fd to i32
  call i32 @close(i32 %f)
  br label %done
done:
  ret void
}

define void @kat_llvm_fd_close(i64 %fd) {
entry:
  call void @kat_llvm_tcp_close(i64 %fd)
  ret void
}

; Slice 40: UDP datagrams, mirroring the C runtime exactly --
; connected udpConnect (tcpSend/tcpRecv/bufSend/bufRecv work),
; last-sender globals, sendto with the EPERM connect+send
; fallback for sandboxes that refuse sendto.
define void @kat_llvm_udp_note_from(ptr %ss) {
entry:
  store i8 0, ptr @kat_llvm_udp_from_host_buf
  store i64 -1, ptr @kat_llvm_udp_from_port_v
  %fam16 = load i16, ptr %ss
  %fam = zext i16 %fam16 to i32
  %is4 = icmp eq i32 %fam, 2
  br i1 %is4, label %v4, label %check6
v4:
  %addr4 = getelementptr i8, ptr %ss, i64 4
  call ptr @inet_ntop(i32 2, ptr %addr4, ptr @kat_llvm_udp_from_host_buf, i32 64)
  br label %port
check6:
  %is6 = icmp eq i32 %fam, 10
  br i1 %is6, label %v6, label %done
v6:
  %addr6 = getelementptr i8, ptr %ss, i64 8
  call ptr @inet_ntop(i32 10, ptr %addr6, ptr @kat_llvm_udp_from_host_buf, i32 64)
  br label %port
port:
  %pp = getelementptr i8, ptr %ss, i64 2
  %b0v = load i8, ptr %pp
  %b0 = zext i8 %b0v to i64
  %pp1 = getelementptr i8, ptr %ss, i64 3
  %b1v = load i8, ptr %pp1
  %b1 = zext i8 %b1v to i64
  %hi = shl i64 %b0, 8
  %portv = or i64 %hi, %b1
  store i64 %portv, ptr @kat_llvm_udp_from_port_v
  br label %done
done:
  ret void
}

define i1 @kat_llvm_udp_resolve(ptr %host, i64 %port, ptr %out, ptr %outlen) {
entry:
  %pneg = icmp slt i64 %port, 0
  %pbig = icmp sgt i64 %port, 65535
  %pbad = or i1 %pneg, %pbig
  br i1 %pbad, label %pfail, label %pgo
pfail:
  ret i1 false
pgo:
  %portstr = alloca [16 x i8]
  call i32 (ptr, i64, ptr, ...) @snprintf(ptr %portstr, i64 16, ptr @.kat.fmt.port, i64 %port)
  %hints = alloca [48 x i8]
  call ptr @memset(ptr %hints, i32 0, i64 48)
  %socktypep = getelementptr i8, ptr %hints, i64 8
  store i32 2, ptr %socktypep
  %resp = alloca ptr
  store ptr null, ptr %resp
  %gr = call i32 @getaddrinfo(ptr %host, ptr %portstr, ptr %hints, ptr %resp)
  %gok = icmp eq i32 %gr, 0
  br i1 %gok, label %copy, label %fail
fail:
  ret i1 false
copy:
  %res = load ptr, ptr %resp
  %null = icmp eq ptr %res, null
  br i1 %null, label %fail, label %docopy
docopy:
  %lenp = getelementptr i8, ptr %res, i64 16
  %len = load i32, ptr %lenp
  %addrp = getelementptr i8, ptr %res, i64 24
  %addr = load ptr, ptr %addrp
  %len64 = zext i32 %len to i64
  call ptr @memcpy(ptr %out, ptr %addr, i64 %len64)
  store i32 %len, ptr %outlen
  call void @freeaddrinfo(ptr %res)
  ret i1 true
}

define i1 @kat_llvm_udp_send_datagram(i64 %fd, ptr %data, i64 %n, ptr %dst, i32 %dstlen) {
entry:
  %f = trunc i64 %fd to i32
  %r = call i64 @sendto(i32 %f, ptr %data, i64 %n, i32 0, ptr %dst, i32 %dstlen)
  %neg = icmp slt i64 %r, 0
  br i1 %neg, label %checkerr, label %sent
sent:
  %ok = icmp eq i64 %r, %n
  ret i1 %ok
checkerr:
  %ep = call ptr @__errno_location()
  %e = load i32, ptr %ep
  %eperm = icmp eq i32 %e, 1
  %eacces = icmp eq i32 %e, 13
  %retry = or i1 %eperm, %eacces
  br i1 %retry, label %fallback, label %fail
fail:
  ret i1 false
fallback:
  %peer = alloca [128 x i8]
  %peerlenp = alloca i32
  store i32 128, ptr %peerlenp
  %gpr = call i32 @getpeername(i32 %f, ptr %peer, ptr %peerlenp)
  %hadpeer = icmp eq i32 %gpr, 0
  %local = alloca [128 x i8]
  %locallenp = alloca i32
  store i32 128, ptr %locallenp
  %glr = call i32 @getsockname(i32 %f, ptr %local, ptr %locallenp)
  %hadlocal = icmp eq i32 %glr, 0
  %cr = call i32 @connect(i32 %f, ptr %dst, i32 %dstlen)
  %cok = icmp eq i32 %cr, 0
  br i1 %cok, label %dosend, label %fail
dosend:
  %s = call i64 @send(i32 %f, ptr %data, i64 %n, i32 0)
  br i1 %hadpeer, label %restorepeer, label %disconnect
restorepeer:
  %peerlen = load i32, ptr %peerlenp
  call i32 @connect(i32 %f, ptr %peer, i32 %peerlen)
  br label %result
disconnect:
  %uns = alloca [16 x i8]
  call ptr @memset(ptr %uns, i32 0, i64 16)
  call i32 @connect(i32 %f, ptr %uns, i32 16)
  br i1 %hadlocal, label %rebind, label %result
rebind:
  %lp = getelementptr i8, ptr %local, i64 2
  %lport = load i16, ptr %lp
  %hasport = icmp ne i16 %lport, 0
  br i1 %hasport, label %dobind, label %result
dobind:
  %locallen = load i32, ptr %locallenp
  call i32 @bind(i32 %f, ptr %local, i32 %locallen)
  br label %result
result:
  %ok2 = icmp eq i64 %s, %n
  ret i1 %ok2
}

define i64 @kat_llvm_udp_bind(i64 %port) {
entry:
  %neg = icmp slt i64 %port, 0
  %big = icmp sgt i64 %port, 65535
  %rangebad = or i1 %neg, %big
  br i1 %rangebad, label %fail, label %makesock
fail:
  ret i64 -1
makesock:
  %s = call i32 @socket(i32 2, i32 2, i32 0)
  %bad = icmp slt i32 %s, 0
  br i1 %bad, label %fail, label %opts
opts:
  %yes = alloca i32
  store i32 1, ptr %yes
  call i32 @setsockopt(i32 %s, i32 1, i32 2, ptr %yes, i32 4)
  %addr = alloca [16 x i8]
  call ptr @memset(ptr %addr, i32 0, i64 16)
  store i16 2, ptr %addr
  %p32 = trunc i64 %port to i32
  %lo = and i32 %p32, 255
  %hi = lshr i32 %p32, 8
  %hi8 = and i32 %hi, 255
  %sw1 = shl i32 %lo, 8
  %sw = or i32 %sw1, %hi8
  %sw16 = trunc i32 %sw to i16
  %portp = getelementptr i8, ptr %addr, i64 2
  store i16 %sw16, ptr %portp
  %br = call i32 @bind(i32 %s, ptr %addr, i32 16)
  %bok = icmp eq i32 %br, 0
  br i1 %bok, label %ok, label %closefail
closefail:
  call i32 @close(i32 %s)
  ret i64 -1
ok:
  %v = sext i32 %s to i64
  %t = call i64 @kat_fd_track(i64 %v)
  ret i64 %t
}

define i64 @kat_llvm_udp_connect(ptr %host, i64 %port) {
entry:
  %pneg = icmp slt i64 %port, 0
  %pbig = icmp sgt i64 %port, 65535
  %pbad = or i1 %pneg, %pbig
  br i1 %pbad, label %pfail, label %pgo
pfail:
  ret i64 -1
pgo:
  %portstr = alloca [16 x i8]
  call i32 (ptr, i64, ptr, ...) @snprintf(ptr %portstr, i64 16, ptr @.kat.fmt.port, i64 %port)
  %hints = alloca [48 x i8]
  call ptr @memset(ptr %hints, i32 0, i64 48)
  %socktypep = getelementptr i8, ptr %hints, i64 8
  store i32 2, ptr %socktypep
  %resp = alloca ptr
  store ptr null, ptr %resp
  %gr = call i32 @getaddrinfo(ptr %host, ptr %portstr, ptr %hints, ptr %resp)
  %gok = icmp eq i32 %gr, 0
  br i1 %gok, label %init, label %fail
fail:
  ret i64 -1
init:
  %res = load ptr, ptr %resp
  %aip = alloca ptr
  store ptr %res, ptr %aip
  %fdp = alloca i64
  store i64 -1, ptr %fdp
  br label %loop
loop:
  %ai = load ptr, ptr %aip
  %null = icmp eq ptr %ai, null
  br i1 %null, label %done, label %try
try:
  %famp = getelementptr i8, ptr %ai, i64 4
  %fam = load i32, ptr %famp
  %typep = getelementptr i8, ptr %ai, i64 8
  %type = load i32, ptr %typep
  %protop = getelementptr i8, ptr %ai, i64 12
  %proto = load i32, ptr %protop
  %s = call i32 @socket(i32 %fam, i32 %type, i32 %proto)
  %sbad = icmp slt i32 %s, 0
  br i1 %sbad, label %next, label %conn
conn:
  %addrp = getelementptr i8, ptr %ai, i64 24
  %addr = load ptr, ptr %addrp
  %lenp = getelementptr i8, ptr %ai, i64 16
  %len = load i32, ptr %lenp
  %cr = call i32 @connect(i32 %s, ptr %addr, i32 %len)
  %cok = icmp eq i32 %cr, 0
  br i1 %cok, label %hit, label %miss
hit:
  %sv = sext i32 %s to i64
  store i64 %sv, ptr %fdp
  br label %done
miss:
  call i32 @close(i32 %s)
  br label %next
next:
  %nextp = getelementptr i8, ptr %ai, i64 40
  %nxt = load ptr, ptr %nextp
  store ptr %nxt, ptr %aip
  br label %loop
done:
  call void @freeaddrinfo(ptr %res)
  %fd = load i64, ptr %fdp
  %t = call i64 @kat_fd_track(i64 %fd)
  ret i64 %t
}

define i1 @kat_llvm_udp_send_to(i64 %fd, ptr %host, i64 %port, ptr %data) {
entry:
  %live = call i1 @kat_llvm_fd_live(i64 %fd)
  br i1 %live, label %resolve, label %fail
fail:
  ret i1 false
resolve:
  %dst = alloca [128 x i8]
  %dstlenp = alloca i32
  store i32 0, ptr %dstlenp
  %rok = call i1 @kat_llvm_udp_resolve(ptr %host, i64 %port, ptr %dst, ptr %dstlenp)
  br i1 %rok, label %dosend, label %fail
dosend:
  %n = call i64 @strlen(ptr %data)
  %dstlen = load i32, ptr %dstlenp
  %ok = call i1 @kat_llvm_udp_send_datagram(i64 %fd, ptr %data, i64 %n, ptr %dst, i32 %dstlen)
  ret i1 %ok
}

define ptr @kat_llvm_udp_recv_from(i64 %fd, i64 %max) {
entry:
  %small = icmp sle i64 %max, 0
  %cap0 = select i1 %small, i64 4096, i64 %max
  %big = icmp sgt i64 %cap0, 67108864
  %cap = select i1 %big, i64 67108864, i64 %cap0
  %live = call i1 @kat_llvm_fd_live(i64 %fd)
  br i1 %live, label %dorecv, label %clear
dorecv:
  %alloc = add i64 %cap, 1
  %buf = call ptr @kat_gc_malloc(i64 %alloc)
  %src = alloca [128 x i8]
  %srclenp = alloca i32
  store i32 128, ptr %srclenp
  %f = trunc i64 %fd to i32
  %r = call i64 @recvfrom(i32 %f, ptr %buf, i64 %cap, i32 0, ptr %src, ptr %srclenp)
  %neg = icmp slt i64 %r, 0
  br i1 %neg, label %clear, label %note
clear:
  store i8 0, ptr @kat_llvm_udp_from_host_buf
  store i64 -1, ptr @kat_llvm_udp_from_port_v
  %empty = call ptr @kat_gc_malloc(i64 1)
  store i8 0, ptr %empty
  ret ptr %empty
note:
  call void @kat_llvm_udp_note_from(ptr %src)
  %end = getelementptr i8, ptr %buf, i64 %r
  store i8 0, ptr %end
  ret ptr %buf
}

define ptr @kat_llvm_udp_from_host() {
entry:
  %n = call i64 @strlen(ptr @kat_llvm_udp_from_host_buf)
  %alloc = add i64 %n, 1
  %buf = call ptr @kat_gc_malloc(i64 %alloc)
  call ptr @memcpy(ptr %buf, ptr @kat_llvm_udp_from_host_buf, i64 %alloc)
  ret ptr %buf
}

define i64 @kat_llvm_udp_from_port() {
entry:
  %v = load i64, ptr @kat_llvm_udp_from_port_v
  ret i64 %v
}

; Slice 42: live-socket validation (registry in llvm_gc.c,
; mirroring the C runtime). Only Kat-created sockets operate;
; bogus/stdio/closed handles are no-ops / defaults.
define i1 @kat_llvm_fd_live(i64 %fd) {
entry:
  %live = call i64 @kat_fd_is_live(i64 %fd)
  %ok = icmp ne i64 %live, 0
  ret i1 %ok
}

define i1 @kat_llvm_buf_live(i64 %h) {
entry:
  %pos = icmp sgt i64 %h, 0
  br i1 %pos, label %check, label %dead
dead:
  ret i1 false
check:
  %p = inttoptr i64 %h to ptr
  %live = call i64 @kat_gc_is_live(ptr %p)
  %ok = icmp ne i64 %live, 0
  ret i1 %ok
}

define i1 @kat_llvm_buf_udp_send_to(i64 %fd, i64 %h, i64 %n, ptr %host, i64 %port) {
entry:
  %fdlive = call i1 @kat_llvm_fd_live(i64 %fd)
  %fdneg = xor i1 %fdlive, true
  %hlive = call i1 @kat_llvm_buf_live(i64 %h)
  %hbad = xor i1 %hlive, true
  %nneg = icmp slt i64 %n, 0
  %bad1 = or i1 %fdneg, %hbad
  %bad = or i1 %bad1, %nneg
  br i1 %bad, label %fail, label %check
fail:
  ret i1 false
check:
  %b = inttoptr i64 %h to ptr
  %cap = load i64, ptr %b
  %over = icmp sgt i64 %n, %cap
  %len = select i1 %over, i64 %cap, i64 %n
  %dst = alloca [128 x i8]
  %dstlenp = alloca i32
  store i32 0, ptr %dstlenp
  %rok = call i1 @kat_llvm_udp_resolve(ptr %host, i64 %port, ptr %dst, ptr %dstlenp)
  br i1 %rok, label %dosend, label %fail
dosend:
  %data = getelementptr i8, ptr %b, i64 8
  %dstlen = load i32, ptr %dstlenp
  %ok = call i1 @kat_llvm_udp_send_datagram(i64 %fd, ptr %data, i64 %len, ptr %dst, i32 %dstlen)
  ret i1 %ok
}

define i64 @kat_llvm_buf_udp_recv(i64 %fd, i64 %h) {
entry:
  %hlive = call i1 @kat_llvm_buf_live(i64 %h)
  %fdlive = call i1 @kat_llvm_fd_live(i64 %fd)
  %both = and i1 %hlive, %fdlive
  %hbad = xor i1 %both, true
  br i1 %hbad, label %fail, label %dorecv
fail:
  store i8 0, ptr @kat_llvm_udp_from_host_buf
  store i64 -1, ptr @kat_llvm_udp_from_port_v
  ret i64 -1
dorecv:
  %b = inttoptr i64 %h to ptr
  %cap = load i64, ptr %b
  %data = getelementptr i8, ptr %b, i64 8
  %src = alloca [128 x i8]
  %srclenp = alloca i32
  store i32 128, ptr %srclenp
  %f = trunc i64 %fd to i32
  %r = call i64 @recvfrom(i32 %f, ptr %data, i64 %cap, i32 0, ptr %src, ptr %srclenp)
  %neg = icmp slt i64 %r, 0
  br i1 %neg, label %clear, label %note
clear:
  store i8 0, ptr @kat_llvm_udp_from_host_buf
  store i64 -1, ptr @kat_llvm_udp_from_port_v
  ret i64 -1
note:
  call void @kat_llvm_udp_note_from(ptr %src)
  ret i64 %r
}

define i64 @kat_llvm_tcp_connect(ptr %host, i64 %port) {
entry:
  %pneg = icmp slt i64 %port, 0
  %pbig = icmp sgt i64 %port, 65535
  %pbad = or i1 %pneg, %pbig
  br i1 %pbad, label %pfail, label %pgo
pfail:
  ret i64 -1
pgo:
  %portstr = alloca [16 x i8]
  call i32 (ptr, i64, ptr, ...) @snprintf(ptr %portstr, i64 16, ptr @.kat.fmt.port, i64 %port)
  %hints = alloca [48 x i8]
  call ptr @memset(ptr %hints, i32 0, i64 48)
  %socktypep = getelementptr i8, ptr %hints, i64 8
  store i32 1, ptr %socktypep
  %resp = alloca ptr
  store ptr null, ptr %resp
  %gr = call i32 @getaddrinfo(ptr %host, ptr %portstr, ptr %hints, ptr %resp)
  %gok = icmp eq i32 %gr, 0
  br i1 %gok, label %init, label %fail
fail:
  ret i64 -1
init:
  %res = load ptr, ptr %resp
  %aip = alloca ptr
  store ptr %res, ptr %aip
  %fdp = alloca i64
  store i64 -1, ptr %fdp
  br label %loop
loop:
  %ai = load ptr, ptr %aip
  %null = icmp eq ptr %ai, null
  br i1 %null, label %done, label %try
try:
  %famp = getelementptr i8, ptr %ai, i64 4
  %fam = load i32, ptr %famp
  %typep = getelementptr i8, ptr %ai, i64 8
  %type = load i32, ptr %typep
  %protop = getelementptr i8, ptr %ai, i64 12
  %proto = load i32, ptr %protop
  %s = call i32 @socket(i32 %fam, i32 %type, i32 %proto)
  %sbad = icmp slt i32 %s, 0
  br i1 %sbad, label %next, label %conn
conn:
  %addrp = getelementptr i8, ptr %ai, i64 24
  %addr = load ptr, ptr %addrp
  %lenp = getelementptr i8, ptr %ai, i64 16
  %len = load i32, ptr %lenp
  %cr = call i32 @connect(i32 %s, ptr %addr, i32 %len)
  %cok = icmp eq i32 %cr, 0
  br i1 %cok, label %hit, label %miss
hit:
  %sv = sext i32 %s to i64
  store i64 %sv, ptr %fdp
  br label %done
miss:
  call i32 @close(i32 %s)
  br label %next
next:
  %nextp = getelementptr i8, ptr %ai, i64 40
  %nxt = load ptr, ptr %nextp
  store ptr %nxt, ptr %aip
  br label %loop
done:
  call void @freeaddrinfo(ptr %res)
  %fd = load i64, ptr %fdp
  %t = call i64 @kat_fd_track(i64 %fd)
  ret i64 %t
}

define i64 @kat_llvm_buf_new(i64 %cap) {
entry:
  %huge = icmp sgt i64 %cap, 268435456
  br i1 %huge, label %toobig, label %make
toobig:
  ret i64 -1
make:
  %small = icmp sle i64 %cap, 0
  %c = select i1 %small, i64 4096, i64 %cap
  %alloc = add i64 %c, 16
  %b = call ptr @kat_gc_malloc(i64 %alloc)
  store i64 %c, ptr %b
  %h = ptrtoint ptr %b to i64
  ret i64 %h
}

define void @kat_llvm_buf_free(i64 %h) {
entry:
  %pos = icmp sgt i64 %h, 0
  br i1 %pos, label %dofree, label %done
dofree:
  %b = inttoptr i64 %h to ptr
  call void @kat_gc_free_buf(ptr %b)
  br label %done
done:
  ret void
}

define i64 @kat_llvm_buf_cap(i64 %h) {
entry:
  %pos = call i1 @kat_llvm_buf_live(i64 %h)
  br i1 %pos, label %ok, label %zero
zero:
  ret i64 0
ok:
  %b = inttoptr i64 %h to ptr
  %cap = load i64, ptr %b
  ret i64 %cap
}

define i64 @kat_llvm_buf_get(i64 %h, i64 %i) {
entry:
  %pos = call i1 @kat_llvm_buf_live(i64 %h)
  br i1 %pos, label %check, label %zero
zero:
  ret i64 0
check:
  %b = inttoptr i64 %h to ptr
  %cap = load i64, ptr %b
  %neg = icmp slt i64 %i, 0
  %big = icmp sge i64 %i, %cap
  %bad = or i1 %neg, %big
  br i1 %bad, label %zero, label %ok
ok:
  %off = add i64 %i, 8
  %p = getelementptr i8, ptr %b, i64 %off
  %v8 = load i8, ptr %p
  %v = zext i8 %v8 to i64
  ret i64 %v
}

define void @kat_llvm_buf_set(i64 %h, i64 %i, i64 %v) {
entry:
  %pos = call i1 @kat_llvm_buf_live(i64 %h)
  br i1 %pos, label %check, label %done
check:
  %b = inttoptr i64 %h to ptr
  %cap = load i64, ptr %b
  %neg = icmp slt i64 %i, 0
  %big = icmp sge i64 %i, %cap
  %bad = or i1 %neg, %big
  br i1 %bad, label %done, label %ok
ok:
  %off = add i64 %i, 8
  %p = getelementptr i8, ptr %b, i64 %off
  %v8 = trunc i64 %v to i8
  store i8 %v8, ptr %p
  br label %done
done:
  ret void
}

define i64 @kat_llvm_buf_load_file(ptr %path) {
entry:
  %f = call ptr @fopen(ptr %path, ptr @.kat.str.rb)
  %null = icmp eq ptr %f, null
  br i1 %null, label %fail, label %seek
fail:
  ret i64 -1
seek:
  call i32 @fseek(ptr %f, i64 0, i32 2)
  %n = call i64 @ftell(ptr %f)
  call i32 @fseek(ptr %f, i64 0, i32 0)
  %badn = icmp slt i64 %n, 0
  br i1 %badn, label %closefail, label %make
closefail:
  call i32 @fclose(ptr %f)
  ret i64 -1
make:
  %pos = icmp sgt i64 %n, 0
  %cap0 = select i1 %pos, i64 %n, i64 1
  %h = call i64 @kat_llvm_buf_new(i64 %cap0)
  %hbad = icmp slt i64 %h, 0
  br i1 %hbad, label %closefail, label %makeok
makeok:
  %b = inttoptr i64 %h to ptr
  store i64 %n, ptr %b
  br i1 %pos, label %read, label %done
read:
  %data = getelementptr i8, ptr %b, i64 8
  %got = call i64 @fread(ptr %data, i64 1, i64 %n, ptr %f)
  %short = icmp ne i64 %got, %n
  br i1 %short, label %shortfail, label %done
shortfail:
  call void @kat_llvm_buf_free(i64 %h)
  call i32 @fclose(ptr %f)
  ret i64 -1
done:
  call i32 @fclose(ptr %f)
  ret i64 %h
}

define i1 @kat_llvm_buf_save_file(i64 %h, ptr %path, i64 %n) {
entry:
  %pos = call i1 @kat_llvm_buf_live(i64 %h)
  br i1 %pos, label %check, label %fail
fail:
  ret i1 false
check:
  %b = inttoptr i64 %h to ptr
  %cap = load i64, ptr %b
  %neg = icmp slt i64 %n, 0
  %big = icmp sgt i64 %n, %cap
  %clamp = or i1 %neg, %big
  %len = select i1 %clamp, i64 %cap, i64 %n
  %f = call ptr @fopen(ptr %path, ptr @.kat.str.wb)
  %null = icmp eq ptr %f, null
  br i1 %null, label %fail, label %write
write:
  %zero = icmp eq i64 %len, 0
  br i1 %zero, label %closeok, label %dowrite
dowrite:
  %data = getelementptr i8, ptr %b, i64 8
  %wrote = call i64 @fwrite(ptr %data, i64 1, i64 %len, ptr %f)
  %okw = icmp eq i64 %wrote, %len
  call i32 @fclose(ptr %f)
  ret i1 %okw
closeok:
  call i32 @fclose(ptr %f)
  ret i1 true
}

define ptr @kat_llvm_zlib() {
entry:
  %tried = load i64, ptr @kat_llvm_zlib_tried
  %done = icmp ne i64 %tried, 0
  br i1 %done, label %ret, label %try1
try1:
  store i64 1, ptr @kat_llvm_zlib_tried
  %l1 = call ptr @dlopen(ptr @.kat.str.libz1, i32 2)
  %n1 = icmp eq ptr %l1, null
  br i1 %n1, label %try2, label %store1
store1:
  store ptr %l1, ptr @kat_llvm_zlib_lib
  br label %ret
try2:
  %l2 = call ptr @dlopen(ptr @.kat.str.libz, i32 2)
  %n2 = icmp eq ptr %l2, null
  br i1 %n2, label %try3, label %store2
store2:
  store ptr %l2, ptr @kat_llvm_zlib_lib
  br label %ret
try3:
  %l3 = call ptr @dlopen(ptr @.kat.str.libzdylib, i32 2)
  store ptr %l3, ptr @kat_llvm_zlib_lib
  br label %ret
ret:
  %lib = load ptr, ptr @kat_llvm_zlib_lib
  ret ptr %lib
}

define i64 @kat_llvm_buf_zlib_decompress(i64 %src, i64 %off, i64 %len, i64 %outcap) {
entry:
  %lib = call ptr @kat_llvm_zlib()
  %nolib = icmp eq ptr %lib, null
  %srclive = call i1 @kat_llvm_buf_live(i64 %src)
  %badsrc = xor i1 %srclive, true
  %badcap = icmp sle i64 %outcap, 0
  %bad1 = or i1 %nolib, %badsrc
  %bad = or i1 %bad1, %badcap
  br i1 %bad, label %fail, label %sym
fail:
  ret i64 -1
sym:
  %fn = call ptr @dlsym(ptr %lib, ptr @.kat.str.uncompress)
  %nofn = icmp eq ptr %fn, null
  br i1 %nofn, label %fail, label %check
check:
  %s = inttoptr i64 %src to ptr
  %scap = load i64, ptr %s
  %negoff = icmp slt i64 %off, 0
  %neglen = icmp slt i64 %len, 0
  %room = sub i64 %scap, %off
  %over1 = icmp sgt i64 %off, %scap
  %over2 = icmp sgt i64 %len, %room
  %over = or i1 %over1, %over2
  %bad2 = or i1 %negoff, %neglen
  %bad3 = or i1 %bad2, %over
  br i1 %bad3, label %fail, label %make
make:
  %h = call i64 @kat_llvm_buf_new(i64 %outcap)
  %hbad = icmp slt i64 %h, 0
  br i1 %hbad, label %fail, label %makeok
makeok:
  %b = inttoptr i64 %h to ptr
  %outlenp = alloca i64
  store i64 %outcap, ptr %outlenp
  %dst = getelementptr i8, ptr %b, i64 8
  %srcoff = add i64 %off, 8
  %srcp = getelementptr i8, ptr %s, i64 %srcoff
  %r = call i32 %fn(ptr %dst, ptr %outlenp, ptr %srcp, i64 %len)
  %rok = icmp eq i32 %r, 0
  br i1 %rok, label %ok, label %freefail
freefail:
  call void @kat_llvm_buf_free(i64 %h)
  ret i64 -1
ok:
  %outlen = load i64, ptr %outlenp
  store i64 %outlen, ptr %b
  ret i64 %h
}

define i64 @kat_llvm_buf_zlib_compress(i64 %src, i64 %len, i64 %level) {
entry:
  %lib = call ptr @kat_llvm_zlib()
  %nolib = icmp eq ptr %lib, null
  %srclive = call i1 @kat_llvm_buf_live(i64 %src)
  %badsrc = xor i1 %srclive, true
  %badlen = icmp slt i64 %len, 0
  %bad1 = or i1 %nolib, %badsrc
  %bad = or i1 %bad1, %badlen
  br i1 %bad, label %fail, label %sym
fail:
  ret i64 -1
sym:
  %boundfn = call ptr @dlsym(ptr %lib, ptr @.kat.str.compressbound)
  %fn = call ptr @dlsym(ptr %lib, ptr @.kat.str.compress2)
  %nob = icmp eq ptr %boundfn, null
  %nof = icmp eq ptr %fn, null
  %nosym = or i1 %nob, %nof
  br i1 %nosym, label %fail, label %make
make:
  %s = inttoptr i64 %src to ptr
  %scap = load i64, ptr %s
  %big = icmp sgt i64 %len, %scap
  %clen = select i1 %big, i64 %scap, i64 %len
  %bound = call i64 %boundfn(i64 %clen)
  %h = call i64 @kat_llvm_buf_new(i64 %bound)
  %hbad = icmp slt i64 %h, 0
  br i1 %hbad, label %fail, label %makeok
makeok:
  %b = inttoptr i64 %h to ptr
  %outlenp = alloca i64
  store i64 %bound, ptr %outlenp
  %dst = getelementptr i8, ptr %b, i64 8
  %srcp = getelementptr i8, ptr %s, i64 8
  %lvl = trunc i64 %level to i32
  %r = call i32 %fn(ptr %dst, ptr %outlenp, ptr %srcp, i64 %clen, i32 %lvl)
  %rok = icmp eq i32 %r, 0
  br i1 %rok, label %ok, label %freefail
freefail:
  call void @kat_llvm_buf_free(i64 %h)
  ret i64 -1
ok:
  %outlen = load i64, ptr %outlenp
  store i64 %outlen, ptr %b
  ret i64 %h
}

define i64 @kat_llvm_buf_recv(i64 %fd, i64 %h) {
entry:
  %hlive = call i1 @kat_llvm_buf_live(i64 %h)
  %fdlive = call i1 @kat_llvm_fd_live(i64 %fd)
  %pos = and i1 %hlive, %fdlive
  br i1 %pos, label %dorecv, label %fail
fail:
  ret i64 -1
dorecv:
  %b = inttoptr i64 %h to ptr
  %cap = load i64, ptr %b
  %data = getelementptr i8, ptr %b, i64 8
  %f = trunc i64 %fd to i32
  %r = call i64 @recv(i32 %f, ptr %data, i64 %cap, i32 0)
  ret i64 %r
}

define i1 @kat_llvm_buf_send(i64 %fd, i64 %h, i64 %n) {
entry:
  %hlive = call i1 @kat_llvm_buf_live(i64 %h)
  %fdlive = call i1 @kat_llvm_fd_live(i64 %fd)
  %pos = and i1 %hlive, %fdlive
  %neg = icmp slt i64 %n, 0
  br i1 %pos, label %checkn, label %fail
fail:
  ret i1 false
checkn:
  br i1 %neg, label %fail, label %sendinit
sendinit:
  %b = inttoptr i64 %h to ptr
  %cap = load i64, ptr %b
  %big = icmp sgt i64 %n, %cap
  %len = select i1 %big, i64 %cap, i64 %n
  %sentp = alloca i64
  store i64 0, ptr %sentp
  br label %loop
loop:
  %sent = load i64, ptr %sentp
  %done = icmp sge i64 %sent, %len
  br i1 %done, label %ok, label %send
send:
  %f = trunc i64 %fd to i32
  %off = add i64 %sent, 8
  %src = getelementptr i8, ptr %b, i64 %off
  %left = sub i64 %len, %sent
  %r = call i64 @send(i32 %f, ptr %src, i64 %left, i32 0)
  %rbad = icmp sle i64 %r, 0
  br i1 %rbad, label %fail, label %step
step:
  %ns = add i64 %sent, %r
  store i64 %ns, ptr %sentp
  br label %loop
ok:
  ret i1 true
}

define i64 @kat_llvm_buf_send_part(i64 %fd, i64 %h, i64 %off, i64 %n) {
entry:
  %hlive = call i1 @kat_llvm_buf_live(i64 %h)
  %fdlive = call i1 @kat_llvm_fd_live(i64 %fd)
  %pos = and i1 %hlive, %fdlive
  br i1 %pos, label %check, label %fail
fail:
  ret i64 -1
check:
  %negoff = icmp slt i64 %off, 0
  %badn = icmp sle i64 %n, 0
  %bad = or i1 %negoff, %badn
  br i1 %bad, label %fail, label %clamp
clamp:
  %b = inttoptr i64 %h to ptr
  %cap = load i64, ptr %b
  %clamped = sub i64 %cap, %off
  %over = icmp sgt i64 %n, %clamped
  %len = select i1 %over, i64 %clamped, i64 %n
  %lenbad = icmp sle i64 %len, 0
  br i1 %lenbad, label %fail, label %send
send:
  %f = trunc i64 %fd to i32
  %srcoff = add i64 %off, 8
  %src = getelementptr i8, ptr %b, i64 %srcoff
  %r = call i64 @send(i32 %f, ptr %src, i64 %len, i32 0)
  %neg = icmp slt i64 %r, 0
  br i1 %neg, label %errcheck, label %ret
errcheck:
  %ep = call ptr @__errno_location()
  %errno = load i32, ptr %ep
  %again = icmp eq i32 %errno, 11
  br i1 %again, label %wouldblock, label %ret
wouldblock:
  ret i64 -2
ret:
  ret i64 %r
}

define i64 @kat_llvm_fd_poll_impl(i64 %a, i64 %b, i64 %wmask, i64 %ms) {
entry:
  %alive = call i1 @kat_llvm_fd_live(i64 %a)
  %aok = select i1 %alive, i64 %a, i64 -1
  %blive = call i1 @kat_llvm_fd_live(i64 %b)
  %bok = select i1 %blive, i64 %b, i64 -1
  %pf = alloca [16 x i8]
  call ptr @memset(ptr %pf, i32 0, i64 16)
  %fa = trunc i64 %aok to i32
  store i32 %fa, ptr %pf
  %wa = and i64 %wmask, 1
  %waon = icmp ne i64 %wa, 0
  %eva = select i1 %waon, i16 5, i16 1
  %evap = getelementptr i8, ptr %pf, i64 4
  store i16 %eva, ptr %evap
  %pf1 = getelementptr i8, ptr %pf, i64 8
  %fb = trunc i64 %bok to i32
  store i32 %fb, ptr %pf1
  %wb = and i64 %wmask, 2
  %wbon = icmp ne i64 %wb, 0
  %evb = select i1 %wbon, i16 5, i16 1
  %evbp = getelementptr i8, ptr %pf, i64 12
  store i16 %evb, ptr %evbp
  %msneg = icmp slt i64 %ms, 0
  %msbig = icmp sgt i64 %ms, 2147483647
  %mscap = select i1 %msbig, i64 2147483647, i64 %ms
  %msclamp = select i1 %msneg, i64 -1, i64 %mscap
  %ms32 = trunc i64 %msclamp to i32
  %r = call i32 @poll(ptr %pf, i64 2, i32 %ms32)
  %bad = icmp sle i32 %r, 0
  br i1 %bad, label %zero, label %mask
zero:
  ret i64 0
mask:
  %revap = getelementptr i8, ptr %pf, i64 6
  %reva = load i16, ptr %revap
  %reva32 = zext i16 %reva to i32
  %revbp = getelementptr i8, ptr %pf, i64 14
  %revb = load i16, ptr %revbp
  %revb32 = zext i16 %revb to i32
  %ain = and i32 %reva32, 1
  %ainon = icmp ne i32 %ain, 0
  %m1 = select i1 %ainon, i64 1, i64 0
  %bin = and i32 %revb32, 1
  %binon = icmp ne i32 %bin, 0
  %m2 = select i1 %binon, i64 2, i64 0
  %ahup = and i32 %reva32, 24
  %ahupon = icmp ne i32 %ahup, 0
  %m4 = select i1 %ahupon, i64 4, i64 0
  %bhup = and i32 %revb32, 24
  %bhupon = icmp ne i32 %bhup, 0
  %m8 = select i1 %bhupon, i64 8, i64 0
  %aout = and i32 %reva32, 4
  %aouton = icmp ne i32 %aout, 0
  %m16 = select i1 %aouton, i64 16, i64 0
  %bout = and i32 %revb32, 4
  %bouton = icmp ne i32 %bout, 0
  %m32 = select i1 %bouton, i64 32, i64 0
  %s1 = or i64 %m1, %m2
  %s2 = or i64 %s1, %m4
  %s3 = or i64 %s2, %m8
  %s4 = or i64 %s3, %m16
  %s5 = or i64 %s4, %m32
  ret i64 %s5
}

define i64 @kat_llvm_fd_poll(i64 %a, i64 %b, i64 %ms) {
entry:
  %r = call i64 @kat_llvm_fd_poll_impl(i64 %a, i64 %b, i64 0, i64 %ms)
  %masked = and i64 %r, 15
  ret i64 %masked
}

define i64 @kat_llvm_fd_poll2(i64 %a, i64 %b, i64 %w, i64 %ms) {
entry:
  %r = call i64 @kat_llvm_fd_poll_impl(i64 %a, i64 %b, i64 %w, i64 %ms)
  ret i64 %r
}

define i1 @kat_llvm_fd_nb(i64 %fd, i1 %on) {
entry:
  %live = call i1 @kat_llvm_fd_live(i64 %fd)
  br i1 %live, label %donb, label %fail
donb:
  %f = trunc i64 %fd to i32
  %fl = call i32 (i32, i32, ...) @fcntl(i32 %f, i32 3)
  %bad = icmp slt i32 %fl, 0
  br i1 %bad, label %fail, label %set
fail:
  ret i1 false
set:
  %with = or i32 %fl, 2048
  %without = and i32 %fl, -2049
  %newfl = select i1 %on, i32 %with, i32 %without
  %r = call i32 (i32, i32, ...) @fcntl(i32 %f, i32 4, i32 %newfl)
  %ok = icmp eq i32 %r, 0
  ret i1 %ok
}

define i1 @kat_llvm_fd_nodelay(i64 %fd) {
entry:
  %live = call i1 @kat_llvm_fd_live(i64 %fd)
  br i1 %live, label %dond, label %fail
fail:
  ret i1 false
dond:
  %yes = alloca i32
  store i32 1, ptr %yes
  %f = trunc i64 %fd to i32
  %r = call i32 @setsockopt(i32 %f, i32 6, i32 1, ptr %yes, i32 4)
  %ok = icmp eq i32 %r, 0
  ret i1 %ok
}

define i1 @kat_llvm_fd_shutdown(i64 %fd, i64 %how) {
entry:
  %hneg = icmp slt i64 %how, 0
  %hbig = icmp sgt i64 %how, 2
  %hbad = or i1 %hneg, %hbig
  br i1 %hbad, label %fail, label %checklive
checklive:
  %live = call i1 @kat_llvm_fd_live(i64 %fd)
  br i1 %live, label %doshut, label %fail
fail:
  ret i1 false
doshut:
  %is0 = icmp eq i64 %how, 0
  %is1 = icmp eq i64 %how, 1
  %h1 = select i1 %is1, i32 1, i32 2
  %h = select i1 %is0, i32 0, i32 %h1
  %f = trunc i64 %fd to i32
  %r = call i32 @shutdown(i32 %f, i32 %h)
  %ok = icmp eq i32 %r, 0
  ret i1 %ok
}

; Slice 43: live-child validation (registry in llvm_gc.c,
; mirroring the C runtime). Only Kat-created children
; (fork/spawn) are waitable/killable; the atfork child
; handler clears the inherited set in the fork child.
define i64 @kat_llvm_fork() {
entry:
  %out = load ptr, ptr @stdout
  call i32 @fflush(ptr %out)
  %err = load ptr, ptr @stderr
  call i32 @fflush(ptr %err)
  %p = call i32 @fork()
  %bad = icmp slt i32 %p, 0
  br i1 %bad, label %fail, label %ok
fail:
  ret i64 -1
ok:
  %v = sext i32 %p to i64
  %t = call i64 @kat_child_track(i64 %v)
  ret i64 %t
}

define i64 @kat_llvm_spawn_cmd(ptr %cmd) {
entry:
  %p = call i32 @fork()
  %bad = icmp slt i32 %p, 0
  br i1 %bad, label %fail, label %check
fail:
  ret i64 -1
check:
  %child = icmp eq i32 %p, 0
  br i1 %child, label %exec, label %parent
exec:
  call i32 (ptr, ptr, ...) @execl(ptr @.kat.str.sh, ptr @.kat.str.shname, ptr @.kat.str.dashc, ptr %cmd, ptr null)
  call void @_exit(i32 127)
  unreachable
parent:
  %v = sext i32 %p to i64
  %t = call i64 @kat_child_track(i64 %v)
  ret i64 %t
}

define i64 @kat_llvm_wait_pid(i64 %pid) {
entry:
  %live = call i64 @kat_child_is_live(i64 %pid)
  %dead = icmp eq i64 %live, 0
  br i1 %dead, label %fail, label %dowait
dowait:
  %stp = alloca i32
  store i32 0, ptr %stp
  %p = trunc i64 %pid to i32
  %r = call i32 @waitpid(i32 %p, ptr %stp, i32 0)
  %bad = icmp slt i32 %r, 0
  br i1 %bad, label %waitfail, label %decode
waitfail:
  %ep = call ptr @__errno_location()
  %errno = load i32, ptr %ep
  %echild = icmp eq i32 %errno, 10
  br i1 %echild, label %untrack, label %fail
untrack:
  call i64 @kat_child_untrack(i64 %pid)
  br label %fail
fail:
  ret i64 -1
decode:
  call i64 @kat_child_untrack(i64 %pid)
  %st = load i32, ptr %stp
  %low = and i32 %st, 127
  %exited = icmp eq i32 %low, 0
  br i1 %exited, label %code, label %fail
code:
  %shifted = lshr i32 %st, 8
  %c = and i32 %shifted, 255
  %v = zext i32 %c to i64
  ret i64 %v
}

define i1 @kat_llvm_kill_pid(i64 %pid, i64 %sig) {
entry:
  %live = call i64 @kat_child_is_live(i64 %pid)
  %dead = icmp eq i64 %live, 0
  %signeg = icmp slt i64 %sig, 0
  %sigbig = icmp sgt i64 %sig, 64
  %sigbad = or i1 %signeg, %sigbig
  %bad = or i1 %dead, %sigbad
  br i1 %bad, label %fail, label %dokill
fail:
  ret i1 false
dokill:
  %p = trunc i64 %pid to i32
  %s = trunc i64 %sig to i32
  %r = call i32 @kill(i32 %p, i32 %s)
  %ok = icmp eq i32 %r, 0
  ret i1 %ok
}

define i64 @kat_llvm_reap() {
entry:
  %np = alloca i64
  store i64 0, ptr %np
  %stp = alloca i32
  br label %loop
loop:
  %r = call i32 @waitpid(i32 -1, ptr %stp, i32 1)
  %more = icmp sgt i32 %r, 0
  br i1 %more, label %step, label %done
step:
  %rv = sext i32 %r to i64
  call i64 @kat_child_untrack(i64 %rv)
  %n = load i64, ptr %np
  %nn = add i64 %n, 1
  store i64 %nn, ptr %np
  br label %loop
done:
  %n2 = load i64, ptr %np
  ret i64 %n2
}

define void @kat_llvm_sig_ignore(i64 %sig) {
entry:
  ; SIGUSR1 (10) is the #nonstrict GC stop-the-world signal
  ; (slice 23): ignoring it would hang the collector, so it
  ; is reserved on this backend and sigIgnore(10) no-ops.
  %isusr1 = icmp eq i64 %sig, 10
  %strict = load i64, ptr @kat_gc_strict
  %nonstrict = icmp eq i64 %strict, 0
  %reserved = and i1 %isusr1, %nonstrict
  %sigbad1 = icmp sle i64 %sig, 0
  %sigbad2 = icmp sgt i64 %sig, 64
  %sigbad = or i1 %sigbad1, %sigbad2
  %skip = or i1 %reserved, %sigbad
  br i1 %skip, label %done, label %apply
apply:
  %s = trunc i64 %sig to i32
  %ign = inttoptr i64 1 to ptr
  call ptr @signal(i32 %s, ptr %ign)
  br label %done
done:
  ret void
}

define i64 @kat_llvm_rss_kb() {
entry:
  %f = call ptr @fopen(ptr @.kat.str.procstatus, ptr @.kat.str.r)
  %null = icmp eq ptr %f, null
  br i1 %null, label %fail, label %init
fail:
  ret i64 -1
init:
  %line = alloca [256 x i8]
  %rss = alloca i64
  store i64 -1, ptr %rss
  br label %loop
loop:
  %got = call ptr @fgets(ptr %line, i32 256, ptr %f)
  %eof = icmp eq ptr %got, null
  br i1 %eof, label %done, label %check
check:
  %cmp = call i32 @strncmp(ptr %line, ptr @.kat.str.vmrss, i64 6)
  %hit = icmp eq i32 %cmp, 0
  br i1 %hit, label %parse, label %loop
parse:
  %num = getelementptr i8, ptr %line, i64 6
  %v = call i64 @strtoll(ptr %num, ptr null, i32 10)
  store i64 %v, ptr %rss
  br label %done
done:
  call i32 @fclose(ptr %f)
  %r = load i64, ptr %rss
  ret i64 %r
}

define i1 @kat_llvm_term_raw(i1 %on) {
entry:
  %rawon = load i64, ptr @kat_llvm_term_raw_on
  %israw = icmp ne i64 %rawon, 0
  br i1 %on, label %wanton, label %wantoff
wanton:
  br i1 %israw, label %ok, label %enable
enable:
  %gr = call i32 @tcgetattr(i32 0, ptr @kat_llvm_term_saved)
  %gok = icmp eq i32 %gr, 0
  br i1 %gok, label %mangle, label %fail
fail:
  ret i1 false
mangle:
  %raw = alloca [128 x i8]
  call ptr @memcpy(ptr %raw, ptr @kat_llvm_term_saved, i64 128)
  %iflag = load i32, ptr %raw
  %iflag2 = and i32 %iflag, -1331
  store i32 %iflag2, ptr %raw
  %oflagp = getelementptr i8, ptr %raw, i64 4
  %oflag = load i32, ptr %oflagp
  %oflag2 = and i32 %oflag, -2
  store i32 %oflag2, ptr %oflagp
  %cflagp = getelementptr i8, ptr %raw, i64 8
  %cflag = load i32, ptr %cflagp
  %cflag2 = or i32 %cflag, 48
  store i32 %cflag2, ptr %cflagp
  %lflagp = getelementptr i8, ptr %raw, i64 12
  %lflag = load i32, ptr %lflagp
  %lflag2 = and i32 %lflag, -32780
  store i32 %lflag2, ptr %lflagp
  %vminp = getelementptr i8, ptr %raw, i64 23
  store i8 0, ptr %vminp
  %vtimep = getelementptr i8, ptr %raw, i64 22
  store i8 1, ptr %vtimep
  %sr = call i32 @tcsetattr(i32 0, i32 2, ptr %raw)
  %sok = icmp eq i32 %sr, 0
  br i1 %sok, label %seton, label %fail
seton:
  store i64 1, ptr @kat_llvm_term_raw_on
  br label %ok
wantoff:
  br i1 %israw, label %disable, label %ok
disable:
  call i32 @tcsetattr(i32 0, i32 2, ptr @kat_llvm_term_saved)
  store i64 0, ptr @kat_llvm_term_raw_on
  br label %ok
ok:
  ret i1 true
}

define i64 @kat_llvm_term_key(i64 %ms) {
entry:
  %pf = alloca [8 x i8]
  call ptr @memset(ptr %pf, i32 0, i64 8)
  store i32 0, ptr %pf
  %evp = getelementptr i8, ptr %pf, i64 4
  store i16 1, ptr %evp
  %msneg = icmp slt i64 %ms, 0
  %msbig = icmp sgt i64 %ms, 2147483647
  %mscap = select i1 %msbig, i64 2147483647, i64 %ms
  %msclamp = select i1 %msneg, i64 -1, i64 %mscap
  %ms32 = trunc i64 %msclamp to i32
  %r = call i32 @poll(ptr %pf, i64 1, i32 %ms32)
  %bad = icmp sle i32 %r, 0
  br i1 %bad, label %none, label %read1
none:
  ret i64 -1
read1:
  %cp = alloca i8
  %n = call i64 @read(i32 0, ptr %cp, i64 1)
  %nok = icmp eq i64 %n, 1
  br i1 %nok, label %have1, label %none
have1:
  %c = load i8, ptr %cp
  %cv = zext i8 %c to i64
  %esc = icmp eq i8 %c, 27
  br i1 %esc, label %seq1poll, label %retc
retc:
  ret i64 %cv
seq1poll:
  %r2 = call i32 @poll(ptr %pf, i64 1, i32 10)
  %bad2 = icmp sle i32 %r2, 0
  br i1 %bad2, label %retesc, label %read2
retesc:
  ret i64 27
read2:
  %n2 = call i64 @read(i32 0, ptr %cp, i64 1)
  %nok2 = icmp eq i64 %n2, 1
  br i1 %nok2, label %have2, label %retesc
have2:
  %c2 = load i8, ptr %cp
  %bracket = icmp eq i8 %c2, 91
  br i1 %bracket, label %seq2poll, label %retesc
seq2poll:
  %r3 = call i32 @poll(ptr %pf, i64 1, i32 10)
  %bad3 = icmp sle i32 %r3, 0
  br i1 %bad3, label %retesc, label %read3
read3:
  %n3 = call i64 @read(i32 0, ptr %cp, i64 1)
  %nok3 = icmp eq i64 %n3, 1
  br i1 %nok3, label %have3, label %retesc
have3:
  %c3 = load i8, ptr %cp
  %isA = icmp eq i8 %c3, 65
  br i1 %isA, label %up, label %checkB
up:
  ret i64 1001
checkB:
  %isB = icmp eq i8 %c3, 66
  br i1 %isB, label %down, label %checkC
down:
  ret i64 1002
checkC:
  %isC = icmp eq i8 %c3, 67
  br i1 %isC, label %right, label %checkD
right:
  ret i64 1003
checkD:
  %isD = icmp eq i8 %c3, 68
  br i1 %isD, label %left, label %retesc
left:
  ret i64 1004
}

define i64 @kat_llvm_term_size(i1 %cols) {
entry:
  %ws = alloca [8 x i8]
  call ptr @memset(ptr %ws, i32 0, i64 8)
  %r = call i32 (i32, i64, ...) @ioctl(i32 1, i64 21523, ptr %ws)
  %rok = icmp eq i32 %r, 0
  br i1 %rok, label %read, label %fallback
read:
  %rowv = load i16, ptr %ws
  %colp = getelementptr i8, ptr %ws, i64 2
  %colv = load i16, ptr %colp
  %want = select i1 %cols, i16 %colv, i16 %rowv
  %pos = icmp sgt i16 %want, 0
  br i1 %pos, label %ok, label %fallback
ok:
  %v = zext i16 %want to i64
  ret i64 %v
fallback:
  %fb = select i1 %cols, i64 80, i64 24
  ret i64 %fb
}

define i64 @kat_llvm_term_cols() {
entry:
  %r = call i64 @kat_llvm_term_size(i1 true)
  ret i64 %r
}

define i64 @kat_llvm_term_rows() {
entry:
  %r = call i64 @kat_llvm_term_size(i1 false)
  ret i64 %r
}

; ---- slice 15: gui (X11 dlopen) ----
; Mirrors kat_os_gui_*: libX11 loaded at runtime, headless
; guiOpen false, everything else no-op/0 until open.
define i1 @kat_llvm_gui_load() {
entry:
  %l1 = call ptr @dlopen(ptr @.kat.str.libx116, i32 2)
  %n1 = icmp eq ptr %l1, null
  br i1 %n1, label %try2, label %have
try2:
  %l2 = call ptr @dlopen(ptr @.kat.str.libx11, i32 2)
  %n2 = icmp eq ptr %l2, null
  br i1 %n2, label %fail, label %have2
have:
  br label %sym0
have2:
  br label %sym0
fail:
  ret i1 false
sym0:
  %lib = phi ptr [ %l1, %have ], [ %l2, %have2 ]
  %f0 = call ptr @dlsym(ptr %lib, ptr @.kat.str.x.XOpenDisplay)
  store ptr %f0, ptr @kat_llvm_gui_XOpenDisplay
  %nf0 = icmp eq ptr %f0, null
  br i1 %nf0, label %fail, label %sym1
sym1:
  %f1 = call ptr @dlsym(ptr %lib, ptr @.kat.str.x.XDefaultScreen)
  store ptr %f1, ptr @kat_llvm_gui_XDefaultScreen
  %nf1 = icmp eq ptr %f1, null
  br i1 %nf1, label %fail, label %sym2
sym2:
  %f2 = call ptr @dlsym(ptr %lib, ptr @.kat.str.x.XRootWindow)
  store ptr %f2, ptr @kat_llvm_gui_XRootWindow
  %nf2 = icmp eq ptr %f2, null
  br i1 %nf2, label %fail, label %sym3
sym3:
  %f3 = call ptr @dlsym(ptr %lib, ptr @.kat.str.x.XCreateSimpleWindow)
  store ptr %f3, ptr @kat_llvm_gui_XCreateSimpleWindow
  %nf3 = icmp eq ptr %f3, null
  br i1 %nf3, label %fail, label %sym4
sym4:
  %f4 = call ptr @dlsym(ptr %lib, ptr @.kat.str.x.XMapWindow)
  store ptr %f4, ptr @kat_llvm_gui_XMapWindow
  %nf4 = icmp eq ptr %f4, null
  br i1 %nf4, label %fail, label %sym5
sym5:
  %f5 = call ptr @dlsym(ptr %lib, ptr @.kat.str.x.XStoreName)
  store ptr %f5, ptr @kat_llvm_gui_XStoreName
  %nf5 = icmp eq ptr %f5, null
  br i1 %nf5, label %fail, label %sym6
sym6:
  %f6 = call ptr @dlsym(ptr %lib, ptr @.kat.str.x.XSelectInput)
  store ptr %f6, ptr @kat_llvm_gui_XSelectInput
  %nf6 = icmp eq ptr %f6, null
  br i1 %nf6, label %fail, label %sym7
sym7:
  %f7 = call ptr @dlsym(ptr %lib, ptr @.kat.str.x.XCreateGC)
  store ptr %f7, ptr @kat_llvm_gui_XCreateGC
  %nf7 = icmp eq ptr %f7, null
  br i1 %nf7, label %fail, label %sym8
sym8:
  %f8 = call ptr @dlsym(ptr %lib, ptr @.kat.str.x.XSetForeground)
  store ptr %f8, ptr @kat_llvm_gui_XSetForeground
  %nf8 = icmp eq ptr %f8, null
  br i1 %nf8, label %fail, label %sym9
sym9:
  %f9 = call ptr @dlsym(ptr %lib, ptr @.kat.str.x.XFillRectangle)
  store ptr %f9, ptr @kat_llvm_gui_XFillRectangle
  %nf9 = icmp eq ptr %f9, null
  br i1 %nf9, label %fail, label %sym10
sym10:
  %f10 = call ptr @dlsym(ptr %lib, ptr @.kat.str.x.XDrawString)
  store ptr %f10, ptr @kat_llvm_gui_XDrawString
  %nf10 = icmp eq ptr %f10, null
  br i1 %nf10, label %fail, label %sym11
sym11:
  %f11 = call ptr @dlsym(ptr %lib, ptr @.kat.str.x.XFlush)
  store ptr %f11, ptr @kat_llvm_gui_XFlush
  %nf11 = icmp eq ptr %f11, null
  br i1 %nf11, label %fail, label %sym12
sym12:
  %f12 = call ptr @dlsym(ptr %lib, ptr @.kat.str.x.XPending)
  store ptr %f12, ptr @kat_llvm_gui_XPending
  %nf12 = icmp eq ptr %f12, null
  br i1 %nf12, label %fail, label %sym13
sym13:
  %f13 = call ptr @dlsym(ptr %lib, ptr @.kat.str.x.XNextEvent)
  store ptr %f13, ptr @kat_llvm_gui_XNextEvent
  %nf13 = icmp eq ptr %f13, null
  br i1 %nf13, label %fail, label %sym14
sym14:
  %f14 = call ptr @dlsym(ptr %lib, ptr @.kat.str.x.XInternAtom)
  store ptr %f14, ptr @kat_llvm_gui_XInternAtom
  %nf14 = icmp eq ptr %f14, null
  br i1 %nf14, label %fail, label %sym15
sym15:
  %f15 = call ptr @dlsym(ptr %lib, ptr @.kat.str.x.XSetWMProtocols)
  store ptr %f15, ptr @kat_llvm_gui_XSetWMProtocols
  %nf15 = icmp eq ptr %f15, null
  br i1 %nf15, label %fail, label %sym16
sym16:
  %f16 = call ptr @dlsym(ptr %lib, ptr @.kat.str.x.XLookupKeysym)
  store ptr %f16, ptr @kat_llvm_gui_XLookupKeysym
  %nf16 = icmp eq ptr %f16, null
  br i1 %nf16, label %fail, label %sym17
sym17:
  %f17 = call ptr @dlsym(ptr %lib, ptr @.kat.str.x.XCloseDisplay)
  store ptr %f17, ptr @kat_llvm_gui_XCloseDisplay
  %nf17 = icmp eq ptr %f17, null
  br i1 %nf17, label %fail, label %loaded
loaded:
  ret i1 true
}

define i1 @kat_llvm_gui_open(i64 %w, i64 %h, ptr %title) {
entry:
  %wbad1 = icmp slt i64 %w, 1
  %wbad2 = icmp sgt i64 %w, 32767
  %hbad1 = icmp slt i64 %h, 1
  %hbad2 = icmp sgt i64 %h, 32767
  %bad1 = or i1 %wbad1, %wbad2
  %bad2 = or i1 %hbad1, %hbad2
  %bad = or i1 %bad1, %bad2
  br i1 %bad, label %no, label %checkopen
checkopen:
  %dpy0 = load ptr, ptr @kat_llvm_gui_dpy
  %already = icmp ne ptr %dpy0, null
  br i1 %already, label %yes, label %load
yes:
  ret i1 true
load:
  %ok = call i1 @kat_llvm_gui_load()
  br i1 %ok, label %open, label %no
no:
  ret i1 false
open:
  %xopen = load ptr, ptr @kat_llvm_gui_XOpenDisplay
  %dpy = call ptr %xopen(ptr null)
  %nodpy = icmp eq ptr %dpy, null
  br i1 %nodpy, label %no, label %setup
setup:
  store ptr %dpy, ptr @kat_llvm_gui_dpy
  %xscr = load ptr, ptr @kat_llvm_gui_XDefaultScreen
  %scr = call i32 %xscr(ptr %dpy)
  %xroot = load ptr, ptr @kat_llvm_gui_XRootWindow
  %root = call i64 %xroot(ptr %dpy, i32 %scr)
  %xcreate = load ptr, ptr @kat_llvm_gui_XCreateSimpleWindow
  %w32 = trunc i64 %w to i32
  %h32 = trunc i64 %h to i32
  %win = call i64 %xcreate(ptr %dpy, i64 %root, i32 0, i32 0,
      i32 %w32, i32 %h32, i32 1, i64 1118484, i64 1118484)
  store i64 %win, ptr @kat_llvm_gui_win
  %xname = load ptr, ptr @kat_llvm_gui_XStoreName
  call i32 %xname(ptr %dpy, i64 %win, ptr %title)
  %xsel = load ptr, ptr @kat_llvm_gui_XSelectInput
  call i32 %xsel(ptr %dpy, i64 %win, i64 163909)
  %xgc = load ptr, ptr @kat_llvm_gui_XCreateGC
  %gc = call ptr %xgc(ptr %dpy, i64 %win, i64 0, ptr null)
  store ptr %gc, ptr @kat_llvm_gui_gc
  %xatom = load ptr, ptr @kat_llvm_gui_XInternAtom
  %wm = call i64 %xatom(ptr %dpy, ptr @.kat.str.wmdelete, i32 0)
  store i64 %wm, ptr @kat_llvm_gui_wm_delete
  %xproto = load ptr, ptr @kat_llvm_gui_XSetWMProtocols
  call i32 %xproto(ptr %dpy, i64 %win,
      ptr @kat_llvm_gui_wm_delete, i32 1)
  %xmap = load ptr, ptr @kat_llvm_gui_XMapWindow
  call i32 %xmap(ptr %dpy, i64 %win)
  %xflush = load ptr, ptr @kat_llvm_gui_XFlush
  call i32 %xflush(ptr %dpy)
  store i64 %w, ptr @kat_llvm_gui_w
  store i64 %h, ptr @kat_llvm_gui_h
  ret i1 true
}

define void @kat_llvm_gui_close() {
entry:
  %dpy = load ptr, ptr @kat_llvm_gui_dpy
  %has = icmp ne ptr %dpy, null
  br i1 %has, label %doclose, label %done
doclose:
  %xclose = load ptr, ptr @kat_llvm_gui_XCloseDisplay
  call i32 %xclose(ptr %dpy)
  store ptr null, ptr @kat_llvm_gui_dpy
  br label %done
done:
  ret void
}

define void @kat_llvm_gui_clear(i64 %color) {
entry:
  %dpy = load ptr, ptr @kat_llvm_gui_dpy
  %has = icmp ne ptr %dpy, null
  br i1 %has, label %draw, label %done
draw:
  %gc = load ptr, ptr @kat_llvm_gui_gc
  %win = load i64, ptr @kat_llvm_gui_win
  %gw = load i64, ptr @kat_llvm_gui_w
  %gh = load i64, ptr @kat_llvm_gui_h
  %xfg = load ptr, ptr @kat_llvm_gui_XSetForeground
  call i32 %xfg(ptr %dpy, ptr %gc, i64 %color)
  %xfill = load ptr, ptr @kat_llvm_gui_XFillRectangle
  %w32 = trunc i64 %gw to i32
  %h32 = trunc i64 %gh to i32
  call i32 %xfill(ptr %dpy, i64 %win, ptr %gc, i32 0, i32 0,
      i32 %w32, i32 %h32)
  br label %done
done:
  ret void
}

define void @kat_llvm_gui_rect(i64 %x, i64 %y, i64 %w, i64 %h,
    i64 %color) {
entry:
  %dpy = load ptr, ptr @kat_llvm_gui_dpy
  %has = icmp ne ptr %dpy, null
  br i1 %has, label %draw, label %done
draw:
  %gc = load ptr, ptr @kat_llvm_gui_gc
  %win = load i64, ptr @kat_llvm_gui_win
  %xfg = load ptr, ptr @kat_llvm_gui_XSetForeground
  call i32 %xfg(ptr %dpy, ptr %gc, i64 %color)
  %xfill = load ptr, ptr @kat_llvm_gui_XFillRectangle
  %x32 = trunc i64 %x to i32
  %y32 = trunc i64 %y to i32
  %w32 = trunc i64 %w to i32
  %h32 = trunc i64 %h to i32
  call i32 %xfill(ptr %dpy, i64 %win, ptr %gc, i32 %x32,
      i32 %y32, i32 %w32, i32 %h32)
  br label %done
done:
  ret void
}

define void @kat_llvm_gui_text(i64 %x, i64 %y, ptr %t,
    i64 %color) {
entry:
  %dpy = load ptr, ptr @kat_llvm_gui_dpy
  %has = icmp ne ptr %dpy, null
  br i1 %has, label %draw, label %done
draw:
  %gc = load ptr, ptr @kat_llvm_gui_gc
  %win = load i64, ptr @kat_llvm_gui_win
  %xfg = load ptr, ptr @kat_llvm_gui_XSetForeground
  call i32 %xfg(ptr %dpy, ptr %gc, i64 %color)
  %n = call i64 @strlen(ptr %t)
  %n32 = trunc i64 %n to i32
  %xdraw = load ptr, ptr @kat_llvm_gui_XDrawString
  %x32 = trunc i64 %x to i32
  %y32 = trunc i64 %y to i32
  call i32 %xdraw(ptr %dpy, i64 %win, ptr %gc, i32 %x32,
      i32 %y32, ptr %t, i32 %n32)
  br label %done
done:
  ret void
}

define void @kat_llvm_gui_flush() {
entry:
  %dpy = load ptr, ptr @kat_llvm_gui_dpy
  %has = icmp ne ptr %dpy, null
  br i1 %has, label %doflush, label %done
doflush:
  %xflush = load ptr, ptr @kat_llvm_gui_XFlush
  call i32 %xflush(ptr %dpy)
  br label %done
done:
  ret void
}

define i64 @kat_llvm_gui_event(i64 %ms) {
entry:
  %dpy = load ptr, ptr @kat_llvm_gui_dpy
  %has = icmp ne ptr %dpy, null
  br i1 %has, label %init, label %none
none:
  ret i64 0
init:
  %waitedp = alloca i64
  store i64 0, ptr %waitedp
  %ev = alloca [256 x i8]
  %ts = alloca [16 x i8]
  store i64 0, ptr %ts
  %nsp = getelementptr i8, ptr %ts, i64 8
  store i64 5000000, ptr %nsp
  br label %loop
loop:
  %xpend = load ptr, ptr @kat_llvm_gui_XPending
  %pend = call i32 %xpend(ptr %dpy)
  %have = icmp sgt i32 %pend, 0
  br i1 %have, label %nextev, label %waitcheck
waitcheck:
  %waited = load i64, ptr %waitedp
  %timeout = icmp sge i64 %waited, %ms
  br i1 %timeout, label %none, label %sleep
sleep:
  call i32 @nanosleep(ptr %ts, ptr null)
  %nw = add i64 %waited, 5
  store i64 %nw, ptr %waitedp
  br label %loop
nextev:
  call ptr @memset(ptr %ev, i32 0, i64 256)
  %xnext = load ptr, ptr @kat_llvm_gui_XNextEvent
  call i32 %xnext(ptr %dpy, ptr %ev)
  %type = load i32, ptr %ev
  %isexp = icmp eq i32 %type, 12
  br i1 %isexp, label %expose, label %chkmsg
expose:
  ret i64 1
chkmsg:
  %ismsg = icmp eq i32 %type, 33
  br i1 %ismsg, label %clientmsg, label %chkconf
clientmsg:
  %atomp = getelementptr i8, ptr %ev, i64 56
  %atom = load i64, ptr %atomp
  %wm = load i64, ptr @kat_llvm_gui_wm_delete
  %isdel = icmp eq i64 %atom, %wm
  %r = select i1 %isdel, i64 2, i64 0
  ret i64 %r
chkconf:
  %isconf = icmp eq i32 %type, 22
  br i1 %isconf, label %configure, label %chkkey
configure:
  %wp = getelementptr i8, ptr %ev, i64 56
  %wv = load i32, ptr %wp
  %w64 = sext i32 %wv to i64
  store i64 %w64, ptr @kat_llvm_gui_w
  %hp = getelementptr i8, ptr %ev, i64 60
  %hv = load i32, ptr %hp
  %h64 = sext i32 %hv to i64
  store i64 %h64, ptr @kat_llvm_gui_h
  ret i64 3
chkkey:
  %iskey = icmp eq i32 %type, 2
  br i1 %iskey, label %keypress, label %chkbtn
keypress:
  %xks = load ptr, ptr @kat_llvm_gui_XLookupKeysym
  %ks = call i64 %xks(ptr %ev, i32 0)
  %kr = add i64 1000, %ks
  ret i64 %kr
chkbtn:
  %isbtn = icmp eq i32 %type, 4
  br i1 %isbtn, label %button, label %chkmotion
button:
  %mxp = getelementptr i8, ptr %ev, i64 64
  %mxv = load i32, ptr %mxp
  %mx64 = sext i32 %mxv to i64
  store i64 %mx64, ptr @kat_llvm_gui_mx
  %myp = getelementptr i8, ptr %ev, i64 68
  %myv = load i32, ptr %myp
  %my64 = sext i32 %myv to i64
  store i64 %my64, ptr @kat_llvm_gui_my
  %btnp = getelementptr i8, ptr %ev, i64 84
  %btn = load i32, ptr %btnp
  %btn64 = zext i32 %btn to i64
  %br = add i64 2000, %btn64
  ret i64 %br
chkmotion:
  %ismot = icmp eq i32 %type, 6
  br i1 %ismot, label %motion, label %none
motion:
  %mmxp = getelementptr i8, ptr %ev, i64 64
  %mmxv = load i32, ptr %mmxp
  %mmx64 = sext i32 %mmxv to i64
  store i64 %mmx64, ptr @kat_llvm_gui_mx
  %mmyp = getelementptr i8, ptr %ev, i64 68
  %mmyv = load i32, ptr %mmyp
  %mmy64 = sext i32 %mmyv to i64
  store i64 %mmy64, ptr @kat_llvm_gui_my
  ret i64 3000
}

define i64 @kat_llvm_gui_mouse_x() {
entry:
  %v = load i64, ptr @kat_llvm_gui_mx
  ret i64 %v
}

define i64 @kat_llvm_gui_mouse_y() {
entry:
  %v = load i64, ptr @kat_llvm_gui_my
  ret i64 %v
}

define i64 @kat_llvm_gui_width() {
entry:
  %v = load i64, ptr @kat_llvm_gui_w
  ret i64 %v
}

define i64 @kat_llvm_gui_height() {
entry:
  %v = load i64, ptr @kat_llvm_gui_h
  ret i64 %v
}

; ---- slice 15: httpsRequest (OpenSSL dlopen) ----
; Mirrors kat_os_https_request: cert + hostname verification
; on, SNI, host:port split, "" on any failure.
define ptr @kat_llvm_https_request(ptr %method, ptr %host,
    ptr %path, ptr %headers, ptr %body) {
entry:
  %l1 = call ptr @dlopen(ptr @.kat.str.libssl3, i32 2)
  %n1 = icmp eq ptr %l1, null
  br i1 %n1, label %try2, label %syms1
try2:
  %l2 = call ptr @dlopen(ptr @.kat.str.libssl, i32 2)
  %n2 = icmp eq ptr %l2, null
  br i1 %n2, label %try3, label %syms2
try3:
  %l3 = call ptr @dlopen(ptr @.kat.str.libssldylib, i32 2)
  %n3 = icmp eq ptr %l3, null
  br i1 %n3, label %empty, label %syms3
empty:
  ret ptr @.kat.str.empty
syms1:
  br label %syms
syms2:
  br label %syms
syms3:
  br label %syms
syms:
  %lib = phi ptr [ %l1, %syms1 ], [ %l2, %syms2 ],
      [ %l3, %syms3 ]
  %s0 = call ptr @dlsym(ptr %lib, ptr @.kat.str.ssl.TLS_client_method)
  %s1 = call ptr @dlsym(ptr %lib, ptr @.kat.str.ssl.SSL_CTX_new)
  %s2 = call ptr @dlsym(ptr %lib, ptr @.kat.str.ssl.SSL_new)
  %s3 = call ptr @dlsym(ptr %lib, ptr @.kat.str.ssl.SSL_set_fd)
  %s4 = call ptr @dlsym(ptr %lib, ptr @.kat.str.ssl.SSL_connect)
  %s5 = call ptr @dlsym(ptr %lib, ptr @.kat.str.ssl.SSL_write)
  %s6 = call ptr @dlsym(ptr %lib, ptr @.kat.str.ssl.SSL_read)
  %s7 = call ptr @dlsym(ptr %lib, ptr @.kat.str.ssl.SSL_shutdown)
  %s8 = call ptr @dlsym(ptr %lib, ptr @.kat.str.ssl.SSL_free)
  %s9 = call ptr @dlsym(ptr %lib, ptr @.kat.str.ssl.SSL_CTX_free)
  %s10 = call ptr @dlsym(ptr %lib, ptr @.kat.str.ssl.SSL_ctrl)
  %s11 = call ptr @dlsym(ptr %lib, ptr @.kat.str.ssl.SSL_CTX_set_default_verify_paths)
  %s12 = call ptr @dlsym(ptr %lib, ptr @.kat.str.ssl.SSL_CTX_set_verify)
  %s13 = call ptr @dlsym(ptr %lib, ptr @.kat.str.ssl.SSL_set1_host)
  %req0 = icmp eq ptr %s0, null
  %rq1 = icmp eq ptr %s1, null
  %req1 = or i1 %req0, %rq1
  %rq2 = icmp eq ptr %s2, null
  %req2 = or i1 %req1, %rq2
  %rq3 = icmp eq ptr %s3, null
  %req3 = or i1 %req2, %rq3
  %rq4 = icmp eq ptr %s4, null
  %req4 = or i1 %req3, %rq4
  %rq5 = icmp eq ptr %s5, null
  %req5 = or i1 %req4, %rq5
  %rq6 = icmp eq ptr %s6, null
  %req6 = or i1 %req5, %rq6
  br i1 %req6, label %empty, label %hostbuf
hostbuf:
  %hb = alloca [256 x i8]
  call i32 (ptr, i64, ptr, ...) @snprintf(ptr %hb, i64 256,
      ptr @.kat.fmt.str, ptr %host)
  %hlen = call i64 @strlen(ptr %hb)
  %colonp = alloca ptr
  store ptr null, ptr %colonp
  %ip = alloca i64
  store i64 0, ptr %ip
  br label %scan
scan:
  %i = load i64, ptr %ip
  %scandone = icmp sge i64 %i, %hlen
  br i1 %scandone, label %split, label %scanbody
scanbody:
  %cp = getelementptr i8, ptr %hb, i64 %i
  %ch = load i8, ptr %cp
  %iscolon = icmp eq i8 %ch, 58
  br i1 %iscolon, label %mark, label %scannext
mark:
  store ptr %cp, ptr %colonp
  br label %scannext
scannext:
  %ni = add i64 %i, 1
  store i64 %ni, ptr %ip
  br label %scan
split:
  %colon = load ptr, ptr %colonp
  %portp = alloca i64
  store i64 443, ptr %portp
  %hascolon = icmp ne ptr %colon, null
  br i1 %hascolon, label %chkport, label %connect
chkport:
  %after = getelementptr i8, ptr %colon, i64 1
  %ach = load i8, ptr %after
  %hasport = icmp ne i8 %ach, 0
  br i1 %hasport, label %parseport, label %connect
parseport:
  store i8 0, ptr %colon
  %pv = call i64 @strtoll(ptr %after, ptr null, i32 10)
  store i64 %pv, ptr %portp
  br label %connect
connect:
  %port = load i64, ptr %portp
  %fd = call i64 @kat_llvm_tcp_connect(ptr %hb, i64 %port)
  %badfd = icmp slt i64 %fd, 0
  br i1 %badfd, label %empty, label %ctx
ctx:
  %meth = call ptr %s0()
  %ctxv = call ptr %s1(ptr %meth)
  %noctx = icmp eq ptr %ctxv, null
  br i1 %noctx, label %closeempty, label %verify
closeempty:
  call i64 @kat_fd_untrack(i64 %fd)
  %fd32a = trunc i64 %fd to i32
  call i32 @close(i32 %fd32a)
  ret ptr @.kat.str.empty
verify:
  %haspaths = icmp ne ptr %s11, null
  br i1 %haspaths, label %paths, label %setverify
paths:
  call i32 %s11(ptr %ctxv)
  br label %setverify
setverify:
  %hasverify = icmp ne ptr %s12, null
  br i1 %hasverify, label %doverify, label %newssl
doverify:
  call void %s12(ptr %ctxv, i32 1, ptr null)
  br label %newssl
newssl:
  %ssl = call ptr %s2(ptr %ctxv)
  %nossl = icmp eq ptr %ssl, null
  br i1 %nossl, label %ctxfail, label %setup
ctxfail:
  %hasctxfree1 = icmp ne ptr %s9, null
  br i1 %hasctxfree1, label %ctxfree1, label %closeempty
ctxfree1:
  call void %s9(ptr %ctxv)
  br label %closeempty
setup:
  %fd32 = trunc i64 %fd to i32
  call i32 %s3(ptr %ssl, i32 %fd32)
  %hasctrl = icmp ne ptr %s10, null
  br i1 %hasctrl, label %sni, label %sethost
sni:
  call i64 %s10(ptr %ssl, i32 55, i64 0, ptr %hb)
  br label %sethost
sethost:
  %hashost = icmp ne ptr %s13, null
  br i1 %hashost, label %dohost, label %handshake
dohost:
  call i32 %s13(ptr %ssl, ptr %hb)
  br label %handshake
handshake:
  %hs = call i32 %s4(ptr %ssl)
  %hsok = icmp eq i32 %hs, 1
  br i1 %hsok, label %request, label %hsfail
hsfail:
  %hasfree1 = icmp ne ptr %s8, null
  br i1 %hasfree1, label %free1, label %ctxfail
free1:
  call void %s8(ptr %ssl)
  br label %ctxfail
request:
  %blen = call i64 @strlen(ptr %body)
  %mlen = call i64 @strlen(ptr %method)
  %hblen = call i64 @strlen(ptr %hb)
  %plen = call i64 @strlen(ptr %path)
  %hdlen = call i64 @strlen(ptr %headers)
  %cap0 = add i64 %mlen, %hblen
  %cap1 = add i64 %cap0, %plen
  %cap2 = add i64 %cap1, %hdlen
  %cap3 = add i64 %cap2, %blen
  %cap = add i64 %cap3, 256
  %req = call ptr @kat_gc_malloc(i64 %cap)
  %rn = call i32 (ptr, i64, ptr, ...) @snprintf(ptr %req,
      i64 %cap, ptr @.kat.fmt.https, ptr %method, ptr %path,
      ptr %hb, ptr %headers, i64 %blen)
  %rn64 = sext i32 %rn to i64
  %sentp = alloca i64
  store i64 0, ptr %sentp
  br label %wloop
wloop:
  %sent = load i64, ptr %sentp
  %wdone = icmp sge i64 %sent, %rn64
  br i1 %wdone, label %bodyinit, label %wwrite
wwrite:
  %wsrc = getelementptr i8, ptr %req, i64 %sent
  %wleft = sub i64 %rn64, %sent
  %wleft32 = trunc i64 %wleft to i32
  %wr = call i32 %s5(ptr %ssl, ptr %wsrc, i32 %wleft32)
  %wbad = icmp sle i32 %wr, 0
  br i1 %wbad, label %bodyinit, label %wstep
wstep:
  %wr64 = sext i32 %wr to i64
  %nsent = add i64 %sent, %wr64
  store i64 %nsent, ptr %sentp
  br label %wloop
bodyinit:
  %bsentp = alloca i64
  store i64 0, ptr %bsentp
  br label %bloop
bloop:
  %bsent = load i64, ptr %bsentp
  %bdone = icmp sge i64 %bsent, %blen
  br i1 %bdone, label %readinit, label %bwrite
bwrite:
  %bsrc = getelementptr i8, ptr %body, i64 %bsent
  %bleft = sub i64 %blen, %bsent
  %bleft32 = trunc i64 %bleft to i32
  %brr = call i32 %s5(ptr %ssl, ptr %bsrc, i32 %bleft32)
  %bbad = icmp sle i32 %brr, 0
  br i1 %bbad, label %readinit, label %bstep
bstep:
  %br64 = sext i32 %brr to i64
  %nbsent = add i64 %bsent, %br64
  store i64 %nbsent, ptr %bsentp
  br label %bloop
readinit:
  call void @kat_gc_free(ptr %req)
  %respp = alloca ptr
  %rcapp = alloca i64
  %rlenp = alloca i64
  %resp0 = call ptr @kat_gc_malloc(i64 65536)
  store ptr %resp0, ptr %respp
  store i64 65536, ptr %rcapp
  store i64 0, ptr %rlenp
  br label %rloop
rloop:
  %rlen = load i64, ptr %rlenp
  %rcap = load i64, ptr %rcapp
  %need = add i64 %rlen, 8192
  %grow = icmp sgt i64 %need, %rcap
  br i1 %grow, label %dogrow, label %doread
dogrow:
  %ncap = mul i64 %rcap, 2
  %nb = call ptr @kat_gc_malloc(i64 %ncap)
  %old = load ptr, ptr %respp
  call ptr @memcpy(ptr %nb, ptr %old, i64 %rlen)
  call void @kat_gc_free(ptr %old)
  store ptr %nb, ptr %respp
  store i64 %ncap, ptr %rcapp
  br label %doread
doread:
  %resp = load ptr, ptr %respp
  %dst = getelementptr i8, ptr %resp, i64 %rlen
  %rr = call i32 %s6(ptr %ssl, ptr %dst, i32 8192)
  %rbad = icmp sle i32 %rr, 0
  br i1 %rbad, label %finish, label %rstep
rstep:
  %rr64 = sext i32 %rr to i64
  %nrlen = add i64 %rlen, %rr64
  store i64 %nrlen, ptr %rlenp
  br label %rloop
finish:
  %hasshutdown = icmp ne ptr %s7, null
  br i1 %hasshutdown, label %doshutdown, label %freessl
doshutdown:
  call i32 %s7(ptr %ssl)
  br label %freessl
freessl:
  %hasfree2 = icmp ne ptr %s8, null
  br i1 %hasfree2, label %free2, label %freectx
free2:
  call void %s8(ptr %ssl)
  br label %freectx
freectx:
  %hasctxfree2 = icmp ne ptr %s9, null
  br i1 %hasctxfree2, label %ctxfree2, label %closefd
ctxfree2:
  call void %s9(ptr %ctxv)
  br label %closefd
closefd:
  call i64 @kat_fd_untrack(i64 %fd)
  %fd32b = trunc i64 %fd to i32
  call i32 @close(i32 %fd32b)
  %flen = load i64, ptr %rlenp
  %alloc = add i64 %flen, 1
  %out = call ptr @kat_gc_malloc(i64 %alloc)
  %fresp = load ptr, ptr %respp
  call ptr @memcpy(ptr %out, ptr %fresp, i64 %flen)
  %endp = getelementptr i8, ptr %out, i64 %flen
  store i8 0, ptr %endp
  call void @kat_gc_free(ptr %fresp)
  ret ptr %out
}
; Vec statistics dispatch (slice 18), generated from
; External runtime: llvm_stats.c + llvm_gc.c beside
; llvm_backend.py, compiled to cached bitcode objects by
; the user's clang at link time (runtime_objects above).
; No pre-generated IR is embedded here: the old embedding
; used Clang-23 f0x hex floats (clang <= 22 rejects them)
; and baked the dev machine's glibc struct layouts into
; every .ll. --emit-llvm users: link llvm_gc.c and
; llvm_stats.c alongside the .ll (clang prog.ll llvm_gc.c
; llvm_stats.c -lm -pthread).
declare double @kat_llvm_stat(i64, ptr, i64, double, ptr)
@kat_gc_strict = external global i64
declare void @kat_gc_init(ptr, i64) noinline
declare ptr @kat_gc_thread_enter()
declare void @kat_gc_thread_register(ptr) noinline
declare void @kat_gc_thread_exit()
declare i64 @kat_gc_collect() noinline
declare ptr @kat_gc_malloc(i64)
declare void @kat_gc_free(ptr)
declare void @kat_gc_free_buf(ptr)
declare i64 @kat_gc_is_live(ptr)
declare void @kat_llvm_drop_ptr(ptr)
declare void @kat_llvm_retain_ptr(ptr)
declare void @kat_llvm_set_drop(ptr, ptr)
declare ptr @kat_gc_realloc(ptr, i64) noinline
declare i64 @kat_gc_live()
declare i64 @kat_alloc_live()
declare i64 @kat_gc_collections()
declare double @kat_gc_pause_max_ms()
declare double @kat_gc_pause_avg_ms()
declare i64 @kat_fd_track(i64)
declare i64 @kat_fd_untrack(i64)
declare i64 @kat_fd_is_live(i64)
declare i64 @kat_child_track(i64)
declare i64 @kat_child_untrack(i64)
declare i64 @kat_child_is_live(i64)
""".strip()


def emit_llvm(decls, strict, filename="<input>",
              triple="x86_64-pc-linux-gnu", sources=None):
    return LlvmGen(decls, strict, filename,
                   triple=triple, sources=sources).generate()
