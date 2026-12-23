# LLVM backend slices 1-68: --target llvm (IR + clang) and
# --emit-llvm. C99 stays the default; unsupported constructs and
# bad flag combos are pointed E_TOOLCHAIN, never wrong IR.
import json, os, pathlib, shutil, subprocess, sys, tempfile
import time, unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
KATC = [sys.executable, str(ROOT / "katc.py")]
CLANG = shutil.which("clang")

# Slice 49: aggregate Ok main has no defined exit-code
# conversion, so the checker rejects it E_MAIN on BOTH
# backends (C99 truncated/ICE'd, LLVM pointed E_TOOLCHAIN
# before). This is the still-pointed probe; no checker-legal
# construct is known to remain LLVM-unsupported.
UNSUPPORTED = ("#strict\nfn main() -> Vec<i64> ! str "
               "{ return Ok([1]) }\n")

HELLO = """#strict
fn greet(name: &str) {
    println("hello {name}")
}
fn main() {
    greet("Kaity")
    var total = 0
    for i in 1..=10 {
        total += i
    }
    println("sum={total}")
    println(3.14159 * 2.0)
    println(total > 50)
}
"""

FIB = """#strict
fn fib(n: i64) -> i64 {
    if n < 2 {
        return n
    }
    return fib(n - 1) + fib(n - 2)
}
fn main() {
    println(fib(35))
}
"""

PROBE = """#strict
fn classify(n: i64) -> str {
    if n < 0 {
        return "neg"
    } else if n == 0 {
        return "zero"
    } else {
        return "pos"
    }
}
fn main() -> i64 {
    var x = 10
    while x > 0 {
        x -= 3
        if x == 4 { continue }
        println(x)
    }
    println(classify(-1) + "/" + classify(0) + "/" + classify(9))
    println("abc" < "abd")
    val a = true
    val b = false
    println(a && b || a)
    println(2.0)
    println(len("hello"))
    return 7
}
"""


@unittest.skipUnless(CLANG, "clang not available")
class LlvmBackend(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)

    def write(self, name, src):
        pathlib.Path(self.dir, name).write_text(src)
        return name

    def run_katc(self, args, **env):
        e = dict(os.environ)
        e.pop("KAT_LINK", None)
        e.update(env)
        return subprocess.run(KATC + args, cwd=self.dir, env=e,
                              capture_output=True, text=True)

    def build_run(self, name, src, *extra):
        self.write(name, src)
        r = self.run_katc(["build", name, "--target", "llvm",
                           "-o", "prog", *extra])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return subprocess.run([os.path.join(self.dir, "prog")],
                              capture_output=True, text=True)

    def test_hello(self):
        r = self.build_run("hello.kat", HELLO)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout,
                         "hello Kaity\nsum=55\n6.28318\ntrue\n")

    def test_fib35_correct_and_timed(self):
        self.write("fib.kat", FIB)
        r = self.run_katc(["build", "fib.kat", "--target", "llvm",
                           "-o", "fib"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        t0 = time.perf_counter()
        out = subprocess.run([os.path.join(self.dir, "fib")],
                             capture_output=True, text=True)
        dt = time.perf_counter() - t0
        self.assertEqual(out.stdout.strip(), "9227465")
        # Generous ceiling: catches an interpreter-grade blowup,
        # not a benchmark (real numbers live in bench/).
        self.assertLess(dt, 5.0)

    def test_loops_strings_logic_main_return(self):
        r = self.build_run("probe.kat", PROBE)
        self.assertEqual(r.returncode, 7, r.stderr)
        self.assertEqual(
            r.stdout,
            "7\n1\n-2\nneg/zero/pos\ntrue\ntrue\n2.0\n5\n")

    def test_emit_llvm_side_output(self):
        self.write("hello.kat", HELLO)
        r = self.run_katc(["build", "hello.kat", "--target",
                           "llvm", "--emit-llvm", "hello.ll",
                           "-o", "prog"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        ir = pathlib.Path(self.dir, "hello.ll").read_text()
        self.assertIn("define i32 @main(i32 %argc, "
                          "ptr %argv)", ir)
        self.assertIn("@kat_fn_greet", ir)

    def test_emit_llvm_with_native_build(self):
        self.write("hello.kat", HELLO)
        r = self.run_katc(["build", "hello.kat",
                           "--emit-llvm=hello.ll", "-o", "prog"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(os.path.exists(
            os.path.join(self.dir, "hello.ll")))

    def test_bad_combos_refused(self):
        self.write("hello.kat", HELLO)
        for args in (["build", "hello.kat", "--target", "c",
                      "--emit-llvm", "x.ll"],
                     ["build", "hello.kat", "--target", "wasm",
                      "--emit-llvm", "x.ll"],
                     ["build", "hello.kat", "--target", "llvm",
                      "--emit-c", "x.c"]):
            r = self.run_katc(args)
            self.assertNotEqual(r.returncode, 0, args)
            self.assertIn("E_TOOLCHAIN", r.stderr)
            self.assertIn("one build, one backend", r.stderr)

    def test_unsupported_is_pointed_not_wrong_ir(self):
        self.write("s.kat", UNSUPPORTED)
        r = self.run_katc(["build", "s.kat", "--target", "llvm",
                           "-o", "prog"])
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("E_MAIN", r.stderr)
        self.assertIn("Ok must be i64/bool/f64", r.stderr)
        self.assertFalse(os.path.exists(
            os.path.join(self.dir, "prog")))

    def test_unsupported_json(self):
        self.write("s.kat", UNSUPPORTED)
        r = self.run_katc(["build", "s.kat", "--target", "llvm",
                           "-o", "prog", "--json"])
        self.assertNotEqual(r.returncode, 0)
        diag = json.loads(r.stdout)["diagnostics"][0]
        self.assertEqual(diag["code"], "E_MAIN")

    def test_division_by_zero_panics_101(self):
        r = self.build_run(
            "div0.kat",
            "#strict\nfn main() {\n    var z = 0\n"
            "    println(7 / z)\n}\n")
        self.assertEqual(r.returncode, 101)
        self.assertIn(": division by zero", r.stderr)

    def test_gcc_kat_cc_refused_for_llvm(self):
        gcc = shutil.which("gcc")
        if not gcc:
            self.skipTest("gcc not available")
        self.write("hello.kat", HELLO)
        r = self.run_katc(["build", "hello.kat", "--target",
                           "llvm", "-o", "prog"], KAT_CC="gcc")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("E_TOOLCHAIN", r.stderr)
        self.assertIn("needs clang", r.stderr)

    def test_duplicate_emit_llvm_refused(self):
        self.write("hello.kat", HELLO)
        r = self.run_katc(["build", "hello.kat",
                           "--emit-llvm", "a.ll",
                           "--emit-llvm", "b.ll"])
        self.assertEqual(r.returncode, 2)
        self.assertIn("given twice", r.stderr)


    def test_mut_borrow_writes_reach_caller(self):
        # Regression: &mut i64 was passed by value, so bump()
        # mutated a copy and main still printed 41 (silent
        # miscompile -- the worst kind). &scalar is a real
        # pointer now; scoped &mut local + ++ through it too.
        r = self.build_run(
            "borrow.kat",
            "#strict\n"
            "fn bump(n: &mut i64) { n += 1 }\n"
            "fn show(n: &i64) { println(n) }\n"
            "fn main() {\n"
            "    var counter = 41\n"
            "    bump(&mut counter)\n"
            "    show(counter)\n"
            "    { val r: &mut i64 = &mut counter\n"
            "      r += 1\n"
            "      println(r) }\n"
            "    println(counter)\n"
            "}\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "42\n43\n43\n")

    def test_scalar_builtins_and_ifexpr(self):
        r = self.build_run(
            "builtins.kat",
            "#strict\nfn main() {\n"
            "    println(strOf(42))\n"
            "    println(toI64(2.9))\n"
            "    println(toF64(3))\n"
            "    println(sqrt(16.0))\n"
            "    println(min(1, 2))\n"
            "    println(abs(-3))\n"
            "    println(abs(-1.5))\n"
            "    val n = len(\"abcd\")\n"
            "    println(n)\n"
            "    println(if n > 2 { \"big\" } else { \"small\" })\n"
            "}\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout, "42\n2\n3.0\n4.0\n1\n3\n1.5\n4\nbig\n")

    def test_panic_assert_exit_match_c(self):
        r = self.build_run(
            "panic.kat",
            "#strict\nfn main() { panic(\"boom\") }\n")
        self.assertEqual(r.returncode, 101)
        self.assertIn("kat: panic: panic.kat:2: boom", r.stderr)
        r = self.build_run(
            "assert.kat",
            "#strict\nfn main() { assert(false, \"nope\") }\n")
        self.assertEqual(r.returncode, 101)
        self.assertIn("assert.kat:2: assertion failed: nope",
                      r.stderr)
        r = self.build_run(
            "exit.kat",
            "#strict\nfn main() { println(\"before\")\n"
            "    exit(3) }\n")
        self.assertEqual(r.returncode, 3)
        self.assertEqual(r.stdout, "before\n")

    def test_inclusive_range_at_i64_max_terminates(self):
        r = self.build_run(
            "max.kat",
            "#strict\nfn main() {\n"
            "    for i in 9223372036854775806"
            "..=9223372036854775807 { println(i) }\n}\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "9223372036854775806\n9223372036854775807\n")



    def test_structs_methods_nested_equality(self):
        # Slice 2 differential: same output as the C backend
        # for literals, field writes, methods, by-value
        # params/returns, nested structs, deep equality.
        r = self.build_run("structs.kat", """#strict
struct Point { x: i64, y: i64 }
struct Named { name: str, p: Point, ok: bool, w: f64 }
impl Point {
    fn sum(self) -> i64 { return self.x + self.y }
    fn bump(&mut self, d: i64) { self.x += d }
    fn make(x: i64) -> Point { return Point(x, x * 2) }
}
fn dist2(p: &Point) -> i64 { return p.x * p.x + p.y * p.y }
fn shift(p: Point, d: i64) -> Point {
    return Point { x: p.x + d, y: p.y }
}
fn main() {
    var p = Point { x: 3, y: 4 }
    p.x = 6
    p.y += 1
    p.y++
    println(p.sum())
    p.bump(10)
    println(dist2(&p))
    println(dist2(p))
    val q = Point.make(5)
    println(q.x + q.y)
    println(shift(q, 10).x)
    var n = Named { name: "hi", p: Point(1, 2),
                    ok: true, w: 1.5 }
    n.p.x = 42
    n.w += 0.5
    println(n.name)
    println(n.p.x)
    println(n.ok)
    println(n.w)
    println(Point(1, 2) == Point { x: 1, y: 2 })
    val n2 = Named { name: "hi", p: Point(42, 2),
                     ok: true, w: 2.0 }
    println(n == n2)
    println(n != n2)
    var r = if p.x > 0 { Point(7, 8) } else { Point(9, 9) }
    println(r.x + r.y)
    r = Point(0, 0)
    println(r.sum())
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "12\n292\n292\n15\n15\nhi\n42\ntrue\n2.0\n"
            "true\ntrue\nfalse\n15\n0\n")

    def test_struct_places_and_move_self(self):
        r = self.build_run("places.kat", """#strict
struct Point { x: i64, y: i64 }
struct Box { p: Point }
impl Point {
    fn total(move self) -> i64 { return self.x + self.y }
    fn sum(self) -> i64 { return self.x + self.y }
}
fn inc(n: &mut i64) { n += 1 }
fn main() {
    var b = Box { p: Point(1, 2) }
    println(b.p.sum())
    inc(&mut b.p.x)
    println(b.p.x)
    val r: &Point = &b.p
    println(r.y)
    println(Point(3, 4).sum())
    val t = Point(10, 20)
    println(t.total())
    var acc = Point(0, 0)
    for i in 1..=5 {
        acc.x += i
        acc.y += i * 2
    }
    println(acc.sum())
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "3\n2\n2\n7\n30\n45\n")

    def test_generics_core(self):
        # Slice 10: monomorphized like C -- generic fns per
        # type-argument set (transitively), generic structs
        # per instantiation, impl methods, &A returns.
        r = self.build_run("gen.kat", """#strict
struct Pair<A, B> { first: A, second: B }
struct Box<T> { v: T }
impl Pair<A, B> {
    fn swap(self) -> Pair<B, A> {
        return Pair { first: self.second, second: self.first }
    }
    fn firstRef(self) -> &A { return &self.first }
}
fn id<T>(x: T) -> T { return x }
fn twice<T>(x: T) -> T { return id(id(x)) }
fn wrap<T>(x: T) -> Box<T> { return Box { v: x } }
fn main() {
    val p = Pair { first: 1, second: "one" }
    val q = Pair { first: 9, second: true }.swap()
    println("{q.first} {q.second}")
    println(p.firstRef())
    println(twice(41) + 1)
    println(twice("hi"))
    println(wrap(wrap(7)).v.v)
    println(p == Pair { first: 1, second: "one" })
    println(p != Pair { first: 1, second: "x" })
}
""")
        self.assertEqual(
            r.stdout,
            "true 9\n1\n42\nhi\n7\ntrue\ntrue\n")

    def test_generics_containers(self):
        # Generic-struct instantiations inside Vec/Map/Option/
        # enum payload/array, closure consumers over them.
        r = self.build_run("genc.kat", """#strict
struct Pair<A, B> { first: A, second: B }
enum Wrap { P(Pair<i64, str>), None }
fn sumVec<T>(xs: &Vec<T>) -> i64 { return xs.len() }
fn main() {
    var ps: Vec<Pair<i64, str>> = Vec.new()
    ps.push(Pair { first: 2, second: "b" })
    ps.push(Pair { first: 1, second: "a" })
    ps.sortBy(|q| q.first)
    println(ps[0].second)
    println(sumVec(&ps))
    var m: Map<str, Pair<i64, i64>> = Map.new()
    m.set("k", Pair { first: 10, second: 20 })
    println(m.get("k").second)
    val o: Option<Pair<i64, bool>> =
        Some(Pair { first: 3, second: true })
    println(o.unwrap().first)
    val w = Wrap.P(Pair { first: 7, second: "y" })
    match w {
        Wrap.P(q) => println(q.second)
        Wrap.None => println("none")
    }
    val arr: [Pair<i64, i64>; 2] =
        [Pair { first: 1, second: 2 },
         Pair { first: 3, second: 4 }]
    println(arr[1].first + arr[0].second)
}
""")
        self.assertEqual(r.stdout, "a\n2\n20\n3\ny\n5\n")

    def test_generics_trait_bounds(self):
        # T: Show resolves to the concrete Type__method after
        # monomorphization, incl. trait impls on generic
        # structs; Display on scalars is the builtin.
        r = self.build_run("gent.kat", """#strict
struct Pair<A, B> { first: A, second: B }
struct Point { x: i64 }
trait Show { fn show(self) -> str }
impl Show for Point {
    fn show(self) -> str { return "point{self.x}" }
}
impl Show for Pair<A, B> {
    fn show(self) -> str { return "pair!" }
}
fn describe<T: Show>(v: T) -> str { return v.show() }
fn disp<T: Display>(v: T) -> str { return v.display() }
fn main() {
    println(describe(Point { x: 5 }))
    println(describe(Pair { first: 1, second: "x" }))
    println(disp(42))
    println(disp(true))
}
""")
        self.assertEqual(
            r.stdout, "point5\npair!\n42\ntrue\n")

    def test_generics_nonstrict_unused(self):
        # #nonstrict generics + an unused generic fn (emits
        # nothing, like C) + closure inside a generic fn.
        r = self.build_run("genn.kat", """#nonstrict
struct Pair<A, B> { first: A, second: B }
fn id<T>(x: T) -> T { return x }
fn withClosure<T>(x: T) -> T {
    val f = |y: T| y
    return f(x)
}
fn unusedGeneric<T>(x: T) -> T { return x }
fn main() {
    val p = id(Pair { first: 1, second: "x" })
    println("{p.first} {p.second}")
    println(withClosure(42))
    println(withClosure("s"))
}
""")
        self.assertEqual(r.stdout, "1 x\n42\ns\n")

    def test_unused_struct_does_not_block(self):
        # Only used structs get IR type defs, so a declared
        # struct the program never touches is fine.
        r = self.build_run(
            "unused.kat",
            "#strict\nstruct S { xs: Vec<i64> }\n"
            "fn main() { println(1) }\n")
        self.assertEqual(r.stdout, "1\n")

    def test_vec_core(self):
        # Slice 3 differential: same output as C for literal/
        # push/index/assign/foreach/&Vec/len/pop/Vec.new.
        r = self.build_run("vec.kat", """#strict
fn total(xs: &Vec<i64>) -> i64 {
    var s = 0
    for x in xs { s += x }
    return s
}
fn main() {
    var xs: Vec<i64> = [10, 20, 30]
    xs.push(40)
    println(xs.len())
    println(xs[1])
    xs[1] = 99
    xs[0] += 1
    xs[0]++
    println(total(&xs))
    println(total(xs))
    for i, x in xs { println("{i}:{x}") }
    val ys: Vec<str> = ["a", "bb"]
    println(ys[1])
    println(len(xs))
    val empty: Vec<i64> = Vec.new()
    println(empty.len())
    println(empty.isEmpty())
    println(xs.pop())
    println(xs.len())
    println(xs.first())
    println(xs.last())
    println(xs.get(1))
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "4\n20\n181\n181\n0:12\n1:99\n2:30\n3:40\n"
            "bb\n4\n0\ntrue\n40\n3\n12\n30\n99\n")

    def test_vec_structs_nested_fields(self):
        r = self.build_run("vecs.kat", """#strict
struct Point { x: i64, y: i64 }
struct Bag { xs: Vec<i64>, name: str }
impl Bag {
    fn add(&mut self, v: i64) { self.xs.push(v) }
    fn total(self) -> i64 { return self.xs.sum() }
}
fn make() -> Vec<i64> { return [5, 6, 7] }
fn sumFirst(xs: Vec<i64>) -> i64 { return xs[0] + xs.len() }
fn main() {
    var pts: Vec<Point> = [Point(1, 2), Point(3, 4)]
    pts.push(Point(5, 6))
    println(pts[1].x)
    pts[0].x = 99
    println(pts[0].x)
    for p in pts { println(p.x + p.y) }
    val r: &Point = pts.get(1)
    println(r.x)
    var bag = Bag { xs: [1, 2], name: "b" }
    bag.add(3)
    println(bag.total())
    val bag2 = Bag { xs: [1, 2, 3], name: "b" }
    println(bag == bag2)
    val xs = make()
    println(sumFirst(xs))
    var inner: Vec<i64> = [1, 2]
    var ys: Vec<Vec<i64>> = [inner]
    ys.push([3])
    ys[1].push(4)
    println(ys[0][1])
    println(ys[1].len())
    val a: Vec<i64> = [1, 2]
    val b: Vec<i64> = [1, 2]
    println(a == b)
    println(a != b)
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "3\n99\n101\n7\n11\n3\n6\ntrue\n8\n2\n2\n"
            "true\nfalse\n")

    def test_vec_methods_capacity(self):
        r = self.build_run("vecm.kat", """#strict
fn fill(xs: &mut Vec<i64>, n: i64) {
    for i in 0..n { xs.push(i * i) }
}
fn main() {
    var xs: Vec<i64> = Vec.new()
    println(xs.capacity())
    fill(&mut xs, 10)
    println(xs.capacity())
    println(xs.sum())
    println(xs.product() == 0)
    xs.reserve(100)
    println(xs.capacity() >= 110)
    xs.truncate(3)
    xs.shrinkToFit()
    println(xs.capacity())
    xs.swap(0, 2)
    println(xs[0])
    xs.reverse()
    println(xs[0])
    println(xs.contains(1))
    println(xs.indexOf(4))
    println(xs.lastIndexOf(4))
    println(xs.countOf(4))
    xs.insert(1, 15)
    println(xs.remove(0))
    println(xs.swapRemove(0))
    var ys: Vec<i64> = [9]
    xs.extend(ys)
    println(xs.len())
    println(xs[1])
    val zs = xs.clone()
    xs.clear()
    println(zs.len())
    println(xs.isEmpty())
    var ws: Vec<str> = ["pear", "apple", "pear"]
    ws.sort()
    println(ws[0])
    println(ws.join(","))
    println(ws.countOf("pear"))
    var fs: Vec<f64> = [2.5, 1.5]
    fs.sort()
    println(fs[0])
    println(fs.sum())
    var bs: Vec<bool> = [true, false, true]
    bs.sort()
    println(bs[0])
    println(bs.countOf(true))
    var big: Vec<i64> = Vec.new()
    for i in 0..10000 { big.push(i) }
    println(big.sum())
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "0\n16\n285\ntrue\ntrue\n3\n4\n0\ntrue\n2\n"
            "2\n1\n0\n15\n3\n1\n3\ntrue\napple\n"
            "apple,pear,pear\n2\n1.5\n4.0\nfalse\n2\n"
            "49995000\n")

    def test_vec_panics_match_c(self):
        cases = [
            ("var xs: Vec<i64> = [1, 2]\n    println(xs[5])",
             ": index 5 out of bounds for array "
             "of length 2"),
            ("var xs: Vec<i64> = [1, 2]\n    println(xs[-1])",
             ": index -1 out of bounds for array "
             "of length 2"),
            ("var xs: Vec<i64> = Vec.new()\n"
             "    println(xs.pop())",
             "kat: panic: panic.kat:4: pop from empty Vec"),
            ("var xs: Vec<i64> = Vec.new()\n"
             "    println(xs.first())",
             "kat: panic: panic.kat:4: first of empty Vec"),
            ("var xs: Vec<i64> = Vec.new()\n"
             "    println(xs.last())",
             "kat: panic: panic.kat:4: last of empty Vec"),
            ("var xs: Vec<i64> = [1]\n    xs.insert(5, 9)",
             "kat: panic: panic.kat:4: insert index out of bounds for Vec"),
        ]
        for body, msg in cases:
            r = self.build_run(
                "panic.kat",
                "#strict\nfn main() {\n    " + body + "\n}\n")
            self.assertEqual(r.returncode, 101, body)
            self.assertIn(msg, r.stderr)

    def test_vec_unsupported_methods_pointed(self):
        for src in (UNSUPPORTED,):
            self.write("u.kat", src)
            r = self.run_katc(["build", "u.kat", "--target",
                               "llvm", "-o", "prog"])
            self.assertNotEqual(r.returncode, 0, src)
            self.assertIn("E_MAIN", r.stderr)
            self.assertIn("Ok must be i64/bool/f64",
                          r.stderr)

    def test_array_core(self):
        r = self.build_run("arr.kat", """#strict
struct Box { xs: [i64; 2] }
fn take(a: &[i64; 3]) -> i64 { return a[0] }
fn make() -> [i64; 3] { return [4, 5, 6] }
fn bump(a: &mut [i64; 3]) { a[0] += 100 }
fn main() {
    var xs: [i64; 3] = [1, 2, 3]
    xs[1] += 10
    xs[2]++
    println(len(xs))
    println(take(&xs))
    for i, x in xs { println(i + x) }
    val b = Box { xs: [7, 8] }
    println(b.xs[1])
    println(xs == [1, 12, 4])
    println(xs != [1, 12, 4])
    println(make()[2])
    bump(&mut xs)
    println(xs[0])
    var grid: [[i64; 2]; 2] = [[1, 2], [3, 4]]
    grid[1][0] = 30
    println(grid[1][0] + grid[0][1])
    val names: [str; 2] = ["a" + "b", "c"]
    println(names[0])
    println(names == ["ab", "c"])
    val fs: [f64; 2] = [1.0, 2.5]
    println(fs[0] + fs[1])
    for x in make() { println(x) }
    val inferred = [5, 6, 7]
    println(inferred[2] + len(inferred))
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "3\n1\n1\n13\n6\n8\ntrue\nfalse\n6\n101\n32\n"
            "ab\ntrue\n3.5\n4\n5\n6\n10\n")

    def test_array_nested_aggregates(self):
        r = self.build_run("arr2.kat", """#strict
struct P { x: i64, y: i64 }
struct Named { name: str, pts: [i64; 2] }
fn make() -> [i64; 2] { println("made"); return [7, 8] }
fn main() {
    var vs: Vec<[i64; 2]> = [[1, 2], [3, 4]]
    vs.push([5, 6])
    vs[0][1] = 20
    println(vs[0][1] + vs[2][0] + len(vs))
    var ps: [P; 2] = [P { x: 1, y: 2 }, P(3, 4)]
    ps[1].x += 10
    println(ps[0].y + ps[1].x)
    val a: Vec<i64> = [1, 2]
    val b: Vec<i64> = [3]
    var arr: [Vec<i64>; 2] = [a, b]
    arr[0].push(9)
    println(arr[0][2] + len(arr[1]))
    val n1 = Named { name: "x", pts: [1, 2] }
    val n2 = Named { name: "x", pts: [1, 2] }
    println(n1 == n2)
    println(len(make()))
    val xs: [i64; 3] = [10, 20, 30]
    for v in &xs { println(v) }
    val flag = true
    val ys: [bool; 2] = [flag, false]
    println(ys[0] && !ys[1])
    val pick: [i64; 2] = if flag { [1, 2] } else { [3, 4] }
    println(pick[1])
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "28\n15\n10\ntrue\nmade\n2\n10\n20\n30\n"
            "true\n2\n")

    def test_array_panics_match_c(self):
        cases = [
            ("var xs: [i64; 3] = [1, 2, 3]\n"
             "    var i = 0 - 1\n    println(xs[i])",
             ": index -1 out of bounds for array "
             "of length 3"),
            ("var xs: [i64; 3] = [1, 2, 3]\n"
             "    var i = 3\n    xs[i] = 9",
             ": index 3 out of bounds for array "
             "of length 3"),
            ("var xs: [[i64; 2]; 2] = [[1, 2], [3, 4]]\n"
             "    var i = 2\n    println(xs[0][i])",
             ": index 2 out of bounds for array "
             "of length 2"),
        ]
        for body, msg in cases:
            r = self.build_run(
                "apanic.kat",
                "#strict\nfn main() {\n    " + body + "\n}\n")
            self.assertEqual(r.returncode, 101, body)
            self.assertIn(msg, r.stderr)

    def test_array_nonstrict(self):
        r = self.build_run("arrns.kat", """#nonstrict
fn main() {
    var xs: [str; 2] = ["a", "b"]
    xs[1] = xs[0] + "c"
    println(xs[1])
    var total = 0
    for x in [1, 2, 3, 4] { total += x }
    println(total)
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "ac\n10\n")

    def test_array_of_chan_handles(self):
        # Slice 12: [Chan<T>; N] elements are handles.
        r = self.build_run("au.kat", """#strict
fn main() {
    val xs: [Chan<i64>; 1] = [chan<i64>(1)]
    xs[0].send(42)
    println(xs[0].recv())
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "42\n")

    def test_option_result_core(self):
        r = self.build_run("opt.kat", """#strict
fn parseAge(s: str) -> Result<i64, str> {
    if len(s) == 0 { return Err("empty") }
    return Ok(len(s))
}
fn doubleAge(s: str) -> Result<i64, str> {
    val age = parseAge(s)?
    return Ok(age * 2)
}
fn find(xs: &Vec<i64>, want: i64) -> Option<i64> {
    for x in xs {
        if x == want { return Some(x) }
    }
    return None
}
fn main() {
    println(doubleAge("kaity").unwrapOr(-1))
    println(doubleAge("").isErr())
    println(doubleAge("").err().unwrap())
    var xs: Vec<i64> = [10, 20]
    println(find(xs, 20).unwrap())
    println(find(xs, 99).isNone())
    val o: Option<str> = Some("hi")
    println(o.expect("need it"))
    val o2: Option<str> = Some("hi")
    println(o2.okOr("missing").unwrap())
    val n: Option<i64> = None
    println(n.okOr("missing").err().unwrap())
    val d: Option<Option<i64>> = Some(Some(7))
    println(d.flatten().unwrap())
    val e: Option<Option<i64>> = None
    println(e.flatten().isNone())
    val f: Result<Result<i64, str>, str> = Ok(Err("inner"))
    println(f.flatten().err().unwrap())
    val g: Result<i64, str> = Err("disk full")
    println(g.withContext("saving").err().unwrap())
    val h: Result<i64, str> = Ok(11)
    println(h.isOk())
    println(h.ok().unwrap())
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "10\ntrue\nempty\n20\ntrue\nhi\nhi\nmissing\n"
            "7\ntrue\ninner\nsaving: disk full\ntrue\n11\n")

    def test_option_orelse_forms_and_eagerness(self):
        # unwrapOr / plain else fallback are eager in C;
        # expect/okOr/withContext args and err-binding forms
        # are lazy. Side-effect order must match C exactly.
        r = self.build_run("orelse.kat", """#strict
fn side(n: i64) -> i64 { println("side {n}"); return n }
fn sideStr(s: str) -> str { println("side {s}"); return s }
fn get(n: i64) -> Option<i64> {
    if n > 0 { return Some(n) }
    return None
}
fn run() -> Option<i64> {
    val a = get(3) else fail "missing"
    println(a)
    val b: Option<i64> = None
    val c = b else {
        println("diverging")
        return None
    }
    println(c)
    return Some(c)
}
fn runR(n: i64) -> Result<i64, str> {
    val a = get(n) else fail "missing {n}"
    return Ok(a)
}
fn main() {
    val a: Option<i64> = Some(1)
    println(a.unwrapOr(side(9)))
    println(a else side(8))
    println(a.expect(sideStr("exp")))
    println(a.okOr(sideStr("okor")).unwrap())
    val b: Result<i64, str> = Ok(3)
    println(b.withContext(sideStr("ctx")).unwrap())
    val e: Result<i64, str> = Err("disk")
    println(e else err -> len(err))
    val b2: Result<i64, str> = Ok(3)
    println(b2 else err -> len(err))
    val n: Option<i64> = None
    println(n else err -> len(err))
    val e2: Result<i64, str> = Err("disk")
    val v = e2 else err -> {
        println("handling {err}")
        len(err) * 10
    }
    println(v)
    println(run().isNone())
    println(runR(0).err().unwrap())
    println(runR(4).unwrap())
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "side 9\n1\nside 8\n1\n1\n1\n3\n4\n3\n4\n"
            "handling disk\n40\n3\ndiverging\ntrue\n"
            "missing 0\n4\n")

    def test_option_eq_order_print(self):
        r = self.build_run("opteq.kat", """#strict
struct P { x: i64 }
fn main() {
    val a: Option<i64> = Some(1)
    val b: Option<i64> = Some(2)
    val c: Option<i64> = None
    println(a < b)
    println(b < c)
    println(c == c)
    println(a == b)
    println(a != c)
    val r1: Result<i64, str> = Ok(1)
    val r2: Result<i64, str> = Err("a")
    println(r1 < r2)
    println(r2 == r2)
    println(a)
    println(c)
    println(r1)
    println(r2)
    val s: Option<str> = Some("hi")
    println(s)
    println("val={a}")
    val n: Option<Option<i64>> = Some(None)
    println(n)
    val p: Option<P> = Some(P(1))
    println(p)
    val f: Option<f64> = Some(1.5)
    println(f)
    println(strOf(b))
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "true\ntrue\ntrue\nfalse\ntrue\ntrue\ntrue\n"
            "Some(1)\nNone\nOk(1)\nErr(\"a\")\n"
            "Some(\"hi\")\nval=Some(1)\nSome(None)\n"
            "Some(P { x: 1 })\nSome(1.5)\nSome(2)\n")

    def test_option_aggregates_and_vec_min_max(self):
        r = self.build_run("optagg.kat", """#strict
struct Box { v: Option<i64>, r: Result<str, str> }
fn setIt(o: &mut Option<i64>) { o = Some(99) }
fn show(o: &Option<i64>) -> i64 { return o.unwrapOr(-1) }
fn main() {
    var b = Box(None, Err("no"))
    println(b.v.isNone())
    println(b.r.err().unwrap())
    b.v = Some(4)
    println(show(b.v))
    var o: Option<i64> = None
    setIt(&mut o)
    println(o.unwrap())
    var xs: Vec<Option<i64>> = [Some(1), None, Some(3)]
    for x in xs { println(x.unwrapOr(0)) }
    xs.push(Some(4))
    println(xs[3].unwrap())
    println(xs == xs)
    var arr: [Option<i64>; 2] = [Some(5), None]
    println(arr[0].unwrap())
    println(arr == arr)
    var vs: Vec<i64> = [3, 1, 2]
    println(vs.min().unwrap())
    println(vs.max().unwrap())
    var empty: Vec<i64> = Vec.new()
    println(empty.min().isNone())
    var ss: Vec<str> = ["pear", "apple"]
    println(ss.min().unwrap())
    println(ss.max().unwrap())
    var fs: Vec<f64> = [2.0, 0.0 / 0.0, 1.0]
    println(fs.min().unwrapOr(-9.0))
    var gs: Vec<f64> = [0.0 / 0.0, 2.0]
    println(gs.min().unwrapOr(-9.0))
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "true\nno\n4\n99\n1\n0\n3\n4\ntrue\n5\ntrue\n"
            "1\n3\ntrue\napple\npear\n1.0\nnan\n")

    def test_option_panics_match_c(self):
        cases = [
            ("val o: Option<i64> = None\n"
             "    println(o.unwrap())", "unwrap of None"),
            ("val r: Result<i64, str> = Err(\"x\")\n"
             "    println(r.unwrap())", "unwrap of Err"),
            ("val o: Option<i64> = None\n"
             "    println(o.expect(\"nope\"))", "nope"),
        ]
        for body, msg in cases:
            r = self.build_run(
                "optpanic.kat",
                "#strict\nfn main() {\n    " + body + "\n}\n")
            self.assertEqual(r.returncode, 101, body)
            self.assertIn(": " + msg, r.stderr)

    def test_option_nonstrict_and_unsupported(self):
        r = self.build_run("optns.kat", """#nonstrict
fn main() {
    val o: Option<str> = Some("hi" + "!")
    println(o.unwrap())
    var xs: Vec<Option<i64>> = [Some(1), None]
    xs.push(Some(2))
    println(xs[2].unwrap())
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "hi!\n2\n")
        # Still pointed E_MAIN, never wrong IR (UNSUPPORTED).
        self.write("gen.kat", UNSUPPORTED)
        r = self.run_katc(["build", "gen.kat", "--target",
                           "llvm", "-o", "prog"])
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("E_MAIN", r.stderr)
        self.assertIn("Ok must be i64/bool/f64", r.stderr)

    def test_map_core(self):
        r = self.build_run("map.kat", """#strict
fn main() {
    var m: Map<str, i64> = Map.new()
    println(m.isEmpty())
    m.set("hp", 100)
    m["mp"] = 50
    m.set("hp", 120)
    println(m.get("hp"))
    println(m["mp"])
    println(m.has("mp"))
    println(m.getOr("sp", 7))
    println(m.len())
    println(len(m))
    var ks = m.keys()
    ks.sort()
    for k in ks { println(k) }
    var vs = m.values()
    vs.sort()
    for v in vs { println(v) }
    println(m.remove("mp"))
    println(m.remove("mp"))
    var c = m.clone()
    c.set("hp", 1)
    println(m.get("hp"))
    println(c.get("hp"))
    var n: Map<str, i64> = Map.new()
    n.set("sp", 9)
    n.set("hp", 2)
    m.extend(n)
    println(m.len())
    println(m.get("hp"))
    println(m.get("sp"))
    m.clear()
    println(m.isEmpty())
    println(m.getOr("hp", 3))
    var b: Map<bool, str> = Map.new()
    b.set(true, "yes")
    b[false] = "no"
    println(b.get(true))
    println(b[false])
    var g = mapNew<i64, str>()
    g.set(-1, "neg")
    println(g.get(-1))
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "true\n120\n50\ntrue\n7\n2\n2\nhp\nmp\n50\n120\n"
            "true\nfalse\n120\n1\n2\n2\n9\ntrue\n3\n"
            "yes\nno\nneg\n")

    def test_map_growth_tombstones_slot_order(self):
        # Growth (cap 16 doubling at load > 0.7), tombstone
        # reuse after remove, and hash-slot order must match
        # the C table exactly (same FNV-1a/splitmix64 hash).
        r = self.build_run("mapgrow.kat", """#strict
fn main() {
    var m: Map<i64, i64> = Map.new()
    for i in 0..5000 { m.set(i * 37 % 10007, i) }
    println(m.len())
    var sum = 0
    for i in 0..5000 {
        val k = i * 37 % 10007
        if m.has(k) { sum += m.get(k) }
    }
    println(sum)
    for i in 0..2500 { m.remove(i * 37 % 10007) }
    println(m.len())
    for i in 2500..5000 { m.set(i * 37 % 10007, i + 1) }
    println(m.len())
    println(m.get(2500 * 37 % 10007))
    var s: Map<str, i64> = Map.new()
    for i in 0..50 { s.set("k{i}", i) }
    var ks = s.keys()
    for k in ks { print("{k} ") }
    println("")
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "5000\n12497500\n2500\n2500\n2501\n"
            "k8 k10 k31 k49 k47 k20 k27 k5 k0 k32 k15 k12 k39 "
            "k42 k45 k22 k29 k3 k37 k9 k17 k30 k19 k40 k21 k24 "
            "k6 k1 k35 k14 k11 k38 k48 k43 k46 k23 k26 k4 k36 "
            "k33 k16 k13 k18 k41 k44 k25 k28 k7 k2 k34 \n")

    def test_map_aggregates_and_views(self):
        r = self.build_run("mapagg.kat", """#strict
struct P { x: i64, name: str }
struct Box { m: Map<str, i64>, tag: i64 }
fn show(p: &P) { println("{p.name}={p.x}") }
fn idp(p: &P) -> &P { return p }
fn total(m: &Map<str, i64>) -> i64 {
    var s = 0
    var ks = m.keys()
    for k in ks { s += m.get(k) }
    return s
}
fn bump(m: &mut Map<str, i64>, k: str) {
    val cur = m.getOr(k, 0)
    m.set(k, cur + 1)
}
fn make() -> Map<str, i64> {
    var m: Map<str, i64> = Map.new()
    m.set("x", 5)
    return m
}
fn main() {
    var m: Map<str, P> = Map.new()
    m.set("a", P(1, "one"))
    m.set("b", P(2, "two"))
    println(m.get("a").x)
    println(m["b"].name)
    show(m.get("b"))
    println(idp(m.get("a")).x)
    var r: &P = m.get("a")
    r = m.get("b")
    println(r.x)
    val fb = P(99, "fb")
    println(m.getOr("zz", &fb).x)
    var v: Map<str, Vec<i64>> = Map.new()
    v.set("xs", [1, 2, 3])
    println(v.get("xs").len())
    println(v["xs"][1])
    var outer: Map<str, Map<i64, str>> = Map.new()
    var inner: Map<i64, str> = Map.new()
    inner.set(1, "one")
    outer.set("a", inner)
    println(outer.get("a").get(1))
    println(outer["a"][1])
    var bx = Box(Map.new(), 7)
    bx.m.set("hp", 100)
    bx.m["mp"] = 50
    println(total(bx.m))
    bump(&mut bx.m, "hp")
    println(bx.m.get("hp"))
    var xs: Vec<Map<str, i64>> = [make(), make()]
    xs[0].set("y", 3)
    println(xs[0].len())
    println(xs[1].get("x"))
    var o: Option<Map<str, i64>> = Some(make())
    println(o.unwrap().get("x"))
    println(make().get("x"))
    println(bx.tag)
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "1\ntwo\ntwo=2\n1\n2\n99\n3\n2\none\none\n150\n"
            "101\n2\n5\n5\n5\n7\n")

    def test_map_panics_match_c(self):
        cases = [
            "var m: Map<str, i64> = Map.new()\n"
            "    println(m.get(\"zz\"))",
            "var m: Map<i64, i64> = Map.new()\n"
            "    println(m[42])",
        ]
        for body in cases:
            r = self.build_run(
                "mappanic.kat",
                "#strict\nfn main() {\n    " + body + "\n}\n")
            self.assertEqual(r.returncode, 101, body)
            self.assertIn("Map key not found",
                          r.stderr)

    def test_map_nonstrict_and_unsupported(self):
        r = self.build_run("mapns.kat", """#nonstrict
fn main() {
    var m: Map<str, i64> = Map.new()
    m.set("a", 1)
    var alias = m
    alias.set("b", 2)
    println(m.len())
    println(m.get("b"))
    for i in 0..100 { m.set("k{i}", i) }
    println(m.len())
    println(m.get("k99"))
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "1\n2\n101\n99\n")
        # Still pointed (see UNSUPPORTED).
        self.write("chan.kat", UNSUPPORTED)
        r = self.run_katc(["build", "chan.kat",
                           "--target", "llvm", "-o", "prog"])
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("E_MAIN", r.stderr)
        self.assertIn("Ok must be i64/bool/f64", r.stderr)

    def test_map_index_place_default_backend(self):
        # Regression (found by LLVM differential testing): the
        # C backend emitted invalid C for places through a Map
        # index (m["xs"][1], m["a"].x = v, n["xs"].push(..))
        # and crashed on Option<Map<...>> eq helpers.
        self.write("mapplace.kat", """#strict
struct P { x: i64 }
fn main() {
    var m: Map<str, P> = Map.new()
    m.set("a", P(1))
    m["a"].x = 10
    println(m.get("a").x)
    var n: Map<str, Vec<i64>> = Map.new()
    n.set("xs", [1, 2])
    n["xs"].push(3)
    println(n["xs"][2])
    println(n["xs"].len())
    var o: Option<Map<str, i64>> = None
    println(o.isNone())
}
""")
        r = self.run_katc(["build", "mapplace.kat",
                           "-o", "prog"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = subprocess.run(
            [os.path.join(self.dir, "prog")],
            capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout, "10\n3\n3\ntrue\n")



    def test_enum_core(self):
        # Slice 7: unit enums are a bare i64 tag, payload
        # enums {i64, slots}; construction, match stmt/expr
        # with bindings + or-patterns, eq/ordering, printing.
        r = self.build_run("enums.kat", """#strict
enum Color { Red, Green, Blue }
enum Shape { Circle(f64), Rect(f64), None }
fn next(c: Color) -> Color {
    return match c {
        Color.Red => Color.Green,
        Color.Green => Color.Blue,
        Color.Blue => Color.Red,
    }
}
fn area(s: &Shape) -> f64 {
    return match s {
        Shape.Circle(r) => 3.0 * r * r,
        Shape.Rect(w) => w * w,
        Shape.None => 0.0,
    }
}
fn main() {
    var c: Color = Color.Red
    for _i in 0..4 {
        println("{c} -> {next(c)}")
        c = next(c)
    }
    println(Color.Red < Color.Blue)
    println(Color.Green == Color.Green)
    match c {
        Color.Red | Color.Green => println("warm or go")
        Color.Blue => println("cool")
    }
    val shape: Shape = Shape.Circle(2.0)
    println("{shape} area={area(&shape)}")
    println(Shape.None)
    println(Shape.Circle(1.0) < Shape.Circle(2.0))
    println(Shape.None > Shape.Rect(0.0))
    println(strOf(Shape.Rect(1.5)))
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "Red -> Green\nGreen -> Blue\nBlue -> Red\n"
            "Red -> Green\ntrue\ntrue\nwarm or go\n"
            "Circle(2.0) area=12.0\nNone\ntrue\ntrue\n"
            "Rect(1.5)\n")

    def test_match_forms(self):
        # i64/bool/str patterns, scrutinee once + not moved,
        # break/continue/return through arms, nested match,
        # match expression in arithmetic.
        r = self.build_run("match.kat", """#strict
fn side() -> i64 { println("side"); return 7; }
fn classify(n: i64) -> str {
    match n {
        0 => return "zero";
        1 | 2 => return "small";
        _ => return "big";
    }
}
fn main() {
    match side() {
        7 => println("seven");
        _ => println("other");
    }
    var cmd: str = "go"
    match cmd {
        "stop" => println("halt");
        "go" | "run" => println("moving");
        _ => println("?");
    }
    println(cmd)
    match true { true => println("yes"); false => println("no"); }
    match -5 { -5 => println("neg"); _ => println("other"); }
    println(classify(0))
    println(classify(2))
    println(classify(9))
    for i in 0..6 {
        match i {
            2 => continue;
            4 => break;
            _ => println(i);
        }
    }
    var total: i64 = 0
    for i in 0..4 {
        total = total + match i { 0 => 10, 1 => 20, _ => 1, }
    }
    println(total)
    val nested = match 1 {
        1 => match 2 { 2 => "one-two", _ => "one-?", },
        _ => "other",
    }
    println(nested)
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "side\nseven\nmoving\ngo\nyes\nneg\nzero\n"
            "small\nbig\n0\n1\n3\n32\none-two\n")

    def test_enum_aggregates_and_views(self):
        # Nested enums, enum struct fields, Vec<Enum>,
        # Option<Enum>, Map values (copy + owned view),
        # contextual bare variant, impl methods, owned
        # payload binding reading in place, &T in value
        # position dereferences like C.
        r = self.build_run("enumagg.kat", """#strict
enum Color { Red, Green, Blue }
enum Shape { Circle(f64), None }
enum Msg { Text(str), Code(i64), Empty }
enum Wrap { Inner(Shape), Tag(Color), Blank }
struct Holder { s: Shape, c: Color }
struct Box { v: i64 }
impl Color {
    fn label(self) -> str {
        return match self {
            Color.Red => "red",
            Color.Green => "green",
            Color.Blue => "blue",
        }
    }
}
fn peek(b: &Box) -> &i64 { return &b.v; }
fn main() {
    println(Wrap.Inner(Shape.Circle(2.0)))
    println(Wrap.Tag(Color.Green))
    println(Wrap.Inner(Shape.Circle(1.0)) ==
            Wrap.Inner(Shape.Circle(1.0)))
    println(Msg.Text("x" + "y") == Msg.Text("xy"))
    println(Msg.Code(3) == Msg.Text("zzz"))
    println(Msg.Empty == Msg.Text("zzz"))
    println(Msg.Text("a") < Msg.Code(0))
    val h = Holder { s: Shape.Circle(3.0), c: Color.Blue }
    println(h.s)
    println(h.c.label())
    var cols: Vec<Color> = Vec.new()
    cols.push(Green)
    cols.push(Color.Red)
    println(cols[0])
    println(cols[1] == Color.Red)
    val o: Option<Shape> = Some(Shape.Circle(5.0))
    println(o)
    println(o == Some(Shape.Circle(5.0)))
    var m: Map<str, Color> = Map.new()
    m.set("a", Color.Green)
    println(m.get("a"))
    var m2: Map<str, Msg> = Map.new()
    m2.set("k", Msg.Text("owned"))
    println(m2.get("k"))
    println(m2.get("k") == Msg.Text("owned"))
    var msg: Msg = Msg.Text("hi")
    match msg {
        Msg.Text(t) => println(t + "?");
        Msg.Code(n) => println(n);
        Msg.Empty => println("e");
    }
    println(msg)
    val b = Box { v: 9 }
    println(peek(&b) + 1)
    val arr: [Color; 2] = [Color.Red, Color.Blue]
    println(arr[1])
    println(arr == arr)
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "Inner(Circle(2.0))\nTag(Green)\ntrue\ntrue\nfalse\n"
            "false\ntrue\nCircle(3.0)\nblue\nGreen\ntrue\n"
            "Some(Circle(5.0))\ntrue\nGreen\n"
            "Text(\"owned\")\ntrue\nhi?\nText(\"hi\")\n"
            "10\nBlue\ntrue\n")

    def test_extern_ffi(self):
        # Extern fns declare + call the C symbol (alias too);
        # symbols the runtime already declares (puts/strlen)
        # convert through that declaration. Was a silent
        # stub returning 0 before slice 7 differential.
        r = self.build_run("ffi.kat", """#strict
extern fn puts(s: &str) -> i64
extern fn strlen(s: &str) -> i64
extern fn c_sqrt(x: f64) -> f64 = "sqrt"
extern fn getpid() -> i64
fn main() {
    val hello: str = "hello from libc puts, via Kat FFI"
    val _r: i64 = puts(&hello)
    val msg: str = "kat-ffi"
    println("strlen(kat-ffi) = {strlen(&msg)}")
    println("sqrt(144) = {c_sqrt(144.0)}")
    println("getpid() > 0 = {getpid() > 0}")
}
""", "--link", "m")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "hello from libc puts, via Kat FFI\n"
            "strlen(kat-ffi) = 7\nsqrt(144) = 12.0\n"
            "getpid() > 0 = true\n")

    def test_enum_nonstrict_and_unsupported(self):
        r = self.build_run("enumns.kat", """#nonstrict
enum Shape { Circle(f64), None }
fn main() {
    var s: Shape = Shape.Circle(1.0)
    var alias = s
    s = Shape.None
    println(alias)
    println(s)
    var acc: i64 = 0
    for i in 0..100 {
        val sh = match i % 2 {
            0 => Shape.Circle(1.0), _ => Shape.None, }
        acc = acc + match sh {
            Shape.Circle(_r) => 1, Shape.None => 2, }
    }
    println(acc)
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "Circle(1.0)\nNone\n150\n")
        # Closures landed in slice 9.
        r = self.build_run("closure.kat", """#strict
fn main() {
    val f = |x: i64| x + 1
    println(f(41))
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "42\n")

    def test_defer_core(self):
        # Slice 8: LIFO at scope exit, return value computed
        # before defers, by-reference reads, shadowing never
        # rebinds a defer's names -- all exactly like C.
        r = self.build_run("defer.kat", """#strict
fn f(n: i64) -> i64 {
    defer println("fn")
    if n > 0 { defer println("inner"); return n * 2 }
    return 0
}
fn g() -> i64 { var x = 10; defer x = 99; return x }
fn main() {
    defer println("a")
    defer println("b")
    println(f(21))
    println(f(0))
    println(g())
    var x = 1
    { defer println(x); x = 2; var x = 99; println(x) }
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "inner\nfn\n42\nfn\n0\n10\n99\n2\nb\na\n")

    def test_defer_loops_and_labeled(self):
        # Per-iteration defers on break/continue/fallthrough;
        # labeled break/continue run every defer jumped over
        # (and continue outer still runs the outer increment).
        r = self.build_run("deferloop.kat", """#strict
fn main() {
    for i in 0..5 {
        defer println(i)
        if i == 1 { continue }
        if i == 3 { break }
        println("body")
    }
    outer: for i in 0..3 {
        defer println("outer {i}")
        for j in 0..3 {
            defer println("inner {i},{j}")
            if j == 1 { continue outer }
            println("{i},{j}")
        }
        println("unreached {i}")
    }
    var found = -1
    search: for i in 0..5 {
        for j in 0..5 {
            defer println("t{j}")
            if i * j == 12 { found = i * 10 + j; break search }
        }
    }
    println(found)
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "body\n0\n1\nbody\n2\n3\n"
            "0,0\ninner 0,0\ninner 0,1\nouter 0\n"
            "1,0\ninner 1,0\ninner 1,1\nouter 1\n"
            "2,0\ninner 2,0\ninner 2,1\nouter 2\n"
            "t0\nt1\nt2\nt3\nt4\nt0\nt1\nt2\nt3\nt4\n"
            "t0\nt1\nt2\nt3\nt4\nt0\nt1\nt2\nt3\nt4\n34\n")

    def test_defer_try_orelse_match(self):
        # Early returns inside ? / else fail run defers too;
        # defer in a match arm runs on arm exit and on return
        # through the arm; defer in an else-block runs at
        # block exit.
        r = self.build_run("defertry.kat", """#strict
enum Color { Red, Green }
fn g(ok: bool) -> Result<i64, str> {
    if ok { return Ok(5) }
    return Err("bad")
}
fn f(ok: bool) -> Result<i64, str> {
    defer println("cleanup")
    val v = g(ok)?
    return Ok(v + 1)
}
fn h() -> Result<i64, str> {
    defer println("h cleanup")
    val v = g(false) else fail "wrapped"
    return Ok(v)
}
fn m(c: Color) -> i64 {
    defer println("fn")
    match c {
        Color.Red => { defer println("red arm"); return 1 },
        Color.Green => println("green"),
    }
    return 2
}
fn main() {
    println(f(true))
    println(f(false))
    println(h())
    println(m(Color.Red))
    println(m(Color.Green))
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "cleanup\nOk(6)\ncleanup\nErr(\"bad\")\n"
            "h cleanup\nErr(\"wrapped\")\n"
            "red arm\nfn\n1\ngreen\nfn\n2\n")

    def test_defer_nonstrict(self):
        r = self.build_run("deferns.kat", """#nonstrict
fn main() {
    var xs: Vec<i64> = [1, 2]
    defer println(xs.len())
    xs.push(3)
    for x in xs { defer println(x); if x == 2 { break } }
    println("body")
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "1\n2\nbody\n3\n")


    def test_closure_core(self):
        # Slice 9: {fn, env} values; literal/block/nested
        # closures, named fns as values, fn(T) -> U in
        # params/returns/struct fields/Vec/Map/Option/array.
        r = self.build_run("clocore.kat", '#strict\nfn apply(f: fn(i64) -> i64, x: i64) -> i64 { return f(x) }\nfn make_adder(n: i64) -> fn(i64) -> i64 { return |x| x + n }\nfn inc(x: i64) -> i64 { return x + 1 }\nstruct Box { f: fn(i64) -> i64 }\nfn main() {\n    println(make_adder(40)(2))\n    println(apply(inc, 41))\n    println(apply(|x| x * 2, 21))\n    val b = Box { f: |x: i64| x + 100 }\n    println(b.f(1))\n    var fs: Vec<fn(i64) -> i64> = Vec.new()\n    fs.push(|x: i64| x + 1)\n    fs.push(inc)\n    for f in fs { println(f(10)) }\n    val o: Option<fn(i64) -> i64> = Some(|x: i64| x * 3)\n    println(o.unwrap()(14))\n    println(o)\n    var m: Map<str, fn(i64) -> i64> = Map.new()\n    m.set("inc", inc)\n    println(m.get("inc")(41))\n    var arr: [fn(i64) -> i64; 2] = [|x: i64| x + 1, |x: i64| x + 2]\n    println(arr[1](40))\n    val nested = |x: i64| |y: i64| x + y\n    println(nested(30)(12))\n    val block = |x: i64| { defer println("defer"); return x * 2 }\n    println(block(21))\n}\n')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "42\n42\n42\n101\n11\n11\n42\nSome(...)\n"
            "42\n42\n42\ndefer\n42\n")

    def test_closure_captures(self):
        # Copy captures snapshot, str borrow-capture holds
        # the pointer, owned borrow-capture aliases the
        # place (push/mutation visible), move capture owns
        # its header, env-slot assignment persists across
        # calls but never writes the original variable.
        r = self.build_run("clocap.kat", '#nonstrict\nstruct P { x: i64 }\nfn main() {\n    var n = 10\n    val f = |x: i64| x + n\n    n = 99\n    println(f(1))\n    var s: str = "a"\n    val g = |x: i64| s\n    s = "b"\n    println(g(0))\n    var xs: Vec<i64> = [1, 2]\n    val h = |x: i64| xs.len() + x\n    xs.push(3)\n    println(h(0))\n    val h2 = move |x: i64| xs.len() + x\n    xs.push(4)\n    println(h2(0))\n    var p = P { x: 1 }\n    val pf = |y: i64| p.x + y\n    p.x = 10\n    println(pf(0))\n    var c = 1\n    val counter = || { c = c + 1; return c }\n    println(counter())\n    println(counter())\n    println(c)\n    var ys: Vec<i64> = [1]\n    val mutf = |x: i64| { ys.push(x); return ys.len() }\n    println(mutf(9))\n    println(ys.len())\n}\n')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout, "11\na\n3\n3\n10\n2\n3\n1\n2\n2\n")

    def test_closure_vec_consumers(self):
        r = self.build_run("clovec.kat", '#strict\nstruct Item { name: str, score: i64 }\nfn main() {\n    var xs: Vec<i64> = [5, 3, 8, 1, 9, 2]\n    println(xs.map(|x| x * 2).fold(0, |a, x| a + x))\n    println(xs.filter(|x| x > 3).len())\n    println(xs.any(|x| x == 8))\n    println(xs.all(|x| x > 0))\n    println(xs.count(|x| x % 2 == 0))\n    println(xs.find(|x| x > 7).unwrapOr(-1))\n    println(xs.rfind(|x| x > 2).unwrapOr(-1))\n    println(xs.position(|x| x == 8).unwrapOr(-1))\n    println(xs.rposition(|x| x > 2).unwrapOr(-1))\n    var sorted: Vec<i64> = [1, 3, 5, 7]\n    println(sorted.partitionPoint(|x| x < 5))\n    println(xs.fold("", |a, x| a + strOf(x)))\n    xs.forEach(|x| { print("{x} ") })\n    println("")\n    println(xs.takeWhile(|x| x > 2).len())\n    println(xs.dropWhile(|x| x > 2)[0])\n    println(xs.sumBy(|x| x * 2))\n    println(xs.productBy(|x| x))\n    println(xs.minBy(|x| 0 - x).unwrapOr(-1))\n    println(xs.maxBy(|x| 0 - x).unwrapOr(-1))\n    var items: Vec<Item> = [Item { name: "b", score: 2 }, Item { name: "a", score: 1 }, Item { name: "c", score: 2 }]\n    items.sortBy(|it| it.score)\n    println(items[0].name + items[1].name + items[2].name)\n    println(items.map(|it| it.score)[2])\n    items.retain(|it| it.score > 1)\n    println(items.len())\n    var empty: Vec<i64> = Vec.new()\n    println(empty.any(|x| true))\n    println(empty.all(|x| false))\n    println(empty.minBy(|x| x).isNone())\n}\n')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "56\n3\ntrue\ntrue\n2\n8\n9\n2\n4\n2\n"
            "538192\n5 3 8 1 9 2 \n3\n1\n56\n2160\n9\n"
            "1\nabc\n2\n2\nfalse\ntrue\ntrue\n")

    def test_closure_option_result_consumers(self):
        r = self.build_run("cloopt.kat", '#strict\nfn main() {\n    val o: Option<i64> = Some(20)\n    val none: Option<i64> = None\n    println(o.map(|x| x + 1))\n    println(none.map(|x| x + 1))\n    println(o.andThen(|x| Some(x * 2)))\n    println(o.filter(|x| x > 100))\n    println(o.isSomeAnd(|x| x == 20))\n    println(none.isSomeAnd(|x| true))\n    println(none.unwrapOrElse(|| 99))\n    println(none.okOrElse(|| "bad"))\n    println(o.inspect(|x| println("see {x}")))\n    val r: Result<i64, str> = Ok(5)\n    val e: Result<i64, str> = Err("nope")\n    println(r.map(|x| x * 10))\n    val e2: Result<i64, str> = Err("nope")\n    println(e2.mapErr(|s| s + "!"))\n    val r2: Result<i64, str> = Ok(5)\n    println(r2.andThen(|x| Ok(x + 1)))\n    println(e.isErrAnd(|s| s == "nope"))\n    val e3: Result<i64, str> = Err("nope")\n    println(e3.unwrapOrElse(|s| len(s)))\n    val e4: Result<i64, str> = Err("nope")\n    println(e4.inspectErr(|s| println("err {s}")))\n    val ov: Option<Vec<i64>> = Some([1, 2])\n    println(ov.map(|v| v.len()))\n    val ov2: Option<Vec<i64>> = Some([1, 2])\n    println(ov2.isSomeAnd(|v| v.len() == 2))\n}\n')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "Some(21)\nNone\nSome(40)\nNone\ntrue\n"
            "false\n99\nErr(\"bad\")\nsee 20\nSome(20)\n"
            "Ok(50)\nErr(\"nope!\")\nOk(6)\ntrue\n4\n"
            "err nope\nErr(\"nope\")\nSome(2)\ntrue\n")

    def test_closure_map_consumers(self):
        r = self.build_run("clomap.kat", '#strict\nfn main() {\n    var m: Map<str, i64> = Map.new()\n    m.set("a", 1)\n    m.set("b", 2)\n    m.set("c", 3)\n    println(m.any(|k, v| v == 2))\n    println(m.all(|k, v| v > 0))\n    println(m.count(|k, v| v > 1))\n    m.forEach(|k, v| { println("{k}={v}") })\n    m.retain(|k, v| v > 1)\n    println(m.len())\n    println(m.has("a"))\n    var n: Map<i64, Vec<i64>> = Map.new()\n    n.set(1, [10, 20])\n    n.set(2, [30])\n    println(n.any(|k, v| v.len() > 1))\n    n.retain(|k, v| v.len() > 1)\n    println(n.len())\n    var empty: Map<str, i64> = Map.new()\n    println(empty.any(|k, v| true))\n    println(empty.all(|k, v| false))\n    println(empty.count(|k, v| true))\n}\n')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "true\ntrue\n2\nc=3\nb=2\na=1\n2\nfalse\n"
            "true\n1\nfalse\ntrue\n0\n")

    def test_closure_panics_and_unsupported(self):
        # Panic inside a consumer closure: exit 101.
        r = self.build_run("clopanic.kat", """#strict
fn main() {
    var xs: Vec<i64> = [1, 0, 2]
    println(xs.map(|x| 10 / x).len())
}
""")
        self.assertEqual(r.returncode, 101, r.stderr)
        self.assertIn("division by zero", r.stderr)
        # Still pointed E_MAIN (UNSUPPORTED, slice 49;
        # gc*/allocLive landed in slice 19).
        for src in (UNSUPPORTED,):
            self.write("u.kat", src)
            r = self.run_katc(["build", "u.kat", "--target",
                               "llvm", "-o", "prog"])
            self.assertNotEqual(r.returncode, 0, src)
            self.assertIn("E_MAIN", r.stderr)
            self.assertIn("Ok must be i64/bool/f64", r.stderr)

    def test_vec_statistics(self):
        # Slice 18: plain + *By statistics (56 ops via
        # @kat_llvm_stat from llvm_stats.c). Expected values
        # are the C backend's; sorted-family *By closures
        # must not run when len/q already yields None.
        r = self.build_run("stats.kat", """#strict
struct P { name: str, score: i64 }
fn main() {
    val xs: Vec<i64> = [5, 1, 4, 2, 3]
    println(xs.avg().unwrapOr(-1.0))
    println(xs.variance().unwrapOr(-1.0))
    println(xs.median().unwrapOr(-1.0))
    println(xs.quantile(0.25).unwrapOr(-1.0))
    println(xs.iqr().unwrapOr(-1.0))
    println(xs.mode().unwrapOr(-1.0))
    println(xs.giniCoefficient().unwrapOr(-1.0))
    println(xs.palmaRatio().unwrapOr(-1.0))
    println(xs.atkinsonIndex().unwrapOr(-1.0))
    println(xs.nonileRatio().unwrapOr(-1.0))
    println(xs.avgBy(|x| x * x).unwrapOr(-1.0))
    println(xs.trimmedMeanBy(0.2, |x| x).unwrapOr(-1.0))
    val ps: Vec<P> = [P { name: "amy", score: 9 },
                      P { name: "bob", score: 3 }]
    println(ps.medianBy(|p| p.score).unwrapOr(-1.0))
    val e: Vec<f64> = Vec.new()
    println(e.avg().isNone())
    println(e.sampleVariance().isNone())
    val calls = atomicI64(0)
    println(e.medianBy(|x| x + calls.add(1) * 0.0).isNone())
    println(xs.quantileBy(2.0, |x| x + calls.add(1)).isNone())
    println(calls.get())
    println(xs.len())
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "3.0\n2.0\n3.0\n2.0\n2.0\n1.0\n0.2666666667\n"
            "1.666666667\n0.06315339223\n3.153846154\n11.0\n"
            "3.0\n6.0\ntrue\ntrue\ntrue\ntrue\n0\n5\n")

    def test_closure_emit_llvm_native_side_output(self):
        # --emit-llvm beside a native build must not disturb
        # C closure codegen (LLVM ids are separate).
        self.write("cloemit.kat", """#strict
fn main() {
    var xs: Vec<i64> = [1, 2, 3]
    println(xs.map(|x| x * 2).fold(0, |a, x| a + x))
}
""")
        r = self.run_katc(["build", "cloemit.kat",
                           "--emit-llvm=cloemit.ll",
                           "-o", "prog"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        ir = pathlib.Path(self.dir, "cloemit.ll").read_text()
        self.assertIn("kat_llvm_closure", ir)
        out = subprocess.run([os.path.join(self.dir, "prog")],
                             capture_output=True, text=True)
        self.assertEqual(out.stdout, "12\n")


    def test_mutex_scoped_locks(self):
        # Slice 11: Mutex<T> handle aliasing, &mut T lending,
        # copy-out under the lock (str deep copy), Vec/struct
        # payloads -- byte-identical to the C backend probe.
        r = self.build_run("mutex.kat", """#strict
struct Counter { n: i64 }
fn bump(m: Mutex<i64>) -> i64 {
    m.lock { data => data += 1 }
    return m.lock { data => data }
}
fn main() {
    val m = mutex<i64>(41)
    println(bump(m))
    val alias = m
    alias.lock { data => data += 8 }
    println(m.lock { data => data })
    val s = mutex<str>("hi")
    s.lock { data => data += "!" }
    val out = s.lock { data => data }
    s.lock { data => data = "changed" }
    println(out)
    val v = mutex<Vec<i64>>([1, 2])
    v.lock { data => data.push(3) }
    println(v.lock { data => data.len() + data[2] })
    val c = mutex<Counter>(Counter { n: 5 })
    c.lock { data => data.n += 2 }
    println(c.lock { data => data.n })
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "42\n50\nhi!\n6\n7\n")

    def test_rwlock_and_atomics(self):
        r = self.build_run("rwatomic.kat", """#strict
fn main() {
    val rw = rwlock<i64>(10)
    println(rw.read { data => data + 1 })
    rw.write { data => data *= 3 }
    println(rw.read { data => data })
    val rws = rwlock<str>("abc")
    println(rws.read { data => len(data) })
    println(rws.read { data => data })
    rws.write { data => data += "d" }
    println(rws.read { data => data })
    val a = atomicI64(10)
    println(a.get())
    println(a.add(5))
    println(a.sub(3))
    println(a.swap(99))
    a.set(7)
    println(a.get())
    val b = atomicBool(false)
    println(b.get())
    println(b.swap(true))
    println(b.get())
    b.set(false)
    println(b.swap(true))
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "11\n30\n3\nabc\nabcd\n10\n15\n12\n12\n7\n"
            "false\nfalse\ntrue\nfalse\n")

    def test_handles_in_aggregates_and_generics(self):
        # Handles as struct fields / Vec / Map values, nested
        # lock (receiver is a &mut Mutex view), generic fn
        # constructing mutex<T>, #nonstrict -- C-identical.
        r = self.build_run("handles.kat", """#nonstrict
struct Box { m: Mutex<i64>, a: AtomicI64 }
fn make<T: Send>(v: T) -> Mutex<T> { return mutex<T>(v) }
fn main() {
    val b = Box { m: mutex<i64>(1), a: atomicI64(2) }
    b.m.lock { data => data += 10 }
    println(b.m.lock { data => data })
    println(b.a.add(3))
    var xs: Vec<AtomicI64> = [atomicI64(1), atomicI64(2)]
    println(xs[1].add(20))
    var mp: Map<str, Mutex<i64>> = Map.new()
    mp.set("k", mutex<i64>(7))
    println(mp.get("k").lock { data => data * 2 })
    val gm = make(33)
    println(gm.lock { data => data })
    val gs = make("hey")
    gs.lock { data => data += "!" }
    println(gs.lock { data => data })
    val outer = mutex<Mutex<i64>>(mutex<i64>(9))
    println(outer.lock { data => data.lock { inner => inner } })
    val f = |x: i64| b.m.lock { data => data + x }
    println(f(100))
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout,
                         "11\n5\n22\n14\n33\nhey!\n9\n111\n")

    def test_mut_str_param_writes_back(self):
        # Regression (slice 11 differential): &mut str was
        # passed by value, so rebinds never reached the
        # caller -- silent miscompile vs C.
        r = self.build_run("mutstr.kat", """#strict
fn shout(s: &mut str) { s += "!" }
fn main() {
    var x = "hi"
    shout(&mut x)
    println(x)
    val f = |s: &mut str| { s += "?" }
    f(&mut x)
    println(x)
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "hi!\nhi!?\n")


    def test_spawn_and_chan_core(self):
        # Slice 12: spawn fn-call/block forms, unbuffered
        # rendezvous, buffered fan-out (joined via recv, sum
        # is deterministic), Chan.new(), close+drain for-in,
        # len/isEmpty/len(chan), handle aliasing. C-identical.
        r = self.build_run("threads.kat", """#strict
fn worker(ch: Chan<i64>, n: i64) { ch.send(n * n) }
fn main() {
    val ch = chan<i64>()
    spawn worker(ch, 7)
    println(ch.recv())
    val results = chan<i64>(16)
    for i in 1..=4 {
        spawn worker(results, i)
    }
    var total = 0
    for i in 0..4 {
        total += results.recv()
    }
    println(total)
    val msgs: Chan<str> = Chan.new()
    spawn {
        msgs.send("hello")
        msgs.send("threads")
        msgs.close()
    }
    for m in msgs {
        println(m)
    }
    val b = chan<i64>(3)
    b.send(1)
    b.send(2)
    println(b.len())
    println(len(b))
    println(b.isEmpty())
    val alias = b
    println(alias.recv())
    b.close()
    b.close()
    println(b.recv())
    println(b.isEmpty())
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "49\n30\nhello\nthreads\n2\n2\nfalse\n1\n2\n"
            "true\n")

    def test_chan_aggregate_payloads(self):
        # Payloads any slice 1-11 type: struct/Vec/Option/
        # enum/closure/Mutex/nested Chan/array/Map/str.
        r = self.build_run("chanagg.kat", """#strict
struct P { n: i64, s: str }
enum Shape { Circle(f64), Unit }
struct Box { c: Chan<i64> }
fn main() {
    val c = chan<P>(2)
    c.send(P { n: 3, s: "x" })
    val p = c.recv()
    println(p.n)
    println(p.s)
    val v = chan<Vec<i64>>(1)
    v.send([1, 2, 3])
    println(v.recv()[2])
    val o = chan<Option<str>>(2)
    o.send(Some("y"))
    o.send(None)
    println(o.recv())
    println(o.recv())
    val e = chan<Shape>(1)
    e.send(Shape.Circle(1.5))
    println(e.recv())
    val f = chan<fn(i64) -> i64>(1)
    f.send(|x: i64| x + 10)
    val g = f.recv()
    println(g(5))
    val m = chan<Mutex<i64>>(1)
    m.send(mutex<i64>(41))
    val mm = m.recv()
    mm.lock { d => d += 1 }
    println(mm.lock { d => d })
    val nested = chan<Chan<i64>>(1)
    val inner = chan<i64>(1)
    inner.send(77)
    nested.send(inner)
    println(nested.recv().recv())
    val arr = chan<[i64; 3]>(1)
    arr.send([4, 5, 6])
    println(arr.recv()[1])
    val box = Box { c: chan<i64>(1) }
    box.c.send(6)
    println(box.c.recv())
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "3\nx\n3\nSome(\"y\")\nNone\nCircle(1.5)\n15\n"
            "42\n77\n5\n6\n")

    def test_select_and_parallel_for(self):
        # select recv/timeout/multi-arm, parallel for over
        # Vec and array literal, index+value chan drain.
        r = self.build_run("selpar.kat", """#strict
fn main() {
    val a = chan<i64>(1)
    val b = chan<str>(1)
    b.send("bee")
    select {
        v = a.recv() => println(v),
        s = b.recv() => println(s),
        _ = timeout(1000) => println("to"),
    }
    val slow = chan<i64>()
    select {
        v = slow.recv() => println(v),
        t = timeout(20) => println(t >= 20),
    }
    var xs: Vec<i64> = [1, 2, 3, 4]
    val out = chan<i64>(8)
    parallel for x in xs {
        out.send(x * x)
    }
    out.close()
    var s = 0
    for i, v in out {
        s += v
    }
    println(s)
    val o2 = chan<str>(4)
    parallel for x in ["a", "bb"] {
        o2.send(x + "!")
    }
    o2.close()
    var n = 0
    for v in o2 {
        n += len(v)
    }
    println(n)
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "bee\ntrue\n30\n5\n")

    def test_chan_panics_match_c(self):
        # Exact C panic text + exit 101 for every channel
        # failure mode.
        cases = [
            ("sendclosed", "val c = chan<i64>(1)\n"
             "    c.close()\n    c.send(1)",
             "send on closed channel"),
            ("recvclosed", "val c = chan<i64>(1)\n"
             "    c.close()\n    println(c.recv())",
             "recv from closed channel"),
            ("negcap", "val c = chan<i64>(0 - 1)\n"
             "    println(c.len())",
             "chan capacity cannot be negative"),
            ("selclosed", "val c = chan<i64>(1)\n"
             "    c.close()\n    select {\n"
             "        v = c.recv() => println(v),\n    }",
             "select: all channels closed"),
        ]
        for name, body, msg in cases:
            r = self.build_run(
                name + ".kat",
                "#strict\nfn main() {\n    " + body + "\n}\n")
            self.assertEqual(r.returncode, 101, name)
            # Slice 66: located, like C.
            line = {"sendclosed": 5, "recvclosed": 5,
                    "negcap": 3, "selclosed": 5}[name]
            self.assertEqual(
                r.stderr,
                f"kat: panic: {name}.kat:{line}: {msg}\n", name)

    def test_threads_nonstrict_and_generics(self):
        # #nonstrict spawn captures + generic relay; strict
        # generic Chan<T> spawn capture (closer), parallel
        # Vec<T> -> Chan<T>, select on Chan<T>. C-identical.
        r = self.build_run("thrgen.kat", """#nonstrict
fn relay<T: Send>(c: Chan<T>, v: T) {
    spawn { c.send(v) }
}
fn main() {
    var x = 1
    val c = chan<i64>(1)
    spawn {
        x = 2
        c.send(x)
    }
    println(c.recv())
    val a = chan<i64>(1)
    relay(a, 42)
    println(a.recv())
    val b = chan<str>(1)
    relay(b, "hi")
    println(b.recv())
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "2\n42\nhi\n")
        r = self.build_run("thrgen2.kat", """#strict
fn closer<T>(c: Chan<T>) {
    spawn { c.close() }
}
fn drain<T: Send>(xs: Vec<T>) -> i64 {
    val out = chan<T>(8)
    parallel for x in xs {
        out.send(x)
    }
    out.close()
    var n = 0
    for v in out {
        n += 1
    }
    return n
}
fn pick<T>(c: Chan<T>) {
    select {
        v = c.recv() => println("got"),
        _ = timeout(1000) => println("to"),
    }
}
fn main() {
    val c = chan<i64>(2)
    c.send(1)
    c.send(2)
    closer(c)
    var s = 0
    for v in c {
        s += v
    }
    println(s)
    var a: Vec<i64> = [1, 2, 3]
    println(drain(a))
    var b: Vec<str> = ["a", "b"]
    println(drain(b))
    val d = chan<str>(1)
    d.send("x")
    pick(d)
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "3\n3\n2\ngot\n")

    def test_parallel_shared_captures(self):
        # Owned Sync captures are shared read-only borrows in
        # parallel for (workers join), incl. a scoped lock
        # closure capturing the same struct -- C-identical.
        r = self.build_run("parshare.kat", """#strict
struct Cfg { weights: Vec<i64>, name: str }
fn main() {
    var cfg = Cfg { weights: [3, 4, 5], name: "w" }
    val total = mutex<i64>(0)
    parallel for x in [0, 1, 2] {
        total.lock { d => d += cfg.weights[x] }
    }
    println(total.lock { d => d })
    cfg.weights.push(6)
    println(cfg.weights.len())
    println(len(cfg.name))
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "12\n4\n1\n")

    def test_threads_emit_and_still_unsupported(self):
        # IR carries the pthread channel runtime; native
        # stdlib beyond slice 1 stays pointed E_TOOLCHAIN
        # naming slices 1-68.
        self.write("thr.kat", """#strict
fn main() {
    val c = chan<i64>(1)
    spawn { c.send(1) }
    println(c.recv())
}
""")
        r = self.run_katc(["build", "thr.kat", "--target",
                           "llvm", "-o", "prog",
                           "--emit-llvm", "thr.ll"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        ir = pathlib.Path(self.dir, "thr.ll").read_text()
        self.assertIn("@kat_llvm_chan_send", ir)
        self.assertIn("@pthread_create", ir)
        self.assertIn("slices 1-68", ir)
        self.write("native.kat", UNSUPPORTED)
        r = self.run_katc(["build", "native.kat", "--target",
                           "llvm", "-o", "prog2"])
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("E_MAIN", r.stderr)
        self.assertIn("Ok must be i64/bool/f64", r.stderr)


    def test_native_core_args_env_file_exec(self):
        # Slice 13: args/env/cwd/pid/osName/exec/file IO/time.
        self.write("nat.kat", """#strict
fn main() {
    println(osName())
    println(argCount())
    println(arg(1))
    println(arg(99) == "")
    val all = args()
    println(all.len())
    println(all.get(1))
    println(envGet("KAT_SLICE13").unwrapOr("none"))
    println(envSet("KAT_SLICE13", "kat42"))
    println(envGet("KAT_SLICE13").unwrapOr("none"))
    println(envGet("KAT_SLICE13_MISSING").isNone())
    println(envHas("KAT_SLICE13"))
    println(len(cwd()) > 0)
    println(pid() > 0)
    println(exec("exit 3"))
    println(exec("kill -TERM $$"))
    println(writeFile("probe.txt", "hello Kat"))
    println(appendFile("probe.txt", "!"))
    println(fileExists("probe.txt"))
    println(readFile("probe.txt"))
    println(readFile("no-such-9.txt") == "")
    println(deleteFile("probe.txt"))
    println(fileExists("probe.txt"))
    println(nowMs() > 0)
    val t0 = monotonicMs()
    sleepMs(15)
    println(monotonicMs() - t0 >= 10)
    println(randomI64(5, 5))
    val r = randomI64(10, 1)
    println(r >= 1 && r <= 10)
}
""")
        r = self.run_katc(["build", "nat.kat", "--target",
                           "llvm", "-o", "prog"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        env = dict(os.environ, TZ="UTC")
        env.pop("KAT_SLICE13", None)
        out = subprocess.run(
            [os.path.join(self.dir, "prog"), "hello"],
            cwd=self.dir, env=env, capture_output=True,
            text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(
            out.stdout,
            "linux\n2\nhello\ntrue\n2\nhello\nnone\ntrue\n"
            "kat42\ntrue\ntrue\ntrue\ntrue\n3\n143\ntrue\n"
            "true\ntrue\nhello Kat!\ntrue\ntrue\nfalse\n"
            "true\ntrue\n5\ntrue\n")

    def test_native_string_helpers(self):
        # Slice 13 string helpers: C kat_os_* semantics incl.
        # UTF-8 snapping, case map, saturating parse, pad,
        # split/join, chr/byteAt/charCount/codepointAt.
        r = self.build_run("strs.kat", """#strict
fn main() {
    println(contains("hello", "ell"))
    println(contains("hello", ""))
    println(startsWith("hi", "hello"))
    println(endsWith("hello", "lo"))
    println(substring("hello", -2, 99))
    println(substring("🎀x🎀y", 1, 6))
    println(toUpper("aBc ÿ α-ρ ς а-я"))
    println(toLower("AbC Ÿ Α-Ρ Σ-Ϋ А-Я"))
    println(trim(" \\t hi \\r\\n"))
    println(indexOf("🎀x", "x"))
    println(indexOf("hello", "z"))
    println(replace("aaa", "aa", "b"))
    println(replace("hello", "", "x"))
    println(repeat("ab", 3))
    println(repeat("ab", -2) == "")
    println(parseI64("  -42xyz"))
    println(parseI64("99999999999999999999999"))
    println(parseI64("-99999999999999999999999"))
    println(parseF64("2.5e2"))
    println(pi() > 3.14 && pi() < 3.15)
    println(padStart("7", 4, "ab"))
    println(padEnd("7", 4, "ab"))
    println(dateStr(0))
    println(timeStr(0))
    println(chr(65) + chr(0x1F380))
    println(chr(0) == "" && chr(0xD800) == "")
    println(byteAt("🎀", 0))
    println(charCount("a🎀b"))
    println(codepointAt("a🎀b", 1))
    println(codepointAt("a🎀b", 2))
    val parts = split("a,,b,c", ",")
    println(parts.len())
    println(join(parts, "-"))
    val chars = split("abc", "")
    println(chars.len())
    println("Hello".toLower())
    println("a,b".split(",").len())
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        # dateStr/timeStr are local time; only shape is pinned
        # here (exact UTC values differentially probed).
        lines = r.stdout.splitlines()
        self.assertEqual(len(lines), 35)
        self.assertEqual(lines[:22], [
            "true", "true", "false", "true", "hello", "x",
            "ABC Ÿ Α-Ρ Σ А-Я", "abc ÿ α-ρ σ-ϋ а-я", "hi",
            "4", "-1", "ba", "hello", "ababab", "true",
            "-42", "9223372036854775807",
            "-9223372036854775808", "250.0", "true",
            "bab7", "7aba"])
        self.assertRegex(lines[22], r"^\d{4}-\d{2}-\d{2}$")
        self.assertRegex(lines[23], r"^\d{2}:\d{2}:\d{2}$")
        self.assertEqual(lines[24:], [
            "A🎀", "true", "240", "3", "127872", "-1", "4",
            "a--b-c", "4", "hello", "2"])

    def test_native_stdin_nonstrict(self):
        self.write("io.kat", """#nonstrict
fn main() {
    val a = readLine()
    println(a)
    val b = input("prompt: ")
    println(b)
    val c = readLine()
    println(len(c))
}
""")
        r = self.run_katc(["build", "io.kat", "--target",
                           "llvm", "-o", "prog"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = subprocess.run(
            [os.path.join(self.dir, "prog")],
            input="first line\r\nsecond\n",
            capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout,
                         "first line\nprompt: second\n0\n")

    def test_alloca_hoist_loop_stack(self):
        # Regression (slice 13): allocas emitted inside loop
        # bodies grew the stack every iteration; raytrace
        # 480x360 aa=2 segfaulted. Allocas hoist to entry.
        self.write("stack.kat", """#strict
struct V { x: f64, y: f64, z: f64 }
fn vec(x: f64) -> V { return V { x: x, y: x, z: x } }
fn add(a: &V, b: &V) -> V { return vec(a.x + b.x) }
fn main() {
    var total = 0.0
    for y in 0..360 {
        for x in 0..480 {
            var color = vec(0.0)
            for s in 0..4 {
                val sample = vec(1.0)
                val other = vec(2.0)
                color = add(color, sample)
                color = add(color, other)
            }
            total += color.x
        }
    }
    println(total)
}
""")
        r = self.run_katc(["build", "stack.kat", "--target",
                           "llvm", "-o", "prog",
                           "--emit-llvm", "stack.ll"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        ir = pathlib.Path(self.dir, "stack.ll").read_text()
        main_ir = ir.split("@kat_fn_main")[1]
        entry, rest = main_ir.split("for.cond", 1)
        self.assertIn("alloca", entry)
        self.assertNotIn("alloca", rest)
        out = subprocess.run(
            [os.path.join(self.dir, "prog")],
            capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout, "2073600.0\n")

    def test_native_emit_and_still_unsupported(self):
        self.write("nat.kat", """#strict
fn main() {
    println(readFile("x.txt"))
    println(argCount())
}
""")
        r = self.run_katc(["build", "nat.kat", "--target",
                           "llvm", "-o", "prog",
                           "--emit-llvm", "nat.ll"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        ir = pathlib.Path(self.dir, "nat.ll").read_text()
        self.assertIn("@kat_llvm_read_file", ir)
        self.assertIn("define i32 @main(i32 %argc, ptr %argv)",
                      ir)
        for src in (UNSUPPORTED,):
            self.write("no.kat", src)
            r = self.run_katc(["build", "no.kat", "--target",
                               "llvm", "-o", "prog2"])
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("E_MAIN", r.stderr)
            self.assertIn("Ok must be i64/bool/f64", r.stderr)


    def test_tcp_loopback_echo(self):
        # Slice 14: listen/port/connect/send/recv/poll/close
        # + fork/waitPid, deterministic via child exit codes.
        r = self.build_run("tcp.kat", """#strict
fn main() {
    val listener = tcpListen(0)
    println(listener >= 0)
    val port = tcpPort(listener)
    println(port > 0)
    val pid = fork()
    if pid == 0 {
        val conn = tcpAccept(listener)
        if tcpRecv(conn, 64) != "ping" { exit(9) }
        if !tcpSend(conn, "pong") { exit(8) }
        tcpClose(conn)
        exit(7)
    }
    val client = tcpConnect("127.0.0.1", port)
    println(client >= 0)
    println(fdNodelay(client))
    println(tcpSend(client, "ping"))
    println(fdPoll(client, -1, 5000))
    println(fdPoll2(client, -1, 1, 0))
    println(tcpRecv(client, 64))
    println(tcpRecv(client, 0) == "")
    tcpClose(client)
    tcpClose(-1)
    println(waitPid(pid))
    tcpClose(listener)
    println(tcpPort(listener))
    println(tcpConnect("127.0.0.1", port))
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "true\ntrue\ntrue\ntrue\ntrue\n1\n17\npong\n"
            "true\n7\n-1\n-1\n")

    def test_buf_zlib_file_and_fd(self):
        # Slice 14: binary buffers, zlib via dlopen, buf file
        # IO, buf over tcp with ack sync, fdNb/fdShutdown.
        r = self.build_run("buf.kat", """#strict
fn main() {
    val b = bufNew(4)
    println(bufCap(b))
    bufSet(b, 0, 65)
    bufSet(b, 1, 300)
    bufSet(b, 99, 1)
    println(bufGet(b, 0))
    println(bufGet(b, 1))
    println(bufGet(b, 99))
    println(bufGet(0, 0))
    println(bufCap(bufNew(0)))
    val src = bufNew(11)
    var i: i64 = 0
    while i < 11 {
        bufSet(src, i, 97 + i)
        i = i + 1
    }
    val comp = bufZlibCompress(src, 11, 6)
    println(comp > 0)
    println(bufGet(comp, 0))
    val decomp = bufZlibDecompress(comp, 0, bufCap(comp), 64)
    println(bufCap(decomp))
    println(bufGet(decomp, 10))
    println(bufZlibDecompress(comp, 0, 2, 64))
    println(bufZlibCompress(0, 1, 6))
    bufFree(b)
    bufFree(0)
    println(bufSaveFile(src, "probe.bin", 5))
    val loaded = bufLoadFile("probe.bin")
    println(bufCap(loaded))
    println(bufGet(loaded, 4))
    println(bufLoadFile("no-such-file-xyz.bin"))
    println(bufSaveFile(0, "x.bin", 1))
    val l2 = tcpListen(0)
    val p2 = tcpPort(l2)
    val pid = fork()
    if pid == 0 {
        val conn = tcpAccept(l2)
        val rb = bufNew(8)
        val n = bufRecv(conn, rb)
        if n != 3 || bufGet(rb, 0) != 200 { exit(9) }
        if !bufSend(conn, rb, n) { exit(8) }
        if tcpRecv(conn, 8) != "k" { exit(5) }
        if bufSendPart(conn, rb, 1, 2) != 2 { exit(7) }
        if bufSendPart(conn, rb, 99, 2) != -1 { exit(6) }
        tcpClose(conn)
        exit(0)
    }
    val c2 = tcpConnect("localhost", p2)
    val sb = bufNew(4)
    bufSet(sb, 0, 200)
    bufSet(sb, 2, 255)
    println(bufSend(c2, sb, 3))
    println(bufSend(c2, 0, 1))
    val rb2 = bufNew(16)
    var got: i64 = 0
    while got < 3 {
        got = got + bufRecv(c2, rb2)
    }
    println(got)
    println(tcpSend(c2, "k"))
    println(fdPoll(c2, -1, 5000))
    println(fdNb(c2, true))
    println(bufRecv(c2, rb2))
    println(fdPoll(c2, -1, 5000))
    println(bufRecv(c2, rb2))
    println(fdNb(c2, false))
    println(fdShutdown(c2, 1))
    tcpClose(c2)
    println(waitPid(pid))
    tcpClose(l2)
    println(bufRecv(c2, 0))
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "4\n65\n44\n0\n0\n4096\ntrue\n120\n11\n107\n"
            "-1\n-1\ntrue\n5\n101\n-1\nfalse\ntrue\nfalse\n"
            "3\ntrue\n1\ntrue\n2\n1\n0\ntrue\ntrue\n0\n-1\n")

    def test_process_and_term(self):
        # Slice 14: spawn/waitPid/killPid/reap/sigIgnore/
        # rssKb + term fallbacks (no tty in the test run).
        r = self.build_run("proc.kat", """#strict
fn main() {
    val sp = spawn("exit 3")
    println(sp > 0)
    println(waitPid(sp))
    println(waitPid(999999))
    val sp2 = spawn("sleep 5")
    println(killPid(sp2, 9))
    println(waitPid(sp2))
    println(killPid(999999, 9))
    println(reap() >= 0)
    sigIgnore(13)
    println(rssKb() > 0)
    println(termCols() > 0)
    println(termRows() > 0)
    println(termKey(0))
    println(termRaw(false))
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "true\n3\n-1\ntrue\n-1\nfalse\ntrue\ntrue\n"
            "true\ntrue\n-1\ntrue\n")

    def test_tcp_emit_and_still_unsupported(self):
        # IR carries the slice-14 runtime; UNSUPPORTED stays
        # pointed E_MAIN (slice 49).
        self.write("net.kat", """#strict
fn main() {
    val l = tcpListen(0)
    println(tcpPort(l) > 0)
    tcpClose(l)
}
""")
        r = self.run_katc(["build", "net.kat", "--target",
                           "llvm", "-o", "prog",
                           "--emit-llvm", "net.ll"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        ir = pathlib.Path(self.dir, "net.ll").read_text()
        self.assertIn("@kat_llvm_tcp_listen", ir)
        self.assertIn("@getaddrinfo", ir)
        self.assertIn("slices 1-68", ir)
        for src in (UNSUPPORTED,):
            self.write("no.kat", src)
            r = self.run_katc(["build", "no.kat", "--target",
                               "llvm", "-o", "prog2"])
            self.assertNotEqual(r.returncode, 0, src)
            self.assertIn("E_MAIN", r.stderr)
            self.assertIn("Ok must be i64/bool/f64", r.stderr)

    def test_gui_headless_and_https_failure(self):
        # Slice 15: gui* headless (no DISPLAY) mirrors C --
        # guiOpen false, size/mouse/event 0, draws no-op;
        # httpsRequest "" on unreachable/bad host.
        self.write("gui.kat", """#strict
fn main() {
    println(guiOpen(320, 200, "probe"))
    println(guiWidth())
    println(guiHeight())
    guiClear(1118484)
    guiRect(1, 2, 30, 40, 16711680)
    guiText(10, 20, "hi", 16777215)
    guiFlush()
    println(guiEvent(10))
    println(guiMouseX())
    println(guiMouseY())
    guiClose()
    println(len(httpsRequest("GET", "127.0.0.1:1", "/",
        "", "")))
    println(len(httpsRequest("GET",
        "no-such-host.invalid", "/", "", "")))
}
""")
        r = self.run_katc(["build", "gui.kat", "--target",
                           "llvm", "-o", "prog",
                           "--emit-llvm", "gui.ll"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        ir = pathlib.Path(self.dir, "gui.ll").read_text()
        self.assertIn("@kat_llvm_gui_open", ir)
        self.assertIn("@kat_llvm_https_request", ir)
        self.assertIn("slices 1-68", ir)
        env = dict(os.environ)
        env.pop("DISPLAY", None)
        out = subprocess.run([os.path.join(self.dir, "prog")],
                             capture_output=True, text=True,
                             env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout,
                         "false\n0\n0\n0\n0\n0\n0\n0\n")

    def test_gui_xvfb_when_available(self):
        # Slice 15 under a real X server: open/draw/expose/
        # close/reopen, C-identical. Skipped without Xvfb.
        xvfb = shutil.which("xvfb-run")
        if not xvfb:
            self.skipTest("xvfb-run not available")
        self.write("ev.kat", """#strict
fn main() {
    println(guiOpen(320, 200, "ev"))
    var i = 0
    var exposed = false
    while i < 30 {
        if guiEvent(100) == 1 { exposed = true }
        i += 1
    }
    println(exposed)
    println(guiWidth())
    println(guiHeight())
    guiClear(0)
    guiRect(0, 0, 10, 10, 16711680)
    guiText(5, 15, "kat", 16777215)
    guiFlush()
    guiClose()
    println(guiOpen(100, 80, "again"))
    println(guiWidth())
    guiClose()
}
""")
        r = self.run_katc(["build", "ev.kat", "--target",
                           "llvm", "-o", "prog"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = subprocess.run(
            [xvfb, "-a", os.path.join(self.dir, "prog")],
            capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout,
                         "true\ntrue\n320\n200\ntrue\n100\n")

    def test_cross_linux_arm64(self):
        # Slice 16: llvm-linux-arm64 stamps the aarch64 triple
        # into the IR; clang compiles it to an ARM64 object.
        # Linking needs an aarch64 sysroot -- without one the
        # failure is pointed E_TOOLCHAIN (sysroot), never ICE,
        # and the --emit-llvm side output still lands.
        if not CLANG:
            self.skipTest("clang not available")
        self.write("cross.kat", """#nonstrict
fn main() {
    var v: Vec<i64> = Vec.new()
    v.push(3)
    v.push(1)
    v.push(2)
    v.sort()
    var m: Map<str, i64> = Map.new()
    m.set("a", v[0] + v[2])
    println(m.getOr("a", 0))
}
""")
        r = self.run_katc(["build", "cross.kat", "--target",
                           "llvm-linux-arm64", "--emit-llvm",
                           "cross.ll", "-o", "cross_arm"])
        ir = pathlib.Path(self.dir, "cross.ll").read_text()
        self.assertIn('target triple = '
                      '"aarch64-unknown-linux-gnu"', ir)
        self.assertIn("slices 1-68", ir)
        obj = subprocess.run(
            [CLANG, "--target=aarch64-unknown-linux-gnu",
             "-O2", "-c", os.path.join(self.dir, "cross.ll"),
             "-o", os.path.join(self.dir, "cross.o")],
            capture_output=True, text=True)
        self.assertEqual(obj.returncode, 0, obj.stderr)
        head = pathlib.Path(self.dir, "cross.o").read_bytes()[:20]
        self.assertEqual(head[:4], b"\x7fELF")
        # e_machine 183 = AArch64, little-endian at offset 18.
        self.assertEqual(head[18], 183)
        if r.returncode != 0:
            self.assertIn("E_TOOLCHAIN", r.stderr)
            self.assertIn("sysroot", r.stderr)
            self.assertNotIn("E_ICE", r.stderr)

    def test_cross_llvm_linux_runs_and_macos_pointed(self):
        if not CLANG:
            self.skipTest("clang not available")
        self.write("hello.kat", HELLO)
        r = self.run_katc(["build", "hello.kat", "--target",
                           "llvm-linux", "-o", "prog"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = subprocess.run([os.path.join(self.dir, "prog")],
                             capture_output=True, text=True)
        self.assertIn("hello Kaity", out.stdout)
        for tgt in ("llvm-macos", "llvm-windows", "llvm-wasm"):
            r = self.run_katc(["build", "hello.kat",
                               "--target", tgt, "-o", "prog2"])
            self.assertNotEqual(r.returncode, 0, tgt)
            self.assertIn("E_TOOLCHAIN", r.stderr)
            self.assertIn("not in the LLVM backend yet",
                          r.stderr)
            self.assertIn("slices 1-68", r.stderr)


    # -- slice 17: fallible fns + Result main ------------------
    def test_fallible_fn_core(self):
        r = self.build_run("bang.kat", """#strict
fn readCfg(ok: bool) -> str ! str {
    if ok { return "cfg" }
    return Err("missing file")
}
fn main() {
    println(readCfg(true) else err -> "fallback {err}")
    println(readCfg(false) else err -> "fallback {err}")
    println(readCfg(true))
    println(readCfg(false))
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout,
                         'cfg\nfallback missing file\n'
                         'Ok("cfg")\nErr("missing file")\n')

    def test_fallible_bare_return_fallthrough_defer(self):
        # Bare return and fallthrough are Ok(zero) like C
        # (zeroinitializer would be Err(zero): tag true = Ok
        # in this backend); defers run on both paths.
        r = self.build_run("bang2.kat", """#strict
fn g(ok: bool) ! Error {
    defer println("deferred")
    if ok { return }
    val v: Option<i64> = None
    val x = v else fail "gone"
    println(x)
}
fn f() -> i64 ! str {
}
fn main() ! Error {
    g(true)?
    println("after")
    println(f())
    g(false)?
    println("unreached")
}
""")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stdout,
                         "deferred\nafter\nOk(0)\ndeferred\n")
        self.assertEqual(r.stderr, "error: gone\n")

    def test_fallible_main_exit_codes(self):
        cases = [
            ("fn main() -> i64 ! str { return 7 }", 7, ""),
            ("fn main() -> bool ! str { return true }", 1, ""),
            ("fn main() -> f64 ! str { return 2.9 }", 2, ""),
            ("fn main() -> i64 ! i64 { return Err(42) }",
             1, "error\n"),
            ('fn main() ! AnyError { return Err("any") }',
             1, "error: any\n"),
            ("fn main() ! Error { }", 0, ""),
        ]
        for i, (src, rc, err) in enumerate(cases):
            r = self.build_run(f"main{i}.kat",
                               "#strict\n" + src + "\n")
            self.assertEqual(r.returncode, rc, (src, r.stderr))
            self.assertEqual(r.stderr, err, src)

    def test_fallible_generic_impl_fnvalue_nonstrict(self):
        # Generic bang fn: wrap_ok/fail_ret must substitute
        # through the clone (the C backend ICE'd on this
        # before slice 17 -- same fix there).
        r = self.build_run("bang3.kat", """#strict
fn ident<T>(x: T) -> T ! str { return x }
struct Cfg { path: str }
impl Cfg {
    fn load(self, ok: bool) -> i64 ! Error {
        if ok { return len(self.path) }
        return Err("cannot load")
    }
}
fn inc(x: i64) -> i64 ! str { return x + 1 }
fn main() ! Error {
    println(ident(41)? + 1)
    println(ident("s")?)
    val c = Cfg("app.toml")
    println(c.load(true)?)
    println(c.load(false) else err -> -1)
    val g = inc
    println(g(5) else err -> -2)
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "42\ns\n8\n-1\n6\n")
        # The C backend runs the generic bang fn too now.
        self.write("bang3.kat", pathlib.Path(
            self.dir, "bang3.kat").read_text())
        r = self.run_katc(["run", "bang3.kat"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "42\ns\n8\n-1\n6\n")
        r = self.build_run("bang4.kat", """#nonstrict
fn load(ok: bool) -> Vec<i64> ! Error {
    if ok { val xs: Vec<i64> = [1, 2, 3]; return xs }
    return Err("nope")
}
fn main() ! Error {
    println(len(load(true)?))
    println(len(load(false) else err -> [9]))
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "3\n1\n")

    def test_fallible_main_aggregate_ok_pointed(self):
        # Slice 49: E_MAIN in the checker, both backends
        # (C99 ICE'd / truncated before, LLVM E_TOOLCHAIN).
        self.write("vecmain.kat", """#strict
fn main() -> Vec<i64> ! str {
    val xs: Vec<i64> = [1, 2]
    return xs
}
""")
        r = self.run_katc(["build", "vecmain.kat", "--target",
                           "llvm", "-o", "prog"])
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("E_MAIN", r.stderr)
        self.assertIn("Ok must be i64/bool/f64", r.stderr)
        self.assertNotIn("E_ICE", r.stderr)

    # -- slice 19: gc*/allocLive (conservative GC) -------------
    def test_gc_reclaims_orphans_keeps_reachable(self):
        # gc.kat shape: kept/aliased/boxed strings survive,
        # orphaned loop strings are reclaimed, a second collect
        # frees ~0, live count drops to a small bound. Counts
        # are LLVM's own (conservative roots, own thresholds);
        # C's differ -- see SPEC slice 19.
        r = self.build_run("gc1.kat", """#nonstrict
struct Box { s: str }
fn main() {
    val keep = "keep-" + strOf(12345)
    val alias = keep
    val box = Box { s: "boxed-" + strOf(999) }
    var s = ""
    for i in 0..200000 {
        s = "item-" + strOf(i) + "-padding-padding-padding"
    }
    println(s)
    println(keep)
    println(alias)
    println(box.s)
    println(gcCollect() > 0)
    println(gcCollect() <= 2)
    println(gcLive() < 100)
    println(gcCollections() > 1)
    println(allocLive() == gcLive())
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "item-199999-padding-padding-padding\n"
            "keep-12345\nkeep-12345\nboxed-999\n"
            "true\ntrue\ntrue\ntrue\ntrue\n")

    def test_gc_heap_to_heap_roots(self):
        # Vec<str>/Map<str,str>/closure-env/mutex payloads are
        # heap-to-heap roots; a Vec alias header keeps the old
        # buffer alive across growth + collection.
        r = self.build_run("gc2.kat", """#nonstrict
fn churn(n: i64) {
    var s = ""
    for i in 0..n { s = "junk-" + strOf(i) + "-xxxxxxxxxx" }
    println(len(s) > 0)
}
fn main() {
    var xs: Vec<str> = Vec.new()
    for i in 0..100 { xs.push("elem-" + strOf(i)) }
    var alias = xs
    for i in 100..300 { xs.push("elem-" + strOf(i)) }
    var m: Map<str, str> = Map.new()
    for i in 0..50 { m.set("k" + strOf(i), "v" + strOf(i * 7)) }
    val held = "held-" + strOf(7)
    val f = move |x: i64| held
    val mx = mutex<str>("locked-" + strOf(9))
    churn(50000)
    println(gcCollect() > 0)
    println(xs[0] + " " + xs[299])
    println(alias[0])
    println(m.get("k49"))
    println(f(0))
    println(mx.lock { data => data })
    println(gcLive() < 1000)
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "true\ntrue\nelem-0 elem-299\nelem-0\nv343\n"
            "held-7\nlocked-9\ntrue\n")

    def test_gc_collections_and_pauses_are_real(self):
        r = self.build_run("gc3.kat", """#nonstrict
fn main() {
    var s = ""
    for i in 0..20000 { s = "x-" + strOf(i) }
    val before = gcCollections()
    println(gcCollect() > 0)
    println(gcCollections() == before + 1)
    println(gcPauseMaxMs() >= gcPauseAvgMs())
    println(gcPauseAvgMs() >= 0.0)
    println(len(s) > 0)
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout,
                         "true\ntrue\ntrue\ntrue\ntrue\n")

    def test_gc_collects_while_spawned_thread_alive(self):
        # Slice 23 stop-the-world: gcCollect reclaims while a
        # spawned thread is blocked in recv, and the string
        # only that thread holds survives the cycle intact.
        # sigIgnore(10) must not disable the stop signal.
        r = self.build_run("gc4.kat", """#nonstrict
fn main() {
    sigIgnore(10)
    val ready = chan<str>(1)
    val wake = chan<str>(1)
    val done = chan<str>(1)
    spawn {
        val held = "held-" + strOf(4242) + "-zzzzzzzz"
        ready.send("ready")
        println(wake.recv())
        println(held)
        done.send("done")
    }
    println(ready.recv())
    var s = ""
    for i in 0..50000 { s = "m-" + strOf(i) + "-yyyyyyyy" }
    println(gcCollect() > 0)
    wake.send("wake-" + s)
    println(done.recv())
    println(gcCollect() >= 0)
    println(gcLive() < 1000)
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "ready\ntrue\nwake-m-49999-yyyyyyyy\n"
            "held-4242-zzzzzzzz\ndone\ntrue\ntrue\n")

    def test_gc_collect_from_spawned_thread(self):
        # The collector can be a spawned thread: it stops the
        # main thread (blocked in recv, holding the only
        # reference to `held`) and scans it. The worker reports
        # through the channel, never println: a worker println
        # after send races main's printlns and made the exact
        # stdout assertion flaky under a loaded gate run
        # (2026-12-23: 1183 tests, this the only failure).
        r = self.build_run("gc4b.kat", """#nonstrict
fn main() {
    val held = "main-held-" + strOf(77)
    val done = chan<i64>(2)
    spawn {
        var s = ""
        for i in 0..50000 { s = "w-" + strOf(i) + "-qqqq" }
        var alive = 0
        if len(s) > 0 { alive = 1 }
        done.send(gcCollect())
        done.send(alive)
    }
    println(done.recv() > 0)
    println(done.recv())
    println(held)
    println(gcLive() < 1000)
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "true\n1\nmain-held-77\ntrue\n")

    def test_gc_stress_with_spawn_churn(self):
        # KAT_GC_STRESS=1 with concurrent allocation: every
        # allocation collects, stopping the other thread;
        # channel payloads and held strings must survive.
        self.write("gc4c.kat", """#nonstrict
fn main() {
    val results = chan<str>(4)
    for w in 0..4 {
        spawn {
            val held = "worker-" + strOf(w) + "-held"
            var s = ""
            for i in 0..2000 { s = "t-" + strOf(i) + held }
            results.send(held + ":" + strOf(len(s) > 0))
        }
    }
    var got: Vec<str> = Vec.new()
    for i in 0..4 { got.push(results.recv()) }
    got.sort()
    for g in got { println(g) }
    println(gcCollections() > 100)
}
""")
        r = self.run_katc(["build", "gc4c.kat", "--target",
                           "llvm", "-o", "prog"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        env = dict(os.environ, KAT_GC_STRESS="1")
        out = subprocess.run([os.path.join(self.dir, "prog")],
                             capture_output=True, text=True,
                             env=env, timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(
            out.stdout,
            "worker-0-held:true\nworker-1-held:true\n"
            "worker-2-held:true\nworker-3-held:true\ntrue\n")

    def test_alloc_live_strict_tracked(self):
        # #strict: allocLive counts tracked unfreed allocations;
        # explicit bufFree untracks one. gc* in #strict stays
        # the checker's E_GC. (Scope-exit drop: slice 20 tests
        # below.)
        r = self.build_run("gc5.kat", """#strict
fn main() {
    println(allocLive())
    var xs: Vec<str> = Vec.new()
    for i in 0..10 { xs.push("s" + strOf(i)) }
    println(allocLive() > 0)
    println(xs[9])
    val b = bufNew(64)
    val with_buf = allocLive()
    bufFree(b)
    println(allocLive() == with_buf - 1)
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "0\ntrue\ns9\ntrue\n")
        self.write("gc6.kat",
                   "#strict\nfn main() { println(gcCollect()) }\n")
        r = self.run_katc(["build", "gc6.kat", "--target",
                           "llvm", "-o", "prog2"])
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("E_GC", r.stderr)

    def test_gc_stress_collect_every_allocation(self):
        # KAT_GC_STRESS=1: collect before every allocation --
        # temporaries/aliasing/heap-to-heap roots must hold.
        self.write("gc7.kat", """#nonstrict
struct Box { s: str }
fn main() {
    val keep = "keep-" + strOf(1)
    var xs: Vec<str> = Vec.new()
    for i in 0..50 { xs.push("e" + strOf(i) + keep) }
    val b = Box { s: "boxed" + keep }
    println(xs[49])
    println(b.s)
    println(keep)
    println(gcCollections() > 100)
}
""")
        r = self.run_katc(["build", "gc7.kat", "--target",
                           "llvm", "-o", "prog"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        env = dict(os.environ, KAT_GC_STRESS="1")
        out = subprocess.run([os.path.join(self.dir, "prog")],
                             capture_output=True, text=True,
                             env=env, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout,
                         "e49keep-1\nboxedkeep-1\nkeep-1\ntrue\n")


    # -- slice 20: #strict drop glue ---------------------------
    def test_drop_scope_param_return_break_conditional(self):
        # Owned locals/params drop at scope exit on every path
        # (fallthrough, return, break, continue); a value moved
        # on one path still drops on the other (live flags).
        # allocLive returns to baseline each time, like C.
        r = self.build_run("drop1.kat", """#strict
fn take(s: str) -> i64 { return s.len() }
fn make(i: i64) -> Vec<str> {
    var xs: Vec<str> = Vec.new()
    xs.push("v" + "1")
    return xs
}
fn main() {
    println(allocLive())
    {
        val xs = make(1)
        println(xs[0])
        println(allocLive() > 0)
    }
    println(allocLive())
    var i = 0
    while i < 4 {
        val s = "s" + "x"
        i += 1
        if i == 2 { continue }
        if i == 3 { break }
        println(take(s))
    }
    println(allocLive())
    var j = 0
    while j < 2 {
        val s = "c" + "x"
        if j == 0 { println(take(s)) } else { println(s) }
        j += 1
    }
    println(allocLive())
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "0\nv1\ntrue\n0\n2\n0\n2\ncx\n0\n")

    def test_drop_aggregates_overwrite_map(self):
        # Recursive glue: struct/Vec/Map/enum/Option/array;
        # assignment overwrite and Map set overwrite drop the
        # old value (and duplicate key), field assign too.
        r = self.build_run("drop2.kat", """#strict
struct P { name: str, tags: Vec<str> }
enum E { A(str), B }
fn main() {
    println(allocLive())
    {
        val p = P { name: "n" + "1",
                    tags: ["t" + "1", "t" + "2"] }
        var m: Map<str, Vec<str>> = Map.new()
        m.set("k" + "1", ["v" + "1"])
        val before = allocLive()
        m.set("k" + "1", ["v" + "2"])
        println(allocLive() == before)
        println(m.get("k1")[0])
        var e = E.A("pay" + "1")
        e = E.B
        var o: Option<str> = Some("o" + "1")
        o = None
        var arr = ["a" + "1", "a" + "2"]
        arr[0] = "z" + "9"
        println(arr[0])
        println(p.tags[1])
    }
    println(allocLive())
    var s = "a" + "1"
    s = "b" + "2"
    s += "c"
    println(s)
    val moved = s
    println(moved)
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "0\ntrue\nv2\nz9\nt2\n0\nb2c\nb2c\n")

    def test_drop_defer_orelse_capture_chan(self):
        # Defer runs before its scope's drops (reads the local);
        # else-err binding drops at the merge unless moved out;
        # move capture transfers ownership to the env; chan
        # foreach payload drops per iteration. #nonstrict: no
        # drop glue, GC still reclaims.
        r = self.build_run("drop3.kat", """#strict
fn maybe(b: bool) -> Result<str, str> {
    if b { return Ok("yes" + "1") }
    return Err("no" + "2")
}
fn main() {
    {
        val d = "def" + "1"
        defer println(d)
        println("body")
    }
    println(allocLive())
    val e1 = maybe(false) else err -> "got:" + err
    println(e1)
    val e2 = maybe(true) else err -> "got:" + err
    println(e2)
    val cap = "cap" + "3"
    val f = move |x: i64| x + cap.len()
    println(f(1))
    val ch: Chan<str> = chan<str>(2)
    ch.send("m" + "1")
    ch.send("m" + "2")
    ch.close()
    for msg in ch { println(msg) }
    println(allocLive() > 0)
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "body\ndef1\n0\ngot:no2\nyes1\n5\nm1\nm2\ntrue\n")
        r = self.build_run("drop4.kat", """#nonstrict
fn main() {
    var xs: Vec<str> = Vec.new()
    for i in 0..20 { xs.push("e" + strOf(i)) }
    println(xs[19])
    val before = allocLive()
    xs = Vec.new()
    gcCollect()
    println(gcLive() < before)
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "e19\ntrue\n")

    # -- slice 21: container-mutation drops --------------------
    def test_drop_container_mutations(self):
        # Vec clear/truncate/set and Map remove/clear drop
        # removed owned elements in #strict; allocLive
        # matches the C backend number for number.
        r = self.build_run("drop5.kat", """#strict
fn main() {
    println(allocLive())
    var v: Vec<str> = [strOf(1), strOf(2), strOf(3)]
    println(allocLive())
    v.clear()
    println(allocLive())
    var w: Vec<str> = [strOf(4), strOf(5), strOf(6)]
    w.truncate(1)
    println(allocLive())
    var m: Map<str, str> = Map.new()
    m.set(strOf(7), strOf(8))
    m.set(strOf(9), strOf(10))
    println(allocLive())
    println(m.remove("7"))
    println(m.remove("nope"))
    println(allocLive())
    m.clear()
    println(allocLive())
    var s: Vec<str> = [strOf(11), strOf(12)]
    s.set(0, strOf(13))
    println(s[0])
    println(allocLive())
    s.truncate(99)
    s.truncate(-1)
    println(s.len())
    println(allocLive())
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "0\n4\n1\n3\n8\ntrue\nfalse\n6\n4\n13\n7\n0\n5\n")

    def test_drop_retain_extend_nested(self):
        # retain drops rejected nested aggregates; extend
        # drops the moved-in source buffer/table only.
        r = self.build_run("drop6.kat", """#strict
fn main() {
    var v: Vec<Vec<str>> = Vec.new()
    v.push([strOf(1)])
    v.push([strOf(2), strOf(3)])
    v.push([strOf(4)])
    println(allocLive())
    v.retain(|x| x.len() > 1)
    println(v.len())
    println(v[0][1])
    println(allocLive())
    var w: Vec<str> = [strOf(5), strOf(6)]
    val u: Vec<str> = [strOf(7)]
    w.extend(u)
    println(w.len())
    println(w[2])
    println(allocLive())
    var m: Map<str, Vec<str>> = Map.new()
    m.set(strOf(8), [strOf(9)])
    m.set(strOf(10), [strOf(11), strOf(12)])
    println(allocLive())
    m.retain(|_k, vv| vv.len() > 1)
    println(m.len())
    println(m.get("10")[0])
    println(allocLive())
    var n2: Map<str, Vec<str>> = Map.new()
    n2.set(strOf(13), [strOf(14)])
    m.extend(n2)
    println(m.len())
    println(allocLive())
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "8\n1\n3\n4\n3\n7\n8\n16\n1\n11\n13\n2\n16\n")

    # -- slice 22: temporary + combinator payload drops -------
    def test_drop_discarded_temporaries(self):
        # Unbound fresh values drop at the statement:
        # exprstmt results, combinator results nobody binds.
        # allocLive matches C number for number.
        r = self.build_run("drop7.kat", """#strict
fn make() -> Vec<str> { return [strOf(1), strOf(2)] }
fn maybe(b: bool) -> Result<str, str> {
    if b { return Ok(strOf(3)) }
    return Err(strOf(4))
}
fn main() {
    println(allocLive())
    make()
    println(allocLive())
    strOf(9)
    println(allocLive())
    val o: Option<str> = Some(strOf(5))
    o.unwrapOr(strOf(6))
    println(allocLive())
    maybe(true).unwrapOr(strOf(7))
    println(allocLive())
    maybe(false).unwrapOr(strOf(8))
    println(allocLive())
    val v: Vec<str> = [strOf(10)]
    v.map(|x| x + "y")
    println(allocLive())
    println(v[0])
    "a" + "b"
    println(allocLive())
    val t = strOf(13)
    t.toUpper()
    println(allocLive())
    println(t)
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "0\n0\n0\n0\n0\n0\n2\n10\n2\n3\n13\n")
        # Enum drop glue with 2+ owned payload variants
        # (switch-case syntax regression).
        r = self.build_run("drop7b.kat", """#strict
enum E { A(str), B(Vec<str>), C }
fn main() {
    println(E.A(strOf(1)))
    println(allocLive())
    val xs: Vec<str> = [strOf(2)]
    println(E.B(xs))
    println(allocLive())
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, 'A("1")\n0\nB(["2"])\n0\n')

    def test_drop_borrowed_temporaries(self):
        # Fresh temps borrowed by println/concat/interp/&T
        # args/while conditions drop at statement end (per
        # iteration for conditions); combinator conversions
        # drop the payload that does not convert.
        r = self.build_run("drop8.kat", """#strict
fn maybe(b: bool) -> Result<str, str> {
    if b { return Ok(strOf(3)) }
    return Err(strOf(4))
}
fn show(s: &str) { println(s) }
fn main() {
    val a = maybe(true).unwrapOr(strOf(7))
    println(a)
    println(allocLive())
    val b = maybe(false).unwrapOr(strOf(8))
    println(b)
    println(allocLive())
    val c = maybe(true).ok()
    println(c.unwrapOr("x"))
    println(allocLive())
    val d = maybe(false).ok()
    println(d.isNone())
    println(allocLive())
    val e = maybe(true).err()
    println(e.isNone())
    println(allocLive())
    println(strOf(20))
    println(strOf(21) + strOf(22))
    show(strOf(23))
    println("{strOf(24)}-{strOf(25)}")
    var i = 0
    while len(strOf(i)) > 0 && i < 3 { i += 1 }
    println(maybe(true).isOk())
    println(Some(strOf(26)))
    println(allocLive())
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "3\n1\n8\n2\n3\n2\ntrue\n2\ntrue\n2\n"
            "20\n2122\n23\n24-25\ntrue\nSome(\"26\")\n2\n")

    def test_drop_temps_abrupt_exits_foreach(self):
        # Temps die on return/break/continue/? paths; a
        # fresh foreach iterable survives continue, drops
        # when the loop ends.
        r = self.build_run("drop9.kat", """#strict
fn maybe(b: bool) -> Result<str, str> {
    if b { return Ok(strOf(3)) }
    return Err(strOf(4))
}
fn early() -> i64 {
    var i = 0
    while i < 10 {
        i += 1
        if len(strOf(i)) > 0 && i == 3 { return i }
    }
    return 0
}
fn tryer(b: bool) -> Result<i64, str> {
    val s = maybe(b)?
    println(s + strOf(9))
    return Ok(s.len())
}
fn makeVec() -> Vec<str> {
    return [strOf(1), strOf(2), strOf(3)]
}
fn main() {
    println(early())
    println(allocLive())
    println(tryer(true).unwrapOr(-1))
    println(tryer(false).unwrapOr(-2))
    println(allocLive())
    for x in makeVec() {
        if x == "2" { continue }
        println(x)
    }
    println(allocLive())
    for x in makeVec() {
        if x == "2" { break }
        println(x)
    }
    println(allocLive())
    var total = 0
    for x in [strOf(40), strOf(41)] { total += x.len() }
    println(total)
    println(allocLive())
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "3\n0\n39\n1\n-2\n0\n1\n3\n0\n1\n0\n"
            "4\n0\n")

    def test_match_temp_scrutinee_drops(self):
        # Fresh scrutinee payloads leaked on LLVM (100/100);
        # C dropped them. Statement + expression forms.
        r = self.build_run("mscrut.kat", """#strict
enum E { A(str), B }
fn make(i: i64) -> E { return E.A("payload string {i} xyz") }
fn main() {
    val base: i64 = allocLive()
    for i in 0..100 {
        match make(i) {
            E.A(_) => println("a")
            E.B => println("b")
        }
    }
    println("stmt delta {allocLive() - base}")
    for i in 0..100 {
        val n = match make(i) {
            E.A(s) => s.len()
            E.B => 0
        }
        if n == 0 { println("zero") }
    }
    println("expr delta {allocLive() - base}")
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("stmt delta 0", r.stdout)
        self.assertIn("expr delta 0", r.stdout)

    # -- slice 24: hash registry ------------------------------
    def test_hash_registry_drop_scale(self):
        # Dropping N live values was O(N^2) with the list
        # registry (60k strings ~5.0s); the hash registry
        # makes it O(N) (~24ms, matching C). Generous ceiling
        # catches the quadratic, not machine noise.
        self.write("hash1.kat", """#strict
fn main() {
    var xs: Vec<str> = Vec.new()
    var i = 0
    while i < 60000 {
        xs.push("item-{i}-padding-padding")
        i += 1
    }
    println(allocLive())
    xs.clear()
    println(allocLive())
    println(xs.len())
}
""")
        r = self.run_katc(["build", "hash1.kat", "--target",
                           "llvm", "-o", "prog"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        t0 = time.perf_counter()
        out = subprocess.run([os.path.join(self.dir, "prog")],
                             capture_output=True, text=True,
                             timeout=60)
        dt = time.perf_counter() - t0
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout, "60001\n1\n0\n")
        self.assertLess(dt, 2.0)

    def test_buf_free_double_and_bogus_noop(self):
        # Registry-lookup free never dereferences the handle:
        # double bufFree and a bogus handle are no-ops (the
        # old magic-word read at p-32 double-freed). Slice 41
        # extended this to every buf* op on both backends;
        # see tests/test_buf_handles.py.
        r = self.build_run("hash2.kat", """#strict
fn main() {
    val b = bufNew(64)
    bufSet(b, 0, 65)
    println(bufGet(b, 0))
    bufFree(b)
    bufFree(b)
    bufFree(12345)
    bufFree(0)
    println("survived")
    println(allocLive())
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "65\nsurvived\n0\n")

    def test_hash_registry_gc_churn_and_regen_check(self):
        # #nonstrict churn across rehash/tombstone cycles:
        # kept strings survive collection, dropped ones are
        # reclaimed, and the embedded GC IR matches llvm_gc.c
        # (regen_llvm_gc.py --check is the staleness guard).
        r = self.build_run("hash3.kat", """#nonstrict
fn main() {
    var keep: Vec<str> = Vec.new()
    for i in 0..2000 { keep.push("keep-{i}") }
    var junk: Vec<str> = Vec.new()
    for i in 0..20000 { junk.push("junk-{i}-padding") }
    val before = gcLive()
    junk.clear()
    val freed = gcCollect()
    println(keep[0])
    println(keep[1999])
    println(freed > 10000)
    println(gcLive() < before)
    for i in 0..20000 { junk.push("again-{i}") }
    println(junk[19999])
    println(keep[1234])
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "keep-0\nkeep-1999\ntrue\ntrue\n"
            "again-19999\nkeep-1234\n")
        chk = subprocess.run(
            [sys.executable, str(ROOT / "regen_llvm_gc.py"),
             "--check"], capture_output=True, text=True)
        self.assertEqual(chk.returncode, 0,
                         chk.stdout + chk.stderr)


    def test_swap_places_slice27(self):
        # swap(a, b) on every place kind: locals (scalar, owned
        # str, struct), struct field, Vec/array/Map index, and
        # &mut params writing through. Byte-identical to C99,
        # allocLive included (values move, drop flags stay).
        r = self.build_run("swap.kat", """#strict
struct Bag { name: str, n: i64 }
fn swapThrough(a: &mut str, b: &mut i64, c: &mut i64) {
    var local = "tmp" + strOf(1)
    swap(a, local)
    swap(b, c)
    println(local)
}
fn main() {
    var x = 1
    var y = 2
    swap(x, y)
    swap(x, x)
    println("{x} {y}")
    var s = "aa" + strOf(1)
    var t = "bb" + strOf(2)
    swap(s, t)
    println("{s} {t}")
    var p = Bag { name: "p" + strOf(1), n: 10 }
    var q = Bag { name: "q" + strOf(2), n: 20 }
    swap(p, q)
    swap(p.n, q.n)
    println("{p.name} {p.n} {q.name} {q.n}")
    var xs: Vec<str> = Vec.new()
    xs.push("v" + strOf(0))
    xs.push("v" + strOf(1))
    xs.push("v" + strOf(2))
    swap(xs[0], xs[2])
    println("{xs[0]} {xs[1]} {xs[2]}")
    var arr: [i64; 3] = [7, 8, 9]
    swap(arr[0], arr[2])
    println("{arr[0]} {arr[1]} {arr[2]}")
    var m: Map<str, i64> = Map.new()
    m.set("a", 1)
    m.set("b", 2)
    swap(m["a"], m["b"])
    val ma = m["a"]
    val mb = m["b"]
    println("{ma} {mb}")
    var u = "uu" + strOf(3)
    var i1 = 100
    var i2 = 200
    swapThrough(&mut u, &mut i1, &mut i2)
    println("{u} {i1} {i2}")
    println(allocLive())
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "2 1\nbb2 aa1\nq2 10 p1 20\nv2 v1 v0\n9 8 7\n"
            "2 1\nuu3\ntmp1 200 100\n10\n")

    def test_fresh_place_temps_slice28(self):
        # Slice 28: indexing into a fresh Vec/Map temp,
        # len(make()), join(split(...)) and fresh method
        # receivers leaked ~1 allocation per iteration on
        # both backends; allocLive must stay flat and the
        # output byte-identical C vs LLVM.
        src = """#strict
fn make() -> Vec<str> { var v: Vec<str> = Vec.new(); v.push("hello-padding-string"); v.push("other-padding-string"); return v }
fn makeMap() -> Map<str, str> { var m: Map<str, str> = Map.new(); m.set("k", "value-padding-string"); return m }
fn nested() -> Vec<Vec<str>> { var o: Vec<Vec<str>> = Vec.new(); o.push(make()); return o }
fn main() {
    val base = allocLive()
    var total = 0
    var i = 0
    while i < 100 { total += len(make()[0]); i += 1 }
    var j = 0
    while j < 100 { total += len(makeMap()["k"]); j += 1 }
    var k = 0
    while k < 100 { total += len(make()) + make().len(); k += 1 }
    var m = 0
    while m < 100 { total += len(nested()[0][0]); m += 1 }
    var n = 0
    while make()[0] == "hello-padding-string" && n < 100 { n += 1 }
    var q = 0
    while q < 100 { total += len(join(split("a,b,c-padding", ","), "-")); q += 1 }
    var r = 0
    while r < 100 { total += make().map(|s| len(s))[0]; r += 1 }
    println("total {total} n {n} delta {allocLive() - base}")
}
"""
        r = self.build_run("fresh28.kat", src)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.write("fresh28c.kat", src)
        c = self.run_katc(["build", "fresh28c.kat", "-o", "progc"])
        self.assertEqual(c.returncode, 0, c.stdout + c.stderr)
        rc = subprocess.run([os.path.join(self.dir, "progc")],
                            capture_output=True, text=True)
        self.assertEqual(rc.returncode, 0, rc.stderr)
        # Totals must match C exactly; allocLive delta may be
        # lower on LLVM (since the GC/stats runtime compiles
        # from C with full attributes at link time, LTO frees
        # a few temps C still leaks -- slice28 delta 4 vs 6,
        # slice29 delta 2 vs 3). Leaking *more* than C fails.
        self.assertEqual(r.stdout.rsplit(" delta ", 1)[0],
                         rc.stdout.rsplit(" delta ", 1)[0])
        delta = int(r.stdout.rsplit("delta ", 1)[1])
        c_delta = int(rc.stdout.rsplit("delta ", 1)[1])
        self.assertLessEqual(delta, c_delta, r.stdout)
        self.assertLessEqual(delta, 10, r.stdout)


    def test_shared_handle_refcount_slice29(self):
        # Slice 29: Chan/Mutex/RwLock/Atomic handles are
        # refcounted on both backends -- copies retain
        # (alias/param/return/struct/Vec/Map/Option/enum/
        # closure capture/get/clone/filter/find/values/
        # getOr), drops decrement, the last copy destroys
        # the sync primitive and drops payload/queued
        # values. allocLive stays flat; C vs LLVM identical.
        src = """#strict
struct Box { m: Mutex<str>, a: AtomicI64 }
enum Wrap { Hold(Mutex<str>), Empty }
fn bump(m: Mutex<i64>) -> i64 { m.lock { d => d += 1 }; return m.lock { d => d } }
fn makeM() -> Mutex<str> { return mutex<str>("made-padding-string") }
fn main() {
    val base = allocLive()
    var total = 0
    var i = 0
    while i < 100 {
        val m = mutex<i64>(i)
        val alias = m
        total += bump(alias) + bump(m)
        val b = Box { m: makeM(), a: atomicI64(3) }
        val o: Option<Mutex<str>> = Some(b.m)
        total += len(o.unwrap().lock { d => d }) + b.a.get()
        val w = Wrap.Hold(b.m)
        match w { Wrap.Hold(mm) => { total += len(mm.lock { d => d }) }, Wrap.Empty => { total += 0 } }
        var xs: Vec<Mutex<str>> = Vec.new()
        xs.push(makeM())
        xs.push(makeM())
        total += len(xs.get(0).lock { d => d })
        var ys = xs.clone()
        total += len(ys[1].lock { d => d })
        var fs = xs.filter(|mm| len(mm.lock { d => d }) > 0)
        total += len(fs[0].lock { d => d })
        val found = xs.find(|mm| len(mm.lock { d => d }) > 0)
        total += len(found.unwrap().lock { d => d })
        var mp: Map<str, Mutex<str>> = Map.new()
        mp.set("k", makeM())
        total += len(mp.get("k").lock { d => d })
        var mp2 = mp.clone()
        total += len(mp2.get("k").lock { d => d })
        val a1 = mp.getOr("k", makeM())
        val a2 = mp.getOr("missing", makeM())
        total += len(a1.lock { d => d }) + len(a2.lock { d => d })
        var vals = mp.values()
        total += len(vals[0].lock { d => d })
        val c = chan<str>(4)
        c.send("queued-padding-string")
        c.send("queued-padding-string")
        val outer = mutex<Mutex<str>>(makeM())
        var inner = makeM()
        if true {
            val scoped = mutex<Mutex<str>>(makeM())
            inner = scoped.lock { d => d }
        }
        total += len(inner.lock { d => d })
        total += len(outer.lock { d => d }.lock { d => d })
        val f = |x: i64| len(inner.lock { d => d }) + x
        val g = f
        total += f(1) + g(2)
        total += len(makeM().lock { d => d })
        total += atomicI64(5).get()
        total += chan<i64>(2).len()
        val rw = rwlock<str>("rw-padding-string")
        total += len(rw.read { d => d })
        i += 1
    }
    println("total {total} delta {allocLive() - base}")
}
"""
        r = self.build_run("handles29.kat", src)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.write("handles29c.kat", src)
        c = self.run_katc(["build", "handles29c.kat", "-o", "progc"])
        self.assertEqual(c.returncode, 0, c.stdout + c.stderr)
        rc = subprocess.run([os.path.join(self.dir, "progc")],
                            capture_output=True, text=True)
        self.assertEqual(rc.returncode, 0, rc.stderr)
        # Totals must match C exactly; allocLive delta may be
        # lower on LLVM (since the GC/stats runtime compiles
        # from C with full attributes at link time, LTO frees
        # a few temps C still leaks -- slice28 delta 4 vs 6,
        # slice29 delta 2 vs 3). Leaking *more* than C fails.
        self.assertEqual(r.stdout.rsplit(" delta ", 1)[0],
                         rc.stdout.rsplit(" delta ", 1)[0])
        delta = int(r.stdout.rsplit("delta ", 1)[1])
        c_delta = int(rc.stdout.rsplit("delta ", 1)[1])
        self.assertLessEqual(delta, c_delta, r.stdout)
        self.assertLessEqual(delta, 10, r.stdout)

    # -- slice 40: UDP datagrams + native arg temps ----------
    def test_udp_datagrams_slice40(self):
        # udpBind/udpConnect/udpSendTo/udpRecvFrom + last-sender
        # udpFromHost/udpFromPort + binary bufUdpSendTo/
        # bufUdpRecv + fdClose, byte-identical on both
        # backends, allocLive back to 0. Loopback only; the
        # reply goes to udpFromHost/udpFromPort, which also
        # proves the sender port survives the send (the
        # sandbox sendto-EPERM fallback must restore the
        # bound local address or the reply is lost).
        src = """#strict
fn main() {
    println(udpFromPort())
    val srv = udpBind(0)
    val port = tcpPort(srv)
    println(port > 0)
    val cli = udpBind(0)
    println(udpSendTo(cli, "127.0.0.1", port, "ping-udp"))
    println(udpRecvFrom(srv, 4096))
    println(udpFromHost())
    println(udpFromPort() == tcpPort(cli))
    println(udpSendTo(srv, udpFromHost(), udpFromPort(), "pong-udp"))
    println(udpRecvFrom(cli, 4096))
    val conn = udpConnect("127.0.0.1", port)
    println(tcpSend(conn, "via-connect"))
    println(udpRecvFrom(srv, 4096))
    val b = bufNew(64)
    bufSet(b, 0, 0)
    bufSet(b, 1, 65)
    bufSet(b, 2, 0)
    bufSet(b, 3, 66)
    println(bufUdpSendTo(cli, b, 4, "127.0.0.1", port))
    val r = bufNew(64)
    println(bufUdpRecv(srv, r))
    println(bufGet(r, 0))
    println(bufGet(r, 1))
    println(bufGet(r, 3))
    println(udpBind(-1))
    println(udpBind(70000))
    fdClose(conn)
    fdClose(cli)
    fdClose(srv)
    fdClose(-1)
    bufFree(b)
    bufFree(r)
    println(allocLive())
}
"""
        want = ("-1\ntrue\ntrue\nping-udp\n127.0.0.1\ntrue\n"
                "true\npong-udp\ntrue\nvia-connect\ntrue\n4\n"
                "0\n65\n66\n-1\n-1\n0\n")
        r = self.build_run("udp40.kat", src)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, want)
        self.write("udp40c.kat", src)
        c = self.run_katc(["build", "udp40c.kat", "-o", "progc"])
        self.assertEqual(c.returncode, 0, c.stdout + c.stderr)
        rc = subprocess.run([os.path.join(self.dir, "progc")],
                            capture_output=True, text=True,
                            timeout=30)
        self.assertEqual(rc.returncode, 0, rc.stderr)
        self.assertEqual(rc.stdout, want)

    def test_native_arg_temp_drops_slice40(self):
        # Fresh owned temps passed to native builtins borrow:
        # they drop at statement end. LLVM leaked one
        # allocation per such arg before slice 40 (user-fn
        # args already dropped); C is the reference.
        src = """#strict
fn main() {
    println(contains(toUpper("abc"), "B"))
    println(allocLive())
    println(envHas(toUpper("PATH")))
    println(allocLive())
    println(contains("abc", toUpper("b")))
    println(allocLive())
    println(startsWith(toUpper("abc"), "A"))
    println(allocLive())
    val a = trim(toUpper(" ab "))
    println(a)
    val parts = split(toUpper("a,b,c"), toLower(","))
    println(join(parts, toUpper("-")))
    println(allocLive() > 0)
}
"""
        r = self.build_run("natarg40.kat", src)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout,
            "true\n0\ntrue\n0\nfalse\n0\ntrue\n0\nAB\n"
            "A-B-C\ntrue\n")


if __name__ == "__main__":
    unittest.main()
