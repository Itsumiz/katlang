# json

JSON for [Kat](../../README.md): a `Json` value type you parse into,
walk, and encode back — plus the older string builders, validator,
and flat-object getters underneath.

```kat
#strict
import "kat_modules/json/json.kat"

fn main() {
    val hits = ["/": 3]
    println(jsonEncode(jsonFromMapI64(&hits)))  // {"/":3}

    val wire = "{{\"name\":\"kaity\",\"tags\":[\"maid\"]}}"
    val doc: Json = jsonParse(wire) else Json.Null
    println(jsonAsStr(jsonField(&doc, "name"), "?"))
    val tags: Json = jsonField(&doc, "tags")
    println(jsonAsStr(jsonAt(&tags, 0), "?"))
}
```

`Json` is `Null | Bool(bool) | Int(i64) | Num(f64) | Str(str) |
Arr(Vec<Json>) | Obj(Vec<JsonPair>)`. Integer-form numbers parse to
`Int` (exact, saturating); fractions/exponents to `Num`. Objects
keep document order and duplicate keys (`jsonField` returns the
first match).

| function | notes |
|---|---|
| `jsonParse(s)` | `Result<Json, str>`, Err names the byte offset |
| `jsonEncode(j)` | compact JSON; by value, so `jsonEncode(jsonFromMapI64(&m))` just works |
| `jsonClone(&j)` | deep copy (keep yours in `#strict` before a consuming call) |
| `jsonField(&j, key)` / `jsonAt(&j, i)` | owned copy, `Json.Null` when absent — walking a missing path yields Null, not an error |
| `jsonAsStr/I64/F64/Bool(j, fallback)` | by value, pairs with `jsonField`/`jsonAt` results |
| `jsonIsNull(&j)` / `jsonLen(&j)` | len = elements/keys, byte length for Str |
| `jsonFromMapI64/Str/F64/Bool(&m)` | `Map<str, _>` → `Json.Obj` |
| `jsonFromVecI64/Str/F64/Bool(&v)` | `Vec<_>` → `Json.Arr` |
| `jsonFromVecVecStr/I64(&rows)` | `Vec<Vec<_>>` (CSV rows) → nested `Json.Arr` |
| `jsonFromMapVecStr/I64(&m)` | `Map<str, Vec<_>>` (grouped lists) → `Json.Obj` of arrays |

The package has no `#strict`/`#nonstrict` directive, so it inherits
your root file's mode and works in both.

> **Kat gotcha:** `{` inside a string literal starts interpolation,
> and `}}` collapses to one `}`. JSON literals in your code need
> `{{` for the opening brace: `"{{\"a\":1}"` is `{"a":1}`.

## String builders / getters (older surface)

Still supported; prefer the value type for new code.



Building:

| function | notes |
|---|---|
| `jsonEscape(s)` | escape for inside quotes (no quotes added) |
| `jsonQuote(s)` / `jsonStringifyStr(s)` | complete JSON string literal |
| `jsonStringifyI64(x)` `jsonStringifyBool(x)` | |
| `jsonStringifyF64(x)` | NaN/±inf → `null`; ~10 significant digits (Kat `strOf`) |
| `jsonPutStr/i64/f64/bool/null(obj, key, value)` | thread `obj` from `""` through puts |
| `jsonPutRaw(obj, key, raw_json)` | embed a built/validated JSON value verbatim |
| `jsonObjEnd(obj)` | close object; `""` → `"{}"` |
| `jsonArrStr/i64/f64/bool/null/raw(arr, value)` | same pattern for arrays |
| `jsonArrEnd(arr)` | close array; `""` → `"[]"` |

Validating / canonicalizing:

| function | notes |
|---|---|
| `jsonIsValid(s)` | exactly one JSON value, whitespace allowed around it |
| `jsonCanonicalize(s)` | compact form, or `""` if invalid |
| `jsonErrorPos(s)` | byte offset of first syntax error, `-1` if valid |

Canonical form: whitespace removed, strings re-escaped minimally
(`\u0041` → `A`, `\/` → `/`, control characters stay escaped),
numbers kept **verbatim** (no precision loss; only `-0` → `0`),
object key order and duplicate keys preserved.

Reading (top-level keys of a JSON object):

| function | default when missing / wrong type / invalid |
|---|---|
| `jsonHasKey(doc, key)` | `false` |
| `jsonGetStr(doc, key)` / `jsonGetStrOr(doc, key, fallback)` | `""` / fallback |
| `jsonGetI64(doc, key)` / `jsonGetI64Or(...)` | `0` / fallback |
| `jsonGetF64(doc, key)` / `jsonGetF64Or(...)` | `0.0` / fallback |
| `jsonGetBool(doc, key)` / `jsonGetBoolOr(...)` | `false` / fallback |

The whole document is validated before a key is read, so malformed
JSON yields defaults, never a half-trusted value. Nested values are
validated and skipped — getters read top-level keys only.
`jsonGetI64` only accepts integer-form numbers (`2.5` and `1e3`
give the default); `jsonGetF64` accepts any JSON number.

## Limits (honest list)

- `Obj` holds `Vec<JsonPair>`, not `Map<str, Json>`: a recursive
  Map payload is currently a compiler ICE (cyclic struct layout).
  The pair Vec preserves key order, so it may stay regardless.
  Field lookup is a linear scan.
- Nesting deeper than **200** levels is rejected as invalid
  (recursion guard), not a crash.
- Raw bytes ≥ 0x80 inside strings are passed through: UTF-8 is
  preserved but **not validated** for well-formedness. `\uXXXX`
  escapes are fully decoded, including surrogate pairs; a lone
  surrogate is invalid.
- A decoded `\u0000` cannot live in a Kat `str` (NUL-terminated),
  so `jsonGetStr` drops it. Canonical form keeps the escape.
- Duplicate keys: canonicalize preserves them; getters return the
  first match.
- `jsonStringifyF64` inherits Kat `strOf` formatting
  (~10 significant digits), so building with f64 can lose precision
  that parsing preserves.
- Builders are O(n²) in document size (string concat). Fine for
  config/API-sized documents, not for megabyte JSON.
- The documented API is `pub`; parser internals are private and
  calling one from your file is `E_VIS`.

Works on native and WASM (pure string code, no OS builtins).
Number getters parse tokens by hand — Kat's WASM `parseF64` stub
doesn't handle exponents — so results match on both targets;
`jsonGetF64` precision is ~15 significant digits, overflow gives
±inf, and `jsonGetI64` saturates at the i64 limits.

## Files

- `json.kat` — the package
- `example.kat` — runnable demo: `katc run packages/json/example.kat`
- `test_json.kat` — asserts (nested, escapes, invalid input):
  `katc run packages/json/test_json.kat`
