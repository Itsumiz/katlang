# collections

Vec/Map jobs for [Kat](../../README.md) that the builtins do not
cover yet: order-preserving unique, frequency counts with a
top-N readout, chunk/flatten, zip pairs, range/repeat, and
sorted copies. Vec's own `map`/`filter`/`find`/`count`/`sort`/
`sum`/`min`/`max` are builtins and are not re-wrapped here.

```kat
#strict
import "kat_modules/collections/collections.kat"

fn main() {
    val hits: Vec<str> = ["/", "/about", "/", "/api", "/about", "/"]
    val counts: Map<str, i64> = cxCountsStr(&hits)
    for top in cxTopStr(&counts, 3) {
        println("{top.name}: {top.count}")
    }
}
```

| name | notes |
|---|---|
| `cxUniqueI64` / `cxUniqueStr` | duplicates removed, first-seen order kept |
| `cxCountsStr` / `cxCountsI64` | value → how many times it appears |
| `cxTopStr(counts, n)` | `Vec<CxCount>` biggest first, ties A-Z; `n <= 0` → `[]` |
| `cxMergeCounts(&mut into, &extra)` | add one counter into another |
| `cxChunkI64` / `cxChunkStr` | groups of `size` (last may be short); asserts `size >= 1` |
| `cxFlattenI64` / `cxFlattenStr` | one nesting level removed, order kept |
| `cxZipStrI64` | `Vec<CxPair>` position by position, cut to the shorter side |
| `cxIndexStr` | name → first index it appears at |
| `cxRange(lo, hi)` | `[lo, ..., hi-1]`; empty when `hi <= lo` |
| `cxRepeatI64` / `cxRepeatStr` | `n` copies; `n <= 0` → `[]` |
| `cxSortedI64` / `cxSortedStr` / `cxSortedDescI64` | fresh sorted Vec, input untouched |

Inputs are borrowed (`&Vec` / `&Map`) and never mutated; results
are fresh owned values. The public surface is explicit `pub`
(the `cx*` functions plus `CxCount`/`CxPair`); `_cx` internals
are private and enforced across files. The package has no `#strict`/`#nonstrict`
directive, so it inherits your root file's mode and works in both.

**Limits, honestly:** concrete `i64`/`str` variants, not generic —
a generic function cannot move an owned element out of a borrowed
`Vec<T>` in `#strict`, so generic unique/chunk would not compile
for the element types people actually hold. `cxTopStr` sorts with
a plain insertion loop, sized for counters, not huge maps.
