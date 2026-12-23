# csv

Comma-separated values for [Kat](../../README.md): quoted fields,
`""` escapes, commas and newlines inside quotes, CRLF or LF row
endings — the RFC 4180 shape spreadsheets emit, so a field
containing a comma stops breaking `split(",")` code.

## Usage

```sh
katpkg add csv
```

```kat
#strict
import "kat_modules/csv/csv.kat"

fn main() {
    val rows = csvParse("name,score\nkaity,10\nlily,7\n")
    println(rows[1][0])                          // kaity
    println(csvRecords(&rows)[0]["score"])  // 10
    print(csvWrite(&rows))                       // round-trips
}
```

All public names are prefixed `csv` because Kat imports are a flat
namespace, and the public surface is explicit `pub` — `_csv`
internals are private (calling one from your file is `E_VIS`). The
package has no `#strict`/`#nonstrict` directive, so it inherits
your root file's mode and works in both.

## API

| function | notes |
|---|---|
| `csvParse(s)` | `Vec<Vec<str>>`; `""` → `[]`, trailing newline adds no row, interior blank line is `[""]` |
| `csvTryParse(s)` | `Result<…, str>`; unterminated quoted field is an `Err` naming the opening quote's byte offset |
| `csvEscape(field)` | quoted only when needed (comma, quote, newline, CR, leading/trailing space or tab) |
| `csvRow(&row)` | one CSV line, no trailing newline |
| `csvWrite(&rows)` | whole document, trailing newline; `[]` → `""` |
| `csvGet(&rows, r, c, fallback)` | ragged-safe field access |
| `csvColumn(&rows, c)` | every row's field `c`; short rows give `""`, negative `c` gives `[]` |
| `csvHeaderIndex(&header, name)` | exact match, `-1` when absent |
| `csvColumnByName(&rows, name)` | column under a header name, header excluded; unknown name gives `[]` |
| `csvRecords(&rows)` | one `Map<str, str>` per data row keyed by the header; ragged missing field is `""`, extra fields dropped, repeated header keeps the later column |
| `csvRowsFromRecords(&header, &records)` | header row + one row per record in header order; missing name writes `""` |
| `csvSelect(&rows, &names)` | project/reorder columns by header name, requested order; unknown name is a column of `""`, repeats allowed, no rows gives `[]` |
| `csvSortBy(&rows, name, descending=false)` | header pinned, data rows stable-sorted lexicographically by that column (`"10"` before `"7"`); ragged key is `""`, unknown name leaves order unchanged, input untouched |
| `csvFilterBy(&rows, name, value)` | header pinned, data rows where that column exactly equals `value`, original order; ragged missing field is `""`, unknown name matches nothing (header only), input untouched |
| `csvCountBy(&rows, name)` | `Map<str, i64>` of data-row counts per value in that column, header excluded; ragged missing field counts under `""`, unknown name / no rows / header-only gives an empty map, input untouched |
| `csvGroupBy(&rows, name)` | `Map<str, Vec<Vec<str>>>` of the data rows grouped by value in that column, original order per group, header excluded; ragged missing field groups under `""`, unknown name / no rows / header-only gives an empty map, input untouched |
| `csvSumBy(&rows, groupName, valueName)` | `Map<str, i64>` of per-group sums of an i64 column (via `parseI64`), header excluded; ragged/non-numeric value contributes 0 but its group still appears, ragged group field sums under `""`, either name unknown / no rows / header-only gives an empty map, input untouched |
| `csvAvgBy(&rows, groupName, valueName)` | `Map<str, f64>` of per-group means of a numeric column, header excluded; ragged/non-numeric values are skipped entirely (not counted as 0) but their group still appears (0.0 if no numeric values), ragged group field averages under `""`, either name unknown / no rows / header-only gives an empty map, input untouched |
| `csvMinBy(&rows, groupName, valueName)` / `csvMaxBy(...)` | `Map<str, f64>` of per-group smallest/largest numeric values, header excluded; ragged/non-numeric values are skipped and a group with no numeric values is omitted (check `has(k)`), ragged group field lands under `""`, either name unknown / no rows / header-only gives an empty map, input untouched |

## Limits

- Reading is lenient, on purpose: spaces are kept as-is (no
  trimming), a quote only opens a quoted field at the very start
  of a field, text after a closing quote is kept, and
  `csvParse` lets an unterminated quote run to end of input
  (`csvTryParse` is the strict door).
- Whole document in memory, like the rest of Kat's string world;
  there is no streaming reader yet.

## Files

- `csv.kat` — the package
- `example.kat` — runnable demo: `katc run packages/csv/example.kat`
- `test_csv.kat` — asserts for every function:
  `katc run packages/csv/test_csv.kat`
