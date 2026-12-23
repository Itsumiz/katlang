# Kat ecosystem: packages, FFI, website

Kat should feel like C++/Rust/Go ecosystem-wise: find a library online,
grab it, use it — nothing stopping you. Four pieces:

## katpkg — package manager

```sh
katpkg init myapp          # kat.toml + main.kat
katpkg search http         # search the registry
katpkg add http            # add + install into kat_modules/
katpkg install             # install everything in kat.toml
katpkg list                # what's installed (from kat.lock)
katpkg remove http
```

`kat.toml`:

```toml
[package]
name = "myapp"
version = "0.1.0"

[dependencies]
http = "0.1.0"
cool = { git = "https://github.com/someone/kat-cool", rev = "main" }
local = { path = "../local-pkg" }
```

Packages land in `kat_modules/<name>/`, `kat.lock` pins exact
version/source (git commit / tarball sha256 when applicable), and you
import with a plain relative import — no compiler magic:

```kat
#strict
import "kat_modules/http/http.kat";
```

Registry: `registry/index.json` lists packages (name, version,
description, entry, source/git/tarball). Resolution order:
`--registry <path|url>`, `$KAT_REGISTRY_URL`, `./registry/index.json`,
the registry shipped with katpkg, `~/.kat/registry/index.json`
(installed by `install.sh`). Host `index.json` anywhere static and
point `KAT_REGISTRY_URL` at it — relative sources in a hosted index
resolve as tarball URLs. A package is just a directory with
`<name>.kat` at its root (plus its own `kat.toml` for transitive deps).

Starter packages in `packages/`: **http** (HTTP/1.1 server+client
with a method+path router, `HttpResponse.json/html/text` helpers,
query/form parsing, keep-alive, chunked transfer-encoding decoded
both ways, and read/client timeouts — the router owns connection
close; serving is still one connection at a time, no
spawn-per-connection yet), **json** (a `Json` value type:
`jsonParse`/`jsonEncode`, field and index access, and
`jsonFromMap*`/`jsonFromVec*` builders for i64/str/f64/bool plus
nested Vec/Map shapes, so `res.json(hits)` needs no manual string
building; plus the older validate/canonicalize/getter helpers),
**mathx** (clamp/lerp/gcd/primes/…, `mxPi`/`mxTau`/`mxE` pub
consts), **fs** (lines/append/path helpers incl. extension
swap/strip), **text** (builder, slug/title/wrap, pad/center,
strip/ensure prefix/suffix), **collections** (unique, counts/top-N,
chunk/zip, sorted ascending/descending), **csv** (quoted-field
parse/write). Each has README + example + tests, and all seven are
in the registry, so `katpkg add csv` just works.

Two more live in `packages/` but are **not** in the registry and are
frozen staging, not starter packages: **katcord** (Discord bot —
REST over verified TLS is real, gateway not yet) and **katgui**
(retained widgets over X11, Linux first). They import from
`vendor/` in-tree; don't build on them expecting stability yet.

## FFI — call any C library

```kat
#strict
extern fn puts(s: &str) -> i64;
extern fn c_sqrt(x: f64) -> f64 = "sqrt";   // alias the C symbol

fn main() {
    val hello: str = "hello from libc";
    val _r: i64 = puts(&hello);
    println(c_sqrt(144.0));
}
```

```sh
katc build main.kat --link m            # repeatable: --link sqlite3
KAT_LINK=m,sqlite3 katc run main.kat    # or via env
```

Only C-ABI scalars cross the boundary: `i64 f64 bool str &str` in,
plus `void` out (`E_FFI` pointed error otherwise — wrap structs in an
`i64` handle). `str`/`&str` are NUL-terminated `const char*`. Declaring
`puts`/`strlen` never clashes with libc headers (asm-label binding).
See `examples/ffi.kat`. Honest limits: no callbacks, no struct-by-value,
no variadics (no printf), WASM externs become imports the host must
provide, and the declared signature is trusted — lie about it and it's
C-level UB, same as C.

## katbind — use C++ libraries 🐾

Not just C: real C++ classes/templates via a generated shim.

```sh
katbind build examples/cpp/stdcxx.purr examples/cpp/main.kat -o /tmp/cpp-demo
/tmp/cpp-demo   # std::vector / std::string / std::unordered_map from Kat
```

A `.purr` spec names the C++ types/methods you want; katbind emits an
`extern "C"` C++ shim (templates instantiated concretely, exceptions
caught at the boundary) + Kat bindings, compiles it with g++/clang++,
and links libstdc++ into your binary. Handles are opaque `i64`,
`defer x_free(h)` cleans up. Limits: no direct template import, no
callbacks, no struct-by-value — see `examples/cpp/README.md`.

## One-command install

```sh
curl -fsSL https://katlang.dev/install.sh | sh   # placeholder domain, TBD
./install.sh                                     # from a checkout, today
./release.sh                                     # build dist/*.tar.gz + sha256
KAT_RELEASE_URL=<tarball-url> sh install.sh      # install from a release
```

Detects OS/arch, verifies sha256 when available, installs
kat+katc+katpkg+katbind+kat_lsp to `~/.local/bin` (`--prefix`/`--system` to
change), starter registry to `~/.kat/`. Hosting later = attach
`dist/` tarballs to a GitHub release; nothing is deployed yet.
Aliases, because Kat: `katpkg sniff` = search, `bring` = add,
`fetch` = install.

## Website

`site/index.html` — single self-contained file (no CDN), Kat's own
identity, domain placeholder `katlang.dev` (TBD, not
registered, not deployed — Kaity decides hosting). It reads
`../registry/index.json` for the package browser when served over HTTP
and falls back to the starter list on `file://`. Beside it:
`site/playground.html` (try Kat in the browser) and
`site/raytrace.html` (the WASM raytracer demo).

## Speed, honestly

Runtime ~C++/Rust (fib/alloc benches in README), 14 KiB binaries,
`katc check` ~0.2s, portable build ~0.5s, fully optimized
(`-march=native -flto`) build ~1s on hello — most of that second is
clang LTO, not Kat. Two native backends: portable C99 (default) and
an opt-in LLVM backend (`katc build file.kat --target llvm`), plus
WASM. The unified `kat` front door wraps it all (`kat new/run/
build/check/test/fmt/pkg/lsp/explain/repl/targets`). Prototype,
not production-ready.
