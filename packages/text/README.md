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
| `txTruncate(s, max)` | fits `max` bytes, ends with `…` when it had to cut |
| `txCenter(s, width)` | spaces both sides, extra space right |
| `txWrap(s, width)` | greedy word wrap; a word longer than `width` gets its own line, unbroken |
| `txIndent(s, prefix)` | prefix every line; trailing newline preserved |
| `txStripPrefix` / `txStripSuffix` | remove the affix when present, else unchanged |

The public surface is explicit `pub` (`TextBuilder` + the `tx*`
functions); `_tx` internals are private and enforced across files.

The package has no `#strict`/`#nonstrict` directive, so it inherits
your root file's mode and works in both. String parameters are by
value like Kat's builtins: in `#strict`, pass `s + ""` when you
still need your copy.

**Limits, honestly:** widths and lengths are bytes (Kat strings
are byte-indexed), `txSlug` drops non-ASCII into the separator
runs, and `txWrap` collapses whitespace like `txWords`.
