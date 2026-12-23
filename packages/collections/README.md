# collections

Vec/Map jobs for [Kat](../../README.md) that the builtins do not
cover yet: order-preserving unique, frequency counts with a
top-N readout, chunk/flatten, sliding windows, set ops
(union/intersect/difference), zip/unzip pairs,
range/repeat, interleave, prefix sums/deltas, mode,
and sorted copies. Vec's own `map`/`filter`/`find`/`count`/`sort`/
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
| `cxModeI64` / `cxModeStr` | most frequent value as `Option`; ties = first-seen, `[]` → `None` |
| `cxChunkI64` / `cxChunkStr` | groups of `size` (last may be short); asserts `size >= 1` |
| `cxFlattenI64` / `cxFlattenStr` | one nesting level removed, order kept |
| `cxWindowsI64` / `cxWindowsStr` | overlapping runs of `size`, step 1, full windows only (`size > len` → `[]`); asserts `size >= 1` |
| `cxUnionI64` / `cxUnionStr` | everything in either side, first-seen order, deduped |
| `cxIntersectI64` / `cxIntersectStr` | what both sides share, in the left side's order |
| `cxDifferenceI64` / `cxDifferenceStr` | what the left side has that the right does not |
| `cxInterleaveI64` / `cxInterleaveStr` | alternate a, b, a, b…; longer side's tail appended, duplicates kept |
| `cxRotateI64` / `cxRotateStr` | left-rotate by k (negative = right, k wraps mod len), fresh copy |
| `cxPrefixSumsI64` | running totals, `out[i]` = sum of `xs[0..=i]` |
| `cxDeltasI64` | step changes `xs[i] - xs[i-1]`, one shorter; `[]`/singleton → `[]` |
| `cxZipStrI64` | `Vec<CxPair>` position by position, cut to the shorter side |
| `cxUnzipStrI64` | pairs back into `CxUnzipped { names, values }`, order/dups kept |
| `cxIndexStr` | name → first index it appears at |
| `cxRange(lo, hi)` | `[lo, ..., hi-1]`; empty when `hi <= lo` |
| `cxRepeatI64` / `cxRepeatStr` | `n` copies; `n <= 0` → `[]` |
| `cxSortedI64` / `cxSortedStr` / `cxSortedDescI64` / `cxSortedDescStr` | fresh sorted Vec (desc = biggest / Z-A first), input untouched |

Inputs are borrowed (`&Vec` / `&Map` / `&str`) and never mutated; results
are fresh owned values. The public surface is explicit `pub`
(the `cx*` functions plus `CxCount`/`CxPair`); `_cx` internals
are private and enforced across files. The package has no `#strict`/`#nonstrict`
directive, so it inherits your root file's mode and works in both.

**Limits, honestly:** concrete `i64`/`str` variants, not generic —
a generic function cannot move an owned element out of a borrowed
`Vec<T>` in `#strict`, so generic unique/chunk would not compile
for the element types people actually hold. `cxTopStr` sorts with
a plain insertion loop, sized for counters, not huge maps.
Unique/set-ops use a seen-`Map` and are O(n) (they were O(n²)
`contains` scans: five rounds of the four i64 ops on 12k elements
went ~1.6s → ~0.015s, same results). One compiler bug this
exposed, pre-existing in the old code too: in `#nonstrict` at
that scale the C99 GC loses live Vec/Map roots and set-ops can
return wrong lengths (old code returned 0 for a 4000-element
difference; layout-dependent). `#strict` is correct at scale;
treat large `#nonstrict` collections work as unproven until the
GC rooting fix lands.
