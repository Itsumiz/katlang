# Kat language specification

Status: living truth for katc 0.2.0 (2026-12-22), updated in the same
change as any semantics change (see `AGENTS.md`). Kat is a working
prototype, **not production-ready**. The compiler (`katc.py`, Python)
transpiles Kat to C99 and invokes clang/gcc; WASM via
`clang --target=wasm32`. Anything marked **staged** below is designed
or in progress, not implemented — do not write code against it.
Compiler-internal guarantees live in `INVARIANTS.md`; the
`#strict`/`#nonstrict` boundary is specified in `docs/INTEROP.md`
and summarised in §7.

## 1. Files and the memory-model directive

Line 1 of a file declares its memory model:

```kat
#strict      // ownership + borrow checking, deterministic RAII
             // drops, no garbage collector
#nonstrict   // garbage-collected aliasing, no borrow rules;
             // type errors are still errors
```

- **Gradual strictness is the pitch.** Start a program `#nonstrict`,
  tighten it file by file. Interop is **one-way**: a `#nonstrict`
  file may import `#strict` files; a `#strict` file may **not**
  import `#nonstrict` files (`E_IMPORT` at the import statement),
  because that would pull a hidden GC runtime into a zero-runtime
  program. A file with no directive inherits its importer's mode.
- Source is UTF-8. One leading byte-order mark (BOM, written by
  some Windows editors) is ignored before the directive and
  dropped by `fmt`; a BOM anywhere else is a pointed `E_PARSE`
  naming the invisible character.
- Each function is checked under its own file's directive, so a
  `#strict` library keeps its guarantees when called from
  `#nonstrict` code.
- An all-`#strict` binary contains zero GC symbols. In a mixed
  program the GC runtime is linked and owns allocations at the
  boundary: strict code is still borrow-checked, but RAII drop glue
  is disabled in favour of the collector, so a value handed to
  `#nonstrict` code is never freed under it (§7).
- Entry point: `fn main()`, required, no parameters, `void` or
  `i64` return, or fallible `fn main() ! E` / `-> i64/bool/f64 ! E`
  whose Ok value is the exit code (`E_MAIN` otherwise; slice 49 --
  a `str`/aggregate Ok has no defined exit-code conversion and is
  rejected in the checker on both backends, never truncated; an
  `f64` Ok converts like `toI64` -- NaN -> 0, clamp to
  INT64_MIN/MAX, truncate toward zero -- then truncates to the
  exit code, slice 50, never a bare cast). CLI args via `argCount()` / `arg(i)` /
  `args()`. `exec(cmd)` runs a shell command and returns the
  child's exit code (never the raw POSIX wait status): signal
  death is `128+signum`, `-1` when the shell cannot spawn
  (always `-1` on WASM).

## 2. Grammar (informal)

Statements end at the newline; semicolons are accepted and removed
by `katc fmt`. `:=` is a pointed error. Comments: `//`, `/* */`.
Trailing commas are allowed. Keywords cannot be used as names; C
keywords and runtime symbols can (codegen mangles user names).

```text
program     := directive? (import | decl)*
directive   := "#strict" | "#nonstrict"              (line 1)
import      := "import" STRING ("as" IDENT | ":" IDENT ("," IDENT)*)?
decl        := "pub"? (fn | struct | enum | trait | extern) | impl
fn          := "fn" IDENT ("<" typeParams ">")?
               "(" params? ")" ("->" type)? block
params      := param ("," param)*
param       := IDENT ":" type ("=" expr)?   // trailing defaults
struct      := "struct" IDENT ("<" typeParams ">")?
               "{" (IDENT ":" type ",")* "}"
enum        := "enum" IDENT "{" (IDENT ("(" type ")")? ",")* "}"
impl        := "impl" type "{" method* "}"
method      := "fn" IDENT "(" ("self" | "&mut self" | "move self")?
               ("," params)? ")" ("->" type)? block
extern      := "extern" STRING? "fn" IDENT "(" params? ")"
               ("->" type)? ("=" STRING)?
               // explicit C symbol: prefix or trailing, not both
stmt        := ("val" | "var") IDENT (":" type)? "=" expr
             | place ("=" | "+=" | "-=" | "*=" | "/=" | "%="
             |         "&=" | "|=" | "^=" | "<<=" | ">>=") expr
             | place ("++" | "--")            // postfix statement only
             | "if" expr block ("else" "if" expr block)*
             |               ("else" block)?
             | "if" "let" pattern ("|" pattern)* "=" pipe
             |               ("if" expr)? block
             |               ("else" (block | ifStmt))?
             | "while" expr block
             | (IDENT ":")? "while" "let" pattern
             |               ("|" pattern)* "=" pipe
             |               ("if" expr)? block
             | (IDENT ":")? "for" IDENT ("," IDENT)? "in" expr block
             | "parallel" "for" IDENT "in" expr block
             | "match" expr "{" arm* "}"
             | "return" expr? | "break" IDENT? | "continue" IDENT?
             | "defer" stmt
             | "spawn" (expr | block)
             | "select" "{" selectArm* "}"
             | expr
expr        := pipe
pipe        := or ("|>" call)*                // x |> f(a) == f(x, a)
or          := and ("||" and)*
and         := equality ("&&" equality)*
equality    := comparison (("==" | "!=") comparison)*
comparison  := additive (("<" | "<=" | ">" | ">=") additive)*
additive    := multiplicative (("+" | "-" | "|" | "^") multiplicative)*
multiplicative := unary (("*" | "/" | "%" | "&" | "<<" | ">>") unary)*
unary       := ("-" | "!" | "~" | "&" | "&mut") unary | postfix
postfix     := primary ("." IDENT | "[" expr "]" | "(" args? ")"
             | "?" | trailingLambda)*
primary     := literal | IDENT | "(" expr ")"
             | IDENT "{" (IDENT ":" expr ",")* "}"   // struct literal
             | "[" (expr ",")* "]"                   // array literal
             | "|" params? "|" (expr | block)         // closure
             | "move" "|" params? "|" (expr | block)  // move closure
             | "if" expr "{" expr "}" "else" "{" expr "}"
             | "if" "let" pattern ("|" pattern)* "=" pipe
             |               ("if" expr)? "{" expr "}"
             |               "else" "{" expr "}"
             | "match" expr "{" exprArm* "}"
type        := "i64" | "f64" | "bool" | "str" | "void" | IDENT
             | IDENT "<" type ("," type)* ">"
             | "[" type ";" INT "]"
             | "&" type | "&mut" type
             | "fn" "(" (type ("," type)*)? ")" "->" type
```

Notes:

- Precedence is Go-style: `& << >>` bind with `*`, `| ^` bind with
  `+`, so `a & b == c` is `(a & b) == c`. `a--b` lexes as `a--`
  then `b`; write `a - -b`.
- Every declaration needs an initializer — no uninitialized values
  (`var s: str` is a compile error).
- Conditions must be `bool`; no truthiness. The only implicit
  conversion is `i64 -> f64`; compound assignment never narrows.
- Literals: decimal/hex/binary/octal integers with `_` separators
  (leading zeros are decimal), floats, `true`/`false`, strings with
  interpolation `"{expr}"` and escapes `\n \t \r \0 \\ \" \' \{ \}
  \xHH \uXXXX \u{...}`. Interpolation is scanned on the raw
  literal, so an escaped brace (`\{`, `\x7b`, `\u007b`,
  `\u{7b}`) is a literal brace, never an interpolation opener --
  `"\{\"hits\": {n}\}"` is JSON text with one interpolation;
  unescaped `{{`/`}}` also collapse to one literal brace, and a
  nested string inside `{expr}` is written with escaped quotes
  (`"{f(\"x\")}"`) keeping its own escapes. Empty `{}` and
  unclosed `{` are `E_PARSE` pointing at the brace, hinting the
  literal spellings. Malformed numbers are `E_LITERAL`; an
  unknown escape is a compile error, never silently dropped.
  Raw strings (slice 80, Kaity's pick): `r"..."` and
  `r#"..."#` (more `#`s to embed a quote plus fewer `#`s) are
  the no-magic literal form -- no escapes decoded, no
  interpolation, contents exactly as written, so
  `r#"{"hits": 3}"#`, `r"C:\Users\kaity"` and `r"\d+{x}"`
  read plain. Normal strings keep always-on interpolation.
  Raw strings work everywhere a string literal does (const,
  default parameter, match pattern, import/extern/test name),
  may span lines, and an unclosed one is `E_PARSE` at the
  opener naming the closer it needs. `r` stays an ordinary
  identifier when not glued to the quote.
- `x++`/`x--` are postfix statements with no value; prefix `++i` and
  `println(i++)` are pointed parse errors.
- Loop labels: `outer: for ... { break outer }`; unknown/duplicate
  labels are `E_CONTROL`.
- Default parameter values (slice 74): trailing parameters may
  carry a default -- `fn greet(name: str, punct: str = "!")` --
  and a call may omit any suffix of them (`greet("kaity")`).
  Methods, associated fns, generic fns and fallible (`! E`) fns
  all take defaults. A default is evaluated fresh on every call
  that omits it, in the defining file's scope: it may use earlier
  parameters (including earlier defaulted ones), that file's
  private helpers and consts, and an owned default (Vec, str,
  struct, closure) is a new value per call, never shared. Side
  effects run only when the argument is omitted, in parameter
  order. Defaults are type/borrow-checked even when every call
  supplies the argument. Non-trailing defaults are `E_PARSE`;
  a borrow parameter (`&T`/`&mut T`) cannot have a default
  (`E_BORROW` -- no lender), except `&str` defaulting to a
  string literal (slice 100: `fill: &str = " "`, also `= &" "`
  or a `str` const -- the literal is static storage, so the
  borrow has no lender to outlive); `extern fn` parameters
  (`E_FFI`),
  trait signatures (`E_TRAIT`) and `self` (`E_PARSE`) take none
  -- a default on an impl method is fine, direct calls may omit
  it, trait-bound calls pass every argument. Wrong argument
  counts name the range (`f takes 1..2 argument(s)`, `E_ARITY`).
  A fn used as a value keeps its full `fn(T, ...)` arity.
- Struct field defaults (slice 87): a field may carry a default
  -- `struct Cfg { port: i64 = 8080, host: str = "localhost" }`
  -- and a literal may omit defaulted fields (`Cfg {}`,
  `Cfg { port: 80 }`, constructor form `Cfg()`, `Cfg(80)`,
  `Cfg(port: 80)`; named values may skip a defaulted field
  anywhere). The default is evaluated fresh per construction,
  after the written fields, in the defining file's scope:
  private helpers and consts work, caller locals never leak in,
  and an owned default (str, Vec, struct) is a new value per
  construction, never shared. Defaults are type/borrow-checked
  even when every literal supplies the field. A borrow field
  (`&T`/`&mut T`) cannot have a default (`E_BORROW` -- no
  lender), except `&str` defaulting to a string literal
  (slice 100: `name: &str = "anon"`). Generic structs may
  default fields; a default does
  not pin a type parameter by itself. Omitting a field with no
  default is `E_STRUCT` naming only the bare fields.
- Named arguments (slice 75): `f(b: 2, a: 1)` binds by parameter
  name on user functions, methods, associated fns, trait methods
  and struct constructors (`Point(y: 2, x: 1)`). Positional
  arguments come first and fill from the left (a pipe value is
  positional argument 1; a trailing lambda binds the last
  parameter); the supplied set must be a prefix of the
  parameters, so trailing defaulted parameters may be omitted
  but never skipped over to reach a later one. Arguments
  evaluate left to right in parameter order on both backends
  (slice 76; collection builtin methods receiver-first since
  slice 96, which also made `"k" + strOf(x)` evaluate `x`
  exactly once on C99; slice 112 made fresh owned probes --
  Vec search value, join separator, Map key -- and
  index/key expressions evaluate after the receiver on C99
  exactly as on LLVM, including on temporary receivers).
  Binary operands and interpolation pieces likewise evaluate
  left to right on both backends, panic order included
  (slice 77). Unknown names
  are `E_NAME` (with did-you-mean), duplicates / missing /
  skipped / positional-after-named are `E_ARITY`, each pointed
  at the offending name or call. Builtins, closure calls,
  builtin methods and variant payloads take positional
  arguments only -- a name there is a pointed `E_ARITY`, never
  silently positional.
- Expression bodies (slice 86): `fn add(a: i64, b: i64) -> i64
  => a + b` -- the clean-target one-liner. Plain fns, impl
  methods (`self` / `&mut self` / associated), trait impl
  methods, generics, defaults and fallible `! E` fns all take
  one; it desugars to a block returning the expression, so
  checking, borrow rules, drops and both backends are exactly
  the block-body ones. A void fn takes a void expression
  (`fn hi() => println("hi")`, `fn main() => println("ok")`)
  or an assignment (`fn bump(&mut self) => self.x += 1`, also
  `x++`); returning a value from a void fn is the usual pointed
  `E_TYPE` at the expression, and an assignment body on a
  value-returning fn is the usual missing-return error. The
  formatter keeps the `=>` form.
- Builtins and package APIs are camelCase (`readFile`, never
  `read_file`; snake_case gets a pointed "did you mean" `E_NAME`).
- Other-language habits get a pointed translation at the exact
  spot (slice 101), never a generic parse error: `let x` /
  `let mut x` / `mut x` point at `val`/`var`, `println!(...)` at
  the plain call, `Vec::new` at `Vec.new`, `&self` at plain
  `self` (already borrowed; `&mut self` mutates, `move self`
  consumes), top-level `func`/`def`/`class`/`interface` at
  `fn`/`struct`/`trait`, and unknown `String`/`i32`/`HashMap`/
  `nil`/`True` at `str`/`i64`/`Map<K, V>`/`None`/`true`. These
  fire only where the foreign form cannot be valid Kat, so a
  user type named `String` or a variable named `nil` still works.
  `extern fn` may bind explicitly to a C snake_case symbol:
  canonical `extern "c_name" fn katName(...)`, legacy trailing
  `extern fn katName(...) = "c_name"` also accepted. Giving both
  spellings, or a symbol that is not a C identifier, is `E_FFI`.

## 3. Types

| Type | Meaning | Copy or move (`#strict`) |
|---|---|---|
| `i64`, `f64`, `bool` | scalars | copy |
| `str` | owned UTF-8 string, byte-indexed | move |
| `void` | function return only, never a value | — |
| struct `Point`, `Pair<A, B>` | value type, deep equality | move |
| enum, unit / all-copy payloads | tag (+ inline payload) | copy |
| enum with owned payload | one payload per variant | move |
| `[T; N]` | fixed array, `1 <= N <= 16777216` | move |
| `&T` | immutable borrow | copy |
| `&mut T` | mutable borrow | **move** (§5) |
| `Vec<T>`, `Map<K, V>` | heap collections; `K` is `i64`/`str`/`bool` or a struct/enum with `impl Hash` + `impl Eq` | move |
| `Chan<T>`, `Mutex<T>`, `AtomicI64`, `AtomicBool` | shared handles | copy (handle) |
| `Option<T>`, `Result<T, E>` | §6 | copy iff payloads copy |
| `fn(T) -> U` | closure value (§5.3) | copy, refcounted env |

- Scalar method sugar (slice 105): numeric builtins are callable
  as methods with the receiver first -- `x.abs()`, `x.sqrt()`,
  `x.floor()`/`ceil()`/`round()`/`trunc()`, `x.toI64()`/
  `x.toF64()`, `x.min(y)`/`x.max(y)` -- and `x.toString()` is
  `strOf(x)` on every receiver `strOf` accepts (scalar, `str`,
  `Vec`/`Map`/`Option`/struct/array, `T: Display`). Both are a
  checker desugar to the free builtin call, so semantics, arity
  errors (`E_ARITY`), and both backends are identical to the
  free form; the receiver is borrowed, never moved. A user
  method, fn-typed field, or trait-bound signature named
  `toString`/`abs`/... wins over the sugar, and `opt?.toString()`
  keeps the `?.` desugar (`Option<str>`, not `strOf(opt)`).
  Unknown scalar methods list the real ones (`bool`:
  `clone`/`display`/`toString`) with did-you-mean.
- A struct may hold a later-declared struct, an array of structs, or
  a `&Self` reference; containing itself **by value** (directly,
  through structs, or through an array) is an infinite-size compile
  error. Same for enums through struct payloads. Enum payloads are
  owned values, never references; several values need a struct
  payload (**staged:** multi-value payload variants).
- Generics are monomorphized: each concrete instantiation is
  checked and emitted once. Type arguments are inferred or explicit
  (`id<i64>(7)`). Operations on a type parameter record a
  requirement (ordered / equatable / printable / addable / copy)
  verified at every instantiation with `E_GENERIC`.
  **Staged:** trait bounds (§9).
- Type aliases (slice 71): `type Scores = Map<str, i64>`,
  `type PairOf<T> = Pair<T, T>` -- another name for exactly the
  target type, no new type and no runtime cost. An alias works
  everywhere its target does: annotations, parameters/returns,
  struct fields, enum payloads, generic arguments, borrows,
  arrays, `fn` types, trait bounds, and as a constructor /
  variant / pattern head (`Scores.new()`, `Colour.Red`,
  `PairOf { a: 1, b: 2 }`, `Maybe.Some(v)`; a bare generic alias
  constructor infers like the target). Aliases expand in the
  checker before either backend sees the program, so move/drop/
  Send/Sync rules are the target's and diagnostics name the
  target type. `pub type` crosses modules like any `pub`
  declaration (qualified `lib.Scores` included); a private alias
  in a pub-surface file is `E_VIS` from other files. Alias
  parameters take no bounds (bound the generic that uses it);
  cycles (`type A = Vec<A>`), unknown targets, wrong arity,
  duplicate/reserved names, and `impl` on an alias (impl the
  target; methods stay reachable through the alias) are pointed
  errors. `type` is contextual, not a keyword: it remains usable
  as an ordinary name.
- Top-level consts (slice 72): `const LIMIT: i64 = 10`,
  `pub const GREETING: str = "hi"` -- a compile-time value,
  `i64`/`f64`/`bool`/`str` only (or an alias for one; the
  annotation is required). The initializer is a constant
  expression: literals, other consts (forward references fine),
  unary `-`/`!`/`~`, binary arithmetic/comparison/logical/
  bitwise ops with Kat semantics (short-circuit included),
  `str + str` concatenation, and interpolation of consts.
  Anything else (calls, locals, Vec/struct literals, field
  access) is `E_CONST`. Consts evaluate in the checker and fold
  to a literal at every use site -- expressions, array sizes
  (`[i64; LIMIT]`, `[i64; lib.LIMIT]`; a plain const name only,
  no size expressions), and match patterns (`LIMIT =>`,
  `-LIMIT =>`, `lib.LIMIT =>`; `f64` consts are not patterns) --
  so C99 and LLVM only ever see the literal, with no runtime
  storage, move, or drop. Unlike runtime arithmetic (`i64`
  wraps, `f64` is IEEE), a const initializer that overflows
  `i64`, divides by zero, shifts outside `0..=63`, or makes a
  non-finite `f64` is a pointed compile error (`E_CONST`), as
  are cycles and non-const initializers; unknown names are
  `E_NAME`, annotation mismatches `E_TYPE`, duplicate/reserved
  names `E_REDECLARE`, assignment/`++` to a const
  `E_IMMUTABLE`, borrowing one `E_BORROW` -- except `&GREETING`
  on a `str` const, which folds to the literal borrow `&"hi"`
  (slice 100: `&"..."` is a sound `&str`, static storage with
  no lender; it may be passed, stored in a `&str` field,
  returned, or used as a `getOr` default. `&mut "..."` and
  borrowing an interpolated string stay `E_BORROW`). Every const is
  validated even when unused. `pub const` crosses modules like
  any `pub` declaration (qualified `lib.LIMIT` included); a
  private const in a pub-surface file is `E_VIS` from other
  files. A local binding shadows a const of the same name.
  `const` is contextual, not a keyword: it remains usable as an
  ordinary name. A `str` const truncates at a NUL exactly as
  runtime C strings do (`"a\0b" + "c"` is `"ac"`).
- Elements/values of `Vec`/`Map` are owned, never references
  (`Vec<&str>` is an error).
- `Vec.any(|x| bool)` / `all` / `count` observe without allocating
  (`any`/`all` short-circuit; empty `any` is false, empty `all` is
  true); owned elements are lent to the closure as `&T`, so unlike
  `filter` (copy elements only) they work on `Vec<str>`/structs.
  `Vec.find(|x| bool)` returns `Option<T>` for the first match
  (copy elements, or `str` deep-copied; other owned `T` is
  `E_TYPE` — returning it would alias its owner);
  `Vec.position(|x| bool)` returns `Option<i64>` (first match
  index) for any element type, owned lent as `&T`;
  `Vec.rposition(|x| bool)` is the last-match twin, scanning
  from the end; `Vec.rfind(|x| bool)` is the same for the element
  itself (`Option<T>`, same copy-or-`str` rule as `find`).
  All four short-circuit; no match is `None`.
- `Vec.min()` / `Vec.max()` return `Option<T>` for `i64`/`f64`/`str`
  elements (`str` winner deep-copied, so it outlives the Vec);
  empty is `None`, other element types are `E_TYPE`. `Vec.sum()`
  folds `i64` (wrapping, like `+`) / `f64` elements, `0`/`0.0` when
  empty, other element types `E_TYPE`. `Vec.product()` is the
  multiplicative twin (`1`/`1.0` when empty). `Vec.join(sep)` on
  `Vec<str>` builds one owned `str` in a single exact-size
  allocation (the `join(parts, sep)` builtin does the same);
  other element types are `E_TYPE`. None of these allocate
  except the `str` copy / join result. `Vec.fold(init, |acc, x|
  ...)` is the general form: the accumulator type is the type of
  `init` (which moves in and back out; a reference accumulator is
  `E_TYPE`), owned elements are lent as `&T`, and the closure
  must return the accumulator type. Empty Vec returns `init`
  unchanged. `Vec.take(n)` / `Vec.drop(n)` return a fresh owned
  `Vec<T>` of the first `n` / all but the first `n` elements,
  with `n` clamped to `0..len` (so `take(99)` is the whole Vec,
  `drop(99)` and `take(-1)` are empty); copy or `str` elements
  only (`str` deep-copied, so the result outlives the source),
  other owned `T` is `E_TYPE`. `Vec.slice(lo, hi)` is the
  two-bound form: fresh owned `Vec<T>` of elements `lo..hi`,
  both bounds clamped to `0..len`, `hi <= lo` is empty, same
  copy-or-`str` element rule. Range-index syntax (slice 104)
  spells the same operations: `xs[lo..hi]` is `xs.slice(lo,
  hi)`, `xs[lo..]` is `xs.drop(lo)`, `xs[..hi]` is
  `xs.take(hi)`, `xs[..]` is `xs.clone()` — a parser desugar,
  so clamping, fresh-owned-result and cloneable-element rules
  are inherited exactly on both backends; the receiver is
  borrowed and bounds evaluate left to right after it.
  Range-index is Vec-only: `str`/fixed-array/`Map` receivers
  are pointed `E_TYPE` (strings use `substring(s, start,
  len)`), `..=` is pointed `E_PARSE` (write `xs[lo..hi + 1]`),
  and assigning to a slice is `E_ASSIGN` (it is a value, not
  storage). `Vec.takeWhile(|x| bool)` /
  `Vec.dropWhile(|x| bool)` are the predicate forms: fresh
  owned `Vec<T>` of the leading run the predicate accepts /
  everything from the first element it rejects on; the
  predicate stops at that first `false` (later elements are
  not tested), same copy-or-`str` element rule, other owned
  `T` is `E_TYPE`. `Vec.dedup()` removes consecutive
  duplicates in place (`sort()` first to collapse all of them);
  `i64`/`f64`/`bool`/`str` or Eq/equatable elements (slice 32),
  other `T` is `E_TYPE`, equality is `==` (NaN never dedups),
  removed elements are dropped in `#strict`. It mutates, so it needs a `var` receiver.
  `Vec.resize(n, v)` grows or shrinks in place to exactly `n`:
  shrinking drops the tail like `truncate()`, growing fills the
  new slots with copies of `v` (`str` deep-copied per slot, `v`
  itself borrowed and stays usable), `n < 0` clamps to 0; copy
  or `str` elements only (an owned value cannot fill many
  slots), other `T` is `E_TYPE`; `var` receiver required.
  `Vec.fill(v)` replaces every element in place with copies of
  `v` (length unchanged, empty is a no-op; `str` deep-copied per
  slot, `v` borrowed and stays usable, replaced elements dropped
  in `#strict`); copy or `str` elements only, other `T` is
  `E_TYPE`; `var` receiver required.
  `Vec.capacity()` returns allocated slots (`>= len`).
  `Vec.reserve(n)` ensures room for `n` more elements without
  reallocating (`n <= 0` is a no-op, huge `n` OOM-panics) and
  `Vec.shrinkToFit()` releases spare capacity (`cap == len`
  after; an empty Vec frees its buffer; LLVM backend: a
  modest shrink may retain the chunk's spare bytes for
  regrowth, a shrink to half or less returns them). Any
  element type,
  nothing drops; `reserve`/`shrinkToFit` need a `var` receiver.
  `Vec.retain(|x| bool)` is the in-place filter for any element
  type (owned elements lent `&T` to the predicate, removed ones
  dropped in `#strict`) — the owned-element counterpart
  `filter()` cannot be; it also needs a `var` receiver.
  `Vec.forEach(|x| { ... })` runs a void block closure per element
  for effect only (owned elements lent `&T`, captures immutable,
  expression closures are `E_TYPE` — the value would be discarded);
  a `val` receiver is fine.
  `Vec.isSorted()` is true when elements are non-decreasing in
  `sort()` order (empty/singleton: true). `f64` ordering is
  total (slice 51): NaN is greatest (after `+inf`), NaN equals
  NaN for ordering only, `-0.0 == 0.0` — so `sort()` actually
  sorts NaN last on both backends and `[1.0, NaN, 2.0]` is not
  sorted; direct `<`/`==` on `f64` stay IEEE, and enum/`Option`
  payload ordering uses the same total order.
  `Vec.binarySearch(x)`
  assumes that order and returns `Option<i64>` — the leftmost
  matching index, `None` when absent (hit test is `==`, so NaN
  is never found). Both need `i64`/`f64`/`bool`/`str` or Ord
  elements (slice 32), other `T` is `E_TYPE`. `Vec.swap(i, j)` exchanges two elements
  in place for any element type (owned values trade slots, nothing
  is dropped); `i == j` is a no-op, out-of-bounds panics like
  `get`/`set`, and it needs a `var` receiver. `Vec.extend(other)`
  appends every element of another `Vec<T>`; `other` moves in, so
  elements of any type (owned included) transfer and only the
  source buffer is freed in `#strict` — extending a Vec with
  itself is `E_BORROW` (extend from a `slice` copy), and it needs
  a `var` receiver. `Vec.truncate(n)` keeps the first `n` elements
  in place and drops the tail (any element type; removed owned
  values are dropped in `#strict`, their slots cleared for the GC
  in `#nonstrict`); `n` clamps to `0..len` (`truncate(99)` is a
  no-op, `truncate(-1)` empties), capacity is kept, and it needs a
  `var` receiver. `Vec.rotateLeft(n)` / `Vec.rotateRight(n)` rotate
  in place with no allocation (any element type; owned values just
  trade slots); `n` wraps modulo `len`, so `rotateLeft(len)` is a
  no-op and a negative `n` rotates the other way, empty and
  singleton Vecs are no-ops, and they need a `var` receiver.
  `Vec.sortBy(|x| key)` stable-sorts in place by a key computed
  once per element; any element type (owned lent `&T`), key must
  be `i64`/`f64`/`bool`/`str` (`&str` field: `|p| &p.name`),
  other keys are `E_TYPE`, equal keys keep original order,
  descending is a negated numeric key, `f64` keys use the total
  order below (NaN keys sort last, equal to each other),
  empty/singleton is a no-op, and it needs a `var`
  receiver. `Vec.minBy(|x| key)` / `Vec.maxBy(|x| key)` return
  `Option<T>`: the extremum by an `i64`/`f64`/`bool`/`str` key in
  one pass without sorting, first element wins ties, empty is
  `None`, NaN keys never replace the current best, and like
  `find` the element type must be copy or `str` (owned would
  alias; `sortBy` then `first()`/`last()` borrows it instead).
  An owned `str` key (`|w| w + "!"`) is dropped by the method
  itself on both backends, Vec and array alike (slice 119):
  `minBy`/`maxBy` drop loser keys at once, the old best on
  replace, and the final best at the end; `sortBy` drops every
  key before freeing its key buffer. `&str` keys alias elements
  and are never dropped.
  `Vec.sumBy(|x| key)` sums an `i64`/`f64` key in one pass
  (other keys are `E_TYPE`), returning the key type; empty is
  `0`/`0.0`, `i64` addition wraps exactly like `sum()`, any
  element type works (owned lent `&T` — only the scalar leaves),
  and a `val` receiver is fine. `Vec.productBy(|x| key)` mirrors
  it for multiplication: empty is `1`/`1.0` and `i64`
  multiplication wraps exactly like `product()`.
  `Vec.avg()` returns the mean of `i64`/`f64` elements as
  `Option<f64>` — empty is `None`, not `0.0` — computed
  incrementally (`mean += (x - mean) / (i + 1)`) so it never
  overflows the way sum-then-divide does (the average of two
  `1e308` values is `1e308`, not infinity); `i64` values widen
  to `f64`, so magnitudes past 2^53 lose integer precision, and
  a NaN element poisons the mean. `Vec.avgBy(|x| key)` is the
  same mean over an `i64`/`f64` key for any element type.
  `Vec.variance()` / `Vec.stddev()` return the *population*
  variance / standard deviation of `i64`/`f64` elements as
  `Option<f64>` (empty `None`, singleton `0.0`), computed with
  Welford's one-pass algorithm so large offsets do not cancel
  catastrophically the way `E[x^2] - mean^2` does; divide-by-n.
  `Vec.sampleVariance()` / `Vec.sampleStddev()` are the sample
  pair: same Welford pass, divided by n-1 (Bessel's correction),
  so fewer than two elements is `None` (a singleton has no
  sample spread, unlike the population `0.0`). NaN poisons the
  result. `varianceBy(|x| key)` / `stddevBy(|x| key)` /
  `sampleVarianceBy(|x| key)` / `sampleStddevBy(|x| key)` are
  the same over an `i64`/`f64` key for any element type.
  `Vec.skewness()` is the *population* skewness
  `m3 / m2^1.5` (Fisher-Pearson standardized third moment) of
  `i64`/`f64` elements as `Option<f64>` (empty `None`;
  singleton or constant `0.0` — no spread, no skew; symmetric
  data `0.0`, a right tail is positive), computed in one pass
  with Pebay/Welford higher moments so large offsets stay
  accurate; NaN poisons. `skewnessBy(|x| key)` is the same
  over an `i64`/`f64` key for any element type.
  `Vec.kurtosis()` is the *excess* kurtosis `m4 / m2^2 - 3`
  of `i64`/`f64` elements as `Option<f64>` (empty `None`;
  singleton or constant `0.0` — no spread, no tails; negative
  means flatter/lighter-tailed than normal, positive means
  heavier tails/outliers), same one-pass Pebay moments; NaN
  poisons. `kurtosisBy(|x| key)` is the same over an
  `i64`/`f64` key for any element type.
  `Vec.geometricMean()` is `exp(mean(log x))` of `i64`/`f64`
  elements as `Option<f64>` (empty `None`), with the log mean
  accumulated incrementally so no product overflows (two
  `1e308` values give `1e308`); a zero element makes it `0.0`,
  a negative or NaN element makes it NaN, `+inf` makes it
  `inf`, and zero together with `+inf` is NaN. The runtime
  log/exp are portable (no libm), so WASM matches native.
  `Vec.harmonicMean()` is `n / sum(1/x)` as `Option<f64>`
  (empty `None`; a zero element makes it `0.0`, NaN poisons,
  negatives follow the formula). `geometricMeanBy(|x| key)`
  and `harmonicMeanBy(|x| key)` are the same over an
  `i64`/`f64` key for any element type.
  `Vec.rms()` is the root mean square `sqrt(mean(x^2))` of
  `i64`/`f64` elements as `Option<f64>` (empty `None`,
  singleton `|x|`, all-zero `0.0`), scaled by the running
  maximum `|x|` in one pass so squares neither overflow
  (two `1e308` values give `1e308`) nor underflow; NaN
  poisons and any infinite element gives `inf`.
  `rmsBy(|x| key)` is the same over an `i64`/`f64` key for
  any element type, closure called once per element.
  `Vec.median()` returns the median of `i64`/`f64` elements as
  `Option<f64>` (empty `None`; even count averages the two
  middles as `a/2 + b/2`, so two `1e308` values stay `1e308`);
  elements are copied to a scratch buffer and sorted there, so
  the receiver's order is untouched, and a NaN element poisons
  the result to NaN. `medianBy(|x| key)` is the same over an
  `i64`/`f64` key for any element type. `Vec.quantile(q)`
  generalizes it: linear interpolation at position
  `q * (len - 1)` over the sorted scratch copy (`median()` is
  `quantile(0.5)`), returning `Option<f64>`; empty, or `q`
  outside `0.0..=1.0` (NaN included), is `None` — `q` is never
  silently clamped. `quantileBy(q, |x| key)` is the same over
  an `i64`/`f64` key for any element type, and its closure
  does not run when `q` is out of range. `Vec.iqr()` is the
  interquartile range `quantile(0.75) - quantile(0.25)` as
  `Option<f64>` (empty `None`, singleton `0.0`, receiver order
  untouched, NaN poisons); `iqrBy(|x| key)` is the same over
  an `i64`/`f64` key for any element type. `Vec.mode()` is
  the most frequent `i64`/`f64` element as `Option<f64>`
  (empty `None`, ties keep the smallest value, receiver
  order untouched, NaN poisons); `modeBy(|x| key)` is the
  same over an `i64`/`f64` key for any element type.
  `Vec.mad()` is the median absolute deviation from the
  median as `Option<f64>` (empty `None`, singleton `0.0`,
  receiver order untouched, NaN poisons); `madBy(|x| key)`
  is the same over an `i64`/`f64` key for any element type.
  `Vec.range()` is max - min as `Option<f64>` (empty `None`,
  singleton `0.0`, receiver order untouched, NaN poisons);
  `rangeBy(|x| key)` is the same over an `i64`/`f64` key for
  any element type. `Vec.trimmedMean(p)` drops
  `floor(p * len)` values from each tail of the sorted scratch
  copy and returns the incremental mean of the rest as
  `Option<f64>` (empty, or `p` outside `0.0..<0.5` with NaN
  included, is `None` — `p` is never silently clamped;
  `trimmedMean(0.0)` is `avg()`, receiver order untouched,
  NaN poisons, and the incremental mean keeps two kept
  `1e308` values at `1e308`). `trimmedMeanBy(p, |x| key)` is
  the same over an `i64`/`f64` key for any element type, and
  its closure does not run when `p` is out of range.
  `Vec.winsorizedMean(p)` is the winsorized sibling: instead
  of dropping the `floor(p * len)` tail values it clamps each
  to the nearest kept value, then returns the incremental
  mean over all `len` values as `Option<f64>` (same `None`
  rules for empty / `p` outside `0.0..<0.5`,
  `winsorizedMean(0.0)` is `avg()`, receiver order untouched,
  NaN poisons). `winsorizedMeanBy(p, |x| key)` is the same
  over an `i64`/`f64` key for any element type, and its
  closure does not run when `p` is out of range.
  `Vec.coefficientOfVariation()` is the population stddev
  divided by `|mean|` as `Option<f64>` — a unitless ratio, not
  a percent (empty is `None`, constant data including all-zero
  and singleton is `0.0`, zero mean with spread is `+inf`, NaN
  poisons, one Welford pass). `coefficientOfVariationBy(|x|
  key)` is the same over an `i64`/`f64` key for any element
  type (owned lent `&T`).
  `Vec.standardError()` is the sample stddev divided by
  `sqrt(len)` as `Option<f64>` (fewer than two elements is
  `None`, constant data is `0.0`, NaN poisons, one Welford
  pass). `standardErrorBy(|x| key)` is the same over an
  `i64`/`f64` key for any element type (owned lent `&T`).
  `Vec.midhinge()` is `(Q1 + Q3) / 2` as `Option<f64>` over
  the same linear-interpolated quartiles as `iqr()` (empty is
  `None`, singleton/constant is that value, NaN poisons,
  receiver order untouched, halves summed so large quartiles
  cannot overflow). `midhingeBy(|x| key)` is the same over an
  `i64`/`f64` key for any element type (owned lent `&T`).
  `Vec.trimean()` is `(Q1 + 2*median + Q3) / 4` as
  `Option<f64>` over the same linear-interpolated quartiles
  and median (empty is `None`, singleton/constant is that
  value, NaN poisons, receiver order untouched, quarter/
  half parts summed so large values cannot overflow).
  `trimeanBy(|x| key)` is the same over an `i64`/`f64` key
  for any element type (owned lent `&T`).
  `Vec.bowleySkewness()` is the robust quartile skewness
  `((Q3 - median) - (median - Q1)) / (Q3 - Q1)` as
  `Option<f64>` in `[-1, 1]` over the same linear-interpolated
  quartiles and median (empty or `Q3 == Q1` -- including
  singleton/constant data -- is `None`, NaN poisons, receiver
  order untouched, differences taken before dividing so large
  values cannot overflow). `bowleySkewnessBy(|x| key)` is the
  same over an `i64`/`f64` key for any element type (owned
  lent `&T`).
  `Vec.kellySkewness()` is the decile counterpart
  `((P90 - median) - (median - P10)) / (P90 - P10)` as
  `Option<f64>` in `[-1, 1]` over the same linear-interpolated
  percentiles (empty or `P90 == P10` -- including singleton/
  constant data -- is `None`, NaN poisons, receiver order
  untouched). `kellySkewnessBy(|x| key)` is the same over an
  `i64`/`f64` key for any element type (owned lent `&T`).
  `Vec.midrange()` is `min / 2 + max / 2` as `Option<f64>`
  over the sorted scratch copy (empty is `None`, singleton is
  that value, NaN poisons, receiver order untouched, halves
  summed so large values cannot overflow). `midrangeBy(|x| key)`
  is the same over an `i64`/`f64` key for any element type
  (owned lent `&T`).
  `Vec.meanAbsoluteDeviation()` is the mean of `|x - mean|` as
  `Option<f64>` over the scratch copy (empty is `None`,
  singleton/constant is `0.0`, NaN poisons, receiver order
  untouched, incremental means both passes so large values
  cannot overflow the sums; distinct from `mad`, which measures
  from the median). `meanAbsoluteDeviationBy(|x| key)` is the
  same over an `i64`/`f64` key for any element type (owned
  lent `&T`).
  `Vec.giniCoefficient()` is the Gini inequality coefficient
  in `[0, (n - 1) / n]` as `Option<f64>` over the sorted
  scratch copy (empty is `None`, equal/all-zero/singleton is
  `0.0`, any negative value or NaN/inf poisons to NaN since
  Gini is defined for non-negative data, receiver order
  untouched, values scaled by the max so huge values cannot
  overflow the sums). `giniCoefficientBy(|x| key)` is the
  same over an `i64`/`f64` key for any element type (owned
  lent `&T`).
  `Vec.herfindahlIndex()` is the Herfindahl concentration
  index, the sum of squared shares `(x_i / sum)^2` in
  `[1/n, 1]`, as `Option<f64>` over the scratch copy (empty
  is `None`, equal shares give `1/n`, one holder gives `1.0`,
  all-zero is `0.0`, any negative value or NaN/inf poisons
  to NaN since shares need non-negative data, receiver order
  untouched, values scaled by the max so huge values cannot
  overflow the sums). `herfindahlIndexBy(|x| key)` is the
  same over an `i64`/`f64` key for any element type (owned
  lent `&T`).
  `Vec.shannonEntropy()` is the Shannon entropy of the
  shares `p_i = x_i / sum`, `-sum(p_i * ln p_i)` in nats, in
  `[0, ln n]`, as `Option<f64>` over the scratch copy (empty
  is `None`, equal shares give `ln n`, one holder, all-zero
  and singleton give `0.0`, zero shares contribute `0`, any
  negative value or NaN/inf poisons to NaN since shares need
  non-negative data, receiver order untouched, values scaled
  by the max so huge values cannot overflow the sums, using
  the portable `kat_log` so WASM matches native).
  `shannonEntropyBy(|x| key)` is the same over an `i64`/`f64`
  key for any element type (owned lent `&T`).
  `Vec.theilIndex()` is the Theil T inequality index
  `(1/n) * sum(r_i * ln r_i)` with `r_i = x_i / mean`, in
  `[0, ln n]`, as `Option<f64>` over the scratch copy (empty
  is `None`, equal shares, all-zero and singleton give `0.0`,
  one holder gives `ln n`, zero terms contribute `0`, any
  negative value or NaN/inf poisons to NaN since ratios need
  non-negative data, receiver order untouched, values scaled
  by the max so huge values cannot overflow the sums, using
  the portable `kat_log` so WASM matches native).
  `theilIndexBy(|x| key)` is the same over an `i64`/`f64`
  key for any element type (owned lent `&T`).
  `Vec.hooverIndex()` is the Hoover (Robin Hood) inequality
  index `0.5 * sum(|x_i - mean|) / sum`, in `[0, (n-1)/n]` —
  the share of the total that would have to move for perfect
  equality — as `Option<f64>` over the scratch copy (empty is
  `None`, equal shares, all-zero and singleton give `0.0`, one
  holder gives `(n-1)/n`, any negative value or NaN/inf
  poisons to NaN since shares need non-negative data, receiver
  order untouched, values scaled by the max so huge values
  cannot overflow the sums).
  `hooverIndexBy(|x| key)` is the same over an `i64`/`f64`
  key for any element type (owned lent `&T`).
  `Vec.palmaRatio()` is the Palma ratio: the share of the
  total held by the top 10% over the share held by the
  bottom 40% (discrete counts `floor(n/10)` and
  `floor(2n/5)`, each at least 1), as `Option<f64>` over
  the scratch copy (empty is `None`, equal shares and
  singleton give `1.0`, all-zero gives `0.0`, a zero bottom
  with a positive top gives `+inf`, any negative value or
  NaN/inf poisons to NaN, receiver order untouched, values
  scaled by the max so huge values cannot overflow).
  `palmaRatioBy(|x| key)` is the same over an `i64`/`f64`
  key for any element type (owned lent `&T`).
  `Vec.atkinsonIndex()` is the Atkinson inequality index
  with aversion epsilon = 0.5,
  `1 - ((1/n) * sum(sqrt(x_i / mean)))^2`, in `[0, 1]`, as
  `Option<f64>` over the scratch copy (empty is `None`,
  equal shares, all-zero and singleton give `0.0`, one
  holder gives `(n-1)/n`, any negative value or NaN/inf
  poisons to NaN since ratios need non-negative data,
  receiver order untouched, values scaled by the max so
  huge values cannot overflow the sums).
  `atkinsonIndexBy(|x| key)` is the same over an
  `i64`/`f64` key for any element type (owned lent `&T`).
  `Vec.quintileRatio()` is the S80/S20 quintile share
  ratio, share of the top 20% over share of the bottom
  20% (discrete count `floor(n/5)`, at least 1, in each
  tail), as `Option<f64>` over the sorted scratch copy
  (empty is `None`, equal shares and singleton give
  `1.0`, all-zero gives `0.0`, a zero bottom with a
  positive top gives `+inf`, any negative value or
  NaN/inf poisons to NaN, receiver order untouched,
  values scaled by the max so huge values cannot
  overflow).
  `quintileRatioBy(|x| key)` is the same over an
  `i64`/`f64` key for any element type (owned lent `&T`).
  `Vec.decileRatio()` is the S90/S10 decile share
  ratio, share of the top 10% over share of the bottom
  10% (discrete count `floor(n/10)`, at least 1, in each
  tail), as `Option<f64>` over the sorted scratch copy
  (empty is `None`, equal shares and singleton give
  `1.0`, all-zero gives `0.0`, a zero bottom with a
  positive top gives `+inf`, any negative value or
  NaN/inf poisons to NaN, receiver order untouched,
  values scaled by the max so huge values cannot
  overflow).
  `decileRatioBy(|x| key)` is the same over an
  `i64`/`f64` key for any element type (owned lent `&T`).
  `Vec.p90p10Ratio()` is the P90/P10 value ratio (not
  shares): the linearly interpolated 90th percentile
  (`pos = q*(n-1)`) over the 10th, as `Option<f64>`
  over the sorted scratch copy (empty is `None`, equal
  values and singleton give `1.0`, all-zero gives
  `0.0`, a zero P10 with a positive P90 gives `+inf`,
  any negative value or NaN/inf poisons to NaN,
  receiver order untouched, values scaled by the max
  so huge values cannot overflow).
  `p90p10RatioBy(|x| key)` is the same over an
  `i64`/`f64` key for any element type (owned lent `&T`).
  `Vec.quartileRatio()` is the Q3/Q1 value ratio (not
  shares): the linearly interpolated 75th percentile
  (`pos = q*(n-1)`) over the 25th, as `Option<f64>`
  over the sorted scratch copy (empty is `None`, equal
  values and singleton give `1.0`, all-zero gives
  `0.0`, a zero Q1 with a positive Q3 gives `+inf`,
  any negative value or NaN/inf poisons to NaN,
  receiver order untouched, values scaled by the max
  so huge values cannot overflow).
  `quartileRatioBy(|x| key)` is the same over an
  `i64`/`f64` key for any element type (owned lent `&T`).
  `Vec.interdecileRange()` is P90-P10: the linearly
  interpolated 90th percentile (`pos = q*(n-1)`) minus
  the 10th, as `Option<f64>` over the sorted scratch
  copy (empty is `None`, equal/singleton `0.0`,
  negatives allowed, NaN poisons to NaN, receiver
  order untouched). `interdecileRangeBy(|x| key)` is
  the same over an `i64`/`f64` key for any element
  type (owned lent `&T`).
  `Vec.quartileDispersion()` is the quartile
  coefficient of dispersion `(Q3-Q1)/(Q3+Q1)` over
  the linearly interpolated quartiles (`pos =
  q*(n-1)`), as `Option<f64>` over the sorted
  scratch copy (empty is `None`, equal positive
  values and positive singleton give `0.0`,
  `Q3+Q1 == 0` is `None`, NaN poisons to NaN,
  receiver order untouched).
  `quartileDispersionBy(|x| key)` is the same over
  an `i64`/`f64` key for any element type (owned
  lent `&T`).
  `Vec.quartileDeviation()` is the semi-interquartile
  range `(Q3-Q1)/2` (computed as `Q3/2 - Q1/2` so
  huge quartiles cannot overflow) over the linearly
  interpolated quartiles, as `Option<f64>` over the
  sorted scratch copy (empty is `None`,
  equal/singleton `0.0`, negatives allowed, NaN
  poisons to NaN, receiver order untouched).
  `quartileDeviationBy(|x| key)` is the same over an
  `i64`/`f64` key for any element type (owned lent
  `&T`).
  `Vec.decileDispersion()` is the decile coefficient
  of dispersion `(P90-P10)/(P90+P10)` over the
  linearly interpolated deciles, as `Option<f64>`
  over the sorted scratch copy (empty is `None`,
  equal positive values and positive singleton give
  `0.0`, `P90+P10 == 0` is `None`, NaN poisons to
  NaN, receiver order untouched).
  `decileDispersionBy(|x| key)` is the same over an
  `i64`/`f64` key for any element type (owned lent
  `&T`).
  `Vec.decileDeviation()` is the semi-interdecile
  range `(P90-P10)/2` (computed as `P90/2 - P10/2`
  so huge deciles cannot overflow) over the linearly
  interpolated deciles, as `Option<f64>` over the
  sorted scratch copy (empty is `None`,
  equal/singleton `0.0`, negatives allowed, NaN
  poisons to NaN, receiver order untouched).
  `decileDeviationBy(|x| key)` is the same over an
  `i64`/`f64` key for any element type (owned lent
  `&T`).
  `Vec.middecile()` is the middecile `(P10+P90)/2`
  (computed as `P10/2 + P90/2` so huge deciles cannot
  overflow) over the linearly interpolated deciles,
  as `Option<f64>` over the sorted scratch copy
  (empty is `None`, equal/singleton gives that value,
  negatives allowed, NaN poisons to NaN, receiver
  order untouched).
  `middecileBy(|x| key)` is the same over an
  `i64`/`f64` key for any element type (owned lent
  `&T`).
  `Vec.midquintile()` is the midquintile `(P20+P80)/2`
  (computed as `P20/2 + P80/2` so huge quintiles cannot
  overflow) over the linearly interpolated quintiles,
  as `Option<f64>` over the sorted scratch copy
  (empty is `None`, equal/singleton gives that value,
  negatives allowed, NaN poisons to NaN, receiver
  order untouched).
  `midquintileBy(|x| key)` is the same over an
  `i64`/`f64` key for any element type (owned lent
  `&T`).
  `Vec.quintileDeviation()` is the semi-interquintile
  range `(P80-P20)/2` (computed as `P80/2 - P20/2` so
  huge quintiles cannot overflow) over the linearly
  interpolated quintiles, as `Option<f64>` over the
  sorted scratch copy (empty is `None`,
  equal/singleton gives `0.0`, negatives allowed, NaN
  poisons to NaN, receiver order untouched).
  `quintileDeviationBy(|x| key)` is the same over an
  `i64`/`f64` key for any element type (owned lent
  `&T`).
  `Vec.quintileDispersion()` is the quintile coefficient
  of dispersion `(P80-P20)/(P80+P20)` over the linearly
  interpolated quintiles, as `Option<f64>` over the
  sorted scratch copy (empty is `None`, and `P80+P20==0`
  is `None` rather than a division by zero;
  equal/singleton gives `0.0` unless that value is `0`,
  negatives allowed, NaN poisons to NaN, receiver order
  untouched).
  `quintileDispersionBy(|x| key)` is the same over an
  `i64`/`f64` key for any element type (owned lent
  `&T`).
  `Vec.interquintileRange()` is the interquintile range
  `P80-P20` over the linearly interpolated quintiles, as
  `Option<f64>` over the sorted scratch copy (empty is
  `None`, equal/singleton gives `0.0`, negatives allowed,
  NaN poisons to NaN, receiver order untouched).
  `interquintileRangeBy(|x| key)` is the same over an
  `i64`/`f64` key for any element type (owned lent
  `&T`).
  `Vec.interpercentileRange()` is the interpercentile
  range `P95-P5` over the linearly interpolated
  percentiles, as `Option<f64>` over the sorted scratch
  copy (empty is `None`, equal/singleton gives `0.0`,
  negatives allowed, NaN poisons to NaN, receiver order
  untouched).
  `interpercentileRangeBy(|x| key)` is the same over an
  `i64`/`f64` key for any element type (owned lent
  `&T`).
  `Vec.percentileDeviation()` is the semi-interpercentile
  range `(P95-P5)/2` (computed as `P95/2-P5/2`, so huge
  percentiles cannot overflow) over the linearly
  interpolated percentiles, as `Option<f64>` over the
  sorted scratch copy (empty is `None`, equal/singleton
  gives `0.0`, negatives allowed, NaN poisons to NaN,
  receiver order untouched).
  `percentileDeviationBy(|x| key)` is the same over an
  `i64`/`f64` key for any element type (owned lent
  `&T`).
  `Vec.percentileDispersion()` is the coefficient of
  percentile dispersion `(P95-P5)/(P95+P5)` over the
  linearly interpolated percentiles, as `Option<f64>`
  over the sorted scratch copy (empty is `None`, and
  `P95+P5 == 0` is `None` too; equal/singleton nonzero
  gives `0.0`, negatives allowed, NaN poisons to NaN,
  receiver order untouched).
  `percentileDispersionBy(|x| key)` is the same over an
  `i64`/`f64` key for any element type (owned lent
  `&T`).
  `Vec.midpercentile()` is the midpercentile
  `(P5+P95)/2` (computed as `P5/2 + P95/2` so huge
  percentiles cannot overflow) over the linearly
  interpolated percentiles, as `Option<f64>` over the
  sorted scratch copy (empty is `None`,
  equal/singleton gives that value, negatives allowed,
  NaN poisons to NaN, receiver order untouched).
  `midpercentileBy(|x| key)` is the same over an
  `i64`/`f64` key for any element type (owned lent
  `&T`).
  `Vec.percentileRatio()` is the P95/P5 value ratio
  (not shares) over the linearly interpolated
  percentiles, as `Option<f64>` over the sorted
  scratch copy scaled by max (empty is `None`,
  equal/singleton gives `1.0`, all-zero gives `0.0`,
  P5 zero with positive P95 gives `+inf`,
  negative/NaN/inf poisons to NaN, receiver order
  untouched). `percentileRatioBy(|x| key)` is the
  same over an `i64`/`f64` key for any element type
  (owned lent `&T`).
  `Vec.octileRatio()` is the P87.5/P12.5 value ratio
  (not shares) over the linearly interpolated
  percentiles, as `Option<f64>` over the sorted
  scratch copy scaled by max (empty is `None`,
  equal/singleton gives `1.0`, all-zero gives `0.0`,
  P12.5 zero with positive P87.5 gives `+inf`,
  negative/NaN/inf poisons to NaN, receiver order
  untouched). `octileRatioBy(|x| key)` is the
  same over an `i64`/`f64` key for any element type
  (owned lent `&T`).
  `Vec.sextileRatio()` is the P83.333/P16.667 value ratio
  (not shares) over the linearly interpolated
  percentiles, as `Option<f64>` over the sorted
  scratch copy scaled by max (empty is `None`,
  equal/singleton gives `1.0`, all-zero gives `0.0`,
  P16.667 zero with positive P83.333 gives `+inf`,
  negative/NaN/inf poisons to NaN, receiver order
  untouched). `sextileRatioBy(|x| key)` is the
  same over an `i64`/`f64` key for any element type
  (owned lent `&T`).
  `Vec.septileRatio()` is the P85.714/P14.286 value ratio
  (not shares) over the linearly interpolated
  percentiles, as `Option<f64>` over the sorted
  scratch copy scaled by max (empty is `None`,
  equal/singleton gives `1.0`, all-zero gives `0.0`,
  P14.286 zero with positive P85.714 gives `+inf`,
  negative/NaN/inf poisons to NaN, receiver order
  untouched). `septileRatioBy(|x| key)` is the
  same over an `i64`/`f64` key for any element type
  (owned lent `&T`).
  `Vec.nonileRatio()` is the P88.889/P11.111 value ratio
  (not shares) over the linearly interpolated
  percentiles, as `Option<f64>` over the sorted
  scratch copy scaled by max (empty is `None`,
  equal/singleton gives `1.0`, all-zero gives `0.0`,
  P11.111 zero with positive P88.889 gives `+inf`,
  negative/NaN/inf poisons to NaN, receiver order
  untouched). `nonileRatioBy(|x| key)` is the
  same over an `i64`/`f64` key for any element type
  (owned lent `&T`).
  `Vec.swapRemove(i)` removes and returns element `i` in O(1) by
  moving the last element into the hole, so order is not kept
  (unlike `remove`, which shifts); any element type moves out,
  out-of-bounds panics like `get`/`set`, and it needs a `var`
  receiver.
  `Vec.lastIndexOf(x)` returns the last matching index (`-1` when
  absent, mirroring `indexOf`'s first match); `i64`/`f64`/`bool`/
  `str` elements only, `==` equality so NaN is never found.
  `Vec.countOf(x)` counts how many elements equal `x` (`0` when
  absent); same element restriction and `==` equality.
  Value forms (slice 107): `xs.count(x)` is exactly `countOf(x)`,
  `xs.find(x)` / `xs.rfind(x)` return `Option<T>` for the first /
  last element equal to `x`, and `xs.position(x)` /
  `xs.rposition(x)` return `Option<i64>` for its index — the
  argument type picks the form, so a closure or fn-typed value
  keeps the predicate meaning (`xs.count(|x| ...)`). The value is
  an equality probe borrowed like `contains` (evaluated once,
  fresh owned drops after the statement, `&T` accepted); elements
  must be `i64`/`f64`/`bool`/`str` or `Eq`, and `find`/`rfind`
  additionally copy-or-`str` like the predicate form. NaN never
  matches. No match is `None` / `0`.
  Fixed arrays `[T; N]` (slice 111) carry the read/search
  family with Vec semantics: `isEmpty()` (always `false` --
  `[T; 0]` cannot be declared), `first()`/`last()`/`get(i)`
  (copy for copy elements, `&T` view otherwise, borrow escape
  is `E_BORROW`; `get` out-of-bounds panics located like
  indexing), and `contains`/`indexOf`/`lastIndexOf`/`countOf`
  plus the value forms `count`/`find`/`rfind`/`position`/
  `rposition` (`==`/`Eq` elements, NaN never matches, probe
  borrowed with `&T` accepted and receiver-then-probe
  evaluation order, `find`/`rfind` copy-or-`str` only).
  Predicate forms (slice 114) mirror Vec too:
  `any`/`all`/`forEach` and `count`/`find`/`rfind`/
  `position`/`rposition` with a closure (copy elements by
  value, owned lent `&T`, short-circuit/reverse scans);
  unknown methods list the array family. Both backends scan
  inline with no allocation. Order family (slice 115)
  mirrors Vec exactly: `isSorted()`/`binarySearch(x)` use
  the `sort()` comparator (`i64`/`f64`/`bool`/`str` or Ord
  elements, other `T` is `E_TYPE`; `f64` total order, NaN
  greatest and never found, leftmost match, probe borrowed),
  and `reverse()`/`swap(i, j)` trade owned slots in place
  dropping nothing, need a `var` receiver (or `&mut`), and
  `swap` bounds panic located like `get`. Transform family
  (slice 116) mirrors Vec exactly: `map(|x| ...)` to a fresh
  `Vec<U>` (closure must return an owned value),
  `filter(|x| bool)` to a fresh `Vec<T>` (copy elements only,
  like Vec -- `str`/owned is pointed `E_TYPE`),
  `fold(init, |acc, x| ...)` moves the accumulator through
  each call (owned elements lent `&T`; receiver, closure,
  then init evaluate in that order, like Vec), and
  `partitionPoint(|x| bool)` binary-searches the
  true->false boundary in O(log n) predicate calls, result
  in `0..=N`. Closure literal or fn-typed value, copy
  elements by value / owned lent `&T`, both backends.
  Aggregates (slice 113) mirror Vec
  exactly: `min()`/`max()` return `Option<T>` for
  `i64`/`f64`/`str` (first element wins, strict improvement
  only -- a leading NaN sticks, later NaNs ignored; `str`
  winner deep-copied), `sum()`/`product()` fold `i64`
  (wrapping) / `f64`, and `avg()` is `Option<f64>` via the
  incremental mean. The `Option` returns stay even though
  `[T; 0]` cannot be declared, so Vec/array code swaps
  freely; other element types are pointed `E_TYPE`.
  `Vec.partitionPoint(|x| bool)` returns the first index where the
  predicate turns false, binary-searched in O(log n) predicate
  calls; the predicate must be true...true false...false (the
  sorted-Vec case: `|x| x < target` is the insertion point,
  `|x| x <= target` lands past duplicates). Any element type
  (owned lent `&T`), result in `0..=len`, empty is `0`, and a
  `val` receiver is fine.
  `Vec.startsWith(other)` / `Vec.endsWith(other)` test prefix/suffix
  against another `Vec<T>` (a `&Vec<T>` also works); `other` is
  borrowed, never moved, an empty `other` is `true`, a longer one
  is `false`, and a temporary argument (literal, `slice(...)`) is
  dropped after the test in `#strict`. Same element restriction.
  `Vec.clone()` returns a fresh owned `Vec<T>` independent of the
  source (mutating or clearing either leaves the other intact);
  elements must be cloneable (slice 36, §6): copy/`str`/plain
  values deep-copy as before, owned elements clone via
  `impl Clone`, nested containers recursively, anything else is
  `E_TYPE` naming the impl — it is also the way to `extend` a
  Vec with itself. `take`/`drop`/`slice` share the rule.
- `Map<K, V>` keys (slice 33): `K` is `i64`/`str`/`bool`, or a
  user struct/enum (generic-struct instantiations included) with
  both `impl Hash for K { fn hash(self) -> i64 }` and
  `impl Eq for K { fn eq(self, other: &K) -> bool }` — a missing
  impl is `E_GENERIC` naming the impl to add, and `Map<K, V>` over
  a type parameter records a hash requirement verified at
  instantiation (`<K: Hash + Eq>` bounds also work). The user hash
  is splitmix-mixed before bucketing; equal keys must hash equal
  (the impl author's contract, like Rust). `set(k, v)` and
  `m[k] = v` move the key in; probe keys (`get`/`getOr`/`has`/
  `remove`/index read) borrow, and a fresh owned probe drops after
  the statement in `#strict`. Borrowed probe arguments accept a
  `&T`/`&mut T` reborrow where `T` is wanted (slice 99: Map probe
  keys and copy-type `getOr` defaults, `Vec.contains`/`indexOf`/
  `lastIndexOf`/`countOf`/`binarySearch` values, `Vec.join`'s
  separator, `fill`/`resize` values), so a `&str` parameter passes
  straight to `m.has(k)` with no clone; owning positions
  (`set`/`push`/`insert`, and the `m[k] = v` index-store key
  itself, slice 117) still reject `&T`/`&mut T` pointedly
  (`E_TYPE`, hint `k.clone()`) in both modes — a borrowed
  store key used to slip through and dangle once its lender
  dropped. Nested `m[&k].push(v)` stays a borrowed probe. Duplicate-key overwrite drops the
  duplicate key; removed/cleared entries drop their keys.
  Compound assignment `m[k] op= v` (slice 55, incl. `m[k]++`/
  `m[k]--`) is the counter idiom: receiver, key, and RHS evaluate
  exactly once in that order, the key is only borrowed (so
  `counts[w] += 1` over a borrowed `w` works in `#strict`), a
  present value updates in place, and a missing key inserts
  `clone(key)` starting from the zero value (`0`/`0.0`/`""`).
  The key type must be cloneable (slice 36 predicate); otherwise
  `E_TYPE` points at `impl Clone` or the getOr/store pattern.
  Value types follow the compound rules (i64/f64, `str` with
  `+=` only).
- Map literals (slice 84): `[k: v, ...]` builds a `Map<K, V>`
  inferred from its entries — `var scores = ["kaity": 3,
  "lily": 1]` — with the expected type guiding each side where
  one exists (`var m: Map<str, Vec<i64>> = ["xs": [1, 2]]`,
  `take([:])` under a `Map<str, i64>` parameter). `[:]` is the
  empty map and, like `[]` for Vec, takes its type from context:
  an expected type, or (slice 85) the first later use in the same
  block that fixes the element types — `var scores = [:]` then
  `scores["kaity"] = 3`, `var xs = []` then `xs.push(1)`;
  push/insert/set/fill/resize/extend/contains, map
  set/getOr/index-store (incl. the `counts[w] += 1` counter), and
  whole assignment all count, including inside nested blocks and
  loops. With no fixing use (a push inside a closure does not
  count) bare `[]`/`[:]` is pointed `E_GENERIC` (annotate, seed
  an entry, or store into it first). Entries insert left to right, key then value
  (slice 77 order on both backends), duplicate keys keep the
  last value, and keys/values move in under the usual
  ownership rules. Mixed key/value types name both types;
  a key type without `impl Hash` + `impl Eq` gets the same
  `E_GENERIC` as an annotated `Map<K, V>` declaration.
- `Map.keys()` returns a fresh owned `Vec<K>` (`str` keys
  deep-copied, copy/plain-value keys copied bitwise, independent
  of the Map; non-cloneable owned keys are `E_TYPE` (slice 36:
  cloneable keys collect clones), observe them lent via
  `forEach` instead);
  `Map.values()` returns a
  fresh `Vec<V>` of cloned values (slice 36); non-cloneable
  owned `V` is `E_TYPE`.
  Both are in unspecified hash-slot order; `sort()` for order.
  Map iteration is `for k, v in m { ... }` (slice 56): hash-slot
  scan in `keys()`/`forEach` order, `k`/`v` read-only views in
  `#strict` (owned key/value cannot move out), the Map loaned
  for the loop (body cannot mutate it), a fresh temporary Map
  owned and dropped at loop end, break/continue/labels/defer/
  return work; one name is pointed `E_TYPE` (keys alone:
  `for k in m.keys()`). Generic `Map<K, V>` foreach
  monomorphizes.
  `Map.clone()` returns a fresh owned `Map<K, V>` independent of
  the source (mutating or clearing either leaves the other
  intact); keys/values clone (slice 36), non-cloneable owned
  `K`/`V` is `E_TYPE`. `Map.extend(other)` merges
  another `Map<K, V>` in place: `other` moves in (any value type,
  owned included), duplicate keys overwrite like `set()` (the old
  value drops in `#strict`), self-extend is `E_BORROW` (use
  `m.extend(m.clone())`), and a `var` receiver is required.
  `Map.retain(|k, v| ...)` filters in place: key and value are lent
  to the predicate (`&str` / `&V` when owned, copy values by value),
  any value type works, removed entries drop in `#strict` (slots
  zeroed for the GC in `#nonstrict`, tombstones keep probe chains
  intact), and a `var` receiver is required.
  `Map.any(|k, v| ...)` / `Map.all(|k, v| ...)` /
  `Map.count(|k, v| ...)` are the read-only counterparts (same
  lending, any value type): `any`/`all` short-circuit on the first
  deciding entry, an empty Map gives `any=false`, `all=true`,
  `count=0`, and no `var` receiver is needed.
  `Map.forEach(|k, v| { ... })` is the effect-only counterpart:
  a void block closure per entry (same lending), expression
  closures are `E_TYPE`, `val` receiver fine.
  `Map.capacity()` returns allocated table slots (`>= len`, 0
  when empty; the table grows at 70% load, so room before a
  rehash is about `0.7 * capacity`). `Map.reserve(n)` ensures
  room for `n` more new keys without rehashing (`n <= 0` is a
  no-op, huge `n` OOM-panics; a rehash it triggers reclaims
  tombstones, possibly at the same capacity) and
  `Map.shrinkToFit()` rehashes to the smallest table holding
  `len` at 70% load (empty frees the table, capacity 0).
  Nothing drops; `reserve`/`shrinkToFit` need a `var` receiver.
- Arithmetic: `i64` `+ - *` and unary `-` wrap modulo 2⁶⁴; `<<`
  wraps, `>>` is arithmetic, shift count outside `0..=63` panics;
  `/`/`%` by zero and `INT64_MIN / -1` panic (exit 101, trap on
  WASM). Indexing is bounds-checked the same way. `f64` is IEEE.
  `bool` orders `false < true` (slice 48, direct and generic);
  `%`/`%=` are i64-only (`f64` `%=` is `E_TYPE`, never a backend
  ICE/`frem` split). `toI64` saturates on both backends (NaN ->
  0, clamp to `INT64_MIN`/`MAX`, truncate toward zero), `min`/
  `max` propagate NaN from either side, and `abs(-0.0)` is
  `-0.0` (C `kat_fabs` semantics) on both backends.
- Strings are UTF-8 and byte-indexed; no stdlib call splits a UTF-8
  sequence (`substring` snaps inward to character boundaries).
  Strings are not iterable.

## 4. Control flow

- `if`/`else if`/`else`, also as an expression (else required,
  branches are single expressions, one result type; a value moved in
  either branch counts as moved after, a yielded borrow holds its
  loan).
- `while`, `for i in a..b` / `a..=b`, `for x in xs`,
  `for i, x in xs` (array/Vec, iterated in place, evaluated once;
  `for k, v in m` iterates a Map's entries, slice 56, §3;
  owned elements are read-only views in `#strict`; Chan drains
  until closed, elements owned). `for x in it` also drives a
  user iterator: `impl Iterator<Item> for T { fn next(&mut self)
  -> Option<Item> }` (slice 34, both backends) — next() is called
  until `None`, the index counts yields, elements are owned by
  the binding (dropped per iteration unless moved out, like Chan
  recv). The iterator must be a mutable place (`var`, field of a
  `var`, `&mut`) or a fresh temporary the loop owns, mutates, and
  drops at the end; a `val` is `E_IMMUTABLE` in `#strict`, and
  the body cannot touch the iterator (mutably loaned for the
  loop). Generic-struct impls (`impl Iterator<A> for Bag<A>`)
  monomorphize. `Item` cannot be a borrow. A generic
  `T: Iterator` bound proves `next()` exists but cannot name
  `Item`, so iterating `T` is pointed `E_TYPE` until associated
  types land.
- `match` over enum/`Option`/`Result`/`i64`/`bool`/`str`, statement
  or expression. Scrutinee is read, never moved, evaluated once.
  Patterns: literals, `Enum.Variant`, `Enum.Variant(name)` (payload
  view; moving it out is a partial-move error), bare `Variant` /
  `Variant(name)` resolved against the scrutinee enum (slice 93;
  mixed freely with the qualified spelling, a bare name that is a
  top-level const stays a const pattern, a bare name that is no
  variant of the scrutinee is pointed `E_NAME` with did-you-mean,
  never a catch-all), `Some(name)`/`None`/
  `Ok(name)`/`Err(name)` for `Option<T>`/`Result<T, E>` (slice 58;
  qualified `Option.Some(name)` also accepted, wrong-family patterns
  and `None(name)` are pointed `E_MATCH`, generic `Option<T>` binds
  `T`; a user enum may own those variant names -- `enum Shape
  { None, Dot }` matched with bare `None =>` resolves against the
  scrutinee like any bare variant, slice 97), or-patterns with
  `|`, `_`.
  Exhaustiveness is proven; missing/duplicate/unreachable arms are
  `E_MATCH`. Matching `f64`/struct/array is an error. An arm may
  carry a guard (slice 57): `Shape.Circle(r) if r > 1.0 => ...` --
  the guard is a `bool` expression that sees the payload binding
  and runs only when the pattern matches. A guarded arm never
  counts toward exhaustiveness (its guard can fail), so a pattern
  may repeat after a guarded arm, while a duplicate after an
  unguarded arm stays `E_MATCH`. The guard cannot move owned
  values (`E_MOVE`: later arms would read the moved-from value);
  borrow or clone instead. Copy-payload bindings are copies on
  both backends, so mutating the scrutinee in a guard or arm body
  cannot change the binding.
- `if let <pat> = <expr> [if <guard>] { } [else { } | else if
  ...]`, `while let <pat> = <expr> [if <guard>] { }`, and the
  value form `if let <pat> = <expr> { a } else { b }` (slice 60)
  are the one-case match: they desugar to a two-arm match
  (pattern arm + synthetic `_` arm), so pattern validity,
  payload views, guard rules, move/loan merging and both
  backends are exactly match's. The scrutinee is a pipe
  expression (like match, so `else` is the branch, never
  orelse; parenthesize an orelse scrutinee), read never moved,
  evaluated once per test -- per iteration for `while let`,
  whose `break`/`continue`/label/`defer` keep loop meaning.
  `if let _` / `while let _` is `E_MATCH` (tests nothing);
  `while`/`while let` with an `else` is pointed `E_PARSE`.
  The synthetic else arm is legal even when the pattern covers
  every value (single-variant enum). `let` is contextual, not
  a keyword: it starts a pattern head only after `if`/`while`
  when a pattern can follow, so `val let = true; if let { }`
  and `if let == true { }` still parse as conditions.
- `defer <stmt>` runs at scope exit — fallthrough, `return`,
  `break`, `continue`, and `?` early return — innermost scope first,
  LIFO within a scope. Reads see values at exit time. In `#strict`
  an owned variable a defer reads is pinned: moving it before scope
  exit is `E_MOVE`. Defers do not run on `exit()` or panic.
- `spawn expr` / `spawn { ... }`, `chan<T>(cap?)`, `select` with
  optional `timeout(ms)` arm, `parallel for` (one thread per
  element, joins). Threads are detached; join through channels.
  WASM runs `spawn` inline (a blocking unbuffered rendezvous panics
  honestly). Threading rules: §8.

## 5. Ownership, borrowing, move, drop (`#strict`)

`#nonstrict` skips this whole section; aliasing is fine and the GC
reclaims. Type errors apply in both modes.

### 5.1 Move and borrow

- Owned types **move** on assignment, pass-by-value, and return.
  Use after move is `E_MOVE`. Reassigning a `var` reinitializes it.
- `&x` borrows immutably, `&mut x` mutably (`var` only). Parameters
  declare which they take (`fn f(s: &str)` borrows, `fn f(s: str)`
  consumes). Call sites **auto-borrow** `&T` parameters; `&mut`
  stays explicit (`bump(&mut n)`; `bump(n)` is a pointed error).
  Auto-borrow applies to places (`x`, `p.field`, `xs[0]`) and to
  temporaries (slice 102): `show(Point { x: 1, y: 2 })`,
  `show(makePoint())`, `show(mk().a)`, `area(Dot)`, `deref(41)`
  spill the temporary to a statement temp that drops at the
  semicolon (generic inference binds `T` from a temporary too).
  A borrow carried out of such a call may not outlive the
  statement — `val q = id(makeStr())`, assigning/returning/
  storing it, or yielding it from a match arm is a pointed
  `E_BORROW` (bind the value to a `val` first); using it within
  the statement is fine, and a `str` literal is static storage
  with no lender. `&mut` never auto-borrows: a temporary passed
  to `&mut T` is a pointed `E_BORROW` (bind a `var`, pass
  `&mut` that), and explicit `&Shape.Dot` / `&Point { ... }`
  stays `E_BORROW` — the auto-borrow spelling is the way.
- While a `&mut` borrow lives, the owner cannot be used or moved.
  While any borrow lives, the owner cannot be moved, `&mut`-borrowed,
  or assigned — including fields and elements (`E_BORROW`).
- Writing through a borrow needs `&mut`. Assigning a value to a
  `&mut T` place writes through to the owner; assigning a `&mut T`
  rebinds the reference and needs a `var` binding.
- **`&mut T` moves; `&T` copies.** Aliasing a mutable borrow is
  rejected wherever `#strict` rules apply: binding, passing, or
  returning a `&mut` consumes the source binding. (Downgrading
  `&mut T` to `&T` where `&T` is expected is allowed and copies the
  downgraded view.)
- A borrow lives until the end of the scope of the variable holding
  it (lexical, conservative — no lifetimes in signatures, no NLL, no
  reborrowing chains, borrows of whole variables/places only).
- No partial moves: consuming an owned field/element (`eat(p.name)`,
  `eat(xs[0])`) is `E_MOVE`. `swap(a, b)` exchanges two mutable
  places of the same type instead.
- Branch merging is conservative over fall-through paths: moved
  in a branch that can reach the join = moved after. A diverging
  branch (every path ends in `return`/`break`/`continue`/
  `panic`/`exit`) never reaches the join, so guard clauses work:
  `if len(s) == 0 { return s }` leaves `s` usable afterwards.
  Reinitialization counts in the merge: moved before an `if`/`match`
  but reassigned on every fall-through branch/arm is live after.
  Moving an outer owned value inside a loop is legal iff it is
  reinitialized before the loop can repeat — `out.push(cur);
  cur = ""` — including before any `continue` (labeled or not) that
  would repeat with it moved; otherwise `E_MOVE` at the move (or at
  the offending `continue`). A `break` while moved leaves it moved
  after the loop until reassigned. Moves in a `while` condition stay
  `E_MOVE`: the condition re-runs before any body reassign.
- A borrow hidden inside a struct/array, or handed back by a call,
  carries its lender: returning `Box { r: &local }`, outliving the
  lender, or mutating the lender while the aggregate lives are
  errors. Call results are assumed to possibly return their borrow
  arguments (conservative). Provenance only sticks to a stored
  type that can hold a borrow: storing an owned value computed
  from a borrow (`out.push(csvRow(&row))`, `m.set(k, text(&row))`)
  stores no borrow and is not an escape, exactly as at binding,
  assignment, and return.
- Borrow of a temporary is `E_BORROW` ("bind the value to a var
  first"). Assigning into a temporary is `E_ASSIGN`.
- `val` cannot be reassigned, including fields/elements
  (`E_IMMUTABLE`).

This is a real checker over the AST, but it is **not** Rust's borrow
checker: no lifetimes, no partial moves, no reborrowing chains.
No fake safety: a hole is fixed, or the feature is rejected at
compile time with a pointed error (`AGENTS.md`).

### 5.2 RAII drop

In an all-`#strict` binary, owned values are freed deterministically
at scope exit (RAII): strings, `Vec`, `Map`, structs, arrays,
payload enums (tag-switched drop glue), `Option`/`Result` payloads,
and closure environments.

- Drop runs on every exit path — fallthrough, `return`, `break`,
  `continue`, `defer` interplay, and `?` early return — through a
  single cleanup path, LIFO, innermost scope first.
- Overwriting a `var` drops the old value first; self-assignment is
  safe. A moved-from local is not dropped (drop flags track
  conditional moves: a value moved in only one if/match arm, an
  `else err ->` fallback, or the RHS of `&&`/`||` is still dropped
  on the path that did not move it; see `INVARIANTS.md`).
- `allocLive() -> i64` reports live registered allocations, so leak
  freedom is observable from Kat code: owned locals return the count
  to its baseline at scope exit, while shared handles (`Mutex`,
  `Chan`) stay counted while reachable.
- In a mixed program (any `#nonstrict` file), drop glue is disabled
  and the GC owns allocations instead (§7). In `#nonstrict`, the
  mark-sweep collector reclaims; GC builtins (`gcCollect`, `gcLive`,
  `gcCollections`, `gcPauseMaxMs`, `gcPauseAvgMs`) are `#nonstrict`
  only — calling them in `#strict` is `E_GC`.
- **Staged:** user-defined `Drop` trait (§9); today drop is
  compiler-generated glue only. The `#nonstrict` collector (the
  Purr Collector) is generational + incremental mark-sweep,
  thread-safe: per-thread TLAB bump allocation + size-class free
  lists (no global alloc lock on the fast path), minor collections
  over an adaptive nursery (256 KiB default, grows/shrinks by
  measured minor pause; `KAT_GC_THRESHOLD` env forces a size and
  disables adaptation; `KAT_GC_STRESS=1` is a collect-at-every-
  allocation torture mode) marking only
  young objects from precise per-thread shadow-stack roots +
  bounded conservative stack/register scan + dirty cards
  (card-table remembered set, write barrier in `#nonstrict`
  codegen only), tenure-in-place promotion, major marking in
  bounded stop-the-world slices with Dijkstra insertion barrier
  and incremental sweeping. Objects never move. Safepoints at
  allocation/statement boundaries; threads blocked in
  channel/mutex/sleep counted as parked. Pause stats (stop-the-
  world durations incl. park wait) via `gcPauseMaxMs`/
  `gcPauseAvgMs`. Concurrent marking is roadmap, not landed.

### 5.3 Closures: `fn`, `fnborrow`, `fnmove`

Closure values have three internal kinds (the `fnborrow`/`fnmove`
spellings appear in diagnostics; user syntax writes `fn(T) -> U`):

- Plain `fn(T) -> U`: captures copy values by copy (and owned values
  only via `move`). The environment is refcounted; the value copies,
  may be stored in containers, passed, and returned.
- `fnborrow(T) -> U`: a closure capturing owned values by immutable
  borrow in `#strict`. The loan is tracked; it is **local-only** —
  it cannot be stored in a container, returned, or used where a
  plain `fn(...)` is expected (`E_BORROW`), because it could escape
  the scope its captures live in. One exception: a closure
  **literal** handed directly to a synchronous builtin consumer
  (`Mutex.lock` / `RwLock.read`/`write`, Vec/Map/Option/Result
  combinators) is invoked before the call returns and never
  stored, so it may borrow-capture owned values
  (`ys.map(|x| x + xs[0])`, `m.lock { d => d += cfg.w }`).
  Move captures stay call-once there (a combinator may call many
  times), and a user function taking `fn(T) -> U` still rejects
  borrow captures — it could store the closure.
- `fnmove(T) -> U`: a `move |x| ...` closure capturing owned values
  by move. It is **call-once** and never copies: calling it consumes
  the binding in `#strict`; calling through a field/index is
  `E_MOVE` (bind it to a `val` first). `spawn` takes a
  `fnmove() -> void`.
- Captures are read-only in `#strict`: assigning to a captured
  name (including `+=`, `++`, field assign, `swap`) is
  `E_IMMUTABLE` naming the capture mode (copy / immutable borrow
  / moved in), never a claim that the outer binding is a `val`.
  In `#nonstrict` the same assignment writes the closure's own
  copy and the outer binding never changes (no Go/JS-style
  capture by reference); that warns `W_CAPTURE_MUT` once per
  capture. Borrow captures alias the outer value, and mutating
  methods on copy captures are handles (`chan` send), so neither
  warns (slice 100).
- Environment ownership (`#strict`, both backends): the env is
  refcounted and carries a destructor; owned captures drop when
  the last closure copy dies (or after the `spawn` body /
  `parallel for` join), unless the body moved them out.
  Borrow captures belong to the lender and are never dropped
  by the env. Scoped combinator/lock literals (invoked
  synchronously, never stored) drop their env at statement
  end / abrupt exit / per while-condition iteration, with
  capture snapshots in source evaluation order (slice 26).

## 6. `Option<T>`, `Result<T, E>`, and `?`

Identical in both modes. Constructors: `Some(v)`, `None`, `Ok(v)`,
`Err(e)`. See `examples/errors.kat`.

- Inference (slice 59): the expected type — annotation, parameter,
  return, struct field, assignment target — propagates into
  match/if-expression arms and array elements, so
  `val o: Option<i64> = if c { None } else { Some(1) }`,
  `val xs: Vec<i64> = []`, and bare enum variants under an enum
  expectation all type — unit (`val c: Color = Red`, slice 59)
  and payload construction alike (`val s: Shape = Circle(2.0)`,
  slice 94; parameter/return/assignment/struct-field/Vec
  element/nested payload too, normalized to the qualified node;
  a local or fn of the same name wins). With no expectation a
  bare variant still resolves when exactly one visible enum
  owns the name (`val d = Dot`, `val b = Box(3)`, `[Dot,
  Box(2)]`, slice 103); several visible owners are pointed
  `E_NAME` ambiguity listing the qualified spellings, a sole
  private owner is `E_VIS`, and a wrong expectation resolves
  then mismatches as `E_TYPE` naming both sides. Without an expectation, arms/elements
  infer from each other: `[None, Some(1)]`,
  `if c { Ok(1) } else { Err("x") }` (the two halves complete
  each other), `if c { Red } else { Color.Blue }`. A constructor
  against a concrete wrong-family expectation is pointed `E_TYPE`
  (`None` where `i64` is expected); with no way to infer it stays
  `E_GENERIC` with the annotate hint.
- Generic-call inference (slice 61): an unbound type parameter in
  a parameter type is a wildcard while checking that argument,
  so `has(Some("x"))` infers `T = str`, `first([1, 2])` infers
  `T = i64`, and nested constructors refine leaf by leaf.
  Arguments that cannot infer alone (`None`, `Err(e)`, `[]`)
  defer and recheck once a sibling argument pins the parameter
  (`unwrapOr(Err("e"), 9)`, `pick(None, 42)`); a deferred nested
  generic struct/call still pins what it inferred. The expected
  return type also pins (`val o: Option<i64> = first([])`), and
  generic struct fields infer identically (`Box { a: None,
  b: 5 }` for `struct Box<T> { a: Option<T>, b: T }`). Nothing
  pinning a parameter (`has(None)`, bare `first([])`) is a
  pointed `E_GENERIC` naming it, with the explicit-type-argument
  hint; conflicting arguments name both types.
- Explicit type arguments on type-qualified calls (slice 69):
  `Vec<i64>.new()`, `Map<str, i64>.new()`, `Chan<i64>.new()` and
  generic associated fns (`Pair<i64, str>.make(...)`) pin the
  type arguments at the call site, so no annotation is needed
  in argument/return position (joining `id<i64>(x)`,
  `Pair<i64,str> { ... }`, `vecNew<i64>()`). Wrong count,
  unknown/private type argument, non-generic associated fn, or
  an argument disagreeing with the explicit seed is pointed
  `E_GENERIC`/`E_NAME`/`E_VIS`; the cannot-infer hint names
  this form. Comparisons still parse as comparisons.
- Typed constructors for the remaining builtin generic types
  (slice 70): `Chan<T>.new(capacity)` (buffered, like
  `chan<T>(cap)`), `Mutex<T>.new(v)` / `RwLock<T>.new(v)`
  (like `mutex<T>(v)` / `rwlock<T>(v)`, same Send/Sync rules),
  `Option<T>.Some(v)` / bare `Option<T>.None`,
  `Result<T, E>.Ok(v)` / `Result<T, E>.Err(e)`, and
  `AtomicI64.new(v)` / `AtomicBool.new(v)` (not generic).
  Untyped `Option.Some(v)` infers like `Some(v)` and an
  annotation pins `Mutex.new(v)` / `Chan.new(cap)`; without
  either, `Mutex.new(v)` is pointed `E_GENERIC` naming the
  typed form. A payload constructor written bare
  (`Option<i64>.Some`) is pointed `E_NAME`. Explicit type
  arguments win over an annotation; a mismatch is still
  `E_TYPE`, never a silent retype.

```kat
#strict
fn parseAge(s: str) -> Result<i64, str> {
    if len(s) == 0 { return Err("empty") }
    return Ok(len(s))
}
fn doubleAge(s: str) -> Result<i64, str> {
    val age = parseAge(s)?
    return Ok(age * 2)
}
```

- `expr?` unwraps `Some`/`Ok`, or returns `None`/`Err` from the
  enclosing function early (running defers and drops). The enclosing
  function must return a matching `Option`/`Result`. For
  `Result`, the error type must match or convert:
  `impl From<Inner> for Outer { fn from(value: Inner) -> Outer }`
  lets `?` cross from `Result<_, Inner>` to a fn returning
  `Result<_, Outer>` / `! Outer`, calling the conversion on the
  Err path only (after defers/drops, both backends; slice 30).
  Several `From<Source>` impls may coexist for one target;
  explicit `Outer.from(x)` works with exactly one impl and is
  pointed `E_TRAIT` when ambiguous. A missing impl is `E_TRY`
  with the exact impl to add in the hint; wrong signature,
  identity `From<T> for T`, and duplicate source are `E_TRAIT` /
  `E_REDECLARE`. Misuse is `E_TRY`. Generic impls (slice 39)
  declare parameters by use on either side —
  `impl From<Wrap<T>> for MyErr`, `impl From<T> for Wrap<T>`,
  `impl From<str> for Wrap<T>` — and `?` matches by unification,
  monomorphizing the conversion per error-type pair on both
  backends (including inside a generic caller, whose clone
  substitutes the conversion's type arguments). Type parameters
  are single uppercase letters; a longer unknown source name is
  `E_NAME`, never a blanket conversion. Overlapping impls
  (`From<Wrap<T>>` beside `From<Wrap<i64>>`, blanket `From<T>`
  beside anything) are `E_REDECLARE` at the impl, while
  non-overlapping patterns (`From<Pair<T,T>>` beside
  `From<Pair<i64,str>>`) coexist and `?` picks by shape.
  Requirements the conversion body places on a parameter are
  validated at the `?` site.
- Safe access (slice 73): `e?.a.b(c)` on `e: Option<T>` runs the
  whole member chain -- fields, method calls, indexes, trailing
  lambdas, argument side effects included -- only on `Some`, and
  yields `Option<chain type>`; on `None` nothing in the chain
  runs. It desugars in the parser to `e.map(|v| v.a.b(c))`, so
  move/drop rules are `map`'s on both backends (the receiver
  moves in `#strict` when the payload is owned; a borrowed
  `&Option<T>` receiver stays usable), except a chain ending in
  `Option<V>` flattens to `Option<V>` (lowered to `andThen`,
  Kotlin-style) so `a?.b?.c` chains through nullable fields;
  plain `.map` keeps nesting, and wrapping the chain result in
  `Some(...)` keeps the nested value. Pair it with the fallback:
  `p?.x else 0`. `?.` is Option-only: on `Result` (the error
  would be lost) or a plain value it is pointed `E_TYPE` at the
  `?.`, a void chain is `E_TYPE` (no `Option<void>`; use
  `if let Some(v) = opt { v.notify() }`), and an owned field
  still cannot move out of the payload (`p?.name` is the
  partial-move `E_MOVE`; `p?.name.clone()` is the spelling).
  `(p?.x)?` propagates the `None`; `(p?).x` stays try-then-field.
  Inside a generic fn, a trait-bound method through `?.` (or
  `.map(|v| v.label())`, a captured type parameter, or a nested
  closure) resolves against the enclosing bound (slice 83);
  generic-struct owner bounds (`struct Box<T: Named>`) likewise
  apply inside the struct's methods, closures included.
- Combinators implemented today (camelCase, receiver moves in
  `#strict` when the payload is owned — except the variant
  tests `isSome`/`isNone`/`isOk`/`isErr`/`isSomeAnd`/`isOkAnd`/
  `isErrAnd`, which borrow; a temporary receiver's payload
  drops after the test):

  | Method | On | Meaning |
  |---|---|---|
  | `isSome()` / `isNone()` | `Option` | test variant |
  | `isOk()` / `isErr()` | `Result` | test variant |
  | `isSomeAnd(\|v\| bool)` | `Option` | Some and predicate (payload lent as `&T`; short-circuit) |
  | `isOkAnd(\|v\| bool)` / `isErrAnd(\|e\| bool)` | `Result` | Ok/Err and predicate (same lending) |
  | `unwrap()` | both | payload, or panic (`unwrap of None`/`Err`) |
  | `expect("msg")` | both | payload, or panic with `msg` |
  | `unwrapOr(default)` | both | payload or default (discarded `Err` payload / unused default dropped in `#strict`) |
  | `map(\|v\| ...)` | both | transform payload, keep `None`/`Err` |
  | `unwrapOrElse(\|\| ...)` | both | lazy default; `Result` closure receives the error |
  | `mapErr(\|e\| ...)` | `Result` | transform error, keep `Ok` |
  | `andThen(\|v\| ...)` | both | chain same family; `Result` keeps error type |
  | `okOr(err)` / `okOrElse(\|\| err)` | `Option` | convert to `Result` (lazy error for `okOrElse`) |
  | `withContext("msg")` | `Result<T, str>` | prepend context to the error |
  | `filter(\|v\| bool)` | `Option` | keep `Some` only if predicate holds (owned payload lent as `&T`; rejected payload dropped) |
  | `ok()` / `err()` | `Result` | convert to `Option<T>` / `Option<E>`, dropping the other side |
  | `flatten()` | both | `Option<Option<T>>` → `Option<T>`; `Result<Result<T,E>,E>` → `Result<T,E>` (non-nested is pointed `E_TYPE`) |
  | `inspect(\|v\| ...)` | both | side-effect tap on `Some`/`Ok`: payload lent as `&T`, closure must return `void`, receiver passes through unchanged |
  | `inspectErr(\|e\| ...)` | `Result` | same tap on `Err` (on `Option` it is pointed `E_NAME`) |

  Wrong-family tests (`Option.isOk`, `Result.isSome`) are pointed
  `E_NAME` errors naming the right method.
- `impl Display for T { fn display(self) -> str }` drives
  `println`/`print`/`strOf`/interpolation (slice 31, both
  backends): the returned owned `str` drops after use in
  `#strict`, an enum's impl overrides variant-name rendering,
  generic-struct impls monomorphize, and a type with no impl
  is a pointed error naming the impl to add. Generic code
  prints `T` via a `T: Display` bound (or the print
  requirement for scalar/enum instantiations).
- Aggregates render natively (slice 88, both backends):
  `println(xs)` on `Vec`/array/struct prints `[1, 2]`,
  `["a", "b"]` (str quoted nested, bare at top level),
  `P { x: 1, name: "kaity" }`, recursively through fields,
  elements and `Option`/`Result`/enum payloads
  (`Some([1, 2])`, no longer `Some(...)`; an unrenderable
  payload such as `fn` keeps `Name(...)`). A nested Display
  impl wins over structural rendering. `Map` renders sorted
  by key (slice 91) in the map-literal spelling —
  `["ana": 7, "kaity": 15]`, `[:]` when empty — never in
  hash-slot order: natural order for `i64`/`bool`/`str` keys,
  `impl Ord` cmp when the key has one, else by rendered key
  text, byte-identical on both backends. A struct with an
  unrenderable field (or a Map with an unrenderable key or
  value) is a pointed error naming the part. C99 renders through
  recursive `kat_show_*` helpers (recursive structs work);
  LLVM inlines rendering per type, so recursive types are
  pointed `E_TOOLCHAIN` there. Rendered strings are owned
  and drop after use in `#strict`.
- `impl Eq for T { fn eq(self, other: &T) -> bool }` drives
  `==`/`!=` (slice 32, both backends), overriding structural
  equality everywhere it recurses (struct fields, enum payloads,
  `Vec`/`Option` elements), and `Vec.contains`/`indexOf`/
  `lastIndexOf`/`countOf`/`dedup`/`startsWith`/`endsWith` accept
  Eq (or structurally equatable) elements; the probe value is
  borrowed, a fresh one drops after the statement.
  `impl Ord for T { fn cmp(self, other: &T) -> i64 }`
  (negative/zero/positive) drives `< <= > >=` (overriding enum
  declaration order) and `Vec.sort`/`isSorted`/`binarySearch`;
  ordering a struct with no impl is `E_TYPE` naming the impl to
  add. `sort()` is not stable: equal elements may reorder
  (`sortBy` is the stable one), so `dedup()` after `sort()`
  keeps an unspecified representative. Generic code compares
  `T` via `T: Eq`/`T: Ord` bounds (or the eq/order requirement
  for structural/scalar instantiations); generic-struct impls
  monomorphize.
- `impl Error for E { fn message(self) -> str }` drives the
  fallible-main report (slice 31): `fn main() -> i64 ! E`
  returning `Err(e)` prints `error: <e.message()>` to stderr
  and exits 1; without an impl it prints bare `error`
  (`str`/`Error`/`AnyError` errors print themselves).
  `source` is the optional second method (slice 35, both
  backends): `fn source(self) -> Option<str>` names the
  cause, the fallible-main report prints `caused by: <cause>`
  under the message when it returns `Some`, and an impl that
  omits it gets a synthesized default returning `None` (like
  Rust's `Error::source`), so `e.source()` and `T: Error`
  bounds work whether or not a cause is named. The cause is
  a message string, not a boxed error — Kat has no trait
  objects yet. Wrong return/self/arity is `E_TRAIT` (trait
  signatures are exact-arity for every trait). Parameter
  types are exact too (slice 38): `other: T`, `other: &mut T`
  or another type in an Eq/Ord impl, a wrong parameter type
  in a user trait, and a generic method inside a trait impl
  (`fn eq<U>`) are all `E_TRAIT` at the parameter/method
  span with expected/got — wiring and bound calls use the
  declared types, so a loose impl is never an ICE or a
  wrong-shape read in either backend. `Self` in a signature
  is the impl type (generic impls included) and substitutes
  as a whole word only.
- `impl Clone for T { fn clone(self) -> T }` and
  `impl Default for T { fn default() -> T }` (slice 36, both
  backends). Cloneable = copy/`str`/plain-value (bitwise or
  deep-copied, refcounted copies retained), a user
  `impl Clone`, or `Vec`/`Map`/`Option`/`Result`/array of
  cloneable parts; `x.clone()` borrows `x` and returns a
  fresh owned value for every cloneable type, and
  `Vec.clone/take/drop/slice` + `Map.clone/keys/values`
  collect clones of owned elements instead of rejecting
  them. `<T: Clone>` is satisfied by every cloneable type
  (slice 37: copy/`str`/`Vec` included — `x.clone()` on a
  bound parameter lowers to the impl or the builtin clone
  per concrete type); `x.clone()` on an unbounded type
  parameter records a clone requirement validated at
  instantiation, like `==`. Defaultable =
  `i64`/`f64`/`bool`/`str` (`0`/`0.0`/`false`/`""`), empty
  `Vec`/`Map`, `None`, array of defaults, or a user
  `impl Default`; `T.default()` inside a generic (bound or
  requirement-recorded), `i64.default()`-style builtin
  defaults, and `Option`/`Result.unwrapOrDefault()`
  (default built only on `None`/`Err`, `Err` payload drops)
  use it, `<T: Default>` accepts builtin defaults too.
  Structs/enums are never auto-cloned/auto-defaulted.
  Wrong return/self/arity/parameter type is `E_TRAIT`.
- **Staged (designed in `AGENTS.md`, not implemented):**
  guard early-exit binding, per-module enum errors
  (IoError/JsonError/HttpError/NetError). Ignored `Result`/`Option`
  statements warn `W_MUST_USE` (§10). FFI errno/null becoming typed `Result`/`Option`
  is likewise staged; today FFI returns raw scalars (§7.2) and
  stdlib file/TCP failures use documented sentinels (`""`, `bool`,
  `-1`).
- Recoverable failures are `Result`; panics print a clean Kat
  message and exit 101 — never a segfault or UB. `panic(msg)`,
  division/modulo by zero and `INT64_MIN / -1`, bad shift
  counts, array/`Vec` index out of bounds, `Map` index on a
  missing key, and `unwrap`/`expect` of `None`/`Err` carry the
  exact source site (slice 64, both backends, byte-identical):
  `kat: panic: <file>:<line>: <msg>`, the imported file when the
  site is in one. Compound forms (`x /= 0`, `m[k] /= 0`) locate
  the statement. Panicking `Vec` methods (`get`/`set`/`pop`/
  `first`/`last`/`insert`/`remove`/`swapRemove`/`swap`) and
  `Map.get` likewise carry the call site (slice 65, both
  backends, byte-identical, retained-copy and `&T` view paths
  included). Channel misuse (send/recv on a closed channel,
  negative/huge `chan` capacity, `select` with all channels
  closed) and held-lock misuse (Mutex re-entry, RwLock upgrade,
  read-inside-write) likewise carry the call site (slice 66,
  both backends, byte-identical); runtime-internal done
  channels (parallel-for/spawn) keep the bare form, as does the
  WASM channel-would-block panic. The 256MiB string ceilings
  (`replace`/`repeat`/`padStart`/`padEnd` result too large)
  likewise carry the call site (slice 67, both backends,
  byte-identical). A failed `assert` likewise names its
  file:line (`assertion failed[: msg]`, slice 68, both
  backends, byte-identical; before, no file and a global
  concatenated-source line, wrong for imported files).

## 7. Interop boundary

### 7.1 `#strict` ↔ `#nonstrict` (one-way)

Full text: `docs/INTEROP.md`. Summary:

- `#nonstrict` may import `#strict`; `#strict` may not import
  `#nonstrict` (`E_IMPORT`). No directive = inherit importer's mode.
  Diamond imports are included once; cycles and missing files are
  `E_IMPORT` with the cycle chain / looked-for path.
- Visibility: a file that declares any `pub` decl is a module with
  a public surface — its non-`pub` fn/struct/enum/trait/extern
  decls are private to that file however they are reached (flat
  `import "lib.kat"`, selective `import "lib.kat": name`, or
  qualified `import "lib.kat" as lib` + `lib.name`); reaching one
  from another file is `E_VIS` at the use site. That includes
  naming a private type in an annotation/signature/type argument,
  constructing it, matching its variants, and field/method access
  on an inferred private value (a `pub` fn may return one; the
  value is then an opaque handle outside its file). Per-field
  `pub` and `pub` methods (slice 54): marking any field `pub`
  (`pub struct P { pub x: i64, y: i64 }`) keeps the other fields
  private to the file — reading, writing, borrowing, or
  constructing with one from another file is `E_VIS`, so a struct
  with a private field is built only through its file's `pub`
  constructors; marking any inherent method `pub` likewise keeps
  the type's other inherent methods (and associated fns) private.
  A struct/type with no `pub` field/method keeps the legacy rule
  (fields/methods follow their type: a `pub` type's methods are
  its API). Trait impl methods take no `pub` (`E_PARSE`): their
  visibility is the trait's. A file with no
  `pub` at all keeps the legacy flat rule (everything visible) so
  existing packages keep working; marking one decl `pub` opts the
  file into a private-by-default surface. Qualified construction
  `lib.Point(1, 2)`, `lib.Shape.Circle(1.5)`, `lib.Point.origin()`
  and qualified type names (`lib.Point`, `Vec<lib.Point>`) work;
  qualified type names canonicalize to the plain decl name.
  `pub` fns and `pub` types' methods are exempt from `W_UNUSED_FN`.
- Values cross with no marshalling layer and no copy you didn't
  write: scalars copy; borrows lend (`&T` into a strict function,
  cannot be kept past the call); owned values move. In a mixed
  program the GC owns boundary allocations and strict drop glue is
  disabled; in an all-`#strict` program there is no collector and
  drops are deterministic.
- `&mut T` moves wherever `#strict` rules apply, including across
  the boundary.

### 7.2 C FFI and C++

- `extern fn` binds a C function; only C-ABI scalars cross:
  `i64 f64 bool str &str &mut str` in, scalar/`void` out. Anything
  else is `E_FFI`; wrap structs in `i64` handles. No callbacks, no
  struct-by-value, no variadics. The signature is trusted — lying
  about it is UB, as in C. Link with `--link lib` / `KAT_LINK`.
- C++ via `katbind`: a `.purr` spec generates an `extern "C"` shim
  (templates instantiated concretely, exceptions caught at the
  boundary) plus Kat bindings; opaque `i64` handles.
- **Zero C99 leakage:** the user never sees a raw gcc/clang error.
  A C compiler rejection of emitted code is `E_ICE_CODEGEN`, wrapped
  cleanly ("this is a katc bug"); `KAT_DEBUG_ICE=1` shows the raw
  error for compiler work. A missing `--link` library is
  `E_TOOLCHAIN` with the fix named.

## 8. Concurrency

- `spawn`, `parallel for`, channels and atomics work in both
  modes, Go-routine style: the Purr Collector is thread-safe
  (generational + incremental, bounded slices)
  (stop-the-world, see §5). WASM is single-threaded: spawn runs
  inline there.
- Spawned closures capture by **move** (`fnmove`); capturing a borrow
  into a detached thread is `E_THREAD` in both modes.
- **`Send` / `Sync` are marker auto traits**, derived from a type's
  shape and never implemented by hand (`impl Send for P` is
  `E_TRAIT`). `Send` = a value may move to another thread; `Sync` =
  `&T` may be shared between threads. Scalars/`str`/atomics are
  both. A struct/enum/`Vec`/`Map`/`Option`/`Result`/array is
  `Send`/`Sync` exactly when every field/payload/element is
  (`&Vec` is read-only — mutating methods need a `var` place — so
  `Vec<i64>` is `Sync` like Rust). `Chan<T>`/`Mutex<T>` are both
  when `T: Send`; `RwLock<T>` needs `T: Send + Sync` (read lends
  `&T` to many threads). A borrow is **never `Send`** — Kat has no
  lifetime parameters, so nothing proves the lender outlives the
  receiver (unlike Rust's `&T: Send`); `&T` is `Sync` when `T` is,
  `&mut T` is neither. `fn` values are `Send` (env holds copy/move
  captures; borrow captures are `fnborrow`, un-storable) but not
  `Sync` (concurrent calls would race the env). Enforcement, both
  modes, `E_THREAD` with expected/got/hint: `chan<T>()` element,
  channel `send`/`recv`, `mutex<T>`/`rwlock<T>` payload, lock/read/
  write on a generic payload, `spawn` captures, `parallel for`
  captures (`Sync`) and elements (`Send`). Generic code states the
  requirement as a bound — `fn drain<T: Send>(c: Chan<T>)`,
  `fn share<T: Sync>(v: T)` — checked at every instantiation; a
  `<T: Send>` bound also proves `T` holds no borrow, so returning a
  received `T` is not a borrow escape.
- `Chan<T>` is a copyable handle: `send recv close len isEmpty`,
  iterate until closed. `parallel for` workers join before the
  statement ends, so captures may be **shared read-only borrows**
  of owned `Sync` values (`Vec`/`Map`/`str`/structs) as well as
  copy values and handles; the shared binding is immutable and
  cannot be moved out of the body (no sending it away, no nested
  `spawn` of it), and the lender is usable — and mutable — again
  after the join. Generic captures state it as a bound
  (`fn first<T: Sync>(v: Vec<T>)`).
- `Mutex<T>` is a copyable handle with **scoped locking** — there
  are no guard structs to forget:

  ```kat
  val m = mutex<i64>(0)
  m.lock { data => data += 41 }        // data: &mut i64
  val total = m.lock { data => data }  // lock returns closure value
  ```

  `m.lock { data => ... }` (or `m.lock { |data| { ... } }`) locks,
  lends `&mut T` to the closure, and unlocks on every exit path.
  `Mutex` has no other methods; misuse is a pointed error.
  Locking a `Mutex` the same thread already holds -- directly,
  through an alias copy, or through a fn parameter -- panics
  (exit 101, slice 63, both backends) instead of deadlocking
  silently; the same for an `RwLock` read-to-write upgrade,
  write re-entry, or a read lock inside the write lock.
  Recursive read locks and nesting different locks stay
  legal, and cross-thread contention is unaffected (the
  held-lock list is per-thread).
- `RwLock<T>` (`rwlock<T>(v)`) is the same scoped handle with two
  modes: `m.read { data => ... }` lends `&T` (many concurrent
  readers), `m.write { data => ... }` lends `&mut T` (exclusive).
  Returning the payload itself copies it out under the lock —
  scalars as-is, `str` deep-copied; returning an owned
  `Vec`/`Map`/struct payload is `E_BORROW` (a shallow copy would
  alias the locked value), on `Mutex.lock` too. Compute a
  scalar/`str` inside the closure instead.
- `AtomicI64` (`atomicI64(v)`): `get`/`set`/`add`/`sub`/`swap`
  (`swap` returns the previous value). `AtomicBool`
  (`atomicBool(v)`): `get`/`set`/`swap` — `swap(true)` is
  test-and-set, exactly one racer observes `false`.
- **Staged:** GC-safe threading beyond the above.

## 9. Staged / unimplemented (honest list)

Designed in `AGENTS.md`, **not** in the language today. Writing code
against these is a compile error, not a silent no-op:

- Traits (`Drop`/`Eq`/`Ord`/`Hash`/`Display`/`Error`/`From`/
  `Iterator`), `impl Trait for Type`, generic bounds — in progress.
- Namespaces as the only import form — flat import still works
  (selective + alias are the migration path); a file with no `pub`
  keeps the legacy everything-visible rule (§7.1). Per-field `pub`
  and `pub` methods landed (slice 54, §7.1) with the same
  opt-in migration rule per struct/type.
- `From<E>` conversion for `?` landed (slice 30, §6); Display/Error wiring landed (slice 31, §6); Eq/Ord wiring landed (slice 32, §6); Hash Map keys landed (slice 33, §3); `Iterator<Item>` foreach landed (slice 34, §5); `Error.source` cause chain landed (slice 35, §6); Clone/Default wiring landed (slice 36, §6); generic `From` impls landed (slice 39, §6). (`Send`/`Sync` landed, §8.)
- Purr Collector — docs name for the generational + incremental
  GC; concurrent marking is roadmap.
- Namespaced error codes (`E_SYNTAX_*`, `E_MOVE_*`, …), multi-span
  diagnostics, `kat check --fix`, unified `kat` CLI, `test "name" {}`
  blocks, LSP, playground — Phase 3–5 work. Today's codes are the
  flat stable set in §10; existing codes migrate/alias when the
  namespaces land, and tests keep asserting exact codes + spans.
- Comptime, structural records, LLVM
  backend / self-hosting, WASI stdlib (WASM OS builtins are stubs),
  bundled cross sysroots (presets exist; arm64/macOS/Windows need
  that target's SDK — Linux x86_64 + WASM verified on the dev box).

## 10. Diagnostics and error codes

Every error points at the exact span — `file:line:column`, source
line, offending text underlined — with expected/got in Kat type
names (never mangled C) and a fix hint. Human output windows
source lines wider than 140 terminal cells around the span (`...`
marks the cut) and places the caret by terminal cell width — wide
chars (emoji/CJK) count 2, combining marks 0 — so it stays under
the span; it also shows control characters as
visible U+2400 pictures (`␀` for NUL); `--json` `source_line`
stays exact. Diagnostics are
single-error (first failure wins). `--json` on
`check`/`build`/`run`/`fmt` emits the same diagnostic for editors
and AI tools: `{"ok", "file", "diagnostics": [{"severity", "code",
"message", "file", "line", "column", "end_line", "end_column",
"expected", "got", "hint", "source_line"}]}`.

The source file may be `-`, reading Kat source from stdin
(`generate | katc check - --json`); imports then resolve relative
to the working directory, `import "-"` is `E_IMPORT`, non-UTF-8
stdin is `E_IO`, `build -` requires `-o <out>` (no file name to
derive one from), `-o -`/`--emit-c -` are refused rather than
creating a file named `-`, and `fmt --write -` is refused (it
cannot write back to stdin; plain `fmt -` prints). A program run
from stdin sees stdin already drained by the source.

Single-value options (`-o`, `--target`, `--emit-c`, `--filter`)
given twice are a usage error naming both values (exit 2), never
silent last-wins; `--link` is repeatable and boolean flags are
idempotent.

The CLI behaves like a normal Unix tool in pipelines: closing its
stdout/stderr early (`katc fmt f.kat | head`) kills it quietly with
SIGPIPE, never a traceback, and `katc run` / `kat run` / `katc test`
die by the same signal as the program when it is killed by one
(plain exit codes pass through unchanged). The unified `kat` CLI
loads katc as a module (bytecode-cached, ~60ms cold `kat check`
on the dev box vs ~300ms for `python3 katc.py check` recompiling
the compiler). Plain `kat check <file> [--json]
[--deny-warnings]` is served by a warm per-user daemon (Unix
socket under `$XDG_RUNTIME_DIR`, keyed by katc inode+mtime+size so
an edited compiler spawns a fresh one, source re-read per request,
client cwd/env honored, 60s idle exit, recycled after 500
requests; ~44ms warm hello check, mostly client Python startup).
The cold check spawns it and answers in-process; any daemon
failure falls back silently. `KAT_DAEMON=0` disables it,
`KAT_DAEMON_IDLE=<seconds>` tunes idle exit,
`KAT_LAUNCHER=subprocess` restores spawning katc as a separate
process, and a missing katc beside `kat` is a pointed exit-2
error, never a traceback.

Stable codes implemented today:

| Code | Meaning |
|---|---|
| `E_PARSE` | syntax error (incl. absurd nesting — clean error, not a crash) |
| `E_LITERAL` | malformed/out-of-range literal, bad escape, array size |
| `E_NAME` | unknown name/function/method; closest-name suggestion, camelCase hint |
| `E_TYPE` | type mismatch (expected vs got in Kat types) |
| `E_ARITY` | wrong argument count |
| `E_REDECLARE` | duplicate declaration (incl. across imported files) |
| `E_ASSIGN` | assignment to a temporary / invalid place |
| `E_IMMUTABLE` | assigning a `val` or its fields/elements |
| `E_MOVE` | use after move, partial move, move in loop, defer-pinned move, `fnmove` misuse |
| `E_BORROW` | borrow conflict, borrow of temporary, escape, `fnborrow` escape |
| `E_GENERIC` | generic requirement unmet at an instantiation |
| `E_STRUCT` / `E_ENUM` / `E_IMPL` | declaration-shape errors (infinite size, bad variant, bad impl) |
| `E_MATCH` | non-exhaustive / duplicate / unreachable match arm |
| `E_CONTROL` | bad loop label, break/continue outside a loop |
| `E_RETURN` | return value mismatch / missing return |
| `E_MAIN` | missing or malformed `fn main()` |
| `E_TRY` | `?` on a non-`Option`/`Result`, or enclosing return doesn't match |
| `E_IMPORT` | missing/cyclic import, `#strict` importing `#nonstrict` |
| `E_THREAD` | borrow captured into a detached thread |
| `E_SELECT` | malformed `select` arm |
| `E_FFI` | `extern fn` signature outside the C-ABI scalar set |
| `E_GC` | GC builtin called in `#strict` |
| `E_IO` | compiler could not read/write a file (missing, directory, permission, non-UTF-8 source, unwritable `-o`/`--emit-c` path, or an output path that is a source file — root or import, incl. symlink/hardlink spellings and a default output name colliding with an extensionless source; building never overwrites its input) — pointed, never a traceback |
| `E_TOOLCHAIN` | missing C compiler, unresolvable `KAT_CC` (honored exactly, may carry args like `ccache clang`; never a silent fallback), missing `--link` library, cross target without its sysroot/SDK (names target + triple, hints `KAT_CC='clang --sysroot=<path>'`; never misreported as `E_ICE_CODEGEN`), gcc/cc used for a cross/wasm target (needs clang), `--link`/`KAT_LINK`/`--static` combined with `--target c|wasm` (they only reach the native linker; refused pointedly instead of silently dropped, nothing written) |
| `E_KAT` | other pointed compiler refusal (catch-all; prefer a specific code) |
| `E_ICE_CODEGEN` | katc emitted C the C compiler rejected — a katc bug, never shown raw (§7.2) |

Warnings (non-fatal; `--deny-warnings` makes them fail):

| Code | Meaning |
|---|---|
| `W_UNUSED` | variable/parameter/loop variable never read (prefix `_` to silence) |
| `W_UNREACHABLE` | statement after `return`/`break`/`continue` in the same block |
| `W_UNUSED_FN` | function unreachable from `main` |
| `W_MUST_USE` | `Result`/`Option` used as a bare statement (bind to `_` to silence) |
| `W_UNNECESSARY_VAR` | `var` never mutated (declare `val`; `_` prefix silences) |
| `W_CAPTURE_MUT` | `#nonstrict` assignment to a copy/move capture: only the closure's copy changes, the outer binding does not (§5.3) |

Unreachable/duplicate match arms are `E_MATCH` errors, not
warnings. **Staged:** namespaced code spellings (§9).

## 11. Targets

| Target | How | Notes |
|---|---|---|
| native | C99 → clang/gcc `-O3 -march=native -flto`, stripped | libc/libm only; `--static` available; `KAT_PORTABLE=1` drops march/LTO (`=0`/`false`/`no`/`off`/unset keeps native; other values are `E_TOOLCHAIN`, same rule for `KAT_DEBUG_ICE`) |
| linux / linux-arm64, macos / macos-arm64, windows / windows-arm64 | clang `--target=...` presets | need that target's SDK/sysroot; unverified without it |
| wasm | clang `--target=wasm32 -nostdlib` | exports `main` + memory, imports `env.kat_write`; OS builtins stubbed |
| c | `--target c` | portable C99 source out, readable under `--emit-c` |
| llvm / llvm-linux / llvm-linux-arm64 | LLVM IR (`llvm_backend.py`) → clang `-O3 -ffunction-sections -fdata-sections`, host non-portable adds `-march=native -flto -s` + `--gc-sections`/`-dead_strip` (parity with the C path, perf loop 2026-12-23; `KAT_PORTABLE=1`/cross triples keep plain `-O3`) | opt-in slices 1-68, see below; `--emit-llvm <file.ll>` writes the IR (also as a side output of a native build); arm64 link needs an aarch64 sysroot (missing = pointed `E_TOOLCHAIN`, IR side output still written); llvm-macos/windows/wasm pointed not-yet (glibc-shaped runtime layouts), C99 cross targets cover those OSes |

**LLVM backend (slices 1-68, opt-in; C99 stays the default).** Same
front end (lexer/parser/checker/borrow checker), new codegen
emitting textual LLVM IR, compiled by clang (gcc cannot read IR:
pointed `E_TOOLCHAIN`). Covered: functions + recursion,
i64/f64/bool/str, arithmetic/comparison/bitwise/shifts with the
same panic guards as the C runtime (division/modulo by zero,
INT64_MIN / -1, shift count 0..=63; panic exit 101), if/else,
while, for over ranges, break/continue, string
literals/concat/interpolation, print/println/eprint/eprintln,
`len`/`strOf`/`toI64`/`toF64`/`abs`/`min`/`max`, scalar math
(`sqrt`/`floor`/`ceil`/`round`/`trunc` via LLVM intrinsics),
`assert`/`panic`/`exit` (same messages/exit codes as C),
`&scalar`/`&mut scalar` borrows as real pointers (writes reach
the caller), if-expressions, `main` returning void or i64, and
structs (slice 2): named IR types for used structs only,
literals incl. constructor sugar, nested structs, scalar/str
fields, field read/write/compound-assign/`++`/`--` through
places (locals, `&struct` params, nested fields, spilled
temporaries), by-value params/returns, `&struct`/`&mut struct`
pointers, impl methods (borrow/mut/move self + associated
fns), deep `==`/`!=` (str fields by content). Struct copies are
value copies; str fields copy shallowly and leak with the rest
of this backend's strings (no drop yet, never double-freed).
Vec<T> (slice 3, T = i64/f64/bool/str/struct/Vec<T>): one IR
type `{ptr, i64, i64}` (data/len/cap, growth 8 then doubling,
capacity observable exactly as C), literals and `Vec.new()`,
push/pop/get/set/first/last/insert/remove/swapRemove/extend/
clone/take/drop/slice (elements cloned, slice 36)/
clear/truncate/reserve/shrinkToFit/capacity/len/isEmpty,
sort (i64/f64/bool/str via qsort comparators matching C)/
reverse/swap, contains/indexOf/lastIndexOf/countOf (deep
element equality), sum/product, `Vec<str>.join` (one exact-size
allocation), indexing read/write/compound/`++`/`--` incl.
field-of-element, for-in with index+value (len snapshot, like
C), `&Vec`/`&mut Vec` pointers, by-value params/returns, Vec
struct fields, deep `==`/`!=`. Index/empty-pop/first/last/
insert panics carry the C messages and exit 101. Vec buffers
leak like this backend's strings (no drop yet, never
double-freed). Fixed arrays `[T; N]` (slice 4, T =
i64/f64/bool/str/struct/Vec<T>/[U; M]): IR type `[N x T]`,
literals (typed or inferred), indexing read/write/compound/
`++`/`--` through places (locals, `&array`/`&mut array`
params, struct fields, nested arrays, spilled temporaries),
by-value params/returns, array struct fields, `Vec<[T; N]>`
elements, `len()`/`a.len()` returning compile-time N with the
argument evaluated exactly once (slice 52: C99 #strict used
to evaluate a fresh Vec/Map argument twice and #nonstrict
dropped a fresh array argument; LLVM #strict leaked a fresh
array's elements -- all fixed, fresh owned arguments drop
at statement end; slice 53: the same spill in a conditional
or repeated context -- `&&`/`||` RHS, match/if arm, while
condition, assert message -- evaluates in place on C99 too,
so dead branches run nothing and `while i < len(mk())` calls
mk per check, matching LLVM), for-in value and index+value (locals, borrows,
temporaries), read/search methods (slice 111:
isEmpty/first/last/get/contains/indexOf/lastIndexOf/countOf/
count/find/rfind/position/rposition, inline scan over array
storage, no allocation; aggregates min/max/sum/product/avg
slice 113 share the Vec scan helpers over the array base --
str min/max winner deep-copies on both backends, fixing the
old LLVM Vec form that aliased the element pointer; predicate
forms any/all/forEach and count/find/rfind/position/
rposition(|x| ...) slice 114, exact Vec semantics -- copy
elements by value, owned lent &T, short-circuit/reverse
scans, find/rfind copy-or-str with str deep copy, fn-typed
values keep predicate meaning beside the value forms;
order family isSorted/binarySearch/reverse/swap slice 115
shares the Vec order scan over the array base with
compile-time N, reverse/swap trade slots inline; transform
family map/filter/fold/partitionPoint slice 116, exact Vec
semantics -- fresh Vec out of map/filter, acc moves through
fold, partitionPoint binary search; takeWhile/dropWhile/
minBy/maxBy/sumBy slice 118, exact Vec semantics --
takeWhile/dropWhile fresh Vec<T> copy/str elements with
str deep copy and predicate stopping at first false,
minBy/maxBy Option<T> copy/str elements by i64/f64/bool/
str/&str key, first wins ties, NaN never replaces, sumBy
i64/f64 key over any element lent &T; productBy/avgBy
slice 120, exact Vec semantics -- productBy i64 wraps via
kat_mul_i64 / f64 multiplies, avgBy Option<f64> incremental
mean, i64 keys widen, NaN poisons, 1e308 pair stays 1e308;
arrays are N >= 1 so the Vec empty identity/None is
guard-parity only), deep `==`/`!=` (loop, not unrolled; str elements
by content). Out-of-bounds indexing panics with the exact C
message and exit 101. Option<T>/Result<T, E> (slice 5,
payloads any slice 1-4 type incl. nested Option/Result,
structs, Vec, [T; N]): IR `{i1, T}` / `{i1, T, E}` (Result
carries both payload slots, no union yet — wider than C's
tagged union, layout internal only), Some/None/Ok/Err,
isSome/isNone/isOk/isErr, unwrap/expect (C panic messages
and exit 101; expect/okOr/withContext arguments lazy like C,
unwrapOr and plain `else` fallback eager like C),
okOr/ok()/err()/flatten/withContext, the `?` operator,
`else` fallback / `else fail` / diverging block /
`else err -> ...` binding forms, deep `==`/`!=`, ordering
(tag first: Some < None, Ok < Err, then payload; f64 NaN
compares equal like C), printing/interpolation (`Some(1)`,
`None`, `Err("bad")`, struct/Vec payloads rendered
(slice 88), unrenderable payloads `Some(...)`),
Option/Result struct fields, Vec<Option<T>> elements,
`&Option`/`&mut Option` params, and Vec.min()/max()
returning Option<T> (i64/f64/str; empty is None; NaN scan
matches C). Map<K, V> (slice 6,
K = i64/str/bool or a Hash+Eq struct/enum (slice 33), V any
slice 1-5 type incl. structs, Vec,
[T; N], Option/Result, nested Map): IR `{ptr, i64, i64, i64}`
(entries/len/cap/filled, like C) with a per-instantiation
entry type `{K, V, i1, i1}` (key/val/used/tomb) and
per-instantiation slot/grow/set/get_ptr/remove/clear helpers
mirroring the C open-addressing table exactly — same FNV-1a
(str) / splitmix64 (i64/bool, and splitmix-mixed user `impl Hash`
with `impl Eq` collision checks) hash, linear probing,
tombstones, growth at load > 0.7 from cap 16 doubling — so
hash-slot order (`keys()`/`values()`) matches C.
`Map.new()`/`mapNew<K, V>()`, set/get/getOr/has/remove/len/
isEmpty/clear/keys/values/clone/extend, `len(map)`, indexing
read (missing key panics `Map key not found`, exit 101) and
assign (insert/update), field-of-value places (`m[k].field`),
`&Map`/`&mut Map` and by-value params/returns, Map struct
fields, `Vec<Map>`/`Option<Map>` elements. get/getOr of an
owned V return a `&V` view into the entry (copy V by value,
`&str` as the string pointer; getOr's default is eager for
copy V, borrowed for owned V); keys/values/clone clone
keys/values (slice 36); extend moves the other map in (duplicate
keys overwrite, field self-alias is a no-op) — all like C.
Entries/keys/values leak like slice 1-5 buffers (no drop
yet, never double-freed; the old entries buffer is not
freed on grow/extend either, so a `#nonstrict` alias header
never dangles — C `#strict` frees, C GC does not). `&T`-returning functions and
`&T` struct fields/array elements are real pointers (view
rebinding `r = m.get(k)` rebinds the slot, never stores
through the old view). Enums +
match (slice 7): unit enums are a bare i64 tag (like C);
payload enums are a named IR type `{i64, P...}` with one
slot per payload variant (no union yet -- wider than C,
semantics identical), payloads any slice 1-6 type incl.
nested enums. Variant construction (qualified `Shape.Circle(x)`
and contextual bare), match statement + match expression
over enum/i64/bool/str with or-patterns, `_` and payload
bindings (the binding aliases the payload slot in the
scrutinee place, so owned payloads read in place; scrutinee
evaluated once, never moved; break/continue/return through
arms), deep `==`/`!=` (payload compared only in its own
variant's branch), ordering (tag, then payload), printing/
interpolation (`Circle(2.0)`, str payload quoted, aggregate
payload `...`), enum struct fields, `Vec<Enum>`/
`Option<Enum>`/Map values, `&Enum`/`&mut Enum` and by-value
params/returns, impl/associated methods on enums. Extern
FFI fns declare and call their C symbol (alias included,
`--link`/`KAT_LINK` reach clang; symbols the runtime block
already declares -- puts/strlen/... -- call through that
declaration with integer-width conversion). A `&T`
expression in value position dereferences like C
(`println(m.get(k))` for owned V, `peek(&b) + 1`).
Defer + labeled break/continue (slice 8): deferred
call/assignment runs LIFO at enclosing-scope exit on
fallthrough, return (return value computed first),
break/continue (a labeled exit runs every defer it jumps
over; labeled continue still runs the loop increment), and
the early returns inside `?` / `else fail`; names resolve
against the scopes visible where the defer was written and
reads are by reference, exactly like C. Closures
(slice 9): a closure value is `{ptr, ptr}` (fn, env) like
C; literal closures (expression/block, nested,
immediately invoked) lift to env-first functions, named
fns used as values get an env-ignoring wrapper. Captures
follow the closure rules exactly: copy types by value
into a malloc'd env, owned types by borrow (env holds a
pointer to the captured place, so mutation through either
side is visible as in C; a `str` borrow-capture holds the
string pointer, so rebinding the variable afterwards is
not seen), `move |...|` owned captures by value. Plain
`fn(T) -> U` copies/stores/passes/returns (struct fields,
Vec/Map/Option/Result/array elements); `fnborrow`
local-only and `fnmove` call-once are checker-enforced
before codegen. Calls through locals/fields/indexes/
temporaries work, callee evaluated before arguments.
Consumers: Vec.map/filter/fold/any/all/count/find/
rfind/position/rposition/partitionPoint/retain/
takeWhile/dropWhile/forEach/sortBy/minBy/maxBy/sumBy/
productBy, Option/Result map/mapErr/andThen/filter/
isSomeAnd/isOkAnd/isErrAnd/unwrapOrElse/okOrElse/
inspect/inspectErr, Map.retain/any/all/count/forEach.
Receiver then closure value evaluate first (fold's init
after the closure), element/key/value lending is copy by
value / owned as `&T` / `&str` as the string pointer,
short-circuiting, `sortBy` keys once per element and
never for len <= 1, loop len/cap re-reads -- all like C.
Environments leak (no drop/refcount yet, never
double-freed; slice 19's GC reclaims them in `#nonstrict`).
Generics (slice 10) monomorphize exactly like the C
backend: generic fns (incl. impl methods on generic
structs and trait-bound calls -- `v.show()` where
`v: T: Show` resolves to the concrete `Type__method`,
`display()` on scalars is the builtin conversion) clone
per concrete type-argument set reachable from non-generic
code, transitively, checker annotations substituted;
generic structs register per instantiation
(`Pair<i64,str>`) with substituted fields, so literals,
fields, deep `==`/`!=`, and Vec/Map/Option/Result/
enum-payload/array elements work. Unused generic fns
emit nothing.
Mutex/RwLock scoped locks + AtomicI64/AtomicBool
(slice 11): handles are bare impl pointers like C,
payload in its own slot behind a real pthread
mutex/rwlock (64-byte opaque lock buffer, x86_64 glibc
sizes; cross targets must revisit); lock/read/write
evaluate receiver then closure, lock, lend `&mut T`/`&T`
(read of `str` lends the string pointer), copy the
payload out under the lock when the closure returns it
(`str` deep-copied), then unlock — exactly C. Atomics
are a malloc'd i64 cell with seq_cst load/store/
atomicrmw: add/sub return the new value, swap the old,
AtomicBool stores 0/1 in the same cell. Handles work as
params/returns, struct fields, Vec/Map/Option elements
and closure captures. Threads (slice 12): `spawn`
(block/fn-call/closure-call forms, captures exactly as
the checker rules them), `Chan<T>` bare impl-pointer
handles (copyable/aliasing) via `chan<T>()` unbuffered
rendezvous / `chan<T>(n)` buffered ring / `Chan.new()`,
send/recv/close/len/isEmpty and `len(chan)`, for-in
draining until closed+empty (index+value counts recvs;
iterable evaluated exactly once), `select` recv arms +
at most one timeout arm (1ms poll, timeout binding is
the waited ms, all-closed panic only without a timeout),
`parallel for` over Vec/`[T; N]` (detached thread per
element, joined on a done channel; closure captures
snapshot before the iterable evaluates). Runtime mirrors
C's KatChan: pthread mutex + two condvars in a 240-byte
impl (64-byte opaque lock + 64-byte cond slots, x86_64
glibc; cross targets must revisit), payloads memcpy'd
through the ring, any slice 1-11 type. Send evaluates
its argument before the receiver, like C. Send on
closed / recv from closed+drained / negative capacity /
select-all-closed / spawn failure panic with the C
messages, exit 101. Handles, buffers, payloads and
spawn envs leak like slice 1-11 buffers; slice 19's GC
reclaims them in `#nonstrict`, so channel contents never
dangle. Native stdlib core (slice 13):
args (argCount/arg/args(); main takes argc/argv), env
(envGet Option<str>/envHas/envSet), cwd/pid/osName/exec
(child exit code decoded: signal 128+N, spawn failure
-1), file IO (readFile/writeFile/appendFile/fileExists/
deleteFile/readLine/input), nowMs/monotonicMs/sleepMs/
sleep/dateStr/timeStr (local time), randomI64 (bounds
swapped, full-range span wraps), string helpers
(contains/startsWith/endsWith/substring UTF-8 inward
snapping/toUpper/toLower C case map incl.
Latin-1/Greek/Cyrillic/trim/indexOf/replace/repeat C
oversize panics/parseI64 saturating/parseF64/padStart/
padEnd/chr/byteAt/charCount/codepointAt), pi/eConst/tau,
split/join/lines/isEmpty (slice 92: `lines` is Rust semantics —
split at `\n` or `\r\n`, no final empty line, `""` has zero
lines, a lone `\r` stays; `isEmpty` completes the
Vec/Map/Chan set for str) — kat_os_* semantics mirrored exactly.
Allocas hoist to the entry block; a loop-body alloca
grew the stack per iteration (raytrace segfault).
TCP/buf/fd/process/term (slice 14): tcpConnect
(getaddrinfo loop)/tcpListen/tcpAccept/tcpPort/tcpSend/
tcpRecv/tcpClose, binary buffers (bufNew/Free/Cap/Get/
Set/Recv/Send/SendPart -2 would-block/LoadFile/SaveFile,
zlib compress/decompress via dlopen like C), fdPoll/
fdPoll2 masks, fdNb/fdNodelay/fdShutdown, fork/spawn/
waitPid/killPid/reap/sigIgnore/rssKb, termRaw/termKey/
termCols/termRows — kat_os_* semantics mirrored exactly
(defer.kat + kattunnel-shaped code run; x86_64 Linux
constants/layouts, cross targets must revisit).
UDP (slice 40, both backends): udpBind(port) (0 =
ephemeral, out-of-range port = -1), udpConnect(host,port)
(connected datagram socket; tcpSend/tcpRecv/bufSend/
bufRecv work on it), udpSendTo(fd,host,port,msg),
udpRecvFrom(fd,max), bufUdpSendTo(fd,buf,n,host,port),
bufUdpRecv(fd,buf) -> bytes/-1, fdClose(fd). The sender
of the most recent recv is udpFromHost()/udpFromPort()
(process-wide last sender, ""/-1 before any datagram and
after a failed recv; concurrent receivers copy it out
before another recv). sendto refused with EPERM/EACCES
(some sandboxes) falls back to connect+send with the
previous peer/local address restored. WASM stubs return
-1/false/"". Fresh owned temps passed to native builtins
borrow and drop at statement end on both backends
(slice 40; LLVM leaked one allocation per such arg).
Buffer handles (slice 41, both backends): a buf handle
is a raw i64 validated against the live-buffer registry
before any dereference. Bogus, double-freed or
use-after-free handles never crash: bufCap/bufGet -> 0,
bufSet/bufFree no-op, bufSaveFile/bufSend/
bufUdpSendTo -> false, bufRecv/bufSendPart/
bufUdpRecv/zlib -> -1. Live buffers count in
allocLive() (and gcLive() in #nonstrict) on both
backends; bufFree frees immediately in both modes.
Freeing a buffer another thread is mid-op on, or using
an alias after bufFree, is the caller's bug — the
handle then simply reads as dead. Overflow-shaped
offsets (off+len wrapping i64) fail the bounds check.
Socket handles (slice 42, both backends): a socket handle
is a raw i64 fd validated against the live-socket registry
before any syscall. Only sockets Kat created
(tcpConnect/tcpListen/tcpAccept/udpBind/udpConnect) are
operable; bogus, stdio (0/1/2), FFI-returned and
already-closed handles never reach the OS: tcpAccept/
tcpPort -> -1, tcpSend/udpSendTo/bufSend/bufUdpSendTo/
fdNb/fdNodelay/fdShutdown -> false, tcpRecv/udpRecvFrom
-> "" (last-sender cleared), bufRecv/bufSendPart/
bufUdpRecv -> -1, fdPoll/fdPoll2 treat that side as absent
(-1), tcpClose/fdClose no-op. Close untracks first, so
exactly one close reaches the OS and a double-close cannot
close an fd number the OS reused. Closing a socket another
thread is mid-op on is the caller's race, as with buffers.
Child-pid handles (slice 43, both backends): a pid handle
is a raw i64 validated against the live-child registry
before any syscall. Only children Kat created (fork/spawn)
are operable; bogus, foreign (1, pid(), FFI-returned),
process-group (0), every-process (-1), >2^32-truncating and
already-reaped pids never reach the OS: waitPid -> -1,
killPid -> false. waitPid/reap untrack what they reap, so
a pid the OS reused reads dead; the fork child clears the
inherited set (siblings are not its children); killPid's
signal is range-checked 0-64 before truncation
(sigIgnore likewise 1-64). reap()
still counts any child it reaps, tracked or not.
Ports (slice 44, both backends): a port argument is an
i64 validated to 0..65535 before any syscall or DNS
lookup, never truncated to 16 bits. tcpConnect/
tcpListen/udpBind/udpConnect -> -1 and udpSendTo/
bufUdpSendTo -> false outside that range (so p + 65536
cannot wrap onto p, and -1 cannot bind 65535); port 0 is
legal and binds an ephemeral port. httpsRequest's
host:port split inherits the check via tcpConnect.
Timeouts/recv sizes (slice 45, both backends): fdPoll/
fdPoll2/termKey timeouts saturate at INT_MAX ms (negative
= wait forever, never truncated to a wrap); tcpRecv/
udpRecvFrom max caps at 64MiB, fd validated before any
allocation; fdShutdown how outside 0..2 -> false; guiOpen
dims outside 1..32767 -> false; dateStr/timeStr fall back
to epoch fields when localtime fails.
Allocation sizes (slice 46, both backends): chan cap*elem
and pad width share the 256MiB ceiling with repeat/replace
(clean panic, never a wrapped allocation); bufNew over
256MiB returns -1 and bufLoadFile/zlib propagate it. Pad
fills a single allocation in O(width).
Vec completeness (slice 47, LLVM): rotateLeft/rotateRight
(triple reversal, n modulo len), shuffle (Fisher-Yates via
randomI64), resize (grow fills per-slot ecopy, shrink drops
the tail, n < 0 empties, huge n OOM-panics) and fill
(copy-first, drop old, store ecopy per slot) — the last Vec
methods this backend rejected; semantics identical to C99
(§3), allocLive back to baseline in #strict.
Scalar agreement (slice 48, both backends): bool ordering
in `binop` (`icmp ult` family; checker accepts the direct
form `orderable()` already promised generics), `toI64`
saturates via NaN/clamp selects before `fptosi` (bare
`fptosi` was poison out of range), `min`/`max` select the
NaN operand from either side, `abs` f64 is `v < 0 ? -v : v`
so `-0.0` survives; checker rejects `f64 %=` as `E_TYPE`.
GUI + HTTPS (slice 15, last native family): guiOpen/
guiClose/guiClear/guiRect/guiText/guiFlush/guiEvent/
guiMouseX/guiMouseY/guiWidth/guiHeight (X11 via dlopen
libX11.so.6/.so, headless guiOpen false, rest no-op/0)
and httpsRequest (OpenSSL via dlopen libssl.so.3/.so/
.dylib, cert + hostname verification, SNI, host:port
split, "" on any failure) — kat_os_* mirrored exactly,
kattunnel.kat builds whole on this backend.
Runtime is
libc called directly plus small IR helpers (concat, i64/f64
to-string with the C runtime's `%.10g` + `.0` rule, Map
hashing). Vec statistics (slice 18): plain + `*By` family (56 ops)
via f64 key collection + `@kat_llvm_stat` dispatch
(`llvm_stats.c`, compiled at link time), C formulas/None
conditions
exact. GC + alloc tracking (slice 19): every runtime/codegen
heap allocation is tracked (16-byte header, size/mark;
the optional destructor for closure envs/chan handles lives
in a side table keyed by payload; `llvm_gc.c` compiled
to cached bitcode by the user's clang at link time, like
slice 18's stats — no embedded pre-generated IR) and
`#nonstrict` runs a
**conservative** mark-sweep collector — roots are the main
thread's stack words + callee-saved registers (`setjmp`
buffer), then marked heap contents word by word (struct
fields, Vec/Map buffers, closure envs, channel/mutex
payloads; interior pointers count). This is not precise
statepoints: a stale stack word or pointer-shaped integer
retains garbage for a cycle, but nothing reachable is
freed. Vacated collection slots are zeroed on removal
(slice 90, C99 Vec/Map; LLVM queued) so a cleared or
removed element is not retained by its old buffer slot. Automatic collection before an allocation at an
adaptive threshold (max(512 objects, 2× live) / max(256 KiB,
2× live bytes)); `KAT_GC_STRESS=1` collects at every
allocation, `KAT_GC_THRESHOLD` pins the object threshold.
Collection is **thread-safe stop-the-world** (slice 23):
every spawned thread registers before running user code
(a PENDING slot from the parent, so a just-created thread
is never missed), the collector takes the collect/gc/
registry locks and SIGUSR1-stops every other registered
thread — the handler copies its ucontext registers, acks
and parks (`SA_RESTART`, so interrupted syscalls resume)
— scans each parked stack + registers, sweeps, releases.
A thread wanting to collect mid-cycle self-parks on a
`setjmp` snapshot rather than blocking unscanned; an
exiting thread waits out the cycle before unlinking;
`fork()` reinitializes the registry in the child.
`SIGUSR1` is reserved in `#nonstrict` (`sigIgnore(10)`
no-ops); threads created outside Kat `spawn` (FFI) are
not registered or scanned.
Hash registry (slice 24): tracked headers live in an
open-addressing hash table keyed by header address
(like C's `kat_alloc` registry); insert/lookup/remove
are O(1) amortized and the sweep iterates table slots.
Nursery (perf 2026-12-24, LLVM only): small `#nonstrict`
payloads (<=48 bytes) allocate in fixed 64-byte slots of a
bounded 4096-slot region and skip the registry while
young; the collector finds them by slot arithmetic, dead
slots recycle, and survivors promote in place into the
registry. `gcLive`/`allocLive` count young objects from
allocation, so accounting matches the registry path.
Heap trimming (perf 2026-12-24): a cycle freeing >=4 MiB
with live bytes under a quarter of that shrinks the
registry toward the live set, frees collector scratch,
drains the freelist to 256 KiB and `malloc_trim`s, so RSS
does not pin at a burst peak; steady churn never trims. Free/drop/realloc
are registry-lookup only and never dereference the
candidate, so double/bogus `bufFree` is a no-op
(slice 41: all `buf*` ops validate this way on both
backends). Hot paths skip the registry mutex until the
first `spawn` (the parent flips a flag before
`pthread_create`; after that every alloc/drop locks as
before, and a fork child resets to single-thread). The
collector's scan skips words outside the tracked heap
range, finds exact payload bases via the registry hash,
and still binary-searches for interior pointers; its
sorted/work scratch buffers are cached across cycles.
`llvm_gc.c`/`llvm_stats.c` compile to cached bitcode
with the user's clang at link time (source+clang+flags
+triple hash); `regen_llvm_gc.py --check` guards that no
pre-generated IR is re-embedded.
`gcCollect`/`gcLive`/`gcCollections`/`gcPauseMaxMs`/
`gcPauseAvgMs` report real freed/live/collection/pause
numbers, but counts differ from C (granularity and
thresholds differ; `examples/gc.kat`: LLVM freed ~965 /
live ≤3 / 586 collections vs C 2742 / 4 / 40, first four
lines identical; `examples/errors.kat` `allocLive()` is 3
on both). `#strict` never collects; `gc*` there stays
`E_GC`. Drop glue (slice 20): owned locals/params drop
at scope exit on every exit path (fallthrough, return,
break, continue, `?`, else-fail), innermost first,
defers before their scope's drops; live flags clear
where a move is evaluated (conditional moves drop on
the untaken path); assignment overwrite and `str +=`
drop the old value (not through `&mut`, self-assignment
safe); Map set overwrite drops old value + duplicate
key, Map grow drops the old table; else-err,
chan-foreach and select recv bindings drop unless moved
out. Glue is recursive per type over a registry-safe
free (literals/argv/FFI/already-dropped are no-ops,
first drop wins; hash registry since slice 24,
O(1) amortized per drop — the old list registry made
dropping N live values O(N^2)).
LLVM `allocLive()` returns to baseline at scope exit
for bound values, like C. Container-mutation drops
(slice 21): Vec clear/truncate (clamped tail)/
set-overwrite/retain and Map remove/clear/retain drop
the removed owned key/values in `#strict`; pop/remove/
swapRemove return the element (ownership transfers,
nothing drops); Vec/Map extend drops the moved-in
source buffer/table, elements transfer. Temporary
drops (slice 22): discarded fresh values drop at the
statement; fresh temps borrowed by println/concat/
interp/`&T` arguments/len/strOf/while conditions
(per iteration)/foreach iterables drop at statement
end or on return/break/continue/`?`/else-fail (a
continue keeps the iterable); unwrapOr/orelse drop the
unused default and Err payload, ok()/err() the
unconverted payload, filter the rejected payload,
else-fail the original error, test methods a fresh
receiver. `allocLive` matches C number for number on
the drop probes, literal string concat/interp included: both
backends fold it to one string constant (slice 62; LLVM
allocated per concat before, so a literal `Err("boom" + "")`
counted one more there). Fresh match scrutinees drop when the match ends
(both backends; borrowing a payload out of a match
expression over a temporary scrutinee is `E_BORROW`).
Closure env ownership (slice 25, both backends): env
destructor registered in the allocation registry runs at
refcount zero, dropping owned captures whose env live flag
is still set (body clears it where a move out is
evaluated, conditional paths included); plain-fn copies
retain the env (decl/assign/return/arg/store/capture),
spawn drops its env after the body, parallel-for after
the join. Scoped combinator/lock closure literals nobody
binds drop their env at statement end / abrupt exit / per
while-condition iteration (slice 26; late-init statement
temp, capture snapshot order unchanged). Fresh
place/receiver temporaries drop the same way (slice 28,
both backends): indexing into a fresh Vec/Map temporary,
`len(make())`, `join(split(...))`, and fresh Vec/Map/user
method receivers. A fresh owned result nobody binds
drops at statement end on both backends (slice 95):
match/if expressions, `else` fallbacks and `?` unwraps
in borrow/discarded/scrutinee positions, str comparison
operands, and the base of a field read off a fresh
temporary (`mkHolder().s`). A method, index or foreach on a
field/element of a fresh temporary (`mk().headers.len()`,
`mk().rows[0]`, `for h in mk().headers`) addresses the
spilled base temp in place on C99 (slice 106; was
E_ICE_CODEGEN, LLVM already ran it) and the whole base
drops at statement end. Shared handles are refcounted
(slice 29, both backends): `Chan`/`Mutex`/`RwLock`/
`Atomic` copies retain, drops decrement, the last copy
destroys the sync primitive and drops the payload /
queued values; fresh handle receivers drop at statement
end. In `#nonstrict`,
free is a no-op and realloc leaves the old buffer to the
collector (an alias header may still point at it). All 16
`examples/*.kat` now build on this backend. Anything else
is a pointed `E_TOOLCHAIN` naming the construct, never
silently wrong IR.
`--emit-llvm` does not combine with `--target c|wasm`, nor
`--emit-c` with `--target llvm` (one build, one backend).
Cross targets (slice 16): llvm-linux / llvm-linux-arm64
stamp the triple into the IR and link via clang
`--target=...` without `-march=native`; ARM64 IR compiles
to an ARM64 object (verified), full link needs the
aarch64 sysroot. llvm-macos/windows/wasm are pointed
`E_TOOLCHAIN` until per-OS pthread/termios/socket layouts
and libc names are mirrored.
Fallible fns (slice 17): `! E` / `-> T ! E`, bare
return + fallthrough Ok(zero), `return x` wraps Ok
(wrap_ok substituted through generic clones in both
backends -- generic bang fns ICE'd in C before), Result
main: Err -> `error: <msg>`/`error` on stderr, exit 1;
Ok i64/bool -> `(int)Ok` exit code, f64 Ok -> `(int)toI64(Ok)`
(NaN 0, saturated; slice 50 -- bare cast/fptosi diverged
88 vs 136); other Ok types are `E_MAIN` in the checker
(slice 49, both backends).
Error/AnyError are char*.
Roadmap, in order: temporary/container drop parity,
precise GC statepoints + thread-safe collection, per-OS
runtime layouts for macOS/Windows/WASM.

Domain: `katlang.dev` is a placeholder (TBD), not live. Nothing
deploys and nothing goes public without Kaity.
