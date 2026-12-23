# text

String-building and word ergonomics for [Kat](../../README.md):
a builder instead of `out = out + ...` chains, and the small
word jobs (slug, title, wrap, truncate) as one-liners, over the
`trim`/`toUpper`/`toLower`/`split`/`join`/`repeat` builtins.

```kat
#strict
import "kat_modules/text/text.kat"

fn main() {
    var b: TextBuilder = TextBuilder.new()
    b.line("standings")
    b.line("1. kaity")
    print(b.build())
    println(txSlug("Hello, Kat World!"))  // hello-kat-world
}
```

| name | notes |
|---|---|
| `TextBuilder.new()` | `.add(s)` / `.line(s)` / `.blank()`, `.build()` joins once, `.len()` / `.isEmpty()` / `.clear()`; `build()` twice gives the same text |
| `txWords(s)` | split on whitespace runs, no empty words, `""` → `[]` |
| `txCapitalize(s)` | first character upper, rest untouched |
| `txTitle(s)` | every word capitalized (rest lowercased), single spaces |
| `txSlug(s)` | `Hello, Kat World!` → `hello-kat-world`; ASCII letters/digits only |
| `txCamel(s)` / `txPascal(s)` / `txSnake(s)` / `txKebab(s)` | identifier case conversion, splitting on separators, camel humps and acronyms: `txSnake("HTTPServer")` → `http_server`, `txCamel("kat world")` → `katWorld`; digits stay attached, `""` → `""` |
| `txTruncate(s, max)` | fits `max` bytes, ends with `…` when it had to cut |
| `txCenter(s, width)` | spaces both sides, extra space right |
| `txPadLeft(s, width, fill = " ")` | right-align a column: `txPadLeft("42", 5, "0")` → `00042`; multi-char fill repeats/truncates, `""` fill = spaces |
| `txPadRight(s, width, fill = " ")` | left-align a column: `txPadRight("kat", 6, ".")` → `kat...` |
| `txWrap(s, width)` | greedy word wrap; a word longer than `width` gets its own line, unbroken |
| `txIndent(s, prefix)` | prefix every line; trailing newline preserved |
| `txDedent(s)` | remove the exact space/tab prefix every non-blank line shares (inverse of `txIndent`); whitespace-only lines become `""`, trailing newline preserved |
| `txStripPrefix` / `txStripSuffix` | remove the affix when present, else unchanged |
| `txEnsurePrefix` / `txEnsureSuffix` | add the affix when missing, else unchanged (idempotent: `txEnsureSuffix("dir", "/")` → `dir/`) |
| `txEditDistance(a, b)` | Levenshtein distance, byte-wise: `txEditDistance("kitten", "sitting")` → `3` |
| `txIndexIgnoreCase(s, needle)` / `txContainsIgnoreCase(s, needle)` | ASCII case-insensitive search: byte index or `-1`, `""` needle matches at 0; non-ASCII bytes must match exactly |
| `txClosest(options, input)` | did-you-mean pick: `txClosest(&cmds, "biuld")` → `Some("build")`; first wins ties, `[]` → `None`, no distance cutoff |

The public surface is explicit `pub` (`TextBuilder` + the `tx*`
functions); `_tx` internals are private and enforced across files.

The package has no `#strict`/`#nonstrict` directive, so it inherits
your root file's mode and works in both. String parameters are
borrowed (`&str`): pass a literal, a variable, or a field and it
stays yours afterwards — no copy needed at the call site. The
`txPadLeft`/`txPadRight` fill is borrowed too, with a literal
default (`fill: &str = " "`).

**Limits, honestly:** widths and lengths are bytes (Kat strings
are byte-indexed), `txSlug` drops non-ASCII into the separator
runs, and `txWrap` collapses whitespace like `txWords`.
