# Kat 🎀

A small programming language named after Kaity. Fast like Rust/C, borrow
checker when you want it, off when you don't, syntax borrowed from
C++ / Kotlin / Go. **Gradual strictness is the pitch:** start a program
`#nonstrict` (garbage-collected, no borrow rules), then tighten it file
by file — each file you flip to `#strict` gets ownership, borrow
checking and deterministic RAII drops, and the rest keeps working.
Interop is one-way: `#nonstrict` may import `#strict`, never the
reverse, so a fully strict program pays for no runtime it didn't ask
for (see `docs/INTEROP.md`, `SPEC.md`, `INVARIANTS.md`).

**Status: working prototype — not production-ready.** The compiler
(`katc`, written in Python) has two backends: C99 transpiled and
compiled by clang/gcc (the default), and an opt-in LLVM IR backend
(`katc build file.kat --target llvm`, Linux today; macOS/Windows/WASM
LLVM targets are pointed `E_TOOLCHAIN` errors, use the C99 cross
targets there). That makes native binaries genuinely C-speed, and
WASM works via `clang --target=wasm32`. There is a package manager
(`katpkg`: registry, git and tarball dependencies, `kat.lock` pins
verified on reinstall) and traits with generic bounds. Compiled
programs are standalone native binaries (libc/libm only, no
Python/interpreter at runtime; `--static` for a fully static Linux
binary). Still open before anyone should call this production:
precise GC roots/statepoints (the collector is conservative today),
per-OS LLVM layouts, concurrent GC marking, and self-hosting the
compiler in Kat.

## Quick start

```sh
./install.sh                 # installs katc to ~/.local/bin
katc run examples/hello.kat
katc build examples/hello.kat -o hello && ./hello
katc build examples/hello.kat --target wasm -o hello.wasm
node examples/run_wasm.mjs hello.wasm
katc run examples/native.kat -- hello   # native stdlib demo
katc run examples/proof/main.kat        # 1,400+ LOC multi-file proof program
katc targets                            # cross-compile presets
katc check examples/borrow.kat
katc fmt examples/hello.kat --check   # canonical formatting
katc check examples/hello.kat --json  # machine-readable diagnostics
katc check examples/hello.kat --deny-warnings  # warnings fail (CI)
python3 -m unittest discover -s tests -v
python3 bench/bench.py                     # fib(35): Kat vs C vs Python
```

Needs: Python 3.9+ and a C compiler (clang or gcc; clang required for WASM).
Set `KAT_CC` to pick one (it may carry args, e.g. `KAT_CC="ccache clang"`; an unresolvable `KAT_CC` is an `E_TOOLCHAIN` error, never a silent fallback to another compiler). `--target c` emits portable C99 you can compile
on Linux/macOS/Windows (gcc/clang/MSVC-style toolchains) yourself.
Value options accept both spellings (`--target wasm` / `--target=wasm`, `-o hello` / `-ohello`); boolean flags take no value (`--json`, not `--json=true`).
Flags may come before or after the file; `--` before the file ends option parsing, so a file name starting with `-` works (`katc check -- -x.kat`), and for `run` a `--` after the file starts the program arguments.

## The idea

First line of every file picks the memory rules:

```kat
#strict      // borrow checker ON, no GC, deterministic
#nonstrict   // borrow checker OFF — aliasing + garbage collector,
             // type checks still on
```

That first line is Kat's signature: **you declare your memory model
up front**, per file. No silent default, no hidden collector.
Syntax is the greatest hits, minus the friction: Kotlin `val`/`var` +
string interpolation, C++-ish `fn name(a: i64) -> i64` and generics,
Go-flavoured `spawn`/`chan`/`select`, Rust move semantics — but no
semicolons, no `:=`, no `&` noise at call sites, and builtins are
camelCase (`readFile`, never `read_file`).

```kat
#strict
fn greet(name: &str) {
    println("hello {name} 🎀")
}

fn main() {
    val who = "Kaity"
    greet(who)                   // auto-borrow: who stays usable
    var total = 0
    for i in 1..=10 { total += i }
    println("sum 1..=10 = {total}")
}
```

## Language spec (v0.2)

### Types
`i64`, `f64`, `bool`, `str`, `void`, structs, enums (unit and
payload variants), fixed arrays `[T; N]`, references `&T` / `&mut T`,
generic types `Pair<A, B>`, heap collections `Vec<T>` / `Map<K, V>` /
`Chan<T>`, `Option<T>` / `Result<T, E>`, `Mutex<T>`, function types
`fn(T) -> U`, and `AtomicI64`.
`i64` widens to `f64` automatically. Traits exist
(`trait`/`impl Trait for Type` with generic bounds; builtin
`Eq`/`Ord`/`Hash`/`Clone`/`Default`/`Error`/`Iterator`/`From`/`Display` —
see the traits section below).
`void` is only a function return type — never a variable, parameter,
field, or array element. A struct may hold a later-declared struct or a
fixed array of structs (emission is dependency-ordered), and may hold a
`&Self` reference, but containing itself **by value** (directly, through
other structs, or through an array) is a compile error: infinite size.
Kat keywords (`fn`, `if`, `val`, ...) cannot be used as names; C
keywords and runtime symbols (`int`, `static`, `kat_argc`) can — codegen
mangles every user name in the emitted C.

### Declarations
```kat
val x: i64 = 5         // immutable
var y = 10             // mutable, type inferred — one declaration story
val p = Point { x: 3, y: 4 }
var xs: [i64; 5] = [10, 20, 30, 40, 50]
struct Point { x: i64, y: i64 }
enum Color { Red, Green, Blue }
val c = Color.Red
fn add(a: i64, b: i64) -> i64 { return a + b }
fn main() { ... }      // entry point, required
```
Every declaration needs an initializer — Kat has no uninitialized
values (`var s: str` is a compile error, not a garbage read).
Statements end at the newline; semicolons are accepted but the
formatter removes them. `:=` is a pointed error: use `var x = ...`
or `val x = ...`.

**Enums**: `enum Color { Red, Green }`, values written `Color.Red`.
A variant may carry one payload value —
`enum Shape { Circle(f64), Rect(f64), None }`, built
`Shape.Circle(1.5)` (several values: wrap them in a struct payload;
payloads are owned values, never references, and an enum containing
itself by value — directly or through a struct — is an infinite-size
error). Usable anywhere a type goes: variables, struct fields,
arrays, parameters, returns, `&Shape` / `&mut Shape` borrows.
Copy/move follows the payloads: unit enums and all-copy-payload
enums are copy types (a tag, plus the payload inline — no heap);
an enum carrying a `str`/struct/array payload **moves** like that
payload in `#strict` and is GC-rooted in `#nonstrict`.
`==`/`!=` compare tag then payload (deep, strings by content);
`< <= > >=` order by declaration, then by payload within a variant
(a struct/array payload has no order — that comparison is an
error). `println` / `strOf` / interpolation give `Green`,
`Circle(1.5)`, `Text("hi")` (struct/array payloads print as
`Move(...)`). It is not an integer: `Color.Red == 0` and
`Color.Red + Color.Green` are type errors, a bare `Color` says
"write a variant: Color.Red", a bare `Shape.Circle` says it carries
a payload, and an unknown variant suggests the closest name.
See `examples/enums.kat`.

**Match** works over an enum, `i64`, `bool`, or `str`
value (read, never moved; evaluated once), as a statement or as an
expression whose value is the arm that runs:

```kat
match c {
    Color.Red => println("red");
    Color.Green | Color.Blue => { println("cool"); },
}
match cmd { "go" => start(); _ => println("?"); }
val label = match c {
    Color.Red => "red",
    Color.Green | Color.Blue => "cool",
};
```

Patterns are literals (`-5`, `0x10`, `true`, `"go"`), `Enum.Variant`,
`Enum.Variant(name)` to bind a payload for the arm — or bare
`Variant` / `Variant(name)`, resolved against the matched enum
(slice 93) — and construction mirrors it: bare `Circle(2.0)`
builds one where a `Shape` is expected (slice 94) and also
with no expectation when only one enum owns the name
(`val d = Dot`, slice 103; ambiguous names point at the
qualified spelling), same as `Shape.Circle(2.0)` — (a view into the
matched value: copy payloads copy, owned payloads read in place —
moving one out is a partial-move error, and the matched variable
cannot be mutated or moved under the binding; `Enum.Variant` or
`Enum.Variant(_)` ignores the payload; bindings cannot appear in
or-patterns, and an unused binding warns like any binding),
or-patterns with `|`, and `_` (catch-all). An arm body is one statement ending `;` or a `{ }` block
(optional comma after a block). The compiler proves
**exhaustiveness**: every enum variant, both bools, or a `_` arm
(required for `i64`/`str`) — a missing case, a duplicate pattern,
and an arm after full coverage are all `E_MATCH` errors pointing at
the exact pattern, with the missing variants named. `Option` and
`Result` match too (slice 58), with bare constructor patterns:
`match o { Some(x) => ..., None => ... }`,
`match r { Ok(v) => ..., Err(e) => ... }` (qualified
`Option.Some(x)` also works; a user enum may own those names too —
`enum Shape { None, Dot }` matches bare `None =>`, slice 97) —
bindings are payload views like enum
arms, so an owned payload cannot move out in `#strict`. Expected
types flow into if/match arms and array elements (slice 59):
`val o: Option<i64> = if c { None } else { Some(1) }` and
`val xs: Vec<i64> = []` type from the annotation, and without one
arms/elements infer from each other — `[None, Some(1)]`,
`if c { Ok(1) } else { Err("x") }`, `if c { Red } else { Color.Blue }`.
One case only? `if let Some(x) = o { ... } else { ... }`,
`while let Some(v) = next() { ... }` (scrutinee re-evaluates
each iteration; `break`/`continue`/labels/`defer` keep loop
meaning), and the value form `val n = if let Some(v) = o
{ v } else { 0 }` (slice 60) -- same patterns, guards,
or-patterns and payload-view rules as match; `if let _` is an
error (it tests nothing), `while let` has no `else`, and
`let` stays an ordinary name elsewhere (`val let = true;
if let { }` still parses). An arm may
carry a **guard** (slice 57): `Shape.Circle(r) if r > 1.0 => ...`
— a `bool` expression that sees the payload binding and runs only
when the pattern matches. A guarded arm never counts toward
exhaustiveness (its guard can fail), so the same pattern may
repeat after it; the guard cannot move owned values (`E_MOVE`),
since later arms would read the moved-from value. `break`/
`continue`/`return`/`defer` work through arms, each arm is its own
scope, and a value moved in any arm counts as moved after the
match. Matching `f64` (NaN) or a struct/array is an error — match a
field, or use `if`. In expression position arms are expressions
separated by commas (a `;` or a `{ }` block arm gets a pointed
hint), every arm must yield one type (`i64` widens to `f64`,
`&mut T` downgrades to `&T`; a `void` arm is an error), the arm
value is moved out like a `return`, and a borrow yielded by an arm
holds its loan.

### Generics, Vec, Map

```kat
#strict
fn maxOf<T>(a: T, b: T) -> T { if a > b { return a } return b }
struct Pair<A, B> { first: A, second: B }

fn main() {
    println(maxOf(3, 9))              // T inferred: i64
    println(maxOf("a", "b"))          // T inferred: str
    val p = Pair { first: 41, second: "kaity" }
    var xs = []
    xs.push(1)
    xs.push(2)
    println(xs.len())
    println(xs.pop())
    for x in xs { println(x) }
    var m = [:]
    m.set("hp", 100)
    println(m.get("hp"))
    println(m.has("mp"))
    println(m.getOr("mp", 0))
    println(m.remove("hp"))
}
```

Generics are **monomorphized**: each concrete instantiation is
checked and emitted once, unused ones cost nothing. Type arguments
are inferred from arguments or written explicitly (`id<i64>(7)`,
`Pair<i64, str> { ... }`). Inference sees through constructors
(slice 61): `has(Some("x"))` infers `T = str` for
`fn has<T>(o: Option<T>)`, an argument that cannot infer alone
defers until a sibling pins it (`unwrapOr(Err("e"), 9)`,
`pick(None, 42)`), the expected return type can pin it
(`val o: Option<i64> = first([])`), and generic struct fields
infer the same way (`Box { a: None, b: 5 }`). A call nothing can
pin (`has(None)`) is a pointed `E_GENERIC` naming the parameter. Operations on a type parameter record a
requirement (ordered / equatable / printable / addable / copy) that
is verified at every instantiation with a pointed `E_GENERIC`
diagnostic — `maxOf` over a struct is an error naming the missing
capability, not a C compiler dump.

`Vec<T>`: `push pop get set len isEmpty clear sort shuffle reverse
map filter contains indexOf lastIndexOf countOf startsWith endsWith clone insert remove first last`, indexing
`xs[i]` / `xs[i] = v`, `for x in xs`. `contains`/`indexOf` need
`i64`/`f64`/`bool`/`str` elements (`indexOf` is `-1` when absent,
NaN never matches); `insert(i, v)` accepts `0..=len`, `remove(i)`
returns the element, and out-of-range `insert`/`remove`/`first`/
`last` panic (exit 101) like bad indexing.
`get`/`first`/`last` of a copy element return it; of an owned
element they return a `&elem` view tied to the Vec's loan. `Map<K, V>`
(K is `i64`/`str`/`bool`, or a struct/enum with `impl Hash` +
`impl Eq` — slice 33): `set get getOr has remove len isEmpty clear
keys values clone`, indexing reads (panic if missing) and assigns
(insert/update; the key moves in like `set`, probe keys borrow and a
fresh probe drops after the statement; probe arguments accept a
`&str` reborrow directly, slice 99 — `m.has(k)` with `k: &str`
needs no clone). Compound assignment
`m[k] op= v` (slice 55, incl. `m[k]++`) borrows the key, updates in
place, and inserts `clone(key)` from the zero value when missing —
`counts[w] += 1` over a borrowed `w` just works in `#strict`;
non-cloneable keys are a pointed `E_TYPE`. `keys()` returns a fresh owned
`Vec<K>` (str keys deep-copied, copy/plain-value keys copied; owned
keys are a pointed `E_TYPE` — collecting them would alias the entries)
and `values()` a fresh `Vec<V>` of cloned values (slice 36:
non-cloneable owned values are a pointed `E_TYPE`); both are in
unspecified hash-slot order, so `sort()` the result when order
matters. That is also how you iterate a Map:
`for k in m.keys() { ... m.get(k) ... }`. `clone()` returns a fresh
owned `Map<K, V>` independent of the source (keys/values cloned,
non-cloneable owned keys/values `E_TYPE`).
`extend(other)` merges another `Map<K, V>` in place — `other` moves
in (owned values included), duplicate keys overwrite like `set()`,
self-extend is `E_BORROW`, `var` receiver required.
`retain(|k, v| ...)` filters in place (key/value lent, any value
type; removed entries drop in `#strict`), `var` receiver required.
`any(|k, v| ...)` / `all(|k, v| ...)` / `count(|k, v| ...)` are
the read-only counterparts (same lending, any value type):
`any`/`all` short-circuit, empty Map is `any=false` / `all=true` /
`count=0`, no `var` receiver needed. `forEach(|k, v| { ... })`
runs a void block per entry for effect only (same lending).
`capacity()` is allocated table slots (`>= len`); `reserve(n)`
guarantees `n` more new keys insert without rehashing (table
grows at 70% load; tombstones reclaimed), `shrinkToFit()`
rehashes to the smallest table for `len` (empty frees it);
both need a `var` receiver.
`for k, v in m { ... }` (slice 56) iterates entries directly
(hash-slot order; `k`/`v` read-only views in `#strict`, Map
loaned for the loop, break/continue/return work).
Elements/values are owned, never references (`Vec<&str>` is an
error). In `#strict` collections move like `str`, mutating methods
need a mutable place (no `val`, no borrowed receiver; `&mut Vec<T>`
works), and views cannot outlive the collection. In `#nonstrict`
buffers are GC objects. Both work native + WASM.
See `examples/generics.kat`.

### Methods and closures

```kat
struct Point { x: i64, y: i64 }
impl Point {
    fn dist2(self) -> i64 { return self.x * self.x + self.y * self.y }
    fn moveBy(&mut self, dx: i64) { self.x += dx }
    fn origin() -> Point { return Point { x: 0, y: 0 } }
}
val add = |x: i64| x + 1
fn apply(f: fn(i64) -> i64, x: i64) -> i64 { return f(x) }
println(apply(|x| x * 2, 21))
val doubled = xs.map(|x| x * 2)
val evens = xs.filter(|x| x % 2 == 0)
val hasBig = xs.any(|x| x > 100)   // also all/count, short-circuiting
val firstBig = xs.find(|x| x > 100)  // Option<T> first match; rfind = last; position/rposition -> Option<i64>
val lo = xs.min()  // Option<T> (i64/f64/str), None when empty; also max()
val total = xs.sum()  // i64/f64, 0 when empty; product() is 1 when empty
val csv = words.join(",")  // Vec<str> -> str, one allocation
val folded = xs.fold(0, |acc, x| acc + x)  // accumulator type = init type; init moves in, owned elements lent &T
val head = xs.take(2)  // fresh Vec of first n (n clamped 0..len); drop(n) skips n; slice(lo, hi) is lo..hi, bounds clamped, hi<=lo empty; copy/str elements, str deep-copied
val part = xs[1..3]  // range-index (slice 104): xs[lo..hi]=slice, xs[lo..]=drop, xs[..hi]=take, xs[..]=clone; Vec only, bounds clamp
val run = xs.takeWhile(|x| x < 5)  // fresh Vec of leading run predicate accepts; dropWhile keeps from first reject on; predicate stops at first false; copy/str elements
xs.dedup()  // remove consecutive duplicates in place (sort() first for all); i64/f64/bool/str, needs var
xs.retain(|x| x > 0)  // in-place filter, any element type; removed dropped in #strict, needs var
xs.forEach(|x| { println(x) })  // void block per element, owned lent &T; val receiver ok
val sorted = xs.isSorted()  // non-decreasing in sort() order; i64/f64/bool/str; f64 order is total: NaN greatest (sorts last), direct < stays IEEE
val at = xs.binarySearch(2)  // Option<i64> leftmost index, None absent; Vec must be sorted
val ins = xs.partitionPoint(|x| x < 2)  // i64 first index predicate turns false, binary search (insertion point); any element type
xs.sortBy(|p| p.score)  // stable sort by key computed once per element; i64/f64/bool/str key, any element type, needs var
val best = xs.maxBy(|x| x)  // Option<T> extremum by key in one pass; minBy mirrors, first wins ties, None empty, copy/str elements
val keySum = xs.sumBy(|x| x * x)  // i64/f64 key summed in one pass, 0 empty; any element type
val keyProd = xs.productBy(|x| x + 1)  // i64/f64 key multiplied in one pass, 1 empty; any element type
val mean = xs.avg()  // Option<f64> mean of i64/f64 elements, None empty; incremental, no sum overflow
val keyMean = xs.avgBy(|x| x * x)  // Option<f64> mean of i64/f64 key, None empty; any element type
val spread = xs.variance()  // Option<f64> population variance (divide-by-n), None empty, 0.0 singleton; Welford one-pass
val sd = xs.stddev()  // Option<f64> population standard deviation, None empty
val keySd = xs.stddevBy(|x| x * x)  // Option<f64> stddev of i64/f64 key, None empty; any element type (varianceBy mirrors)
val sSpread = xs.sampleVariance()  // Option<f64> sample variance (divide by n-1), None if fewer than two; Welford one-pass
val sSd = xs.sampleStddev()  // Option<f64> sample standard deviation, None if fewer than two
val keySSd = xs.sampleStddevBy(|x| x * x)  // Option<f64> sample stddev of i64/f64 key, None if fewer than two; any element type (sampleVarianceBy mirrors)
val skew = xs.skewness()  // Option<f64> population skewness m3/m2^1.5, None empty, 0.0 singleton/constant/symmetric; one-pass Pebay moments
val keySkew = xs.skewnessBy(|x| x * x)  // Option<f64> skewness of i64/f64 key, None empty; any element type
val kurt = xs.kurtosis()  // Option<f64> excess kurtosis m4/m2^2-3, None empty, 0.0 singleton/constant; one-pass Pebay moments
val keyKurt = xs.kurtosisBy(|x| x * x)  // Option<f64> excess kurtosis of i64/f64 key, None empty; any element type
val geo = xs.geometricMean()  // Option<f64> geometric mean exp(mean(log x)), None empty, zero 0.0, negative/NaN NaN; no product overflow
val keyGeo = xs.geometricMeanBy(|x| x * x)  // Option<f64> geometric mean of i64/f64 key, None empty; any element type
val harm = xs.harmonicMean()  // Option<f64> harmonic mean n/sum(1/x), None empty, zero 0.0, NaN poisons
val keyHarm = xs.harmonicMeanBy(|x| x * x)  // Option<f64> harmonic mean of i64/f64 key, None empty; any element type
val rms = xs.rms()  // Option<f64> root mean square sqrt(mean(x^2)), None empty, singleton |x|; scaled, no square overflow
val keyRms = xs.rmsBy(|x| x * x)  // Option<f64> root mean square of i64/f64 key, None empty; any element type
val med = xs.median()  // Option<f64> median of i64/f64 elements, None empty; receiver order untouched, even count averages middles overflow-safe
val keyMed = xs.medianBy(|x| x * x)  // Option<f64> median of i64/f64 key, None empty; any element type
val p90 = xs.quantile(0.9)  // Option<f64> linear-interpolated quantile (q*(len-1)), None empty or q outside 0..=1; median() is quantile(0.5)
val keyP90 = xs.quantileBy(0.9, |x| x * x)  // Option<f64> quantile of i64/f64 key, None empty/bad q; any element type
val iqr = xs.iqr()  // Option<f64> interquartile range q3-q1, None empty, 0.0 singleton; receiver order untouched
val keyIqr = xs.iqrBy(|x| x * x)  // Option<f64> IQR of i64/f64 key, None empty; any element type
val mode = xs.mode()  // Option<f64> most frequent element, ties keep the smallest, None empty; receiver order untouched
val keyMode = xs.modeBy(|x| x * x)  // Option<f64> most frequent i64/f64 key, ties smallest, None empty; any element type
val mad = xs.mad()  // Option<f64> median absolute deviation from the median, None empty, 0.0 singleton; receiver order untouched
val keyMad = xs.madBy(|x| x * x)  // Option<f64> MAD of i64/f64 key, None empty; any element type
val range = xs.range()  // Option<f64> max - min, None empty, 0.0 singleton; receiver order untouched
val keyRange = xs.rangeBy(|x| x * x)  // Option<f64> range of i64/f64 key, None empty; any element type
val tm = xs.trimmedMean(0.1)  // Option<f64> mean after dropping floor(p*len) from each tail, None empty or p outside 0..<0.5; receiver order untouched
val keyTm = xs.trimmedMeanBy(0.1, |x| x * x)  // Option<f64> trimmed mean of i64/f64 key, None empty/bad p; any element type
val wm = xs.winsorizedMean(0.1)  // Option<f64> mean after clamping floor(p*len) values at each tail to the nearest kept value, None empty or p outside 0..<0.5; receiver order untouched
val keyWm = xs.winsorizedMeanBy(0.1, |x| x * x)  // Option<f64> winsorized mean of i64/f64 key, None empty/bad p; any element type
val cv = xs.coefficientOfVariation()  // Option<f64> population stddev / |mean| (ratio, not percent), None empty, 0.0 constant, inf zero-mean with spread
val keyCv = xs.coefficientOfVariationBy(|x| x * x)  // Option<f64> coefficient of variation of i64/f64 key, None empty; any element type
val se = xs.standardError()  // Option<f64> sample stddev / sqrt(len), None below two elements, 0.0 constant
val keySe = xs.standardErrorBy(|x| x * x)  // Option<f64> standard error of i64/f64 key, None below two elements; any element type
val mh = xs.midhinge()  // Option<f64> (Q1+Q3)/2, None empty, receiver order untouched
val keyMh = xs.midhingeBy(|x| x * x)  // Option<f64> midhinge of i64/f64 key, None empty; any element type
val tm = xs.trimean()  // Option<f64> (Q1+2*median+Q3)/4, None empty, receiver order untouched
val keyTm = xs.trimeanBy(|x| x * x)  // Option<f64> trimean of i64/f64 key, None empty; any element type
val bs = xs.bowleySkewness()  // Option<f64> ((Q3-median)-(median-Q1))/(Q3-Q1) in [-1,1], None empty or Q3==Q1, receiver order untouched
val keyBs = xs.bowleySkewnessBy(|x| x * x)  // Option<f64> Bowley skewness of i64/f64 key, None empty or Q3==Q1; any element type
val ks = xs.kellySkewness()  // Option<f64> ((P90-median)-(median-P10))/(P90-P10) in [-1,1], None empty or P90==P10, receiver order untouched
val keyKs = xs.kellySkewnessBy(|x| x * x)  // Option<f64> Kelly skewness of i64/f64 key, None empty or P90==P10; any element type
val mr = xs.midrange()  // Option<f64> min/2 + max/2, None empty, receiver order untouched
val keyMr = xs.midrangeBy(|x| x * x)  // Option<f64> midrange of i64/f64 key, None empty; any element type
val mad2 = xs.meanAbsoluteDeviation()  // Option<f64> mean |x - mean|, None empty, receiver order untouched
val keyMad2 = xs.meanAbsoluteDeviationBy(|x| x * x)  // Option<f64> mean absolute deviation of i64/f64 key, None empty; any element type
val gini = xs.giniCoefficient()  // Option<f64> Gini inequality in [0,(n-1)/n], None empty, negative NaN, receiver order untouched
val keyGini = xs.giniCoefficientBy(|x| x * x)  // Option<f64> Gini of i64/f64 key, None empty; any element type
val hhi = xs.herfindahlIndex()  // Option<f64> Herfindahl concentration (sum of squared shares) in [1/n,1], None empty, negative NaN, receiver order untouched
val keyHhi = xs.herfindahlIndexBy(|x| x * x)  // Option<f64> Herfindahl of i64/f64 key, None empty; any element type
val ent = xs.shannonEntropy()  // Option<f64> Shannon entropy -sum(p ln p) in nats, in [0,ln n], None empty, negative NaN, receiver order untouched
val keyEnt = xs.shannonEntropyBy(|x| x * x)  // Option<f64> Shannon entropy of i64/f64 key, None empty; any element type
val theil = xs.theilIndex()  // Option<f64> Theil T inequality (1/n)sum(r ln r), r=x/mean, in [0,ln n], None empty, negative NaN, receiver order untouched
val keyTheil = xs.theilIndexBy(|x| x * x)  // Option<f64> Theil T of i64/f64 key, None empty; any element type
val hoover = xs.hooverIndex()  // Option<f64> Hoover inequality 0.5*sum|x-mean|/sum, in [0,(n-1)/n], None empty, negative NaN, receiver order untouched
val keyHoover = xs.hooverIndexBy(|x| x * x)  // Option<f64> Hoover of i64/f64 key, None empty; any element type
val palma = xs.palmaRatio()  // Option<f64> Palma ratio share(top 10%)/share(bottom 40%), None empty, negative NaN, receiver order untouched
val keyPalma = xs.palmaRatioBy(|x| x * x)  // Option<f64> Palma of i64/f64 key, None empty; any element type
val atkinson = xs.atkinsonIndex()  // Option<f64> Atkinson inequality (epsilon=0.5) in [0,1], None empty, negative NaN, receiver order untouched
val keyAtkinson = xs.atkinsonIndexBy(|x| x * x)  // Option<f64> Atkinson of i64/f64 key, None empty; any element type
val quintile = xs.quintileRatio()  // Option<f64> S80/S20 quintile share ratio share(top 20%)/share(bottom 20%), None empty, negative NaN, receiver order untouched
val decile = xs.decileRatio()  // Option<f64> S90/S10 decile share ratio share(top 10%)/share(bottom 10%), None empty, negative NaN, receiver order untouched
val keyQuintile = xs.quintileRatioBy(|x| x * x)  // Option<f64> S80/S20 of i64/f64 key, None empty; any element type
val keyDecile = xs.decileRatioBy(|x| x * x)  // Option<f64> S90/S10 of i64/f64 key, None empty; any element type
val p90p10 = xs.p90p10Ratio()  // Option<f64> P90/P10 value ratio (linear interpolation), None empty, negative NaN, receiver order untouched
val keyP90p10 = xs.p90p10RatioBy(|x| x * x)  // Option<f64> P90/P10 of i64/f64 key, None empty; any element type
val quartile = xs.quartileRatio()  // Option<f64> Q3/Q1 value ratio (linear interpolation), None empty, negative NaN, receiver order untouched
val keyQuartile = xs.quartileRatioBy(|x| x * x)  // Option<f64> Q3/Q1 of i64/f64 key, None empty; any element type
val idr = xs.interdecileRange()  // Option<f64> P90-P10 (linear interpolation), None empty, receiver order untouched
val keyIdr = xs.interdecileRangeBy(|x| x * x)  // Option<f64> P90-P10 of i64/f64 key, None empty; any element type
val qdisp = xs.quartileDispersion()  // Option<f64> (Q3-Q1)/(Q3+Q1), None empty or Q3+Q1==0, receiver order untouched
val keyQdisp = xs.quartileDispersionBy(|x| x * x)  // Option<f64> (Q3-Q1)/(Q3+Q1) of i64/f64 key; any element type
val qdev = xs.quartileDeviation()  // Option<f64> (Q3-Q1)/2 semi-interquartile range, None empty, receiver order untouched
val keyQdev = xs.quartileDeviationBy(|x| x * x)  // Option<f64> (Q3-Q1)/2 of i64/f64 key; any element type
val ddisp = xs.decileDispersion()  // Option<f64> (P90-P10)/(P90+P10), None empty or P90+P10==0, receiver order untouched
val keyDdisp = xs.decileDispersionBy(|x| x * x)  // Option<f64> (P90-P10)/(P90+P10) of i64/f64 key; any element type
val ddev = xs.decileDeviation()  // Option<f64> (P90-P10)/2 semi-interdecile range, None empty, receiver order untouched
val keyDdev = xs.decileDeviationBy(|x| x * x)  // Option<f64> (P90-P10)/2 of i64/f64 key; any element type
val mdec = xs.middecile()  // Option<f64> (P10+P90)/2 middecile, None empty, receiver order untouched
val keyMdec = xs.middecileBy(|x| x * x)  // Option<f64> (P10+P90)/2 of i64/f64 key; any element type
val mqui = xs.midquintile()  // Option<f64> (P20+P80)/2 midquintile, None empty, receiver order untouched
val keyMqui = xs.midquintileBy(|x| x * x)  // Option<f64> (P20+P80)/2 of i64/f64 key; any element type
val qdev = xs.quintileDeviation()  // Option<f64> (P80-P20)/2 semi-interquintile range, None empty, receiver order untouched
val keyQdev = xs.quintileDeviationBy(|x| x * x)  // Option<f64> (P80-P20)/2 of i64/f64 key; any element type
val qndisp = xs.quintileDispersion()  // Option<f64> (P80-P20)/(P80+P20) quintile coefficient of dispersion, None empty or P80+P20==0, receiver order untouched
val keyQndisp = xs.quintileDispersionBy(|x| x * x)  // Option<f64> (P80-P20)/(P80+P20) of i64/f64 key; any element type
val iqrange = xs.interquintileRange()  // Option<f64> P80-P20 interquintile range, None empty, receiver order untouched
val keyIqrange = xs.interquintileRangeBy(|x| x * x)  // Option<f64> P80-P20 of i64/f64 key; any element type
val iprange = xs.interpercentileRange()  // Option<f64> P95-P5 interpercentile range, None empty, receiver order untouched
val keyIprange = xs.interpercentileRangeBy(|x| x * x)  // Option<f64> P95-P5 of i64/f64 key; any element type
val pdev = xs.percentileDeviation()  // Option<f64> (P95-P5)/2 semi-interpercentile range, None empty, receiver order untouched
val keyPdev = xs.percentileDeviationBy(|x| x * x)  // Option<f64> (P95-P5)/2 of i64/f64 key; any element type
val pdisp = xs.percentileDispersion()  // Option<f64> (P95-P5)/(P95+P5), None empty or P95+P5==0, receiver order untouched
val keyPdisp = xs.percentileDispersionBy(|x| x * x)  // Option<f64> (P95-P5)/(P95+P5) of i64/f64 key; any element type
val mperc = xs.midpercentile()  // Option<f64> (P5+P95)/2 midpercentile, None empty, receiver order untouched
val keyMperc = xs.midpercentileBy(|x| x * x)  // Option<f64> (P5+P95)/2 of i64/f64 key; any element type
val pratio = xs.percentileRatio()  // Option<f64> P95/P5 value ratio, None empty, receiver order untouched
val keyPratio = xs.percentileRatioBy(|x| x * x)  // Option<f64> P95/P5 value ratio of i64/f64 key; any element type
val oratio = xs.octileRatio()  // Option<f64> P87.5/P12.5 value ratio, None empty, receiver order untouched
val keyOratio = xs.octileRatioBy(|x| x * x)  // Option<f64> P87.5/P12.5 value ratio of i64/f64 key; any element type
val sratio = xs.sextileRatio()  // Option<f64> P83.333/P16.667 value ratio, None empty, receiver order untouched
val keySratio = xs.sextileRatioBy(|x| x * x)  // Option<f64> P83.333/P16.667 value ratio of i64/f64 key; any element type
val sepratio = xs.septileRatio()  // Option<f64> P85.714/P14.286 value ratio, None empty, receiver order untouched
val keySepratio = xs.septileRatioBy(|x| x * x)  // Option<f64> P85.714/P14.286 value ratio of i64/f64 key; any element type
val nratio = xs.nonileRatio()  // Option<f64> P88.889/P11.111 value ratio, None empty, receiver order untouched
val keyNratio = xs.nonileRatioBy(|x| x * x)  // Option<f64> P88.889/P11.111 value ratio of i64/f64 key; any element type
xs.swap(0, 2)  // exchange two elements in place, any element type; out-of-bounds panics, needs var
xs.extend(ys)  // append all of ys; ys moves in, any element type, needs var
xs.truncate(2)  // keep first n in place, tail dropped; n clamped 0..len, any element type, needs var
xs.resize(5, 0)  // grow/shrink to exactly n in place; new slots filled with copies of the value (str deep-copied, value borrowed); n<0 empties; copy/str elements, needs var
xs.fill(0)  // replace every element in place with copies of the value (str deep-copied, old dropped); length unchanged, empty no-op; copy/str elements, needs var
println(xs.capacity())  // allocated slots (>= len)
xs.reserve(64)  // room for 64 more without reallocating; n<=0 no-op, any element type, needs var
xs.shrinkToFit()  // release spare capacity (cap == len; empty frees buffer); any element type, needs var
val gone = xs.swapRemove(0)  // O(1) remove: last element fills the hole, order not kept; any element type, needs var
xs.rotateLeft(1)  // rotate in place, n wraps modulo len (negative = other way); rotateRight(n) mirrors; any element type, needs var
val lastAt = xs.lastIndexOf(2)  // last matching index, -1 absent; i64/f64/bool/str (indexOf is first match)
val twos = xs.countOf(2)  // how many elements equal 2, 0 absent; same element restriction
val twos2 = xs.count(2)  // value form: count/find/rfind/position/rposition take a value (== match) or a closure
val firstTwo = xs.find(2)  // Option<i64>, first equal element; position(2) is Option<i64> index, rfind/rposition scan from the end
val isPre = xs.startsWith([1, 2])  // prefix test vs Vec<T>, borrowed not moved; empty true, longer false; endsWith mirrors
val copy = xs.clone()  // fresh owned Vec<T>, independent of xs; elements clone (str deep-copied, owned via impl Clone)
val arr: [i64; 3] = [10, 20, 20]  // fixed arrays read/search like Vec (slice 111)
val has20 = arr.contains(20)  // also indexOf/lastIndexOf/countOf/count/find/rfind/position/rposition
val head = arr.first()  // last()/get(i) mirror; isEmpty() is always false ([T; 0] cannot be declared)
val arrMin = arr.min()  // Option<i64>; max/sum/product/avg mirror Vec exactly (slice 113)
```

`impl Type { ... }` works for structs, enums, and generic types
(`impl Pair<A, B>`). `self` auto-borrows (`&Type`), `&mut self`
mutates (mutable place required), `move self` consumes, no `self`
is an associated function called as `Point.origin()`.
Closures `|x| expr` / `|x, y| { ... }` capture copy values by copy
and owned values by immutable borrow in `#strict` (the loan is
tracked; returning a closure that borrows a local is an error);
`move |x| expr` captures owned values by move. Function type is
`fn(T) -> U`. Closures can be stored, passed, returned (move
captures), and called through fields.

### Modules / imports

```kat
#strict
import "lib/shapes.kat";   // path relative to this file
fn main() { println(manhattan(&p)); }
```

`import "path.kat";` pulls another file's fn/struct/enum declarations
into the program, transitively. `import "path.kat": name, other`
brings only the listed names in flat (the rest stay namespaced),
and `import "path.kat" as lib` qualifies access as `lib.name`,
including construction: `lib.Point(1, 2)`, `lib.Shape.Circle(1.5)`,
`lib.Point.origin()`, and qualified types (`Vec<lib.Point>`).
Visibility: a file that declares any `pub` decl is a module with a
public surface — its non-`pub` declarations are private to that
file however they are reached (`E_VIS` at the use site, including
field/method access on an inferred private value, which stays an
opaque handle). A file with no `pub` at all keeps the legacy flat
rule (everything visible), so existing packages keep working.
Per-field `pub` and `pub` methods work the same way per type:
marking any field/method `pub` keeps the rest private to the file
(`E_VIS` on cross-file read/write/construct/call); marking none
keeps the legacy follow-the-type rule.
Duplicate definitions across files are the usual duplicate-decl
error, pointed at the second definition's file.
Diamond imports are included once; cycles and missing files are
`E_IMPORT` at the import statement, with the cycle chain or the
looked-for path in the message. Interop is **one-way** (gradual
strictness): a `#nonstrict` file may import `#strict` files — start
loose, tighten file by file — but a `#strict` file importing a
`#nonstrict` file is `E_IMPORT`, since that would pull a hidden GC
into a zero-runtime program. A file with no directive inherits its
importer's mode, and each function is checked under its own file's
directive. See `docs/INTEROP.md`. Diagnostics —
errors and warnings, human and `--json` — point at the file and local
line they came from. `katc fmt` formats one file and never resolves
its imports. Still roadmap: namespaces as the only import form
(flat import is the migration path) and a package manager.

### Control flow
`if / else if / else` — also as an expression yielding a value:
`val label = if n < 0 { "neg" } else if n == 0 { "zero" } else
{ "pos" };`. The `else` is required, branches are single
expressions (statements belong in an if statement), both branches
yield one type (`i64` widens to `f64`, `&mut T` downgrades to
`&T`), the condition runs once, only the taken branch runs, and
move/loan rules match a match expression: a value moved in either
branch counts as moved after, a yielded borrow holds its loan.
Missing-else, non-bool condition, void/statement/empty branch, and
branch type mismatch are pointed errors in if terms.
`while`, `for i in a..b` (exclusive) and
`a..=b` (inclusive), array iteration `for x in xs` and
`for i, x in xs` (index + element), `match` (above),
`break`, `continue`, `return`. A loop may carry a label —
`outer: for i in 0..10 { ... }` — and `break outer` /
`continue outer` then target that loop from nested loops
(continue still runs the target loop's increment/condition;
defers in every scope jumped over run, innermost first).
An unknown or duplicated label is a pointed `E_CONTROL` error
naming the active labels; a label cannot be broken to from
inside a closure.
Conditions must be `bool` — no truthy integers. Newlines end statements.
`//` and `/* */` comments.

`defer <call-or-assign>;` schedules cleanup for when the enclosing
scope exits — fallthrough, `return`, `break`, and `continue` all run
it, innermost scope first, last-in-first-out within a scope (so a
defer in a loop body runs every iteration). The return value is
computed before defers run. Reads are by reference: the deferred
statement sees values as they are at scope exit, not at the `defer`
line. In `#strict`, an owned variable a defer reads is pinned for
the rest of the scope — moving it before scope exit is `E_MOVE` —
but it stays readable meanwhile, since the defer has not run yet.
Defers do not run on `exit()` or a runtime panic. See
`examples/defer.kat`.

```kat
var xs: [i64; 3] = [10, 20, 30];
for x in xs { println(x); }
for i, x in xs { println("{i}: {x}"); }
```

The iterable is evaluated once and iterated in place (no array copy;
a literal/call result is stored once). `x` is immutable: copy types
copy, owned elements (`str`, structs, arrays) are read-only views in
`#strict` — moving `x` out is a partial move (`E_MOVE`), and the
source array is borrowed for the loop, so the body cannot mutate,
move, or `&mut`-borrow it. `#nonstrict` aliases freely. Strings are
not iterable (byte-indexed; use `charCount`/`codepointAt`).

### Threads and channels

Go-easy multithreading, Kat-flavoured:

```kat
#strict
fn worker(ch: Chan<i64>, n: i64) { ch.send(n * n) }

fn main() {
    val ch = chan<i64>()            // unbuffered rendezvous
    spawn worker(ch, 7)             // new OS thread
    println(ch.recv())              // 49
    val results = chan<i64>(16)     // buffered
    val msgs = chan<str>(4)
    spawn {
        msgs.send("hello")
        msgs.close()
    }
    for m in msgs { println(m) }    // until closed
    select {
        v = results.recv() => println(v),
        _ = timeout(50) => println("timed out"),
    }
    var xs = []
    xs.push(1)
    xs.push(2)
    val out = chan<i64>(8)
    parallel for x in xs { out.send(x * x) }
    out.close()
    var total = 0
    for v in out { total += v }
    println(total)
    val counter = atomicI64(0)      // AtomicI64: get/set/add/sub/swap
    val flag = atomicBool(false)    // AtomicBool: get/set/swap (test-and-set)
    println(counter.add(42))
    println(flag.swap(true))        // false: first claim wins
}
```

`spawn expr` / `spawn { ... }` runs on a new OS thread (pthread;
Windows thread API; WASM runs it inline — buffered channels work,
an unbuffered rendezvous that would block panics honestly).
Spawned closures capture by **move**; channels
(`Chan<T>` is a copyable handle: `send recv close len isEmpty`,
iterate until closed) are the safe sharing path. `Send`/`Sync`
are derived auto traits enforced in both modes (`E_THREAD`): a
value crossing to another thread — channel element, mutex
payload, spawn capture, parallel-for element — must be `Send`,
and anything workers share must be `Sync`. Borrows are never
`Send` (Kat has no lifetimes), `Vec<i64>` is both, `fn` values
are `Send` but not `Sync`, and generic helpers state it as a
bound: `fn drain<T: Send>(c: Chan<T>)`. `parallel for`
runs one thread per element and joins before the statement
ends, so its body may capture `Sync` values as shared
read-only borrows — a `Vec`/`Map`/struct table every worker
reads, copy values, channels, mutexes. The shared binding
cannot be mutated or moved out of the body, and the lender
is mutable again after the join. `select` waits on channel receives
with an optional `timeout(ms)` arm. Threads are detached — join
through channels; `main` returning can end workers. `spawn` / `parallel for` work in `#nonstrict` too: the Purr
Collector is thread-safe (generational + incremental
mark-sweep, precise shadow-stack roots per thread + bounded
conservative stack scan,
safepoints at allocation and statement boundaries), so threaded code
lives in a `#strict` file that `#nonstrict` code may import and
call. See `examples/threads.kat`.

### Expressions
`+ - * / %`, bitwise `& | ^ << >>` and unary `~` (i64 only),
comparisons, `&& || !`, unary `-`, field access `p.x`,
indexing `xs[i]`, calls, string concatenation with `+` (and `s += t`),
string equality with `==`, struct/array **deep value equality**
with `==`/`!=` (fieldwise/elementwise, strings by content, like Go;
comparing reads, never moves; a type containing a reference anywhere
has no value equality — compare its fields instead, since pointee
comparison could chase a `&Self` cycle), and byte-wise lexicographic
ordering with
`< <= > >=` (like Rust/Go: unsigned UTF-8 bytes, so `"Z" < "a"` and a
prefix sorts before its extension; `bool` orders too,
`false < true`, slice 48), interpolation `"{expr}"`
(i64/f64/bool/str; a literal brace is `\{`/`\}` -- also
`\x7b`/`\u007b` -- or doubled `{{`/`}}`, so JSON text like
`"\{\"hits\": {n}\}"` needs no workaround; or a raw string
`r#"{"hits": 3}"#` / `r"C:\path"` with no escapes and no
interpolation at all, slice 80).
Precedence is Go-style: `& << >>` bind with `*`, `| ^` bind with `+`,
so `a & b == c` is `(a & b) == c` — C's `&`-below-`==` trap does not
exist. Compound forms `&= |= ^= <<= >>=` work like `+=`;
`%=` is i64-only like binary `%` (an `f64` `%=` is pointed
`E_TYPE`, slice 48 — it used to ICE the C99 backend while
LLVM ran `frem`).
`x++` / `x--` step a numeric place (variable, field, element, `&mut`
write-through) by one, Go-style: postfix statements only, no value —
`println(i++)` and prefix `++i` are pointed parse errors, and the
borrow/`val` rules are exactly `x += 1`'s. (So `a--b` lexes as
`a--` then `b`; write `a - -b` for subtract-a-negative.)
Evaluation order is defined where it is observable in statements:
an assignment evaluates its target place (index expression and bounds
check included) before its right-hand side, `for` bounds evaluate
`lo` before `hi`, and `&&`/`||` short-circuit. Order of call
arguments is left to right (parameter order for named arguments;
collection builtin methods still keep C order) and binary operand
order is unspecified — don't rely on side effects there.
Builtins: `print`, `println`, `len` (str/array), `sqrt`, `abs`, `strOf`,
`floor`/`ceil`/`round`/`trunc` (numeric → `f64`; `round` is
half-away-from-zero on every target, not banker's), `toI64`
(`f64` → `i64`, saturating like Rust `as`: NaN is 0, out-of-range
clamps to `INT64_MIN`/`MAX`, otherwise truncates toward zero),
`toF64` (explicit widening), and `min`/`max` (two numbers, `f64` if
either side is `f64`, NaN propagates). These are pure math, so they
work identically on native and WASM — no OS stub.
`swap(a, b)` exchanges two mutable places of the same type (Rust
`mem::swap`): `swap(xs[i], xs[j])`, `swap(p.x, q.x)`, `swap(p, q)`.
It is how owned values reorder in `#strict` — reading `xs[j]` into a
temporary would be a partial move. Both places follow assignment
rules (no `val`, no swapping while borrowed, `&mut` places write
through); swapping a type that contains a borrow is rejected in
`#strict` because swap cannot track the lender scope.
`assert(cond)` / `assert(cond, "msg")` and `panic("msg")` are the
failure builtins: a failed assert prints
`kat: panic: <file>:<line>: assertion failed: msg` to stderr
and exits 101 (traps on WASM, like division by zero); `panic`
prints `kat: panic: <file>:<line>: msg` the same way. The assert message is only
evaluated when the condition fails, so
`assert(n > 0, "got {n}")` costs nothing on the happy path.
Neither returns: `fn f() -> i64 { panic("x"); }` needs no `return`
(and `exit(1);` ends a path the same way), statements after them
get the unreachable-code warning, and defers do not run.
Long flat chains are fine (generated/AI-written code): a 2000-term
`x + x + ...`, `&&`/`||`/`==` chain, f64 sum, or string concat
compiles and runs — codegen flattens them to flat C (nested helper
calls that deep crash clang itself), constant i64 arithmetic folds
at compile time (panic cases like `1 / 0` still panic at runtime,
never fold), and a long string concat is a single allocation.
Genuinely absurd nesting (100k parentheses) is a clean `E_PARSE`
diagnostic, not a compiler crash. Unclosed strings/comments point
at the opener; `katc fmt --check file.kat` (flags before the file)
works.
The source may be `-` for stdin (`generate | katc check - --json`;
imports resolve relative to the working directory, `build -`
needs `-o`, `fmt --write -` is refused since it cannot write
back). Pipelines behave: `katc fmt f.kat | head` dies quietly on SIGPIPE
(no traceback), and `katc run` dies by the same signal as the
program when it is killed by one.

**Literals.** Integers: decimal, `0xFF` hex, `0b1010` binary, `0o17`
octal, with `_` between digits (`1_000_000`, `0xFF_FF`). Leading zeros
are still decimal (`010` is ten — no legacy C octal). Floats: `1.5`,
`1e3`, `1.5e-2`, underscores likewise. Malformed numbers (`0b2`,
`1__000`, `1e`) are `E_LITERAL` errors pointing at the whole literal,
not a parse error about the next token. String escapes: `\n \t \r \0
\\ \" \'`, `\xHH`, `\uXXXX`, `\u{1F380}`; an unknown escape (`\q`) is a
compile error, never silently dropped.

**Defined arithmetic, checked indexing.** `i64` `+ - *` and unary `-`
wrap modulo 2⁶⁴ (no signed-overflow UB); bitwise ops work on the
two's-complement bits, `<<` wraps, `>>` is arithmetic, and a shift
count outside `0..=63` panics the same way; `/` and `%` by zero — and
`INT64_MIN / -1` — panic with a message and exit code 101 (trap on
WASM) instead of crashing. Array indexing is bounds-checked the same
way (`kat: panic: index 5 out of bounds for array of length 3`).
`f64` keeps IEEE semantics (`1.0 / 0.0` is `inf`). Integer/float
literals that don't fit `i64`/`f64`, and array sizes outside
1..=16777216, are compile errors (`E_LITERAL`) pointing at the literal;
`-9223372036854775808` is accepted as `INT64_MIN`. Compound assignment
never narrows (`x += 1.5` on an `i64` is a type error).

### Ownership & borrowing (#strict)
- **Copy types** (`i64`, `f64`, `bool`, unit/all-copy-payload enums,
  `&T` references, `Chan`/`Mutex`/`AtomicI64`/`AtomicBool` handles) copy on
  assignment. **`&mut T` moves** — aliasing a mutable borrow is
  rejected wherever `#strict` rules apply; binding, passing, or
  returning a `&mut` consumes the source binding.
- **Owned types** (`str`, structs, arrays, enums carrying an owned
  payload) **move** on assignment,
  pass-by-value, and return. Using a moved value is a compile error.
  Reassigning a `var` reinitializes it.
- `&x` borrows immutably; `&mut x` borrows mutably (`var` only).
  Function parameters declare which they take: `fn f(s: &str)` borrows,
  `fn f(s: str)` consumes. Call sites **auto-borrow**: `greet(who)`
  passes `&who` for you (explicit `&who` still accepted). Only
  temporaries auto-borrow too: `show(Point { x: 1, y: 2 })`,
  `area(Shape.Dot)`, `show(makePoint())` spill to a statement
  temp dropped at the semicolon — but a borrow carried out of
  the call cannot be stored past the statement (`val q =
  id(makeStr())` is a pointed `E_BORROW`; bind a `val` first).
  `&mut` stays explicit at the call site — mutation is visible:
  `bump(&mut n)`, and `bump(n)` is a pointed error.
- While a mutable borrow lives, the owner cannot be used or moved.
  While any borrow lives, the owner cannot be moved, mutably borrowed,
  or assigned — including its fields and elements (`p.x = ...` while
  `&p` lives is an error). Writing through a borrow needs `&mut`:
  `r.x = ...` where `r: &P` is an error, `r: &mut P` is fine. Assigning
  a value to a `&mut T` place writes through to the owner
  (`fn bump(s: &mut str) { s = s + "!"; }`, `r += 1`, `p.r += 1` for a
  `&mut` field); assigning a `&mut T` rebinds the reference and needs
  a `var` binding. Compound assignment through an immutable `&T` is
  an error in #strict. A borrow lives until the end of the scope of the
  variable holding it (lexical, conservative — simpler than Rust's NLL).
- Moving an outer owned value inside a loop is an error (it would move
  again next iteration).
- `val` cannot be reassigned, including its fields/elements.
- Branch merging is conservative: moved in either branch = moved after.
- No partial moves: consuming an owned field/element (`eat(p.name)`,
  `eat(xs[0])`) is a compile error in #strict — move the whole value,
  read the field without consuming it, or use #nonstrict.
- A borrow hidden inside a struct/array (or handed back by a call)
  carries its lender with it: returning `Box { r: &local }`, assigning
  it to a variable that outlives the lender, or mutating the lender
  while the aggregate lives are all compile errors, including when
  the assignment happens inside a branch or loop. Call results are
  assumed to possibly return their borrow arguments, so this is
  conservative. Assigning into a temporary (`make().x = 2`,
  `[1, 2][0] = 9`) is an `E_ASSIGN` error — bind a `var` first;
  writing through a `&mut` temporary (`get(&mut p).x = 9`) is fine,
  through an immutable borrow anywhere in the place chain is not.

This is a real checker over the AST, but it is **not** Rust's borrow
checker: no lifetimes in signatures, no reborrowing chains, no
partial moves, borrows only of whole variables. `#nonstrict` skips all
of it; type errors are still errors.

### RAII drop, Option/Result/?, Mutex

In an all-`#strict` binary owned values are freed deterministically
at scope exit — strings, `Vec`, `Map`, structs, arrays, payload
enums, `Option`/`Result` payloads, closure environments — on every
exit path (fallthrough, `return`, `break`, `continue`, `defer`, `?`
early return), LIFO, with drop flags tracking conditional moves.
Overwriting a `var` drops the old value; self-assignment is safe.
`allocLive() -> i64` reports live registered allocations, so leak
freedom is observable (shared handles like `Mutex` stay live while
reachable, so a program holding one ends above `0`). In a
mixed program (any `#nonstrict` file) the GC owns allocations at
the boundary and drop glue is disabled, so a value handed to
`#nonstrict` code is never freed under it.

`Option<T>` / `Result<T, E>` + `?` work identically in both modes:

```kat
#strict
fn parseAge(s: str) -> Result<i64, str> {
    if len(s) == 0 { return Err("empty") }
    return Ok(len(s))
}
fn doubleAge(s: str) -> Result<i64, str> {
    val age = parseAge(s)?       // ? returns Err early, cleanup runs
    return Ok(age * 2)
}
fn main() {
    println(doubleAge("kaity").unwrapOr(-1))   // 10
    println(doubleAge("").isErr())             // true
    val m = mutex<i64>(0)
    m.lock { data => data += 41 }              // scoped lock, &mut i64
    println(m.lock { data => data })           // 41; unlocks every exit
    println(allocLive())                       // 2: the live Mutex handle
}
```

Combinators today: `isSome` / `isNone` / `isOk` / `isErr` /
`isSomeAnd(|v| bool)` / `isOkAnd(|v| bool)` / `isErrAnd(|e| bool)`
(variant tests borrow the receiver; predicate payload lent as `&T`) /
`unwrap` / `expect("msg")` / `unwrapOr(default)` / `map(|v| ...)` /
`unwrapOrElse(|| ...)` (lazy; on `Result` the closure gets the
error) / `mapErr(|e| ...)` / `andThen(|v| ...)` (same family,
`Result` keeps its error type) / `okOr(err)` / `okOrElse(|| err)`
(Option → Result) / `withContext("msg")` (Result<T, str> only) /
`filter(|v| bool)` (Option only; owned payload lent as `&T`,
rejected payload dropped) / `ok()` / `err()` (Result → Option,
dropping the other side) / `flatten()` (nested same family only:
`Option<Option<T>>` → `Option<T>`, `Result<Result<T,E>,E>` →
`Result<T,E>`) / `inspect(|v| ...)` (both; side-effect tap on
`Some`/`Ok`, payload lent as `&T`, closure returns `void`,
receiver passes through) / `inspectErr(|e| ...)` (Result;
same tap on `Err`).
`?` needs the enclosing function to return a matching
`Option`/`Result`; for `Result` the error type must match or
convert via `impl From<Inner> for Outer { fn from(value: Inner)
-> Outer }` (slice 30, both backends, Err path only, several
sources per target; explicit `Outer.from(x)` with one impl),
else `E_TRY` with the impl to add in the hint. Generic impls
(slice 39) declare parameters by use on either side —
`impl From<Wrap<T>> for MyErr`, `impl From<T> for Wrap<T>` — and
`?` matches by unification, monomorphizing per error-type pair;
overlapping impls are `E_REDECLARE`, a typo'd source name stays
`E_NAME` (never a blanket conversion).
`impl Display for T` drives `println`/`print`/`strOf`/
interpolation (slice 31; overrides enum variant names), and
`impl Error for E { fn message(self) -> str }` is what a
fallible `main` prints as `error: <message>` on `Err` (its Ok
is the exit code, so only `i64`/`bool`/`f64` Ok type-checks --
`str`/aggregate Ok is `E_MAIN` on both backends, slice 49;
an `f64` Ok converts like `toI64` -- NaN exits 0, +inf/1e30
exit 255, -inf exit 0, slice 50); an
optional `fn source(self) -> Option<str>` adds the cause
chain (`caused by: <source>` under it, slice 35, both
backends) and defaults to `None` when the impl omits it, so
`e.source()` and `T: Error` bounds work either way.
`impl Eq for T { fn eq(self, other: &T) -> bool }` drives
`==`/`!=` and `Vec.contains`/`indexOf`/`dedup`/`startsWith`
(slice 32, overriding structural equality, nested too);
`impl Ord for T { fn cmp(self, other: &T) -> i64 }` drives
`< <= > >=` and `Vec.sort`/`isSorted`/`binarySearch`
(`sort` is not stable; `sortBy` is). Trait signatures are
exact (slice 38): a by-value/`&mut`/wrong-typed `other`, a
wrong parameter type in a user trait, or a generic method
inside a trait impl is a pointed `E_TRAIT` naming the
expected parameter type, never a backend ICE.
`impl Hash for T { fn hash(self) -> i64 }` + `impl Eq for T` make
`T` a `Map` key (slice 33, both backends, generic structs and
`<K: Hash + Eq>` included; the user hash is splitmix-mixed so small
hashes still spread, equal keys must hash equal).
`impl Iterator<Item> for T { fn next(&mut self) -> Option<Item> }`
makes `for x in it` / `for i, x in it` drive `next()` until
`None` (slice 34, both backends, generic structs included);
the iterator is a `var`/`&mut`/fresh temporary, elements are
owned per iteration like Chan recv.
`impl Clone for T { fn clone(self) -> T }` (slice 36, both
backends) makes owned values cloneable: `x.clone()` on any
cloneable receiver, `Vec.clone/take/drop/slice` and
`Map.clone/keys/values` over owned elements (nested
containers/`Option`/arrays clone recursively; copy/`str`/
plain-value elements clone as before, anything else is
`E_TYPE` naming the impl to add). `<T: Clone>` is satisfied
by every cloneable type (slice 37: `dup(41)`, `dup("hi")`,
`dup(vec)` work; the clone lowers to the impl or the
builtin clone per concrete type); a bare `x.clone()` on a
type parameter records a clone requirement instead.
`impl Default for T { fn default() -> T }` plus builtin
defaults (`0`/`0.0`/`false`/`""`/empty `Vec`/`Map`/`None`)
drive `T.default()` inside generics, `i64.default()`-style
builtin defaults, and `Option`/`Result.unwrapOrDefault()`
— the default is built only on `None`/`Err`, and the `Err`
payload drops. Structs/enums are never auto-defaulted or
auto-cloned: the impl is the contract. LLVM also gained
`Vec.take/drop/slice`, which it was missing.
Staged, not implemented:
traits/`pub` (in progress). `Mutex<T>` locking is scoped —
`m.lock { data => ... }` lends `&mut T` and unlocks on every exit;
there are no guard structs to forget. `RwLock<T>` (`rwlock<T>(v)`)
is the same shape: `m.read { data => ... }` lends `&T`,
`m.write { data => ... }` lends `&mut T`.

Closures come in three kinds: plain `fn(T) -> U` copies (refcounted
env, storable/returnable); a borrow-capture closure (`fnborrow` in
diagnostics) is local-only and cannot escape its captures' scope —
except a literal handed to a synchronous builtin consumer
(`m.lock { ... }`, `ys.map(|x| ...)`, combinators), which runs it
before returning and never stores it, so borrow captures are fine
there; a `move |x| ...` closure (`fnmove`) captures by move, is
call-once, and never copies — `spawn` requires one.

### Garbage collection (#nonstrict)
`#nonstrict` is garbage-collected: alias freely, use-after-"move" is
fine, unreachable heap strings are reclaimed automatically. `#strict`
has **no GC** — ownership rules above, deterministic RAII drops,
zero collector overhead, and zero GC symbols in an all-`#strict`
binary.

- Heap objects are strings (concat / interpolation / `strOf` /
  stdlib results). Literals, structs, arrays are values, not heap
  objects; struct/array fields holding strings are roots.
- Native: generational + incremental mark-sweep (the Purr
  Collector). Young objects bump-allocate from per-thread TLAB
  chunks or per-thread size-class free lists — no global lock on
  the allocation fast path. Minor collections mark only the
  nursery (default 256 KiB, `KAT_GC_THRESHOLD` env) from precise
  shadow roots + a bounded conservative stack/register scan for
  temporaries + dirty cards (card-table remembered set; write
  barrier only in `#nonstrict` codegen). Minor survivors tenure
  in place to the old generation; major marking runs in bounded
  stop-the-world slices with a Dijkstra insertion barrier, then
  incremental sweeping. Objects never move (borrow/interior
  pointers exist), so promotion is tenure-in-place, not copying.
  A stale pointer-shaped word may retain garbage briefly; a live
  string is never freed.
- WASM: same generational collector over a chunk arena in linear
  memory, precise shadow-stack roots (WASM locals aren't in
  linear memory, so conservative scanning can't work there).
- Builtins (#nonstrict only; compile error `E_GC` in #strict):
  `gcCollect() -> i64` freed count, `gcLive() -> i64` tracked heap
  objects, `gcCollections() -> i64`, `gcPauseMaxMs() -> f64` and
  `gcPauseAvgMs() -> f64` pause times (native; 0 on WASM).
  Heap objects include strings, Vec/Map buffers, and closure
  environments. See `examples/gc.kat`:
  200k churn iterations, live set stays in single digits.

`bench/gc_bench.py`, 300k string-churn iterations, best of 3:

```
nonstrict (GC)      106.3 ms   peak RSS     9.0 MiB
strict (no GC)       92.9 ms   peak RSS    29.2 MiB
```

GC costs ~14% on pure churn and bounds memory; strict is faster and
frees deterministically via RAII (that bench predates drop glue, so
its strict RSS is an upper bound, not current). Pick per file —
that's the point.

**The Purr Collector** (landed): bump-pointer nursery (the
kittens) with per-thread TLABs, tenure-in-place promotion to the
old generation (the house cats), card-table remembered set,
precise shadow-stack roots, incremental major marking in bounded
slices, write barriers only in `#nonstrict`. Honest limits: major
marking is incremental, not concurrent (payload words are plain
C fields; a concurrent marker would race mutator stores), and
pause maxima on a contended machine are dominated by waiting for
threads to park. Measured on the 8-thread allocation stress
(8 workers x 50k iterations of Vec/Map/string churn, this VM):
wall 2.7-2.9s vs 3.6s for the previous stop-the-world
collector, average pause 1.4ms vs 8.0-9.3ms, typical max pause
17ms vs 60ms (park-wait outliers happen on this shared VM in
both). With a forced 64 KiB nursery: average pause 0.53-0.57ms
vs 0.84-0.92ms. GC roadmap round (16-byte packed header with
NO_SCAN leaf bit for strings/scalar buffers, out-of-band alloc
bitmap for interior-pointer resolution, O(1) size-class table,
batched per-thread live counts, conditional card writes,
adaptive nursery, single-pass chunk recycle, segment->chunk
registry for large buffers): same stress wall ~1.2-1.5s and
average pause ~0.8-1.0ms in interleaved runs vs 2.6-2.9s /
1.34-1.42ms before (shared-VM load moves both; pause maxima
remain park-wait dominated). `KAT_GC_STRESS=1` collects at
nearly every allocation as a root-precision torture mode.
Concurrent marking remains roadmap, honestly: payload scanning
is conservative (no precise type maps yet), so a marker thread
would race plain scalar/pointer field stores -- precise maps +
atomic pointer stores are the prerequisite, in that order. Old-generation garbage is bounded by the major
threshold (~2 MiB), so the tracked live count between majors
includes floating garbage the old collector would have swept
sooner — memory bound, not leak (`gcCollect()` returns it to
single digits on the churn example). Roadmap: concurrent marking, per-thread nurseries
with copying evacuation.

### Native stdlib builtins
Flat builtin names (no namespaces yet); real OS calls in the generated C
runtime (POSIX + Win32/Winsock conditional code), safe stubs on WASM.
See `examples/native.kat`. The pure string helpers also work as methods
— `s.trim().toUpper()`, `s.contains(x)`, `s.split(",")`, `s.lines()`,
`s.isEmpty()`, `s.len()` are
sugar for the free calls, receiver borrowed, never moved — while
file/env/process builtins stay free functions (`s.readFile()` is an
error that lists the real str methods).

| area | builtins |
|---|---|
| args/env/process | `argCount() arg(i) envGet envHas envSet cwd() pid() osName() exit(code) exec(cmd)->i64` (`exec` returns the child's exit code — signal death is `128+signum`, `-1` if the shell cannot spawn) |
| files/stdio | `readFile writeFile appendFile fileExists deleteFile readLine() eprint eprintln` (missing file reads as `""`, writes return `bool`) |
| time/random | `nowMs() monotonicMs() sleepMs(ms) randomI64(lo,hi)` |
| strings | `contains startsWith endsWith indexOf(s,sub) replace(s,from,to) repeat(s,n) substring(s,start,len) toUpper toLower trim parseI64 parseF64 charCount(s) codepointAt(s,byte_i) isEmpty(s) lines(s)->Vec<str>` (`lines` splits at `\n`/`\r\n`, no trailing empty line, `""` has zero lines) |
| TCP | `tcpConnect(host,port) tcpListen(port) tcpAccept(fd) tcpPort(fd) tcpSend(fd,msg) tcpRecv(fd,max) tcpClose(fd)` — handles are `i64`, `-1` on error |
| UDP | `udpBind(port) udpConnect(host,port) udpSendTo(fd,host,port,msg) udpRecvFrom(fd,max) udpFromHost() udpFromPort() bufUdpSendTo(fd,buf,n,host,port) bufUdpRecv(fd,buf) fdClose(fd)` — datagrams, same `i64` fd handles; `udpConnect` is a connected socket so `tcpSend`/`tcpRecv`/`bufSend`/`bufRecv` work on it; `udpFromHost`/`udpFromPort` read the last datagram's sender (`""`/`-1` before any) |
| binary buffers | `bufNew(cap) bufFree bufCap bufGet bufSet bufRecv(fd,buf) bufSend(fd,buf,n) bufSendPart(fd,buf,off,n)` — binary-safe (NUL bytes ok), manually freed, bypass GC |
| fd events | `fdPoll(a,b,ms) fdPoll2(a,b,wmask,ms) fdNb(fd,on) fdNodelay(fd) fdShutdown(fd,how)` — poll masks documented in katc.py |
| processes | `fork() spawn(cmd) waitPid killPid reap() sigIgnore(sig) rssKb()` — POSIX; fork/spawn stubbed on Windows/WASM |
| terminal/GUI | `termRaw(on) termKey(ms) termCols() termRows()`; `guiOpen(w,h,title) guiRect guiText guiClear guiFlush guiEvent(ms) guiMouseX/y guiWidth/height guiClose` — X11 via dlopen on Linux, stub elsewhere |
| misc | `chr(codepoint) byteAt(s,i)` |
| batteries | `input(prompt) args() -> Vec<str> split(s,sep) -> Vec<str> join(xs,sep) padStart padEnd pi() eConst() tau() dateStr(ms) timeStr(ms) sleep(ms)` |
| threads | `chan<T>(cap?) atomicI64(v) atomicBool(v)` + `spawn` / `select` / `parallel for` (above) |
| GC (#nonstrict) | `gcCollect() gcLive() gcCollections() gcPauseMaxMs() gcPauseAvgMs()` |

Builtins are **camelCase**, always: `readFile`, `tcpListen`,
`strOf`. The old snake_case spellings are not aliases — they get a
pointed diagnostic (`did you mean readFile? builtins are camelCase
in Kat`). JSON and HTTP live in packages (`jsonGetStr`, `httpGet`,
...), not builtins — see ECOSYSTEM.md. Keywords, the whole set:
`fn val var if else for while match enum struct impl spawn chan
select defer return break continue import extern true false`
(plus `in`, `move`, `parallel` in statement position).

**Strings are UTF-8, byte-indexed.** `len`, `byteAt`, and `substring`
count bytes, but no stdlib call splits a UTF-8 sequence: `substring`
snaps its range inward to character boundaries (a partial leading or
trailing character is dropped, never half-emitted). `chr(cp)` encodes a
Unicode scalar value as UTF-8 (`chr(0x1F380)` is `"🎀"`); negative,
surrogate, `> U+10FFFF`, and `0` give `""` (str is NUL-terminated — raw
bytes go through `buf_*`). `charCount(s)` counts codepoints and
`codepointAt(s, byte_i)` decodes the codepoint at a byte index (`-1`
inside a sequence, invalid, or out of bounds). `toUpper`/`toLower`
cover ASCII, Latin-1, Greek, and Cyrillic — not full Unicode case
mapping (no `ß`→`SS`). `indexOf(s, sub)` returns the byte index of
the first match or `-1` (empty `sub` matches at 0); `replace` swaps
every non-overlapping occurrence in one allocation (empty `from` is
an unchanged copy); `repeat(s, n)` is one allocation, `n <= 0` gives
`""`. Oversized `replace`/`repeat` results panic (exit 101) instead
of overflowing — both work on WASM too, being pure string helpers.


### Errors, --json, and formatter (humans + AI)
Every error points at the exact span — `file:line:column`, the source
line, the offending text underlined — with expected/got and a fix hint:

```
error[E_TYPE]: 'n' declared i64 but given str
  --> prog.kat:3:18
 3 |     val n: i64 = "nope";
   |                  ^^^^^^
   = expected: i64
   = got:      str
   = hint: change the initializer to i64, or declare 'n' as str
```

`--json` on `check`/`build`/`run`/`fmt` emits the same diagnostic on
stdout for editors and AI tools (exit code still non-zero):
`{"ok": false, "file": ..., "diagnostics": [{"severity", "code",
"message", "file", "line", "column", "end_line", "end_column",
"expected", "got", "hint", "source_line"}]}`. Codes are stable
(`E_TYPE`, `E_MOVE`, `E_BORROW`, `E_NAME`, `E_PARSE`, `E_TRY`,
`E_THREAD`, `E_IMPORT`, `E_GENERIC`, `E_FFI`, `E_GC`,
`E_ICE_CODEGEN` for a katc codegen bug — never a raw C error;
full table in `SPEC.md` §10); unknown
names suggest the closest declared name ("did you mean 'count'?").

`katc fmt file.kat` prints canonical formatting (4-space indent, one
statement per line, comments preserved, idempotent); `--write`
rewrites in place, `--check` exits 1 if it would change anything.
All examples are kept `fmt`-clean.

**For AI tools/agents:** syntax is deliberately predictable — one
directive line, newline-terminated statements, trailing commas allowed everywhere,
no implicit conversions except `i64 -> f64`, no truthy values. Loop:
`katc check file.kat --json` → fix by `code`/`hint` at
`line`/`column` → `katc fmt file.kat --write` → `katc run file.kat`.
Diagnostics are single-error (first failure wins), codes stable.

**Warnings** are the non-fatal half: `W_UNUSED` (variable / parameter /
loop variable never read — a plain assignment is a write, not a read),
`W_UNREACHABLE` (statement after `return`/`break`/`continue` in the
same block, once per dead run), `W_UNUSED_FN` (fn unreachable from
`main`, self-recursion included), `W_MUST_USE` (a `Result`/`Option`
used as a bare statement — handle it with `?`/`match`/`unwrapOr`, or
bind it to `_` to say you meant to ignore it), and
`W_UNNECESSARY_VAR` (a `var` that is never assigned, incremented,
mutated through a method, swapped, or lent as `&mut` — declare it
`val`). Same pointed span + hint format,
printed to stderr by `check`/`build`/`run`; in `--json` they ride in
`diagnostics` with `"severity": "warning"` and `ok` stays true.
Prefix a name with `_` (`val _ok: bool = send_line(...);`) to mark it
deliberately unused. `--deny-warnings` on `check`/`build`/`run` makes
warnings fail the command — the CI gate. All examples and kattunnel
are kept warning-clean.

### Targets
| target | how | notes |
|---|---|---|
| native | transpile → C99 → clang/gcc `-O3` | host OS; libc/libm only, no Python at runtime; `--static` available |
| linux / linux-arm64 | clang `--target=x86_64/aarch64-unknown-linux-gnu` | needs matching sysroot for arm64 |
| macos / macos-arm64 | clang `--target=x86_64/aarch64-apple-darwin` | needs macOS SDK/sysroot |
| windows / windows-arm64 | clang `--target=x86_64-pc-windows-gnu` / `aarch64-pc-windows-msvc`, links `ws2_32`, adds `.exe` | needs mingw/MSVC sysroot |
| wasm | clang `--target=wasm32 -nostdlib` | exports `main` + memory, imports `env.kat_write(ptr,len)` for output; 1 MiB heap, size-class free lists; GC in #nonstrict |
| c | `--target c` | portable C99 source out |
| llvm / llvm-linux / llvm-linux-arm64 | LLVM IR → clang `-O3` | opt-in slices 1-88 (below); `--emit-llvm file.ll` writes the IR; arm64 needs an aarch64 sysroot to link (missing one is pointed `E_TOOLCHAIN`); llvm-macos/windows/wasm not yet — use the C99 cross targets |

`--link`/`KAT_LINK`/`--static` only apply to targets that link a
native binary; combining them with `--target c|wasm` is a pointed
`E_TOOLCHAIN`, never a silent drop.

**LLVM backend (slices 1-88).** `katc build file.kat --target llvm`
emits textual LLVM IR (`llvm_backend.py`, same checked front end)
and compiles it with clang; `--emit-llvm file.ll` writes the IR.
Covered: functions/recursion, i64/f64/bool/str, arithmetic with
the C runtime's panic guards, if/while/for-range,
break/continue, string concat/interpolation,
print/println, `len`/`strOf`/`toI64`/`toF64`/`abs`/`min`/`max`,
scalar math, `swap(a, b)` place exchange (slice 27),
`assert`/`panic`/`exit`, `&scalar` borrows (real
pointers — `&mut` writes reach the caller), if-expressions, and
structs: literals/constructor sugar, nested structs, field
read/write/`+=`/`++` through places, by-value params/returns,
`&struct`/`&mut struct`, impl methods (borrow/mut/move self,
associated fns), deep `==`/`!=`, and Vec<T> (slice 3):
literals/`Vec.new()`, push/pop/get/set/first/last/insert/
remove/swapRemove/extend/clone/clear/truncate/reserve/
shrinkToFit/capacity, sort/reverse/swap, contains/indexOf/
lastIndexOf/countOf, sum/product, `Vec<str>.join`, indexing
(read/write/`+=`/`++`, field-of-element), for-in (value and
index+value), `&Vec`/`&mut Vec` and by-value params/returns,
Vec struct fields, deep `==`/`!=`, C-matching bounds/empty
panics, and fixed arrays `[T; N]` (slice 4): literals (typed or
inferred), indexing read/write/`+=`/`++` through places (locals,
`&array`/`&mut array`, struct fields, nested arrays, temporaries
like `make()[i]`), by-value params/returns, array struct fields,
`Vec<[T; N]>`, `len()`/`a.len()` (compile-time N, argument runs exactly once, slice 52; fresh-temp spills in conditional/repeated contexts evaluate in place, slice 53),
for-in (value and index+value), read/search methods
(isEmpty/first/last/get/contains/indexOf/lastIndexOf/countOf/
count/find/rfind/position/rposition, slice 111; aggregates
min/max/sum/product/avg, slice 113; predicate any/all/
forEach and count/find/rfind/position/rposition(|x| ...),
slice 114; order isSorted/binarySearch/reverse/swap,
slice 115; transform map/filter/fold/partitionPoint to a
fresh Vec / moved accumulator, slice 116; takeWhile/
dropWhile/minBy/maxBy/sumBy mirror Vec, slice 118;
productBy/avgBy mirror Vec, slice 120),
deep `==`/`!=`, C-matching
out-of-bounds panic, and Option<T>/Result<T, E> (slice 5):
Some/None/Ok/Err, isSome/isNone/isOk/isErr, unwrap/expect
(C panic messages), unwrapOr/okOr/ok()/err()/flatten/
withContext, the `?` operator, `else` fallback/`else fail`/
diverging-block/`else err -> ...` forms, deep `==`/`!=`,
ordering (Some < None, Ok < Err, then payload), printing
(`Some(1)`, `Err("bad")`), Option/Result struct fields,
Vec<Option<T>> elements, `&Option`/`&mut Option` params, and
Vec.min()/max() returning Option<T>. Eagerness matches C
(unwrapOr and plain `else` fallback run either way;
expect/okOr/withContext arguments are lazy). Result values
carry both payload slots in IR (no union yet — wider than C,
semantics identical), and Map<K, V> (slice 6; K is
i64/str/bool or a Hash+Eq struct/enum since slice 33, V any
slice 1-5 type incl. structs, Vec,
arrays, Option/Result, nested Map): IR `{ptr, i64, i64, i64}`
(entries/len/cap/filled) with per-instantiation entry types
and slot/grow/set/get/remove/clear helpers mirroring the C
open-addressing table exactly — same FNV-1a/splitmix64 hash,
linear probing, tombstones, growth at load > 0.7 from cap 16
doubling, so `keys()`/`values()` slot order matches C.
`Map.new()`/`mapNew<K, V>()`, set/get/getOr/has/remove/len/
isEmpty/clear/keys/values/clone/extend/capacity/reserve/
shrinkToFit, `len(map)`, indexing
read (missing key panics `Map key not found`, exit 101) and
assign (insert/update), field-of-value places (`m[k].field`),
`&Map`/`&mut Map` and by-value params/returns, Map struct
fields, `Vec<Map>`/`Option<Map>` elements. get/getOr of an
owned V return a `&V` view into the entry (copy V by value),
keys/values/clone clone keys/values (slice 36), extend moves
the other map in (duplicates overwrite) — all like C.
`&T`-returning functions and `&T` struct fields/array
elements are real pointers too, and enums + match (slice 7):
unit enums are a bare i64 tag like C, payload enums a named
IR type `{i64, slots}` (one slot per payload variant, no
union yet), variant construction (qualified + contextual),
match statement/expression over enum/i64/bool/str with
or-patterns, `_` and payload bindings aliasing the payload
slot (scrutinee once, never moved), deep `==`/`!=`, ordering
(tag, then payload), printing (`Circle(2.0)`), enum struct
fields, `Vec<Enum>`/`Option<Enum>`/Map values, impl methods.
Extern FFI fns declare + call their C symbol (`--link` works;
symbols the runtime already declares convert through it),
and defer + labeled break/continue (slice 8): deferred
call/assignment runs LIFO at scope exit on fallthrough,
return (value computed first), break/continue (labeled
exits run every defer they jump over), and the early
returns inside `?` / `else fail`; reads are by reference
against the scopes where the defer was written, like C,
and a `&T` in value position dereferences like C
(`println(m.get(k))`, `peek(&b) + 1`), and closures
(slice 9): `{fn, env}` values like C, expression/block/
nested literals, named fns as values, captures exactly as
the checker rules them (copy by value, owned by borrow —
mutations through either side visible, `str` borrow holds
the pointer — `move |...|` owned by value), plain
`fn(T) -> U` stored in struct fields/Vec/Map/Option/
Result/array elements and passed/returned, calls through
locals/fields/indexes/temporaries. Consumers: Vec.map/
filter/fold/any/all/count/find/rfind/position/rposition/
partitionPoint/retain/takeWhile/dropWhile/forEach/
sortBy/minBy/maxBy/sumBy/productBy, Option/Result map/
mapErr/andThen/filter/isSomeAnd/isOkAnd/isErrAnd/
unwrapOrElse/okOrElse/inspect/inspectErr, Map.retain/
any/all/count/forEach — receiver then closure evaluated
first, element/key/value lending and short-circuiting
like C. Buffers, entries, payloads and closure
environments leak like this backend's strings (no drop/
refcount yet, never double-freed).
Generics (slice 10) monomorphize exactly like C: generic
fns, impl methods on generic structs, and trait-bound calls
(`v.show()` where `v: T: Show`, `display()` on scalars)
clone per concrete type-argument set, transitively;
generic structs register per instantiation (`Pair<i64,str>`)
with substituted fields — literals, fields, deep `==`,
Vec/Map/Option/enum-payload/array elements. Unused generic
fns emit nothing.
Mutex/RwLock scoped locks + AtomicI64/AtomicBool
(slice 11): handles are bare pointers like C, payload
behind a real pthread mutex/rwlock; lock/read/write
evaluate receiver then closure, lend `&mut T`/`&T`,
copy the payload out under the lock (`str` deep-copied),
then unlock; atomics are seq_cst load/store/atomicrmw
(add/sub return the new value, swap the old). Handles
work as params/returns, struct fields, Vec/Map/Option
elements and captures.
Threads (slice 12): `spawn` (block/fn-call/closure-call,
move captures), `Chan<T>` handles (`chan<T>()` rendezvous,
`chan<T>(n)` buffered, `Chan.new()`; send/recv/close/len/
isEmpty + `len(chan)`), for-in draining (index+value too),
`select` (recv arms + one timeout arm, 1ms poll like C),
`parallel for` over Vec/`[T; N]` joined on a done channel.
Channel runtime mirrors C's KatChan (pthread mutex +
condvars, ring buffer); send/recv/close panics carry the
C messages, exit 101. Payloads any slice 1-11 type.
Handles/buffers/spawn envs leak like the rest of this
backend (no drop/GC yet -- never dangling).
Native stdlib core (slice 13): args (`argCount`/`arg`/
`args()`), env (`envGet` Option/`envHas`/`envSet`),
`cwd`/`pid`/`osName`/`exec` (signal = 128+N like C), file
IO (`readFile`/`writeFile`/`appendFile`/`fileExists`/
`deleteFile`/`readLine`/`input`), time (`nowMs`/
`monotonicMs`/`sleepMs`/`dateStr`/`timeStr`), `randomI64`,
string helpers (`contains`/`startsWith`/`endsWith`/
`substring` UTF-8-snapping/`toUpper`/`toLower` incl.
Latin-1/Greek/Cyrillic/`trim`/`indexOf`/`replace`/`repeat`
with C oversize panics/`parseI64` saturating/`parseF64`/
`padStart`/`padEnd`/`chr`/`byteAt`/`charCount`/
`codepointAt`), `pi`/`eConst`/`tau`, `split`/`join` —
semantics mirror the C runtime exactly, so `examples/
native.kat` and `examples/raytrace.kat` now build and run
byte-identical to C. Allocas hoist to the entry block
(loop-body allocas grew the stack per iteration).
TCP/buf/fd/process/term (slice 14):
`tcpConnect` (getaddrinfo loop)/`tcpListen`/`tcpAccept`/
`tcpPort`/`tcpSend`/`tcpRecv`/`tcpClose`, binary buffers
(`bufNew`/`bufFree`/`bufCap`/`bufGet`/`bufSet`/`bufRecv`/
`bufSend`/`bufSendPart` -2 would-block/`bufLoadFile`/
`bufSaveFile`, zlib compress/decompress via dlopen like
C), `fdPoll`/`fdPoll2` masks, `fdNb`/`fdNodelay`/
`fdShutdown`, `fork`/`spawn`/`waitPid`/`killPid`/`reap`/
`sigIgnore`/`rssKb`, `termRaw`/`termKey`/`termCols`/
`termRows` — `kat_os_*` semantics mirrored exactly, so
`examples/defer.kat` and kattunnel-shaped code run on
this backend (x86_64 Linux constants/layouts like
slices 11-12; cross targets must revisit).
GUI + HTTPS (slice 15, the last native family):
`guiOpen`/`guiClose`/`guiClear`/`guiRect`/`guiText`/
`guiFlush`/`guiEvent`/`guiMouseX`/`guiMouseY`/`guiWidth`/
`guiHeight` (X11 via dlopen, headless `guiOpen` is false
and the rest no-op/0 like C) and `httpsRequest` (OpenSSL
via dlopen, cert + hostname verification on, SNI, `""` on
any failure) — `kattunnel.kat` itself now builds whole on
this backend.
Cross targets (slice 16, Linux/glibc family):
`--target llvm-linux` / `llvm-linux-arm64` stamp that
triple into the IR and link via clang `--target=...`
(no `-march=native`); the ARM64 IR compiles to an ARM64
object, and linking needs the matching sysroot — missing
one is pointed `E_TOOLCHAIN`, never an ICE, and
`--emit-llvm` still writes the IR. `llvm-macos`/
`llvm-windows`/`llvm-wasm` are pointed errors for now
(the IR runtime's pthread/termios/socket layouts and
libc names are glibc-shaped); use the C99 cross targets
for those OSes.
Fallible functions (slice 17): `fn f() ! E` and
`fn f() -> T ! E`, bare `return`/fallthrough as Ok(zero)
like C, `return x` wrapping Ok, impl methods and generic
clones, and a Result-returning main — Err prints
`error: <msg>` (str/Error/AnyError) or `error` to stderr
and exits 1, Ok exits with `(int)Ok` for i64/bool/f64
(other Ok types are pointed; C ICEs or truncates a
pointer there). `examples/syntax.kat` now builds whole
on this backend.
Vec statistics (slice 18): the whole plain + `*By` family
(avg/variance/.../nonileRatio, avgBy/.../nonileRatioBy)
collects f64 keys in receiver order and runs one runtime
dispatch in `llvm_stats.c` (compiled at link time),
mirroring C's
formulas, NaN/inf poisoning and None conditions exactly;
sorted-family `*By` closures never run when len/q already
fails, like C.
GC + alloc tracking (slice 19): all heap allocations are
tracked and `#nonstrict` runs a conservative mark-sweep
collector (main-thread stack + callee-saved registers +
heap contents as roots; not precise statepoints, so stale
words may retain garbage a cycle, but nothing reachable is
freed). `gcCollect`/`gcLive`/`gcCollections`/`gcPause*`
report real numbers (counts differ from C; `gc.kat` LLVM
~965/≤3/586 vs C 2742/4/40). Collection is thread-safe
stop-the-world (slice 23): spawned threads register before
running user code, the collector SIGUSR1-stops and scans
every other thread's stack + registers, then sweeps;
`SIGUSR1` is reserved in `#nonstrict` (`sigIgnore(10)`
no-ops) and FFI-created threads are not scanned.
Drop glue (slice 20): `#strict` owned locals/params drop
at scope exit on every path (return/break/continue/`?`),
live flags track conditional moves, assignment/Map-set
overwrite drops the old value, and `allocLive()` returns
to baseline for bound values like C; the free is
registry-safe (literals/aliases/already-dropped are
no-ops). Container-mutation drops (slice 21): Vec
clear/truncate/set/retain and Map remove/clear/retain
drop removed owned elements, extend drops the source
buffer/table; allocLive matches C exactly on the
mutation probes. Temporary drops (slice 22): discarded
fresh values and temps borrowed by println/concat/
interp/`&T` args/conditions/foreach iterables drop at
statement end or abrupt exit; combinators drop the
unused default/Err/unconverted/filter-rejected payload.
`allocLive` matches C on the drop probes, literal string
concat included (slice 62: both backends fold `"a" + "b"` to
one constant instead of allocating). Lock re-entry (slice
63, both backends): same-thread Mutex re-lock (alias copies
and fn parameters included), RwLock upgrade / write
re-entry / read-inside-write panic pointedly instead of
deadlocking silently forever; recursive reads, nesting
different locks, and contended counters are unaffected.
Same slice fixed a C99 `#nonstrict` ICE on lock closures
ending in a void expression. Located panics (slice 64, both
backends): division/modulo by zero, `INT64_MIN / -1`, bad
shift counts, array/Vec index out of bounds, Map index on a
missing key, and unwrap/expect of None/Err now print
`kat: panic: <file>:<line>: <msg>` (exit 101) naming the
exact Kat site, imported files included, byte-identical on
C99 and LLVM -- before only `panic()` itself was located and
the rest were bare messages. Located method panics (slice 65,
both backends): Vec.get/set/pop/first/last/insert/remove/
swapRemove/swap and Map.get carry the call site the same way,
byte-identical. Located channel/lock panics (slice 66, both
backends): send/recv on a closed channel, negative/huge chan
capacity, select with all channels closed, and held-lock
misuse (Mutex re-entry, RwLock upgrade, read-inside-write)
carry the call site too; runtime-internal done channels and
the WASM channel-would-block panic stay bare. Located
string-size panics (slice 67, both backends): the 256MiB
replace/repeat/padStart/padEnd ceilings carry the call site
the same way, byte-identical. Located assert (slice 68,
both backends): a failed assert names its file:line
(`assertion failed[: msg]`; before, no file and the line was
the global concatenated-source line, wrong for imports).
Typed constructors (slices 69-70): `Vec<i64>.new()`,
`Map<str, i64>.new()`, `Chan<i64>.new()` /
`Chan<i64>.new(cap)`, `Mutex<i64>.new(v)` /
`RwLock<i64>.new(v)`, `Option<i64>.Some(v)` /
`Option<i64>.None`, `Result<i64, str>.Ok(v)` / `.Err(e)`,
`AtomicI64.new(v)` / `AtomicBool.new(v)` and generic
associated fns (`Pair<i64, str>.make(...)`) pin type
arguments at the call site -- no annotation needed in
argument/return position, both backends identical.
Untyped `Option.Some(v)` infers like `Some(v)`;
`Mutex.new(v)` needs the type argument or an annotation,
like `mutex<T>(v)`.
Type aliases (slice 71): `type Scores = Map<str, i64>` and
`type PairOf<T> = Pair<T, T>` name exactly the target type --
usable in annotations, fields, payloads, generic arguments,
borrows, bounds, and as a constructor/variant head
(`Scores.new()`, `PairOf { a: 1, b: 2 }`), expanded before
either backend so both agree; `pub type` crosses modules,
cycles/unknown targets/wrong arity are pointed errors.
Top-level consts (slice 72): `const LIMIT: i64 = 10` and
`pub const GREETING: str = "hi"` are compile-time
i64/f64/bool/str values -- literals, other consts (forward
references fine), and operators on them, string concatenation
and const interpolation included. They fold to a literal at
every use (expressions, `[i64; LIMIT]` array sizes, match
patterns), so both backends agree and there is no runtime
storage; overflow, division by zero, bad shifts, non-finite
f64, cycles, and non-const initializers are pointed compile
errors, and `pub const` crosses modules like any pub decl.
Safe access (slice 73): `p?.inner.n`, `p?.greet()`,
`xs?.len()` run the whole chain -- arguments included -- only
on `Some` and yield an `Option`, flattening a nullable chain
end so `a?.b?.c` works; pair with `else` for the fallback
(`p?.x else 0`). Option-only (Result/plain receivers and void
chains are pointed errors), same move/drop rules as `.map` on
both backends.
Default parameter values (slice 74): `fn greet(name: str,
punct: str = "!")` may be called `greet("kaity")` -- trailing
defaults on fns, methods, associated and generic fns, evaluated
fresh per call in the defining file's scope (earlier parameters,
private helpers and consts included; an owned default is a new
value every call, side effects only when omitted). Borrow
parameters, extern fns, trait signatures and `self` take no
default (pointed errors); a fn value keeps its full arity.
Struct field defaults (slice 87): `struct Cfg { port: i64 =
8080, host: str = "localhost" }` may be built `Cfg {}`,
`Cfg { port: 80 }` or `Cfg(port: 80)` -- defaults evaluate
fresh per construction in the defining file's scope (private
helpers included, caller locals never leak in, owned defaults
never shared) and are checked even when always supplied.
Borrow fields take no default (pointed `E_BORROW`).
Named arguments (slice 75): `f(b: 2, a: 1)`,
`p.scaled(offset: 1, factor: 2)`, `Point(y: 2, x: 1)` -- binds
by parameter/field name on user fns, methods, associated and
trait methods and struct constructors. Positional arguments
come first (pipe value first, trailing lambda last); trailing
defaults may be omitted but not skipped over; arguments
evaluate left to right in parameter order on both backends. Unknown/duplicate/missing names
are pointed `E_NAME`/`E_ARITY`; builtins, closures, builtin
methods and variant payloads stay positional-only, pointedly.
Fresh match
scrutinees drop at match end on both backends.
Closure env ownership (slice 25, both backends): the env
carries a registered destructor and per-capture live flags,
so owned move captures (and copied fn values) drop when
the last closure copy dies — never-called closures,
conditional move-outs, spawn (env drops after the thread
body) and parallel-for (shared env drops after the join)
included. Plain-fn copies retain the env on both backends
(LLVM had no refcount: a copy could outlive its env).
Scoped combinator/lock closure envs (slice 26, both
backends): a literal nobody binds spills to a late-init
statement temp — assigned in source evaluation order, so
capture snapshots are unchanged — and drops at statement
end, on abrupt exit, and per while-condition iteration.
Fresh place/receiver temps (slice 28, both backends):
indexing into a fresh Vec/Map temporary
(`v.map(...)[0]`, `makeMap()["k"]`), `len(make())`,
`join(split(...))` and fresh Vec/Map/user method
receivers spill to a statement temp that drops at
statement end / abrupt exit / per while-condition
iteration — `allocLive()` stays flat where it leaked
~1 allocation per iteration.
Fresh owned results (slice 95): match/if expressions,
`else` fallbacks and `?` unwraps nobody binds
(`println(match t { Named(n) => n + "" })`), str
comparison operands (`mk() == mk()`) and field reads
off a fresh temporary (`mkHolder().s`) drop at
statement end on C99 like they already did on LLVM.
Evaluation order (slice 96): collection builtin methods
evaluate receiver then arguments left to right on C99
(gcc ran `xs.insert(trace(1), trace(99))` right to
left), `"k" + strOf(x)` evaluates `x` exactly once
(it ran twice), and `println(ms.getOr(k, &fallback))`
no longer ICEs on a double dereference.
Shared-handle refcounting (slice 29, both backends):
`Chan`/`Mutex`/`RwLock`/`Atomic` impls are refcounted
like closure envs — every copy retains (alias, param,
return, struct/Vec/Map/Option/enum payload, closure
capture, `get`/`clone`/`filter`/`find`/`values`/`getOr`
element copies, lock copy-out), every drop decrements,
and the last copy destroys the sync primitive and drops
the payload / queued channel values. Fresh handle
receivers (`makeM().lock {...}`, `chan<i64>(2).len()`)
drop at statement end. `allocLive()` stays flat where
handles leaked 1–2 allocations per iteration; that was
the last documented `#strict` leak class.
UDP datagrams (slice 40, both backends): `udpBind`/
`udpConnect`/`udpSendTo`/`udpRecvFrom` with last-sender
`udpFromHost`/`udpFromPort`, binary `bufUdpSendTo`/
`bufUdpRecv`, and `fdClose` for any fd — loopback echo,
connected-socket reuse, and NUL-byte datagrams verified
byte-identical on C99 and LLVM with `allocLive()` back to
0. `sendto` falls back to connect+send+restore-peer where
a sandbox refuses `sendto` with EPERM (same datagram, same
source port; the bound local address is restored so
replies land). Same slice closed an LLVM leak class the
UDP probe exposed: fresh owned temps passed to native
builtins (`contains(toUpper(s), x)`) now drop at statement
end like C instead of leaking one allocation per arg.
Hash registry (slice 24): tracked allocations live in
an open-addressing hash table like C's registry, so
#strict drops are O(1) amortized instead of an O(live)
list scan — dropping 60k live strings: ~5.0s before,
~24ms after, matching C. Free/drop never dereference
the candidate pointer, so double/bogus `bufFree` is a
no-op. Validated buffer handles (slice 41, both
backends): every `buf*` op checks the raw i64 handle
against the live-buffer registry (C: dedicated hash set,
buffers stay raw allocations outside the GC heap; LLVM:
the GC registry) before dereferencing — bogus,
double-freed and use-after-free handles are no-ops with
default returns instead of segfaults (`bufCap(12345)`
crashed both backends before), buffers count in
`allocLive()` on C too, LLVM `#nonstrict` `bufFree`
really frees like C instead of leaving the buffer to
the collector, and failure paths in
bufLoadFile/zlib no longer leak the fresh buffer.
Validated socket handles (slice 42, both backends): every
fd-taking builtin checks the raw i64 handle against the
live-socket registry before any syscall — only sockets Kat
created are operable, so `tcpClose(1)` can no longer close
stdout, `tcpSend(1, ...)` cannot write to it, and a
double-close cannot close an fd number the OS reused.
Bogus/stdio/closed handles are no-ops with default returns;
real loopback TCP/UDP is unchanged.
Validated child-pid handles (slice 43, both backends):
`waitPid`/`killPid` check the raw i64 pid against the
live-child registry before any syscall — only children Kat
created (`fork`/`spawn`) are operable, so `killPid(-1, 9)`
can no longer signal every process the user owns,
`killPid(0, sig)` the process group, `killPid(1, sig)` init,
or a >2^32 pid truncate onto a real one, and `waitPid(-1)`
cannot steal another owner's child. `waitPid`/`reap` untrack
what they reap (a reused pid reads dead), the fork child
clears the inherited set (siblings are not its children),
and signal numbers are range-checked (`killPid` 0-64,
`sigIgnore` 1-64, so neither truncates onto a real signal).
Validated ports (slice 44, both backends): every
port-taking builtin (`tcpConnect`/`tcpListen`/`udpBind`/
`udpConnect`/`udpSendTo`/`bufUdpSendTo`) rejects ports
outside 0-65535 with -1/false before any syscall or DNS
lookup — `tcpListen(-1)` no longer binds 65535,
`tcpListen(65536)` no longer silently binds ephemeral, and
`tcpConnect(host, p + 65536)` no longer wraps onto port `p`.
Port 0 stays legal (ephemeral bind); real loopback TCP/UDP
is unchanged.
Validated timeouts/recv sizes (slice 45, both backends):
poll timeouts (`fdPoll`/`fdPoll2`/`termKey`) saturate at
INT_MAX ms instead of truncating — `fdPoll(fd, -1, 4294967295)`
used to wrap to -1, an infinite wait, and 2^32+1 wrapped to
1ms; negative still means wait-forever. `tcpRecv`/`udpRecvFrom`
max caps at 64MiB with the fd validated before allocating —
i64-max used to overflow the allocation (OOM panic on C99,
segfault on LLVM). `fdShutdown` rejects how outside 0..2
(it fell through to SHUT_RDWR), `guiOpen` rejects dims
outside 1..32767, `dateStr`/`timeStr` check localtime
failure instead of reading an uninitialized `tm`, and
Windows `sleepMs` sleeps in chunks below the DWORD wrap.
Validated allocation sizes (slice 46, both backends):
`chan<T>(cap)` panics when cap*elem exceeds 256MiB
(`chan<i64>(2^61)` used to wrap to a 0-byte buffer and sends
corrupted the heap), `bufNew(cap)` over 256MiB returns -1
instead of OOM-exiting/segfaulting (`bufLoadFile`/zlib
propagate the -1), and `padStart`/`padEnd` panic over
256MiB like `repeat` — pad also fills one allocation in
O(width) instead of re-concatenating per pad copy
(O(width^2), leaking intermediates on LLVM).
LLVM Vec completeness (slice 47): `rotateLeft`/
`rotateRight`/`shuffle`/`resize`/`fill` were the last Vec
methods missing from this backend (pointed `E_TOOLCHAIN`
while C99 ran them); now every Vec method builds on LLVM
with C99-identical output — rotate wraps modulo len,
shuffle is Fisher-Yates, resize/fill copy per slot (str
deep-copied, handles retained, old elements dropped,
huge resize panics "out of memory").
Scalar agreement (slice 48, both backends): a family audit
found every builtin/method present on LLVM, then scalar
sub-cases diverging — bool ordering (generic `lt(false,
true)` was `E_TOOLCHAIN` on LLVM, direct `false < true` was
`E_TYPE`; both work now), `toI64` saturation (LLVM's bare
`fptosi` returned garbage for `toI64(1e30)`; now NaN -> 0
and clamps like C99), `min`/`max` NaN propagation from
either side (LLVM dropped a NaN first argument), and
`abs(-0.0)` keeping `-0.0` like C's `kat_fabs` (LLVM's
`llvm.fabs` cleared the sign). `f64 %=` is pointed `E_TYPE`
in the checker instead of a C99 ICE / LLVM `frem` split.
NaN ordering (slice 51, both backends): the f64 comparator
made NaN "equal to everything", so C99 shell sort and LLVM
libc qsort placed it differently and neither result was
sorted; derived ordering (`sort`/`isSorted`/`binarySearch`,
`sortBy` keys, enum/`Option` payloads) is now total with
NaN greatest, while direct `<`/`==` stay IEEE. Same slice:
the WASM runtime shim gained `memmove`/`memcmp` — any Vec
program was `E_ICE_CODEGEN` on `--target wasm` before.
The GC/stats runtime (`llvm_gc.c`/`llvm_stats.c`) is
compiled to cached bitcode by the user's clang at link
time — no pre-generated IR is embedded (the old Clang-23
embedding broke clang <= 22); `regen_llvm_gc.py --check`
guards against re-embedding.
All 16 examples build on this backend now.
Not yet: precise GC statepoints, non-Linux LLVM cross
targets — pointed `E_TOOLCHAIN` errors, and the C99
backend remains the default.
Roadmap: GC statepoints
(precise roots), then per-OS runtime layouts.
`examples/proof/` is the 1,000+ LOC multi-file proof program
(7 modules, ~1,450 LOC: a deterministic tier-list engine with
pub/traits/generics/Result/Vec/Map/closures/spawn+chan+mutex/
file IO); it runs byte-identical on C99 and LLVM and is
warning-clean (`tests/test_proof_program.py`). Building it
found and fixed six real bugs: C99 enum method-on-self ICE,
LLVM enum-variant receiver, C99 spawn move-capture drop-flag
UAF, LLVM `&str` view binding dropping the lender's string,
padStart/padEnd returning an alias of their input, and a
C99 temporary method receiver read after its scope (the proof
is ASan+UBSan clean).

## Benchmark

Native builds are fast by default: `-O3 -march=native -flto`,
dead-stripped (`--gc-sections`/`-dead_strip`) and symbol-stripped.
`KAT_PORTABLE=1` (or any cross target) drops `-march=native`/LTO so
the binary runs on other machines; `KAT_PORTABLE=0`/`false`/`no`/`off`
(or unset) keeps native tuning, and any other value is an
`E_TOOLCHAIN` error rather than a guess (same for `KAT_DEBUG_ICE`).
Runtime hot paths allocate
nothing where possible: printing formats into a stack buffer,
`"lit" + strOf(i)` is a single allocation, literal concat /
interpolation / `len("lit")` fold at compile time, and `#strict`
binaries contain no GC code at all (`#nonstrict` only).

`bench/bench_all.py`, audited in `bench/BENCHMARKS.md` (the old
table mixed undisclosed backends and timed columns sequentially on
a contended box — Rust was never 4x slower than C++). Best of 31
interleaved rounds, shared 4-vCPU box, `i64` everywhere, Rust built
with overflow-checks off. Kat compiles through C, so the backend is
named: gcc partially unrolls the recursion, clang/rustc don't.
Kat inherits whichever backend you pick, exactly like hand-written
C — the honest claim is "no overhead beyond the C backend", not a
claim of beating Rust.

```
fib(35) recursive:   Kat 22 ms (gcc backend) / 43 ms (clang)
                     C++ 21   Rust 43   Go ~80-105
200k strings:        Kat 8.5  C++ 7.6   Rust 10.5   Go ~30
binary size (fib):   Kat/C/C++ ~14 KiB   Rust 286 KiB
```

Compiler startup: use `kat check`, not `python3 katc.py check`.
Plain `kat check <file> [--json] [--deny-warnings]` goes to a
warm per-user daemon (Unix socket in `$XDG_RUNTIME_DIR`, katc kept
loaded, source re-read every request, idle-exits after 60s), so a
warm hello check is ~44ms on the dev box — mostly the client's
own Python startup. The first (cold) check spawns the daemon and
answers in-process (~60ms, katc loaded as a module reusing
`__pycache__` bytecode; install.sh warms the cache), vs ~300ms
recompiling ~1MB of Python as a script. `KAT_DAEMON=0` disables
the daemon, `KAT_DAEMON_IDLE=<seconds>` tunes its idle exit, and
`KAT_LAUNCHER=subprocess` restores the old spawn. Any daemon
failure falls back to the in-process check silently.

C++ still wins the string bench (`std::string` SSO means zero heap
allocations there; Kat does one allocation + registry insert/free,
Rust `format!` one allocation + free). Go numbers are from prebuilt
binaries (no Go toolchain on the audit box, ±30%); re-run
`bench/bench_all.py` where Go exists before quoting them.

## Steal list (credited inspirations)

Landed: pipe operator `x |> f(a)` (Elixir), trailing lambdas
`xs.map { |x| x * 2 }` (Kotlin), vendor libraries
`import "vendor/http"` (Odin; http/json/mathx/katcord/katgui
bundled in `vendor/`), REPL `katc repl` (Python; session replays
each entry, `:strict`/`:nonstrict` toggle, `:help`; errors point at
the typed line as `<repl>:N`, and an entry that panics or times out
after 30s is reported and not kept), `httpsRequest`
real TLS via OpenSSL dlopen, katcord Discord library and
katgui native GUI packages (see their READMEs).
Also landed: `Option`/`Result` + `?` (Rust), strict RAII drop,
scoped `Mutex<T>`/`RwLock<T>` locking.
Also landed since: traits + `impl Trait for Type` with generic
bounds, `pub` visibility, and a minimal LSP (`kat_lsp.py`:
diagnostics from the real compiler, hover/completion from
declaration tables — no type inference claimed).
Roadmap, honestly not landed: nullable `T?` + safe-call (Kotlin),
comptime (Zig), structural record types (TypeScript),
concurrent GC marking,
namespaces-as-only-import-form (in progress).

## What's real vs roadmap

**Real today:** lexer/parser/type checker, strict borrow checker (rules
above), deterministic RAII drop in all-`#strict` binaries
(`allocLive()`-observable), one-way gradual-strictness interop,
`Option`/`Result`/`?` + combinators, scoped `Mutex<T>`/`RwLock<T>`, generics
(monomorphized fn/struct/methods), `Vec`/`Map`,
methods + closures, `spawn`/`Chan`/`select`/`parallel for` +
`AtomicI64`, camelCase batteries builtins, C99 codegen, native
binaries, WASM modules that run under Node,
structs/arrays/interpolation, multi-file `import`,
span diagnostics + --json, formatter,
traits + generic bounds, `pub` visibility, minimal LSP
(`kat_lsp.py`), LLVM backend (`--target llvm`, slices 1-88),
`httpsRequest` (real TLS via OpenSSL dlopen),
tests, examples, benchmark, katpkg package manager + starter
packages (http/json/mathx/fs/text/collections/csv, all in
`registry/index.json`; katcord/katgui too), C FFI (extern fn +
--link), C++ interop via katbind, one-command install.sh,
website in site/ (see ECOSYSTEM.md).

**Not real yet (roadmap):** concurrent GC marking (today:
generational + incremental mark-sweep with bounded slices +
pause metrics; spawn / parallel for / channels work in
`#nonstrict`), multi-value payload variants (struct payloads
cover it), namespaces as the only import form (flat import
still works; selective + alias are the migration path),
comptime, structural record types, user-defined `Drop`,
bundled cross sysroots (presets exist; arm64/macOS/Windows builds need
that target's SDK installed — verified: they fail with clang's missing-
header error on a plain Linux box, Linux x86_64 + WASM verified here),
WASI stdlib (WASM OS builtins are stubs returning defaults),
self-hosting. Production-ready is the
direction, not the current state.

## Layout

```
katc.py            compiler (lexer, parser, checker, C codegen, CLI)
SPEC.md            language spec (grammar/types/ownership/drop/codes)
INVARIANTS.md      compiler invariants (drop flags, registry, gate)
examples/*.kat     hello, fib, borrow, nonstrict, structs, enums, fizzbuzz, native, gc, defer, generics, threads, ffi
examples/run_wasm.mjs   Node harness for .wasm output
tests/             examples, strict/nonstrict, wasm, diagnostics, fmt, install
bench/             fib + alloc/loop benches, gc_bench.py (GC vs strict RSS)
katpkg.py          package manager (init/add/install/search)
katbind.py         C++ library bindings generator (.purr specs)
packages/          starter packages: http, json, mathx, fs, text, collections, csv
registry/          package registry index.json
site/              website (single file, not deployed)
install.sh         one-command install (kat+katc+katpkg+katbind+kat_lsp)
release.sh         builds dist/ release tarball + sha256
ECOSYSTEM.md       packages / FFI / C++ / install / website guide
```
