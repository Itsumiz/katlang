#!/usr/bin/env python3
"""Slice 83: trait-bound methods inside closures / through ?..

`fn show<T: Named>(o: Option<T>) { o?.label() }` was E_TRAIT
"T has no method 'label': no trait bound provides it" -- the
trait-method lookup read bounds from self.fn, and inside a
closure (which is what ?. desugars to, slice 73) self.fn is the
closure, which carries no bounds. The lookup now reads
cur_bounds, which holds the enclosing generic fn's bounds and
generic-struct owner bounds for the whole body, closures
included. That fixes ?. , .map/.andThen on Option/Result/Vec,
captured type parameters, nested closures, &mut-self trait
methods, and owner-bound methods on generic structs -- all
monomorphize through the existing trait_method node, so both
backends agree with no codegen change.
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

PROG = '''trait Named { fn label(self) -> str }
trait Bump { fn bump(&mut self, by: i64) -> i64 }
struct Cat { name: str, n: i64 }
impl Named for Cat {
    fn label(self) -> str { return self.name.clone() }
}
impl Bump for Cat {
    fn bump(&mut self, by: i64) -> i64 {
        self.n += by
        return self.n
    }
}
struct Dog { name: str, n: i64 }
impl Named for Dog {
    fn label(self) -> str { return "dog:{self.name}" }
}
impl Bump for Dog {
    fn bump(&mut self, by: i64) -> i64 {
        self.n += by * 10
        return self.n
    }
}
fn viaSafe<T: Named>(o: Option<T>) -> str {
    return o?.label() else "none"
}
fn viaMap<T: Named>(o: Option<T>) -> str {
    return o.map(|v| v.label()) else "none"
}
fn viaAndThen<T: Named>(o: Option<T>) -> str {
    return o.andThen(|v| Some(v.label())) else "none"
}
fn viaResult<T: Named>(r: Result<T, str>) -> str {
    return r.map(|v| v.label()) else "err"
}
fn viaVec<T: Named>(xs: Vec<T>) -> Vec<str> {
    return xs.map(|v| v.label())
}
fn viaCapture<T: Named>(v: T) -> str {
    val f = || v.label()
    return f()
}
fn viaNested<T: Named>(o: Option<T>) -> str {
    return o.map(|v| {
        val g = || v.label()
        return g()
    }) else "none"
}
fn viaMut<T: Bump>(o: Option<T>) -> i64 {
    return o.map(|v| {
        var m = v
        return m.bump(3)
    }) else -1
}
struct Box<T: Named> { item: T }
impl Box<T> {
    fn describe(self, o: Option<T>) -> str {
        return o?.label() else self.item.label()
    }
}
fn main() {
    println(viaSafe(Some(Cat { name: "kaity", n: 1 })))
    val none: Option<Cat> = None
    println(viaSafe(none))
    println(viaMap(Some(Dog { name: "rex", n: 2 })))
    println(viaAndThen(Some(Cat { name: "mimi", n: 0 })))
    val ok: Result<Cat, str> = Ok(Cat { name: "pip", n: 0 })
    println(viaResult(ok))
    val err: Result<Cat, str> = Err("nope")
    println(viaResult(err))
    println(viaVec([Cat { name: "a", n: 0 },
                    Cat { name: "b", n: 0 }]).join(","))
    println(viaCapture(Dog { name: "fido", n: 0 }))
    println(viaNested(Some(Cat { name: "nest", n: 0 })))
    println(viaMut(Some(Cat { name: "c", n: 10 })))
    println(viaMut(Some(Dog { name: "d", n: 10 })))
    val bx = Box { item: Cat { name: "boxed", n: 0 } }
    println(bx.describe(None))
    println(bx.describe(Some(Cat { name: "inner", n: 0 })))
}
'''
EXPECTED = ("kaity\nnone\ndog:rex\nmimi\npip\nerr\na,b\n"
            "dog:fido\nnest\n13\n40\nboxed\ninner\n")

NEGATIVES = [
    # No bound at all: still E_TRAIT at the method name.
    ('''trait Named { fn label(self) -> str }
fn show<T>(o: Option<T>) -> str {
    return o?.label() else "none"
}
fn main() { println(show(Some(1))) }
''', "error[E_TRAIT]", "no trait bound provides it"),
    # A bound, but the wrong trait.
    ('''trait Named { fn label(self) -> str }
trait Other { fn other(self) -> str }
fn show<T: Other>(o: Option<T>) -> str {
    return o?.label() else "none"
}
fn main() { println("x") }
''', "error[E_TRAIT]", "no trait bound provides it"),
    # Bound satisfied in the body, not at instantiation.
    ('''trait Named { fn label(self) -> str }
struct Rock { n: i64 }
fn show<T: Named>(o: Option<T>) -> str {
    return o?.label() else "none"
}
fn main() { println(show(Some(Rock { n: 1 }))) }
''', "error[E_TRAIT]", "Rock does not implement Named"),
    # Owner bound does not leak to an unbounded struct's method.
    ('''trait Named { fn label(self) -> str }
struct Plain<T> { item: T }
impl Plain<T> {
    fn describe(self, o: Option<T>) -> str {
        return o?.label() else "none"
    }
}
fn main() { println("x") }
''', "error[E_TRAIT]", "no trait bound provides it"),
]


def build_and_run(src, td, target=None, mode="#strict", cc=None):
    path = os.path.join(td, "prog.kat")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(mode + "\n" + src)
    exe = os.path.join(td, "prog")
    args = ["build", path, "-o", exe]
    if target:
        args += ["--target", target]
    env = dict(os.environ)
    env.pop("KAT_LINK", None)
    if cc:
        env["KAT_CC"] = cc
    r = subprocess.run(KATC + args, capture_output=True,
                       text=True, timeout=120, cwd=td, env=env)
    if r.returncode != 0:
        return r
    return subprocess.run([exe], capture_output=True, text=True,
                          timeout=30, cwd=td,
                          stdin=subprocess.DEVNULL)


def cases():
    out = [(None, None), ("llvm", None)]
    if shutil.which("gcc"):
        out.append((None, "gcc"))
    if shutil.which("clang"):
        out.append((None, "clang"))
    return out


class TraitClosure83(unittest.TestCase):
    def test_both_modes_both_backends(self):
        for mode in ("#strict", "#nonstrict"):
            for target, cc in cases():
                with tempfile.TemporaryDirectory() as td:
                    r = build_and_run(PROG, td, target=target,
                                      mode=mode, cc=cc)
                    self.assertEqual(
                        r.returncode, 0,
                        (mode, target, cc, r.stdout, r.stderr))
                    self.assertEqual(r.stdout, EXPECTED,
                                     (mode, target, cc))

    def test_unsound_shapes_still_rejected(self):
        for src, code, needle in NEGATIVES:
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "prog.kat")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write("#strict\n" + src)
                r = subprocess.run(KATC + ["check", path],
                                   capture_output=True, text=True,
                                   timeout=60, cwd=td)
                self.assertNotEqual(r.returncode, 0, src)
                self.assertIn(code, r.stderr, src)
                self.assertIn(needle, r.stderr, src)

    def test_asan_ubsan_gcc(self):
        gcc = shutil.which("gcc")
        if not gcc:
            self.skipTest("gcc unavailable")
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "prog.kat")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("#strict\n" + PROG)
            c_path = os.path.join(td, "prog.c")
            r = subprocess.run(
                KATC + ["build", path, "--target", "c",
                        "-o", c_path],
                capture_output=True, text=True, timeout=120, cwd=td)
            self.assertEqual(r.returncode, 0, r.stderr)
            exe = os.path.join(td, "prog_asan")
            r = subprocess.run(
                [gcc, "-std=c99", "-Wall", "-Wextra", "-Werror",
                 "-fsanitize=address,undefined",
                 "-fno-sanitize-recover=all", "-g",
                 c_path, "-o", exe, "-lm", "-lpthread"],
                capture_output=True, text=True, timeout=120, cwd=td)
            self.assertEqual(r.returncode, 0, r.stderr)
            env = dict(os.environ,
                       ASAN_OPTIONS="detect_leaks=1")
            r = subprocess.run([exe], capture_output=True,
                               text=True, timeout=30, cwd=td,
                               stdin=subprocess.DEVNULL, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout, EXPECTED)


if __name__ == "__main__":
    unittest.main()
