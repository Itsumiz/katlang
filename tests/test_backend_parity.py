#!/usr/bin/env python3
"""Backend parity differential tests (Gemini playbook checklist #4).

Safety net before deeper refactors (monolith split, shared MIR):
the same tricky program must produce identical stdout, stderr
(modulo the temp build path) and exit code under --target c and
--target llvm, in #strict and #nonstrict where legal. #strict
programs additionally print allocLive() after run() returns and
must show 0 (no leaked owned temps on either backend).

Matrix: conditional moves / guard clauses, short-circuit owned
temps, ? in loops with defer, Vec/Map removals, unbound temps,
evaluation order, aggregate/Map printing, bare variants, raw
strings, closures capturing, match/if-let/while-let, field
defaults + expression bodies, bare []/[:] inference, numeric
edges, labeled loops + defer, and panic paths (exit 101).

Configs: C via gcc and LLVM for every program/mode; C via clang
additionally for the order/short-circuit/numeric/panic programs
where the C compiler's own evaluation choices could drift.
Builds run in a small thread pool (each in its own temp dir) so
the matrix stays gate-sized; results are compared by name, so
completion order does not matter.

Known drift, NOT hidden: test_slot_zeroing_gc_live_parity is an
expected failure. After Vec<str>.clear() + gcCollect() in
#nonstrict, gcLive() printed 33 (C/gcc), 33 (C/clang) and
3/3/35 across three runs of the same LLVM binary
(2026-12-24 probe) -- conservative-root pinning makes the exact
live count backend- and run-dependent. Recorded in loop-state
for the GC/perf loops; when precise roots land this should flip
to an unexpected success and the xfail marker comes off.
"""
import os, shutil, subprocess, sys, tempfile, unittest
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

# Each program defines run(); the harness appends main() which
# calls run() and, in #strict, prints allocLive() (must be 0).
PROGRAMS = {'conditional_moves': '\n'
                      'fn shout(s: str) -> str {\n'
                      '    if len(s) == 0 { return s }\n'
                      '    return s + "!"\n'
                      '}\n'
                      'fn pick(flag: bool) -> str {\n'
                      '    var s = "kept"\n'
                      '    if flag { return s }\n'
                      '    return s + "?"\n'
                      '}\n'
                      'fn run() {\n'
                      '    println(shout(""))\n'
                      '    println(shout("hey"))\n'
                      '    println(pick(true))\n'
                      '    println(pick(false))\n'
                      '    var cur = "a"\n'
                      '    var out: Vec<str> = []\n'
                      '    for i in 0..3 {\n'
                      '        out.push(cur)\n'
                      '        cur = "b" + strOf(i)\n'
                      '    }\n'
                      '    out.push(cur)\n'
                      '    println(out)\n'
                      '    var maybe: Option<str> = Some("in")\n'
                      '    val got = if true { maybe } else { Some("other") }\n'
                      '    println(got)\n'
                      '}\n',
 'short_circuit_temps': '\n'
                        'fn trace(n: i64) -> i64 { println(n); return n }\n'
                        'fn mk(n: i64) -> str { println(n); return "s" + strOf(n) }\n'
                        'fn run() {\n'
                        '    val a = false && trace(1) == 1\n'
                        '    val b = true || trace(2) == 2\n'
                        '    val c = true && trace(3) == 3\n'
                        '    val d = false || trace(4) == 4\n'
                        '    println("{a} {b} {c} {d}")\n'
                        '    println(mk(5) == mk(5))\n'
                        '    println(mk(6) == mk(7))\n'
                        '    var o: Option<str> = Some("yes")\n'
                        '    println(o?.len() else -1)\n'
                        '    var none: Option<str> = None\n'
                        '    println(none?.len() else -2)\n'
                        '    println((mk(8) + mk(9)).len())\n'
                        '}\n',
 'try_defer_loop': '\n'
                   'fn parseAge(s: &str) -> Result<i64, str> {\n'
                   '    if len(s) == 0 { return Err("empty") }\n'
                   '    return Ok(len(s))\n'
                   '}\n'
                   'fn doubleAge(s: &str) -> Result<i64, str> {\n'
                   '    defer println("doubleAge exit")\n'
                   '    val age = parseAge(s)?\n'
                   '    return Ok(age * 2)\n'
                   '}\n'
                   'fn run() {\n'
                   '    defer println("run done")\n'
                   '    defer println("run cleanup")\n'
                   '    for i in 0..4 {\n'
                   '        defer println("iter {i} done")\n'
                   '        if i == 1 { continue }\n'
                   '        if i == 3 { break }\n'
                   '        println("body {i}")\n'
                   '    }\n'
                   '    println(doubleAge("kaity").unwrapOr(-1))\n'
                   '    println(doubleAge("").unwrapOr(-1))\n'
                   '    {\n'
                   '        defer println("inner done")\n'
                   '        println("inner")\n'
                   '    }\n'
                   '}\n',
 'vec_map_removals': '\n'
                     'fn run() {\n'
                     '    var xs: Vec<str> = ["a", "b", "c", "d", "e"]\n'
                     '    println(xs.pop())\n'
                     '    println(xs.remove(1))\n'
                     '    println(xs.swapRemove(0))\n'
                     '    xs.push("z")\n'
                     '    println(xs)\n'
                     '    xs.clear()\n'
                     '    println(xs)\n'
                     '    println(xs.len())\n'
                     '    var ys: Vec<i64> = [1, 2, 2, 3, 3, 3, 4]\n'
                     '    ys.dedup()\n'
                     '    println(ys)\n'
                     '    ys.retain(|x| x % 2 == 1)\n'
                     '    println(ys)\n'
                     '    var m: Map<str, str> = ["kaity": "a", "lily": "b", "ana": "c"]\n'
                     '    println(m.remove("lily"))\n'
                     '    println(m)\n'
                     '    m.set("ana", "C")\n'
                     '    println(m)\n'
                     '    val fallback = "none"\n'
                     '    println(m.getOr("ghost", &fallback))\n'
                     '}\n',
 'unbound_temps': '\n'
                  'struct Holder { s: str, n: i64 }\n'
                  'enum Tag { Named(str), Empty }\n'
                  'fn mk() -> str { return "temp" }\n'
                  'fn mkHolder() -> Holder { return Holder { s: "held", n: 7 } }\n'
                  'fn run() {\n'
                  '    mk() + "!"\n'
                  '    println(match Tag.Named("x") { Named(n) => n + "", Empty => "none" })\n'
                  '    println(if true { mk() } else { "alt" })\n'
                  '    println(Some(mk())?.len() else -1)\n'
                  '    println(mkHolder().s)\n'
                  '    println(mkHolder().n)\n'
                  '    val r: Result<str, str> = Ok(mk())\n'
                  '    println(r.unwrapOr("fallback"))\n'
                  '    println([mk(), mk()])\n'
                  '}\n',
 'eval_order': '\n'
               'fn trace(n: i64) -> i64 { println(n); return n }\n'
               'fn run() {\n'
               '    println(trace(1) + trace(2) * trace(3))\n'
               '    var xs: Vec<i64> = [10, 20, 30]\n'
               '    xs.insert(trace(1), trace(99))\n'
               '    println(xs)\n'
               '    println("{trace(4)}-{trace(5)}")\n'
               '    var m: Map<str, i64> = [:]\n'
               '    m.set("k" + strOf(trace(6)), trace(7))\n'
               '    println(m)\n'
               '    println("k" + strOf(trace(8)))\n'
               '}\n',
 'aggregate_printing': '\n'
                       'struct Point { x: i64, y: i64 }\n'
                       'struct Player { name: str, score: i64, tags: Vec<str> }\n'
                       'enum Move { Step(Point), Wait }\n'
                       'fn run() {\n'
                       '    var scores: Map<str, i64> = ["kaity": 15, "ana": 7, "lily": 3]\n'
                       '    println(scores)\n'
                       '    var empty: Map<str, i64> = [:]\n'
                       '    println(empty)\n'
                       '    val p = Player { name: "kaity", score: 15, tags: ["a", "b"] }\n'
                       '    println(p)\n'
                       '    println(Some([1, 2, 3]))\n'
                       '    println(Move.Step(Point { x: 3, y: 4 }))\n'
                       '    println("{scores}")\n'
                       '    var nested: Vec<Vec<str>> = [["x"], ["y", "z"]]\n'
                       '    println(nested)\n'
                       '}\n',
 'bare_variants': '\n'
                  'enum Shape { Circle(f64), Rect(f64), Empty }\n'
                  'enum Color { Red, Green, Blue }\n'
                  'fn area(s: &Shape) -> f64 {\n'
                  '    return match s {\n'
                  '        Circle(r) => 3.0 * r * r,\n'
                  '        Rect(w) => w * w,\n'
                  '        Empty => 0.0,\n'
                  '    }\n'
                  '}\n'
                  'fn describe(c: Color) -> str {\n'
                  '    return match c {\n'
                  '        Red | Green => "warm",\n'
                  '        Blue => "cool",\n'
                  '    }\n'
                  '}\n'
                  'fn run() {\n'
                  '    val s: Shape = Circle(2.0)\n'
                  '    println(area(&s))\n'
                  '    val e: Shape = Empty\n'
                  '    println(area(&e))\n'
                  '    println(describe(Color.Red))\n'
                  '    println(describe(Color.Blue))\n'
                  '    if let Circle(r) = s if r > 1.0 {\n'
                  '        println("big {r}")\n'
                  '    } else {\n'
                  '        println("small")\n'
                  '    }\n'
                  '}\n',
 'raw_strings': '\n'
                'fn run() {\n'
                '    val path = r"C:\\Users\\kaity\\kat"\n'
                '    println(path)\n'
                '    val json = r#"{"hits": 3, "name": "kaity"}"#\n'
                '    println(json)\n'
                '    val braces = "\\{\\"hits\\": {3}\\}"\n'
                '    println(braces)\n'
                '    val interp = "sum={1 + 2} nested={\\"inner\\"}"\n'
                '    println(interp)\n'
                '    println(r"no {interp} here")\n'
                '}\n',
 'guard_clauses': '\n'
                  'fn classify(n: i64) -> str {\n'
                  '    if n < 0 { return "neg" }\n'
                  '    if n == 0 { return "zero" }\n'
                  '    if n < 10 { return "small" }\n'
                  '    return "big"\n'
                  '}\n'
                  'fn firstLong(xs: &Vec<str>) -> str {\n'
                  '    for x in xs {\n'
                  '        if len(x) > 3 { return x + "" }\n'
                  '    }\n'
                  '    return "none"\n'
                  '}\n'
                  'fn run() {\n'
                  '    for n in [-5, 0, 3, 42] { println(classify(n)) }\n'
                  '    var words: Vec<str> = ["a", "longword", "b"]\n'
                  '    println(firstLong(&words))\n'
                  '    var empty: Vec<str> = []\n'
                  '    println(firstLong(&empty))\n'
                  '}\n',
 'closures': '\n'
             'fn apply(f: fn(i64) -> i64, x: i64) -> i64 { return f(x) }\n'
             'fn run() {\n'
             '    val base = 100\n'
             '    val addBase = |x: i64| x + base\n'
             '    println(addBase(5))\n'
             '    println(apply(|x| x * 3, 7))\n'
             '    var xs: Vec<i64> = [1, 2, 3, 4]\n'
             '    println(xs.map(|x| x * x))\n'
             '    println(xs.filter(|x| x % 2 == 0))\n'
             '    val prefix = "hi-"\n'
             '    var names: Vec<str> = ["a", "b"]\n'
             '    println(names.map(|n| prefix + n))\n'
             '    var total = 0\n'
             '    for x in xs { total += x }\n'
             '    println(total)\n'
             '}\n',
 'match_if_let': '\n'
                 'fn drain(o: &mut Option<i64>) -> Option<i64> {\n'
                 '    if let Some(v) = o {\n'
                 '        o = if v > 1 { Some(v - 1) } else { None }\n'
                 '        return Some(v)\n'
                 '    }\n'
                 '    return None\n'
                 '}\n'
                 'fn run() {\n'
                 '    var o: Option<i64> = Some(3)\n'
                 '    var total = 0\n'
                 '    while let Some(v) = drain(&mut o) {\n'
                 '        if v == 2 { continue }\n'
                 '        total += v\n'
                 '    }\n'
                 '    println(total)\n'
                 '    val r: Result<i64, str> = Err("bad")\n'
                 '    val msg = if let Err(e) = r { e + "" } else { "ok" }\n'
                 '    println(msg)\n'
                 '    val n = 7\n'
                 '    val word = match n {\n'
                 '        7 => "seven",\n'
                 '        8 => "eight",\n'
                 '        _ => "other",\n'
                 '    }\n'
                 '    println(word)\n'
                 '    var opt: Option<str> = Some("deep")\n'
                 '    println(opt?.len() else -1)\n'
                 '}\n',
 'field_defaults_expr_body': '\n'
                             'struct Cfg { port: i64 = 8080, host: str = "localhost", tags: '
                             'Vec<str> = [] }\n'
                             'fn add(a: i64, b: i64) -> i64 => a + b\n'
                             'fn greet(name: str = "kaity") -> str => "hi " + name\n'
                             'fn run() {\n'
                             '    val a = Cfg {}\n'
                             '    println("{a.host}:{a.port}")\n'
                             '    val b = Cfg { port: 80 }\n'
                             '    println("{b.host}:{b.port}")\n'
                             '    var c = Cfg {}\n'
                             '    c.tags.push("x")\n'
                             '    val d = Cfg {}\n'
                             '    println(d.tags)\n'
                             '    println(add(2, 3))\n'
                             '    println(greet())\n'
                             '    println(greet("lily"))\n'
                             '}\n',
 'bare_literals_infer': '\n'
                        'fn run() {\n'
                        '    var scores = [:]\n'
                        '    scores.set("kaity", 15)\n'
                        '    scores["lily"] = 3\n'
                        '    scores["kaity"] += 1\n'
                        '    println(scores)\n'
                        '    var players = []\n'
                        '    players.push("kaity")\n'
                        '    players.push("lily")\n'
                        '    println(players)\n'
                        '    var counts = [:]\n'
                        '    for w in ["a", "b", "a"] {\n'
                        '        counts[w + ""] = counts.getOr(w, 0) + 1\n'
                        '    }\n'
                        '    println(counts)\n'
                        '}\n',
 'slot_zeroing_gc': '\n'
                    'fn run() {\n'
                    '    var xs: Vec<str> = []\n'
                    '    for i in 0..50 { xs.push("item-" + strOf(i)) }\n'
                    '    xs.clear()\n'
                    '    gcCollect()\n'
                    '    println(gcLive())\n'
                    '    var m: Map<str, str> = [:]\n'
                    '    for i in 0..50 { m.set("k" + strOf(i), "v" + strOf(i)) }\n'
                    '    for i in 0..50 { m.remove("k" + strOf(i)) }\n'
                    '    gcCollect()\n'
                    '    println(gcLive())\n'
                    '}\n',
 'panic_index': '\n'
                'fn run() {\n'
                '    var xs: Vec<i64> = [1, 2]\n'
                '    println("before")\n'
                '    println(xs[5])\n'
                '    println("after")\n'
                '}\n',
 'panic_unwrap': '\n'
                 'fn run() {\n'
                 '    var o: Option<str> = None\n'
                 '    println("before")\n'
                 '    println(o.unwrap())\n'
                 '}\n',
 'numeric_edges': '\n'
                  'fn run() {\n'
                  '    println(-7 / 2)\n'
                  '    println(-7 % 2)\n'
                  '    println(7 / -2)\n'
                  '    println(1.5 + 2.25)\n'
                  '    println(0.1 + 0.2)\n'
                  '    println(10.0 / 3.0)\n'
                  '    var xs: Vec<f64> = [3.0, 1.0, 2.0]\n'
                  '    xs.sort()\n'
                  '    println(xs)\n'
                  '    var ys: Vec<str> = ["pear", "apple", "apple", "fig"]\n'
                  '    ys.sort()\n'
                  '    println(ys)\n'
                  '}\n',
 'labeled_loops_defer': '\n'
                        'fn run() {\n'
                        '    var hits = 0\n'
                        '    outer: for i in 0..5 {\n'
                        '        defer println("outer {i} done")\n'
                        '        for j in 0..5 {\n'
                        '            if j == 2 { continue outer }\n'
                        '            if i == 3 { break outer }\n'
                        '            hits += 1\n'
                        '        }\n'
                        '    }\n'
                        '    println(hits)\n'
                        '}\n'}

# Programs that also run under C/clang (C-compiler-sensitive).
CLANG_TOO = {"eval_order", "short_circuit_temps", "numeric_edges",
             "panic_index", "panic_unwrap", "vec_map_removals"}
# Expected exit code per program (default 0).
EXIT = {"panic_index": 101, "panic_unwrap": 101}
# Modes per program (default both).
MODES = {"slot_zeroing_gc": ("#nonstrict",)}


def build_and_run(src, mode, target, cc):
    """Returns (exit_code, stdout, stderr_normalized)."""
    for attempt in range(2):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "prog.kat")
            main = "\nfn main() {\n    run()\n"
            if mode == "#strict":
                main += "    println(allocLive())\n"
            main += "}\n"
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(mode + "\n" + src + main)
            exe = os.path.join(td, "prog")
            args = ["build", path, "-o", exe]
            if target:
                args += ["--target", target]
            env = dict(os.environ)
            env.pop("KAT_LINK", None)
            if cc:
                env["KAT_CC"] = cc
            r = subprocess.run(KATC + args, capture_output=True,
                               text=True, timeout=180, cwd=td,
                               env=env)
            if r.returncode != 0:
                return (r.returncode, r.stdout,
                        r.stderr.replace(td, "<td>"))
            if not os.path.exists(exe):
                # Build claimed success but produced no binary:
                # seen once while loops edited katc.py mid-build.
                # Retry once; a second miss is a real failure.
                if attempt == 0:
                    continue
                return (-1, "", "build rc=0 but no executable")
            r = subprocess.run([exe], capture_output=True, text=True,
                               timeout=30, cwd=td,
                               stdin=subprocess.DEVNULL)
            return (r.returncode, r.stdout,
                    r.stderr.replace(td, "<td>"))


def configs_for(name):
    cfgs = []
    if shutil.which("gcc"):
        cfgs.append(("c-gcc", None, "gcc"))
    if name in CLANG_TOO and shutil.which("clang"):
        cfgs.append(("c-clang", None, "clang"))
    if shutil.which("clang"):
        # LLVM backend links through clang.
        cfgs.append(("llvm", "llvm", None))
    return cfgs


def run_matrix(names):
    """{(name, mode): {config: (rc, stdout, stderr)}}"""
    jobs = []
    for name in names:
        for mode in MODES.get(name, ("#strict", "#nonstrict")):
            for label, target, cc in configs_for(name):
                jobs.append((name, mode, label, target, cc))
    results = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(build_and_run, PROGRAMS[name], mode,
                               target, cc): (name, mode, label)
                   for name, mode, label, target, cc in jobs}
        for fut, (name, mode, label) in futures.items():
            results.setdefault((name, mode), {})[label] = fut.result()
    return results


class BackendParity(unittest.TestCase):
    def test_matrix_agrees(self):
        names = [n for n in PROGRAMS if n != "slot_zeroing_gc"]
        results = run_matrix(names)
        checked = 0
        for (name, mode), by_cfg in sorted(results.items()):
            with self.subTest(program=name, mode=mode):
                self.assertGreaterEqual(
                    len(by_cfg), 2,
                    f"{name} {mode}: need >=2 configs, got {by_cfg}")
                values = set(by_cfg.values())
                self.assertEqual(
                    len(values), 1,
                    f"{name} {mode} drift: {by_cfg}")
                rc, stdout, _stderr = next(iter(values))
                self.assertEqual(rc, EXIT.get(name, 0),
                                 (name, mode, by_cfg))
                self.assertTrue(stdout.strip(),
                                (name, mode, "empty stdout"))
                if mode == "#strict" and EXIT.get(name, 0) == 0:
                    self.assertTrue(
                        stdout.rstrip().endswith("\n0")
                        or stdout.strip() == "0",
                        f"{name} #strict allocLive()!=0: {stdout!r}")
                checked += len(by_cfg)
        # Guard against the matrix silently shrinking to nothing.
        self.assertGreaterEqual(checked, 60)

    @unittest.expectedFailure
    def test_slot_zeroing_gc_live_parity(self):
        # Known drift (see module docstring): gcLive() after
        # clear()+gcCollect() is backend/run dependent under
        # conservative roots (C 33, LLVM 3/3/35 on 2026-12-24).
        # Precise roots should make this pass; unexpected
        # success then forces removing this marker.
        results = run_matrix(["slot_zeroing_gc"])
        by_cfg = results[("slot_zeroing_gc", "#nonstrict")]
        self.assertEqual(len(set(by_cfg.values())), 1,
                         f"gcLive drift: {by_cfg}")


if __name__ == "__main__":
    unittest.main()
