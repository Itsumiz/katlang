#!/usr/bin/env python3
"""kat_lsp — minimal Language Server for Kat, over stdio.

Speaks LSP (Content-Length framed JSON-RPC 2.0) with no dependencies.
Diagnostics come from the real compiler: the open buffer is written to
a temp .kat file beside the original (so relative imports resolve the
same way) and `python3 katc.py check --json <tmpfile>` is run on it.
Hover and completion are served from the small tables below plus
declarations scanned from the open document — no type inference, so
hover never claims a type katc did not prove.

Usage:  python3 kat_lsp.py [--stdio] [--katc /path/to/katc.py]
Editor config (generic): command = python3, args = [kat_lsp.py],
filetypes = kat. KAT_LSP_KATC overrides the katc.py location;
KAT_LSP_DEBUG=1 logs protocol traffic to stderr (0/false/no/off
keep it off; any other value is a startup error, never a guess).
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request

VERSION = "0.1.0"
DEBUG = False  # set from KAT_LSP_DEBUG in main(), strictly parsed
USAGE = "usage: kat_lsp.py [--stdio] [--katc /path/to/katc.py]"

# ---------------------------------------------------------------- tables
# Keyword -> one-line doc. KEYWORDS in katc.py plus the statement-
# position words (spawn/move/parallel) the lexer treats specially.
KEYWORDS = {
    "fn": "Declare a function: `fn name(a: i64) -> i64 { ... }`.",
    "val": "Immutable binding. Every declaration has an initializer.",
    "var": "Mutable binding. Prefer `val` unless it must change.",
    "if": "Branch; the condition must be `bool` (no truthy values).",
    "else": "Else branch of an `if`.",
    "while": "Loop while the `bool` condition holds.",
    "for": "Iterate a range or collection: `for i in 1..=10 { ... }`.",
    "in": "Range/collection separator in `for x in ...`.",
    "return": "Return from the current function.",
    "break": "Leave the innermost loop.",
    "continue": "Skip to the next loop iteration.",
    "match": "Match on an enum/Option/Result; arms must cover every case.",
    "let": "Pattern condition: `if let Some(x) = o { } else { }`, `while let Some(v) = next() { }`.",
    "struct": "Declare a struct type with named fields.",
    "enum": "Declare an enum; variants may carry payloads.",
    "impl": "Implement methods for a struct/enum type.",
    "type": "Type alias: `type Scores = Map<str, i64>` -- another name for exactly that type.",
    "const": "Top-level const: `const LIMIT: i64 = 10` -- a compile-time i64/f64/bool/str value, folded at every use.",
    "import": "Import another .kat file (relative to this file).",
    "extern": "Bind a C function: `extern fn puts(s: &str) -> i64`.",
    "defer": "Run a statement when the enclosing scope exits.",
    "spawn": "Run a call/closure on a new OS thread (detached).",
    "chan": "Make a channel: `val ch = chan<i64>()`, then `ch.send(v)` / `ch.recv()`.",
    "select": "Wait on several channel operations at once.",
    "move": "Move a value explicitly (statement position).",
    "parallel": "`parallel for` — run loop iterations on multiple threads.",
    "mut": "Mutable borrow/parameter: `&mut T` (explicit; `&T` auto-borrows).",
    "true": "Boolean literal `true`.",
    "false": "Boolean literal `false`.",
}

DIRECTIVES = {
    "#strict": "First line, always: ownership + borrow checking, no GC in the binary.",
    "#nonstrict": "First line, always: garbage-collected, no borrow checking.",
}

TYPES = {
    "i64": "64-bit signed integer. Copy type.",
    "f64": "64-bit float. `i64 -> f64` is the only implicit conversion.",
    "bool": "Boolean. Conditions must be `bool`.",
    "str": "String. Interpolation: `\"hi {name}\"`.",
    "void": "No value (function return type).",
    "Vec": "Growable list: `Vec<i64>`, `Vec.new()`, `xs.push(v)`, `xs.get(i)`.",
    "Map": "Hash map: `Map<str, i64>`, `Map.new()`, `m.set(k, v)`, `m.get(k)`.",
    "Option": "`Option<T>` is `Some(v)` or `None`. Use `?`, `match`, or `unwrapOr`.",
    "Result": "`Result<T, E>` is `Ok(v)` or `Err(e)`. `?` propagates the error.",
    "Chan": "Channel type: `Chan<T>` (see `chan`).",
    "Mutex": "Mutex type; construct with `mutex<T>(initial)`, use `m.lock { data => ... }`.",
    "RwLock": "RwLock type; construct with `rwlock<T>(initial)`, use `m.read { data => ... }` (&T) / `m.write { data => ... }` (&mut T).",
    "Some": "Wrap a value as `Option<T>`: `Some(v)`.",
    "None": "The empty `Option<T>`.",
    "Ok": "Wrap a success value as `Result<T, E>`: `Ok(v)`.",
    "Err": "Wrap an error value as `Result<T, E>`: `Err(e)`.",
}

# camelCase builtins (katc.py BUILTINS + NATIVE_BUILTINS). Signatures
# where they are short and stable; the rest get a plain "builtin" note
# rather than a guessed signature.
BUILTINS = {
    "println": "println(v) — print a value plus newline",
    "print": "print(v) — print a value, no newline",
    "eprintln": "eprintln(s: str) — print to stderr plus newline",
    "eprint": "eprint(s: str) — print to stderr, no newline",
    "len": "len(x) -> i64 — length of a str/Vec/Map",
    "strOf": "strOf(v) -> str — convert a value to str",
    "toI64": "toI64(v) -> i64",
    "toF64": "toF64(v) -> f64",
    "sqrt": "sqrt(x: f64) -> f64",
    "abs": "abs(x) — absolute value",
    "floor": "floor(x: f64) -> f64",
    "ceil": "ceil(x: f64) -> f64",
    "round": "round(x: f64) -> f64",
    "trunc": "trunc(x: f64) -> f64",
    "min": "min(a, b) — the smaller value",
    "max": "max(a, b) — the larger value",
    "swap": "swap(&mut a, &mut b)",
    "assert": "assert(cond: bool) — panic with file:line if false",
    "panic": "panic(msg: str) — abort with a clean Kat message",
    "readFile": "readFile(path: str) -> str",
    "writeFile": "writeFile(path: str, data: str) -> bool",
    "appendFile": "appendFile(path: str, data: str) -> bool",
    "fileExists": "fileExists(path: str) -> bool",
    "deleteFile": "deleteFile(path: str) -> bool",
    "readLine": "readLine() -> str — one line from stdin",
    "input": "input(prompt: str) -> str",
    "envGet": "envGet(name: str) -> str",
    "envHas": "envHas(name: str) -> bool",
    "envSet": "envSet(name: str, value: str) -> bool",
    "args": "args() — command-line arguments",
    "argCount": "argCount() -> i64",
    "arg": "arg(i: i64) -> str",
    "cwd": "cwd() -> str",
    "pid": "pid() -> i64",
    "osName": "osName() -> str",
    "exit": "exit(code: i64)",
    "exec": "exec(cmd: str) -> i64 — run a shell command, return exit code",
    "nowMs": "nowMs() -> i64 — wall clock, milliseconds",
    "monotonicMs": "monotonicMs() -> i64 — monotonic clock, milliseconds",
    "sleepMs": "sleepMs(ms: i64)",
    "sleep": "sleep(seconds: i64)",
    "randomI64": "randomI64(lo: i64, hi: i64) -> i64",
    "contains": "contains(s: str, sub: str) -> bool",
    "startsWith": "startsWith(s: str, prefix: str) -> bool",
    "endsWith": "endsWith(s: str, suffix: str) -> bool",
    "substring": "substring(s: str, start: i64, end: i64) -> str",
    "toUpper": "toUpper(s: str) -> str",
    "toLower": "toLower(s: str) -> str",
    "trim": "trim(s: str) -> str",
    "indexOf": "indexOf(s: str, sub: str) -> i64 — -1 if absent",
    "replace": "replace(s: str, from: str, to: str) -> str",
    "repeat": "repeat(s: str, n: i64) -> str",
    "split": "split(s: str, sep: str) — split into parts",
    "lines": "lines(s: str) -> Vec<str> — split at \\n / \\r\\n, no trailing empty",
    "isEmpty": "isEmpty(s: str) -> bool",
    "join": "join(parts, sep: str) -> str",
    "parseI64": "parseI64(s: str) -> i64",
    "parseF64": "parseF64(s: str) -> f64",
    "padStart": "padStart(s: str, width: i64, pad: str) -> str",
    "padEnd": "padEnd(s: str, width: i64, pad: str) -> str",
    "pi": "pi() -> f64",
    "tau": "tau() -> f64",
    "eConst": "eConst() -> f64",
    "dateStr": "dateStr(ms: i64) -> str",
    "timeStr": "timeStr(ms: i64) -> str",
    "chr": "chr(code: i64) -> str",
    "byteAt": "byteAt(s: str, i: i64) -> i64",
    "charCount": "charCount(s: str) -> i64 — Unicode codepoints",
    "codepointAt": "codepointAt(s: str, i: i64) -> i64",
    "tcpConnect": "tcpConnect(host: str, port: i64) -> i64 — fd, -1 on error",
    "tcpListen": "tcpListen(port: i64) -> i64 — fd, -1 on error",
    "tcpAccept": "tcpAccept(fd: i64) -> i64 — client fd",
    "tcpPort": "tcpPort(fd: i64) -> i64",
    "tcpSend": "tcpSend(fd: i64, data: str) -> bool",
    "tcpRecv": "tcpRecv(fd: i64, maxBytes: i64) -> str",
    "tcpClose": "tcpClose(fd: i64)",
    "udpBind": "udpBind(port: i64) -> i64 — fd, -1 on error",
    "udpConnect": "udpConnect(host: str, port: i64) -> i64 — connected fd",
    "udpSendTo": "udpSendTo(fd: i64, host: str, port: i64, data: str) -> bool",
    "udpRecvFrom": "udpRecvFrom(fd: i64, maxBytes: i64) -> str",
    "udpFromHost": "udpFromHost() -> str — last datagram sender",
    "udpFromPort": "udpFromPort() -> i64 — last datagram sender port",
    "bufUdpSendTo": "bufUdpSendTo(fd: i64, buf: i64, n: i64, host: str, port: i64) -> bool",
    "bufUdpRecv": "bufUdpRecv(fd: i64, buf: i64) -> i64 — bytes, -1 on error",
    "fdClose": "fdClose(fd: i64)",
    "httpsRequest": "httpsRequest(...) -> str",
    "atomicI64": "atomicI64(initial: i64) — AtomicI64: get/set/add/sub/swap",
    "atomicBool": "atomicBool(initial: bool) — AtomicBool: get/set/swap (test-and-set)",
    "mutex": "mutex<T>(initial: T) — construct a Mutex<T>",
    "rwlock": "rwlock<T>(initial: T) — construct a RwLock<T>",
    "allocLive": "allocLive() -> i64 — live allocation count (leak checks)",
    "gcCollect": "gcCollect() — run the collector (#nonstrict)",
    "gcLive": "gcLive() -> i64 (#nonstrict)",
    "gcCollections": "gcCollections() -> i64 (#nonstrict)",
    "gcPauseMaxMs": "gcPauseMaxMs() -> f64 (#nonstrict)",
    "gcPauseAvgMs": "gcPauseAvgMs() -> f64 (#nonstrict)",
    "vecNew": "vecNew() — prefer Vec.new()",
    "mapNew": "mapNew() — prefer Map.new()",
}
# Remaining katc builtins (buffers/fd/process/terminal/gui): real
# names, no signature claimed here.
for _name in (
    "bufNew bufFree bufCap bufGet bufSet bufRecv bufSend bufSendPart "
    "bufLoadFile bufSaveFile bufZlibCompress bufZlibDecompress "
    "fdPoll fdPoll2 fdNb fdNodelay fdShutdown fork spawn waitPid "
    "killPid reap sigIgnore rssKb termRaw termKey termCols termRows "
    "guiOpen guiClose guiClear guiRect guiText guiFlush guiEvent "
    "guiMouseX guiMouseY guiWidth guiHeight"
).split():
    BUILTINS.setdefault(_name, _name + "(...) — builtin")

# Methods, grouped by receiver. Option/Result list is exactly what
# katc implements today (incl. unwrapOrElse/mapErr/andThen/okOr/
# okOrElse/withContext).
METHODS = {
    "Option": {
        "isSome": "isSome() -> bool",
        "isNone": "isNone() -> bool",
        "isSomeAnd": "isSomeAnd(|v| bool) -> bool — borrows",
        "unwrap": "unwrap() -> T — panics on None",
        "unwrapOr": "unwrapOr(default: T) -> T",
        "map": "map(|v| ...) -> Option<U>",
        "expect": "expect(msg: str) -> T — panics with msg on None",
        "unwrapOrElse": "unwrapOrElse(|| ...) -> T — lazy default",
        "andThen": "andThen(|v| Option<U>) -> Option<U>",
        "okOr": "okOr(err: E) -> Result<T, E>",
        "okOrElse": "okOrElse(|| err) -> Result<T, E> — lazy error",
        "filter": "filter(|v| bool) -> Option<T> — None if false",
        "flatten": "flatten() -> Option<T> — Option<Option<T>> only",
        "inspect": "inspect(|v| ...) -> Option<T> — tap, borrows",
    },
    "Result": {
        "isOk": "isOk() -> bool",
        "isErr": "isErr() -> bool",
        "isOkAnd": "isOkAnd(|v| bool) -> bool — borrows",
        "isErrAnd": "isErrAnd(|e| bool) -> bool — borrows",
        "unwrap": "unwrap() -> T — panics on Err",
        "unwrapOr": "unwrapOr(default: T) -> T",
        "map": "map(|v| ...) -> Result<U, E>",
        "expect": "expect(msg: str) -> T — panics with msg on Err",
        "unwrapOrElse": "unwrapOrElse(|e| ...) -> T — lazy, gets error",
        "mapErr": "mapErr(|e| ...) -> Result<T, F>",
        "andThen": "andThen(|v| Result<U, E>) -> Result<U, E>",
        "withContext": "withContext(msg: str) -> Result<T, str>",
        "ok": "ok() -> Option<T> — drops the error",
        "err": "err() -> Option<E> — drops the value",
        "flatten": "flatten() -> Result<T, E> — Result<Result<T,E>,E> only",
        "inspect": "inspect(|v| ...) -> Result<T, E> — tap on Ok",
        "inspectErr": "inspectErr(|e| ...) -> Result<T, E> — tap on Err",
    },
    "Vec": {
        "push": "push(v) — append (moves v in)",
        "pop": "pop() — remove and return the last element",
        "get": "get(i: i64) — element at i",
        "set": "set(i: i64, v)",
        "len": "len() -> i64",
        "isEmpty": "isEmpty() -> bool",
        "clear": "clear()",
        "sort": "sort()",
        "reverse": "reverse()",
        "contains": "contains(v) -> bool",
        "indexOf": "indexOf(v) -> i64 — first match, -1 if absent; i64/f64/bool/str",
        "lastIndexOf": "lastIndexOf(v) -> i64 — last match, -1 if absent; i64/f64/bool/str",
        "countOf": "countOf(v) -> i64 — how many elements equal v; i64/f64/bool/str",
        "startsWith": "startsWith(other: Vec<T>) -> bool — prefix test, other borrowed; empty true; i64/f64/bool/str",
        "endsWith": "endsWith(other: Vec<T>) -> bool — suffix test, other borrowed; empty true; i64/f64/bool/str",
        "clone": "clone() -> Vec<T> — fresh owned copy, str deep-copied; copy/str elements only",
        "insert": "insert(i: i64, v)",
        "remove": "remove(i: i64)",
        "first": "first()",
        "last": "last()",
        "map": "map(|v| ...) — new Vec of mapped elements",
        "filter": "filter(|v| bool) — copy elements only",
        "takeWhile": "takeWhile(|v| bool) -> Vec<T> — leading run predicate accepts, stops at first false; copy/str elements",
        "dropWhile": "dropWhile(|v| bool) -> Vec<T> — from first element predicate rejects on, stops testing there; copy/str elements",
        "any": "any(|v| bool) -> bool — short-circuit",
        "all": "all(|v| bool) -> bool — short-circuit",
        "count": "count(|v| bool) -> i64",
        "forEach": "forEach(|v| { ... }) — run block per element, owned lent &T; val receiver ok",
        "find": "find(|v| bool) -> Option<T> — copy/str elements, first match",
        "rfind": "rfind(|v| bool) -> Option<T> — copy/str elements, last match, scans from the end",
        "position": "position(|v| bool) -> Option<i64> — first match index",
        "rposition": "rposition(|v| bool) -> Option<i64> — last match index, scans from the end",
        "partitionPoint": "partitionPoint(|v| bool) -> i64 — first index predicate turns false, binary search; predicate true...true false...false (sorted Vec)",
        "min": "min() -> Option<T> — i64/f64/str, None when empty",
        "max": "max() -> Option<T> — i64/f64/str, None when empty",
        "sum": "sum() -> T — i64/f64, 0 when empty",
        "product": "product() -> T — i64/f64, 1 when empty",
        "join": "join(sep: str) -> str — Vec<str> only, one allocation",
        "fold": "fold(init, |acc, x| ...) -> acc type — init moves in, owned elements lent &T",
        "take": "take(n: i64) -> Vec<T> — first n, clamped; copy/str elements",
        "drop": "drop(n: i64) -> Vec<T> — all but first n, clamped; copy/str elements",
        "slice": "slice(lo: i64, hi: i64) -> Vec<T> — elements lo..hi, bounds clamped, hi<=lo empty; copy/str elements",
        "dedup": "dedup() — remove consecutive duplicates in place (sort() first for all); i64/f64/bool/str",
        "retain": "retain(|v| bool) — in-place filter, any element type; removed dropped in #strict, needs var",
        "isSorted": "isSorted() -> bool — non-decreasing per sort() order; i64/f64/bool/str",
        "binarySearch": "binarySearch(x) -> Option<i64> — leftmost index in a sorted Vec, None when absent; i64/f64/bool/str",
        "swap": "swap(i: i64, j: i64) — exchange two elements in place, any element type; out-of-bounds panics, needs var",
        "extend": "extend(other: Vec<T>) — append all elements, other moves in (any element type); needs var",
        "resize": "resize(n: i64, v) — grow/shrink to n in place, new slots filled with copies of v (str deep-copied); n<0 clamps to 0; copy/str elements; needs var",
        "capacity": "capacity() -> i64 — allocated slots (>= len)",
        "reserve": "reserve(n: i64) — ensure room for n more elements without reallocating; n<=0 no-op, any element type; needs var",
        "shrinkToFit": "shrinkToFit() — release spare capacity (cap becomes len, empty frees buffer); any element type; needs var",
        "fill": "fill(v) — replace every element in place with copies of v (str deep-copied, old dropped in #strict); length unchanged; copy/str elements; needs var",
        "truncate": "truncate(n: i64) — keep first n elements in place, tail dropped; n clamped 0..len, any element type; needs var",
        "rotateLeft": "rotateLeft(n: i64) — rotate in place, n wraps modulo len (negative rotates right), any element type; needs var",
        "rotateRight": "rotateRight(n: i64) — rotate in place, n wraps modulo len (negative rotates left), any element type; needs var",
        "sortBy": "sortBy(|v| key) — stable sort by i64/f64/bool/str key computed once per element, any element type; descending: -key; needs var",
        "minBy": "minBy(|v| key) -> Option<T> — smallest by i64/f64/bool/str key, first wins ties, None empty; copy/str elements",
        "maxBy": "maxBy(|v| key) -> Option<T> — largest by i64/f64/bool/str key, first wins ties, None empty; copy/str elements",
        "sumBy": "sumBy(|v| key) -> i64/f64 — sum numeric key in one pass, 0 empty, any element type (owned lent &T)",
        "productBy": "productBy(|v| key) -> i64/f64 — multiply numeric key in one pass, 1 empty, any element type (owned lent &T)",
        "avg": "avg() -> Option<f64> — mean of i64/f64 elements, None empty, incremental (no sum overflow)",
        "avgBy": "avgBy(|v| key) -> Option<f64> — mean of i64/f64 key, None empty, any element type (owned lent &T)",
        "variance": "variance() -> Option<f64> — population variance of i64/f64 elements, None empty, 0.0 singleton, Welford one-pass",
        "stddev": "stddev() -> Option<f64> — population standard deviation of i64/f64 elements, None empty, 0.0 singleton",
        "varianceBy": "varianceBy(|v| key) -> Option<f64> — population variance of i64/f64 key, None empty, any element type (owned lent &T)",
        "stddevBy": "stddevBy(|v| key) -> Option<f64> — population standard deviation of i64/f64 key, None empty, any element type (owned lent &T)",
        "sampleVariance": "sampleVariance() -> Option<f64> — sample variance (divide by n-1) of i64/f64 elements, None if fewer than two, Welford one-pass",
        "sampleStddev": "sampleStddev() -> Option<f64> — sample standard deviation of i64/f64 elements, None if fewer than two",
        "sampleVarianceBy": "sampleVarianceBy(|v| key) -> Option<f64> — sample variance (divide by n-1) of i64/f64 key, None if fewer than two, any element type (owned lent &T)",
        "sampleStddevBy": "sampleStddevBy(|v| key) -> Option<f64> — sample standard deviation of i64/f64 key, None if fewer than two, any element type (owned lent &T)",
        "skewness": "skewness() -> Option<f64> — population skewness m3/m2^1.5 of i64/f64 elements, None empty, 0.0 singleton/constant/symmetric, one-pass Pebay moments",
        "skewnessBy": "skewnessBy(|v| key) -> Option<f64> — population skewness of i64/f64 key, None empty, 0.0 singleton/constant, any element type (owned lent &T)",
        "kurtosis": "kurtosis() -> Option<f64> — excess kurtosis m4/m2^2-3 of i64/f64 elements, None empty, 0.0 singleton/constant, negative flat/light tails, positive heavy tails, one-pass Pebay moments",
        "kurtosisBy": "kurtosisBy(|v| key) -> Option<f64> — excess kurtosis of i64/f64 key, None empty, 0.0 singleton/constant, any element type (owned lent &T)",
        "geometricMean": "geometricMean() -> Option<f64> — geometric mean exp(mean(log x)) of i64/f64 elements, None empty, zero gives 0.0, negative/NaN gives NaN, no product overflow",
        "geometricMeanBy": "geometricMeanBy(|v| key) -> Option<f64> — geometric mean of i64/f64 key, None empty, any element type (owned lent &T)",
        "harmonicMean": "harmonicMean() -> Option<f64> — harmonic mean n/sum(1/x) of i64/f64 elements, None empty, zero gives 0.0, NaN poisons",
        "harmonicMeanBy": "harmonicMeanBy(|v| key) -> Option<f64> — harmonic mean of i64/f64 key, None empty, any element type (owned lent &T)",
        "rms": "rms() -> Option<f64> — root mean square sqrt(mean(x^2)) of i64/f64 elements, None empty, singleton |x|, scaled by max |x| so no square overflow/underflow, NaN poisons, inf gives inf",
        "rmsBy": "rmsBy(|v| key) -> Option<f64> — root mean square of i64/f64 key, None empty, any element type (owned lent &T)",
        "median": "median() -> Option<f64> — median of i64/f64 elements, None empty, receiver order untouched, even count averages middles overflow-safe",
        "medianBy": "medianBy(|v| key) -> Option<f64> — median of i64/f64 key, None empty, any element type (owned lent &T)",
        "quantile": "quantile(q: f64) -> Option<f64> — linear-interpolated quantile of i64/f64 elements, None empty or q outside 0..=1, receiver order untouched",
        "quantileBy": "quantileBy(q: f64, |v| key) -> Option<f64> — quantile of i64/f64 key, None empty or q outside 0..=1, any element type (owned lent &T)",
        "iqr": "iqr() -> Option<f64> — interquartile range q3-q1 of i64/f64 elements, None empty, 0.0 singleton, receiver order untouched",
        "iqrBy": "iqrBy(|v| key) -> Option<f64> — interquartile range of i64/f64 key, None empty, any element type (owned lent &T)",
        "mode": "mode() -> Option<f64> — most frequent i64/f64 element, ties keep the smallest, None empty, receiver order untouched",
        "modeBy": "modeBy(|v| key) -> Option<f64> — most frequent i64/f64 key, ties keep the smallest, None empty, any element type (owned lent &T)",
        "mad": "mad() -> Option<f64> — median absolute deviation from the median of i64/f64 elements, None empty, 0.0 singleton, receiver order untouched",
        "madBy": "madBy(|v| key) -> Option<f64> — median absolute deviation of i64/f64 key, None empty, any element type (owned lent &T)",
        "range": "range() -> Option<f64> — max - min of i64/f64 elements, None empty, 0.0 singleton, receiver order untouched",
        "trimmedMean": "trimmedMean(p: f64) -> Option<f64> — mean after dropping floor(p*len) from each tail, None empty or p outside 0..<0.5, receiver order untouched",
        "trimmedMeanBy": "trimmedMeanBy(p: f64, |v| key) -> Option<f64> — trimmed mean of i64/f64 key, None empty or p outside 0..<0.5, any element type (owned lent &T)",
        "winsorizedMean": "winsorizedMean(p: f64) -> Option<f64> — mean after clamping floor(p*len) values at each tail to the nearest kept value, None empty or p outside 0..<0.5, receiver order untouched",
        "winsorizedMeanBy": "winsorizedMeanBy(p: f64, |v| key) -> Option<f64> — winsorized mean of i64/f64 key, None empty or p outside 0..<0.5, any element type (owned lent &T)",
        "coefficientOfVariation": "coefficientOfVariation() -> Option<f64> — population stddev / |mean| of i64/f64 elements (ratio, not percent), None empty, 0.0 constant, inf zero-mean with spread",
        "coefficientOfVariationBy": "coefficientOfVariationBy(|v| key) -> Option<f64> — coefficient of variation of i64/f64 key, None empty, any element type (owned lent &T)",
        "standardError": "standardError() -> Option<f64> — sample stddev / sqrt(len) of i64/f64 elements, None below two elements, 0.0 constant",
        "standardErrorBy": "standardErrorBy(|v| key) -> Option<f64> — standard error of i64/f64 key, None below two elements, any element type (owned lent &T)",
        "midhinge": "midhinge() -> Option<f64> — (Q1+Q3)/2 of i64/f64 elements, None empty, receiver order untouched",
        "midhingeBy": "midhingeBy(|v| key) -> Option<f64> — (Q1+Q3)/2 of i64/f64 key, None empty, any element type (owned lent &T)",
        "trimean": "trimean() -> Option<f64> — (Q1+2*median+Q3)/4 of i64/f64 elements, None empty, receiver order untouched",
        "trimeanBy": "trimeanBy(|v| key) -> Option<f64> — (Q1+2*median+Q3)/4 of i64/f64 key, None empty, any element type (owned lent &T)",
        "bowleySkewness": "bowleySkewness() -> Option<f64> — ((Q3-median)-(median-Q1))/(Q3-Q1) of i64/f64 elements in [-1,1], None empty or Q3==Q1, receiver order untouched",
        "bowleySkewnessBy": "bowleySkewnessBy(|v| key) -> Option<f64> — Bowley skewness of i64/f64 key in [-1,1], None empty or Q3==Q1, any element type (owned lent &T)",
        "kellySkewness": "kellySkewness() -> Option<f64> — ((P90-median)-(median-P10))/(P90-P10) of i64/f64 elements in [-1,1], None empty or P90==P10, receiver order untouched",
        "kellySkewnessBy": "kellySkewnessBy(|v| key) -> Option<f64> — Kelly skewness of i64/f64 key in [-1,1], None empty or P90==P10, any element type (owned lent &T)",
        "midrange": "midrange() -> Option<f64> — min/2 + max/2 of i64/f64 elements, None empty, receiver order untouched",
        "midrangeBy": "midrangeBy(|v| key) -> Option<f64> — midrange of i64/f64 key, None empty, any element type (owned lent &T)",
        "meanAbsoluteDeviation": "meanAbsoluteDeviation() -> Option<f64> — mean |x - mean| of i64/f64 elements, None empty, receiver order untouched",
        "meanAbsoluteDeviationBy": "meanAbsoluteDeviationBy(|v| key) -> Option<f64> — mean absolute deviation of i64/f64 key, None empty, any element type (owned lent &T)",
        "giniCoefficient": "giniCoefficient() -> Option<f64> — Gini inequality in [0,(n-1)/n] of i64/f64 elements, None empty, negative NaN, receiver order untouched",
        "giniCoefficientBy": "giniCoefficientBy(|v| key) -> Option<f64> — Gini inequality of i64/f64 key, None empty, any element type (owned lent &T)",
        "herfindahlIndex": "herfindahlIndex() -> Option<f64> — Herfindahl concentration sum of squared shares in [1/n,1] of i64/f64 elements, None empty, negative NaN, receiver order untouched",
        "herfindahlIndexBy": "herfindahlIndexBy(|v| key) -> Option<f64> — Herfindahl concentration of i64/f64 key, None empty, any element type (owned lent &T)",
        "shannonEntropy": "shannonEntropy() -> Option<f64> — Shannon entropy -sum(p ln p) in nats of i64/f64 shares, None empty, negative NaN, receiver order untouched",
        "shannonEntropyBy": "shannonEntropyBy(|v| key) -> Option<f64> — Shannon entropy in nats of i64/f64 key shares, None empty, any element type (owned lent &T)",
        "theilIndex": "theilIndex() -> Option<f64> — Theil T inequality (1/n)sum(r ln r), r=x/mean, in [0,ln n] of i64/f64 elements, None empty, negative NaN, receiver order untouched",
        "theilIndexBy": "theilIndexBy(|v| key) -> Option<f64> — Theil T inequality of i64/f64 key, None empty, any element type (owned lent &T)",
        "hooverIndex": "hooverIndex() -> Option<f64> — Hoover (Robin Hood) inequality 0.5*sum|x-mean|/sum in [0,(n-1)/n] of i64/f64 elements, None empty, negative NaN, receiver order untouched",
        "hooverIndexBy": "hooverIndexBy(|v| key) -> Option<f64> — Hoover inequality of i64/f64 key, None empty, any element type (owned lent &T)",
        "palmaRatio": "palmaRatio() -> Option<f64> — Palma ratio share(top 10%)/share(bottom 40%) of i64/f64 elements, None empty, negative NaN, receiver order untouched",
        "palmaRatioBy": "palmaRatioBy(|v| key) -> Option<f64> — Palma ratio of i64/f64 key, None empty, any element type (owned lent &T)",
        "atkinsonIndex": "atkinsonIndex() -> Option<f64> — Atkinson inequality (epsilon=0.5) 1-((1/n)sum sqrt(x/mean))^2 in [0,1] of i64/f64 elements, None empty, negative NaN, receiver order untouched",
        "atkinsonIndexBy": "atkinsonIndexBy(|v| key) -> Option<f64> — Atkinson inequality of i64/f64 key, None empty, any element type (owned lent &T)",
        "quintileRatio": "quintileRatio() -> Option<f64> — S80/S20 quintile share ratio share(top 20%)/share(bottom 20%) of i64/f64 elements, None empty, negative NaN, receiver order untouched",
        "decileRatio": "decileRatio() -> Option<f64> — S90/S10 decile share ratio share(top 10%)/share(bottom 10%) of i64/f64 elements, None empty, negative NaN, receiver order untouched",
        "quintileRatioBy": "quintileRatioBy(|v| key) -> Option<f64> — S80/S20 quintile share ratio of i64/f64 key, None empty, any element type (owned lent &T)",
        "p90p10Ratio": "p90p10Ratio() -> Option<f64> — P90/P10 value ratio (linear interpolation) of i64/f64 elements, None empty, negative NaN, receiver order untouched",
        "p90p10RatioBy": "p90p10RatioBy(|v| key) -> Option<f64> — P90/P10 value ratio of i64/f64 key, None empty, any element type (owned lent &T)",
        "quartileRatio": "quartileRatio() -> Option<f64> — Q3/Q1 value ratio (linear interpolation) of i64/f64 elements, None empty, negative NaN, receiver order untouched",
        "quartileRatioBy": "quartileRatioBy(|v| key) -> Option<f64> — Q3/Q1 value ratio of i64/f64 key, None empty, any element type (owned lent &T)",
        "interdecileRange": "interdecileRange() -> Option<f64> — P90-P10 (linear interpolation) of i64/f64 elements, None empty, receiver order untouched",
        "interdecileRangeBy": "interdecileRangeBy(|v| key) -> Option<f64> — P90-P10 of i64/f64 key, None empty, any element type (owned lent &T)",
        "quartileDispersion": "quartileDispersion() -> Option<f64> — (Q3-Q1)/(Q3+Q1) quartile coefficient of dispersion of i64/f64 elements, None empty or Q3+Q1==0, receiver order untouched",
        "quartileDispersionBy": "quartileDispersionBy(|v| key) -> Option<f64> — (Q3-Q1)/(Q3+Q1) of i64/f64 key, None empty or Q3+Q1==0, any element type (owned lent &T)",
        "quartileDeviation": "quartileDeviation() -> Option<f64> — (Q3-Q1)/2 semi-interquartile range of i64/f64 elements, None empty, receiver order untouched",
        "quartileDeviationBy": "quartileDeviationBy(|v| key) -> Option<f64> — (Q3-Q1)/2 of i64/f64 key, None empty, any element type (owned lent &T)",
        "decileDispersion": "decileDispersion() -> Option<f64> — (P90-P10)/(P90+P10) decile coefficient of dispersion of i64/f64 elements, None empty or P90+P10==0, receiver order untouched",
        "decileDispersionBy": "decileDispersionBy(|v| key) -> Option<f64> — (P90-P10)/(P90+P10) of i64/f64 key, None empty or P90+P10==0, any element type (owned lent &T)",
        "decileDeviation": "decileDeviation() -> Option<f64> — (P90-P10)/2 semi-interdecile range of i64/f64 elements, None empty, receiver order untouched",
        "decileDeviationBy": "decileDeviationBy(|v| key) -> Option<f64> — (P90-P10)/2 of i64/f64 key, None empty, any element type (owned lent &T)",
        "middecile": "middecile() -> Option<f64> — (P10+P90)/2 middecile of i64/f64 elements, None empty, receiver order untouched",
        "middecileBy": "middecileBy(|v| key) -> Option<f64> — (P10+P90)/2 of i64/f64 key, None empty, any element type (owned lent &T)",
        "midquintile": "midquintile() -> Option<f64> — (P20+P80)/2 midquintile of i64/f64 elements, None empty, receiver order untouched",
        "midquintileBy": "midquintileBy(|v| key) -> Option<f64> — (P20+P80)/2 of i64/f64 key, None empty, any element type (owned lent &T)",
        "quintileDeviation": "quintileDeviation() -> Option<f64> — (P80-P20)/2 semi-interquintile range of i64/f64 elements, None empty, receiver order untouched",
        "quintileDeviationBy": "quintileDeviationBy(|v| key) -> Option<f64> — (P80-P20)/2 of i64/f64 key, None empty, any element type (owned lent &T)",
        "quintileDispersion": "quintileDispersion() -> Option<f64> — (P80-P20)/(P80+P20) quintile coefficient of dispersion of i64/f64 elements, None empty or P80+P20==0, receiver order untouched",
        "quintileDispersionBy": "quintileDispersionBy(|v| key) -> Option<f64> — (P80-P20)/(P80+P20) of i64/f64 key, None empty or P80+P20==0, any element type (owned lent &T)",
        "interquintileRange": "interquintileRange() -> Option<f64> — P80-P20 interquintile range of i64/f64 elements, None empty, receiver order untouched",
        "interquintileRangeBy": "interquintileRangeBy(|v| key) -> Option<f64> — P80-P20 of i64/f64 key, None empty, any element type (owned lent &T)",
        "interpercentileRange": "interpercentileRange() -> Option<f64> — P95-P5 interpercentile range of i64/f64 elements, None empty, receiver order untouched",
        "interpercentileRangeBy": "interpercentileRangeBy(|v| key) -> Option<f64> — P95-P5 of i64/f64 key, None empty, any element type (owned lent &T)",
        "percentileDeviation": "percentileDeviation() -> Option<f64> — (P95-P5)/2 semi-interpercentile range of i64/f64 elements, None empty, receiver order untouched",
        "percentileDeviationBy": "percentileDeviationBy(|v| key) -> Option<f64> — (P95-P5)/2 of i64/f64 key, None empty, any element type (owned lent &T)",
        "percentileDispersion": "percentileDispersion() -> Option<f64> — (P95-P5)/(P95+P5) coefficient of percentile dispersion of i64/f64 elements, None empty or P95+P5==0, receiver order untouched",
        "percentileDispersionBy": "percentileDispersionBy(|v| key) -> Option<f64> — (P95-P5)/(P95+P5) of i64/f64 key, None empty or P95+P5==0, any element type (owned lent &T)",
        "midpercentile": "midpercentile() -> Option<f64> — (P5+P95)/2 midpercentile of i64/f64 elements, None empty, receiver order untouched",
        "midpercentileBy": "midpercentileBy(|v| key) -> Option<f64> — (P5+P95)/2 of i64/f64 key, None empty, any element type (owned lent &T)",
        "percentileRatio": "percentileRatio() -> Option<f64> — P95/P5 value ratio of i64/f64 elements, None empty, receiver order untouched",
        "percentileRatioBy": "percentileRatioBy(|v| key) -> Option<f64> — P95/P5 value ratio of i64/f64 key, None empty, any element type (owned lent &T)",
        "octileRatio": "octileRatio() -> Option<f64> — P87.5/P12.5 value ratio of i64/f64 elements, None empty, receiver order untouched",
        "octileRatioBy": "octileRatioBy(|v| key) -> Option<f64> — P87.5/P12.5 value ratio of i64/f64 key, None empty, any element type (owned lent &T)",
        "sextileRatio": "sextileRatio() -> Option<f64> — P83.333/P16.667 value ratio of i64/f64 elements, None empty, receiver order untouched",
        "sextileRatioBy": "sextileRatioBy(|v| key) -> Option<f64> — P83.333/P16.667 value ratio of i64/f64 key, None empty, any element type (owned lent &T)",
        "septileRatio": "septileRatio() -> Option<f64> — P85.714/P14.286 value ratio of i64/f64 elements, None empty, receiver order untouched",
        "septileRatioBy": "septileRatioBy(|v| key) -> Option<f64> — P85.714/P14.286 value ratio of i64/f64 key, None empty, any element type (owned lent &T)",
        "nonileRatio": "nonileRatio() -> Option<f64> — P88.889/P11.111 value ratio of i64/f64 elements, None empty, receiver order untouched",
        "nonileRatioBy": "nonileRatioBy(|v| key) -> Option<f64> — P88.889/P11.111 value ratio of i64/f64 key, None empty, any element type (owned lent &T)",
        "decileRatioBy": "decileRatioBy(|v| key) -> Option<f64> — S90/S10 decile share ratio of i64/f64 key, None empty, any element type (owned lent &T)",
        "rangeBy": "rangeBy(|v| key) -> Option<f64> — max - min of i64/f64 key, None empty, any element type (owned lent &T)",
        "swapRemove": "swapRemove(i: i64) -> T — O(1) remove, last element fills the hole (order not kept), any element type; out-of-bounds panics, needs var",
        "new": "Vec.new() — empty Vec",
    },
    "Map": {
        "set": "set(k, v)",
        "get": "get(k)",
        "getOr": "getOr(k, default)",
        "has": "has(k) -> bool",
        "remove": "remove(k)",
        "len": "len() -> i64",
        "isEmpty": "isEmpty() -> bool",
        "clear": "clear()",
        "keys": "keys() -> Vec<K> — fresh Vec, unspecified order",
        "values": "values() -> Vec<V> — copy/str V, unspecified order",
        "clone": "clone() -> Map<K, V> — fresh owned copy, str keys/values deep-copied; copy/str values only",
        "extend": "extend(other) — merge another Map<K, V> in (moved, duplicates overwrite); var receiver",
        "retain": "retain(|k, v| bool) — in-place filter, any value type; removed dropped in #strict; var receiver",
        "any": "any(|k, v| bool) -> bool — short-circuit, false when empty; k/v lent, any value type",
        "all": "all(|k, v| bool) -> bool — short-circuit, true when empty; k/v lent, any value type",
        "count": "count(|k, v| bool) -> i64 — entries matching; k/v lent, any value type",
        "forEach": "forEach(|k, v| { ... }) — run block per entry; k/v lent, any value type; val receiver ok",
        "capacity": "capacity() -> i64 — allocated table slots (>= len, 0 when empty; grows at 70% load)",
        "reserve": "reserve(n: i64) — room for n more new keys without rehashing; n<=0 no-op, tombstones reclaimed; needs var",
        "shrinkToFit": "shrinkToFit() — smallest table holding len at 70% load (empty frees it, capacity 0); needs var",
        "new": "Map.new() — empty Map",
    },
    "Chan": {
        "send": "send(v) — blocks until received (unbuffered)",
        "recv": "recv() — blocks until a value arrives",
        "close": "close()",
        "len": "len() -> i64",
    },
    "str": {
        "contains": "contains(sub: str) -> bool",
        "startsWith": "startsWith(prefix: str) -> bool",
        "endsWith": "endsWith(suffix: str) -> bool",
        "substring": "substring(start: i64, end: i64) -> str",
        "toUpper": "toUpper() -> str",
        "toLower": "toLower() -> str",
        "trim": "trim() -> str",
        "indexOf": "indexOf(sub: str) -> i64",
        "replace": "replace(from: str, to: str) -> str",
        "repeat": "repeat(n: i64) -> str",
        "byteAt": "byteAt(i: i64) -> i64",
        "charCount": "charCount() -> i64",
        "codepointAt": "codepointAt(i: i64) -> i64",
        "split": "split(sep: str)",
        "lines": "lines() -> Vec<str>",
        "isEmpty": "isEmpty() -> bool",
        "len": "len() -> i64",
    },
    "Mutex": {
        "lock": "lock { data => ... } — scoped lock, unlocks on every exit",
    },
    "RwLock": {
        "read": "read { data => ... } — shared lock, data: &T",
        "write": "write { data => ... } — exclusive lock, data: &mut T",
    },
}

# CompletionItemKind values used below.
KIND_METHOD, KIND_FUNCTION, KIND_CONSTRUCTOR = 2, 3, 4
KIND_VARIABLE, KIND_CLASS, KIND_KEYWORD = 6, 7, 14
KIND_CONSTANT = 21

IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
DECL_RE = re.compile(
    r"^\s*(?:pub\s+)?(fn|struct|enum|type|const|val|var)\s+([A-Za-z_][A-Za-z0-9_]*)")


def log(*args):
    if DEBUG:
        print("[kat_lsp]", *args, file=sys.stderr, flush=True)


# ------------------------------------------------------------ positions
# LSP positions count UTF-16 code units; Python strings count
# codepoints. Convert at the boundary so emoji in a line do not
# shift hover/completion/diagnostics.
def utf16_len(s):
    return len(s.encode("utf-16-le")) // 2


def py_index(line, utf16_col):
    units = 0
    for i, ch in enumerate(line):
        if units >= utf16_col:
            return i
        units += 2 if ord(ch) > 0xFFFF else 1
    return len(line)


def utf16_col(line, py_idx):
    return utf16_len(line[:py_idx])


def uri_to_path(uri):
    if not uri.startswith("file:"):
        return None
    return urllib.request.url2pathname(urllib.parse.urlparse(uri).path)


def path_to_uri(path):
    return "file://" + urllib.request.pathname2url(os.path.abspath(path))


# ---------------------------------------------------------------- server
class KatLsp:
    def __init__(self, katc_path, instream, outstream):
        self.katc = katc_path
        self.instream = instream
        self.outstream = outstream
        self.docs = {}          # uri -> {"text": str, "version": int|None}
        self.extra_published = set()  # non-doc uris we published diags for
        self.initialized = False
        self.shutdown = False
        self.counter = 0

    # -- framing ------------------------------------------------------
    def read_message(self):
        headers = {}
        while True:
            line = self.instream.readline()
            if not line:
                return None
            line = line.strip()
            if not line:
                break
            if b":" in line:
                name, value = line.split(b":", 1)
                headers[name.strip().lower()] = value.strip()
        length = int(headers.get(b"content-length", b"0"))
        if length <= 0:
            return None
        body = self.instream.read(length)
        if len(body) < length:
            return None
        return json.loads(body.decode("utf-8"))

    def send(self, obj):
        body = json.dumps(obj).encode("utf-8")
        self.outstream.write(b"Content-Length: %d\r\n\r\n" % len(body))
        self.outstream.write(body)
        self.outstream.flush()

    def reply(self, req_id, result):
        self.send({"jsonrpc": "2.0", "id": req_id, "result": result})

    def reply_error(self, req_id, code, message):
        self.send({"jsonrpc": "2.0", "id": req_id,
                   "error": {"code": code, "message": message}})

    def notify(self, method, params):
        self.send({"jsonrpc": "2.0", "method": method, "params": params})

    # -- diagnostics --------------------------------------------------
    def check(self, uri, text):
        """Run katc check --json on the buffer; return {uri: [diag]}."""
        path = uri_to_path(uri)
        tmp = None
        try:
            if path and os.path.isdir(os.path.dirname(path) or "."):
                # Beside the original so relative imports resolve.
                self.counter += 1
                stem = os.path.splitext(os.path.basename(path))[0]
                tmp = os.path.join(
                    os.path.dirname(path),
                    ".%s.kat-lsp-%d-%d.kat" % (stem, os.getpid(),
                                               self.counter))
                with open(tmp, "w", encoding="utf-8") as f:
                    f.write(text)
            else:
                fd, tmp = tempfile.mkstemp(suffix=".kat", prefix="kat-lsp-")
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(text)
            proc = subprocess.run(
                [sys.executable, self.katc, "check", "--json", tmp],
                capture_output=True, text=True, timeout=15)
            try:
                payload = json.loads(proc.stdout)
            except ValueError:
                detail = (proc.stderr or proc.stdout or "").strip()
                return {uri: [self._diag(
                    0, 0, 0, 1, 1, "E_LSP",
                    "katc check produced no JSON diagnostics"
                    + (": " + detail.splitlines()[0] if detail else ""))]}
            grouped = {}
            lines = text.split("\n")
            for d in payload.get("diagnostics", []):
                dfile = d.get("file")
                if dfile and os.path.abspath(dfile) != os.path.abspath(tmp):
                    duri = path_to_uri(dfile)
                    dlines = self._lines_of(duri)
                else:
                    duri, dlines = uri, lines
                grouped.setdefault(duri, []).append(
                    self._convert(d, dlines))
            grouped.setdefault(uri, [])
            return grouped
        except Exception as exc:  # katc missing, timeout, unwritable dir
            return {uri: [self._diag(0, 0, 0, 1, 1, "E_LSP",
                                     "kat_lsp could not run katc: %s"
                                     % exc)]}
        finally:
            if tmp:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass

    def _lines_of(self, uri):
        doc = self.docs.get(uri)
        if doc:
            return doc["text"].split("\n")
        path = uri_to_path(uri)
        try:
            with open(path, encoding="utf-8") as f:
                return f.read().split("\n")
        except (OSError, TypeError):
            return []

    @staticmethod
    def _diag(sl, sc, el, ec, severity, code, message):
        return {"range": {"start": {"line": sl, "character": sc},
                          "end": {"line": el, "character": ec}},
                "severity": severity, "code": code,
                "source": "katc", "message": message}

    def _convert(self, d, lines):
        # katc spans are 1-based, end_column exclusive.
        sl = max(0, int(d.get("line") or 1) - 1)
        sc_py = max(0, int(d.get("column") or 1) - 1)
        el = max(sl, int(d.get("end_line") or d.get("line") or 1) - 1)
        ec_py = max(0, int(d.get("end_column")
                           or (d.get("column") or 1) + 1) - 1)
        if el == sl and ec_py <= sc_py:
            ec_py = sc_py + 1
        def col(line_no, py):
            if 0 <= line_no < len(lines):
                return utf16_col(lines[line_no], min(py, len(lines[line_no])))
            return py
        severity = {"error": 1, "warning": 2,
                    "information": 3, "hint": 4}.get(d.get("severity"), 1)
        message = d.get("message") or "diagnostic"
        if d.get("expected") or d.get("got"):
            message += "\nexpected: %s\ngot: %s" % (d.get("expected"),
                                                    d.get("got"))
        if d.get("hint"):
            message += "\nhint: " + d["hint"]
        return self._diag(sl, col(sl, sc_py), el, col(el, ec_py),
                          severity, d.get("code") or "E_KATC", message)

    def publish(self, uri):
        doc = self.docs.get(uri)
        if doc is None:
            return
        grouped = self.check(uri, doc["text"])
        for duri, diags in grouped.items():
            params = {"uri": duri, "diagnostics": diags}
            if duri == uri and doc.get("version") is not None:
                params["version"] = doc["version"]
            self.notify("textDocument/publishDiagnostics", params)
        # Clear stale diagnostics we published for other files.
        for stale in self.extra_published - set(grouped):
            self.notify("textDocument/publishDiagnostics",
                        {"uri": stale, "diagnostics": []})
        self.extra_published = set(grouped) - {uri}

    # -- document sync ------------------------------------------------
    def did_open(self, params):
        td = params["textDocument"]
        self.docs[td["uri"]] = {"text": td.get("text", ""),
                                "version": td.get("version")}
        self.publish(td["uri"])

    def did_change(self, params):
        uri = params["textDocument"]["uri"]
        doc = self.docs.setdefault(uri, {"text": "", "version": None})
        doc["version"] = params["textDocument"].get("version")
        for change in params.get("contentChanges", []):
            if "range" in change:  # tolerate incremental clients
                doc["text"] = self._apply(doc["text"], change)
            else:
                doc["text"] = change.get("text", "")
        self.publish(uri)

    @staticmethod
    def _apply(text, change):
        lines = text.split("\n")
        def offset(pos):
            line_no = min(pos["line"], len(lines) - 1)
            idx = py_index(lines[line_no], pos["character"])
            return sum(len(l) + 1 for l in lines[:line_no]) + idx
        start = offset(change["range"]["start"])
        end = offset(change["range"]["end"])
        return text[:start] + change.get("text", "") + text[end:]

    def did_save(self, params):
        uri = params["textDocument"]["uri"]
        if "text" in params and uri in self.docs:
            self.docs[uri]["text"] = params["text"]
        if uri in self.docs:
            self.publish(uri)

    def did_close(self, params):
        uri = params["textDocument"]["uri"]
        self.docs.pop(uri, None)
        self.notify("textDocument/publishDiagnostics",
                    {"uri": uri, "diagnostics": []})

    # -- hover / completion -------------------------------------------
    def _word_at(self, uri, position):
        doc = self.docs.get(uri)
        if not doc:
            return None, None, ""
        lines = doc["text"].split("\n")
        line_no = position.get("line", 0)
        if not (0 <= line_no < len(lines)):
            return None, None, ""
        line = lines[line_no]
        idx = py_index(line, position.get("character", 0))
        # #strict / #nonstrict directives.
        for directive in DIRECTIVES:
            start = line.find(directive)
            if start != -1 and start <= idx <= start + len(directive):
                return directive, (line_no, start, start + len(directive)), line
        start = idx
        while start > 0 and (line[start - 1].isalnum() or line[start - 1] == "_"):
            start -= 1
        end = idx
        while end < len(line) and (line[end].isalnum() or line[end] == "_"):
            end += 1
        if start == end:
            return None, None, line
        return line[start:end], (line_no, start, end), line

    def _declarations(self, uri):
        """name -> (kind word, declaration line) scanned from the doc."""
        doc = self.docs.get(uri)
        decls = {}
        if doc:
            for raw in doc["text"].split("\n"):
                m = DECL_RE.match(raw)
                if m:
                    decls.setdefault(m.group(2),
                                     (m.group(1), raw.strip().rstrip("{").strip()))
        return decls

    def hover(self, params):
        uri = params["textDocument"]["uri"]
        word, span, _line = self._word_at(uri, params.get("position", {}))
        if not word:
            return None
        text = None
        if word in DIRECTIVES:
            text = "**%s** — %s" % (word, DIRECTIVES[word])
        elif word in KEYWORDS:
            text = "**%s** — %s" % (word, KEYWORDS[word])
        elif word in TYPES:
            text = "**%s** — %s" % (word, TYPES[word])
        elif word in BUILTINS:
            text = "```kat\n%s\n```\nbuiltin (camelCase; snake_case is an error)" \
                   % BUILTINS[word]
        else:
            for receiver, table in METHODS.items():
                if word in table:
                    text = "```kat\n%s.%s\n```" % (receiver, table[word])
                    break
            if text is None:
                decl = self._declarations(uri).get(word)
                if decl:
                    text = "```kat\n%s\n```\ndeclared in this file" % decl[1]
        if text is None:
            return None
        line_no, start, end = span
        line = self.docs[uri]["text"].split("\n")[line_no]
        return {"contents": {"kind": "markdown", "value": text},
                "range": {
                    "start": {"line": line_no,
                              "character": utf16_col(line, start)},
                    "end": {"line": line_no,
                            "character": utf16_col(line, end)}}}

    def completion(self, params):
        uri = params["textDocument"]["uri"]
        position = params.get("position", {})
        word, span, line = self._word_at(uri, position)
        prefix = ""
        after_dot = False
        if span is not None:
            line_no, start, _end = span
            idx = py_index(line, position.get("character", 0))
            prefix = line[start:idx]
            after_dot = start > 0 and line[start - 1] == "."
        elif line:
            idx = py_index(line, position.get("character", 0))
            after_dot = idx > 0 and line[idx - 1] == "."
        items = []
        if after_dot:
            seen = set()
            for receiver, table in METHODS.items():
                for name, sig in table.items():
                    if name.startswith(prefix):
                        items.append({
                            "label": name, "kind": KIND_METHOD,
                            "detail": "%s.%s" % (receiver, sig),
                            "filterText": name})
                        seen.add(name)
            items.sort(key=lambda i: (i["label"], i["detail"]))
            return {"isIncomplete": False, "items": items}
        for name, doc in KEYWORDS.items():
            if name.startswith(prefix):
                items.append({"label": name, "kind": KIND_KEYWORD,
                              "detail": "keyword", "documentation": doc})
        for name, sig in BUILTINS.items():
            if name.startswith(prefix):
                items.append({"label": name, "kind": KIND_FUNCTION,
                              "detail": sig})
        for name, doc in TYPES.items():
            if name.startswith(prefix):
                kind = (KIND_CONSTRUCTOR if name in ("Some", "None",
                                                     "Ok", "Err")
                        else KIND_CLASS)
                items.append({"label": name, "kind": kind,
                              "detail": "type", "documentation": doc})
        for name, (kind_word, decl_line) in self._declarations(uri).items():
            if name.startswith(prefix) and name not in BUILTINS:
                kind = (KIND_FUNCTION if kind_word == "fn"
                        else KIND_CLASS if kind_word in ("struct", "enum", "type")
                        else KIND_CONSTANT if kind_word == "const"
                        else KIND_VARIABLE)
                items.append({"label": name, "kind": kind,
                              "detail": decl_line})
        items.sort(key=lambda i: i["label"])
        return {"isIncomplete": False, "items": items}

    # -- main loop ------------------------------------------------------
    def serve(self):
        while True:
            msg = self.read_message()
            if msg is None:
                return 0
            method = msg.get("method", "")
            req_id = msg.get("id")
            params = msg.get("params") or {}
            log("recv", method, req_id)
            if method == "exit":
                return 0 if self.shutdown else 1
            if method == "initialize":
                self.initialized = True
                self.reply(req_id, {
                    "capabilities": {
                        "textDocumentSync": {
                            "openClose": True,
                            "change": 1,  # Full
                            "save": {"includeText": True},
                        },
                        "hoverProvider": True,
                        "completionProvider": {
                            "triggerCharacters": ["."]},
                    },
                    "serverInfo": {"name": "kat_lsp",
                                   "version": VERSION},
                })
                continue
            if not self.initialized:
                if req_id is not None:
                    self.reply_error(req_id, -32002,
                                     "server not initialized")
                continue
            if method == "shutdown":
                self.shutdown = True
                self.reply(req_id, None)
            elif method == "initialized":
                pass
            elif method == "textDocument/didOpen":
                self.did_open(params)
            elif method == "textDocument/didChange":
                self.did_change(params)
            elif method == "textDocument/didSave":
                self.did_save(params)
            elif method == "textDocument/didClose":
                self.did_close(params)
            elif method == "textDocument/hover":
                self.reply(req_id, self.hover(params))
            elif method == "textDocument/completion":
                self.reply(req_id, self.completion(params))
            elif req_id is not None:
                self.reply_error(req_id, -32601,
                                 "method not supported: " + method)
            # Unknown notifications (incl. $/cancelRequest) are ignored.


def _parse_debug_env():
    """(enabled, error) for KAT_LSP_DEBUG, same spellings as katc's
    env flags: unset/empty/0/false/no/off are off, 1/true/yes/on are
    on, anything else is an error instead of silently logging."""
    raw = os.environ.get("KAT_LSP_DEBUG")
    if raw is None or raw.strip() == "":
        return False, None
    v = raw.strip().lower()
    if v in ("0", "false", "no", "off"):
        return False, None
    if v in ("1", "true", "yes", "on"):
        return True, None
    return False, ("kat_lsp: KAT_LSP_DEBUG=%r is not a flag value; "
                   "use 1/true/yes/on or 0/false/no/off" % raw)


def find_katc(explicit=None):
    """(path, where-from) for the katc.py diagnostics run through."""
    if explicit:
        return explicit, "--katc"
    env = os.environ.get("KAT_LSP_KATC")
    if env:
        return env, "KAT_LSP_KATC"
    here = os.path.dirname(os.path.abspath(__file__))
    beside = os.path.join(here, "katc.py")
    if os.path.isfile(beside):
        return beside, "beside kat_lsp.py"
    installed = os.path.join(here, "katc")  # install.sh layout
    if os.path.isfile(installed):
        return installed, "beside kat_lsp (installed)"
    return os.path.join(os.getcwd(), "katc.py"), "current directory"


def main(argv):
    global DEBUG
    if argv in (["--help"], ["-h"]):
        print(USAGE)
        print("Language server for Kat over stdio; diagnostics come "
              "from katc.py (see --katc / KAT_LSP_KATC).")
        return 0
    if argv == ["--version"]:
        print("kat_lsp " + VERSION)
        return 0
    katc = None
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--stdio":
            i += 1
        elif a == "--katc" or a.startswith("--katc="):
            if a == "--katc":
                if i + 1 >= len(argv):
                    print("kat_lsp: option --katc needs a value: "
                          "the path to katc.py", file=sys.stderr)
                    print(USAGE, file=sys.stderr)
                    return 2
                value, i = argv[i + 1], i + 2
            else:
                value, i = a[len("--katc="):], i + 1
            if not value:
                print("kat_lsp: option --katc needs a non-empty value: "
                      "the path to katc.py", file=sys.stderr)
                print(USAGE, file=sys.stderr)
                return 2
            if katc is not None:
                print("kat_lsp: option --katc given twice (%r, then %r); "
                      "pick one" % (katc, value), file=sys.stderr)
                print(USAGE, file=sys.stderr)
                return 2
            katc = value
        elif a in ("--help", "-h", "--version"):
            print("kat_lsp: %s takes no other arguments" % a,
                  file=sys.stderr)
            print(USAGE, file=sys.stderr)
            return 2
        else:
            print("kat_lsp: unknown argument %r" % a, file=sys.stderr)
            print(USAGE, file=sys.stderr)
            return 2
    DEBUG, err = _parse_debug_env()
    if err:
        print(err, file=sys.stderr)
        return 2
    katc_path, source = find_katc(katc)
    if not os.path.isfile(katc_path):
        # Fail at startup, where the editor shows stderr, instead of
        # serving hover/completion with silently-dead diagnostics.
        print("kat_lsp: katc.py not found: %s (from %s); pass "
              "--katc /path/to/katc.py or set KAT_LSP_KATC"
              % (katc_path, source), file=sys.stderr)
        return 2
    server = KatLsp(katc_path, sys.stdin.buffer, sys.stdout.buffer)
    return server.serve()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
