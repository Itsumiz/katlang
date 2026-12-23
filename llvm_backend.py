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
getOr/has/remove/len/isEmpty/clear/keys/values/clone/extend,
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
dispatch (@kat_llvm_stat, generated from llvm_stats.c beside
this file) computes exactly C's formulas -- Welford/Pebay
moments, shell-sorted quantile interpolation, scaled share
sums, NaN/inf poisoning and None conditions included.
Sorted-family *By closures never run when len/q already
fails the precondition, exactly like C; q/closure evaluation
order matches C too. Scratch buffer leaks like the rest.

Slice 19 adds gc*/allocLive: every runtime/codegen heap
allocation is tracked (16-byte header, llvm_gc.c beside
this file, IR embedded in _RUNTIME like slice 18's stats)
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
crashes on those -- manual-handle UB there). The
embedded GC IR is regenerated from llvm_gc.c by
regen_llvm_gc.py (--check guards staleness), which also
restored the documented-but-missing returns_twice on
@_setjmp.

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
import re
import struct


class LlvmUnsupported(Exception):
    """A checked program using something slices 1-68 cannot emit.
    katc turns this into a pointed diagnostic; never a traceback
    and never silently wrong IR."""

    def __init__(self, what, line=None):
        super().__init__(what)
        self.what = what
        self.line = line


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
    def generate(self):
        body = []
        for d in self.decls:
            k = d.get("k")
            if k == "fn":
                body.append(self.gen_fn(d))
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
        out += [_RUNTIME, ""]
        out += self._map_helpers()
        out += closure_body
        out += body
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
        out += self._drop_glue()
        out += self._retain_glue()
        out.append(self._main_wrapper())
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
            eq_pred = "eq.done"
            eq_ir = (
                "  br label %eq.loop\n"
                "eq.loop:\n"
                "  %pa = phi ptr [%ek, %check.key], "
                "[%pa2, %eq.next]\n"
                "  %pb = phi ptr [%key, %check.key], "
                "[%pb2, %eq.next]\n"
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
                "  br label %eq.loop\n"
                "eq.true:\n"
                "  br label %eq.done\n"
                "eq.false:\n"
                "  br label %eq.done\n"
                "eq.done:\n"
                "  %eq = phi i1 [true, %eq.true], "
                "[false, %eq.false]")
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
define void @{p}_grow(ptr %m) {{
entry:
  %entriesp = getelementptr %kat.map, ptr %m, i32 0, i32 0
  %old = load ptr, ptr %entriesp
  %lenp = getelementptr %kat.map, ptr %m, i32 0, i32 1
  %len = load i64, ptr %lenp
  %capp = getelementptr %kat.map, ptr %m, i32 0, i32 2
  %cap = load i64, ptr %capp
  %filledp = getelementptr %kat.map, ptr %m, i32 0, i32 3
  %has = icmp ne i64 %cap, 0
  %cap2 = shl i64 %cap, 1
  %nc = select i1 %has, i64 %cap2, i64 16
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
            ptr, _ = self.gen_place(fn, inner)
            return ptr
        raise LlvmUnsupported(
            "borrow of a temporary is not in the LLVM backend "
            "yet", e.get("line"))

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
                "join", "args"):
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
        if name in ("split", "args"):
            if name == "split":
                text = self.gen_native_arg(fn, args[0])
                sep = self.gen_native_arg(fn, args[1])
                count = fn.fresh()
                fn.emit(f"{count} = call i64 "
                        f"@kat_llvm_split_count(ptr {text}, "
                        f"ptr {sep})")
            else:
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
            if name == "split":
                fn.emit(f"{part} = call ptr "
                        f"@kat_llvm_split_part(ptr {text}, "
                        f"ptr {sep}, i64 {cur})")
            else:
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
            f"isEmpty/clear/keys/values/clone/extend + closure "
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
                        fn.emit(f"store {key_irt} {key}, "
                                f"ptr {best_k}")
                        fn.emit(f"store i64 {idx}, "
                                f"ptr {best_i}")

                    self._if(fn, better, take,
                             hint="vec" + method)

                self._vec_closure_loop(fn, vec_ptr, elem,
                                       "vec" + method, body,
                                       start="1")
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
                # order) above. Final order is identical
                # to the old stable insertion sort and to
                # C in every case.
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

                # Presorted scan: breaks at the first
                # descent, so random input pays a couple
                # of compares and sorted input skips the
                # sort entirely (the permute below still
                # runs, keeping cap = len like C).
                sorted_slot = result_slot("i1", "true")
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
                go = fn.fresh()
                fn.emit(f"{go} = and i1 {lt}, {flag}")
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
                still = fn.fresh()
                fn.emit(f"{still} = xor i1 {gt}, true")
                fn.emit(f"store i1 {still}, "
                        f"ptr {sorted_slot}")
                nxt = fn.fresh()
                fn.emit(f"{nxt} = add i64 {si_v}, 1")
                fn.emit(f"store i64 {nxt}, ptr {si_slot}")
                fn.branch(scond_l)
                fn.block(send_l)
                is_sorted = load_slot(sorted_slot, "i1")

                def emit_unsorted():
                    small = fn.fresh()
                    fn.emit(f"{small} = icmp slt i64 "
                            f"{length}, 64")
                    self._if(fn, small,
                             emit_insertion_sort,
                             emit_shell_sort,
                             hint="vecsortby.algo")

                self._if(fn, is_sorted, lambda: None,
                         emit_unsorted,
                         hint="vecsortby.presorted")
                # Permute into a fresh buffer, cap = len,
                # like C (old buffer leaks here, never
                # double-freed).
                esize = self.elem_size(fn, elem, e)
                ebytes = fn.fresh()
                fn.emit(f"{ebytes} = mul i64 {length}, "
                        f"{esize}")
                new_data = self._malloc_checked(fn, ebytes)
                data = self.vec_data(fn, vec_ptr)

                def permute(idx):
                    src_i = load_idx(idx)
                    src_off = fn.fresh()
                    fn.emit(f"{src_off} = mul i64 {src_i}, "
                            f"{esize}")
                    src = fn.fresh()
                    fn.emit(f"{src} = getelementptr i8, "
                            f"ptr {data}, i64 {src_off}")
                    dst_off = fn.fresh()
                    fn.emit(f"{dst_off} = mul i64 {idx}, "
                            f"{esize}")
                    dst = fn.fresh()
                    fn.emit(f"{dst} = getelementptr i8, "
                            f"ptr {new_data}, i64 {dst_off}")
                    fn.emit(f"call ptr @memcpy(ptr {dst}, "
                            f"ptr {src}, i64 {esize})")

                self._vec_closure_loop(
                    fn, vec_ptr, elem, "vecsortby.permute",
                    permute, length=length)
                datap = self.vec_field(fn, vec_ptr, 0)
                fn.emit(f"store ptr {new_data}, ptr {datap}")
                capp = self.vec_field(fn, vec_ptr, 2)
                fn.emit(f"store i64 {length}, ptr {capp}")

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

    def vec_order_method(self, fn, e, vec_ptr, elem, method):
        """Slice 32: isSorted/binarySearch (Ord or scalar cmp),
        dedup/startsWith/endsWith (Eq or structural eq) -- the
        C collection helpers, in IR."""
        irt = self.ir_type(elem, e)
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
        if elem not in ("i64", "f64"):
            raise LlvmUnsupported(
                f"Vec<{elem}>.{method}() is not in the LLVM "
                f"backend yet (slice 3: i64/f64)", e.get("line"))
        irt = self.ir_type(elem, e)
        length = self.vec_len(fn, vec_ptr)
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
        data = self.vec_data(fn, vec_ptr)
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
        """Vec.min()/max() -> Option<T>: empty is None; scan
        keeps the first element and replaces only on a strict
        improvement, so a leading NaN sticks and later NaNs are
        ignored -- exactly C's scan."""
        if elem not in ("i64", "f64", "str"):
            raise LlvmUnsupported(
                f"Vec<{elem}>.{method}() is not in the LLVM "
                f"backend yet (slice 5: i64/f64/str)",
                e.get("line"))
        irt = self.ir_type(elem, e)
        length = self.vec_len(fn, vec_ptr)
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
        data = self.vec_data(fn, vec_ptr)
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
        return self.make_tagged(fn, f"Option<{elem}>",
                                nonempty, [(1, elem, acc)], e)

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
            if pt and pt.startswith("&") and \
                    self.is_fresh_owned(fn, arg):
                # Borrowed fresh temp (show(makeStr()),
                # take(&makeP())): the callee only borrows,
                # so the caller drops it at statement end.
                v = self.gen_expr(fn, arg)
                v = self.coerce(fn, v,
                                self.expr_type(fn, arg),
                                _base(pt), e)
                slot = self.track_temp(fn, _base(pt), v)
                if _is_ref_scalar(pt):
                    vals.append(f"ptr {slot}")
                else:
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
declare i32 @strcmp(ptr, ptr)
declare ptr @memcpy(ptr, ptr, i64)
declare ptr @memset(ptr, i32, i64)
declare ptr @strcat(ptr, ptr)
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

define void @kat_llvm_vec_reverse(ptr %v, i64 %size) {
entry:
  %tmp = alloca i8, i64 %size
  %datap = getelementptr %kat.vec, ptr %v, i32 0, i32 0
  %data = load ptr, ptr %datap
  %lenp = getelementptr %kat.vec, ptr %v, i32 0, i32 1
  %len = load i64, ptr %lenp
  %last = sub i64 %len, 1
  br label %loop
loop:
  %i = phi i64 [0, %entry], [%i2, %body]
  %j = phi i64 [%last, %entry], [%j2, %body]
  %go = icmp slt i64 %i, %j
  br i1 %go, label %body, label %done
body:
  %ioff = mul i64 %i, %size
  %a = getelementptr i8, ptr %data, i64 %ioff
  %joff = mul i64 %j, %size
  %b = getelementptr i8, ptr %data, i64 %joff
  call ptr @memcpy(ptr %tmp, ptr %a, i64 %size)
  call ptr @memcpy(ptr %a, ptr %b, i64 %size)
  call ptr @memcpy(ptr %b, ptr %tmp, i64 %size)
  %i2 = add i64 %i, 1
  %j2 = sub i64 %j, 1
  br label %loop
done:
  ret void
}

; Slice 47: rotate by triple reversal like C; n wraps modulo
; len (negative rotates the other way), right=1 mirrors.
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
  br i1 %zero, label %done, label %rev1.init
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
define void @kat_llvm_vec_shuffle(ptr %v, i64 %size) {
entry:
  %tmp = alloca i8, i64 %size
  %datap = getelementptr %kat.vec, ptr %v, i32 0, i32 0
  %data = load ptr, ptr %datap
  %lenp = getelementptr %kat.vec, ptr %v, i32 0, i32 1
  %len = load i64, ptr %lenp
  %start = sub i64 %len, 1
  br label %loop
loop:
  %i = phi i64 [%start, %entry], [%i2, %body]
  %go = icmp sgt i64 %i, 0
  br i1 %go, label %body, label %done
body:
  %j = call i64 @kat_llvm_random_i64(i64 0, i64 %i)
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
  store i8 0, ptr %buf
  br label %copy
copy:
  %j = phi i64 [0, %copy.init], [%j2, %copy.body]
  %off = phi i64 [0, %copy.init], [%off2, %copy.body]
  %go2 = icmp slt i64 %j, %len
  br i1 %go2, label %copy.body, label %done
copy.body:
  %ep2 = getelementptr ptr, ptr %data, i64 %j
  %elem2 = load ptr, ptr %ep2
  %elen2 = call i64 @strlen(ptr %elem2)
  %first2 = icmp eq i64 %j, 0
  %sepn = select i1 %first2, i64 0, i64 %seplen
  %dst = getelementptr i8, ptr %buf, i64 %off
  call ptr @memcpy(ptr %dst, ptr %sep, i64 %sepn)
  %off.sep = add i64 %off, %sepn
  %dst2 = getelementptr i8, ptr %buf, i64 %off.sep
  call ptr @memcpy(ptr %dst2, ptr %elem2, i64 %elen2)
  %off2 = add i64 %off.sep, %elen2
  %j2 = add i64 %j, 1
  br label %copy
done:
  %endp = getelementptr i8, ptr %buf, i64 %off
  store i8 0, ptr %endp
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
  %r1 = call i32 @rand()
  %r2 = call i32 @rand()
  %a = zext i32 %r1 to i64
  %b = zext i32 %r2 to i64
  %ash = shl i64 %a, 32
  %r = or i64 %ash, %b
  %diff = sub i64 %hi, %lo
  %span = add i64 %diff, 1
  %full = icmp eq i64 %span, 0
  br i1 %full, label %fullrange, label %modrange
fullrange:
  %v = add i64 %lo, %r
  ret i64 %v
modrange:
  %m = urem i64 %r, %span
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

define i1 @kat_llvm_starts_with(ptr %s, ptr %pre) {
entry:
  %n = call i64 @strlen(ptr %pre)
  %r = call i32 @strncmp(ptr %s, ptr %pre, i64 %n)
  %ok = icmp eq i32 %r, 0
  ret i1 %ok
}

define i1 @kat_llvm_ends_with(ptr %s, ptr %suf) {
entry:
  %ls = call i64 @strlen(ptr %s)
  %lf = call i64 @strlen(ptr %suf)
  %longer = icmp sgt i64 %lf, %ls
  br i1 %longer, label %no, label %cmp
no:
  ret i1 false
cmp:
  %off = sub i64 %ls, %lf
  %tail = getelementptr i8, ptr %s, i64 %off
  %r = call i32 @strcmp(ptr %tail, ptr %suf)
  %ok = icmp eq i32 %r, 0
  ret i1 %ok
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

define i64 @kat_llvm_byte_at(ptr %s, i64 %i) {
entry:
  %ls = call i64 @strlen(ptr %s)
  %neg = icmp slt i64 %i, 0
  %big = icmp sge i64 %i, %ls
  %bad = or i1 %neg, %big
  br i1 %bad, label %zero, label %ok
zero:
  ret i64 0
ok:
  %p = getelementptr i8, ptr %s, i64 %i
  %b = load i8, ptr %p
  %v = zext i8 %b to i64
  ret i64 %v
}

define i64 @kat_llvm_char_count(ptr %s) {
entry:
  %ls = call i64 @strlen(ptr %s)
  %i = alloca i64
  %n = alloca i64
  store i64 0, ptr %i
  store i64 0, ptr %n
  br label %loop
loop:
  %iv = load i64, ptr %i
  %go = icmp slt i64 %iv, %ls
  br i1 %go, label %body, label %done
body:
  %p = getelementptr i8, ptr %s, i64 %iv
  %b = load i8, ptr %p
  %c = zext i8 %b to i64
  %cont = call i1 @kat_llvm_utf8_cont(i64 %c)
  br i1 %cont, label %next, label %count
count:
  %nv = load i64, ptr %n
  %nv2 = add i64 %nv, 1
  store i64 %nv2, ptr %n
  br label %next
next:
  %iv2 = add i64 %iv, 1
  store i64 %iv2, ptr %i
  br label %loop
done:
  %r = load i64, ptr %n
  ret i64 %r
}

define i64 @kat_llvm_codepoint_at(ptr %s, i64 %i) {
entry:
  %cp = alloca i64
  %ls = call i64 @strlen(ptr %s)
  %neg = icmp slt i64 %i, 0
  %big = icmp sge i64 %i, %ls
  %bad = or i1 %neg, %big
  br i1 %bad, label %invalid, label %decode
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

define ptr @kat_llvm_substring(ptr %s, i64 %start0, i64 %len0) {
entry:
  %ls = call i64 @strlen(ptr %s)
  %start = alloca i64
  %len = alloca i64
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
  %i = alloca i64
  %cp = alloca i64
  store i64 0, ptr %i
  br label %loop
loop:
  %iv = load i64, ptr %i
  %go = icmp slt i64 %iv, %n
  br i1 %go, label %body, label %done
body:
  %w = call i64 @kat_llvm_utf8_decode(ptr %buf, i64 %n, i64 %iv, ptr %cp)
  %bad = icmp eq i64 %w, 0
  br i1 %bad, label %skip, label %map
skip:
  %iv2 = add i64 %iv, 1
  store i64 %iv2, ptr %i
  br label %loop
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
  %iv3 = add i64 %iv, %w
  store i64 %iv3, ptr %i
  br label %loop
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

define ptr @kat_llvm_trim(ptr %s) {
entry:
  %a = alloca i64
  %b = alloca i64
  %ls = call i64 @strlen(ptr %s)
  store i64 0, ptr %a
  store i64 %ls, ptr %b
  br label %front
front:
  %av = load i64, ptr %a
  %bv = load i64, ptr %b
  %lt = icmp slt i64 %av, %bv
  br i1 %lt, label %front.check, label %back
front.check:
  %p = getelementptr i8, ptr %s, i64 %av
  %byte = load i8, ptr %p
  %c = zext i8 %byte to i64
  %sp = call i1 @kat_llvm_is_space(i64 %c)
  br i1 %sp, label %front.step, label %back
front.step:
  %av2 = add i64 %av, 1
  store i64 %av2, ptr %a
  br label %front
back:
  %bv2 = load i64, ptr %b
  %av3 = load i64, ptr %a
  %gt = icmp sgt i64 %bv2, %av3
  br i1 %gt, label %back.check, label %slice
back.check:
  %lasti = sub i64 %bv2, 1
  %p2 = getelementptr i8, ptr %s, i64 %lasti
  %byte2 = load i8, ptr %p2
  %c2 = zext i8 %byte2 to i64
  %sp2 = call i1 @kat_llvm_is_space(i64 %c2)
  br i1 %sp2, label %back.step, label %slice
back.step:
  store i64 %lasti, ptr %b
  br label %back
slice:
  %av4 = load i64, ptr %a
  %bv3 = load i64, ptr %b
  %n = sub i64 %bv3, %av4
  %r = call ptr @kat_llvm_substring(ptr %s, i64 %av4, i64 %n)
  ret ptr %r
}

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
  %ge0 = icmp sge i64 %c3, 48
  %le9 = icmp sle i64 %c3, 57
  %isdigit = and i1 %ge0, %le9
  br i1 %isdigit, label %accum, label %finish
accum:
  %d = sub i64 %c3, 48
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

define ptr @kat_llvm_replace(ptr %s, ptr %from, ptr %to, ptr %file, i64 %line) {
entry:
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
  %i = alloca i64
  %count = alloca i64
  store i64 0, ptr %i
  store i64 0, ptr %count
  br label %count.loop
count.loop:
  %iv = load i64, ptr %i
  %end = add i64 %iv, %lf
  %go = icmp sle i64 %end, %ls
  br i1 %go, label %count.check, label %count.done
count.check:
  %p = getelementptr i8, ptr %s, i64 %iv
  %cmp = call i32 @strncmp(ptr %p, ptr %from, i64 %lf)
  %match = icmp eq i32 %cmp, 0
  br i1 %match, label %count.hit, label %count.step
count.hit:
  %cv = load i64, ptr %count
  %cv2 = add i64 %cv, 1
  store i64 %cv2, ptr %count
  %iv2 = add i64 %iv, %lf
  store i64 %iv2, ptr %i
  br label %count.loop
count.step:
  %iv3 = add i64 %iv, 1
  store i64 %iv3, ptr %i
  br label %count.loop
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
  %o = alloca i64
  store i64 0, ptr %i
  store i64 0, ptr %o
  br label %fill.loop
fill.loop:
  %iv4 = load i64, ptr %i
  %go2 = icmp slt i64 %iv4, %ls
  br i1 %go2, label %fill.check, label %fill.done
fill.check:
  %end2 = add i64 %iv4, %lf
  %fits = icmp sle i64 %end2, %ls
  br i1 %fits, label %fill.cmp, label %fill.byte
fill.cmp:
  %p2 = getelementptr i8, ptr %s, i64 %iv4
  %cmp2 = call i32 @strncmp(ptr %p2, ptr %from, i64 %lf)
  %match2 = icmp eq i32 %cmp2, 0
  br i1 %match2, label %fill.repl, label %fill.byte
fill.repl:
  %ov = load i64, ptr %o
  %dst = getelementptr i8, ptr %buf, i64 %ov
  call ptr @memcpy(ptr %dst, ptr %to, i64 %lt)
  %ov2 = add i64 %ov, %lt
  store i64 %ov2, ptr %o
  %iv5 = add i64 %iv4, %lf
  store i64 %iv5, ptr %i
  br label %fill.loop
fill.byte:
  %ov3 = load i64, ptr %o
  %src = getelementptr i8, ptr %s, i64 %iv4
  %byte = load i8, ptr %src
  %dst2 = getelementptr i8, ptr %buf, i64 %ov3
  store i8 %byte, ptr %dst2
  %ov4 = add i64 %ov3, 1
  store i64 %ov4, ptr %o
  %iv6 = add i64 %iv4, 1
  store i64 %iv6, ptr %i
  br label %fill.loop
fill.done:
  %ov5 = load i64, ptr %o
  %endp = getelementptr i8, ptr %buf, i64 %ov5
  store i8 0, ptr %endp
  ret ptr %buf
}

define ptr @kat_llvm_repeat(ptr %s, i64 %n, ptr %file, i64 %line) {
entry:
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
  %r = alloca i64
  store i64 0, ptr %r
  br label %loop
loop:
  %rv = load i64, ptr %r
  %go = icmp slt i64 %rv, %n
  br i1 %go, label %body, label %done
body:
  %off = mul i64 %rv, %ls
  %dst = getelementptr i8, ptr %buf, i64 %off
  call ptr @memcpy(ptr %dst, ptr %s, i64 %ls)
  %rv2 = add i64 %rv, 1
  store i64 %rv2, ptr %r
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
  %i = alloca i64
  store i64 0, ptr %i
  br label %padloop
padloop:
  %iv = load i64, ptr %i
  %go = icmp slt i64 %iv, %padbytes
  br i1 %go, label %padbody, label %paddone
padbody:
  %pi = srem i64 %iv, %lp
  %src = getelementptr i8, ptr %pad, i64 %pi
  %byte = load i8, ptr %src
  %dstoff = add i64 %padoff, %iv
  %dst = getelementptr i8, ptr %buf, i64 %dstoff
  store i8 %byte, ptr %dst
  %iv2 = add i64 %iv, 1
  store i64 %iv2, ptr %i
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
; llvm_stats.c -- see that file for regeneration.
define double @kat_llvm_stat(i64 %0, ptr %1, i64 %2, double %3, ptr %4) {
  %6 = icmp slt i64 %0, 10
  %7 = and i64 %0, -2
  %8 = icmp eq i64 %7, 18
  %9 = or i1 %6, %8
  br i1 %9, label %10, label %297

10:                                               ; preds = %5
  %11 = icmp eq i64 %0, 19
  %12 = add i64 %0, -3
  %13 = icmp ult i64 %12, 2
  %14 = or i1 %11, %13
  %15 = zext i1 %14 to i64
  %16 = icmp sgt i64 %2, %15
  %17 = zext i1 %16 to i64
  store i64 %17, ptr %4, align 8
  %18 = icmp sgt i64 %2, 0
  switch i64 %0, label %23 [
    i64 0, label %22
    i64 7, label %21
    i64 8, label %20
    i64 9, label %19
  ]

19:                                               ; preds = %10
  br i1 %18, label %148, label %143

20:                                               ; preds = %10
  br i1 %18, label %131, label %127

21:                                               ; preds = %10
  br i1 %18, label %49, label %42

22:                                               ; preds = %10
  br i1 %18, label %27, label %1023

23:                                               ; preds = %10
  br i1 %18, label %24, label %192

24:                                               ; preds = %23
  %25 = add i64 %0, -5
  %26 = icmp ult i64 %25, 2
  br label %197

27:                                               ; preds = %22, %27
  %28 = phi double [ %36, %27 ], [ 0.000000e+00, %22 ]
  %29 = phi i64 [ %33, %27 ], [ 0, %22 ]
  %30 = getelementptr inbounds nuw [8 x i8], ptr %1, i64 %29
  %31 = load double, ptr %30, align 8
  %32 = fsub double %31, %28
  %33 = add nuw nsw i64 %29, 1
  %34 = uitofp nneg i64 %33 to double
  %35 = fdiv double %32, %34
  %36 = fadd double %28, %35
  %37 = icmp eq i64 %33, %2
  br i1 %37, label %1023, label %27

38:                                               ; preds = %112
  %39 = icmp ne i32 %116, 0
  %40 = icmp ne i32 %115, 0
  %41 = icmp ne i32 %114, 0
  br label %42

42:                                               ; preds = %38, %21
  %43 = phi i1 [ false, %21 ], [ %41, %38 ]
  %44 = phi i1 [ false, %21 ], [ %40, %38 ]
  %45 = phi i1 [ false, %21 ], [ %39, %38 ]
  %46 = phi double [ 0.000000e+00, %21 ], [ %117, %38 ]
  %47 = select i1 %44, i1 %43, i1 false
  %48 = select i1 %45, i1 true, i1 %47
  br i1 %48, label %120, label %122

49:                                               ; preds = %21, %112
  %50 = phi double [ %117, %112 ], [ 0.000000e+00, %21 ]
  %51 = phi i32 [ %116, %112 ], [ 0, %21 ]
  %52 = phi i32 [ %115, %112 ], [ 0, %21 ]
  %53 = phi i32 [ %114, %112 ], [ 0, %21 ]
  %54 = phi i64 [ %113, %112 ], [ 0, %21 ]
  %55 = phi i64 [ %118, %112 ], [ 0, %21 ]
  %56 = getelementptr inbounds nuw [8 x i8], ptr %1, i64 %55
  %57 = load double, ptr %56, align 8
  %58 = fcmp ult double %57, 0.000000e+00
  br i1 %58, label %112, label %59

59:                                               ; preds = %49
  %60 = fcmp oeq double %57, 0.000000e+00
  br i1 %60, label %112, label %61

61:                                               ; preds = %59
  %62 = fcmp ogt double %57, f0x7FEFFFFFFFFFFFFF
  br i1 %62, label %112, label %63

63:                                               ; preds = %61
  %64 = add nsw i64 %54, 1
  %65 = bitcast double %57 to i64
  %66 = lshr i64 %65, 52
  %67 = trunc nuw nsw i64 %66 to i32
  %68 = add nsw i32 %67, -1023
  %69 = icmp eq i32 %68, 1024
  br i1 %69, label %106, label %70

70:                                               ; preds = %63
  %71 = icmp eq i64 %66, 0
  %72 = fmul nnan double %57, f0x43F0000000000000
  %73 = bitcast double %72 to i64
  %74 = select i1 %71, i64 %73, i64 %65
  %75 = and i64 %74, 4503599627370495
  %76 = or disjoint i64 %75, 4607182418800017408
  %77 = bitcast i64 %76 to double
  %78 = fcmp ogt double %77, f0x3FF6A09E667F3BCD
  %79 = fmul nnan double %77, 5.000000e-01
  %80 = select i1 %78, double %79, double %77
  %81 = fadd double %80, -1.000000e+00
  %82 = fadd double %80, 1.000000e+00
  %83 = fdiv double %81, %82
  %84 = fmul double %83, %83
  br label %96

85:                                               ; preds = %96
  %86 = lshr i64 %73, 52
  %87 = trunc nuw nsw i64 %86 to i32
  %88 = add nsw i32 %87, -1087
  %89 = select i1 %71, i32 %88, i32 %68
  %90 = zext i1 %78 to i32
  %91 = add nsw i32 %89, %90
  %92 = sitofp i32 %91 to double
  %93 = fmul nnan double %92, f0x3FE62E42FEFA39EF
  %94 = fmul double %102, 2.000000e+00
  %95 = fadd double %93, %94
  br label %106

96:                                               ; preds = %96, %70
  %97 = phi i32 [ 1, %70 ], [ %104, %96 ]
  %98 = phi double [ 0.000000e+00, %70 ], [ %102, %96 ]
  %99 = phi double [ %83, %70 ], [ %103, %96 ]
  %100 = uitofp nneg i32 %97 to double
  %101 = fdiv double %99, %100
  %102 = fadd double %98, %101
  %103 = fmul double %84, %99
  %104 = add nuw nsw i32 %97, 2
  %105 = icmp samesign ult i32 %97, 20
  br i1 %105, label %96, label %85

106:                                              ; preds = %63, %85
  %107 = phi double [ %95, %85 ], [ %57, %63 ]
  %108 = fsub double %107, %50
  %109 = sitofp i64 %64 to double
  %110 = fdiv double %108, %109
  %111 = fadd double %50, %110
  br label %112

112:                                              ; preds = %61, %59, %49, %106
  %113 = phi i64 [ %64, %106 ], [ %54, %49 ], [ %54, %59 ], [ %54, %61 ]
  %114 = phi i32 [ %53, %106 ], [ %53, %49 ], [ %53, %59 ], [ 1, %61 ]
  %115 = phi i32 [ %52, %106 ], [ %52, %49 ], [ 1, %59 ], [ %52, %61 ]
  %116 = phi i32 [ %51, %106 ], [ 1, %49 ], [ %51, %59 ], [ %51, %61 ]
  %117 = phi double [ %111, %106 ], [ %50, %49 ], [ %50, %59 ], [ %50, %61 ]
  %118 = add nuw nsw i64 %55, 1
  %119 = icmp eq i64 %118, %2
  br i1 %119, label %38, label %49

120:                                              ; preds = %42
  %121 = tail call double @llvm.sqrt.f64(double -1.000000e+00)
  br label %1023

122:                                              ; preds = %42
  %123 = select i1 %44, i1 true, i1 %43
  %124 = select i1 %44, double 0.000000e+00, double +inf
  br i1 %123, label %1023, label %125

125:                                              ; preds = %122
  %126 = tail call fastcc double @kat_exp(double %46)
  br label %1023

127:                                              ; preds = %131, %20
  %128 = phi double [ 0.000000e+00, %20 ], [ %137, %131 ]
  %129 = sitofp i64 %2 to double
  %130 = fdiv double %129, %128
  br label %1023

131:                                              ; preds = %20, %131
  %132 = phi double [ %137, %131 ], [ 0.000000e+00, %20 ]
  %133 = phi i64 [ %138, %131 ], [ 0, %20 ]
  %134 = getelementptr inbounds nuw [8 x i8], ptr %1, i64 %133
  %135 = load double, ptr %134, align 8
  %136 = fdiv double 1.000000e+00, %135
  %137 = fadd double %132, %136
  %138 = add nuw nsw i64 %133, 1
  %139 = icmp eq i64 %138, %2
  br i1 %139, label %127, label %131

140:                                              ; preds = %175
  %141 = icmp eq i32 %177, 0
  %142 = icmp eq i32 %176, 0
  br label %143

143:                                              ; preds = %140, %19
  %144 = phi i1 [ true, %19 ], [ %142, %140 ]
  %145 = phi i1 [ true, %19 ], [ %141, %140 ]
  %146 = phi double [ 0.000000e+00, %19 ], [ %178, %140 ]
  %147 = phi double [ 0.000000e+00, %19 ], [ %179, %140 ]
  br i1 %145, label %184, label %182

148:                                              ; preds = %19, %175
  %149 = phi double [ %179, %175 ], [ 0.000000e+00, %19 ]
  %150 = phi double [ %178, %175 ], [ 0.000000e+00, %19 ]
  %151 = phi i32 [ %177, %175 ], [ 0, %19 ]
  %152 = phi i32 [ %176, %175 ], [ 0, %19 ]
  %153 = phi i64 [ %180, %175 ], [ 0, %19 ]
  %154 = getelementptr inbounds nuw [8 x i8], ptr %1, i64 %153
  %155 = load double, ptr %154, align 8
  %156 = fcmp olt double %155, 0.000000e+00
  %157 = fneg double %155
  %158 = select i1 %156, double %157, double %155
  %159 = fcmp uno double %155, 0.000000e+00
  br i1 %159, label %175, label %160

160:                                              ; preds = %148
  %161 = fcmp ogt double %158, f0x7FEFFFFFFFFFFFFF
  br i1 %161, label %175, label %162

162:                                              ; preds = %160
  %163 = fcmp ogt double %158, %149
  br i1 %163, label %164, label %169

164:                                              ; preds = %162
  %165 = fdiv double %149, %158
  %166 = fmul double %150, %165
  %167 = fmul double %165, %166
  %168 = fadd double %167, 1.000000e+00
  br label %175

169:                                              ; preds = %162
  %170 = fcmp ogt double %149, 0.000000e+00
  br i1 %170, label %171, label %175

171:                                              ; preds = %169
  %172 = fdiv double %155, %149
  %173 = fmul double %172, %172
  %174 = fadd double %150, %173
  br label %175

175:                                              ; preds = %160, %148, %169, %171, %164
  %176 = phi i32 [ %152, %169 ], [ %152, %148 ], [ %152, %164 ], [ %152, %171 ], [ 1, %160 ]
  %177 = phi i32 [ %151, %169 ], [ 1, %148 ], [ %151, %164 ], [ %151, %171 ], [ %151, %160 ]
  %178 = phi double [ %150, %169 ], [ %150, %148 ], [ %168, %164 ], [ %174, %171 ], [ %150, %160 ]
  %179 = phi double [ %149, %169 ], [ %149, %148 ], [ %158, %164 ], [ %149, %171 ], [ %149, %160 ]
  %180 = add nuw nsw i64 %153, 1
  %181 = icmp eq i64 %180, %2
  br i1 %181, label %140, label %148

182:                                              ; preds = %143
  %183 = tail call double @llvm.sqrt.f64(double -1.000000e+00)
  br label %1023

184:                                              ; preds = %143
  br i1 %144, label %185, label %1023

185:                                              ; preds = %184
  %186 = fcmp oeq double %147, 0.000000e+00
  br i1 %186, label %1023, label %187

187:                                              ; preds = %185
  %188 = sitofp i64 %2 to double
  %189 = fdiv double %146, %188
  %190 = tail call double @llvm.sqrt.f64(double %189)
  %191 = fmul double %147, %190
  br label %1023

192:                                              ; preds = %239, %23
  %193 = phi double [ 0.000000e+00, %23 ], [ %240, %239 ]
  %194 = phi double [ 0.000000e+00, %23 ], [ %241, %239 ]
  %195 = phi double [ 0.000000e+00, %23 ], [ %244, %239 ]
  %196 = phi double [ 0.000000e+00, %23 ], [ %243, %239 ]
  switch i64 %0, label %290 [
    i64 1, label %247
    i64 2, label %250
    i64 3, label %254
    i64 4, label %258
    i64 5, label %263
    i64 6, label %272
    i64 18, label %280
  ]

197:                                              ; preds = %24, %239
  %198 = phi double [ 0.000000e+00, %24 ], [ %243, %239 ]
  %199 = phi double [ 0.000000e+00, %24 ], [ %244, %239 ]
  %200 = phi double [ 0.000000e+00, %24 ], [ %241, %239 ]
  %201 = phi double [ 0.000000e+00, %24 ], [ %240, %239 ]
  %202 = phi i64 [ 0, %24 ], [ %245, %239 ]
  %203 = getelementptr inbounds nuw [8 x i8], ptr %1, i64 %202
  %204 = load double, ptr %203, align 8
  %205 = fsub double %204, %198
  %206 = add nuw nsw i64 %202, 1
  %207 = uitofp nneg i64 %206 to double
  %208 = fdiv double %205, %207
  br i1 %26, label %209, label %235

209:                                              ; preds = %197
  %210 = fmul double %205, %208
  %211 = uitofp nneg i64 %202 to double
  %212 = fmul double %210, %211
  %213 = fadd double %198, %208
  %214 = fmul double %208, %212
  %215 = fmul double %208, %214
  %216 = fmul nnan double %211, %211
  %217 = fsub nnan double %216, %211
  %218 = fadd nnan double %217, 1.000000e+00
  %219 = fmul double %218, %215
  %220 = fmul double %208, 6.000000e+00
  %221 = fmul double %208, %220
  %222 = fmul double %199, %221
  %223 = fadd double %222, %219
  %224 = fmul double %208, 4.000000e+00
  %225 = fmul double %200, %224
  %226 = fsub double %223, %225
  %227 = fadd double %201, %226
  %228 = add nsw i64 %202, -1
  %229 = sitofp i64 %228 to double
  %230 = fmul double %214, %229
  %231 = fmul double %208, 3.000000e+00
  %232 = fmul double %199, %231
  %233 = fsub double %230, %232
  %234 = fadd double %200, %233
  br label %239

235:                                              ; preds = %197
  %236 = fadd double %198, %208
  %237 = fsub double %204, %236
  %238 = fmul double %205, %237
  br label %239

239:                                              ; preds = %235, %209
  %240 = phi double [ %227, %209 ], [ %201, %235 ]
  %241 = phi double [ %234, %209 ], [ %200, %235 ]
  %242 = phi double [ %212, %209 ], [ %238, %235 ]
  %243 = phi double [ %213, %209 ], [ %236, %235 ]
  %244 = fadd double %199, %242
  %245 = add nuw nsw i64 %202, 1
  %246 = icmp eq i64 %245, %2
  br i1 %246, label %192, label %197

247:                                              ; preds = %192
  %248 = sitofp i64 %2 to double
  %249 = fdiv double %195, %248
  br label %1023

250:                                              ; preds = %192
  %251 = sitofp i64 %2 to double
  %252 = fdiv double %195, %251
  %253 = tail call double @llvm.sqrt.f64(double %252)
  br label %1023

254:                                              ; preds = %192
  %255 = add nsw i64 %2, -1
  %256 = sitofp i64 %255 to double
  %257 = fdiv double %195, %256
  br label %1023

258:                                              ; preds = %192
  %259 = add nsw i64 %2, -1
  %260 = sitofp i64 %259 to double
  %261 = fdiv double %195, %260
  %262 = tail call double @llvm.sqrt.f64(double %261)
  br label %1023

263:                                              ; preds = %192
  %264 = fcmp oeq double %195, 0.000000e+00
  br i1 %264, label %1023, label %265

265:                                              ; preds = %263
  %266 = sitofp i64 %2 to double
  %267 = tail call ninf double @llvm.sqrt.f64(double %266)
  %268 = fmul double %267, %194
  %269 = tail call double @llvm.sqrt.f64(double %195)
  %270 = fmul double %195, %269
  %271 = fdiv double %268, %270
  br label %1023

272:                                              ; preds = %192
  %273 = fcmp oeq double %195, 0.000000e+00
  br i1 %273, label %1023, label %274

274:                                              ; preds = %272
  %275 = sitofp i64 %2 to double
  %276 = fmul double %193, %275
  %277 = fmul double %195, %195
  %278 = fdiv double %276, %277
  %279 = fadd double %278, -3.000000e+00
  br label %1023

280:                                              ; preds = %192
  %281 = fcmp oeq double %195, 0.000000e+00
  br i1 %281, label %1023, label %282

282:                                              ; preds = %280
  %283 = sitofp i64 %2 to double
  %284 = fdiv double %195, %283
  %285 = tail call double @llvm.sqrt.f64(double %284)
  %286 = fcmp olt double %196, 0.000000e+00
  %287 = fneg double %196
  %288 = select i1 %286, double %287, double %196
  %289 = fdiv double %285, %288
  br label %1023

290:                                              ; preds = %192
  %291 = add nsw i64 %2, -1
  %292 = sitofp i64 %291 to double
  %293 = fdiv double %195, %292
  %294 = sitofp i64 %2 to double
  %295 = fdiv double %293, %294
  %296 = tail call double @llvm.sqrt.f64(double %295)
  br label %1023

297:                                              ; preds = %5
  %298 = icmp sgt i64 %2, 0
  %299 = fcmp oge double %3, 0.000000e+00
  %300 = and i1 %298, %299
  br i1 %300, label %301, label %308

301:                                              ; preds = %297
  %302 = and i64 %0, 9223372036854775806
  %303 = icmp eq i64 %302, 16
  %304 = fcmp olt double %3, 5.000000e-01
  %305 = fcmp ole double %3, 1.000000e+00
  %306 = select i1 %303, i1 %304, i1 %305
  %307 = zext i1 %306 to i64
  store i64 %307, ptr %4, align 8
  br i1 %306, label %340, label %1023

308:                                              ; preds = %297
  store i64 0, ptr %4, align 8
  br label %1023

309:                                              ; preds = %340
  %310 = icmp sgt i64 %2, 1
  br i1 %310, label %311, label %338

311:                                              ; preds = %309
  %312 = lshr i64 %2, 1
  br label %313

313:                                              ; preds = %316, %311
  %314 = phi i64 [ %317, %316 ], [ %312, %311 ]
  %315 = icmp slt i64 %314, %2
  br i1 %315, label %319, label %316

316:                                              ; preds = %333, %313
  %317 = lshr i64 %314, 1
  %318 = icmp eq i64 %317, 0
  br i1 %318, label %338, label %313

319:                                              ; preds = %313, %333
  %320 = phi i64 [ %336, %333 ], [ %314, %313 ]
  %321 = getelementptr inbounds nuw [8 x i8], ptr %1, i64 %320
  %322 = load double, ptr %321, align 8
  %323 = icmp samesign ult i64 %320, %314
  br i1 %323, label %333, label %324

324:                                              ; preds = %319, %330
  %325 = phi i64 [ %326, %330 ], [ %320, %319 ]
  %326 = sub nsw i64 %325, %314
  %327 = getelementptr inbounds nuw [8 x i8], ptr %1, i64 %326
  %328 = load double, ptr %327, align 8
  %329 = fcmp ogt double %328, %322
  br i1 %329, label %330, label %333

330:                                              ; preds = %324
  %331 = getelementptr inbounds nuw [8 x i8], ptr %1, i64 %325
  store double %328, ptr %331, align 8
  %332 = icmp slt i64 %326, %314
  br i1 %332, label %333, label %324

333:                                              ; preds = %330, %324, %319
  %334 = phi i64 [ %320, %319 ], [ %325, %324 ], [ %326, %330 ]
  %335 = getelementptr inbounds [8 x i8], ptr %1, i64 %334
  store double %322, ptr %335, align 8
  %336 = add nuw nsw i64 %320, 1
  %337 = icmp eq i64 %336, %2
  br i1 %337, label %316, label %319

338:                                              ; preds = %316, %309
  %339 = tail call double @llvm.sqrt.f64(double -1.000000e+00)
  switch i64 %0, label %864 [
    i64 10, label %349
    i64 11, label %349
    i64 13, label %353
    i64 14, label %391
    i64 15, label %407
    i64 16, label %415
    i64 17, label %439
    i64 24, label %467
    i64 25, label %477
    i64 26, label %506
    i64 27, label %546
    i64 28, label %546
    i64 29, label %546
    i64 30, label %546
    i64 32, label %546
    i64 31, label %800
    i64 33, label %804
    i64 34, label %806
    i64 12, label %865
    i64 20, label %865
    i64 21, label %865
    i64 22, label %865
    i64 36, label %865
    i64 38, label %865
    i64 39, label %865
    i64 23, label %858
    i64 35, label %858
    i64 37, label %858
    i64 40, label %858
    i64 41, label %858
    i64 42, label %858
    i64 43, label %859
    i64 44, label %859
    i64 45, label %859
    i64 46, label %859
    i64 47, label %860
    i64 48, label %860
    i64 49, label %860
    i64 50, label %860
    i64 51, label %860
    i64 52, label %861
    i64 53, label %862
    i64 54, label %863
  ]

340:                                              ; preds = %301, %340
  %341 = phi i32 [ %346, %340 ], [ 0, %301 ]
  %342 = phi i64 [ %347, %340 ], [ 0, %301 ]
  %343 = getelementptr inbounds nuw [8 x i8], ptr %1, i64 %342
  %344 = load double, ptr %343, align 8
  %345 = fcmp uno double %344, 0.000000e+00
  %346 = select i1 %345, i32 1, i32 %341
  %347 = add nuw nsw i64 %342, 1
  %348 = icmp eq i64 %347, %2
  br i1 %348, label %309, label %340

349:                                              ; preds = %338, %338
  %350 = icmp eq i32 %346, 0
  br i1 %350, label %351, label %1023

351:                                              ; preds = %349
  %352 = tail call fastcc double @kat_stat_quantile(ptr %1, i64 %2, double %3)
  br label %1023

353:                                              ; preds = %338
  %354 = load double, ptr %1, align 8
  %355 = icmp sgt i64 %2, 1
  br i1 %355, label %361, label %358

356:                                              ; preds = %377
  %357 = icmp sgt i64 %380, %379
  br label %358

358:                                              ; preds = %356, %353
  %359 = phi double [ %354, %353 ], [ %378, %356 ]
  %360 = phi i1 [ false, %353 ], [ %357, %356 ]
  br i1 %360, label %383, label %387

361:                                              ; preds = %353, %377
  %362 = phi i64 [ %381, %377 ], [ 1, %353 ]
  %363 = phi i64 [ %380, %377 ], [ 1, %353 ]
  %364 = phi i64 [ %379, %377 ], [ 1, %353 ]
  %365 = phi double [ %378, %377 ], [ %354, %353 ]
  %366 = getelementptr inbounds nuw [8 x i8], ptr %1, i64 %362
  %367 = load double, ptr %366, align 8
  %368 = getelementptr i8, ptr %366, i64 -8
  %369 = load double, ptr %368, align 8
  %370 = fcmp oeq double %367, %369
  br i1 %370, label %371, label %373

371:                                              ; preds = %361
  %372 = add nsw i64 %363, 1
  br label %377

373:                                              ; preds = %361
  %374 = icmp sgt i64 %363, %364
  %375 = select i1 %374, double %369, double %365
  %376 = tail call i64 @llvm.smax.i64(i64 %363, i64 %364)
  br label %377

377:                                              ; preds = %371, %373
  %378 = phi double [ %365, %371 ], [ %375, %373 ]
  %379 = phi i64 [ %364, %371 ], [ %376, %373 ]
  %380 = phi i64 [ %372, %371 ], [ 1, %373 ]
  %381 = add nuw nsw i64 %362, 1
  %382 = icmp eq i64 %381, %2
  br i1 %382, label %356, label %361

383:                                              ; preds = %358
  %384 = getelementptr [8 x i8], ptr %1, i64 %2
  %385 = getelementptr i8, ptr %384, i64 -8
  %386 = load double, ptr %385, align 8
  br label %387

387:                                              ; preds = %383, %358
  %388 = phi double [ %386, %383 ], [ %359, %358 ]
  %389 = icmp eq i32 %346, 0
  %390 = select i1 %389, double %388, double %339
  br label %1023

391:                                              ; preds = %338
  %392 = tail call fastcc double @kat_stat_quantile(ptr %1, i64 %2, double 5.000000e-01)
  br label %395

393:                                              ; preds = %395
  tail call fastcc void @kat_stat_sort(ptr %1, i64 %2)
  %394 = icmp eq i32 %346, 0
  br i1 %394, label %405, label %1023

395:                                              ; preds = %391, %395
  %396 = phi i64 [ %403, %395 ], [ 0, %391 ]
  %397 = getelementptr inbounds nuw [8 x i8], ptr %1, i64 %396
  %398 = load double, ptr %397, align 8
  %399 = fsub double %398, %392
  %400 = fcmp olt double %399, 0.000000e+00
  %401 = fneg double %399
  %402 = select i1 %400, double %401, double %399
  store double %402, ptr %397, align 8
  %403 = add nuw nsw i64 %396, 1
  %404 = icmp eq i64 %403, %2
  br i1 %404, label %393, label %395

405:                                              ; preds = %393
  %406 = tail call fastcc double @kat_stat_quantile(ptr %1, i64 %2, double 5.000000e-01)
  br label %1023

407:                                              ; preds = %338
  %408 = icmp eq i32 %346, 0
  br i1 %408, label %409, label %1023

409:                                              ; preds = %407
  %410 = getelementptr [8 x i8], ptr %1, i64 %2
  %411 = getelementptr i8, ptr %410, i64 -8
  %412 = load double, ptr %411, align 8
  %413 = load double, ptr %1, align 8
  %414 = fsub double %412, %413
  br label %1023

415:                                              ; preds = %338
  %416 = uitofp nneg i64 %2 to double
  %417 = fmul double %3, %416
  %418 = fptosi double %417 to i64
  %419 = sub nsw i64 %2, %418
  %420 = icmp sgt i64 %419, %418
  br i1 %420, label %421, label %423

421:                                              ; preds = %415
  %422 = sub i64 1, %418
  br label %427

423:                                              ; preds = %427, %415
  %424 = phi double [ 0.000000e+00, %415 ], [ %436, %427 ]
  %425 = icmp eq i32 %346, 0
  %426 = select i1 %425, double %424, double %339
  br label %1023

427:                                              ; preds = %421, %427
  %428 = phi i64 [ %437, %427 ], [ %418, %421 ]
  %429 = phi double [ %436, %427 ], [ 0.000000e+00, %421 ]
  %430 = getelementptr inbounds [8 x i8], ptr %1, i64 %428
  %431 = load double, ptr %430, align 8
  %432 = fsub double %431, %429
  %433 = add i64 %428, %422
  %434 = sitofp i64 %433 to double
  %435 = fdiv double %432, %434
  %436 = fadd double %429, %435
  %437 = add nsw i64 %428, 1
  %438 = icmp eq i64 %437, %419
  br i1 %438, label %423, label %427

439:                                              ; preds = %338
  %440 = uitofp nneg i64 %2 to double
  %441 = fmul double %3, %440
  %442 = fptosi double %441 to i64
  %443 = getelementptr inbounds [8 x i8], ptr %1, i64 %442
  %444 = load double, ptr %443, align 8
  %445 = xor i64 %442, -1
  %446 = getelementptr [8 x i8], ptr %1, i64 %2
  %447 = getelementptr [8 x i8], ptr %446, i64 %445
  %448 = load double, ptr %447, align 8
  br label %452

449:                                              ; preds = %452
  %450 = icmp eq i32 %346, 0
  %451 = select i1 %450, double %465, double %339
  br label %1023

452:                                              ; preds = %439, %452
  %453 = phi i64 [ %462, %452 ], [ 0, %439 ]
  %454 = phi double [ %465, %452 ], [ 0.000000e+00, %439 ]
  %455 = getelementptr inbounds nuw [8 x i8], ptr %1, i64 %453
  %456 = load double, ptr %455, align 8
  %457 = fcmp olt double %456, %444
  %458 = fcmp ogt double %456, %448
  %459 = select i1 %458, double %448, double %456
  %460 = select i1 %457, double %444, double %459
  %461 = fsub double %460, %454
  %462 = add nuw nsw i64 %453, 1
  %463 = uitofp nneg i64 %462 to double
  %464 = fdiv double %461, %463
  %465 = fadd double %454, %464
  %466 = icmp eq i64 %462, %2
  br i1 %466, label %449, label %452

467:                                              ; preds = %338
  %468 = icmp eq i32 %346, 0
  br i1 %468, label %469, label %1023

469:                                              ; preds = %467
  %470 = load double, ptr %1, align 8
  %471 = fmul double %470, 5.000000e-01
  %472 = getelementptr [8 x i8], ptr %1, i64 %2
  %473 = getelementptr i8, ptr %472, i64 -8
  %474 = load double, ptr %473, align 8
  %475 = fmul double %474, 5.000000e-01
  %476 = fadd double %471, %475
  br label %1023

477:                                              ; preds = %338, %477
  %478 = phi i64 [ %483, %477 ], [ 0, %338 ]
  %479 = phi double [ %486, %477 ], [ 0.000000e+00, %338 ]
  %480 = getelementptr inbounds nuw [8 x i8], ptr %1, i64 %478
  %481 = load double, ptr %480, align 8
  %482 = fsub double %481, %479
  %483 = add nuw nsw i64 %478, 1
  %484 = uitofp nneg i64 %483 to double
  %485 = fdiv double %482, %484
  %486 = fadd double %479, %485
  %487 = icmp eq i64 %483, %2
  br i1 %487, label %491, label %477

488:                                              ; preds = %491
  %489 = icmp eq i32 %346, 0
  %490 = select i1 %489, double %504, double %339
  br label %1023

491:                                              ; preds = %477, %491
  %492 = phi i64 [ %501, %491 ], [ 0, %477 ]
  %493 = phi double [ %504, %491 ], [ 0.000000e+00, %477 ]
  %494 = getelementptr inbounds nuw [8 x i8], ptr %1, i64 %492
  %495 = load double, ptr %494, align 8
  %496 = fsub double %495, %486
  %497 = fcmp olt double %496, 0.000000e+00
  %498 = fneg double %496
  %499 = select i1 %497, double %498, double %496
  %500 = fsub double %499, %493
  %501 = add nuw nsw i64 %492, 1
  %502 = uitofp nneg i64 %501 to double
  %503 = fdiv double %500, %502
  %504 = fadd double %493, %503
  %505 = icmp eq i64 %501, %2
  br i1 %505, label %488, label %491

506:                                              ; preds = %338
  %507 = getelementptr [8 x i8], ptr %1, i64 %2
  %508 = getelementptr i8, ptr %507, i64 -8
  %509 = load double, ptr %508, align 8
  %510 = fcmp oeq double %509, 0.000000e+00
  br label %513

511:                                              ; preds = %521
  %512 = fcmp oeq double %523, 0.000000e+00
  br i1 %512, label %537, label %529

513:                                              ; preds = %506, %521
  %514 = phi i64 [ 0, %506 ], [ %524, %521 ]
  %515 = phi double [ 0.000000e+00, %506 ], [ %527, %521 ]
  %516 = phi double [ 0.000000e+00, %506 ], [ %523, %521 ]
  br i1 %510, label %521, label %517

517:                                              ; preds = %513
  %518 = getelementptr inbounds nuw [8 x i8], ptr %1, i64 %514
  %519 = load double, ptr %518, align 8
  %520 = fdiv double %519, %509
  br label %521

521:                                              ; preds = %513, %517
  %522 = phi double [ %520, %517 ], [ 0.000000e+00, %513 ]
  %523 = fadd double %516, %522
  %524 = add nuw nsw i64 %514, 1
  %525 = uitofp nneg i64 %524 to double
  %526 = fmul double %522, %525
  %527 = fadd double %515, %526
  %528 = icmp eq i64 %524, %2
  br i1 %528, label %511, label %513

529:                                              ; preds = %511
  %530 = fmul double %527, 2.000000e+00
  %531 = uitofp nneg i64 %2 to double
  %532 = fmul double %523, %531
  %533 = fdiv double %530, %532
  %534 = fadd double %531, 1.000000e+00
  %535 = fdiv double %534, %531
  %536 = fsub double %533, %535
  br label %537

537:                                              ; preds = %511, %529
  %538 = phi double [ %536, %529 ], [ 0.000000e+00, %511 ]
  %539 = icmp eq i32 %346, 0
  br i1 %539, label %540, label %1023

540:                                              ; preds = %537
  %541 = load double, ptr %1, align 8
  %542 = fcmp olt double %541, 0.000000e+00
  br i1 %542, label %1023, label %543

543:                                              ; preds = %540
  %544 = fcmp olt double %538, 0.000000e+00
  %545 = select i1 %544, double 0.000000e+00, double %538
  br label %1023

546:                                              ; preds = %338, %338, %338, %338, %338
  %547 = getelementptr [8 x i8], ptr %1, i64 %2
  %548 = getelementptr i8, ptr %547, i64 -8
  %549 = load double, ptr %548, align 8
  %550 = fcmp oeq double %549, 0.000000e+00
  br label %562

551:                                              ; preds = %569
  switch i64 %0, label %559 [
    i64 27, label %557
    i64 28, label %555
    i64 29, label %552
    i64 30, label %737
  ]

552:                                              ; preds = %551
  %553 = fcmp oeq double %571, 0.000000e+00
  %554 = uitofp nneg i64 %2 to double
  br label %665

555:                                              ; preds = %551
  %556 = fcmp oeq double %571, 0.000000e+00
  br label %596

557:                                              ; preds = %551
  %558 = fcmp oeq double %571, 0.000000e+00
  br label %576

559:                                              ; preds = %551
  %560 = fcmp oeq double %571, 0.000000e+00
  %561 = uitofp nneg i64 %2 to double
  br label %773

562:                                              ; preds = %546, %569
  %563 = phi i64 [ 0, %546 ], [ %572, %569 ]
  %564 = phi double [ 0.000000e+00, %546 ], [ %571, %569 ]
  br i1 %550, label %569, label %565

565:                                              ; preds = %562
  %566 = getelementptr inbounds nuw [8 x i8], ptr %1, i64 %563
  %567 = load double, ptr %566, align 8
  %568 = fdiv double %567, %549
  br label %569

569:                                              ; preds = %562, %565
  %570 = phi double [ %568, %565 ], [ 0.000000e+00, %562 ]
  %571 = fadd double %564, %570
  %572 = add nuw nsw i64 %563, 1
  %573 = icmp eq i64 %572, %2
  br i1 %573, label %551, label %562

574:                                              ; preds = %585
  %575 = icmp eq i32 %346, 0
  br i1 %575, label %590, label %1023

576:                                              ; preds = %557, %585
  %577 = phi i64 [ 0, %557 ], [ %588, %585 ]
  %578 = phi double [ 0.000000e+00, %557 ], [ %587, %585 ]
  br i1 %558, label %585, label %579

579:                                              ; preds = %576
  %580 = getelementptr inbounds nuw [8 x i8], ptr %1, i64 %577
  %581 = load double, ptr %580, align 8
  %582 = fdiv double %581, %549
  %583 = fdiv double %582, %571
  %584 = fmul double %583, %583
  br label %585

585:                                              ; preds = %576, %579
  %586 = phi double [ %584, %579 ], [ 0.000000e+00, %576 ]
  %587 = fadd double %578, %586
  %588 = add nuw nsw i64 %577, 1
  %589 = icmp eq i64 %588, %2
  br i1 %589, label %574, label %576

590:                                              ; preds = %574
  %591 = load double, ptr %1, align 8
  %592 = fcmp olt double %591, 0.000000e+00
  br i1 %592, label %1023, label %593

593:                                              ; preds = %590
  br label %1023

594:                                              ; preds = %653
  %595 = icmp eq i32 %346, 0
  br i1 %595, label %657, label %1023

596:                                              ; preds = %555, %653
  %597 = phi i64 [ 0, %555 ], [ %655, %653 ]
  %598 = phi double [ 0.000000e+00, %555 ], [ %654, %653 ]
  br i1 %556, label %604, label %599

599:                                              ; preds = %596
  %600 = getelementptr inbounds nuw [8 x i8], ptr %1, i64 %597
  %601 = load double, ptr %600, align 8
  %602 = fdiv double %601, %549
  %603 = fdiv double %602, %571
  br label %604

604:                                              ; preds = %596, %599
  %605 = phi double [ %603, %599 ], [ 0.000000e+00, %596 ]
  %606 = fcmp ogt double %605, 0.000000e+00
  br i1 %606, label %607, label %653

607:                                              ; preds = %604
  %608 = bitcast double %605 to i64
  %609 = lshr i64 %608, 52
  %610 = trunc nuw nsw i64 %609 to i32
  %611 = add nsw i32 %610, -1023
  %612 = icmp eq i32 %611, 1024
  br i1 %612, label %649, label %613

613:                                              ; preds = %607
  %614 = icmp eq i64 %609, 0
  %615 = fmul nnan double %605, f0x43F0000000000000
  %616 = bitcast double %615 to i64
  %617 = select i1 %614, i64 %616, i64 %608
  %618 = and i64 %617, 4503599627370495
  %619 = or disjoint i64 %618, 4607182418800017408
  %620 = bitcast i64 %619 to double
  %621 = fcmp ogt double %620, f0x3FF6A09E667F3BCD
  %622 = fmul nnan double %620, 5.000000e-01
  %623 = select i1 %621, double %622, double %620
  %624 = fadd double %623, -1.000000e+00
  %625 = fadd double %623, 1.000000e+00
  %626 = fdiv double %624, %625
  %627 = fmul double %626, %626
  br label %639

628:                                              ; preds = %639
  %629 = lshr i64 %616, 52
  %630 = trunc nuw nsw i64 %629 to i32
  %631 = add nsw i32 %630, -1087
  %632 = select i1 %614, i32 %631, i32 %611
  %633 = zext i1 %621 to i32
  %634 = add nsw i32 %632, %633
  %635 = sitofp i32 %634 to double
  %636 = fmul nnan double %635, f0x3FE62E42FEFA39EF
  %637 = fmul double %645, 2.000000e+00
  %638 = fadd double %636, %637
  br label %649

639:                                              ; preds = %639, %613
  %640 = phi i32 [ 1, %613 ], [ %647, %639 ]
  %641 = phi double [ 0.000000e+00, %613 ], [ %645, %639 ]
  %642 = phi double [ %626, %613 ], [ %646, %639 ]
  %643 = uitofp nneg i32 %640 to double
  %644 = fdiv double %642, %643
  %645 = fadd double %641, %644
  %646 = fmul double %627, %642
  %647 = add nuw nsw i32 %640, 2
  %648 = icmp samesign ult i32 %640, 20
  br i1 %648, label %639, label %628

649:                                              ; preds = %607, %628
  %650 = phi double [ %605, %607 ], [ %638, %628 ]
  %651 = fmul double %605, %650
  %652 = fsub double %598, %651
  br label %653

653:                                              ; preds = %649, %604
  %654 = phi double [ %652, %649 ], [ %598, %604 ]
  %655 = add nuw nsw i64 %597, 1
  %656 = icmp eq i64 %655, %2
  br i1 %656, label %594, label %596

657:                                              ; preds = %594
  %658 = load double, ptr %1, align 8
  %659 = fcmp olt double %658, 0.000000e+00
  %660 = fcmp uno double %571, 0.000000e+00
  %661 = select i1 %659, i1 true, i1 %660
  br i1 %661, label %1023, label %662

662:                                              ; preds = %657
  br label %1023

663:                                              ; preds = %723
  %664 = icmp eq i32 %346, 0
  br i1 %664, label %727, label %1023

665:                                              ; preds = %552, %723
  %666 = phi i64 [ 0, %552 ], [ %725, %723 ]
  %667 = phi double [ 0.000000e+00, %552 ], [ %724, %723 ]
  br i1 %553, label %674, label %668

668:                                              ; preds = %665
  %669 = getelementptr inbounds nuw [8 x i8], ptr %1, i64 %666
  %670 = load double, ptr %669, align 8
  %671 = fdiv double %670, %549
  %672 = fmul double %671, %554
  %673 = fdiv double %672, %571
  br label %674

674:                                              ; preds = %665, %668
  %675 = phi double [ %673, %668 ], [ 0.000000e+00, %665 ]
  %676 = fcmp ogt double %675, 0.000000e+00
  br i1 %676, label %677, label %723

677:                                              ; preds = %674
  %678 = bitcast double %675 to i64
  %679 = lshr i64 %678, 52
  %680 = trunc nuw nsw i64 %679 to i32
  %681 = add nsw i32 %680, -1023
  %682 = icmp eq i32 %681, 1024
  br i1 %682, label %719, label %683

683:                                              ; preds = %677
  %684 = icmp eq i64 %679, 0
  %685 = fmul nnan double %675, f0x43F0000000000000
  %686 = bitcast double %685 to i64
  %687 = select i1 %684, i64 %686, i64 %678
  %688 = and i64 %687, 4503599627370495
  %689 = or disjoint i64 %688, 4607182418800017408
  %690 = bitcast i64 %689 to double
  %691 = fcmp ogt double %690, f0x3FF6A09E667F3BCD
  %692 = fmul nnan double %690, 5.000000e-01
  %693 = select i1 %691, double %692, double %690
  %694 = fadd double %693, -1.000000e+00
  %695 = fadd double %693, 1.000000e+00
  %696 = fdiv double %694, %695
  %697 = fmul double %696, %696
  br label %709

698:                                              ; preds = %709
  %699 = lshr i64 %686, 52
  %700 = trunc nuw nsw i64 %699 to i32
  %701 = add nsw i32 %700, -1087
  %702 = select i1 %684, i32 %701, i32 %681
  %703 = zext i1 %691 to i32
  %704 = add nsw i32 %702, %703
  %705 = sitofp i32 %704 to double
  %706 = fmul nnan double %705, f0x3FE62E42FEFA39EF
  %707 = fmul double %715, 2.000000e+00
  %708 = fadd double %706, %707
  br label %719

709:                                              ; preds = %709, %683
  %710 = phi i32 [ 1, %683 ], [ %717, %709 ]
  %711 = phi double [ 0.000000e+00, %683 ], [ %715, %709 ]
  %712 = phi double [ %696, %683 ], [ %716, %709 ]
  %713 = uitofp nneg i32 %710 to double
  %714 = fdiv double %712, %713
  %715 = fadd double %711, %714
  %716 = fmul double %697, %712
  %717 = add nuw nsw i32 %710, 2
  %718 = icmp samesign ult i32 %710, 20
  br i1 %718, label %709, label %698

719:                                              ; preds = %677, %698
  %720 = phi double [ %675, %677 ], [ %708, %698 ]
  %721 = fmul double %675, %720
  %722 = fadd double %667, %721
  br label %723

723:                                              ; preds = %719, %674
  %724 = phi double [ %722, %719 ], [ %667, %674 ]
  %725 = add nuw nsw i64 %666, 1
  %726 = icmp eq i64 %725, %2
  br i1 %726, label %663, label %665

727:                                              ; preds = %663
  %728 = load double, ptr %1, align 8
  %729 = fcmp olt double %728, 0.000000e+00
  %730 = fcmp uno double %571, 0.000000e+00
  %731 = select i1 %729, i1 true, i1 %730
  br i1 %731, label %1023, label %732

732:                                              ; preds = %727
  %733 = fcmp olt double %724, 0.000000e+00
  %734 = uitofp nneg i64 %2 to double
  %735 = fdiv double %724, %734
  %736 = select i1 %733, double 0.000000e+00, double %735
  br label %1023

737:                                              ; preds = %551
  %738 = uitofp nneg i64 %2 to double
  %739 = fdiv double %571, %738
  %740 = fcmp oeq double %549, 0.000000e+00
  br label %743

741:                                              ; preds = %750
  %742 = icmp eq i32 %346, 0
  br i1 %742, label %759, label %1023

743:                                              ; preds = %737, %750
  %744 = phi i64 [ 0, %737 ], [ %757, %750 ]
  %745 = phi double [ 0.000000e+00, %737 ], [ %756, %750 ]
  br i1 %740, label %750, label %746

746:                                              ; preds = %743
  %747 = getelementptr inbounds nuw [8 x i8], ptr %1, i64 %744
  %748 = load double, ptr %747, align 8
  %749 = fdiv double %748, %549
  br label %750

750:                                              ; preds = %743, %746
  %751 = phi double [ %749, %746 ], [ 0.000000e+00, %743 ]
  %752 = fsub double %751, %739
  %753 = fcmp olt double %752, 0.000000e+00
  %754 = fneg double %752
  %755 = select i1 %753, double %754, double %752
  %756 = fadd double %745, %755
  %757 = add nuw nsw i64 %744, 1
  %758 = icmp eq i64 %757, %2
  br i1 %758, label %741, label %743

759:                                              ; preds = %741
  %760 = load double, ptr %1, align 8
  %761 = fcmp olt double %760, 0.000000e+00
  %762 = fcmp uno double %571, 0.000000e+00
  %763 = select i1 %761, i1 true, i1 %762
  br i1 %763, label %1023, label %764

764:                                              ; preds = %759
  %765 = fcmp oeq double %571, 0.000000e+00
  %766 = fmul double %756, 5.000000e-01
  %767 = fdiv double %766, %571
  %768 = select i1 %765, double 0.000000e+00, double %767
  br label %1023

769:                                              ; preds = %783
  %770 = uitofp nneg i64 %2 to double
  %771 = fdiv double %785, %770
  %772 = icmp eq i32 %346, 0
  br i1 %772, label %788, label %1023

773:                                              ; preds = %559, %783
  %774 = phi i64 [ 0, %559 ], [ %786, %783 ]
  %775 = phi double [ 0.000000e+00, %559 ], [ %785, %783 ]
  br i1 %560, label %783, label %776

776:                                              ; preds = %773
  %777 = getelementptr inbounds nuw [8 x i8], ptr %1, i64 %774
  %778 = load double, ptr %777, align 8
  %779 = fdiv double %778, %549
  %780 = fmul double %779, %561
  %781 = fdiv double %780, %571
  %782 = tail call double @llvm.sqrt.f64(double %781)
  br label %783

783:                                              ; preds = %773, %776
  %784 = phi double [ %782, %776 ], [ 0.000000e+00, %773 ]
  %785 = fadd double %775, %784
  %786 = add nuw nsw i64 %774, 1
  %787 = icmp eq i64 %786, %2
  br i1 %787, label %769, label %773

788:                                              ; preds = %769
  %789 = load double, ptr %1, align 8
  %790 = fcmp olt double %789, 0.000000e+00
  %791 = fcmp uno double %571, 0.000000e+00
  %792 = select i1 %790, i1 true, i1 %791
  br i1 %792, label %1023, label %793

793:                                              ; preds = %788
  %794 = fcmp oeq double %571, 0.000000e+00
  br i1 %794, label %1023, label %795

795:                                              ; preds = %793
  %796 = fmul double %771, %771
  %797 = fsub double 1.000000e+00, %796
  %798 = fcmp olt double %797, 0.000000e+00
  %799 = select i1 %798, double 0.000000e+00, double %797
  br label %1023

800:                                              ; preds = %338
  %801 = udiv i64 %2, 10
  %802 = shl nuw nsw i64 %2, 1
  %803 = udiv i64 %802, 5
  br label %808

804:                                              ; preds = %338
  %805 = udiv i64 %2, 5
  br label %808

806:                                              ; preds = %338
  %807 = udiv i64 %2, 10
  br label %808

808:                                              ; preds = %804, %806, %800
  %809 = phi i64 [ %801, %800 ], [ %805, %804 ], [ %807, %806 ]
  %810 = phi i64 [ %803, %800 ], [ %805, %804 ], [ %807, %806 ]
  %811 = getelementptr [8 x i8], ptr %1, i64 %2
  %812 = getelementptr i8, ptr %811, i64 -8
  %813 = load double, ptr %812, align 8
  %814 = fcmp oeq double %813, 0.000000e+00
  %815 = tail call i64 @llvm.umax.i64(i64 %810, i64 1)
  br label %816

816:                                              ; preds = %823, %808
  %817 = phi i64 [ 0, %808 ], [ %826, %823 ]
  %818 = phi double [ 0.000000e+00, %808 ], [ %825, %823 ]
  br i1 %814, label %823, label %819

819:                                              ; preds = %816
  %820 = getelementptr inbounds nuw [8 x i8], ptr %1, i64 %817
  %821 = load double, ptr %820, align 8
  %822 = fdiv double %821, %813
  br label %823

823:                                              ; preds = %819, %816
  %824 = phi double [ %822, %819 ], [ 0.000000e+00, %816 ]
  %825 = fadd double %818, %824
  %826 = add nuw nsw i64 %817, 1
  %827 = icmp eq i64 %826, %815
  br i1 %827, label %828, label %816

828:                                              ; preds = %823
  %829 = tail call i64 @llvm.smax.i64(i64 %809, i64 1)
  %830 = sub nsw i64 %2, %829
  br label %831

831:                                              ; preds = %838, %828
  %832 = phi i64 [ %830, %828 ], [ %841, %838 ]
  %833 = phi double [ 0.000000e+00, %828 ], [ %840, %838 ]
  br i1 %814, label %838, label %834

834:                                              ; preds = %831
  %835 = getelementptr inbounds [8 x i8], ptr %1, i64 %832
  %836 = load double, ptr %835, align 8
  %837 = fdiv double %836, %813
  br label %838

838:                                              ; preds = %834, %831
  %839 = phi double [ %837, %834 ], [ 0.000000e+00, %831 ]
  %840 = fadd double %833, %839
  %841 = add nsw i64 %832, 1
  %842 = icmp slt i64 %841, %2
  br i1 %842, label %831, label %843

843:                                              ; preds = %838
  %844 = icmp eq i32 %346, 0
  br i1 %844, label %845, label %1023

845:                                              ; preds = %843
  %846 = load double, ptr %1, align 8
  %847 = fcmp olt double %846, 0.000000e+00
  %848 = fcmp uno double %825, 0.000000e+00
  %849 = select i1 %847, i1 true, i1 %848
  %850 = fcmp uno double %840, 0.000000e+00
  %851 = select i1 %849, i1 true, i1 %850
  br i1 %851, label %1023, label %852

852:                                              ; preds = %845
  %853 = fcmp oeq double %825, 0.000000e+00
  br i1 %853, label %854, label %856

854:                                              ; preds = %852
  %855 = fcmp oeq double %840, 0.000000e+00
  br i1 %855, label %1023, label %926

856:                                              ; preds = %852
  %857 = fdiv double %840, %825
  br label %1023

858:                                              ; preds = %338, %338, %338, %338, %338, %338
  br label %865

859:                                              ; preds = %338, %338, %338, %338
  br label %865

860:                                              ; preds = %338, %338, %338, %338, %338
  br label %865

861:                                              ; preds = %338
  br label %865

862:                                              ; preds = %338
  br label %865

863:                                              ; preds = %338
  br label %865

864:                                              ; preds = %338
  br label %865

865:                                              ; preds = %338, %338, %338, %338, %338, %338, %338, %864, %863, %862, %861, %860, %859, %858
  %866 = phi double [ f0x3FBC71C71C71C71C, %864 ], [ f0x3FC2492492492492, %863 ], [ 1.000000e-01, %858 ], [ 2.000000e-01, %859 ], [ 5.000000e-02, %860 ], [ 1.250000e-01, %861 ], [ f0x3FC5555555555555, %862 ], [ 2.500000e-01, %338 ], [ 2.500000e-01, %338 ], [ 2.500000e-01, %338 ], [ 2.500000e-01, %338 ], [ 2.500000e-01, %338 ], [ 2.500000e-01, %338 ], [ 2.500000e-01, %338 ]
  %867 = phi double [ f0x3FEC71C71C71C71C, %864 ], [ f0x3FEB6DB6DB6DB6DB, %863 ], [ 9.000000e-01, %858 ], [ 8.000000e-01, %859 ], [ f0x3FEE666666666666, %860 ], [ 8.750000e-01, %861 ], [ f0x3FEAAAAAAAAAAAAB, %862 ], [ 7.500000e-01, %338 ], [ 7.500000e-01, %338 ], [ 7.500000e-01, %338 ], [ 7.500000e-01, %338 ], [ 7.500000e-01, %338 ], [ 7.500000e-01, %338 ], [ 7.500000e-01, %338 ]
  %868 = add nsw i64 %0, -35
  %869 = icmp ult i64 %868, 2
  %870 = icmp sgt i64 %0, 50
  %871 = or i1 %870, %869
  %872 = add nsw i64 %2, -1
  br i1 %871, label %873, label %929

873:                                              ; preds = %865
  %874 = getelementptr inbounds nuw [8 x i8], ptr %1, i64 %872
  %875 = load double, ptr %874, align 8
  %876 = uitofp nneg i64 %872 to double
  %877 = fmul nnan double %867, %876
  %878 = fptosi double %877 to i64
  %879 = fcmp oeq double %875, 0.000000e+00
  br i1 %879, label %896, label %880

880:                                              ; preds = %873
  %881 = fmul nnan double %866, %876
  %882 = fptosi double %881 to i64
  %883 = getelementptr inbounds [8 x i8], ptr %1, i64 %882
  %884 = load double, ptr %883, align 8
  %885 = sitofp i64 %882 to double
  %886 = fsub nnan double %881, %885
  %887 = add nsw i64 %882, 1
  %888 = icmp slt i64 %887, %2
  %889 = zext i1 %888 to i64
  %890 = getelementptr [8 x i8], ptr %883, i64 %889
  %891 = load double, ptr %890, align 8
  %892 = fsub double %891, %884
  %893 = fmul double %886, %892
  %894 = fadd double %884, %893
  %895 = fdiv double %894, %875
  br label %896

896:                                              ; preds = %880, %873
  %897 = phi double [ %895, %880 ], [ 0.000000e+00, %873 ]
  br i1 %879, label %912, label %898

898:                                              ; preds = %896
  %899 = getelementptr inbounds [8 x i8], ptr %1, i64 %878
  %900 = load double, ptr %899, align 8
  %901 = sitofp i64 %878 to double
  %902 = fsub nnan double %877, %901
  %903 = add nsw i64 %878, 1
  %904 = icmp slt i64 %903, %2
  %905 = zext i1 %904 to i64
  %906 = getelementptr [8 x i8], ptr %899, i64 %905
  %907 = load double, ptr %906, align 8
  %908 = fsub double %907, %900
  %909 = fmul double %902, %908
  %910 = fadd double %900, %909
  %911 = fdiv double %910, %875
  br label %912

912:                                              ; preds = %898, %896
  %913 = phi double [ %911, %898 ], [ 0.000000e+00, %896 ]
  %914 = icmp eq i32 %346, 0
  br i1 %914, label %915, label %1023

915:                                              ; preds = %912
  %916 = load double, ptr %1, align 8
  %917 = fcmp olt double %916, 0.000000e+00
  %918 = fcmp uno double %897, 0.000000e+00
  %919 = select i1 %917, i1 true, i1 %918
  %920 = fcmp uno double %913, 0.000000e+00
  %921 = select i1 %919, i1 true, i1 %920
  br i1 %921, label %1023, label %922

922:                                              ; preds = %915
  %923 = fcmp oeq double %897, 0.000000e+00
  br i1 %923, label %924, label %927

924:                                              ; preds = %922
  %925 = fcmp oeq double %913, 0.000000e+00
  br i1 %925, label %1023, label %926

926:                                              ; preds = %854, %924
  br label %1023

927:                                              ; preds = %922
  %928 = fdiv double %913, %897
  br label %1023

929:                                              ; preds = %865
  %930 = uitofp nneg i64 %872 to double
  %931 = fmul nnan double %866, %930
  %932 = fptosi double %931 to i64
  %933 = sitofp i64 %932 to double
  %934 = fsub double %931, %933
  %935 = fcmp oeq double %934, 0.000000e+00
  br i1 %935, label %936, label %939

936:                                              ; preds = %929
  %937 = getelementptr inbounds [8 x i8], ptr %1, i64 %932
  %938 = load double, ptr %937, align 8
  br label %951

939:                                              ; preds = %929
  %940 = add nsw i64 %932, 1
  %941 = icmp slt i64 %940, %2
  %942 = select i1 %941, i64 %940, i64 %932
  %943 = getelementptr inbounds [8 x i8], ptr %1, i64 %932
  %944 = load double, ptr %943, align 8
  %945 = fsub nnan double 1.000000e+00, %934
  %946 = fmul double %945, %944
  %947 = getelementptr inbounds [8 x i8], ptr %1, i64 %942
  %948 = load double, ptr %947, align 8
  %949 = fmul double %934, %948
  %950 = fadd double %946, %949
  br label %951

951:                                              ; preds = %936, %939
  %952 = phi double [ %938, %936 ], [ %950, %939 ]
  %953 = fmul nnan double %867, %930
  %954 = fptosi double %953 to i64
  %955 = sitofp i64 %954 to double
  %956 = fsub double %953, %955
  %957 = fcmp oeq double %956, 0.000000e+00
  br i1 %957, label %958, label %961

958:                                              ; preds = %951
  %959 = getelementptr inbounds [8 x i8], ptr %1, i64 %954
  %960 = load double, ptr %959, align 8
  br label %973

961:                                              ; preds = %951
  %962 = add nsw i64 %954, 1
  %963 = icmp slt i64 %962, %2
  %964 = select i1 %963, i64 %962, i64 %954
  %965 = getelementptr inbounds [8 x i8], ptr %1, i64 %954
  %966 = load double, ptr %965, align 8
  %967 = fsub nnan double 1.000000e+00, %956
  %968 = fmul double %967, %966
  %969 = getelementptr inbounds [8 x i8], ptr %1, i64 %964
  %970 = load double, ptr %969, align 8
  %971 = fmul double %956, %970
  %972 = fadd double %968, %971
  br label %973

973:                                              ; preds = %958, %961
  %974 = phi double [ %960, %958 ], [ %972, %961 ]
  switch i64 %0, label %1010 [
    i64 12, label %975
    i64 37, label %975
    i64 46, label %975
    i64 47, label %975
    i64 20, label %979
    i64 42, label %979
    i64 43, label %979
    i64 50, label %979
    i64 39, label %985
    i64 41, label %985
    i64 44, label %985
    i64 48, label %985
    i64 38, label %991
    i64 40, label %991
    i64 45, label %991
    i64 49, label %991
    i64 21, label %1001
  ]

975:                                              ; preds = %973, %973, %973, %973
  %976 = icmp eq i32 %346, 0
  %977 = fsub double %974, %952
  %978 = select i1 %976, double %977, double %339
  br label %1023

979:                                              ; preds = %973, %973, %973, %973
  %980 = icmp eq i32 %346, 0
  %981 = fmul double %952, 5.000000e-01
  %982 = fmul double %974, 5.000000e-01
  %983 = fadd double %981, %982
  %984 = select i1 %980, double %983, double %339
  br label %1023

985:                                              ; preds = %973, %973, %973, %973
  %986 = icmp eq i32 %346, 0
  %987 = fmul double %974, 5.000000e-01
  %988 = fmul double %952, 5.000000e-01
  %989 = fsub double %987, %988
  %990 = select i1 %986, double %989, double %339
  br label %1023

991:                                              ; preds = %973, %973, %973, %973
  %992 = icmp eq i32 %346, 0
  %993 = fadd double %952, %974
  %994 = fcmp oeq double %993, 0.000000e+00
  %995 = select i1 %992, i1 %994, i1 false
  br i1 %995, label %996, label %997

996:                                              ; preds = %991
  store i64 0, ptr %4, align 8
  br label %997

997:                                              ; preds = %996, %991
  %998 = fsub double %974, %952
  %999 = fdiv double %998, %993
  %1000 = select i1 %992, double %999, double %339
  br label %1023

1001:                                             ; preds = %973
  %1002 = icmp eq i32 %346, 0
  br i1 %1002, label %1003, label %1023

1003:                                             ; preds = %1001
  %1004 = tail call fastcc double @kat_stat_quantile(ptr %1, i64 %2, double 5.000000e-01)
  %1005 = fmul double %952, 2.500000e-01
  %1006 = fmul double %1004, 5.000000e-01
  %1007 = fadd double %1005, %1006
  %1008 = fmul double %974, 2.500000e-01
  %1009 = fadd double %1008, %1007
  br label %1023

1010:                                             ; preds = %973
  %1011 = tail call fastcc double @kat_stat_quantile(ptr %1, i64 %2, double 5.000000e-01)
  %1012 = icmp eq i32 %346, 0
  %1013 = fcmp oeq double %974, %952
  %1014 = select i1 %1012, i1 %1013, i1 false
  br i1 %1014, label %1015, label %1016

1015:                                             ; preds = %1010
  store i64 0, ptr %4, align 8
  br label %1016

1016:                                             ; preds = %1015, %1010
  br i1 %1012, label %1017, label %1023

1017:                                             ; preds = %1016
  %1018 = fsub double %974, %1011
  %1019 = fsub double %1011, %952
  %1020 = fsub double %1018, %1019
  %1021 = fsub double %974, %952
  %1022 = fdiv double %1020, %1021
  br label %1023

1023:                                             ; preds = %27, %22, %122, %927, %926, %924, %915, %912, %184, %308, %301, %1017, %1016, %1003, %1001, %997, %985, %979, %975, %854, %856, %845, %843, %574, %590, %593, %594, %657, %662, %663, %727, %732, %741, %759, %764, %769, %788, %795, %793, %543, %540, %537, %469, %467, %409, %407, %405, %393, %351, %349, %488, %449, %423, %387, %127, %125, %120, %185, %187, %182, %282, %280, %274, %272, %265, %263, %290, %258, %254, %250, %247
  %1024 = phi double [ 0.000000e+00, %280 ], [ 0.000000e+00, %185 ], [ %339, %915 ], [ %130, %127 ], [ %126, %125 ], [ %121, %120 ], [ %124, %122 ], [ %339, %1016 ], [ %183, %182 ], [ %339, %912 ], [ %191, %187 ], [ %296, %290 ], [ %249, %247 ], [ %253, %250 ], [ %257, %254 ], [ %262, %258 ], [ 0.000000e+00, %272 ], [ 0.000000e+00, %263 ], [ %271, %265 ], [ %279, %274 ], [ %289, %282 ], [ 0.000000e+00, %301 ], [ 0.000000e+00, %308 ], [ %339, %843 ], [ %339, %769 ], [ %390, %387 ], [ %339, %349 ], [ %339, %393 ], [ %426, %423 ], [ %451, %449 ], [ %339, %407 ], [ %490, %488 ], [ %339, %467 ], [ %339, %537 ], [ %352, %351 ], [ %406, %405 ], [ %414, %409 ], [ %476, %469 ], [ %545, %543 ], [ %339, %540 ], [ %339, %741 ], [ %339, %574 ], [ %339, %594 ], [ %339, %663 ], [ %587, %593 ], [ %339, %590 ], [ %654, %662 ], [ %339, %657 ], [ %736, %732 ], [ %339, %727 ], [ %768, %764 ], [ %339, %759 ], [ 0.000000e+00, %793 ], [ %799, %795 ], [ %339, %788 ], [ 0.000000e+00, %854 ], [ %857, %856 ], [ 0.000000e+00, %22 ], [ %339, %845 ], [ +inf, %184 ], [ %339, %1001 ], [ %978, %975 ], [ %984, %979 ], [ %990, %985 ], [ %1000, %997 ], [ %1009, %1003 ], [ %1022, %1017 ], [ 0.000000e+00, %924 ], [ %928, %927 ], [ +inf, %926 ], [ %36, %27 ]
  ret double %1024
}

define internal fastcc double @kat_exp(double %0) {
  %2 = fcmp uno double %0, 0.000000e+00
  br i1 %2, label %45, label %3

3:                                                ; preds = %1
  %4 = fcmp ogt double %0, f0x40862E42FEFA39EF
  br i1 %4, label %45, label %5

5:                                                ; preds = %3
  %6 = fcmp olt double %0, f0xC0874910D52D3051
  br i1 %6, label %45, label %7

7:                                                ; preds = %5
  %8 = fmul nnan double %0, f0x3FF71547652B82FE
  %9 = fcmp oge double %8, 0.000000e+00
  %10 = select i1 %9, double 5.000000e-01, double -5.000000e-01
  %11 = fadd double %8, %10
  %12 = fptosi double %11 to i64
  %13 = sitofp i64 %12 to double
  %14 = fmul nnan double %13, f0x3FE62E42FEE00000
  %15 = fsub nnan double %0, %14
  %16 = fmul nnan double %13, f0x3DEA39EF35793C76
  %17 = fsub double %15, %16
  br label %20

18:                                               ; preds = %20
  %19 = icmp sgt i64 %12, 1023
  br i1 %19, label %30, label %33

20:                                               ; preds = %7, %20
  %21 = phi double [ 1.000000e+00, %7 ], [ %27, %20 ]
  %22 = phi double [ 1.000000e+00, %7 ], [ %26, %20 ]
  %23 = phi i32 [ 1, %7 ], [ %28, %20 ]
  %24 = uitofp nneg i32 %23 to double
  %25 = fdiv double %17, %24
  %26 = fmul double %22, %25
  %27 = fadd double %21, %26
  %28 = add nuw nsw i32 %23, 1
  %29 = icmp eq i32 %28, 14
  br i1 %29, label %18, label %20

30:                                               ; preds = %18
  %31 = fmul double %27, f0x7FE0000000000000
  %32 = fmul double %31, 2.000000e+00
  br label %45

33:                                               ; preds = %18
  %34 = icmp slt i64 %12, -1022
  %35 = shl i64 %12, 52
  br i1 %34, label %36, label %41

36:                                               ; preds = %33
  %37 = add i64 %35, 9209861237972664320
  %38 = bitcast i64 %37 to double
  %39 = fmul double %27, %38
  %40 = fmul double %39, f0x0010000000000000
  br label %45

41:                                               ; preds = %33
  %42 = add i64 %35, 4607182418800017408
  %43 = bitcast i64 %42 to double
  %44 = fmul double %27, %43
  br label %45

45:                                               ; preds = %30, %36, %41, %5, %3, %1
  %46 = phi double [ 0.000000e+00, %5 ], [ %0, %1 ], [ +inf, %3 ], [ %32, %30 ], [ %40, %36 ], [ %44, %41 ]
  ret double %46
}

define internal fastcc void @kat_stat_sort(ptr %0, i64 %1) {
  %3 = icmp sgt i64 %1, 1
  br i1 %3, label %4, label %9

4:                                                ; preds = %2
  %5 = lshr i64 %1, 1
  br label %6

6:                                                ; preds = %4, %10
  %7 = phi i64 [ %11, %10 ], [ %5, %4 ]
  %8 = icmp slt i64 %7, %1
  br i1 %8, label %13, label %10

9:                                                ; preds = %10, %2
  ret void

10:                                               ; preds = %27, %6
  %11 = lshr i64 %7, 1
  %12 = icmp eq i64 %11, 0
  br i1 %12, label %9, label %6

13:                                               ; preds = %6, %27
  %14 = phi i64 [ %30, %27 ], [ %7, %6 ]
  %15 = getelementptr inbounds nuw [8 x i8], ptr %0, i64 %14
  %16 = load double, ptr %15, align 8
  %17 = icmp samesign ult i64 %14, %7
  br i1 %17, label %27, label %18

18:                                               ; preds = %13, %24
  %19 = phi i64 [ %20, %24 ], [ %14, %13 ]
  %20 = sub nsw i64 %19, %7
  %21 = getelementptr inbounds nuw [8 x i8], ptr %0, i64 %20
  %22 = load double, ptr %21, align 8
  %23 = fcmp ogt double %22, %16
  br i1 %23, label %24, label %27

24:                                               ; preds = %18
  %25 = getelementptr inbounds nuw [8 x i8], ptr %0, i64 %19
  store double %22, ptr %25, align 8
  %26 = icmp slt i64 %20, %7
  br i1 %26, label %27, label %18

27:                                               ; preds = %18, %24, %13
  %28 = phi i64 [ %14, %13 ], [ %19, %18 ], [ %20, %24 ]
  %29 = getelementptr inbounds [8 x i8], ptr %0, i64 %28
  store double %16, ptr %29, align 8
  %30 = add nuw nsw i64 %14, 1
  %31 = icmp eq i64 %30, %1
  br i1 %31, label %10, label %13
}

define internal fastcc double @kat_stat_quantile(ptr %0, i64 %1, double %2) {
  %4 = add nsw i64 %1, -1
  %5 = sitofp i64 %4 to double
  %6 = fmul double %2, %5
  %7 = fptosi double %6 to i64
  %8 = sitofp i64 %7 to double
  %9 = fsub double %6, %8
  %10 = fcmp oeq double %9, 0.000000e+00
  br i1 %10, label %11, label %14

11:                                               ; preds = %3
  %12 = getelementptr inbounds [8 x i8], ptr %0, i64 %7
  %13 = load double, ptr %12, align 8
  br label %26

14:                                               ; preds = %3
  %15 = add nsw i64 %7, 1
  %16 = icmp slt i64 %15, %1
  %17 = select i1 %16, i64 %15, i64 %7
  %18 = getelementptr inbounds [8 x i8], ptr %0, i64 %7
  %19 = load double, ptr %18, align 8
  %20 = fsub double 1.000000e+00, %9
  %21 = fmul double %20, %19
  %22 = getelementptr inbounds [8 x i8], ptr %0, i64 %17
  %23 = load double, ptr %22, align 8
  %24 = fmul double %9, %23
  %25 = fadd double %21, %24
  br label %26

26:                                               ; preds = %14, %11
  %27 = phi double [ %13, %11 ], [ %25, %14 ]
  ret double %27
}


declare i64 @llvm.smax.i64(i64, i64)

declare i64 @llvm.umax.i64(i64, i64)
declare ptr @llvm.frameaddress.p0(i32)

; Conservative GC + alloc tracking (slice 19, thread-safe
; stop-the-world collection slice 23), generated from
; llvm_gc.c -- see that file for regeneration and the
; root/thread/strict semantics.
%struct.KatGcThread = type { ptr, i64, i32, i32, ptr, ptr, [1024 x i8], [1 x %struct.__jmp_buf_tag], %union.sem_t, %union.sem_t }
%struct.__jmp_buf_tag = type { [8 x i64], i32, %struct.__sigset_t }
%struct.__sigset_t = type { [16 x i64] }
%union.sem_t = type { i64, [24 x i8] }
%union.pthread_mutex_t = type { %struct.__pthread_mutex_s }
%struct.__pthread_mutex_s = type { i32, i32, i32, i32, i32, i16, i16, %struct.__pthread_internal_list }
%struct.__pthread_internal_list = type { ptr, ptr }
%union.pthread_cond_t = type { %struct.__pthread_cond_s }
%struct.__pthread_cond_s = type { %union.__atomic_wide_counter, %union.__atomic_wide_counter, [2 x i32], [2 x i32], i32, i32, [2 x i32] }
%union.__atomic_wide_counter = type { i64 }
%struct.sigaction = type { %union.anon, %struct.__sigset_t, i32, ptr }
%union.anon = type { ptr }
%union.pthread_attr_t = type { i64, [48 x i8] }
%struct.timespec = type { i64, i64 }

@kat_gc_stack_top = internal unnamed_addr global ptr null, align 8
@kat_gc_strict = internal unnamed_addr global i64 0, align 8
@.kat.gc.str.stress = private unnamed_addr constant [14 x i8] c"KAT_GC_STRESS\00", align 1
@kat_gc_stress = internal unnamed_addr global i1 false, align 8
@.kat.gc.str.threshold = private unnamed_addr constant [17 x i8] c"KAT_GC_THRESHOLD\00", align 1
@kat_gc_thresh_n = internal unnamed_addr global i64 512, align 8
@kat_gc_thresh_fixed = internal unnamed_addr global i1 false, align 8
@kat_gc_tls_key = internal global i32 0, align 4
@kat_gc_tls_ready = internal unnamed_addr global i1 false, align 4
@kat_gc_main_thread = internal global %struct.KatGcThread zeroinitializer, align 8
@kat_gc_threads_list = internal unnamed_addr global ptr null, align 8
@kat_gc_multi = internal unnamed_addr global i32 0, align 4
@kat_gc_reg_mu = internal global %union.pthread_mutex_t zeroinitializer, align 8
@kat_gc_reg_cond = internal global %union.pthread_cond_t zeroinitializer, align 8
@kat_gc_collecting = internal unnamed_addr global i1 false, align 8
@kat_gc_since_n = internal unnamed_addr global i64 0, align 8
@kat_gc_since_bytes = internal unnamed_addr global i64 0, align 8
@kat_gc_thresh_bytes = internal unnamed_addr global i64 262144, align 8
@kat_gc_fl = internal unnamed_addr global [64 x ptr] zeroinitializer, align 16
@kat_gc_fl_bytes = internal unnamed_addr global i64 0, align 8
@kat_gc_live_n = internal unnamed_addr global i64 0, align 8
@kat_gc_live_bytes = internal unnamed_addr global i64 0, align 8
@kat_gc_drops_n = internal unnamed_addr global i64 0, align 8
@kat_gc_collections_n = internal unnamed_addr global i64 0, align 8
@kat_gc_pause_max = internal unnamed_addr global double 0.000000e+00, align 8
@kat_gc_pause_total = internal unnamed_addr global double 0.000000e+00, align 8
@kat_fd_mu = internal global %union.pthread_mutex_t zeroinitializer, align 8
@kat_fd_n = internal unnamed_addr global i64 0, align 8
@kat_fd_tombs = internal unnamed_addr global i64 0, align 8
@kat_fd_cap = internal unnamed_addr global i64 0, align 8
@kat_fd_slots = internal unnamed_addr global ptr null, align 8
@kat_child_mu = internal global %union.pthread_mutex_t zeroinitializer, align 8
@kat_child_n = internal unnamed_addr global i64 0, align 8
@kat_child_tombs = internal unnamed_addr global i64 0, align 8
@kat_child_cap = internal unnamed_addr global i64 0, align 8
@kat_child_slots = internal unnamed_addr global ptr null, align 8
@kat_gc_collect_mu = internal global %union.pthread_mutex_t zeroinitializer, align 8
@kat_gc_mu = internal global %union.pthread_mutex_t zeroinitializer, align 8
@kat_gc_collect_impl.sorted = internal unnamed_addr global ptr null, align 8
@kat_gc_collect_impl.work = internal unnamed_addr global ptr null, align 8
@kat_gc_collect_impl.sizes = internal unnamed_addr global ptr null, align 8
@kat_gc_collect_impl.scratch_cap = internal unnamed_addr global i64 0, align 8
@kat_gc_sort_aux_cap = internal unnamed_addr global i64 0, align 8
@kat_gc_sort_aux = internal unnamed_addr global ptr null, align 8
@kat_gc_epoch = internal unnamed_addr global i64 0, align 8
@kat_gc_cap = internal unnamed_addr global i64 0, align 8
@kat_gc_slots = internal unnamed_addr global ptr null, align 8
@kat_gc_tombs = internal unnamed_addr global i64 0, align 8
@kat_gc_slab_no_recycle = internal unnamed_addr global i1 false, align 8
@kat_gc_sort_live.counts = internal unnamed_addr global [65536 x i32] zeroinitializer, align 16
@kat_gc_slab_bytes = internal unnamed_addr global i64 0, align 8
@kat_gc_slabs_n = internal unnamed_addr global i64 0, align 8
@kat_gc_slabs = internal unnamed_addr global ptr null, align 8
@kat_gc_slab_cur = internal unnamed_addr global i64 -1, align 8
@kat_gc_slabs_cap = internal unnamed_addr global i64 0, align 8
@kat_gc_drops_cap = internal unnamed_addr global i64 0, align 8
@kat_gc_drops = internal unnamed_addr global ptr null, align 8
@kat_gc_drops_tombs = internal unnamed_addr global i64 0, align 8

define void @kat_gc_init(ptr %0, i64 %1) noinline {
  %3 = alloca %struct.__sigset_t, align 8
  %4 = alloca %struct.sigaction, align 8
  store ptr %0, ptr @kat_gc_stack_top, align 8
  store i64 %1, ptr @kat_gc_strict, align 8
  %5 = tail call ptr @getenv(ptr @.kat.gc.str.stress)
  %6 = icmp eq ptr %5, null
  br i1 %6, label %11, label %7

7:                                                ; preds = %2
  %8 = load i8, ptr %5, align 1
  %9 = icmp eq i8 %8, 49
  br i1 %9, label %10, label %11

10:                                               ; preds = %7
  store i1 true, ptr @kat_gc_stress, align 8
  br label %11

11:                                               ; preds = %10, %7, %2
  %12 = tail call ptr @getenv(ptr @.kat.gc.str.threshold)
  %13 = icmp eq ptr %12, null
  br i1 %13, label %37, label %14

14:                                               ; preds = %11
  %15 = load i8, ptr %12, align 1
  %16 = icmp eq i8 %15, 0
  br i1 %16, label %37, label %17

17:                                               ; preds = %14
  %18 = load i8, ptr %12, align 1
  %19 = add i8 %18, -48
  %20 = icmp ult i8 %19, 10
  br i1 %20, label %24, label %21

21:                                               ; preds = %24, %17
  %22 = phi i64 [ 0, %17 ], [ %31, %24 ]
  %23 = icmp sgt i64 %22, 0
  br i1 %23, label %36, label %37

24:                                               ; preds = %17, %24
  %25 = phi i8 [ %33, %24 ], [ %18, %17 ]
  %26 = phi i64 [ %31, %24 ], [ 0, %17 ]
  %27 = phi ptr [ %32, %24 ], [ %12, %17 ]
  %28 = mul nsw i64 %26, 10
  %29 = add nsw i8 %25, -48
  %30 = zext nneg i8 %29 to i64
  %31 = add nsw i64 %28, %30
  %32 = getelementptr inbounds nuw i8, ptr %27, i64 1
  %33 = load i8, ptr %32, align 1
  %34 = add i8 %33, -48
  %35 = icmp ult i8 %34, 10
  br i1 %35, label %24, label %21

36:                                               ; preds = %21
  store i64 %22, ptr @kat_gc_thresh_n, align 8
  store i1 true, ptr @kat_gc_thresh_fixed, align 8
  br label %37

37:                                               ; preds = %21, %36, %14, %11
  %38 = tail call i32 @pthread_key_create(ptr @kat_gc_tls_key, ptr null)
  %39 = icmp eq i32 %38, 0
  br i1 %39, label %40, label %41

40:                                               ; preds = %37
  store i1 true, ptr @kat_gc_tls_ready, align 4
  br label %41

41:                                               ; preds = %40, %37
  tail call void @llvm.memset.p0.i64(ptr align 8 dereferenceable(1328) @kat_gc_main_thread, i8 0, i64 1328, i1 false)
  %42 = tail call i64 @pthread_self()
  store i64 %42, ptr getelementptr inbounds nuw (i8, ptr @kat_gc_main_thread, i64 8), align 8
  store i32 1, ptr getelementptr inbounds nuw (i8, ptr @kat_gc_main_thread, i64 16), align 8
  store ptr %0, ptr getelementptr inbounds nuw (i8, ptr @kat_gc_main_thread, i64 24), align 8
  %43 = tail call i32 @sem_init(ptr getelementptr inbounds nuw (i8, ptr @kat_gc_main_thread, i64 1264), i32 0, i32 0)
  %44 = tail call i32 @sem_init(ptr getelementptr inbounds nuw (i8, ptr @kat_gc_main_thread, i64 1296), i32 0, i32 0)
  %45 = load ptr, ptr @kat_gc_threads_list, align 8
  store ptr %45, ptr @kat_gc_main_thread, align 8
  store ptr @kat_gc_main_thread, ptr @kat_gc_threads_list, align 8
  %46 = load i1, ptr @kat_gc_tls_ready, align 4
  br i1 %46, label %47, label %50

47:                                               ; preds = %41
  %48 = load i32, ptr @kat_gc_tls_key, align 4
  %49 = tail call i32 @pthread_setspecific(i32 %48, ptr @kat_gc_main_thread)
  br label %50

50:                                               ; preds = %47, %41
  %51 = icmp eq i64 %1, 0
  br i1 %51, label %52, label %60

52:                                               ; preds = %50
  call void @llvm.memset.p0.i64(ptr align 8 dereferenceable(152) %4, i8 0, i64 152, i1 false)
  store ptr @kat_gc_stop_handler, ptr %4, align 8
  %53 = getelementptr inbounds nuw i8, ptr %4, i64 136
  store i32 268435460, ptr %53, align 8
  %54 = getelementptr inbounds nuw i8, ptr %4, i64 8
  %55 = call i32 @sigemptyset(ptr %54)
  %56 = call i32 @sigaction(i32 10, ptr %4, ptr null)
  %57 = call i32 @sigemptyset(ptr %3)
  %58 = call i32 @sigaddset(ptr %3, i32 10)
  %59 = call i32 @pthread_sigmask(i32 1, ptr %3, ptr null)
  br label %60

60:                                               ; preds = %52, %50
  %61 = call i32 @pthread_atfork(ptr @kat_gc_atfork_prepare, ptr @kat_gc_atfork_parent, ptr @kat_gc_atfork_child)
  ret void
}




declare i32 @pthread_key_create(ptr noundef, ptr noundef)

declare void @llvm.memset.p0.i64(ptr, i8, i64, i1 immarg)

declare i64 @pthread_self()

declare i32 @sem_init(ptr noundef, i32 noundef, i32 noundef)

declare i32 @pthread_setspecific(i32 noundef, ptr noundef)

define internal void @kat_gc_stop_handler(i32 %0, ptr %1, ptr %2) {
  %4 = load i1, ptr @kat_gc_tls_ready, align 4
  br i1 %4, label %5, label %8

5:                                                ; preds = %3
  %6 = load i32, ptr @kat_gc_tls_key, align 4
  %7 = tail call ptr @pthread_getspecific(i32 %6)
  br label %8

8:                                                ; preds = %3, %5
  %9 = phi ptr [ %7, %5 ], [ null, %3 ]
  %10 = icmp ne ptr %9, null
  %11 = load i1, ptr @kat_gc_collecting, align 8
  %12 = select i1 %10, i1 %11, i1 false
  br i1 %12, label %13, label %37

13:                                               ; preds = %8
  %14 = getelementptr inbounds nuw i8, ptr %9, i64 16
  %15 = load i32, ptr %14, align 8
  %16 = icmp eq i32 %15, 4
  br i1 %16, label %37, label %17

17:                                               ; preds = %13
  %18 = getelementptr inbounds nuw i8, ptr %2, i64 40
  %19 = getelementptr inbounds nuw i8, ptr %2, i64 160
  %20 = load i64, ptr %19, align 8
  %21 = inttoptr i64 %20 to ptr
  %22 = getelementptr inbounds nuw i8, ptr %9, i64 32
  store ptr %21, ptr %22, align 8
  %23 = getelementptr inbounds nuw i8, ptr %9, i64 40
  br label %30

24:                                               ; preds = %30
  %25 = getelementptr inbounds nuw i8, ptr %9, i64 20
  store atomic i32 1, ptr %25 seq_cst, align 4
  %26 = getelementptr inbounds nuw i8, ptr %9, i64 1264
  %27 = tail call i32 @sem_post(ptr %26)
  %28 = getelementptr inbounds nuw i8, ptr %9, i64 1296
  %29 = tail call i32 @sem_wait(ptr %28)
  store atomic i32 0, ptr %25 seq_cst, align 4
  br label %37

30:                                               ; preds = %17, %30
  %31 = phi i64 [ 0, %17 ], [ %35, %30 ]
  %32 = getelementptr inbounds nuw i8, ptr %18, i64 %31
  %33 = load i8, ptr %32, align 1
  %34 = getelementptr inbounds nuw i8, ptr %23, i64 %31
  store i8 %33, ptr %34, align 1
  %35 = add nuw nsw i64 %31, 1
  %36 = icmp eq i64 %35, 184
  br i1 %36, label %24, label %30

37:                                               ; preds = %8, %13, %24
  ret void
}

declare i32 @sigemptyset(ptr noundef)

declare i32 @sigaction(i32 noundef, ptr noundef, ptr noundef)

declare i32 @pthread_atfork(ptr noundef, ptr noundef, ptr noundef)

define internal void @kat_gc_atfork_prepare() {
  %1 = tail call i32 @pthread_mutex_lock(ptr @kat_gc_collect_mu)
  %2 = tail call i32 @pthread_mutex_lock(ptr @kat_gc_mu)
  %3 = tail call i32 @pthread_mutex_lock(ptr @kat_gc_reg_mu)
  ret void
}

define internal void @kat_gc_atfork_parent() {
  %1 = tail call i32 @pthread_mutex_unlock(ptr @kat_gc_reg_mu)
  %2 = tail call i32 @pthread_mutex_unlock(ptr @kat_gc_mu)
  %3 = tail call i32 @pthread_mutex_unlock(ptr @kat_gc_collect_mu)
  ret void
}

define internal void @kat_gc_atfork_child() {
  %1 = load i1, ptr @kat_gc_tls_ready, align 4
  br i1 %1, label %2, label %5

2:                                                ; preds = %0
  %3 = load i32, ptr @kat_gc_tls_key, align 4
  %4 = tail call ptr @pthread_getspecific(i32 %3)
  br label %5

5:                                                ; preds = %0, %2
  %6 = phi ptr [ %4, %2 ], [ null, %0 ]
  %7 = tail call i32 @pthread_mutex_init(ptr @kat_child_mu, ptr null)
  %8 = load ptr, ptr @kat_child_slots, align 8
  tail call void @free(ptr %8)
  store ptr null, ptr @kat_child_slots, align 8
  store i64 0, ptr @kat_child_cap, align 8
  store i64 0, ptr @kat_child_n, align 8
  store i64 0, ptr @kat_child_tombs, align 8
  %9 = tail call i32 @pthread_mutex_init(ptr @kat_gc_collect_mu, ptr null)
  %10 = tail call i32 @pthread_mutex_init(ptr @kat_gc_mu, ptr null)
  %11 = tail call i32 @pthread_mutex_init(ptr @kat_gc_reg_mu, ptr null)
  %12 = tail call i32 @pthread_cond_init(ptr @kat_gc_reg_cond, ptr null)
  store i1 false, ptr @kat_gc_collecting, align 8
  store i32 0, ptr @kat_gc_multi, align 4
  %13 = icmp eq ptr %6, null
  br i1 %13, label %23, label %14

14:                                               ; preds = %5
  store ptr null, ptr %6, align 8
  %15 = getelementptr inbounds nuw i8, ptr %6, i64 16
  store i32 1, ptr %15, align 8
  %16 = getelementptr inbounds nuw i8, ptr %6, i64 20
  store i32 0, ptr %16, align 4
  %17 = getelementptr inbounds nuw i8, ptr %6, i64 1264
  %18 = tail call i32 @sem_init(ptr %17, i32 0, i32 0)
  %19 = getelementptr inbounds nuw i8, ptr %6, i64 1296
  %20 = tail call i32 @sem_init(ptr %19, i32 0, i32 0)
  store ptr %6, ptr @kat_gc_threads_list, align 8
  %21 = getelementptr inbounds nuw i8, ptr %6, i64 24
  %22 = load ptr, ptr %21, align 8
  store ptr %22, ptr @kat_gc_stack_top, align 8
  br label %24

23:                                               ; preds = %5
  store ptr null, ptr @kat_gc_threads_list, align 8
  br label %24

24:                                               ; preds = %23, %14
  ret void
}

define ptr @kat_gc_thread_enter() {
  store atomic i32 1, ptr @kat_gc_multi seq_cst, align 4
  %1 = tail call dereferenceable_or_null(1328) ptr @malloc(i64 1328)
  %2 = icmp eq ptr %1, null
  br i1 %2, label %11, label %3

3:                                                ; preds = %0
  %4 = getelementptr inbounds nuw i8, ptr %1, i64 1264
  tail call void @llvm.memset.p0.i64(ptr align 8 dereferenceable(1328) %1, i8 0, i64 1328, i1 false)
  %5 = tail call i32 @sem_init(ptr %4, i32 0, i32 0)
  %6 = getelementptr inbounds nuw i8, ptr %1, i64 1296
  %7 = tail call i32 @sem_init(ptr %6, i32 0, i32 0)
  %8 = tail call i32 @pthread_mutex_lock(ptr @kat_gc_reg_mu)
  %9 = load ptr, ptr @kat_gc_threads_list, align 8
  store ptr %9, ptr %1, align 8
  store ptr %1, ptr @kat_gc_threads_list, align 8
  %10 = tail call i32 @pthread_mutex_unlock(ptr @kat_gc_reg_mu)
  br label %11

11:                                               ; preds = %0, %3
  %12 = phi ptr [ %1, %3 ], [ null, %0 ]
  ret ptr %12
}




define void @kat_gc_thread_register(ptr %0) noinline {
  %2 = alloca %struct.__sigset_t, align 8
  %3 = alloca %union.pthread_attr_t, align 8
  %4 = alloca ptr, align 8
  %5 = alloca i64, align 8
  %6 = icmp eq ptr %0, null
  br i1 %6, label %41, label %7

7:                                                ; preds = %1
  %8 = tail call i64 @pthread_self()
  %9 = getelementptr inbounds nuw i8, ptr %0, i64 8
  store i64 %8, ptr %9, align 8
  %10 = call i32 @pthread_getattr_np(i64 %8, ptr %3)
  %11 = icmp eq i32 %10, 0
  br i1 %11, label %12, label %24

12:                                               ; preds = %7
  store ptr null, ptr %4, align 8
  store i64 0, ptr %5, align 8
  %13 = call i32 @pthread_attr_getstack(ptr %3, ptr %4, ptr %5)
  %14 = icmp eq i32 %13, 0
  %15 = load ptr, ptr %4, align 8
  %16 = icmp ne ptr %15, null
  %17 = select i1 %14, i1 %16, i1 false
  br i1 %17, label %18, label %22

18:                                               ; preds = %12
  %19 = load i64, ptr %5, align 8
  %20 = getelementptr inbounds nuw i8, ptr %15, i64 %19
  %21 = getelementptr inbounds nuw i8, ptr %0, i64 24
  store ptr %20, ptr %21, align 8
  br label %22

22:                                               ; preds = %18, %12
  %23 = call i32 @pthread_attr_destroy(ptr %3)
  br label %24

24:                                               ; preds = %22, %7
  %25 = load i1, ptr @kat_gc_tls_ready, align 4
  br i1 %25, label %26, label %29

26:                                               ; preds = %24
  %27 = load i32, ptr @kat_gc_tls_key, align 4
  %28 = call i32 @pthread_setspecific(i32 %27, ptr %0)
  br label %29

29:                                               ; preds = %26, %24
  %30 = load i64, ptr @kat_gc_strict, align 8
  %31 = icmp eq i64 %30, 0
  br i1 %31, label %32, label %36

32:                                               ; preds = %29
  %33 = call i32 @sigemptyset(ptr %2)
  %34 = call i32 @sigaddset(ptr %2, i32 10)
  %35 = call i32 @pthread_sigmask(i32 1, ptr %2, ptr null)
  br label %36

36:                                               ; preds = %32, %29
  %37 = call i32 @pthread_mutex_lock(ptr @kat_gc_reg_mu)
  %38 = getelementptr inbounds nuw i8, ptr %0, i64 16
  store i32 1, ptr %38, align 8
  %39 = call i32 @pthread_cond_broadcast(ptr @kat_gc_reg_cond)
  %40 = call i32 @pthread_mutex_unlock(ptr @kat_gc_reg_mu)
  br label %41

41:                                               ; preds = %1, %36
  ret void
}

declare i32 @pthread_getattr_np(i64 noundef, ptr noundef)

declare i32 @pthread_attr_getstack(ptr noundef, ptr noundef, ptr noundef)

declare i32 @pthread_attr_destroy(ptr noundef)


define void @kat_gc_thread_exit() {
  %1 = load i1, ptr @kat_gc_tls_ready, align 4
  br i1 %1, label %2, label %5

2:                                                ; preds = %0
  %3 = load i32, ptr @kat_gc_tls_key, align 4
  %4 = tail call ptr @pthread_getspecific(i32 %3)
  br label %5

5:                                                ; preds = %0, %2
  %6 = phi ptr [ %4, %2 ], [ null, %0 ]
  %7 = icmp eq ptr %6, null
  %8 = icmp eq ptr %6, @kat_gc_main_thread
  %9 = or i1 %7, %8
  br i1 %9, label %48, label %10

10:                                               ; preds = %5
  %11 = tail call i32 @pthread_mutex_lock(ptr @kat_gc_reg_mu)
  %12 = load i1, ptr @kat_gc_collecting, align 8
  br i1 %12, label %13, label %27

13:                                               ; preds = %10
  %14 = getelementptr inbounds nuw i8, ptr %6, i64 16
  store i32 3, ptr %14, align 8
  %15 = load i1, ptr @kat_gc_collecting, align 8
  br i1 %15, label %20, label %16

16:                                               ; preds = %20, %13
  %17 = getelementptr inbounds nuw i8, ptr %6, i64 20
  %18 = load atomic i32, ptr %17 seq_cst, align 4
  %19 = icmp eq i32 %18, 0
  br i1 %19, label %27, label %23

20:                                               ; preds = %13, %20
  %21 = tail call i32 @pthread_cond_wait(ptr @kat_gc_reg_cond, ptr @kat_gc_reg_mu)
  %22 = load i1, ptr @kat_gc_collecting, align 8
  br i1 %22, label %20, label %16

23:                                               ; preds = %16, %23
  %24 = tail call i32 @sched_yield()
  %25 = load atomic i32, ptr %17 seq_cst, align 4
  %26 = icmp eq i32 %25, 0
  br i1 %26, label %27, label %23

27:                                               ; preds = %23, %16, %10
  br label %28

28:                                               ; preds = %27, %28
  %29 = phi ptr [ %30, %28 ], [ @kat_gc_threads_list, %27 ]
  %30 = load ptr, ptr %29, align 8
  %31 = icmp eq ptr %30, null
  %32 = icmp eq ptr %30, %6
  %33 = or i1 %31, %32
  br i1 %33, label %34, label %28

34:                                               ; preds = %28
  br i1 %31, label %37, label %35

35:                                               ; preds = %34
  %36 = load ptr, ptr %6, align 8
  store ptr %36, ptr %29, align 8
  br label %37

37:                                               ; preds = %35, %34
  %38 = tail call i32 @pthread_mutex_unlock(ptr @kat_gc_reg_mu)
  %39 = load i1, ptr @kat_gc_tls_ready, align 4
  br i1 %39, label %40, label %43

40:                                               ; preds = %37
  %41 = load i32, ptr @kat_gc_tls_key, align 4
  %42 = tail call i32 @pthread_setspecific(i32 %41, ptr null)
  br label %43

43:                                               ; preds = %40, %37
  %44 = getelementptr inbounds nuw i8, ptr %6, i64 1264
  %45 = tail call i32 @sem_destroy(ptr %44)
  %46 = getelementptr inbounds nuw i8, ptr %6, i64 1296
  %47 = tail call i32 @sem_destroy(ptr %46)
  tail call void @free(ptr %6)
  br label %48

48:                                               ; preds = %5, %43
  ret void
}


declare i32 @sched_yield()

declare i32 @sem_destroy(ptr noundef)


define i64 @kat_gc_collect() noinline {
  %1 = tail call fastcc i64 @kat_gc_collect_impl(i64 1)
  ret i64 %1
}

define internal fastcc i64 @kat_gc_collect_impl(i64 %0) unnamed_addr noinline {
  %2 = alloca %struct.timespec, align 8
  %3 = alloca %struct.timespec, align 8
  %4 = alloca %struct.timespec, align 8
  %5 = alloca [64 x ptr], align 16
  %6 = alloca i32, align 4
  %7 = alloca i64, align 8
  %8 = alloca [1 x %struct.__jmp_buf_tag], align 16
  %9 = alloca i8, align 1
  %10 = load i64, ptr @kat_gc_strict, align 8
  %11 = icmp eq i64 %10, 0
  br i1 %11, label %12, label %537

12:                                               ; preds = %1
  %13 = load i1, ptr @kat_gc_tls_ready, align 4
  br i1 %13, label %14, label %17

14:                                               ; preds = %12
  %15 = load i32, ptr @kat_gc_tls_key, align 4
  %16 = call ptr @pthread_getspecific(i32 %15)
  br label %17

17:                                               ; preds = %12, %14
  %18 = phi ptr [ %16, %14 ], [ null, %12 ]
  %19 = icmp eq ptr %18, null
  br i1 %19, label %24, label %20

20:                                               ; preds = %17
  %21 = getelementptr inbounds nuw i8, ptr %18, i64 16
  %22 = load i32, ptr %21, align 8
  %23 = icmp eq i32 %22, 4
  br i1 %23, label %537, label %24

24:                                               ; preds = %20, %17
  %25 = call i32 @pthread_mutex_trylock(ptr @kat_gc_collect_mu)
  %26 = icmp eq i32 %25, 0
  br i1 %26, label %34, label %27

27:                                               ; preds = %24
  %28 = icmp eq i64 %0, 0
  br label %29

29:                                               ; preds = %27, %30
  call fastcc void @kat_gc_park_self()
  br i1 %28, label %537, label %30

30:                                               ; preds = %29
  %31 = call i32 @sched_yield()
  %32 = call i32 @pthread_mutex_trylock(ptr @kat_gc_collect_mu)
  %33 = icmp eq i32 %32, 0
  br i1 %33, label %34, label %29

34:                                               ; preds = %30, %24
  %35 = call i32 @clock_gettime(i32 1, ptr %3)
  %36 = load i64, ptr %3, align 8
  %37 = sitofp i64 %36 to double
  %38 = getelementptr inbounds nuw i8, ptr %3, i64 8
  %39 = load i64, ptr %38, align 8
  %40 = sitofp i64 %39 to double
  %41 = fdiv double %40, 1.000000e+06
  %42 = call double @llvm.fmuladd.f64(double %37, double 1.000000e+03, double %41)
  %43 = call i32 @pthread_mutex_lock(ptr @kat_gc_reg_mu)
  store i1 true, ptr @kat_gc_collecting, align 8
  br i1 %19, label %46, label %44

44:                                               ; preds = %34
  %45 = getelementptr inbounds nuw i8, ptr %18, i64 16
  store i32 4, ptr %45, align 8
  br label %46

46:                                               ; preds = %44, %34
  %47 = call i32 @pthread_mutex_unlock(ptr @kat_gc_reg_mu)
  %48 = getelementptr inbounds nuw i8, ptr %4, i64 8
  %49 = call i32 @pthread_mutex_lock(ptr @kat_gc_mu)
  %50 = call i32 @pthread_mutex_lock(ptr @kat_gc_reg_mu)
  %51 = load ptr, ptr @kat_gc_threads_list, align 8
  %52 = icmp eq ptr %51, null
  br i1 %52, label %89, label %55

53:                                               ; preds = %55
  %54 = icmp eq i32 %61, 0
  br i1 %54, label %89, label %67

55:                                               ; preds = %46, %64
  %56 = phi ptr [ %65, %64 ], [ %51, %46 ]
  %57 = phi i32 [ %66, %64 ], [ 0, %46 ]
  %58 = getelementptr inbounds nuw i8, ptr %56, i64 16
  %59 = load i32, ptr %58, align 8
  %60 = icmp eq i32 %59, 0
  %61 = select i1 %60, i32 1, i32 %57
  %62 = load ptr, ptr %56, align 8
  %63 = icmp eq ptr %62, null
  br i1 %63, label %53, label %64

64:                                               ; preds = %55, %83
  %65 = phi ptr [ %62, %55 ], [ %87, %83 ]
  %66 = phi i32 [ %61, %55 ], [ 0, %83 ]
  br label %55

67:                                               ; preds = %53
  %68 = call i32 @pthread_mutex_unlock(ptr @kat_gc_reg_mu)
  %69 = call i32 @pthread_mutex_unlock(ptr @kat_gc_mu)
  %70 = call i32 @pthread_mutex_lock(ptr @kat_gc_reg_mu)
  %71 = load i1, ptr @kat_gc_collecting, align 8
  br i1 %71, label %72, label %83

72:                                               ; preds = %67
  %73 = call i32 @clock_gettime(i32 0, ptr %4)
  %74 = load i64, ptr %48, align 8
  %75 = add nsw i64 %74, 5000000
  store i64 %75, ptr %48, align 8
  %76 = icmp sgt i64 %74, 994999999
  br i1 %76, label %77, label %81

77:                                               ; preds = %72
  %78 = load i64, ptr %4, align 8
  %79 = add nsw i64 %78, 1
  store i64 %79, ptr %4, align 8
  %80 = add nsw i64 %74, -995000000
  store i64 %80, ptr %48, align 8
  br label %81

81:                                               ; preds = %77, %72
  %82 = call i32 @pthread_cond_timedwait(ptr @kat_gc_reg_cond, ptr @kat_gc_reg_mu, ptr %4)
  br label %83

83:                                               ; preds = %81, %67
  %84 = call i32 @pthread_mutex_unlock(ptr @kat_gc_reg_mu)
  %85 = call i32 @pthread_mutex_lock(ptr @kat_gc_mu)
  %86 = call i32 @pthread_mutex_lock(ptr @kat_gc_reg_mu)
  %87 = load ptr, ptr @kat_gc_threads_list, align 8
  %88 = icmp eq ptr %87, null
  br i1 %88, label %89, label %64

89:                                               ; preds = %53, %83, %46
  %90 = load ptr, ptr @kat_gc_threads_list, align 8
  %91 = icmp eq ptr %90, null
  br i1 %91, label %146, label %92

92:                                               ; preds = %89, %140
  %93 = phi ptr [ %144, %140 ], [ %90, %89 ]
  %94 = phi i32 [ %143, %140 ], [ 0, %89 ]
  %95 = phi i32 [ %142, %140 ], [ 64, %89 ]
  %96 = phi ptr [ %141, %140 ], [ null, %89 ]
  %97 = icmp eq ptr %93, %18
  br i1 %97, label %140, label %98

98:                                               ; preds = %92
  %99 = getelementptr inbounds nuw i8, ptr %93, i64 16
  %100 = load i32, ptr %99, align 8
  %101 = icmp eq i32 %100, 2
  br i1 %101, label %140, label %102

102:                                              ; preds = %98
  %103 = getelementptr inbounds nuw i8, ptr %93, i64 8
  %104 = load i64, ptr %103, align 8
  %105 = call i32 @pthread_kill(i64 %104, i32 10)
  %106 = icmp eq i32 %105, 3
  br i1 %106, label %107, label %116

107:                                              ; preds = %102, %107
  %108 = phi ptr [ %109, %107 ], [ @kat_gc_threads_list, %102 ]
  %109 = load ptr, ptr %108, align 8
  %110 = icmp eq ptr %109, null
  %111 = icmp eq ptr %109, %93
  %112 = or i1 %110, %111
  br i1 %112, label %113, label %107

113:                                              ; preds = %107
  br i1 %110, label %140, label %114

114:                                              ; preds = %113
  %115 = load ptr, ptr %93, align 8
  store ptr %115, ptr %108, align 8
  br label %140

116:                                              ; preds = %102
  %117 = icmp eq i32 %94, %95
  br i1 %117, label %118, label %132

118:                                              ; preds = %116
  %119 = shl nsw i32 %95, 1
  %120 = sext i32 %119 to i64
  %121 = shl nsw i64 %120, 3
  %122 = call ptr @malloc(i64 %121)
  %123 = icmp eq ptr %122, null
  br i1 %123, label %129, label %124

124:                                              ; preds = %118
  %125 = icmp eq ptr %96, null
  %126 = select i1 %125, ptr %5, ptr %96
  %127 = sext i32 %94 to i64
  %128 = shl nsw i64 %127, 3
  call void @llvm.memcpy.p0.p0.i64(ptr align 8 %122, ptr align 8 %126, i64 %128, i1 false)
  call void @free(ptr %96)
  br label %129

129:                                              ; preds = %118, %124
  %130 = phi ptr [ %122, %124 ], [ %96, %118 ]
  %131 = phi i32 [ %119, %124 ], [ %95, %118 ]
  br i1 %123, label %146, label %132

132:                                              ; preds = %129, %116
  %133 = phi ptr [ %130, %129 ], [ %96, %116 ]
  %134 = phi i32 [ %131, %129 ], [ %95, %116 ]
  %135 = icmp eq ptr %133, null
  %136 = select i1 %135, ptr %5, ptr %133
  %137 = add nsw i32 %94, 1
  %138 = sext i32 %94 to i64
  %139 = getelementptr inbounds [8 x i8], ptr %136, i64 %138
  store ptr %93, ptr %139, align 8
  br label %140

140:                                              ; preds = %113, %114, %92, %98, %132
  %141 = phi ptr [ %96, %92 ], [ %96, %98 ], [ %133, %132 ], [ %96, %114 ], [ %96, %113 ]
  %142 = phi i32 [ %95, %92 ], [ %95, %98 ], [ %134, %132 ], [ %95, %114 ], [ %95, %113 ]
  %143 = phi i32 [ %94, %92 ], [ %94, %98 ], [ %137, %132 ], [ %94, %114 ], [ %94, %113 ]
  %144 = load ptr, ptr %93, align 8
  %145 = icmp eq ptr %144, null
  br i1 %145, label %146, label %92

146:                                              ; preds = %129, %140, %89
  %147 = phi i32 [ 0, %89 ], [ %94, %129 ], [ %143, %140 ]
  %148 = phi ptr [ null, %89 ], [ %130, %129 ], [ %141, %140 ]
  %149 = icmp eq ptr %148, null
  %150 = select i1 %149, ptr %5, ptr %148
  %151 = icmp sgt i32 %147, 0
  br i1 %151, label %152, label %154

152:                                              ; preds = %146
  %153 = zext nneg i32 %147 to i64
  br label %161

154:                                              ; preds = %161, %146
  %155 = load i64, ptr @kat_gc_live_n, align 8
  %156 = load i64, ptr @kat_gc_collect_impl.scratch_cap, align 8
  %157 = icmp slt i64 %156, %155
  %158 = load i64, ptr @kat_gc_sort_aux_cap, align 8
  %159 = icmp slt i64 %158, %155
  %160 = select i1 %157, i1 true, i1 %159
  br i1 %160, label %169, label %204

161:                                              ; preds = %152, %161
  %162 = phi i64 [ 0, %152 ], [ %167, %161 ]
  %163 = getelementptr inbounds nuw [8 x i8], ptr %150, i64 %162
  %164 = load ptr, ptr %163, align 8
  %165 = getelementptr inbounds nuw i8, ptr %164, i64 1264
  %166 = call i32 @sem_wait(ptr %165)
  %167 = add nuw nsw i64 %162, 1
  %168 = icmp eq i64 %167, %153
  br i1 %168, label %154, label %161

169:                                              ; preds = %154
  %170 = icmp eq i64 %156, 0
  %171 = select i1 %170, i64 1024, i64 %156
  br label %172

172:                                              ; preds = %172, %169
  %173 = phi i64 [ %171, %169 ], [ %175, %172 ]
  %174 = icmp slt i64 %173, %155
  %175 = shl nsw i64 %173, 1
  br i1 %174, label %172, label %176

176:                                              ; preds = %172
  %177 = load ptr, ptr @kat_gc_collect_impl.sorted, align 8
  %178 = shl i64 %173, 3
  %179 = call ptr @realloc(ptr %177, i64 %178)
  %180 = icmp ne ptr %179, null
  br i1 %180, label %181, label %184

181:                                              ; preds = %176
  store ptr %179, ptr @kat_gc_collect_impl.sorted, align 8
  %182 = load ptr, ptr @kat_gc_collect_impl.work, align 8
  %183 = call ptr @realloc(ptr %182, i64 %178)
  br label %184

184:                                              ; preds = %176, %181
  %185 = phi ptr [ %183, %181 ], [ null, %176 ]
  %186 = icmp ne ptr %185, null
  br i1 %186, label %187, label %190

187:                                              ; preds = %184
  store ptr %185, ptr @kat_gc_collect_impl.work, align 8
  %188 = load ptr, ptr @kat_gc_collect_impl.sizes, align 8
  %189 = call ptr @realloc(ptr %188, i64 %178)
  br label %190

190:                                              ; preds = %184, %187
  %191 = phi ptr [ %189, %187 ], [ null, %184 ]
  %192 = icmp ne ptr %191, null
  br i1 %192, label %193, label %196

193:                                              ; preds = %190
  store ptr %191, ptr @kat_gc_collect_impl.sizes, align 8
  %194 = load ptr, ptr @kat_gc_sort_aux, align 8
  %195 = call ptr @realloc(ptr %194, i64 %178)
  br label %196

196:                                              ; preds = %190, %193
  %197 = phi ptr [ %195, %193 ], [ null, %190 ]
  %198 = icmp eq ptr %197, null
  br i1 %198, label %200, label %199

199:                                              ; preds = %196
  store ptr %197, ptr @kat_gc_sort_aux, align 8
  store i64 %173, ptr @kat_gc_sort_aux_cap, align 8
  br label %200

200:                                              ; preds = %199, %196
  %201 = and i1 %180, %186
  %202 = and i1 %201, %192
  br i1 %202, label %203, label %204

203:                                              ; preds = %200
  store i64 %173, ptr @kat_gc_collect_impl.scratch_cap, align 8
  br label %204

204:                                              ; preds = %200, %203, %154
  %205 = load ptr, ptr @kat_gc_collect_impl.sorted, align 8
  %206 = icmp eq ptr %205, null
  %207 = load ptr, ptr @kat_gc_collect_impl.work, align 8
  %208 = icmp eq ptr %207, null
  %209 = select i1 %206, i1 true, i1 %208
  %210 = load ptr, ptr @kat_gc_collect_impl.sizes, align 8
  %211 = icmp eq ptr %210, null
  %212 = select i1 %209, i1 true, i1 %211
  %213 = load i64, ptr @kat_gc_collect_impl.scratch_cap, align 8
  %214 = icmp slt i64 %213, %155
  %215 = select i1 %212, i1 true, i1 %214
  br i1 %215, label %499, label %216

216:                                              ; preds = %204
  %217 = load i64, ptr @kat_gc_epoch, align 8
  %218 = add nsw i64 %217, 1
  store i64 %218, ptr @kat_gc_epoch, align 8
  %219 = load i64, ptr @kat_gc_cap, align 8
  %220 = icmp sgt i64 %219, 0
  br i1 %220, label %221, label %223

221:                                              ; preds = %216
  %222 = load ptr, ptr @kat_gc_slots, align 8
  br label %230

223:                                              ; preds = %249, %216
  %224 = phi i64 [ -1, %216 ], [ %251, %249 ]
  %225 = phi i64 [ 0, %216 ], [ %252, %249 ]
  %226 = icmp eq i64 %155, 0
  %227 = select i1 %226, i64 0, i64 %224
  store i32 0, ptr %6, align 4
  store i64 0, ptr %7, align 8
  call void @llvm.memset.p0.i64(ptr align 16 dereferenceable(200) %8, i8 0, i64 200, i1 false)
  %228 = call i32 @_setjmp(ptr %8)
  %229 = icmp eq i32 %228, 0
  br i1 %229, label %255, label %260

230:                                              ; preds = %221, %249
  %231 = phi i64 [ 0, %221 ], [ %253, %249 ]
  %232 = phi i64 [ 0, %221 ], [ %252, %249 ]
  %233 = phi i64 [ -1, %221 ], [ %251, %249 ]
  %234 = phi i64 [ 0, %221 ], [ %250, %249 ]
  %235 = getelementptr inbounds nuw [8 x i8], ptr %222, i64 %231
  %236 = load ptr, ptr %235, align 8
  %237 = icmp ult ptr %236, inttoptr (i64 2 to ptr)
  br i1 %237, label %249, label %238

238:                                              ; preds = %230
  %239 = ptrtoint ptr %236 to i64
  %240 = load i64, ptr %236, align 8
  %241 = getelementptr inbounds [8 x i8], ptr %210, i64 %234
  store i64 %240, ptr %241, align 8
  %242 = add nsw i64 %234, 1
  %243 = getelementptr inbounds [8 x i8], ptr %205, i64 %234
  store ptr %236, ptr %243, align 8
  %244 = add i64 %239, 16
  %245 = call i64 @llvm.umin.i64(i64 %244, i64 %233)
  %246 = load i64, ptr %236, align 8
  %247 = add i64 %246, %244
  %248 = call i64 @llvm.umax.i64(i64 %247, i64 %232)
  br label %249

249:                                              ; preds = %230, %238
  %250 = phi i64 [ %242, %238 ], [ %234, %230 ]
  %251 = phi i64 [ %245, %238 ], [ %233, %230 ]
  %252 = phi i64 [ %248, %238 ], [ %232, %230 ]
  %253 = add nuw nsw i64 %231, 1
  %254 = icmp eq i64 %253, %219
  br i1 %254, label %223, label %230

255:                                              ; preds = %223
  %256 = getelementptr inbounds nuw i8, ptr %8, i64 200
  %257 = load ptr, ptr @kat_gc_collect_impl.sorted, align 8
  %258 = load ptr, ptr @kat_gc_collect_impl.sizes, align 8
  %259 = load ptr, ptr @kat_gc_collect_impl.work, align 8
  call fastcc void @kat_gc_scan(ptr %8, ptr %256, ptr %257, ptr %258, i64 %155, ptr %259, ptr %7, i64 %227, i64 %225, ptr %6)
  br label %260

260:                                              ; preds = %255, %223
  store volatile i8 0, ptr %9, align 1
  br i1 %19, label %265, label %261

261:                                              ; preds = %260
  %262 = getelementptr inbounds nuw i8, ptr %18, i64 24
  %263 = load ptr, ptr %262, align 8
  %264 = icmp eq ptr %263, null
  br i1 %264, label %265, label %267

265:                                              ; preds = %261, %260
  %266 = load ptr, ptr @kat_gc_stack_top, align 8
  br label %267

267:                                              ; preds = %261, %265
  %268 = phi ptr [ %266, %265 ], [ %263, %261 ]
  %269 = icmp ugt ptr %268, %9
  %270 = ptrtoint ptr %9 to i64
  %271 = ptrtoint ptr %268 to i64
  %272 = sub i64 %271, %270
  %273 = icmp ult i64 %272, 67108865
  %274 = and i1 %269, %273
  br i1 %274, label %275, label %279

275:                                              ; preds = %267
  %276 = load ptr, ptr @kat_gc_collect_impl.sorted, align 8
  %277 = load ptr, ptr @kat_gc_collect_impl.sizes, align 8
  %278 = load ptr, ptr @kat_gc_collect_impl.work, align 8
  call fastcc void @kat_gc_scan(ptr %9, ptr %268, ptr %276, ptr %277, i64 %155, ptr %278, ptr %7, i64 %227, i64 %225, ptr %6)
  br label %279

279:                                              ; preds = %275, %267
  %280 = load ptr, ptr @kat_gc_threads_list, align 8
  %281 = icmp eq ptr %280, null
  br i1 %281, label %282, label %285

282:                                              ; preds = %314, %279
  %283 = load i64, ptr %7, align 8
  %284 = icmp sgt i64 %283, 0
  br i1 %284, label %336, label %317

285:                                              ; preds = %279, %314
  %286 = phi ptr [ %315, %314 ], [ %280, %279 ]
  %287 = icmp eq ptr %286, %18
  br i1 %287, label %314, label %288

288:                                              ; preds = %285
  %289 = load ptr, ptr @kat_gc_collect_impl.sorted, align 8
  %290 = load ptr, ptr @kat_gc_collect_impl.sizes, align 8
  %291 = load ptr, ptr @kat_gc_collect_impl.work, align 8
  %292 = getelementptr inbounds nuw i8, ptr %286, i64 16
  %293 = load i32, ptr %292, align 8
  %294 = icmp eq i32 %293, 2
  %295 = select i1 %294, i64 1064, i64 40
  %296 = select i1 %294, i64 1264, i64 1064
  %297 = getelementptr inbounds nuw i8, ptr %286, i64 %295
  %298 = getelementptr inbounds nuw i8, ptr %286, i64 %296
  call fastcc void @kat_gc_scan(ptr %297, ptr %298, ptr %289, ptr %290, i64 %155, ptr %291, ptr %7, i64 %227, i64 %225, ptr %6)
  %299 = getelementptr inbounds nuw i8, ptr %286, i64 32
  %300 = load ptr, ptr %299, align 8
  %301 = ptrtoint ptr %300 to i64
  %302 = getelementptr inbounds nuw i8, ptr %286, i64 24
  %303 = load ptr, ptr %302, align 8
  %304 = ptrtoint ptr %303 to i64
  %305 = icmp ne ptr %300, null
  %306 = icmp ult ptr %300, %303
  %307 = select i1 %305, i1 %306, i1 false
  %308 = sub i64 %304, %301
  %309 = icmp ult i64 %308, 67108865
  %310 = select i1 %307, i1 %309, i1 false
  br i1 %310, label %311, label %314

311:                                              ; preds = %288
  %312 = add i64 %301, -128
  %313 = inttoptr i64 %312 to ptr
  call fastcc void @kat_gc_scan(ptr %313, ptr %303, ptr %289, ptr %290, i64 %155, ptr %291, ptr %7, i64 %227, i64 %225, ptr %6)
  br label %314

314:                                              ; preds = %311, %288, %285
  %315 = load ptr, ptr %286, align 8
  %316 = icmp eq ptr %315, null
  br i1 %316, label %282, label %285

317:                                              ; preds = %336, %282
  %318 = load i64, ptr @kat_gc_cap, align 8
  %319 = icmp sgt i64 %318, 0
  br i1 %319, label %320, label %349

320:                                              ; preds = %317
  %321 = load i64, ptr @kat_gc_fl_bytes, align 8
  %322 = load i64, ptr @kat_gc_drops_tombs, align 8
  %323 = load i64, ptr @kat_gc_drops_n, align 8
  %324 = load i64, ptr @kat_gc_live_bytes, align 8
  %325 = load i64, ptr @kat_gc_live_n, align 8
  %326 = load i64, ptr @kat_gc_tombs, align 8
  %327 = load ptr, ptr @kat_gc_slots, align 8
  %328 = load i64, ptr @kat_gc_epoch, align 8
  %329 = load i64, ptr @kat_gc_drops_cap, align 8
  %330 = add nsw i64 %329, -1
  %331 = icmp sgt i64 %329, 0
  %332 = load ptr, ptr @kat_gc_drops, align 8
  %333 = load i64, ptr @kat_gc_slabs_n, align 8
  %334 = icmp sgt i64 %333, 0
  %335 = load ptr, ptr @kat_gc_slabs, align 8
  br label %353

336:                                              ; preds = %282, %336
  %337 = phi i64 [ %346, %336 ], [ 0, %282 ]
  %338 = load ptr, ptr @kat_gc_collect_impl.work, align 8
  %339 = getelementptr inbounds nuw [8 x i8], ptr %338, i64 %337
  %340 = load ptr, ptr %339, align 8
  %341 = getelementptr inbounds nuw i8, ptr %340, i64 16
  %342 = load i64, ptr %340, align 8
  %343 = getelementptr inbounds i8, ptr %341, i64 %342
  %344 = load ptr, ptr @kat_gc_collect_impl.sorted, align 8
  %345 = load ptr, ptr @kat_gc_collect_impl.sizes, align 8
  call fastcc void @kat_gc_scan(ptr %341, ptr %343, ptr %344, ptr %345, i64 %155, ptr %338, ptr %7, i64 %227, i64 %225, ptr %6)
  %346 = add nuw nsw i64 %337, 1
  %347 = load i64, ptr %7, align 8
  %348 = icmp slt i64 %346, %347
  br i1 %348, label %336, label %317

349:                                              ; preds = %457, %317
  %350 = phi i64 [ 0, %317 ], [ %464, %457 ]
  %351 = phi i64 [ 0, %317 ], [ %465, %457 ]
  store i64 0, ptr @kat_gc_since_n, align 8
  store i64 0, ptr @kat_gc_since_bytes, align 8
  %352 = icmp eq i64 %350, 0
  br i1 %352, label %469, label %468

353:                                              ; preds = %320, %457
  %354 = phi i64 [ 0, %320 ], [ %466, %457 ]
  %355 = phi i64 [ 0, %320 ], [ %465, %457 ]
  %356 = phi i64 [ 0, %320 ], [ %464, %457 ]
  %357 = phi i64 [ %326, %320 ], [ %463, %457 ]
  %358 = phi i64 [ %325, %320 ], [ %462, %457 ]
  %359 = phi i64 [ %324, %320 ], [ %461, %457 ]
  %360 = phi i64 [ %323, %320 ], [ %460, %457 ]
  %361 = phi i64 [ %322, %320 ], [ %459, %457 ]
  %362 = phi i64 [ %321, %320 ], [ %458, %457 ]
  %363 = getelementptr inbounds nuw [8 x i8], ptr %327, i64 %354
  %364 = load ptr, ptr %363, align 8
  %365 = ptrtoint ptr %364 to i64
  %366 = icmp ult ptr %364, inttoptr (i64 2 to ptr)
  br i1 %366, label %457, label %367

367:                                              ; preds = %353
  %368 = getelementptr inbounds nuw i8, ptr %364, i64 8
  %369 = load i64, ptr %368, align 8
  %370 = icmp eq i64 %369, %328
  br i1 %370, label %457, label %371

371:                                              ; preds = %367
  store ptr inttoptr (i64 1 to ptr), ptr %363, align 8
  %372 = add nsw i64 %357, 1
  store i64 %372, ptr @kat_gc_tombs, align 8
  %373 = add nsw i64 %358, -1
  store i64 %373, ptr @kat_gc_live_n, align 8
  %374 = load i64, ptr %364, align 8
  %375 = sub nsw i64 %359, %374
  store i64 %375, ptr @kat_gc_live_bytes, align 8
  %376 = add nsw i64 %356, 1
  %377 = add nsw i64 %374, %355
  %378 = icmp eq i64 %360, 0
  br i1 %378, label %416, label %379

379:                                              ; preds = %371
  %380 = getelementptr inbounds nuw i8, ptr %364, i64 16
  br i1 %331, label %381, label %416

381:                                              ; preds = %379
  %382 = ptrtoint ptr %380 to i64
  %383 = lshr i64 %382, 4
  %384 = mul i64 %383, -7046029254386353131
  %385 = lshr i64 %384, 32
  %386 = and i64 %330, %385
  br label %387

387:                                              ; preds = %406, %381
  %388 = phi i64 [ %361, %381 ], [ %407, %406 ]
  %389 = phi i64 [ %360, %381 ], [ %408, %406 ]
  %390 = phi i64 [ %386, %381 ], [ %412, %406 ]
  %391 = phi i64 [ 0, %381 ], [ %413, %406 ]
  %392 = phi i64 [ %360, %381 ], [ %410, %406 ]
  %393 = phi i64 [ %361, %381 ], [ %409, %406 ]
  %394 = getelementptr inbounds nuw [16 x i8], ptr %332, i64 %390
  %395 = load ptr, ptr %394, align 8
  %396 = icmp eq ptr %395, null
  br i1 %396, label %406, label %397

397:                                              ; preds = %387
  %398 = icmp eq ptr %395, %380
  br i1 %398, label %399, label %403

399:                                              ; preds = %397
  %400 = getelementptr inbounds nuw i8, ptr %394, i64 8
  store ptr inttoptr (i64 1 to ptr), ptr %394, align 8
  store ptr null, ptr %400, align 8
  %401 = add nsw i64 %392, -1
  store i64 %401, ptr @kat_gc_drops_n, align 8
  %402 = add nsw i64 %393, 1
  store i64 %402, ptr @kat_gc_drops_tombs, align 8
  br label %406

403:                                              ; preds = %397
  %404 = add i64 %390, 1
  %405 = and i64 %404, %330
  br label %406

406:                                              ; preds = %403, %399, %387
  %407 = phi i64 [ %402, %399 ], [ %388, %403 ], [ %388, %387 ]
  %408 = phi i64 [ %401, %399 ], [ %389, %403 ], [ %389, %387 ]
  %409 = phi i64 [ %402, %399 ], [ %393, %403 ], [ %393, %387 ]
  %410 = phi i64 [ %401, %399 ], [ %392, %403 ], [ %392, %387 ]
  %411 = phi i1 [ true, %399 ], [ false, %403 ], [ true, %387 ]
  %412 = phi i64 [ %390, %399 ], [ %405, %403 ], [ %390, %387 ]
  %413 = add nuw nsw i64 %391, 1
  %414 = icmp eq i64 %413, %329
  %415 = select i1 %411, i1 true, i1 %414
  br i1 %415, label %416, label %387

416:                                              ; preds = %406, %379, %371
  %417 = phi i64 [ %361, %371 ], [ %361, %379 ], [ %407, %406 ]
  %418 = phi i64 [ 0, %371 ], [ %360, %379 ], [ %408, %406 ]
  %419 = icmp sgt i64 %374, 1008
  br i1 %419, label %425, label %420

420:                                              ; preds = %416
  %421 = call i64 @llvm.smax.i64(i64 %374, i64 1)
  %422 = add nuw nsw i64 %421, 15
  %423 = lshr i64 %422, 4
  %424 = trunc nuw nsw i64 %423 to i32
  br label %425

425:                                              ; preds = %420, %416
  %426 = phi i32 [ %424, %420 ], [ -1, %416 ]
  %427 = icmp slt i32 %426, 0
  br i1 %427, label %434, label %428

428:                                              ; preds = %425
  %429 = add nuw nsw i32 %426, 1
  %430 = zext nneg i32 %429 to i64
  %431 = shl nuw nsw i64 %430, 4
  %432 = add nsw i64 %362, %431
  %433 = icmp sgt i64 %432, 1048576
  br i1 %433, label %434, label %452

434:                                              ; preds = %428, %425
  br i1 %334, label %438, label %451

435:                                              ; preds = %438
  %436 = add nuw nsw i64 %440, 1
  %437 = icmp eq i64 %436, %333
  br i1 %437, label %447, label %438

438:                                              ; preds = %434, %435
  %439 = phi i64 [ %446, %435 ], [ undef, %434 ]
  %440 = phi i64 [ %436, %435 ], [ 0, %434 ]
  %441 = getelementptr inbounds nuw [24 x i8], ptr %335, i64 %440
  %442 = load ptr, ptr %441, align 8
  %443 = ptrtoint ptr %442 to i64
  %444 = sub i64 %365, %443
  %445 = icmp ugt i64 %444, 65535
  %446 = select i1 %445, i64 %439, i64 %440
  br i1 %445, label %435, label %447

447:                                              ; preds = %438, %435
  %448 = phi i64 [ %446, %438 ], [ -1, %435 ]
  %449 = icmp sgt i64 %448, -1
  br i1 %449, label %450, label %451

450:                                              ; preds = %447
  store i1 false, ptr @kat_gc_slab_no_recycle, align 8
  br label %457

451:                                              ; preds = %447, %434
  call void @free(ptr %364)
  br label %457

452:                                              ; preds = %428
  %453 = zext nneg i32 %426 to i64
  %454 = getelementptr inbounds nuw [8 x i8], ptr @kat_gc_fl, i64 %453
  %455 = load ptr, ptr %454, align 8
  %456 = ptrtoint ptr %455 to i64
  store i64 %456, ptr %364, align 8
  store ptr %364, ptr %454, align 8
  store i64 %432, ptr @kat_gc_fl_bytes, align 8
  br label %457

457:                                              ; preds = %452, %451, %450, %367, %353
  %458 = phi i64 [ %362, %353 ], [ %362, %367 ], [ %362, %450 ], [ %362, %451 ], [ %432, %452 ]
  %459 = phi i64 [ %361, %353 ], [ %361, %367 ], [ %417, %450 ], [ %417, %451 ], [ %417, %452 ]
  %460 = phi i64 [ %360, %353 ], [ %360, %367 ], [ %418, %450 ], [ %418, %451 ], [ %418, %452 ]
  %461 = phi i64 [ %359, %353 ], [ %359, %367 ], [ %375, %450 ], [ %375, %451 ], [ %375, %452 ]
  %462 = phi i64 [ %358, %353 ], [ %358, %367 ], [ %373, %450 ], [ %373, %451 ], [ %373, %452 ]
  %463 = phi i64 [ %357, %353 ], [ %357, %367 ], [ %372, %450 ], [ %372, %451 ], [ %372, %452 ]
  %464 = phi i64 [ %356, %353 ], [ %356, %367 ], [ %376, %450 ], [ %376, %451 ], [ %376, %452 ]
  %465 = phi i64 [ %355, %353 ], [ %355, %367 ], [ %377, %450 ], [ %377, %451 ], [ %377, %452 ]
  %466 = add nuw nsw i64 %354, 1
  %467 = icmp eq i64 %466, %318
  br i1 %467, label %349, label %353

468:                                              ; preds = %349
  store i1 false, ptr @kat_gc_slab_no_recycle, align 8
  br label %469

469:                                              ; preds = %468, %349
  %470 = load i1, ptr @kat_gc_thresh_fixed, align 8
  br i1 %470, label %476, label %471

471:                                              ; preds = %469
  %472 = load i64, ptr @kat_gc_live_n, align 8
  %473 = shl nsw i64 %472, 1
  %474 = call i64 @llvm.smax.i64(i64 %473, i64 512)
  %475 = call i64 @llvm.umin.i64(i64 %474, i64 1048576)
  store i64 %475, ptr @kat_gc_thresh_n, align 8
  br label %476

476:                                              ; preds = %471, %469
  %477 = load i64, ptr @kat_gc_live_bytes, align 8
  %478 = shl nsw i64 %477, 1
  %479 = call i64 @llvm.smax.i64(i64 %478, i64 262144)
  %480 = call i64 @llvm.umin.i64(i64 %479, i64 67108864)
  store i64 %480, ptr @kat_gc_thresh_bytes, align 8
  %481 = icmp sgt i64 %351, 4194303
  %482 = shl nsw i64 %477, 2
  %483 = icmp slt i64 %482, %351
  %484 = select i1 %481, i1 %483, i1 false
  br i1 %484, label %485, label %498

485:                                              ; preds = %476
  %486 = load i64, ptr @kat_gc_collect_impl.scratch_cap, align 8
  %487 = icmp sgt i64 %486, 16383
  br i1 %487, label %488, label %497

488:                                              ; preds = %485
  %489 = load i64, ptr @kat_gc_live_n, align 8
  %490 = shl nsw i64 %489, 3
  %491 = icmp slt i64 %490, %486
  br i1 %491, label %492, label %497

492:                                              ; preds = %488
  %493 = load ptr, ptr @kat_gc_collect_impl.sorted, align 8
  call void @free(ptr %493)
  %494 = load ptr, ptr @kat_gc_collect_impl.work, align 8
  call void @free(ptr %494)
  %495 = load ptr, ptr @kat_gc_collect_impl.sizes, align 8
  call void @free(ptr %495)
  %496 = load ptr, ptr @kat_gc_sort_aux, align 8
  call void @free(ptr %496)
  store ptr null, ptr @kat_gc_collect_impl.sorted, align 8
  store ptr null, ptr @kat_gc_collect_impl.work, align 8
  store ptr null, ptr @kat_gc_collect_impl.sizes, align 8
  store ptr null, ptr @kat_gc_sort_aux, align 8
  store i64 0, ptr @kat_gc_collect_impl.scratch_cap, align 8
  store i64 0, ptr @kat_gc_sort_aux_cap, align 8
  br label %497

497:                                              ; preds = %492, %488, %485
  call fastcc void @kat_gc_trim_heap()
  br label %498

498:                                              ; preds = %497, %476
  br label %499

499:                                              ; preds = %498, %204
  %500 = phi i64 [ %350, %498 ], [ 0, %204 ]
  %501 = icmp sgt i32 %147, 0
  br i1 %501, label %502, label %504

502:                                              ; preds = %499
  %503 = zext nneg i32 %147 to i64
  br label %505

504:                                              ; preds = %505, %499
  call void @free(ptr %148)
  store i1 false, ptr @kat_gc_collecting, align 8
  br i1 %19, label %515, label %513

505:                                              ; preds = %502, %505
  %506 = phi i64 [ 0, %502 ], [ %511, %505 ]
  %507 = getelementptr inbounds nuw [8 x i8], ptr %150, i64 %506
  %508 = load ptr, ptr %507, align 8
  %509 = getelementptr inbounds nuw i8, ptr %508, i64 1296
  %510 = call i32 @sem_post(ptr %509)
  %511 = add nuw nsw i64 %506, 1
  %512 = icmp eq i64 %511, %503
  br i1 %512, label %504, label %505

513:                                              ; preds = %504
  %514 = getelementptr inbounds nuw i8, ptr %18, i64 16
  store i32 1, ptr %514, align 8
  br label %515

515:                                              ; preds = %513, %504
  %516 = call i32 @pthread_cond_broadcast(ptr @kat_gc_reg_cond)
  %517 = call i32 @pthread_mutex_unlock(ptr @kat_gc_reg_mu)
  %518 = call i32 @pthread_mutex_unlock(ptr @kat_gc_mu)
  %519 = call i32 @pthread_mutex_unlock(ptr @kat_gc_collect_mu)
  %520 = call i32 @clock_gettime(i32 1, ptr %2)
  %521 = load i64, ptr %2, align 8
  %522 = sitofp i64 %521 to double
  %523 = getelementptr inbounds nuw i8, ptr %2, i64 8
  %524 = load i64, ptr %523, align 8
  %525 = sitofp i64 %524 to double
  %526 = fdiv double %525, 1.000000e+06
  %527 = call double @llvm.fmuladd.f64(double %522, double 1.000000e+03, double %526)
  %528 = fsub double %527, %42
  %529 = load i64, ptr @kat_gc_collections_n, align 8
  %530 = add nsw i64 %529, 1
  store i64 %530, ptr @kat_gc_collections_n, align 8
  %531 = load double, ptr @kat_gc_pause_total, align 8
  %532 = fadd double %531, %528
  store double %532, ptr @kat_gc_pause_total, align 8
  %533 = load double, ptr @kat_gc_pause_max, align 8
  %534 = fcmp ogt double %528, %533
  br i1 %534, label %535, label %536

535:                                              ; preds = %515
  store double %528, ptr @kat_gc_pause_max, align 8
  br label %536

536:                                              ; preds = %535, %515
  br label %537

537:                                              ; preds = %29, %536, %20, %1
  %538 = phi i64 [ 0, %1 ], [ 0, %20 ], [ %500, %536 ], [ 0, %29 ]
  ret i64 %538
}

define ptr @kat_gc_malloc(i64 %0) {
  %2 = icmp slt i64 %0, 0
  br i1 %2, label %230, label %3

3:                                                ; preds = %1
  %4 = load i64, ptr @kat_gc_strict, align 8
  %5 = icmp eq i64 %4, 0
  br i1 %5, label %6, label %18

6:                                                ; preds = %3
  %7 = load i1, ptr @kat_gc_stress, align 8
  br i1 %7, label %16, label %8

8:                                                ; preds = %6
  %9 = load i64, ptr @kat_gc_since_n, align 8
  %10 = load i64, ptr @kat_gc_thresh_n, align 8
  %11 = icmp slt i64 %9, %10
  br i1 %11, label %12, label %16

12:                                               ; preds = %8
  %13 = load i64, ptr @kat_gc_since_bytes, align 8
  %14 = load i64, ptr @kat_gc_thresh_bytes, align 8
  %15 = icmp slt i64 %13, %14
  br i1 %15, label %18, label %16

16:                                               ; preds = %12, %8, %6
  %17 = tail call fastcc i64 @kat_gc_collect_impl(i64 0)
  br label %18

18:                                               ; preds = %16, %12, %3
  %19 = icmp sgt i64 %0, 1008
  br i1 %19, label %25, label %20

20:                                               ; preds = %18
  %21 = tail call i64 @llvm.smax.i64(i64 %0, i64 1)
  %22 = add nuw nsw i64 %21, 15
  %23 = lshr i64 %22, 4
  %24 = trunc nuw nsw i64 %23 to i32
  br label %25

25:                                               ; preds = %18, %20
  %26 = phi i32 [ %24, %20 ], [ -1, %18 ]
  %27 = icmp sgt i32 %26, -1
  br i1 %27, label %28, label %134

28:                                               ; preds = %25
  %29 = load atomic i32, ptr @kat_gc_multi monotonic, align 4
  %30 = icmp eq i32 %29, 0
  br i1 %30, label %33, label %31

31:                                               ; preds = %28
  %32 = tail call i32 @pthread_mutex_lock(ptr @kat_gc_mu)
  br label %33

33:                                               ; preds = %28, %31
  %34 = zext nneg i32 %26 to i64
  %35 = getelementptr inbounds nuw [8 x i8], ptr @kat_gc_fl, i64 %34
  %36 = load ptr, ptr %35, align 8
  %37 = icmp eq ptr %36, null
  br i1 %37, label %46, label %38

38:                                               ; preds = %33
  %39 = load i64, ptr %36, align 8
  %40 = inttoptr i64 %39 to ptr
  store ptr %40, ptr %35, align 8
  %41 = add nuw nsw i32 %26, 1
  %42 = zext nneg i32 %41 to i64
  %43 = shl nuw nsw i64 %42, 4
  %44 = load i64, ptr @kat_gc_fl_bytes, align 8
  %45 = sub nsw i64 %44, %43
  store i64 %45, ptr @kat_gc_fl_bytes, align 8
  br label %134

46:                                               ; preds = %33
  %47 = add nuw nsw i32 %26, 1
  %48 = zext nneg i32 %47 to i64
  %49 = shl nuw nsw i64 %48, 4
  %50 = load i64, ptr @kat_gc_slab_cur, align 8
  %51 = icmp sgt i64 %50, -1
  %52 = load i64, ptr @kat_gc_slabs_n, align 8
  %53 = icmp slt i64 %50, %52
  %54 = select i1 %51, i1 %53, i1 false
  br i1 %54, label %55, label %62

55:                                               ; preds = %46
  %56 = load ptr, ptr @kat_gc_slabs, align 8
  %57 = getelementptr inbounds nuw [24 x i8], ptr %56, i64 %50
  %58 = getelementptr inbounds nuw i8, ptr %57, i64 8
  %59 = load i64, ptr %58, align 8
  %60 = add nsw i64 %59, %49
  %61 = icmp sgt i64 %60, 65536
  br i1 %61, label %62, label %117

62:                                               ; preds = %55, %46
  %63 = load i1, ptr @kat_gc_slab_no_recycle, align 8
  %64 = icmp sgt i64 %52, 0
  %65 = load ptr, ptr @kat_gc_slabs, align 8
  %66 = load i64, ptr @kat_gc_slab_bytes, align 8
  %67 = icmp slt i64 %66, 8323073
  br label %68

68:                                               ; preds = %88, %62
  %69 = phi i64 [ -1, %62 ], [ %84, %88 ]
  %70 = phi i32 [ 0, %62 ], [ %89, %88 ]
  %71 = phi i1 [ %63, %62 ], [ true, %88 ]
  br i1 %64, label %72, label %83

72:                                               ; preds = %68, %80
  %73 = phi i64 [ %81, %80 ], [ 0, %68 ]
  %74 = getelementptr inbounds nuw [24 x i8], ptr %65, i64 %73
  %75 = getelementptr inbounds nuw i8, ptr %74, i64 16
  %76 = load i64, ptr %75, align 8
  %77 = icmp eq i64 %76, 0
  br i1 %77, label %80, label %78

78:                                               ; preds = %72
  %79 = getelementptr inbounds nuw i8, ptr %74, i64 8
  tail call void @llvm.memset.p0.i64(ptr align 8 dereferenceable(16) %79, i8 0, i64 16, i1 false)
  br label %83

80:                                               ; preds = %72
  %81 = add nuw nsw i64 %73, 1
  %82 = icmp eq i64 %81, %52
  br i1 %82, label %83, label %72

83:                                               ; preds = %80, %78, %68
  %84 = phi i64 [ %73, %78 ], [ %69, %68 ], [ %69, %80 ]
  %85 = icmp sgt i64 %84, -1
  %86 = select i1 %85, i1 true, i1 %67
  %87 = select i1 %86, i1 true, i1 %71
  br i1 %87, label %91, label %88

88:                                               ; preds = %83
  tail call fastcc void @kat_gc_slab_audit()
  store i1 true, ptr @kat_gc_slab_no_recycle, align 8
  %89 = add nuw nsw i32 %70, 1
  %90 = icmp eq i32 %70, 0
  br i1 %90, label %68, label %91

91:                                               ; preds = %88, %83
  %92 = icmp slt i64 %84, 0
  br i1 %92, label %93, label %115

93:                                               ; preds = %91
  %94 = icmp sgt i64 %66, 8323072
  br i1 %94, label %126, label %95

95:                                               ; preds = %93
  %96 = load i64, ptr @kat_gc_slabs_cap, align 8
  %97 = icmp eq i64 %52, %96
  br i1 %97, label %98, label %106

98:                                               ; preds = %95
  %99 = icmp eq i64 %96, 0
  %100 = shl nsw i64 %96, 1
  %101 = select i1 %99, i64 16, i64 %100
  %102 = mul i64 %101, 24
  %103 = tail call ptr @realloc(ptr %65, i64 %102)
  %104 = icmp eq ptr %103, null
  br i1 %104, label %126, label %105

105:                                              ; preds = %98
  store ptr %103, ptr @kat_gc_slabs, align 8
  store i64 %101, ptr @kat_gc_slabs_cap, align 8
  br label %106

106:                                              ; preds = %105, %95
  %107 = tail call dereferenceable_or_null(65536) ptr @malloc(i64 65536)
  %108 = icmp eq ptr %107, null
  br i1 %108, label %126, label %109

109:                                              ; preds = %106
  %110 = add nsw i64 %52, 1
  store i64 %110, ptr @kat_gc_slabs_n, align 8
  %111 = load ptr, ptr @kat_gc_slabs, align 8
  %112 = getelementptr inbounds [24 x i8], ptr %111, i64 %52
  store ptr %107, ptr %112, align 8
  %113 = getelementptr inbounds nuw i8, ptr %112, i64 8
  %114 = add nsw i64 %66, 65536
  tail call void @llvm.memset.p0.i64(ptr align 8 dereferenceable(16) %113, i8 0, i64 16, i1 false)
  store i64 %114, ptr @kat_gc_slab_bytes, align 8
  br label %115

115:                                              ; preds = %109, %91
  %116 = phi i64 [ %52, %109 ], [ %84, %91 ]
  store i64 %116, ptr @kat_gc_slab_cur, align 8
  br label %117

117:                                              ; preds = %115, %55
  %118 = phi i64 [ %116, %115 ], [ %50, %55 ]
  %119 = load ptr, ptr @kat_gc_slabs, align 8
  %120 = getelementptr inbounds [24 x i8], ptr %119, i64 %118
  %121 = load ptr, ptr %120, align 8
  %122 = getelementptr inbounds nuw i8, ptr %120, i64 8
  %123 = load i64, ptr %122, align 8
  %124 = getelementptr inbounds i8, ptr %121, i64 %123
  %125 = add nsw i64 %123, %49
  store i64 %125, ptr %122, align 8
  br label %126

126:                                              ; preds = %93, %98, %106, %117
  %127 = phi ptr [ null, %106 ], [ %124, %117 ], [ null, %98 ], [ null, %93 ]
  %128 = icmp eq ptr %127, null
  br i1 %128, label %129, label %134

129:                                              ; preds = %126
  %130 = load atomic i32, ptr @kat_gc_multi monotonic, align 4
  %131 = icmp eq i32 %130, 0
  br i1 %131, label %134, label %132

132:                                              ; preds = %129
  %133 = tail call i32 @pthread_mutex_unlock(ptr @kat_gc_mu)
  br label %134

134:                                              ; preds = %132, %129, %38, %126, %25
  %135 = phi ptr [ %36, %38 ], [ %127, %126 ], [ null, %25 ], [ null, %129 ], [ null, %132 ]
  %136 = phi i1 [ false, %38 ], [ false, %126 ], [ true, %25 ], [ true, %129 ], [ true, %132 ]
  %137 = icmp eq ptr %135, null
  br i1 %137, label %138, label %150

138:                                              ; preds = %134
  br i1 %27, label %139, label %143

139:                                              ; preds = %138
  %140 = add nuw nsw i32 %26, 1
  %141 = zext nneg i32 %140 to i64
  %142 = shl nuw nsw i64 %141, 4
  br label %146

143:                                              ; preds = %138
  %144 = tail call i64 @llvm.umax.i64(i64 %0, i64 1)
  %145 = add nuw i64 %144, 16
  br label %146

146:                                              ; preds = %143, %139
  %147 = phi i64 [ %142, %139 ], [ %145, %143 ]
  %148 = tail call ptr @malloc(i64 %147)
  %149 = icmp eq ptr %148, null
  br i1 %149, label %230, label %150

150:                                              ; preds = %146, %134
  %151 = phi ptr [ %135, %134 ], [ %148, %146 ]
  store i64 %0, ptr %151, align 8
  %152 = load i64, ptr @kat_gc_strict, align 8
  %153 = icmp ne i64 %152, 0
  %154 = zext i1 %153 to i64
  %155 = getelementptr inbounds nuw i8, ptr %151, i64 8
  store i64 %154, ptr %155, align 8
  br i1 %136, label %156, label %161

156:                                              ; preds = %150
  %157 = load atomic i32, ptr @kat_gc_multi monotonic, align 4
  %158 = icmp eq i32 %157, 0
  br i1 %158, label %161, label %159

159:                                              ; preds = %156
  %160 = tail call i32 @pthread_mutex_lock(ptr @kat_gc_mu)
  br label %161

161:                                              ; preds = %159, %156, %150
  %162 = tail call fastcc i32 @kat_gc_insert(ptr %151)
  %163 = icmp eq i32 %162, 0
  br i1 %163, label %164, label %215

164:                                              ; preds = %161
  %165 = load i64, ptr %151, align 8
  %166 = icmp sgt i64 %165, 1008
  br i1 %166, label %172, label %167

167:                                              ; preds = %164
  %168 = tail call i64 @llvm.smax.i64(i64 %165, i64 1)
  %169 = add nuw nsw i64 %168, 15
  %170 = lshr i64 %169, 4
  %171 = trunc nuw nsw i64 %170 to i32
  br label %172

172:                                              ; preds = %167, %164
  %173 = phi i32 [ %171, %167 ], [ -1, %164 ]
  %174 = icmp slt i32 %173, 0
  br i1 %174, label %182, label %175

175:                                              ; preds = %172
  %176 = load i64, ptr @kat_gc_fl_bytes, align 8
  %177 = add nuw nsw i32 %173, 1
  %178 = zext nneg i32 %177 to i64
  %179 = shl nuw nsw i64 %178, 4
  %180 = add nsw i64 %176, %179
  %181 = icmp sgt i64 %180, 1048576
  br i1 %181, label %182, label %205

182:                                              ; preds = %175, %172
  %183 = ptrtoint ptr %151 to i64
  %184 = load i64, ptr @kat_gc_slabs_n, align 8
  %185 = icmp sgt i64 %184, 0
  br i1 %185, label %186, label %204

186:                                              ; preds = %182
  %187 = load ptr, ptr @kat_gc_slabs, align 8
  br label %191

188:                                              ; preds = %191
  %189 = add nuw nsw i64 %193, 1
  %190 = icmp eq i64 %189, %184
  br i1 %190, label %200, label %191

191:                                              ; preds = %188, %186
  %192 = phi i64 [ undef, %186 ], [ %199, %188 ]
  %193 = phi i64 [ 0, %186 ], [ %189, %188 ]
  %194 = getelementptr inbounds nuw [24 x i8], ptr %187, i64 %193
  %195 = load ptr, ptr %194, align 8
  %196 = ptrtoint ptr %195 to i64
  %197 = sub i64 %183, %196
  %198 = icmp ugt i64 %197, 65535
  %199 = select i1 %198, i64 %192, i64 %193
  br i1 %198, label %188, label %200

200:                                              ; preds = %191, %188
  %201 = phi i64 [ %199, %191 ], [ -1, %188 ]
  %202 = icmp sgt i64 %201, -1
  br i1 %202, label %203, label %204

203:                                              ; preds = %200
  store i1 false, ptr @kat_gc_slab_no_recycle, align 8
  br label %210

204:                                              ; preds = %200, %182
  tail call void @free(ptr %151)
  br label %210

205:                                              ; preds = %175
  %206 = zext nneg i32 %173 to i64
  %207 = getelementptr inbounds nuw [8 x i8], ptr @kat_gc_fl, i64 %206
  %208 = load ptr, ptr %207, align 8
  %209 = ptrtoint ptr %208 to i64
  store i64 %209, ptr %151, align 8
  store ptr %151, ptr %207, align 8
  store i64 %180, ptr @kat_gc_fl_bytes, align 8
  br label %210

210:                                              ; preds = %203, %204, %205
  %211 = load atomic i32, ptr @kat_gc_multi monotonic, align 4
  %212 = icmp eq i32 %211, 0
  br i1 %212, label %230, label %213

213:                                              ; preds = %210
  %214 = tail call i32 @pthread_mutex_unlock(ptr @kat_gc_mu)
  br label %230

215:                                              ; preds = %161
  %216 = load i64, ptr @kat_gc_live_n, align 8
  %217 = add nsw i64 %216, 1
  store i64 %217, ptr @kat_gc_live_n, align 8
  %218 = load i64, ptr @kat_gc_live_bytes, align 8
  %219 = add nsw i64 %218, %0
  store i64 %219, ptr @kat_gc_live_bytes, align 8
  %220 = load i64, ptr @kat_gc_since_n, align 8
  %221 = add nsw i64 %220, 1
  store i64 %221, ptr @kat_gc_since_n, align 8
  %222 = load i64, ptr @kat_gc_since_bytes, align 8
  %223 = add nsw i64 %222, %0
  store i64 %223, ptr @kat_gc_since_bytes, align 8
  %224 = load atomic i32, ptr @kat_gc_multi monotonic, align 4
  %225 = icmp eq i32 %224, 0
  br i1 %225, label %228, label %226

226:                                              ; preds = %215
  %227 = tail call i32 @pthread_mutex_unlock(ptr @kat_gc_mu)
  br label %228

228:                                              ; preds = %215, %226
  %229 = getelementptr inbounds nuw i8, ptr %151, i64 16
  br label %230

230:                                              ; preds = %213, %210, %228, %146, %1
  %231 = phi ptr [ null, %1 ], [ %229, %228 ], [ null, %146 ], [ null, %210 ], [ null, %213 ]
  ret ptr %231
}

define internal fastcc i32 @kat_gc_insert(ptr %0) unnamed_addr {
  %2 = load i64, ptr @kat_gc_live_n, align 8
  %3 = load i64, ptr @kat_gc_tombs, align 8
  %4 = add nsw i64 %3, %2
  %5 = mul i64 %4, 10
  %6 = add i64 %5, 10
  %7 = load i64, ptr @kat_gc_cap, align 8
  %8 = mul nsw i64 %7, 7
  %9 = icmp sgt i64 %6, %8
  br i1 %9, label %10, label %52

10:                                               ; preds = %1
  %11 = icmp eq i64 %7, 0
  %12 = shl nsw i64 %7, 1
  %13 = select i1 %11, i64 1024, i64 %12
  br i1 %11, label %19, label %14

14:                                               ; preds = %10
  %15 = mul nsw i64 %2, 10
  %16 = mul nsw i64 %7, 3
  %17 = icmp sgt i64 %15, %16
  %18 = select i1 %17, i64 %13, i64 %7
  br label %19

19:                                               ; preds = %14, %10
  %20 = phi i64 [ %13, %10 ], [ %18, %14 ]
  %21 = tail call ptr @calloc(i64 %20, i64 8)
  %22 = icmp eq ptr %21, null
  br i1 %22, label %52, label %23

23:                                               ; preds = %19
  %24 = icmp sgt i64 %7, 0
  br i1 %24, label %25, label %28

25:                                               ; preds = %23
  %26 = load ptr, ptr @kat_gc_slots, align 8
  %27 = add nsw i64 %20, -1
  br label %30

28:                                               ; preds = %49, %23
  %29 = load ptr, ptr @kat_gc_slots, align 8
  tail call void @free(ptr %29)
  store ptr %21, ptr @kat_gc_slots, align 8
  store i64 %20, ptr @kat_gc_cap, align 8
  store i64 0, ptr @kat_gc_tombs, align 8
  br label %52

30:                                               ; preds = %49, %25
  %31 = phi i64 [ 0, %25 ], [ %50, %49 ]
  %32 = getelementptr inbounds nuw [8 x i8], ptr %26, i64 %31
  %33 = load ptr, ptr %32, align 8
  %34 = icmp ult ptr %33, inttoptr (i64 2 to ptr)
  br i1 %34, label %49, label %35

35:                                               ; preds = %30
  %36 = ptrtoint ptr %33 to i64
  %37 = lshr i64 %36, 4
  %38 = mul i64 %37, -7046029254386353131
  %39 = lshr i64 %38, 32
  br label %40

40:                                               ; preds = %40, %35
  %41 = phi i64 [ %39, %35 ], [ %46, %40 ]
  %42 = and i64 %41, %27
  %43 = getelementptr inbounds nuw [8 x i8], ptr %21, i64 %42
  %44 = load ptr, ptr %43, align 8
  %45 = icmp eq ptr %44, null
  %46 = add i64 %42, 1
  br i1 %45, label %47, label %40

47:                                               ; preds = %40
  %48 = getelementptr inbounds nuw [8 x i8], ptr %21, i64 %42
  store ptr %33, ptr %48, align 8
  br label %49

49:                                               ; preds = %47, %30
  %50 = add nuw nsw i64 %31, 1
  %51 = icmp eq i64 %50, %7
  br i1 %51, label %28, label %30

52:                                               ; preds = %28, %19, %1
  %53 = load i64, ptr @kat_gc_cap, align 8
  %54 = icmp eq i64 %53, 0
  br i1 %54, label %88, label %55

55:                                               ; preds = %52
  %56 = add nsw i64 %53, -1
  %57 = icmp sgt i64 %53, 0
  br i1 %57, label %58, label %88

58:                                               ; preds = %55
  %59 = load i64, ptr @kat_gc_tombs, align 8
  %60 = ptrtoint ptr %0 to i64
  %61 = lshr i64 %60, 4
  %62 = mul i64 %61, -7046029254386353131
  %63 = lshr i64 %62, 32
  %64 = and i64 %56, %63
  %65 = load ptr, ptr @kat_gc_slots, align 8
  br label %69

66:                                               ; preds = %85
  %67 = add nuw nsw i64 %70, 1
  %68 = icmp eq i64 %67, %53
  br i1 %68, label %88, label %69

69:                                               ; preds = %58, %66
  %70 = phi i64 [ 0, %58 ], [ %67, %66 ]
  %71 = phi i64 [ %64, %58 ], [ %87, %66 ]
  %72 = phi i64 [ %59, %58 ], [ %86, %66 ]
  %73 = getelementptr inbounds nuw [8 x i8], ptr %65, i64 %71
  %74 = load ptr, ptr %73, align 8
  %75 = icmp ult ptr %74, inttoptr (i64 2 to ptr)
  br i1 %75, label %76, label %82

76:                                               ; preds = %69
  %77 = icmp eq ptr %74, inttoptr (i64 1 to ptr)
  br i1 %77, label %78, label %80

78:                                               ; preds = %76
  %79 = add nsw i64 %72, -1
  store i64 %79, ptr @kat_gc_tombs, align 8
  br label %80

80:                                               ; preds = %78, %76
  %81 = phi i64 [ %79, %78 ], [ %72, %76 ]
  store ptr %0, ptr %73, align 8
  br label %85

82:                                               ; preds = %69
  %83 = add i64 %71, 1
  %84 = and i64 %83, %56
  br label %85

85:                                               ; preds = %82, %80
  %86 = phi i64 [ %81, %80 ], [ %72, %82 ]
  %87 = phi i64 [ %71, %80 ], [ %84, %82 ]
  br i1 %75, label %88, label %66

88:                                               ; preds = %85, %66, %55, %52
  %89 = phi i32 [ 0, %52 ], [ 0, %55 ], [ 0, %66 ], [ 1, %85 ]
  ret i32 %89
}

define void @kat_gc_free(ptr %0) {
  tail call fastcc void @kat_gc_release(ptr %0)
  ret void
}

define internal fastcc void @kat_gc_release(ptr %0) unnamed_addr {
  %2 = icmp ne ptr %0, null
  %3 = load i64, ptr @kat_gc_strict, align 8
  %4 = icmp ne i64 %3, 0
  %5 = select i1 %2, i1 %4, i1 false
  br i1 %5, label %6, label %122

6:                                                ; preds = %1
  %7 = load atomic i32, ptr @kat_gc_multi monotonic, align 4
  %8 = icmp eq i32 %7, 0
  br i1 %8, label %11, label %9

9:                                                ; preds = %6
  %10 = tail call i32 @pthread_mutex_lock(ptr @kat_gc_mu)
  br label %11

11:                                               ; preds = %6, %9
  %12 = load i64, ptr @kat_gc_cap, align 8
  %13 = icmp eq i64 %12, 0
  br i1 %13, label %46, label %14

14:                                               ; preds = %11
  %15 = getelementptr inbounds i8, ptr %0, i64 -16
  %16 = add nsw i64 %12, -1
  %17 = icmp sgt i64 %12, 0
  br i1 %17, label %18, label %46

18:                                               ; preds = %14
  %19 = ptrtoint ptr %15 to i64
  %20 = lshr i64 %19, 4
  %21 = mul i64 %20, -7046029254386353131
  %22 = lshr i64 %21, 32
  %23 = and i64 %16, %22
  %24 = load ptr, ptr @kat_gc_slots, align 8
  br label %28

25:                                               ; preds = %41
  %26 = add nuw nsw i64 %31, 1
  %27 = icmp eq i64 %26, %12
  br i1 %27, label %46, label %28

28:                                               ; preds = %25, %18
  %29 = phi i64 [ undef, %18 ], [ %42, %25 ]
  %30 = phi ptr [ undef, %18 ], [ %45, %25 ]
  %31 = phi i64 [ 0, %18 ], [ %26, %25 ]
  %32 = phi i64 [ %23, %18 ], [ %43, %25 ]
  %33 = getelementptr inbounds nuw [8 x i8], ptr %24, i64 %32
  %34 = load ptr, ptr %33, align 8
  %35 = icmp eq ptr %34, null
  br i1 %35, label %41, label %36

36:                                               ; preds = %28
  %37 = icmp eq ptr %34, %15
  br i1 %37, label %41, label %38

38:                                               ; preds = %36
  %39 = add i64 %32, 1
  %40 = and i64 %39, %16
  br label %41

41:                                               ; preds = %36, %38, %28
  %42 = phi i64 [ %29, %28 ], [ %29, %38 ], [ %32, %36 ]
  %43 = phi i64 [ %32, %28 ], [ %40, %38 ], [ %32, %36 ]
  %44 = phi i1 [ false, %28 ], [ true, %38 ], [ false, %36 ]
  %45 = phi ptr [ null, %28 ], [ %30, %38 ], [ %34, %36 ]
  br i1 %44, label %25, label %46

46:                                               ; preds = %25, %41, %11, %14
  %47 = phi i64 [ undef, %14 ], [ undef, %11 ], [ %42, %41 ], [ %42, %25 ]
  %48 = phi ptr [ null, %14 ], [ null, %11 ], [ null, %25 ], [ %45, %41 ]
  %49 = icmp eq ptr %48, null
  br i1 %49, label %109, label %50

50:                                               ; preds = %46
  %51 = getelementptr inbounds nuw i8, ptr %48, i64 8
  %52 = load i64, ptr %51, align 8
  %53 = add nsw i64 %52, -1
  store i64 %53, ptr %51, align 8
  %54 = icmp slt i64 %52, 2
  br i1 %54, label %55, label %109

55:                                               ; preds = %50
  %56 = load i64, ptr @kat_gc_drops_n, align 8
  %57 = icmp eq i64 %56, 0
  br i1 %57, label %98, label %58

58:                                               ; preds = %55
  %59 = load i64, ptr @kat_gc_drops_cap, align 8
  %60 = add nsw i64 %59, -1
  %61 = icmp sgt i64 %59, 0
  br i1 %61, label %62, label %98

62:                                               ; preds = %58
  %63 = load i64, ptr @kat_gc_drops_tombs, align 8
  %64 = ptrtoint ptr %0 to i64
  %65 = lshr i64 %64, 4
  %66 = mul i64 %65, -7046029254386353131
  %67 = lshr i64 %66, 32
  %68 = and i64 %60, %67
  %69 = load ptr, ptr @kat_gc_drops, align 8
  br label %73

70:                                               ; preds = %92
  %71 = add nuw nsw i64 %76, 1
  %72 = icmp eq i64 %71, %59
  br i1 %72, label %98, label %73

73:                                               ; preds = %70, %62
  %74 = phi ptr [ undef, %62 ], [ %97, %70 ]
  %75 = phi i64 [ %68, %62 ], [ %96, %70 ]
  %76 = phi i64 [ 0, %62 ], [ %71, %70 ]
  %77 = phi i64 [ %56, %62 ], [ %94, %70 ]
  %78 = phi i64 [ %63, %62 ], [ %93, %70 ]
  %79 = getelementptr inbounds nuw [16 x i8], ptr %69, i64 %75
  %80 = load ptr, ptr %79, align 8
  %81 = icmp eq ptr %80, null
  br i1 %81, label %92, label %82

82:                                               ; preds = %73
  %83 = icmp eq ptr %80, %0
  br i1 %83, label %84, label %89

84:                                               ; preds = %82
  %85 = getelementptr inbounds nuw i8, ptr %79, i64 8
  %86 = load ptr, ptr %85, align 8
  store ptr inttoptr (i64 1 to ptr), ptr %79, align 8
  store ptr null, ptr %85, align 8
  %87 = add nsw i64 %77, -1
  store i64 %87, ptr @kat_gc_drops_n, align 8
  %88 = add nsw i64 %78, 1
  store i64 %88, ptr @kat_gc_drops_tombs, align 8
  br label %92

89:                                               ; preds = %82
  %90 = add i64 %75, 1
  %91 = and i64 %90, %60
  br label %92

92:                                               ; preds = %89, %84, %73
  %93 = phi i64 [ %88, %84 ], [ %78, %89 ], [ %78, %73 ]
  %94 = phi i64 [ %87, %84 ], [ %77, %89 ], [ %77, %73 ]
  %95 = phi i1 [ false, %84 ], [ true, %89 ], [ false, %73 ]
  %96 = phi i64 [ %75, %84 ], [ %91, %89 ], [ %75, %73 ]
  %97 = phi ptr [ %86, %84 ], [ %74, %89 ], [ null, %73 ]
  br i1 %95, label %70, label %98

98:                                               ; preds = %70, %92, %55, %58
  %99 = phi ptr [ null, %55 ], [ null, %58 ], [ %97, %92 ], [ null, %70 ]
  %100 = load ptr, ptr @kat_gc_slots, align 8
  %101 = getelementptr inbounds nuw [8 x i8], ptr %100, i64 %47
  store ptr inttoptr (i64 1 to ptr), ptr %101, align 8
  %102 = load i64, ptr @kat_gc_tombs, align 8
  %103 = add nsw i64 %102, 1
  store i64 %103, ptr @kat_gc_tombs, align 8
  %104 = load i64, ptr @kat_gc_live_n, align 8
  %105 = add nsw i64 %104, -1
  store i64 %105, ptr @kat_gc_live_n, align 8
  %106 = load i64, ptr %48, align 8
  %107 = load i64, ptr @kat_gc_live_bytes, align 8
  %108 = sub nsw i64 %107, %106
  store i64 %108, ptr @kat_gc_live_bytes, align 8
  br label %109

109:                                              ; preds = %98, %50, %46
  %110 = phi ptr [ %48, %98 ], [ null, %50 ], [ null, %46 ]
  %111 = phi ptr [ %99, %98 ], [ null, %50 ], [ null, %46 ]
  %112 = load atomic i32, ptr @kat_gc_multi monotonic, align 4
  %113 = icmp eq i32 %112, 0
  br i1 %113, label %116, label %114

114:                                              ; preds = %109
  %115 = tail call i32 @pthread_mutex_unlock(ptr @kat_gc_mu)
  br label %116

116:                                              ; preds = %109, %114
  %117 = icmp eq ptr %110, null
  br i1 %117, label %122, label %118

118:                                              ; preds = %116
  %119 = icmp eq ptr %111, null
  br i1 %119, label %121, label %120

120:                                              ; preds = %118
  tail call void %111(ptr %0)
  br label %121

121:                                              ; preds = %120, %118
  tail call fastcc void @kat_gc_fl_push(ptr %110)
  br label %122

122:                                              ; preds = %116, %121, %1
  ret void
}

define void @kat_gc_free_buf(ptr %0) {
  %2 = icmp eq ptr %0, null
  br i1 %2, label %114, label %3

3:                                                ; preds = %1
  %4 = load atomic i32, ptr @kat_gc_multi monotonic, align 4
  %5 = icmp eq i32 %4, 0
  br i1 %5, label %8, label %6

6:                                                ; preds = %3
  %7 = tail call i32 @pthread_mutex_lock(ptr @kat_gc_mu)
  br label %8

8:                                                ; preds = %3, %6
  %9 = load i64, ptr @kat_gc_cap, align 8
  %10 = icmp eq i64 %9, 0
  br i1 %10, label %43, label %11

11:                                               ; preds = %8
  %12 = getelementptr inbounds i8, ptr %0, i64 -16
  %13 = add nsw i64 %9, -1
  %14 = icmp sgt i64 %9, 0
  br i1 %14, label %15, label %43

15:                                               ; preds = %11
  %16 = ptrtoint ptr %12 to i64
  %17 = lshr i64 %16, 4
  %18 = mul i64 %17, -7046029254386353131
  %19 = lshr i64 %18, 32
  %20 = and i64 %13, %19
  %21 = load ptr, ptr @kat_gc_slots, align 8
  br label %25

22:                                               ; preds = %38
  %23 = add nuw nsw i64 %28, 1
  %24 = icmp eq i64 %23, %9
  br i1 %24, label %43, label %25

25:                                               ; preds = %22, %15
  %26 = phi i64 [ undef, %15 ], [ %39, %22 ]
  %27 = phi ptr [ undef, %15 ], [ %42, %22 ]
  %28 = phi i64 [ 0, %15 ], [ %23, %22 ]
  %29 = phi i64 [ %20, %15 ], [ %40, %22 ]
  %30 = getelementptr inbounds nuw [8 x i8], ptr %21, i64 %29
  %31 = load ptr, ptr %30, align 8
  %32 = icmp eq ptr %31, null
  br i1 %32, label %38, label %33

33:                                               ; preds = %25
  %34 = icmp eq ptr %31, %12
  br i1 %34, label %38, label %35

35:                                               ; preds = %33
  %36 = add i64 %29, 1
  %37 = and i64 %36, %13
  br label %38

38:                                               ; preds = %33, %35, %25
  %39 = phi i64 [ %26, %25 ], [ %26, %35 ], [ %29, %33 ]
  %40 = phi i64 [ %29, %25 ], [ %37, %35 ], [ %29, %33 ]
  %41 = phi i1 [ false, %25 ], [ true, %35 ], [ false, %33 ]
  %42 = phi ptr [ null, %25 ], [ %27, %35 ], [ %31, %33 ]
  br i1 %41, label %22, label %43

43:                                               ; preds = %22, %38, %8, %11
  %44 = phi i64 [ undef, %11 ], [ undef, %8 ], [ %39, %38 ], [ %39, %22 ]
  %45 = phi ptr [ null, %11 ], [ null, %8 ], [ null, %22 ], [ %42, %38 ]
  %46 = icmp eq ptr %45, null
  br i1 %46, label %101, label %47

47:                                               ; preds = %43
  %48 = load i64, ptr @kat_gc_drops_n, align 8
  %49 = icmp eq i64 %48, 0
  br i1 %49, label %90, label %50

50:                                               ; preds = %47
  %51 = load i64, ptr @kat_gc_drops_cap, align 8
  %52 = add nsw i64 %51, -1
  %53 = icmp sgt i64 %51, 0
  br i1 %53, label %54, label %90

54:                                               ; preds = %50
  %55 = load i64, ptr @kat_gc_drops_tombs, align 8
  %56 = ptrtoint ptr %0 to i64
  %57 = lshr i64 %56, 4
  %58 = mul i64 %57, -7046029254386353131
  %59 = lshr i64 %58, 32
  %60 = and i64 %52, %59
  %61 = load ptr, ptr @kat_gc_drops, align 8
  br label %65

62:                                               ; preds = %84
  %63 = add nuw nsw i64 %68, 1
  %64 = icmp eq i64 %63, %51
  br i1 %64, label %90, label %65

65:                                               ; preds = %62, %54
  %66 = phi ptr [ undef, %54 ], [ %89, %62 ]
  %67 = phi i64 [ %60, %54 ], [ %88, %62 ]
  %68 = phi i64 [ 0, %54 ], [ %63, %62 ]
  %69 = phi i64 [ %48, %54 ], [ %86, %62 ]
  %70 = phi i64 [ %55, %54 ], [ %85, %62 ]
  %71 = getelementptr inbounds nuw [16 x i8], ptr %61, i64 %67
  %72 = load ptr, ptr %71, align 8
  %73 = icmp eq ptr %72, null
  br i1 %73, label %84, label %74

74:                                               ; preds = %65
  %75 = icmp eq ptr %72, %0
  br i1 %75, label %76, label %81

76:                                               ; preds = %74
  %77 = getelementptr inbounds nuw i8, ptr %71, i64 8
  %78 = load ptr, ptr %77, align 8
  store ptr inttoptr (i64 1 to ptr), ptr %71, align 8
  store ptr null, ptr %77, align 8
  %79 = add nsw i64 %69, -1
  store i64 %79, ptr @kat_gc_drops_n, align 8
  %80 = add nsw i64 %70, 1
  store i64 %80, ptr @kat_gc_drops_tombs, align 8
  br label %84

81:                                               ; preds = %74
  %82 = add i64 %67, 1
  %83 = and i64 %82, %52
  br label %84

84:                                               ; preds = %81, %76, %65
  %85 = phi i64 [ %80, %76 ], [ %70, %81 ], [ %70, %65 ]
  %86 = phi i64 [ %79, %76 ], [ %69, %81 ], [ %69, %65 ]
  %87 = phi i1 [ false, %76 ], [ true, %81 ], [ false, %65 ]
  %88 = phi i64 [ %67, %76 ], [ %83, %81 ], [ %67, %65 ]
  %89 = phi ptr [ %78, %76 ], [ %66, %81 ], [ null, %65 ]
  br i1 %87, label %62, label %90

90:                                               ; preds = %62, %84, %47, %50
  %91 = phi ptr [ null, %47 ], [ null, %50 ], [ %89, %84 ], [ null, %62 ]
  %92 = load ptr, ptr @kat_gc_slots, align 8
  %93 = getelementptr inbounds nuw [8 x i8], ptr %92, i64 %44
  store ptr inttoptr (i64 1 to ptr), ptr %93, align 8
  %94 = load i64, ptr @kat_gc_tombs, align 8
  %95 = add nsw i64 %94, 1
  store i64 %95, ptr @kat_gc_tombs, align 8
  %96 = load i64, ptr @kat_gc_live_n, align 8
  %97 = add nsw i64 %96, -1
  store i64 %97, ptr @kat_gc_live_n, align 8
  %98 = load i64, ptr %45, align 8
  %99 = load i64, ptr @kat_gc_live_bytes, align 8
  %100 = sub nsw i64 %99, %98
  store i64 %100, ptr @kat_gc_live_bytes, align 8
  br label %101

101:                                              ; preds = %90, %43
  %102 = phi ptr [ %45, %90 ], [ null, %43 ]
  %103 = phi ptr [ %91, %90 ], [ null, %43 ]
  %104 = load atomic i32, ptr @kat_gc_multi monotonic, align 4
  %105 = icmp eq i32 %104, 0
  br i1 %105, label %108, label %106

106:                                              ; preds = %101
  %107 = tail call i32 @pthread_mutex_unlock(ptr @kat_gc_mu)
  br label %108

108:                                              ; preds = %101, %106
  %109 = icmp eq ptr %102, null
  br i1 %109, label %114, label %110

110:                                              ; preds = %108
  %111 = icmp eq ptr %103, null
  br i1 %111, label %113, label %112

112:                                              ; preds = %110
  tail call void %103(ptr %0)
  br label %113

113:                                              ; preds = %112, %110
  tail call fastcc void @kat_gc_fl_push(ptr %102)
  br label %114

114:                                              ; preds = %108, %113, %1
  ret void
}

define internal fastcc void @kat_gc_fl_push(ptr %0) unnamed_addr {
  %2 = load atomic i32, ptr @kat_gc_multi monotonic, align 4
  %3 = icmp eq i32 %2, 0
  br i1 %3, label %6, label %4

4:                                                ; preds = %1
  %5 = tail call i32 @pthread_mutex_lock(ptr @kat_gc_mu)
  br label %6

6:                                                ; preds = %1, %4
  %7 = load i64, ptr %0, align 8
  %8 = icmp sgt i64 %7, 1008
  br i1 %8, label %14, label %9

9:                                                ; preds = %6
  %10 = tail call i64 @llvm.smax.i64(i64 %7, i64 1)
  %11 = add nuw nsw i64 %10, 15
  %12 = lshr i64 %11, 4
  %13 = trunc nuw nsw i64 %12 to i32
  br label %14

14:                                               ; preds = %9, %6
  %15 = phi i32 [ %13, %9 ], [ -1, %6 ]
  %16 = icmp slt i32 %15, 0
  br i1 %16, label %24, label %17

17:                                               ; preds = %14
  %18 = load i64, ptr @kat_gc_fl_bytes, align 8
  %19 = add nuw nsw i32 %15, 1
  %20 = zext nneg i32 %19 to i64
  %21 = shl nuw nsw i64 %20, 4
  %22 = add nsw i64 %18, %21
  %23 = icmp sgt i64 %22, 1048576
  br i1 %23, label %24, label %47

24:                                               ; preds = %17, %14
  %25 = ptrtoint ptr %0 to i64
  %26 = load i64, ptr @kat_gc_slabs_n, align 8
  %27 = icmp sgt i64 %26, 0
  br i1 %27, label %28, label %46

28:                                               ; preds = %24
  %29 = load ptr, ptr @kat_gc_slabs, align 8
  br label %33

30:                                               ; preds = %33
  %31 = add nuw nsw i64 %35, 1
  %32 = icmp eq i64 %31, %26
  br i1 %32, label %42, label %33

33:                                               ; preds = %30, %28
  %34 = phi i64 [ undef, %28 ], [ %41, %30 ]
  %35 = phi i64 [ 0, %28 ], [ %31, %30 ]
  %36 = getelementptr inbounds nuw [24 x i8], ptr %29, i64 %35
  %37 = load ptr, ptr %36, align 8
  %38 = ptrtoint ptr %37 to i64
  %39 = sub i64 %25, %38
  %40 = icmp ugt i64 %39, 65535
  %41 = select i1 %40, i64 %34, i64 %35
  br i1 %40, label %30, label %42

42:                                               ; preds = %33, %30
  %43 = phi i64 [ %41, %33 ], [ -1, %30 ]
  %44 = icmp sgt i64 %43, -1
  br i1 %44, label %45, label %46

45:                                               ; preds = %42
  store i1 false, ptr @kat_gc_slab_no_recycle, align 8
  br label %52

46:                                               ; preds = %42, %24
  tail call void @free(ptr %0)
  br label %52

47:                                               ; preds = %17
  %48 = zext nneg i32 %15 to i64
  %49 = getelementptr inbounds nuw [8 x i8], ptr @kat_gc_fl, i64 %48
  %50 = load ptr, ptr %49, align 8
  %51 = ptrtoint ptr %50 to i64
  store i64 %51, ptr %0, align 8
  store ptr %0, ptr %49, align 8
  store i64 %22, ptr @kat_gc_fl_bytes, align 8
  br label %52

52:                                               ; preds = %45, %46, %47
  %53 = load atomic i32, ptr @kat_gc_multi monotonic, align 4
  %54 = icmp eq i32 %53, 0
  br i1 %54, label %57, label %55

55:                                               ; preds = %52
  %56 = tail call i32 @pthread_mutex_unlock(ptr @kat_gc_mu)
  br label %57

57:                                               ; preds = %52, %55
  ret void
}

define i64 @kat_gc_is_live(ptr %0) {
  %2 = icmp eq ptr %0, null
  br i1 %2, label %50, label %3

3:                                                ; preds = %1
  %4 = load atomic i32, ptr @kat_gc_multi monotonic, align 4
  %5 = icmp eq i32 %4, 0
  br i1 %5, label %8, label %6

6:                                                ; preds = %3
  %7 = tail call i32 @pthread_mutex_lock(ptr @kat_gc_mu)
  br label %8

8:                                                ; preds = %3, %6
  %9 = load i64, ptr @kat_gc_cap, align 8
  %10 = icmp eq i64 %9, 0
  br i1 %10, label %44, label %11

11:                                               ; preds = %8
  %12 = getelementptr inbounds i8, ptr %0, i64 -16
  %13 = add nsw i64 %9, -1
  %14 = icmp sgt i64 %9, 0
  br i1 %14, label %15, label %44

15:                                               ; preds = %11
  %16 = ptrtoint ptr %12 to i64
  %17 = lshr i64 %16, 4
  %18 = mul i64 %17, -7046029254386353131
  %19 = lshr i64 %18, 32
  %20 = and i64 %13, %19
  %21 = load ptr, ptr @kat_gc_slots, align 8
  br label %25

22:                                               ; preds = %37
  %23 = add nuw nsw i64 %27, 1
  %24 = icmp eq i64 %23, %9
  br i1 %24, label %41, label %25

25:                                               ; preds = %22, %15
  %26 = phi ptr [ undef, %15 ], [ %40, %22 ]
  %27 = phi i64 [ 0, %15 ], [ %23, %22 ]
  %28 = phi i64 [ %20, %15 ], [ %38, %22 ]
  %29 = getelementptr inbounds nuw [8 x i8], ptr %21, i64 %28
  %30 = load ptr, ptr %29, align 8
  %31 = icmp eq ptr %30, null
  br i1 %31, label %37, label %32

32:                                               ; preds = %25
  %33 = icmp eq ptr %30, %12
  br i1 %33, label %37, label %34

34:                                               ; preds = %32
  %35 = add i64 %28, 1
  %36 = and i64 %35, %13
  br label %37

37:                                               ; preds = %34, %32, %25
  %38 = phi i64 [ %28, %25 ], [ %36, %34 ], [ %28, %32 ]
  %39 = phi i1 [ false, %25 ], [ true, %34 ], [ false, %32 ]
  %40 = phi ptr [ null, %25 ], [ %26, %34 ], [ %30, %32 ]
  br i1 %39, label %22, label %41

41:                                               ; preds = %37, %22
  %42 = phi ptr [ %40, %37 ], [ null, %22 ]
  %43 = icmp ne ptr %42, null
  br label %44

44:                                               ; preds = %41, %8, %11
  %45 = phi i1 [ false, %8 ], [ false, %11 ], [ %43, %41 ]
  %46 = load atomic i32, ptr @kat_gc_multi monotonic, align 4
  %47 = icmp eq i32 %46, 0
  br i1 %47, label %50, label %48

48:                                               ; preds = %44
  %49 = tail call i32 @pthread_mutex_unlock(ptr @kat_gc_mu)
  br label %50

50:                                               ; preds = %48, %44, %1
  %51 = phi i1 [ false, %1 ], [ %45, %44 ], [ %45, %48 ]
  %52 = zext i1 %51 to i64
  ret i64 %52
}

define void @kat_llvm_drop_ptr(ptr %0) {
  tail call fastcc void @kat_gc_release(ptr %0)
  ret void
}

define void @kat_llvm_retain_ptr(ptr %0) {
  %2 = icmp ne ptr %0, null
  %3 = load i64, ptr @kat_gc_strict, align 8
  %4 = icmp ne i64 %3, 0
  %5 = select i1 %2, i1 %4, i1 false
  br i1 %5, label %6, label %56

6:                                                ; preds = %1
  %7 = load atomic i32, ptr @kat_gc_multi monotonic, align 4
  %8 = icmp eq i32 %7, 0
  br i1 %8, label %11, label %9

9:                                                ; preds = %6
  %10 = tail call i32 @pthread_mutex_lock(ptr @kat_gc_mu)
  br label %11

11:                                               ; preds = %6, %9
  %12 = load i64, ptr @kat_gc_cap, align 8
  %13 = icmp eq i64 %12, 0
  br i1 %13, label %44, label %14

14:                                               ; preds = %11
  %15 = getelementptr inbounds i8, ptr %0, i64 -16
  %16 = add nsw i64 %12, -1
  %17 = icmp sgt i64 %12, 0
  br i1 %17, label %18, label %44

18:                                               ; preds = %14
  %19 = ptrtoint ptr %15 to i64
  %20 = lshr i64 %19, 4
  %21 = mul i64 %20, -7046029254386353131
  %22 = lshr i64 %21, 32
  %23 = and i64 %16, %22
  %24 = load ptr, ptr @kat_gc_slots, align 8
  br label %28

25:                                               ; preds = %40
  %26 = add nuw nsw i64 %30, 1
  %27 = icmp eq i64 %26, %12
  br i1 %27, label %44, label %28

28:                                               ; preds = %25, %18
  %29 = phi ptr [ undef, %18 ], [ %43, %25 ]
  %30 = phi i64 [ 0, %18 ], [ %26, %25 ]
  %31 = phi i64 [ %23, %18 ], [ %41, %25 ]
  %32 = getelementptr inbounds nuw [8 x i8], ptr %24, i64 %31
  %33 = load ptr, ptr %32, align 8
  %34 = icmp eq ptr %33, null
  br i1 %34, label %40, label %35

35:                                               ; preds = %28
  %36 = icmp eq ptr %33, %15
  br i1 %36, label %40, label %37

37:                                               ; preds = %35
  %38 = add i64 %31, 1
  %39 = and i64 %38, %16
  br label %40

40:                                               ; preds = %37, %35, %28
  %41 = phi i64 [ %31, %28 ], [ %39, %37 ], [ %31, %35 ]
  %42 = phi i1 [ false, %28 ], [ true, %37 ], [ false, %35 ]
  %43 = phi ptr [ null, %28 ], [ %29, %37 ], [ %33, %35 ]
  br i1 %42, label %25, label %44

44:                                               ; preds = %25, %40, %11, %14
  %45 = phi ptr [ null, %11 ], [ null, %14 ], [ %43, %40 ], [ null, %25 ]
  %46 = icmp eq ptr %45, null
  br i1 %46, label %51, label %47

47:                                               ; preds = %44
  %48 = getelementptr inbounds nuw i8, ptr %45, i64 8
  %49 = load i64, ptr %48, align 8
  %50 = add nsw i64 %49, 1
  store i64 %50, ptr %48, align 8
  br label %51

51:                                               ; preds = %47, %44
  %52 = load atomic i32, ptr @kat_gc_multi monotonic, align 4
  %53 = icmp eq i32 %52, 0
  br i1 %53, label %56, label %54

54:                                               ; preds = %51
  %55 = tail call i32 @pthread_mutex_unlock(ptr @kat_gc_mu)
  br label %56

56:                                               ; preds = %54, %51, %1
  ret void
}

define void @kat_llvm_set_drop(ptr %0, ptr %1) {
  %3 = icmp eq ptr %0, null
  br i1 %3, label %51, label %4

4:                                                ; preds = %2
  %5 = load atomic i32, ptr @kat_gc_multi monotonic, align 4
  %6 = icmp eq i32 %5, 0
  br i1 %6, label %9, label %7

7:                                                ; preds = %4
  %8 = tail call i32 @pthread_mutex_lock(ptr @kat_gc_mu)
  br label %9

9:                                                ; preds = %4, %7
  %10 = load i64, ptr @kat_gc_cap, align 8
  %11 = icmp eq i64 %10, 0
  br i1 %11, label %46, label %12

12:                                               ; preds = %9
  %13 = getelementptr inbounds i8, ptr %0, i64 -16
  %14 = add nsw i64 %10, -1
  %15 = icmp sgt i64 %10, 0
  br i1 %15, label %16, label %46

16:                                               ; preds = %12
  %17 = ptrtoint ptr %13 to i64
  %18 = lshr i64 %17, 4
  %19 = mul i64 %18, -7046029254386353131
  %20 = lshr i64 %19, 32
  %21 = and i64 %14, %20
  %22 = load ptr, ptr @kat_gc_slots, align 8
  br label %26

23:                                               ; preds = %38
  %24 = add nuw nsw i64 %28, 1
  %25 = icmp eq i64 %24, %10
  br i1 %25, label %42, label %26

26:                                               ; preds = %23, %16
  %27 = phi ptr [ undef, %16 ], [ %41, %23 ]
  %28 = phi i64 [ 0, %16 ], [ %24, %23 ]
  %29 = phi i64 [ %21, %16 ], [ %39, %23 ]
  %30 = getelementptr inbounds nuw [8 x i8], ptr %22, i64 %29
  %31 = load ptr, ptr %30, align 8
  %32 = icmp eq ptr %31, null
  br i1 %32, label %38, label %33

33:                                               ; preds = %26
  %34 = icmp eq ptr %31, %13
  br i1 %34, label %38, label %35

35:                                               ; preds = %33
  %36 = add i64 %29, 1
  %37 = and i64 %36, %14
  br label %38

38:                                               ; preds = %35, %33, %26
  %39 = phi i64 [ %29, %26 ], [ %37, %35 ], [ %29, %33 ]
  %40 = phi i1 [ false, %26 ], [ true, %35 ], [ false, %33 ]
  %41 = phi ptr [ null, %26 ], [ %27, %35 ], [ %31, %33 ]
  br i1 %40, label %23, label %42

42:                                               ; preds = %38, %23
  %43 = phi ptr [ %41, %38 ], [ null, %23 ]
  %44 = icmp eq ptr %43, null
  br i1 %44, label %46, label %45

45:                                               ; preds = %42
  tail call fastcc void @kat_gc_drop_put(ptr %0, ptr %1)
  br label %46

46:                                               ; preds = %9, %12, %45, %42
  %47 = load atomic i32, ptr @kat_gc_multi monotonic, align 4
  %48 = icmp eq i32 %47, 0
  br i1 %48, label %51, label %49

49:                                               ; preds = %46
  %50 = tail call i32 @pthread_mutex_unlock(ptr @kat_gc_mu)
  br label %51

51:                                               ; preds = %49, %46, %2
  ret void
}

define internal fastcc void @kat_gc_drop_put(ptr %0, ptr %1) unnamed_addr {
  %3 = load i64, ptr @kat_gc_drops_n, align 8
  %4 = load i64, ptr @kat_gc_drops_tombs, align 8
  %5 = add nsw i64 %4, %3
  %6 = mul i64 %5, 10
  %7 = add i64 %6, 10
  %8 = load i64, ptr @kat_gc_drops_cap, align 8
  %9 = mul nsw i64 %8, 7
  %10 = icmp sgt i64 %7, %9
  br i1 %10, label %11, label %52

11:                                               ; preds = %2
  %12 = icmp eq i64 %8, 0
  %13 = shl nsw i64 %8, 1
  %14 = select i1 %12, i64 64, i64 %13
  br i1 %12, label %20, label %15

15:                                               ; preds = %11
  %16 = mul nsw i64 %3, 10
  %17 = mul nsw i64 %8, 3
  %18 = icmp sgt i64 %16, %17
  %19 = select i1 %18, i64 %14, i64 %8
  br label %20

20:                                               ; preds = %15, %11
  %21 = phi i64 [ %14, %11 ], [ %19, %15 ]
  %22 = tail call ptr @calloc(i64 %21, i64 16)
  %23 = icmp eq ptr %22, null
  br i1 %23, label %52, label %24

24:                                               ; preds = %20
  %25 = icmp sgt i64 %8, 0
  br i1 %25, label %26, label %29

26:                                               ; preds = %24
  %27 = load ptr, ptr @kat_gc_drops, align 8
  %28 = add nsw i64 %21, -1
  br label %31

29:                                               ; preds = %49, %24
  %30 = load ptr, ptr @kat_gc_drops, align 8
  tail call void @free(ptr %30)
  store ptr %22, ptr @kat_gc_drops, align 8
  store i64 %21, ptr @kat_gc_drops_cap, align 8
  store i64 0, ptr @kat_gc_drops_tombs, align 8
  br label %52

31:                                               ; preds = %49, %26
  %32 = phi i64 [ 0, %26 ], [ %50, %49 ]
  %33 = getelementptr inbounds nuw [16 x i8], ptr %27, i64 %32
  %34 = load ptr, ptr %33, align 8
  %35 = icmp ult ptr %34, inttoptr (i64 2 to ptr)
  br i1 %35, label %49, label %36

36:                                               ; preds = %31
  %37 = ptrtoint ptr %34 to i64
  %38 = lshr i64 %37, 4
  %39 = mul i64 %38, -7046029254386353131
  %40 = lshr i64 %39, 32
  br label %41

41:                                               ; preds = %41, %36
  %42 = phi i64 [ %40, %36 ], [ %47, %41 ]
  %43 = and i64 %42, %28
  %44 = getelementptr inbounds nuw [16 x i8], ptr %22, i64 %43
  %45 = load ptr, ptr %44, align 8
  %46 = icmp eq ptr %45, null
  %47 = add i64 %43, 1
  br i1 %46, label %48, label %41

48:                                               ; preds = %41
  tail call void @llvm.memcpy.p0.p0.i64(ptr align 8 dereferenceable(16) %44, ptr align 8 dereferenceable(16) %33, i64 16, i1 false)
  br label %49

49:                                               ; preds = %48, %31
  %50 = add nuw nsw i64 %32, 1
  %51 = icmp eq i64 %50, %8
  br i1 %51, label %29, label %31

52:                                               ; preds = %29, %20, %2
  %53 = load i64, ptr @kat_gc_drops_cap, align 8
  %54 = icmp eq i64 %53, 0
  br i1 %54, label %87, label %55

55:                                               ; preds = %52
  %56 = add nsw i64 %53, -1
  %57 = icmp sgt i64 %53, 0
  br i1 %57, label %58, label %87

58:                                               ; preds = %55
  %59 = ptrtoint ptr %0 to i64
  %60 = lshr i64 %59, 4
  %61 = mul i64 %60, -7046029254386353131
  %62 = lshr i64 %61, 32
  %63 = load ptr, ptr @kat_gc_drops, align 8
  br label %64

64:                                               ; preds = %58, %83
  %65 = phi i64 [ %62, %58 ], [ %84, %83 ]
  %66 = phi i64 [ 0, %58 ], [ %85, %83 ]
  %67 = and i64 %65, %56
  %68 = getelementptr inbounds nuw [16 x i8], ptr %63, i64 %67
  %69 = load ptr, ptr %68, align 8
  %70 = icmp ult ptr %69, inttoptr (i64 2 to ptr)
  %71 = icmp eq ptr %69, %0
  %72 = or i1 %70, %71
  br i1 %72, label %73, label %83

73:                                               ; preds = %64
  %74 = icmp eq ptr %69, inttoptr (i64 1 to ptr)
  br i1 %74, label %75, label %78

75:                                               ; preds = %73
  %76 = load i64, ptr @kat_gc_drops_tombs, align 8
  %77 = add nsw i64 %76, -1
  store i64 %77, ptr @kat_gc_drops_tombs, align 8
  br label %78

78:                                               ; preds = %75, %73
  br i1 %71, label %81, label %79

79:                                               ; preds = %78
  %80 = add nsw i64 %3, 1
  store i64 %80, ptr @kat_gc_drops_n, align 8
  br label %81

81:                                               ; preds = %79, %78
  store ptr %0, ptr %68, align 8
  %82 = getelementptr inbounds nuw i8, ptr %68, i64 8
  store ptr %1, ptr %82, align 8
  br label %87

83:                                               ; preds = %64
  %84 = add nuw i64 %67, 1
  %85 = add nuw nsw i64 %66, 1
  %86 = icmp eq i64 %85, %53
  br i1 %86, label %87, label %64

87:                                               ; preds = %83, %55, %81, %52
  ret void
}

define ptr @kat_gc_realloc(ptr %0, i64 %1) noinline {
  %3 = icmp eq ptr %0, null
  br i1 %3, label %4, label %6

4:                                                ; preds = %2
  %5 = tail call ptr @kat_gc_malloc(i64 %1)
  br label %200

6:                                                ; preds = %2
  %7 = tail call i64 @llvm.smax.i64(i64 %1, i64 1)
  %8 = icmp sgt i64 %1, 9223372036854775791
  br i1 %8, label %200, label %9

9:                                                ; preds = %6
  %10 = load atomic i32, ptr @kat_gc_multi monotonic, align 4
  %11 = icmp eq i32 %10, 0
  br i1 %11, label %14, label %12

12:                                               ; preds = %9
  %13 = tail call i32 @pthread_mutex_lock(ptr @kat_gc_mu)
  br label %14

14:                                               ; preds = %9, %12
  %15 = load i64, ptr @kat_gc_cap, align 8
  %16 = icmp eq i64 %15, 0
  br i1 %16, label %49, label %17

17:                                               ; preds = %14
  %18 = getelementptr inbounds i8, ptr %0, i64 -16
  %19 = add nsw i64 %15, -1
  %20 = icmp sgt i64 %15, 0
  br i1 %20, label %21, label %49

21:                                               ; preds = %17
  %22 = ptrtoint ptr %18 to i64
  %23 = lshr i64 %22, 4
  %24 = mul i64 %23, -7046029254386353131
  %25 = lshr i64 %24, 32
  %26 = and i64 %19, %25
  %27 = load ptr, ptr @kat_gc_slots, align 8
  br label %31

28:                                               ; preds = %44
  %29 = add nuw nsw i64 %34, 1
  %30 = icmp eq i64 %29, %15
  br i1 %30, label %49, label %31

31:                                               ; preds = %28, %21
  %32 = phi i64 [ undef, %21 ], [ %45, %28 ]
  %33 = phi ptr [ undef, %21 ], [ %48, %28 ]
  %34 = phi i64 [ 0, %21 ], [ %29, %28 ]
  %35 = phi i64 [ %26, %21 ], [ %46, %28 ]
  %36 = getelementptr inbounds nuw [8 x i8], ptr %27, i64 %35
  %37 = load ptr, ptr %36, align 8
  %38 = icmp eq ptr %37, null
  br i1 %38, label %44, label %39

39:                                               ; preds = %31
  %40 = icmp eq ptr %37, %18
  br i1 %40, label %44, label %41

41:                                               ; preds = %39
  %42 = add i64 %35, 1
  %43 = and i64 %42, %19
  br label %44

44:                                               ; preds = %39, %41, %31
  %45 = phi i64 [ %32, %31 ], [ %32, %41 ], [ %35, %39 ]
  %46 = phi i64 [ %35, %31 ], [ %43, %41 ], [ %35, %39 ]
  %47 = phi i1 [ false, %31 ], [ true, %41 ], [ false, %39 ]
  %48 = phi ptr [ null, %31 ], [ %33, %41 ], [ %37, %39 ]
  br i1 %47, label %28, label %49

49:                                               ; preds = %28, %44, %14, %17
  %50 = phi i64 [ undef, %17 ], [ undef, %14 ], [ %45, %44 ], [ %45, %28 ]
  %51 = phi ptr [ null, %17 ], [ null, %14 ], [ null, %28 ], [ %48, %44 ]
  %52 = icmp eq ptr %51, null
  br i1 %52, label %53, label %58

53:                                               ; preds = %49
  %54 = load atomic i32, ptr @kat_gc_multi monotonic, align 4
  %55 = icmp eq i32 %54, 0
  br i1 %55, label %200, label %56

56:                                               ; preds = %53
  %57 = tail call i32 @pthread_mutex_unlock(ptr @kat_gc_mu)
  br label %200

58:                                               ; preds = %49
  %59 = load i64, ptr %51, align 8
  %60 = icmp sgt i64 %59, 1008
  br i1 %60, label %66, label %61

61:                                               ; preds = %58
  %62 = tail call i64 @llvm.smax.i64(i64 %59, i64 1)
  %63 = add nuw nsw i64 %62, 15
  %64 = lshr i64 %63, 4
  %65 = trunc nuw nsw i64 %64 to i32
  br label %66

66:                                               ; preds = %58, %61
  %67 = phi i32 [ %65, %61 ], [ -1, %58 ]
  %68 = icmp sgt i32 %67, -1
  %69 = add nsw i32 %67, 1
  %70 = zext nneg i32 %69 to i64
  %71 = shl nuw nsw i64 %70, 4
  %72 = add nsw i64 %71, -16
  %73 = select i1 %68, i64 %72, i64 %59
  %74 = icmp sgt i64 %7, %73
  br i1 %74, label %91, label %75

75:                                               ; preds = %66
  %76 = sdiv i64 %59, 2
  %77 = icmp sgt i64 %7, %76
  %78 = or i1 %77, %68
  br i1 %78, label %79, label %91

79:                                               ; preds = %75
  store i64 %7, ptr %51, align 8
  %80 = sub i64 %7, %59
  %81 = load i64, ptr @kat_gc_live_bytes, align 8
  %82 = add nsw i64 %80, %81
  store i64 %82, ptr @kat_gc_live_bytes, align 8
  %83 = load i64, ptr @kat_gc_since_n, align 8
  %84 = add nsw i64 %83, 1
  store i64 %84, ptr @kat_gc_since_n, align 8
  %85 = load i64, ptr @kat_gc_since_bytes, align 8
  %86 = add nsw i64 %85, %7
  store i64 %86, ptr @kat_gc_since_bytes, align 8
  %87 = load atomic i32, ptr @kat_gc_multi monotonic, align 4
  %88 = icmp eq i32 %87, 0
  br i1 %88, label %200, label %89

89:                                               ; preds = %79
  %90 = tail call i32 @pthread_mutex_unlock(ptr @kat_gc_mu)
  br label %200

91:                                               ; preds = %75, %66
  %92 = load i64, ptr @kat_gc_strict, align 8
  %93 = icmp ne i64 %92, 0
  %94 = icmp slt i32 %67, 0
  %95 = and i1 %94, %93
  %96 = icmp sgt i64 %7, %59
  %97 = and i1 %96, %95
  br i1 %97, label %98, label %187

98:                                               ; preds = %91
  %99 = load ptr, ptr @kat_gc_slots, align 8
  %100 = getelementptr inbounds nuw [8 x i8], ptr %99, i64 %50
  store ptr inttoptr (i64 1 to ptr), ptr %100, align 8
  %101 = load i64, ptr @kat_gc_tombs, align 8
  %102 = add nsw i64 %101, 1
  store i64 %102, ptr @kat_gc_tombs, align 8
  %103 = load i64, ptr @kat_gc_live_n, align 8
  %104 = add nsw i64 %103, -1
  store i64 %104, ptr @kat_gc_live_n, align 8
  %105 = load i64, ptr %51, align 8
  %106 = load i64, ptr @kat_gc_live_bytes, align 8
  %107 = sub nsw i64 %106, %105
  store i64 %107, ptr @kat_gc_live_bytes, align 8
  %108 = add nuw nsw i64 %7, 16
  %109 = tail call ptr @realloc(ptr %51, i64 %108)
  %110 = icmp eq ptr %109, null
  br i1 %110, label %111, label %121

111:                                              ; preds = %98
  %112 = tail call fastcc i32 @kat_gc_insert(ptr %51)
  %113 = load i64, ptr @kat_gc_live_n, align 8
  %114 = add nsw i64 %113, 1
  store i64 %114, ptr @kat_gc_live_n, align 8
  %115 = load i64, ptr @kat_gc_live_bytes, align 8
  %116 = add nsw i64 %115, %59
  store i64 %116, ptr @kat_gc_live_bytes, align 8
  %117 = load atomic i32, ptr @kat_gc_multi monotonic, align 4
  %118 = icmp eq i32 %117, 0
  br i1 %118, label %200, label %119

119:                                              ; preds = %111
  %120 = tail call i32 @pthread_mutex_unlock(ptr @kat_gc_mu)
  br label %200

121:                                              ; preds = %98
  store i64 %7, ptr %109, align 8
  %122 = icmp ne ptr %109, %51
  %123 = load i64, ptr @kat_gc_drops_n, align 8
  %124 = icmp ne i64 %123, 0
  %125 = select i1 %122, i1 %124, i1 false
  br i1 %125, label %126, label %171

126:                                              ; preds = %121
  %127 = load i64, ptr @kat_gc_drops_cap, align 8
  %128 = add nsw i64 %127, -1
  %129 = icmp sgt i64 %127, 0
  br i1 %129, label %130, label %166

130:                                              ; preds = %126
  %131 = load i64, ptr @kat_gc_drops_tombs, align 8
  %132 = ptrtoint ptr %0 to i64
  %133 = lshr i64 %132, 4
  %134 = mul i64 %133, -7046029254386353131
  %135 = lshr i64 %134, 32
  %136 = and i64 %128, %135
  %137 = load ptr, ptr @kat_gc_drops, align 8
  br label %141

138:                                              ; preds = %160
  %139 = add nuw nsw i64 %144, 1
  %140 = icmp eq i64 %139, %127
  br i1 %140, label %166, label %141

141:                                              ; preds = %138, %130
  %142 = phi ptr [ undef, %130 ], [ %165, %138 ]
  %143 = phi i64 [ %136, %130 ], [ %164, %138 ]
  %144 = phi i64 [ 0, %130 ], [ %139, %138 ]
  %145 = phi i64 [ %123, %130 ], [ %162, %138 ]
  %146 = phi i64 [ %131, %130 ], [ %161, %138 ]
  %147 = getelementptr inbounds nuw [16 x i8], ptr %137, i64 %143
  %148 = load ptr, ptr %147, align 8
  %149 = icmp eq ptr %148, null
  br i1 %149, label %160, label %150

150:                                              ; preds = %141
  %151 = icmp eq ptr %148, %0
  br i1 %151, label %152, label %157

152:                                              ; preds = %150
  %153 = getelementptr inbounds nuw i8, ptr %147, i64 8
  %154 = load ptr, ptr %153, align 8
  store ptr inttoptr (i64 1 to ptr), ptr %147, align 8
  store ptr null, ptr %153, align 8
  %155 = add nsw i64 %145, -1
  store i64 %155, ptr @kat_gc_drops_n, align 8
  %156 = add nsw i64 %146, 1
  store i64 %156, ptr @kat_gc_drops_tombs, align 8
  br label %160

157:                                              ; preds = %150
  %158 = add i64 %143, 1
  %159 = and i64 %158, %128
  br label %160

160:                                              ; preds = %157, %152, %141
  %161 = phi i64 [ %156, %152 ], [ %146, %157 ], [ %146, %141 ]
  %162 = phi i64 [ %155, %152 ], [ %145, %157 ], [ %145, %141 ]
  %163 = phi i1 [ false, %152 ], [ true, %157 ], [ false, %141 ]
  %164 = phi i64 [ %143, %152 ], [ %159, %157 ], [ %143, %141 ]
  %165 = phi ptr [ %154, %152 ], [ %142, %157 ], [ null, %141 ]
  br i1 %163, label %138, label %166

166:                                              ; preds = %138, %160, %126
  %167 = phi ptr [ null, %126 ], [ null, %138 ], [ %165, %160 ]
  %168 = icmp eq ptr %167, null
  br i1 %168, label %171, label %169

169:                                              ; preds = %166
  %170 = getelementptr inbounds nuw i8, ptr %109, i64 16
  tail call fastcc void @kat_gc_drop_put(ptr %170, ptr %167)
  br label %171

171:                                              ; preds = %166, %169, %121
  %172 = tail call fastcc i32 @kat_gc_insert(ptr %109)
  %173 = load i64, ptr @kat_gc_live_n, align 8
  %174 = add nsw i64 %173, 1
  store i64 %174, ptr @kat_gc_live_n, align 8
  %175 = load i64, ptr @kat_gc_live_bytes, align 8
  %176 = add nsw i64 %175, %7
  store i64 %176, ptr @kat_gc_live_bytes, align 8
  %177 = load i64, ptr @kat_gc_since_n, align 8
  %178 = add nsw i64 %177, 1
  store i64 %178, ptr @kat_gc_since_n, align 8
  %179 = load i64, ptr @kat_gc_since_bytes, align 8
  %180 = add nsw i64 %179, %7
  store i64 %180, ptr @kat_gc_since_bytes, align 8
  %181 = load atomic i32, ptr @kat_gc_multi monotonic, align 4
  %182 = icmp eq i32 %181, 0
  br i1 %182, label %185, label %183

183:                                              ; preds = %171
  %184 = tail call i32 @pthread_mutex_unlock(ptr @kat_gc_mu)
  br label %185

185:                                              ; preds = %171, %183
  %186 = getelementptr inbounds nuw i8, ptr %109, i64 16
  br label %200

187:                                              ; preds = %91
  %188 = load atomic i32, ptr @kat_gc_multi monotonic, align 4
  %189 = icmp eq i32 %188, 0
  br i1 %189, label %192, label %190

190:                                              ; preds = %187
  %191 = tail call i32 @pthread_mutex_unlock(ptr @kat_gc_mu)
  br label %192

192:                                              ; preds = %187, %190
  %193 = tail call ptr @kat_gc_malloc(i64 %7)
  %194 = icmp eq ptr %193, null
  br i1 %194, label %200, label %195

195:                                              ; preds = %192
  %196 = tail call i64 @llvm.smin.i64(i64 %59, i64 %7)
  tail call void @llvm.memcpy.p0.p0.i64(ptr align 1 %193, ptr align 1 %0, i64 %196, i1 false)
  %197 = load i64, ptr @kat_gc_strict, align 8
  %198 = icmp eq i64 %197, 0
  br i1 %198, label %200, label %199

199:                                              ; preds = %195
  tail call void @kat_gc_free(ptr %0)
  br label %200

200:                                              ; preds = %192, %199, %195, %185, %53, %56, %79, %89, %111, %119, %6, %4
  %201 = phi ptr [ %5, %4 ], [ null, %6 ], [ %193, %195 ], [ null, %56 ], [ %0, %89 ], [ %186, %185 ], [ null, %192 ], [ %193, %199 ], [ null, %53 ], [ %0, %79 ], [ null, %111 ], [ null, %119 ]
  ret ptr %201
}


declare void @llvm.memcpy.p0.p0.i64(ptr, ptr, i64, i1 immarg)

define i64 @kat_gc_live() {
  %1 = load i64, ptr @kat_gc_live_n, align 8
  ret i64 %1
}

define i64 @kat_alloc_live() {
  %1 = load i64, ptr @kat_gc_live_n, align 8
  ret i64 %1
}

define i64 @kat_gc_collections() {
  %1 = load i64, ptr @kat_gc_collections_n, align 8
  ret i64 %1
}

define double @kat_gc_pause_max_ms() {
  %1 = load double, ptr @kat_gc_pause_max, align 8
  ret double %1
}

define double @kat_gc_pause_avg_ms() {
  %1 = load i64, ptr @kat_gc_collections_n, align 8
  %2 = icmp eq i64 %1, 0
  %3 = load double, ptr @kat_gc_pause_total, align 8
  %4 = sitofp i64 %1 to double
  %5 = fdiv double %3, %4
  %6 = select i1 %2, double 0.000000e+00, double %5
  ret double %6
}

define i64 @kat_fd_track(i64 %0) {
  %2 = icmp slt i64 %0, 0
  br i1 %2, label %91, label %3

3:                                                ; preds = %1
  %4 = tail call i32 @pthread_mutex_lock(ptr @kat_fd_mu)
  %5 = load i64, ptr @kat_fd_n, align 8
  %6 = load i64, ptr @kat_fd_tombs, align 8
  %7 = add i64 %6, %5
  %8 = mul i64 %7, 10
  %9 = add i64 %8, 10
  %10 = load i64, ptr @kat_fd_cap, align 8
  %11 = mul i64 %10, 7
  %12 = icmp ugt i64 %9, %11
  br i1 %12, label %13, label %52

13:                                               ; preds = %3
  %14 = icmp eq i64 %10, 0
  %15 = shl i64 %10, 1
  %16 = select i1 %14, i64 64, i64 %15
  %17 = shl i64 %16, 3
  %18 = tail call ptr @malloc(i64 %17)
  %19 = icmp eq ptr %18, null
  br i1 %19, label %23, label %20

20:                                               ; preds = %13
  %21 = icmp eq i64 %16, 0
  br i1 %21, label %24, label %22

22:                                               ; preds = %20
  tail call void @llvm.memset.p0.i64(ptr align 8 %18, i8 -1, i64 %17, i1 false)
  br label %24

23:                                               ; preds = %13
  tail call void @abort()
  unreachable

24:                                               ; preds = %22, %20
  br i1 %14, label %50, label %25

25:                                               ; preds = %24
  %26 = load ptr, ptr @kat_fd_slots, align 8
  %27 = add i64 %16, -1
  br label %28

28:                                               ; preds = %47, %25
  %29 = phi i64 [ 0, %25 ], [ %48, %47 ]
  %30 = getelementptr inbounds nuw [8 x i8], ptr %26, i64 %29
  %31 = load i64, ptr %30, align 8
  %32 = icmp slt i64 %31, 0
  br i1 %32, label %47, label %33

33:                                               ; preds = %28
  %34 = mul i64 %31, -7046029254386353131
  %35 = add i64 %34, -7046029254386353131
  %36 = lshr i64 %35, 29
  %37 = xor i64 %36, %35
  br label %38

38:                                               ; preds = %38, %33
  %39 = phi i64 [ %37, %33 ], [ %44, %38 ]
  %40 = and i64 %39, %27
  %41 = getelementptr inbounds nuw [8 x i8], ptr %18, i64 %40
  %42 = load i64, ptr %41, align 8
  %43 = icmp sgt i64 %42, -1
  %44 = add i64 %40, 1
  br i1 %43, label %38, label %45

45:                                               ; preds = %38
  %46 = getelementptr inbounds nuw [8 x i8], ptr %18, i64 %40
  store i64 %31, ptr %46, align 8
  br label %47

47:                                               ; preds = %45, %28
  %48 = add nuw i64 %29, 1
  %49 = icmp eq i64 %48, %10
  br i1 %49, label %50, label %28

50:                                               ; preds = %47, %24
  %51 = load ptr, ptr @kat_fd_slots, align 8
  tail call void @free(ptr %51)
  store ptr %18, ptr @kat_fd_slots, align 8
  store i64 %16, ptr @kat_fd_cap, align 8
  store i64 0, ptr @kat_fd_tombs, align 8
  br label %52

52:                                               ; preds = %50, %3
  %53 = mul i64 %0, -7046029254386353131
  %54 = add i64 %53, -7046029254386353131
  %55 = lshr i64 %54, 29
  %56 = xor i64 %55, %54
  %57 = load i64, ptr @kat_fd_cap, align 8
  %58 = add i64 %57, -1
  %59 = and i64 %58, %56
  %60 = load ptr, ptr @kat_fd_slots, align 8
  %61 = getelementptr inbounds nuw [8 x i8], ptr %60, i64 %59
  %62 = load i64, ptr %61, align 8
  %63 = icmp eq i64 %62, %0
  br i1 %63, label %89, label %64

64:                                               ; preds = %52, %83
  %65 = phi i64 [ %87, %83 ], [ %62, %52 ]
  %66 = phi i64 [ %85, %83 ], [ %59, %52 ]
  %67 = phi i64 [ %71, %83 ], [ -1, %52 ]
  %68 = icmp eq i64 %65, -2
  %69 = icmp eq i64 %67, -1
  %70 = select i1 %68, i1 %69, i1 false
  %71 = select i1 %70, i64 %66, i64 %67
  %72 = icmp eq i64 %65, -1
  br i1 %72, label %73, label %83

73:                                               ; preds = %64
  %74 = icmp eq i64 %71, -1
  %75 = select i1 %74, i64 %66, i64 %71
  br i1 %74, label %79, label %76

76:                                               ; preds = %73
  %77 = load i64, ptr @kat_fd_tombs, align 8
  %78 = add i64 %77, -1
  store i64 %78, ptr @kat_fd_tombs, align 8
  br label %79

79:                                               ; preds = %76, %73
  %80 = getelementptr inbounds nuw [8 x i8], ptr %60, i64 %75
  store i64 %0, ptr %80, align 8
  %81 = load i64, ptr @kat_fd_n, align 8
  %82 = add i64 %81, 1
  store i64 %82, ptr @kat_fd_n, align 8
  br label %89

83:                                               ; preds = %64
  %84 = add i64 %66, 1
  %85 = and i64 %84, %58
  %86 = getelementptr inbounds nuw [8 x i8], ptr %60, i64 %85
  %87 = load i64, ptr %86, align 8
  %88 = icmp eq i64 %87, %0
  br i1 %88, label %89, label %64

89:                                               ; preds = %83, %52, %79
  %90 = tail call i32 @pthread_mutex_unlock(ptr @kat_fd_mu)
  br label %91

91:                                               ; preds = %1, %89
  ret i64 %0
}

define i64 @kat_fd_untrack(i64 %0) {
  %2 = tail call i32 @pthread_mutex_lock(ptr @kat_fd_mu)
  %3 = icmp sgt i64 %0, -1
  %4 = load i64, ptr @kat_fd_cap, align 8
  %5 = icmp ne i64 %4, 0
  %6 = select i1 %3, i1 %5, i1 false
  br i1 %6, label %7, label %39

7:                                                ; preds = %1
  %8 = mul i64 %0, -7046029254386353131
  %9 = add i64 %8, -7046029254386353131
  %10 = lshr i64 %9, 29
  %11 = xor i64 %10, %9
  %12 = add i64 %4, -1
  %13 = and i64 %12, %11
  %14 = load ptr, ptr @kat_fd_slots, align 8
  %15 = load i64, ptr @kat_fd_n, align 8
  %16 = load i64, ptr @kat_fd_tombs, align 8
  br label %17

17:                                               ; preds = %33, %7
  %18 = phi i64 [ %16, %7 ], [ %34, %33 ]
  %19 = phi i64 [ %15, %7 ], [ %35, %33 ]
  %20 = phi i64 [ %13, %7 ], [ %36, %33 ]
  %21 = phi i64 [ 0, %7 ], [ %37, %33 ]
  %22 = getelementptr inbounds nuw [8 x i8], ptr %14, i64 %20
  %23 = load i64, ptr %22, align 8
  %24 = icmp eq i64 %23, -1
  br i1 %24, label %33, label %25

25:                                               ; preds = %17
  %26 = icmp eq i64 %23, %0
  br i1 %26, label %27, label %30

27:                                               ; preds = %25
  store i64 -2, ptr %22, align 8
  %28 = add i64 %19, -1
  store i64 %28, ptr @kat_fd_n, align 8
  %29 = add i64 %18, 1
  store i64 %29, ptr @kat_fd_tombs, align 8
  br label %33

30:                                               ; preds = %25
  %31 = add nuw i64 %20, 1
  %32 = and i64 %31, %12
  br label %33

33:                                               ; preds = %17, %30, %27
  %34 = phi i64 [ %18, %30 ], [ %29, %27 ], [ %18, %17 ]
  %35 = phi i64 [ %19, %30 ], [ %28, %27 ], [ %19, %17 ]
  %36 = phi i64 [ %32, %30 ], [ %20, %27 ], [ %20, %17 ]
  %37 = phi i64 [ %21, %30 ], [ 1, %27 ], [ %21, %17 ]
  %38 = phi i1 [ true, %30 ], [ false, %27 ], [ false, %17 ]
  br i1 %38, label %17, label %39

39:                                               ; preds = %33, %1
  %40 = phi i64 [ 0, %1 ], [ %37, %33 ]
  %41 = tail call i32 @pthread_mutex_unlock(ptr @kat_fd_mu)
  ret i64 %40
}

define i64 @kat_fd_is_live(i64 %0) {
  %2 = tail call i32 @pthread_mutex_lock(ptr @kat_fd_mu)
  %3 = icmp sgt i64 %0, -1
  %4 = load i64, ptr @kat_fd_cap, align 8
  %5 = icmp ne i64 %4, 0
  %6 = select i1 %3, i1 %5, i1 false
  br i1 %6, label %7, label %30

7:                                                ; preds = %1
  %8 = mul i64 %0, -7046029254386353131
  %9 = add i64 %8, -7046029254386353131
  %10 = lshr i64 %9, 29
  %11 = xor i64 %10, %9
  %12 = add i64 %4, -1
  %13 = and i64 %12, %11
  %14 = load ptr, ptr @kat_fd_slots, align 8
  br label %15

15:                                               ; preds = %26, %7
  %16 = phi i64 [ %13, %7 ], [ %27, %26 ]
  %17 = phi i64 [ 0, %7 ], [ %28, %26 ]
  %18 = getelementptr inbounds nuw [8 x i8], ptr %14, i64 %16
  %19 = load i64, ptr %18, align 8
  %20 = icmp eq i64 %19, -1
  br i1 %20, label %26, label %21

21:                                               ; preds = %15
  %22 = icmp eq i64 %19, %0
  br i1 %22, label %26, label %23

23:                                               ; preds = %21
  %24 = add nuw i64 %16, 1
  %25 = and i64 %24, %12
  br label %26

26:                                               ; preds = %21, %15, %23
  %27 = phi i64 [ %25, %23 ], [ %16, %15 ], [ %16, %21 ]
  %28 = phi i64 [ %17, %23 ], [ %17, %15 ], [ 1, %21 ]
  %29 = phi i1 [ true, %23 ], [ false, %15 ], [ false, %21 ]
  br i1 %29, label %15, label %30

30:                                               ; preds = %26, %1
  %31 = phi i64 [ 0, %1 ], [ %28, %26 ]
  %32 = tail call i32 @pthread_mutex_unlock(ptr @kat_fd_mu)
  ret i64 %31
}

define i64 @kat_child_track(i64 %0) {
  %2 = icmp slt i64 %0, 1
  br i1 %2, label %89, label %3

3:                                                ; preds = %1
  %4 = tail call i32 @pthread_mutex_lock(ptr @kat_child_mu)
  %5 = load i64, ptr @kat_child_n, align 8
  %6 = load i64, ptr @kat_child_tombs, align 8
  %7 = add i64 %6, %5
  %8 = mul i64 %7, 10
  %9 = add i64 %8, 10
  %10 = load i64, ptr @kat_child_cap, align 8
  %11 = mul i64 %10, 7
  %12 = icmp ugt i64 %9, %11
  br i1 %12, label %13, label %51

13:                                               ; preds = %3
  %14 = icmp eq i64 %10, 0
  %15 = shl i64 %10, 1
  %16 = select i1 %14, i64 64, i64 %15
  %17 = shl i64 %16, 3
  %18 = tail call ptr @malloc(i64 %17)
  %19 = icmp eq ptr %18, null
  br i1 %19, label %23, label %20

20:                                               ; preds = %13
  %21 = icmp eq i64 %16, 0
  br i1 %21, label %24, label %22

22:                                               ; preds = %20
  tail call void @llvm.memset.p0.i64(ptr align 8 %18, i8 -1, i64 %17, i1 false)
  br label %24

23:                                               ; preds = %13
  tail call void @abort()
  unreachable

24:                                               ; preds = %22, %20
  br i1 %14, label %49, label %25

25:                                               ; preds = %24
  %26 = load ptr, ptr @kat_child_slots, align 8
  %27 = add i64 %16, -1
  br label %28

28:                                               ; preds = %46, %25
  %29 = phi i64 [ 0, %25 ], [ %47, %46 ]
  %30 = getelementptr inbounds nuw [8 x i8], ptr %26, i64 %29
  %31 = load i64, ptr %30, align 8
  %32 = icmp slt i64 %31, 0
  br i1 %32, label %46, label %33

33:                                               ; preds = %28
  %34 = mul i64 %31, -7046029254386353131
  %35 = lshr i64 %34, 29
  %36 = xor i64 %35, %34
  br label %37

37:                                               ; preds = %37, %33
  %38 = phi i64 [ %36, %33 ], [ %43, %37 ]
  %39 = and i64 %38, %27
  %40 = getelementptr inbounds nuw [8 x i8], ptr %18, i64 %39
  %41 = load i64, ptr %40, align 8
  %42 = icmp sgt i64 %41, -1
  %43 = add i64 %39, 1
  br i1 %42, label %37, label %44

44:                                               ; preds = %37
  %45 = getelementptr inbounds nuw [8 x i8], ptr %18, i64 %39
  store i64 %31, ptr %45, align 8
  br label %46

46:                                               ; preds = %44, %28
  %47 = add nuw i64 %29, 1
  %48 = icmp eq i64 %47, %10
  br i1 %48, label %49, label %28

49:                                               ; preds = %46, %24
  %50 = load ptr, ptr @kat_child_slots, align 8
  tail call void @free(ptr %50)
  store ptr %18, ptr @kat_child_slots, align 8
  store i64 %16, ptr @kat_child_cap, align 8
  store i64 0, ptr @kat_child_tombs, align 8
  br label %51

51:                                               ; preds = %49, %3
  %52 = mul i64 %0, -7046029254386353131
  %53 = lshr i64 %52, 29
  %54 = xor i64 %53, %52
  %55 = load i64, ptr @kat_child_cap, align 8
  %56 = add i64 %55, -1
  %57 = and i64 %56, %54
  %58 = load ptr, ptr @kat_child_slots, align 8
  %59 = getelementptr inbounds nuw [8 x i8], ptr %58, i64 %57
  %60 = load i64, ptr %59, align 8
  %61 = icmp eq i64 %60, %0
  br i1 %61, label %87, label %62

62:                                               ; preds = %51, %81
  %63 = phi i64 [ %85, %81 ], [ %60, %51 ]
  %64 = phi i64 [ %83, %81 ], [ %57, %51 ]
  %65 = phi i64 [ %69, %81 ], [ -1, %51 ]
  %66 = icmp eq i64 %63, -2
  %67 = icmp eq i64 %65, -1
  %68 = select i1 %66, i1 %67, i1 false
  %69 = select i1 %68, i64 %64, i64 %65
  %70 = icmp eq i64 %63, -1
  br i1 %70, label %71, label %81

71:                                               ; preds = %62
  %72 = icmp eq i64 %69, -1
  %73 = select i1 %72, i64 %64, i64 %69
  br i1 %72, label %77, label %74

74:                                               ; preds = %71
  %75 = load i64, ptr @kat_child_tombs, align 8
  %76 = add i64 %75, -1
  store i64 %76, ptr @kat_child_tombs, align 8
  br label %77

77:                                               ; preds = %74, %71
  %78 = getelementptr inbounds nuw [8 x i8], ptr %58, i64 %73
  store i64 %0, ptr %78, align 8
  %79 = load i64, ptr @kat_child_n, align 8
  %80 = add i64 %79, 1
  store i64 %80, ptr @kat_child_n, align 8
  br label %87

81:                                               ; preds = %62
  %82 = add i64 %64, 1
  %83 = and i64 %82, %56
  %84 = getelementptr inbounds nuw [8 x i8], ptr %58, i64 %83
  %85 = load i64, ptr %84, align 8
  %86 = icmp eq i64 %85, %0
  br i1 %86, label %87, label %62

87:                                               ; preds = %81, %51, %77
  %88 = tail call i32 @pthread_mutex_unlock(ptr @kat_child_mu)
  br label %89

89:                                               ; preds = %1, %87
  ret i64 %0
}

define i64 @kat_child_untrack(i64 %0) {
  %2 = tail call i32 @pthread_mutex_lock(ptr @kat_child_mu)
  %3 = icmp sgt i64 %0, 0
  %4 = load i64, ptr @kat_child_cap, align 8
  %5 = icmp ne i64 %4, 0
  %6 = select i1 %3, i1 %5, i1 false
  br i1 %6, label %7, label %38

7:                                                ; preds = %1
  %8 = mul i64 %0, -7046029254386353131
  %9 = lshr i64 %8, 29
  %10 = xor i64 %9, %8
  %11 = add i64 %4, -1
  %12 = and i64 %11, %10
  %13 = load ptr, ptr @kat_child_slots, align 8
  %14 = load i64, ptr @kat_child_n, align 8
  %15 = load i64, ptr @kat_child_tombs, align 8
  br label %16

16:                                               ; preds = %32, %7
  %17 = phi i64 [ %15, %7 ], [ %33, %32 ]
  %18 = phi i64 [ %14, %7 ], [ %34, %32 ]
  %19 = phi i64 [ %12, %7 ], [ %35, %32 ]
  %20 = phi i64 [ 0, %7 ], [ %36, %32 ]
  %21 = getelementptr inbounds nuw [8 x i8], ptr %13, i64 %19
  %22 = load i64, ptr %21, align 8
  %23 = icmp eq i64 %22, -1
  br i1 %23, label %32, label %24

24:                                               ; preds = %16
  %25 = icmp eq i64 %22, %0
  br i1 %25, label %26, label %29

26:                                               ; preds = %24
  store i64 -2, ptr %21, align 8
  %27 = add i64 %18, -1
  store i64 %27, ptr @kat_child_n, align 8
  %28 = add i64 %17, 1
  store i64 %28, ptr @kat_child_tombs, align 8
  br label %32

29:                                               ; preds = %24
  %30 = add nuw i64 %19, 1
  %31 = and i64 %30, %11
  br label %32

32:                                               ; preds = %16, %29, %26
  %33 = phi i64 [ %17, %29 ], [ %28, %26 ], [ %17, %16 ]
  %34 = phi i64 [ %18, %29 ], [ %27, %26 ], [ %18, %16 ]
  %35 = phi i64 [ %31, %29 ], [ %19, %26 ], [ %19, %16 ]
  %36 = phi i64 [ %20, %29 ], [ 1, %26 ], [ %20, %16 ]
  %37 = phi i1 [ true, %29 ], [ false, %26 ], [ false, %16 ]
  br i1 %37, label %16, label %38

38:                                               ; preds = %32, %1
  %39 = phi i64 [ 0, %1 ], [ %36, %32 ]
  %40 = tail call i32 @pthread_mutex_unlock(ptr @kat_child_mu)
  ret i64 %39
}

define i64 @kat_child_is_live(i64 %0) {
  %2 = tail call i32 @pthread_mutex_lock(ptr @kat_child_mu)
  %3 = icmp sgt i64 %0, 0
  %4 = load i64, ptr @kat_child_cap, align 8
  %5 = icmp ne i64 %4, 0
  %6 = select i1 %3, i1 %5, i1 false
  br i1 %6, label %7, label %29

7:                                                ; preds = %1
  %8 = mul i64 %0, -7046029254386353131
  %9 = lshr i64 %8, 29
  %10 = xor i64 %9, %8
  %11 = add i64 %4, -1
  %12 = and i64 %11, %10
  %13 = load ptr, ptr @kat_child_slots, align 8
  br label %14

14:                                               ; preds = %25, %7
  %15 = phi i64 [ %12, %7 ], [ %26, %25 ]
  %16 = phi i64 [ 0, %7 ], [ %27, %25 ]
  %17 = getelementptr inbounds nuw [8 x i8], ptr %13, i64 %15
  %18 = load i64, ptr %17, align 8
  %19 = icmp eq i64 %18, -1
  br i1 %19, label %25, label %20

20:                                               ; preds = %14
  %21 = icmp eq i64 %18, %0
  br i1 %21, label %25, label %22

22:                                               ; preds = %20
  %23 = add nuw i64 %15, 1
  %24 = and i64 %23, %11
  br label %25

25:                                               ; preds = %20, %14, %22
  %26 = phi i64 [ %24, %22 ], [ %15, %14 ], [ %15, %20 ]
  %27 = phi i64 [ %16, %22 ], [ %16, %14 ], [ 1, %20 ]
  %28 = phi i1 [ true, %22 ], [ false, %14 ], [ false, %20 ]
  br i1 %28, label %14, label %29

29:                                               ; preds = %25, %1
  %30 = phi i64 [ 0, %1 ], [ %27, %25 ]
  %31 = tail call i32 @pthread_mutex_unlock(ptr @kat_child_mu)
  ret i64 %30
}

declare i32 @sem_post(ptr noundef)

declare i32 @sem_wait(ptr noundef)

declare i32 @sigaddset(ptr noundef, i32 noundef)

declare i32 @pthread_sigmask(i32 noundef, ptr noundef, ptr noundef)



declare ptr @pthread_getspecific(i32 noundef)

declare i32 @pthread_mutex_trylock(ptr noundef)

define internal fastcc void @kat_gc_park_self() unnamed_addr {
  %1 = alloca i8, align 1
  %2 = load i1, ptr @kat_gc_tls_ready, align 4
  br i1 %2, label %3, label %6

3:                                                ; preds = %0
  %4 = load i32, ptr @kat_gc_tls_key, align 4
  %5 = call ptr @pthread_getspecific(i32 %4)
  br label %6

6:                                                ; preds = %0, %3
  %7 = phi ptr [ %5, %3 ], [ null, %0 ]
  %8 = icmp eq ptr %7, null
  br i1 %8, label %9, label %16

9:                                                ; preds = %6
  %10 = load i1, ptr @kat_gc_collecting, align 8
  br i1 %10, label %11, label %34

11:                                               ; preds = %9
  %12 = load i1, ptr @kat_gc_collecting, align 8
  br i1 %12, label %13, label %34

13:                                               ; preds = %11, %13
  %14 = call i32 @sched_yield()
  %15 = load i1, ptr @kat_gc_collecting, align 8
  br i1 %15, label %13, label %34

16:                                               ; preds = %6
  %17 = call i32 @pthread_mutex_lock(ptr @kat_gc_reg_mu)
  %18 = load i1, ptr @kat_gc_collecting, align 8
  br i1 %18, label %21, label %19

19:                                               ; preds = %16
  %20 = call i32 @pthread_mutex_unlock(ptr @kat_gc_reg_mu)
  br label %34

21:                                               ; preds = %16
  store volatile i8 0, ptr %1, align 1
  %22 = getelementptr inbounds nuw i8, ptr %7, i64 32
  store ptr %1, ptr %22, align 8
  %23 = getelementptr inbounds nuw i8, ptr %7, i64 16
  store i32 2, ptr %23, align 8
  %24 = getelementptr inbounds nuw i8, ptr %7, i64 1064
  %25 = call i32 @_setjmp(ptr %24)
  %26 = icmp eq i32 %25, 0
  %27 = load i1, ptr @kat_gc_collecting, align 8
  %28 = select i1 %26, i1 %27, i1 false
  br i1 %28, label %29, label %32

29:                                               ; preds = %21, %29
  %30 = call i32 @pthread_cond_wait(ptr @kat_gc_reg_cond, ptr @kat_gc_reg_mu)
  %31 = load i1, ptr @kat_gc_collecting, align 8
  br i1 %31, label %29, label %32

32:                                               ; preds = %29, %21
  store i32 1, ptr %23, align 8
  %33 = call i32 @pthread_mutex_unlock(ptr @kat_gc_reg_mu)
  br label %34

34:                                               ; preds = %13, %11, %9, %32, %19
  ret void
}


declare i32 @pthread_cond_timedwait(ptr noundef, ptr noundef, ptr noundef)

declare i32 @pthread_kill(i64 noundef, i32 noundef)

declare i32 @_setjmp(ptr noundef) returns_twice

define internal fastcc void @kat_gc_scan(ptr %0, ptr %1, ptr %2, ptr %3, i64 %4, ptr %5, ptr %6, i64 %7, i64 %8, ptr %9) unnamed_addr {
  %11 = ptrtoint ptr %0 to i64
  %12 = and i64 %11, -8
  %13 = ptrtoint ptr %1 to i64
  %14 = add i64 %12, 8
  %15 = icmp ugt i64 %14, %13
  br i1 %15, label %22, label %16

16:                                               ; preds = %10
  %17 = icmp eq i64 %4, 0
  %18 = icmp slt i64 %4, 4096
  %19 = icmp sgt i64 %4, 1
  %20 = add nsw i64 %4, -1
  %21 = icmp sgt i64 %4, 0
  br label %23

22:                                               ; preds = %192, %10
  ret void

23:                                               ; preds = %16, %192
  %24 = phi i64 [ %14, %16 ], [ %193, %192 ]
  %25 = phi i64 [ %12, %16 ], [ %24, %192 ]
  %26 = inttoptr i64 %25 to ptr
  %27 = load i64, ptr %26, align 1
  %28 = icmp ult i64 %27, %7
  %29 = icmp ugt i64 %27, %8
  %30 = or i1 %28, %29
  %31 = or i1 %17, %30
  br i1 %31, label %192, label %32

32:                                               ; preds = %23
  %33 = icmp ne i64 %27, 0
  %34 = load i64, ptr @kat_gc_cap, align 8
  %35 = icmp ne i64 %34, 0
  %36 = select i1 %33, i1 %35, i1 false
  br i1 %36, label %37, label %68

37:                                               ; preds = %32
  %38 = inttoptr i64 %27 to ptr
  %39 = getelementptr inbounds i8, ptr %38, i64 -16
  %40 = add nsw i64 %34, -1
  %41 = icmp sgt i64 %34, 0
  br i1 %41, label %42, label %68

42:                                               ; preds = %37
  %43 = ptrtoint ptr %39 to i64
  %44 = lshr i64 %43, 4
  %45 = mul i64 %44, -7046029254386353131
  %46 = lshr i64 %45, 32
  %47 = and i64 %40, %46
  %48 = load ptr, ptr @kat_gc_slots, align 8
  br label %52

49:                                               ; preds = %64
  %50 = add nuw nsw i64 %54, 1
  %51 = icmp eq i64 %50, %34
  br i1 %51, label %68, label %52

52:                                               ; preds = %49, %42
  %53 = phi ptr [ undef, %42 ], [ %67, %49 ]
  %54 = phi i64 [ 0, %42 ], [ %50, %49 ]
  %55 = phi i64 [ %47, %42 ], [ %65, %49 ]
  %56 = getelementptr inbounds nuw [8 x i8], ptr %48, i64 %55
  %57 = load ptr, ptr %56, align 8
  %58 = icmp eq ptr %57, null
  br i1 %58, label %64, label %59

59:                                               ; preds = %52
  %60 = icmp eq ptr %57, %39
  br i1 %60, label %64, label %61

61:                                               ; preds = %59
  %62 = add i64 %55, 1
  %63 = and i64 %62, %40
  br label %64

64:                                               ; preds = %61, %59, %52
  %65 = phi i64 [ %55, %52 ], [ %63, %61 ], [ %55, %59 ]
  %66 = phi i1 [ false, %52 ], [ true, %61 ], [ false, %59 ]
  %67 = phi ptr [ null, %52 ], [ %53, %61 ], [ %57, %59 ]
  br i1 %66, label %49, label %68

68:                                               ; preds = %64, %49, %37, %32
  %69 = phi ptr [ null, %32 ], [ null, %37 ], [ %67, %64 ], [ null, %49 ]
  %70 = icmp eq ptr %69, null
  br i1 %70, label %77, label %71

71:                                               ; preds = %68
  %72 = getelementptr inbounds nuw i8, ptr %69, i64 8
  %73 = load i64, ptr %72, align 8
  %74 = load i64, ptr @kat_gc_epoch, align 8
  %75 = icmp eq i64 %73, %74
  br i1 %75, label %192, label %76

76:                                               ; preds = %71
  store i64 %74, ptr %72, align 8
  br label %187

77:                                               ; preds = %68
  %78 = load i32, ptr %9, align 4
  %79 = add i32 %78, 7
  %80 = icmp ult i32 %79, 8
  br i1 %80, label %81, label %104

81:                                               ; preds = %77
  %82 = add nsw i32 %78, -1
  store i32 %82, ptr %9, align 4
  br i1 %21, label %83, label %192

83:                                               ; preds = %81, %101
  %84 = phi i64 [ %102, %101 ], [ 0, %81 ]
  %85 = getelementptr inbounds nuw [8 x i8], ptr %2, i64 %84
  %86 = load ptr, ptr %85, align 8
  %87 = ptrtoint ptr %86 to i64
  %88 = add i64 %87, 16
  %89 = icmp ult i64 %27, %88
  br i1 %89, label %101, label %90

90:                                               ; preds = %83
  %91 = getelementptr inbounds nuw [8 x i8], ptr %3, i64 %84
  %92 = load i64, ptr %91, align 8
  %93 = add i64 %92, %88
  %94 = icmp ugt i64 %27, %93
  br i1 %94, label %101, label %95

95:                                               ; preds = %90
  %96 = getelementptr inbounds nuw i8, ptr %86, i64 8
  %97 = load i64, ptr %96, align 8
  %98 = load i64, ptr @kat_gc_epoch, align 8
  %99 = icmp eq i64 %97, %98
  br i1 %99, label %192, label %100

100:                                              ; preds = %95
  store i64 %98, ptr %96, align 8
  br label %187

101:                                              ; preds = %90, %83
  %102 = add nuw nsw i64 %84, 1
  %103 = icmp eq i64 %102, %4
  br i1 %103, label %192, label %83

104:                                              ; preds = %77
  %105 = icmp eq i32 %78, 1
  br i1 %105, label %155, label %106

106:                                              ; preds = %104
  %107 = load i64, ptr @kat_gc_sort_aux_cap, align 8
  %108 = icmp slt i64 %107, %4
  %109 = or i1 %18, %108
  br i1 %109, label %110, label %111

110:                                              ; preds = %106
  tail call void @qsort(ptr %2, i64 %4, i64 8, ptr @kat_gc_hdr_cmp)
  br label %154

111:                                              ; preds = %106
  %112 = load ptr, ptr @kat_gc_sort_aux, align 8
  br label %113

113:                                              ; preds = %137, %111
  %114 = phi i64 [ 0, %111 ], [ %138, %137 ]
  %115 = phi ptr [ %2, %111 ], [ %116, %137 ]
  %116 = phi ptr [ %112, %111 ], [ %115, %137 ]
  tail call void @llvm.memset.p0.i64(ptr align 16 dereferenceable(262144) @kat_gc_sort_live.counts, i8 0, i64 262144, i1 false)
  br label %117

117:                                              ; preds = %117, %113
  %118 = phi i64 [ 0, %113 ], [ %127, %117 ]
  %119 = getelementptr inbounds nuw [8 x i8], ptr %115, i64 %118
  %120 = load ptr, ptr %119, align 8
  %121 = ptrtoint ptr %120 to i64
  %122 = lshr i64 %121, %114
  %123 = and i64 %122, 65535
  %124 = getelementptr inbounds nuw [4 x i8], ptr @kat_gc_sort_live.counts, i64 %123
  %125 = load i32, ptr %124, align 4
  %126 = add i32 %125, 1
  store i32 %126, ptr %124, align 4
  %127 = add nuw nsw i64 %118, 1
  %128 = icmp eq i64 %127, %4
  br i1 %128, label %129, label %117

129:                                              ; preds = %117, %129
  %130 = phi i64 [ %135, %129 ], [ 0, %117 ]
  %131 = phi i32 [ %134, %129 ], [ 0, %117 ]
  %132 = getelementptr inbounds nuw [4 x i8], ptr @kat_gc_sort_live.counts, i64 %130
  %133 = load i32, ptr %132, align 4
  store i32 %131, ptr %132, align 4
  %134 = add i32 %133, %131
  %135 = add nuw nsw i64 %130, 1
  %136 = icmp eq i64 %135, 65536
  br i1 %136, label %140, label %129

137:                                              ; preds = %140
  %138 = add nuw nsw i64 %114, 16
  %139 = icmp samesign ult i64 %114, 48
  br i1 %139, label %113, label %154

140:                                              ; preds = %129, %140
  %141 = phi i64 [ %152, %140 ], [ 0, %129 ]
  %142 = getelementptr inbounds nuw [8 x i8], ptr %115, i64 %141
  %143 = load ptr, ptr %142, align 8
  %144 = ptrtoint ptr %143 to i64
  %145 = lshr i64 %144, %114
  %146 = and i64 %145, 65535
  %147 = getelementptr inbounds nuw [4 x i8], ptr @kat_gc_sort_live.counts, i64 %146
  %148 = load i32, ptr %147, align 4
  %149 = add i32 %148, 1
  store i32 %149, ptr %147, align 4
  %150 = zext i32 %148 to i64
  %151 = getelementptr inbounds nuw [8 x i8], ptr %116, i64 %150
  store ptr %143, ptr %151, align 8
  %152 = add nuw nsw i64 %141, 1
  %153 = icmp eq i64 %152, %4
  br i1 %153, label %137, label %140

154:                                              ; preds = %137, %110
  store i32 1, ptr %9, align 4
  br label %155

155:                                              ; preds = %154, %104
  br i1 %19, label %156, label %172

156:                                              ; preds = %155, %156
  %157 = phi i64 [ %170, %156 ], [ 0, %155 ]
  %158 = phi i64 [ %169, %156 ], [ %20, %155 ]
  %159 = sub i64 %158, %157
  %160 = add i64 %159, 1
  %161 = lshr i64 %160, 1
  %162 = add nuw nsw i64 %161, %157
  %163 = getelementptr inbounds nuw [8 x i8], ptr %2, i64 %162
  %164 = load ptr, ptr %163, align 8
  %165 = ptrtoint ptr %164 to i64
  %166 = add i64 %165, 16
  %167 = icmp ugt i64 %166, %27
  %168 = add nsw i64 %162, -1
  %169 = select i1 %167, i64 %168, i64 %158
  %170 = select i1 %167, i64 %157, i64 %162
  %171 = icmp slt i64 %170, %169
  br i1 %171, label %156, label %172

172:                                              ; preds = %156, %155
  %173 = phi i64 [ 0, %155 ], [ %170, %156 ]
  %174 = getelementptr inbounds nuw [8 x i8], ptr %2, i64 %173
  %175 = load ptr, ptr %174, align 8
  %176 = ptrtoint ptr %175 to i64
  %177 = add i64 %176, 16
  %178 = load i64, ptr %175, align 8
  %179 = add i64 %177, %178
  %180 = icmp ugt i64 %27, %179
  br i1 %180, label %192, label %181

181:                                              ; preds = %172
  %182 = getelementptr inbounds nuw i8, ptr %175, i64 8
  %183 = load i64, ptr %182, align 8
  %184 = load i64, ptr @kat_gc_epoch, align 8
  %185 = icmp eq i64 %183, %184
  br i1 %185, label %192, label %186

186:                                              ; preds = %181
  store i64 %184, ptr %182, align 8
  br label %187

187:                                              ; preds = %76, %100, %186
  %188 = phi ptr [ %175, %186 ], [ %86, %100 ], [ %69, %76 ]
  %189 = load i64, ptr %6, align 8
  %190 = add nsw i64 %189, 1
  store i64 %190, ptr %6, align 8
  %191 = getelementptr inbounds [8 x i8], ptr %5, i64 %189
  store ptr %188, ptr %191, align 8
  br label %192

192:                                              ; preds = %101, %187, %181, %172, %95, %81, %71, %23
  %193 = add i64 %24, 8
  %194 = icmp ugt i64 %193, %13
  br i1 %194, label %22, label %23
}

define internal fastcc void @kat_gc_trim_heap() unnamed_addr {
  %1 = load i64, ptr @kat_gc_cap, align 8
  %2 = icmp sgt i64 %1, 16383
  br i1 %2, label %3, label %43

3:                                                ; preds = %0
  %4 = load i64, ptr @kat_gc_live_n, align 8
  %5 = shl nsw i64 %4, 3
  %6 = icmp slt i64 %5, %1
  br i1 %6, label %7, label %43

7:                                                ; preds = %3
  %8 = shl nsw i64 %4, 1
  br label %9

9:                                                ; preds = %9, %7
  %10 = phi i64 [ %12, %9 ], [ 1024, %7 ]
  %11 = icmp slt i64 %10, %8
  %12 = shl nsw i64 %10, 1
  br i1 %11, label %9, label %13

13:                                               ; preds = %9
  %14 = tail call ptr @calloc(i64 %10, i64 8)
  %15 = icmp eq ptr %14, null
  br i1 %15, label %43, label %16

16:                                               ; preds = %13
  %17 = load ptr, ptr @kat_gc_slots, align 8
  %18 = add nsw i64 %10, -1
  br label %21

19:                                               ; preds = %40
  %20 = load ptr, ptr @kat_gc_slots, align 8
  tail call void @free(ptr %20)
  store ptr %14, ptr @kat_gc_slots, align 8
  store i64 %10, ptr @kat_gc_cap, align 8
  store i64 0, ptr @kat_gc_tombs, align 8
  br label %43

21:                                               ; preds = %40, %16
  %22 = phi i64 [ 0, %16 ], [ %41, %40 ]
  %23 = getelementptr inbounds nuw [8 x i8], ptr %17, i64 %22
  %24 = load ptr, ptr %23, align 8
  %25 = icmp ult ptr %24, inttoptr (i64 2 to ptr)
  br i1 %25, label %40, label %26

26:                                               ; preds = %21
  %27 = ptrtoint ptr %24 to i64
  %28 = lshr i64 %27, 4
  %29 = mul i64 %28, -7046029254386353131
  %30 = lshr i64 %29, 32
  br label %31

31:                                               ; preds = %31, %26
  %32 = phi i64 [ %30, %26 ], [ %37, %31 ]
  %33 = and i64 %32, %18
  %34 = getelementptr inbounds nuw [8 x i8], ptr %14, i64 %33
  %35 = load ptr, ptr %34, align 8
  %36 = icmp eq ptr %35, null
  %37 = add i64 %33, 1
  br i1 %36, label %38, label %31

38:                                               ; preds = %31
  %39 = getelementptr inbounds nuw [8 x i8], ptr %14, i64 %33
  store ptr %24, ptr %39, align 8
  br label %40

40:                                               ; preds = %38, %21
  %41 = add nuw nsw i64 %22, 1
  %42 = icmp eq i64 %41, %1
  br i1 %42, label %19, label %21

43:                                               ; preds = %19, %13, %3, %0
  %44 = load i64, ptr @kat_gc_fl_bytes, align 8
  %45 = icmp sgt i64 %44, 262144
  br i1 %45, label %46, label %60

46:                                               ; preds = %43, %90
  %47 = phi i64 [ %91, %90 ], [ 0, %43 ]
  %48 = getelementptr inbounds nuw [8 x i8], ptr @kat_gc_fl, i64 %47
  %49 = load ptr, ptr %48, align 8
  %50 = load i64, ptr @kat_gc_fl_bytes, align 8
  %51 = icmp ne ptr %49, null
  %52 = icmp sgt i64 %50, 262144
  %53 = select i1 %51, i1 %52, i1 false
  br i1 %53, label %54, label %90

54:                                               ; preds = %46
  %55 = shl nuw nsw i64 %47, 4
  %56 = add nuw nsw i64 %55, 16
  %57 = load i64, ptr @kat_gc_slabs_n, align 8
  %58 = icmp sgt i64 %57, 0
  %59 = load ptr, ptr @kat_gc_slabs, align 8
  br label %63

60:                                               ; preds = %90, %43
  %61 = load i64, ptr @kat_gc_slab_bytes, align 8
  %62 = icmp sgt i64 %61, 262144
  br i1 %62, label %96, label %128

63:                                               ; preds = %54, %86
  %64 = phi ptr [ %49, %54 ], [ %67, %86 ]
  %65 = phi i64 [ %50, %54 ], [ %68, %86 ]
  %66 = load i64, ptr %64, align 8
  %67 = inttoptr i64 %66 to ptr
  store ptr %67, ptr %48, align 8
  %68 = sub nsw i64 %65, %56
  store i64 %68, ptr @kat_gc_fl_bytes, align 8
  %69 = ptrtoint ptr %64 to i64
  br i1 %58, label %73, label %85

70:                                               ; preds = %73
  %71 = add nuw nsw i64 %75, 1
  %72 = icmp eq i64 %71, %57
  br i1 %72, label %82, label %73

73:                                               ; preds = %63, %70
  %74 = phi i64 [ %81, %70 ], [ undef, %63 ]
  %75 = phi i64 [ %71, %70 ], [ 0, %63 ]
  %76 = getelementptr inbounds nuw [24 x i8], ptr %59, i64 %75
  %77 = load ptr, ptr %76, align 8
  %78 = ptrtoint ptr %77 to i64
  %79 = sub i64 %69, %78
  %80 = icmp ugt i64 %79, 65535
  %81 = select i1 %80, i64 %74, i64 %75
  br i1 %80, label %70, label %82

82:                                               ; preds = %73, %70
  %83 = phi i64 [ %81, %73 ], [ -1, %70 ]
  %84 = icmp slt i64 %83, 0
  br i1 %84, label %85, label %86

85:                                               ; preds = %63, %82
  tail call void @free(ptr %64)
  br label %86

86:                                               ; preds = %85, %82
  %87 = icmp ne i64 %66, 0
  %88 = icmp sgt i64 %68, 262144
  %89 = select i1 %87, i1 %88, i1 false
  br i1 %89, label %63, label %90

90:                                               ; preds = %86, %46
  %91 = add nuw nsw i64 %47, 1
  %92 = icmp samesign ult i64 %47, 63
  %93 = load i64, ptr @kat_gc_fl_bytes, align 8
  %94 = icmp sgt i64 %93, 262144
  %95 = select i1 %92, i1 %94, i1 false
  br i1 %95, label %46, label %60

96:                                               ; preds = %60
  tail call fastcc void @kat_gc_slab_audit()
  store i1 false, ptr @kat_gc_slab_no_recycle, align 8
  %97 = load i64, ptr @kat_gc_slabs_n, align 8
  %98 = load i64, ptr @kat_gc_slab_bytes, align 8
  %99 = icmp sgt i64 %97, 0
  %100 = icmp sgt i64 %98, 262144
  %101 = select i1 %99, i1 %100, i1 false
  br i1 %101, label %102, label %128

102:                                              ; preds = %96
  %103 = load ptr, ptr @kat_gc_slabs, align 8
  br label %104

104:                                              ; preds = %102, %115
  %105 = phi i64 [ 0, %102 ], [ %116, %115 ]
  %106 = phi i64 [ %97, %102 ], [ %112, %115 ]
  %107 = phi i64 [ %98, %102 ], [ %111, %115 ]
  %108 = getelementptr inbounds nuw [24 x i8], ptr %103, i64 %105
  %109 = getelementptr inbounds nuw i8, ptr %108, i64 16
  br label %110

110:                                              ; preds = %104, %120
  %111 = phi i64 [ %107, %104 ], [ %122, %120 ]
  %112 = phi i64 [ %106, %104 ], [ %123, %120 ]
  %113 = load i64, ptr %109, align 8
  %114 = icmp eq i64 %113, 0
  br i1 %114, label %115, label %120

115:                                              ; preds = %110
  %116 = add nuw nsw i64 %105, 1
  %117 = icmp slt i64 %116, %112
  %118 = icmp sgt i64 %111, 262144
  %119 = select i1 %117, i1 %118, i1 false
  br i1 %119, label %104, label %128

120:                                              ; preds = %110
  %121 = load ptr, ptr %108, align 8
  tail call void @free(ptr %121)
  %122 = add nsw i64 %111, -65536
  store i64 %122, ptr @kat_gc_slab_bytes, align 8
  %123 = add nsw i64 %112, -1
  store i64 %123, ptr @kat_gc_slabs_n, align 8
  %124 = getelementptr inbounds [24 x i8], ptr %103, i64 %123
  tail call void @llvm.memcpy.p0.p0.i64(ptr align 8 dereferenceable(24) %108, ptr align 8 dereferenceable(24) %124, i64 24, i1 false)
  store i64 -1, ptr @kat_gc_slab_cur, align 8
  %125 = icmp slt i64 %105, %123
  %126 = icmp sgt i64 %111, 327680
  %127 = select i1 %125, i1 %126, i1 false
  br i1 %127, label %110, label %128

128:                                              ; preds = %115, %120, %96, %60
  %129 = icmp eq ptr @malloc_trim, null
  br i1 %129, label %132, label %130

130:                                              ; preds = %128
  %131 = tail call i32 @malloc_trim(i64 0)
  br label %132

132:                                              ; preds = %130, %128
  ret void
}

declare double @llvm.fmuladd.f64(double, double, double)


define internal i32 @kat_gc_hdr_cmp(ptr %0, ptr %1) {
  %3 = load ptr, ptr %0, align 8
  %4 = load ptr, ptr %1, align 8
  %5 = icmp ugt ptr %3, %4
  %6 = zext i1 %5 to i32
  %7 = icmp ult ptr %3, %4
  %8 = sext i1 %7 to i32
  %9 = add nsw i32 %8, %6
  ret i32 %9
}

define internal fastcc void @kat_gc_slab_audit() unnamed_addr {
  %1 = load i64, ptr @kat_gc_slabs_n, align 8
  %2 = icmp sgt i64 %1, 0
  br i1 %2, label %3, label %5

3:                                                ; preds = %0
  %4 = load ptr, ptr @kat_gc_slabs, align 8
  br label %12

5:                                                ; preds = %12, %0
  %6 = load i64, ptr @kat_gc_cap, align 8
  %7 = icmp sgt i64 %6, 0
  br i1 %7, label %8, label %18

8:                                                ; preds = %5
  %9 = load ptr, ptr @kat_gc_slots, align 8
  %10 = icmp sgt i64 %1, 0
  %11 = load ptr, ptr @kat_gc_slabs, align 8
  br label %21

12:                                               ; preds = %3, %12
  %13 = phi i64 [ 0, %3 ], [ %16, %12 ]
  %14 = getelementptr inbounds nuw [24 x i8], ptr %4, i64 %13
  %15 = getelementptr inbounds nuw i8, ptr %14, i64 16
  store i64 1, ptr %15, align 8
  %16 = add nuw nsw i64 %13, 1
  %17 = icmp eq i64 %16, %1
  br i1 %17, label %5, label %12

18:                                               ; preds = %46, %5
  %19 = icmp sgt i64 %1, 0
  %20 = load ptr, ptr @kat_gc_slabs, align 8
  br label %50

21:                                               ; preds = %8, %46
  %22 = phi i64 [ 0, %8 ], [ %47, %46 ]
  %23 = getelementptr inbounds nuw [8 x i8], ptr %9, i64 %22
  %24 = load ptr, ptr %23, align 8
  %25 = ptrtoint ptr %24 to i64
  %26 = icmp ult ptr %24, inttoptr (i64 2 to ptr)
  br i1 %26, label %46, label %27

27:                                               ; preds = %21
  br i1 %10, label %31, label %40

28:                                               ; preds = %31
  %29 = add nuw nsw i64 %33, 1
  %30 = icmp eq i64 %29, %1
  br i1 %30, label %40, label %31

31:                                               ; preds = %27, %28
  %32 = phi i64 [ %39, %28 ], [ undef, %27 ]
  %33 = phi i64 [ %29, %28 ], [ 0, %27 ]
  %34 = getelementptr inbounds nuw [24 x i8], ptr %11, i64 %33
  %35 = load ptr, ptr %34, align 8
  %36 = ptrtoint ptr %35 to i64
  %37 = sub i64 %25, %36
  %38 = icmp ugt i64 %37, 65535
  %39 = select i1 %38, i64 %32, i64 %33
  br i1 %38, label %28, label %40

40:                                               ; preds = %28, %31, %27
  %41 = phi i64 [ -1, %27 ], [ %39, %31 ], [ -1, %28 ]
  %42 = icmp sgt i64 %41, -1
  br i1 %42, label %43, label %46

43:                                               ; preds = %40
  %44 = getelementptr inbounds nuw [24 x i8], ptr %11, i64 %41
  %45 = getelementptr inbounds nuw i8, ptr %44, i64 16
  store i64 0, ptr %45, align 8
  br label %46

46:                                               ; preds = %40, %43, %21
  %47 = add nuw nsw i64 %22, 1
  %48 = icmp eq i64 %47, %6
  br i1 %48, label %18, label %21

49:                                               ; preds = %55
  ret void

50:                                               ; preds = %18, %55
  %51 = phi i64 [ 0, %18 ], [ %56, %55 ]
  %52 = getelementptr inbounds nuw [8 x i8], ptr @kat_gc_fl, i64 %51
  %53 = load ptr, ptr %52, align 8
  %54 = icmp eq ptr %53, null
  br i1 %54, label %55, label %58

55:                                               ; preds = %79, %50
  %56 = add nuw nsw i64 %51, 1
  %57 = icmp eq i64 %56, 64
  br i1 %57, label %49, label %50

58:                                               ; preds = %50, %79
  %59 = phi ptr [ %81, %79 ], [ %53, %50 ]
  %60 = ptrtoint ptr %59 to i64
  br i1 %19, label %64, label %73

61:                                               ; preds = %64
  %62 = add nuw nsw i64 %66, 1
  %63 = icmp eq i64 %62, %1
  br i1 %63, label %73, label %64

64:                                               ; preds = %58, %61
  %65 = phi i64 [ %72, %61 ], [ undef, %58 ]
  %66 = phi i64 [ %62, %61 ], [ 0, %58 ]
  %67 = getelementptr inbounds nuw [24 x i8], ptr %20, i64 %66
  %68 = load ptr, ptr %67, align 8
  %69 = ptrtoint ptr %68 to i64
  %70 = sub i64 %60, %69
  %71 = icmp ugt i64 %70, 65535
  %72 = select i1 %71, i64 %65, i64 %66
  br i1 %71, label %61, label %73

73:                                               ; preds = %61, %64, %58
  %74 = phi i64 [ -1, %58 ], [ %72, %64 ], [ -1, %61 ]
  %75 = icmp sgt i64 %74, -1
  br i1 %75, label %76, label %79

76:                                               ; preds = %73
  %77 = getelementptr inbounds nuw [24 x i8], ptr %20, i64 %74
  %78 = getelementptr inbounds nuw i8, ptr %77, i64 16
  store i64 0, ptr %78, align 8
  br label %79

79:                                               ; preds = %76, %73
  %80 = load i64, ptr %59, align 8
  %81 = inttoptr i64 %80 to ptr
  %82 = icmp eq i64 %80, 0
  br i1 %82, label %55, label %58
}

declare extern_weak i32 @malloc_trim(i64 noundef)

declare ptr @calloc(i64 noundef, i64 noundef)

declare void @abort()


declare i64 @llvm.umin.i64(i64, i64)


declare i64 @llvm.smin.i64(i64, i64)
""".strip()


def emit_llvm(decls, strict, filename="<input>",
              triple="x86_64-pc-linux-gnu", sources=None):
    return LlvmGen(decls, strict, filename,
                   triple=triple, sources=sources).generate()
