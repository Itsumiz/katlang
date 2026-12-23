# fs

File-IO ergonomics for [Kat](../../README.md): lines and paths
without manual split/join work, over the `readFile`/`writeFile`/
`appendFile`/`fileExists` builtins.

```kat
#strict
import "kat_modules/fs/fs.kat"

fn main() {
    val lines: Vec<str> = fsReadLines("notes.txt")
    val _ok: bool = fsAppendLine("notes.txt", "one more")
    println(fsBase("a/b/notes.txt"))  // notes.txt
}
```

| function | notes |
|---|---|
| `fsReadOr(path, fallback)` | contents, or fallback when missing (existing empty file gives `""`) |
| `fsLines(text)` | split on `\n`/`\r\n`; trailing newline adds no empty line; `""` → `[]` |
| `fsReadLines(path)` | lines of a file, `[]` when missing or empty |
| `fsWriteLines(path, &lines)` | each line + `\n`; `[]` writes an empty file; lines borrowed |
| `fsAppendLine(path, line)` | appends, inserting the separator newline when the file lacks one (reads the file to check) |
| `fsBase` / `fsDir` | last component / everything before it (`"."` when none, `"/"` at root) |
| `fsExt` / `fsStem` | extension without dot / base without extension (`.gitignore` has no extension) |
| `fsWithExt(path, ext)` | extension replaced or added (`"a/notes.txt"`, `"md"` → `"a/notes.md"`); leading dot optional, `""` strips |
| `fsJoin(a, b)` | exactly one `/` between the pieces |
| `fsNormalize(path)` | clean form: `//` and `.` drop, `..` pops (`"a/./b/../c/"` → `"a/c"`); leading `..` kept when relative, clamped at root; `""` → `"."` |
| `fsRelative(from, to)` | `to` as seen from directory `from` (`"a/b"`, `"a/c.txt"` → `"../c.txt"`; same → `"."`); absolute/relative mix returns the normalized target |

The public API above is the `pub` surface; `_fs*` helpers are
private to the package file. The package has no `#strict`/`#nonstrict` directive, so it inherits
your root file's mode and works in both. String parameters are
borrowed (`&str`): pass a literal, a variable, or a field and it
stays yours afterwards — no copy needed at the call site.

**Limits, honestly:** whole-file reads (the builtins are whole-file
too), POSIX `/` paths only, and no directory listing or metadata —
those need new builtins and are not faked here.
