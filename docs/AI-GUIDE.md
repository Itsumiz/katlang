# Writing Kat as an AI

Kat is designed to be written by AI tools as much as humans:
predictable syntax, pointed errors with stable codes, `--json`
diagnostics. This guide is the workflow. Reference: `llms-full.txt`.
Recipes: `cookbook.md`. Docs version: katc 0.2.0, 2026-12-24.

## The loop

```sh
katc check file.kat --json     # 1. check, machine-readable
# 2. fix by diagnostics[].code + hint at line/column
katc fmt file.kat --write      # 3. canonical formatting
katc run file.kat              # 4. run it
katc check file.kat --deny-warnings   # CI gate
```

Diagnostics are single-error (first failure wins) — fix one,
re-check. Warnings ride in the same JSON with
`"severity": "warning"` and `ok: true`; treat them as real
(unused bindings usually mean a logic bug). Prefix a name with
`_` only when deliberately unused.

## Pick the memory model first

- `#strict` — default choice for new code. Ownership + borrow
  checker + deterministic RAII drops, no GC, zero GC symbols in an
  all-strict binary. Verify leak freedom with `allocLive()`.
- `#nonstrict` — GC (thread-safe Purr Collector; spawn/chan work),
  aliasing, no move errors. Best for scripts, prototypes,
  string-heavy glue. Type checks still on.
- Gradual strictness: start `#nonstrict`, flip files to `#strict`
  one at a time. Interop is one-way — `#nonstrict` may import
  `#strict`; `#strict` importing `#nonstrict` is `E_IMPORT`. In a
  mixed program the GC owns boundary allocations and strict drop
  glue is disabled; each function is still checked under its own
  file's directive.

## Mistakes AI makes in Kat (and the fix)

| Mistake | What happens | Write instead |
|---|---|---|
| Missing `#strict` line 1 | directive error | Always line 1 |
| `read_file(...)`, `tcp_listen(...)` | `E_NAME` + "did you mean readFile?" | camelCase builtins: `readFile`, `tcpListen`, `strOf`, `sleepMs` |
| `x := 5` | pointed error | `var x = 5` or `val x = 5` |
| Semicolons everywhere | accepted, fmt removes | Just omit them |
| `if count { }` | type error, no truthiness | `if count > 0 { }` |
| `var s: str` (no initializer) | compile error | Every declaration initializes |
| Using a value after passing it by value | `E_MOVE` | Take `&str`/`&T` params to borrow; auto-borrow at call site |
| `bump(n)` for `&mut` param | pointed error | `bump(&mut n)` — mutation is explicit |
| `add(a, scale(b, 2.0))` | `E_BORROW`: cannot borrow a temporary | Bind temp: `val tmp = scale(b, 2.0)` then `add(a, tmp)` |
| `eat(p.name)` partial move | `E_MOVE` | Move whole `p`, read field without consuming, or `#nonstrict` |
| Mutating through `&T` / a `val` field | `E_BORROW` / `E_IMMUTABLE` | `&mut T` param + `var` binding |
| Returning `&local` or closure borrowing local | borrow-escape error | Return owned value; `move \|x\| ...` capture |
| Assuming namespace-only imports / calling a package's `_`-private helper | flat import still works; once a file marks anything `pub`, the rest is file-private (`E_VIS`) | `import "../packages/http/http.kat"` and call only the documented `pub` surface; selective `import "katcord": Bot` exists too |
| `null`, exceptions, try/catch | don't exist | `Option`/`Result` + `?`, `assert`/`panic` for programmer errors |
| `?` in `main` / mismatched error type | `E_TRY` | Enclosing fn returns matching `Option`/`Result` (same error type, or `impl From<Inner> for Outer` converts) |
| Guard-style mutex (`val g = m.lock()`) | no such method | Scoped: `m.lock { data => data += 1 }` — unlocks every exit, returns closure value |
| Reusing a `move \|x\| ...` closure / storing a borrow-capture closure | `E_MOVE` / `E_BORROW` (fnmove is call-once; fnborrow is local-only) | Plain `fn(T) -> U` for storable/copyable; `move` capture to return/spawn |
| Copying a `&mut` (`val r2 = r`) | move error — `&mut T` moves, `&T` copies | Pass the `&mut` on (consumes it), or downgrade to `&T` for reads |
| String literal inside interpolation `"{f("x")}"` | parse error: unclosed `{` | Bind to a `val` first, interpolate the name |
| Iterating a string `for c in s` | error | `charCount(s)` + `codepointAt(s, i)` |
| Assuming GC in `#strict` / `gcCollect()` there | `E_GC` | GC builtins are `#nonstrict` only |
| Threads + `#nonstrict` | works — thread-safe Purr Collector | spawn/parallel for/chan Go-style in either mode |
| `#strict` file importing `#nonstrict` | `E_IMPORT` (one-way interop) | Flip the import to `#strict`, or import from the `#nonstrict` side |
| WASM file/TCP/thread assumptions | OS builtins stubbed, spawn inline | Pure computation on WASM; native for OS work |

## Style that compiles first try

- One declaration story: `val` unless it must change, then `var`.
- Borrow by default in signatures: `fn f(s: &str, p: &Point)`.
  Consume (`s: str`) only when taking ownership is the point.
- Bind intermediate owned values to `val`s before passing them
  into borrow parameters (the temporary rule above). Math-heavy
  code reads as a sequence of named steps — see
  `examples/raytrace.kat`.
- Prefer `match` over if-chains on enums; exhaustiveness is
  proven for you. Prefer `for i in 0..n` over manual while loops.
- Interpolation over concatenation: `"{name}: {score}"`.
  In hot loops printing numbers, `print(n)` directly avoids
  per-iteration string allocation.
- Collections: `Vec<T>`/`Map<K,V>`; write `var xs = []` /
  `var scores = [:]` (element types inferred from first push/store)
  or literals `val xs: Vec<i64> = [1, 2]` / `["kaity": 3]` — not
  `Vec.new()`/`Map.new()` ceremony. Unannotated `[1, 2]` is a fixed
  array (len/index/for-in only, no sort/push). Search with
  `xs.indexOf(v)` (-1 absent) / `xs.find(|x| ...)` -> Option, don't
  hand-roll a find loop. Mutating methods need a `var` (or `&mut`
  receiver).
- Enums read bare where the type is known: `val s: Shape =
  Circle(2.0)`, `match s { Circle(r) => ..., Dot => ... }`.
  Qualified `Shape.Circle` still works and is required in patterns
  for variants named None/Some/Ok/Err (Option/Result claim those).
- Errors as values: `Option<T>`/`Result<T, E>` + `?` to propagate,
  `unwrapOr`/`map`/`expect`/`isSome`/`isOk` to consume. No
  exceptions exist; `assert`/`panic` are for programmer errors.
- Shared state: `Mutex<T>` scoped lock (`m.lock { data => ... }`),
  `RwLock<T>` (`m.read { data => ... }` lends `&T`,
  `m.write { data => ... }` lends `&mut T`), or channels;
  `AtomicI64` for counters. Returning an owned payload from a
  lock closure is `E_BORROW`; return a scalar/`str` computed
  inside.
- Leak check in `#strict`: `println(allocLive())` — owned locals
  return it to baseline at scope exit; live `Mutex`/`Chan` handles
  stay counted while reachable.

## Starter packages (don't hand-roll these)

`katpkg add <name>`, then `import "kat_modules/<name>/<name>.kat"`
(in-repo: `import "../packages/<name>/<name>.kat"`). Recipes in
`cookbook.md`, full API in each `packages/<name>/README.md`.
Package string parameters are borrowed (`&str`): pass literals,
variables, fields (`req.body`) or temporaries as-is — never
`s + ""` / `.clone()` just to call a package function.

- `http` — router: `app.get("/x", |req| HttpResponse.json(body))`
  (`HttpResponse.text`/`html`/`json`, `.status(code)`, `.header(k, v)`;
  `json` takes an already-encoded string, e.g.
  `hits.lock { h => jsonEncode(jsonFromMapI64(h)) }` from the json
  package — there is no `res.json(...)`; handler state rides in a
  captured `Mutex<...>` handle, capturing a plain Map/Vec by
  reference is not landed yet). Routes are exact, `*`, or `/prefix/*` —
  no `:param` segments yet; read inputs with `httpQuery(&req, name)`
  / `httpForm(&req, name)` (urlencoded POST body), build client
  bodies with `httpFormEncode(&fields)`, `httpUrlEncode`/`httpUrlDecode`
  for single values. `app.before(|req| ...)` hook, `app.timeout(ms)`,
  keep-alive, chunked decoding. Single-threaded accept loop today:
  fn values are not Send/Sync yet, so no spawn-per-connection —
  don't fake it.
- `json` — value type: `jsonParse`, `jsonEncode`, `jsonField`/
  `jsonAt`, converters `jsonFromMapI64/Str/F64/Bool`,
  `jsonFromVecI64/Str/F64/Bool`, nested `jsonFromVecVecStr/I64`,
  `jsonFromMapVecStr/I64` (all take `&collection`); inverse
  `jsonToMapStr/I64/F64/Bool(&j)` / `jsonToVecStr/I64/F64/Bool(&j)` read a parsed doc back
  into plain collections (wrong-typed entries skipped), nested
  `jsonToVecVecStr/I64(&j)` / `jsonToMapVecStr/I64(&j)` for rows and
  grouped lists. Never build
  JSON by string concatenation.
- `fs` — `fsReadOr`, `fsReadLines`/`fsWriteLines`, `fsAppendLine`,
  path helpers (`fsBase`/`fsDir`/`fsExt`/`fsStem`/`fsWithExt`/`fsJoin`).
- `text` — `TextBuilder` (join once, not `+=` chains), `txWords`,
  `txSlug`, `txTitle`, `txCamel`/`txPascal`/`txSnake`/`txKebab`, `txTruncate`, `txWrap`, `txCenter`.
- `collections` — `cxUniqueStr`, `cxCountsStr`, `cxTopStr`,
  `cxChunkStr`, `cxInterleaveStr`, `cxRotateStr`, `cxPrefixSumsI64`/`cxDeltasI64`, `cxZipStrI64`/`cxUnzipStrI64`, `cxSortedStr` (concrete i64/str
  variants; generic owned-element helpers are `E_MOVE` in #strict).
- `csv` — `csvParse`/`csvTryParse`, `csvRow`/`csvWrite`,
  `csvColumnByName` (quoted fields round-trip).
- `mathx` — `mxPi`/`mxTau`/`mxE` (pub consts, not calls), `mxClampI64`/`mxClampF64`, `mxLerp`, `mxGcd`, `mxApproxEq(a, b)` (eps defaults), `mxMeanF64(xs)`/`mxMedianF64(xs)`/`mxStdDevF64(xs)` (Option, None on empty).

`katcord`/`katgui` exist but are feature-frozen; use only what
their READMEs show, don't invent API.

## Verifying your work

1. `katc check --json` clean, `--deny-warnings` clean.
2. `katc fmt --check` clean.
3. Run it. For WASM: `katc build --target wasm -o x.wasm` then
   `node examples/run_wasm.mjs x.wasm` (output via `kat_write`;
   note `eprintln` also lands on stdout under WASM).
4. Never claim a feature works from docs alone — if it is in
   the ROADMAP section of `llms-full.txt`, it does not exist.
