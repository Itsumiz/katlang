# Kat cookbook

Small complete recipes. Every `kat` block below is compile-checked
against katc 0.2.0 (2026-12-23) unless marked roadmap. Import paths
assume this repo layout (`docs/` beside `packages/`); in your own
project use `katpkg add <name>` + `import "kat_modules/<name>/<name>.kat"`
(starter packages: http, json, mathx, fs, text, collections, csv).

## CLI args and input

```kat
#strict
fn main() {
    val name = input("your name? ")
    println("hello {name}, {argCount()} args, os={osName()}")
    for a in args() {
        println("arg: {a}")
    }
}
```

## Files

```kat
#strict
fn main() {
    val path = "notes.txt"
    val ok = writeFile(path, "hello from Kat\n")
    println("wrote = {ok}, exists = {fileExists(path)}")
    val data = readFile(path)
    val hasKat = contains(data, "Kat")
    println("contains Kat = {hasKat}")
    println("upper = {toUpper(trim(data))}")
    println("deleted = {deleteFile(path)}")
}
```

## Vec, Map, closures

```kat
#strict
fn main() {
    var xs = []
    xs.push(3)
    xs.push(1)
    xs.push(2)
    xs.sort()
    val doubled = xs.map(|x| x * 2)
    for v in doubled {
        println(v)
    }
    var scores = [:]
    scores.set("kaity", 100)
    println(scores.getOr("nobody", 0))
    val hasKaity = scores.has("kaity")
    println("has kaity = {hasKaity}")
}
```

## Enums and match

```kat
#strict
enum Shape { Circle(f64), Rect(f64), None }

fn area(s: &Shape) -> f64 {
    return match s {
        Shape.Circle(r) => 3.14159 * r * r,
        Shape.Rect(w) => w * w,
        Shape.None => 0.0,
    }
}

fn main() {
    val c = Shape.Circle(2.0)
    println("area = {area(c)}")
}
```

## Threads: fan-out workers over channels

```kat
#strict
fn worker(ch: Chan<i64>, n: i64) {
    ch.send(n * n)
}

fn main() {
    val results = chan<i64>(16)
    for i in 1..=5 {
        spawn worker(results, i)
    }
    var total = 0
    for _i in 0..5 {
        total += results.recv()
    }
    println("sum of squares = {total}")
}
```

## JSON (package)

```kat
#strict
import "../packages/json/json.kat"

fn main() {
    val hits = ["/": 3, "/about": 1]
    println(jsonEncode(jsonFromMapI64(&hits)))
    val wire: str = "{{\"name\":\"Kaity\",\"tags\":[\"kat\",\"🎀\"]}}"
    val doc: Json = jsonParse(wire) else Json.Null
    println(jsonAsStr(jsonField(&doc, "name"), "?"))
    val tags: Json = jsonField(&doc, "tags")
    println(jsonAsStr(jsonAt(&tags, 1), "?"))
    println(jsonAsStr(jsonField(&doc, "missing"), "none"))
}
```

`jsonParse` gives a `Json` value; walking a missing field yields
`Json.Null`, so the fallback in `jsonAsStr` is what prints. Note
`{{` in the wire literal: a single `{` starts interpolation.
The older string builders (`jsonPutStr` … `jsonObjEnd`) still work;
prefer the value type for new code.

## HTTP server + client (package)

```kat
#nonstrict
import "../packages/http/http.kat"
import "../packages/json/json.kat"

fn main() {
    val listener = tcpListen(0)
    val port = tcpPort(listener)
    val pid = fork()
    if pid == 0 {
        var hits: Mutex<Map<str, i64>> = Mutex.new([:])
        var app: HttpRouter = HttpRouter.new()
        app.before(|req| {
            hits.lock { h => h[req.path] = h.getOr(req.path, 0) + 1 }
        })
        app.get("/", |_req| HttpResponse.html("<h1>hello from Kat 🎀</h1>"))
        app.get("/api/hits", |_req| HttpResponse.json(hits.lock { h => jsonEncode(jsonFromMapI64(h)) }))
        app.post("/echo", |req| HttpResponse.text(req.body.clone()))
        app.serveN(listener, 3)
        exit(0)
    }
    val home = httpGet("127.0.0.1", port, "/")
    val homeStatus = httpStatusCode(home + "")
    println("GET / -> {homeStatus} {httpBody(home)}")
    val echoed = httpPost("127.0.0.1", port, "/echo", "text/plain", "ping")
    println("POST /echo -> {httpBody(echoed)}")
    val hits = httpGet("127.0.0.1", port, "/api/hits")
    println("GET /api/hits -> {httpBody(hits)}")
    val _status = waitPid(pid)
    tcpClose(listener)
}
```

Handlers return an `HttpResponse`; the router owns accept, the
404/405 defaults, keep-alive, and closing each connection — no
`tcpClose` boilerplate, no manual JSON. Shared state rides in a
`Mutex` handle the closures can capture (capturing a plain
`Map`/`Vec` by reference in `#nonstrict` is a compiler slice still
owed). For a standalone server you can curl, swap `serveN` for
`app.serve(tcpListen(8080))` — see `packages/http/example_server.kat`.

## Files by lines, paths (fs package)

```kat
#strict
import "../packages/fs/fs.kat"

fn main() {
    val lines: Vec<str> = ["hello", "from kat"]
    val _wrote: bool = fsWriteLines("kat_cookbook.txt", &lines)
    val _ok: bool = fsAppendLine("kat_cookbook.txt", "one more")
    for line in fsReadLines("kat_cookbook.txt") {
        println(line)
    }
    println(fsStem("a/b/notes.txt") + "." + fsExt("a/b/notes.txt"))
    val _gone: bool = deleteFile("kat_cookbook.txt")
}
```

## Building text (text package)

```kat
#strict
import "../packages/text/text.kat"

fn main() {
    var b: TextBuilder = TextBuilder.new()
    b.line(txCenter("standings", 21))
    b.line("1. kaity")
    print(b.build())
    println(txSlug("Hello, Kat World!"))
}
```

`TextBuilder` joins its parts once in `build()` instead of an
`out = out + ...` chain; `txTitle`/`txWrap`/`txTruncate`/`txIndent`
cover the other small word jobs.

## Counts and top-N (collections package)

```kat
#strict
import "../packages/collections/collections.kat"

fn main() {
    val hits: Vec<str> = ["/", "/about", "/", "/api", "/about", "/"]
    val counts: Map<str, i64> = cxCountsStr(&hits)
    for top in cxTopStr(&counts, 2) {
        println("{top.name}: {top.count}")
    }
}
```

Also `cxUniqueStr`, `cxChunkStr`, `cxZipStrI64`, `cxSortedStr` —
concrete `i64`/`str` variants (a generic cannot move an owned
element out of a borrowed `Vec<T>` in `#strict` yet).

## CSV (package)

```kat
#strict
import "../packages/csv/csv.kat"

fn main() {
    val rows: Vec<Vec<str>> = csvParse("name,score
\"ww,5ts\",3
kaity,10
")
    println(csvColumnByName(&rows, "name")[0])
    print(csvWrite(&rows))
}
```

Quoted fields, `""` escapes, commas/newlines inside quotes, CRLF —
the shape spreadsheets emit, where `split(",")` falls over.
`csvTryParse` is the strict door (unterminated quote is an `Err`).

## C FFI

```kat
#strict
extern fn puts(s: &str) -> i64
extern fn cSqrt(x: f64) -> f64 = "sqrt"

fn main() {
    val hello: str = "hello from libc"
    val _r = puts(hello)
    println(cSqrt(144.0))
}
```

Build with `katc build main.kat --link m` for libm.

## Generics

```kat
#strict
fn maxOf<T>(a: T, b: T) -> T {
    if a > b {
        return a
    }
    return b
}

fn main() {
    println(maxOf(3, 9))
    println(maxOf("apple", "banana"))
}
```

## Short functions, struct defaults

```kat
#strict
struct Cfg { host: str = "localhost", port: i64 = 8080 }

fn greet(name: str, punct: str = "!") -> str => "hi " + name + punct
fn url(c: &Cfg) -> str => "{c.host}:{c.port}"

fn main() {
    println(greet("kaity"))
    val local = Cfg {}
    val web = Cfg { port: 80 }
    println(url(&local))
    println(url(&web))
}
```

A one-expression body is `fn f(...) -> T => expr` — no braces,
no `return`. A struct field with `= value` may be left out of
the literal; the default is evaluated fresh per construction,
so an owned default (`tags: Vec<str> = []`) is never shared
between two values.

## Math (mathx package)

```kat
#strict
import "../packages/mathx/mathx.kat"

fn main() {
    println(mxClampI64(150, 0, 100))
    println(mxLerp(0.0, 10.0, 0.25))
    println(mxGcd(48, 36))
    println(mxApproxEq(mxPi, 3.14159, 0.001))
    println(mxDegToRad(180.0) == mxPi)
}
```

Constants `mxPi`/`mxTau`/`mxE`; clamping, lerp/range mapping,
gcd/lcm, primality, euclid div/mod, angle conversion. Random
helpers (`mxRandomRange`, `mxRandomF64`) are there too — not
seedable, so not for anything that must reproduce.

## Option/Result/?, Mutex, RAII leak check

```kat
#strict
fn parseAge(s: str) -> Result<i64, str> {
    if len(s) == 0 {
        return Err("empty")
    }
    return Ok(len(s))
}

fn doubleAge(s: str) -> Result<i64, str> {
    val age = parseAge(s)?
    return Ok(age * 2)
}

fn find(xs: &Vec<i64>, want: i64) -> Option<i64> {
    for i in 0..xs.len() {
        if xs.get(i) == want {
            return Some(i)
        }
    }
    return None
}

fn main() {
    println(doubleAge("kaity").unwrapOr(-1))
    println(doubleAge("").isErr())
    println(doubleAge("ab").map(|v| v + 1).expect("age"))
    var xs = []
    xs.push(10)
    xs.push(20)
    println(find(xs, 20).unwrapOr(-1))
    println(find(xs, 99).isNone())
    val m = mutex<i64>(0)
    m.lock { data => data += 41 }
    println(m.lock { data => data })
    println(allocLive())
}
```

`?` returns `Err`/`None` early and still runs defers and RAII
drops. Combinators today: `unwrapOr`, `map`, `expect`, `isSome`,
`isNone`, `isOk`, `isErr`, `unwrap`. The mutex lock is scoped —
`data` is `&mut i64` inside the closure, unlock happens on every
exit, and the lock expression returns the closure's value.
`allocLive()` counts what is still reachable — here the live
`Mutex` handle; every owned local (strings, the `Vec`) has dropped.

## Raytracer (WASM flex)

`examples/raytrace.kat` — pure Kat, spheres + checkered plane,
diffuse/specular/shadows/reflections, antialiasing, PPM out.

```sh
katc run examples/raytrace.kat -- 640 480 2 > render.ppm
katc build examples/raytrace.kat --target wasm -o raytrace.wasm
node examples/run_wasm.mjs raytrace.wasm > render.ppm
```

Browser demo: `site/raytrace.html` (Kat WASM vs equivalent JS).

## Discord bot (katcord, frozen staging)

`katcord` exists (`packages/katcord/`, feature-frozen under the
Master Directive — docs/demo fixes only). Real today: REST send
message/embed over verified TLS, command router, embed builder,
429 retry, `bot.run()` REST-polling watched channels. Not yet:
gateway websocket, slash commands. Token from the environment
only, never in code:

```text
#strict
import "vendor/katcord"
fn main() {
    var bot = Bot.new(envGet("DISCORD_TOKEN") else "")
    bot.command("ping", |ctx| { ctx.reply("pong 🏓 {ctx.pingMs}ms") })
    bot.watch(envGet("DISCORD_CHANNEL") else "")
    bot.run()
}
```

Setup and honest staging: `packages/katcord/README.md`.
