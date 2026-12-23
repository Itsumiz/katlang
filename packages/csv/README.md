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
    println(csvColumnByName(&rows, "score")[0])  // 10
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
