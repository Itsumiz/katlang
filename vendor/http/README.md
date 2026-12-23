# http

A tiny HTTP/1.1 server + client for [Kat](../../README.md), over the
`tcp_*` builtins. Enough for local tools, webhooks, and learning how
HTTP works — not a production web framework.

## Usage

```sh
katpkg add http
```

```kat
#nonstrict
import "kat_modules/http/http.kat";
import "kat_modules/json/json.kat";  // optional, for /api/hits

fn main() {
    var hits: Mutex<Map<str, i64>> = Mutex.new([:])
    var app: HttpRouter = HttpRouter.new()
    app.before(|req| {
        hits.lock { h => h[req.path] = h.getOr(req.path, 0) + 1 }
    })
    app.get("/", |_req| HttpResponse.html("<h1>hello 🎀</h1>"))
    app.get("/api/hits", |_req| HttpResponse.json(hits.lock { h => jsonEncode(jsonFromMapI64(h)) }))
    app.post("/echo", |req| HttpResponse.text(req.body))
    app.serve(tcpListen(8080))
}
```

Handlers return an `HttpResponse`; the router owns accept, the
404/405 defaults, keep-alive, and closing each connection — no `tcpClose`
boilerplate, no manual JSON. Shared state rides in a `Mutex`
handle the closures can capture (capturing a plain `Map`/`Vec`
by reference in `#nonstrict` is a compiler slice still owed).
`HttpResponse.json` takes already-encoded JSON so this package
stays dependency-free; pair it with the json package as above.

```sh
curl -i http://127.0.0.1:8080/
```

Client:

```kat
val resp: str = httpGet("127.0.0.1", 8080, "/");
val status: i64 = httpStatusCode(resp);  // borrowed: resp stays yours
val body: str = httpBody(resp);
println("{status} {body}");
```

Free functions are prefixed `http` and marked `pub`; internals are
`_http*` and private. The router/response types are
`HttpRouter`/`HttpResponse` (flat import namespace;
`HttpRouter`'s fields are internal — build one with
`HttpRouter.new()` and don't touch fields). The
package has no `#strict`/`#nonstrict` directive, so it inherits your
root file's mode and works in both. String parameters are
borrowed (`&str`): a literal, a variable, a field (`req.body`), or
a fresh temporary all pass without moving.

## API

Server (router):

| function | notes |
|---|---|
| `HttpRouter.new()` | empty router |
| `app.get/post/put/patch/delete(path, handler)` | `handler: fn(HttpRequest) -> HttpResponse`; path is exact, `/users/:id` (:name captures one segment), a trailing `/*` prefix, or `*`; exact beats `:param` beats `/*` regardless of order |
| `app.route(method, path, handler)` | any method |
| `app.before(hook)` | `fn(&HttpRequest) -> void`, runs before routing (logging/counting); cannot reply |
| `app.timeout(ms)` | read deadline per request (default 30000); idle client dropped silently, partial request gets `408`, slow-drip does not extend it; `0` disables |
| `app.serve(listener)` | serve until accept fails; loop owns close; keep-alive per connection |
| `app.serveN(listener, n)` | serve exactly n requests (keep-alive counts requests, last reply closes); `false` on accept failure |
| `app.serveOnce(listener)` | accept one connection, serve it until close |
| `app.handle(req)` | pure dispatch → `HttpResponse` (unit-test routing without sockets) |
| `HttpResponse.text/html/json(body)` | 200 + content type; chain `.status(code)`, `.header(name, value)` |
| `HttpResponse.redirect(location)` | `302` + `Location` header, empty body; chain `.status(301)` permanent, `.status(303)` after a POST, `.status(307/308)` keep the method; CR/LF stripped, empty location → `/` |
| `httpParam(&req, name)` | `:name` route capture, percent-decoded (`+` literal); `""` if absent; trailing `/*` remainder is `httpParam(&req, "*")` |
| `httpQuery(&req, name)` | query parameter, percent-decoded, `""` if absent |
| `httpForm(&req, name)` | field of a urlencoded form POST body, percent-decoded, `""` if absent |
| `httpQueryMap(&req)` / `httpFormMap(&req)` | every query parameter / form field as `Map<str, str>`, percent-decoded, first occurrence wins, bare key = `""` |
| `httpCookie(&req, name)` / `httpCookieMap(&req)` | one cookie / every cookie from the `Cookie` header as `Map<str, str>`, percent-decoded (`+` literal), quoted values unquoted, first occurrence wins, `""` if absent |
| `HttpResponse.text(body).cookie(name, value)` | chain a `Set-Cookie` header (value percent-encoded, `Path=/`; name separators/CR/LF stripped) — for `Max-Age`/`HttpOnly`/`SameSite` use `.header("Set-Cookie", ...)` |
| `httpUrlEncode(s)` / `httpUrlDecode(s)` | percent-coding for query/form values (space encodes as `%20`; decode also accepts `+`) |
| `httpFormEncode(&fields)` | whole form body from a `Map<str, str>`, ready for `httpPost` |
| `httpPathOnly(path)` | path without query string |

Matching ignores the query string. Unmatched path → `404 not
found`; known path, wrong method → `405` with an `Allow` header;
`HEAD` falls back to the `GET` handler with the body stripped.
Extra response headers have CR/LF stripped (no response
splitting). In `#strict`, reading a request field is free
(`HttpResponse.text(req.body)` borrows it); `.clone()` is only
for keeping an owned copy of a field past the request.

Server (low level, when you want the socket yourself):

| function | notes |
|---|---|
| `httpAccept(listener)` | accept + read + parse → `HttpRequest` (`conn` = client socket, `-1` on accept failure) |
| `httpRespond(conn, status, content_type, body)` | send response; you close the socket |
| `httpServeOnce(listener, status, content_type, body)` | accept, fixed reply, close; `false` on accept failure |
| `httpReadRequest(conn)` | raw request string (headers + whole body, Content-Length or chunked framing); blocks |
| `httpReadRequestTimeout(conn, ms)` | same with a deadline; `""` on timeout |
| `httpParseRequest(raw)` | parse a raw request into `HttpRequest` |
| `httpKeepAlive(&req)` | should this connection stay open? (1.1 default yes, 1.0 no, `Connection:` overrides) |
| `httpReadMessage(conn, read_to_close)` | read one framed message (request or response) off a socket you own; `read_to_close` for replies with no length/chunking |
| `httpHeader(&req, name)` | case-insensitive lookup, `""` if absent |
| `httpResponse(status, content_type, body)` | build a raw response string |
| `httpStatusText(code)` | `200` → `"OK"`, unknown → `"Status"` |

`HttpRequest` fields: `conn`, `method`, `path` (query string
included), `version`, `headers` (raw block — use `httpHeader`),
`body`, `params`
(route captures — use `httpParam`).

Fixed-response loop: `while httpServeOnce(listener, 200, "text/plain", "hi") { }`
(body/content_type are borrowed, so reused variables pass as-is).

Client:

| function | notes |
|---|---|
| `httpGet(host, port, path)` | raw response, `""` on connect/send failure or 30s timeout |
| `httpGetTimeout(host, port, path, ms)` / `httpRequestTimeout(..., ms)` | own deadline; partial response discarded on timeout; `0` blocks forever |
| `httpPost(host, port, path, content_type, body)` | same |
| `httpRequest(host, port, method, path, content_type, body)` | any method |
| `httpStatusCode(response)` | `200`, or `-1` if not HTTP |
| `httpBody(response)` | everything after the blank line, decoded when chunked |
| `httpResponseHeader(response, name)` | case-insensitive lookup |

## Limits (honest list)

- **Native only**: TCP is stubbed on WASM (`tcpListen` /
  `tcpConnect` return `-1` there), so this package does nothing
  useful in a WASM build.
- HTTP only — **no TLS**. Don't send secrets with the client, and
  don't expose the server to the internet as-is.
- Chunked transfer-encoding is **decoded** both ways: a chunked
  request body arrives in `req.body` already decoded (trailers
  skipped, extensions ignored, chunked wins over a stray
  `Content-Length`), and `httpBody` decodes a chunked reply.
  Malformed chunk framing closes the connection instead of
  desyncing it. Sending is never chunked — replies and client
  requests always use `Content-Length`. The client still asks
  for `Accept-Encoding: identity` and `Connection: close`.
- Keep-alive is router-side only: HTTP/1.1 keeps the connection
  (1000 requests max), HTTP/1.0 closes, `Connection:` overrides,
  pipelined requests are handled. The client and the low-level
  `httpAccept` path still close per request.
- Timeouts: the router drops a client that sends nothing, holds
  an idle keep-alive connection, or slow-drips past the deadline
  (30s default, `app.timeout(ms)`; partial request → `408`). The
  client gives up after 30s (`httpGetTimeout` to tune). The wait
  rides `fdPoll`, a stub on Windows/WASM, so there reads still
  block. Still single-threaded, one connection at a time — a busy
  handler blocks everyone (spawn-per-connection is a later slice).
- Messages are capped at **1 MiB**; beyond that you get what
  arrived so far.
- Duplicate headers: first one wins. Header continuation lines
  (obs-fold) are not unfolded.
- The public surface is explicit (`pub`); `_http*` internals are
  private and calling one from your program is an `E_VIS` error.

## Files

- `http.kat` — the package
- `example.kat` — server + client in one program (fork, ephemeral
  port, exits): `kat run packages/http/example.kat`
- `example_server.kat` — standalone routed server (hit counter + JSON) to curl:
  `kat run packages/http/example_server.kat -- 8080`
- `test_http.kat` — parsing units + real loopback round trips:
  `kat run packages/http/test_http.kat`
