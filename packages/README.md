# Kat packages

Starter packages written in Kat itself. Add one to your project and
import it:

```sh
katpkg add json
```

```kat
import "kat_modules/json/json.kat"
```

| Package | What it does |
| --- | --- |
| [http](http/) | HTTP/1.1 server + client: router, `res.json`, keep-alive, chunked, timeouts (single-threaded; fn values are not Send/Sync yet) |
| [json](json/) | `Json` value type: parse, field/index access, encode; Map/Vec constructors |
| [csv](csv/) | CSV parse/write: quoted fields, escapes, header/column helpers |
| [fs](fs/) | File-IO ergonomics: lines, append-line, path helpers |
| [text](text/) | String builder + word helpers: slug, title, wrap, truncate |
| [collections](collections/) | Vec/Map helpers: unique, counts, top-N, chunk, zip, sorted copies |
| [mathx](mathx/) | Extra math: clamp, lerp, gcd, primes, distance |

Each package has its own README, a runnable `example.kat`, and a
`test_<name>.kat` that runs in both `#strict` and `#nonstrict`.
[examples/standings.kat](../examples/standings.kat) shows csv,
collections, text, and json composing in one small program.

Also in this tree, feature-frozen and not in the registry:
[katcord](katcord/) (Discord bot library, REST real, gateway not
yet) and [katgui](katgui/) (native GUI over X11).
