#!/usr/bin/env python3
"""Slice 25/26: closure env ownership.

Owned captures drop with the env (destructor registered in
the allocation registry, run at refcount zero), plain-fn
copies retain the env on both backends, spawn drops its env
after the thread body, parallel-for drops the shared env
after the join. Before this slice move captures leaked on
both backends and a copied fn value could outlive its env
(C returned garbage, LLVM freed early).
python3 -m unittest tests.test_closure_env_drop -v
"""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

MOVE_CAPTURES = """#strict
fn main() {
  println(allocLive())
  {
    val s = "hi" + strOf(1)
    val f = move || s.len()
    println(f())
  }
  println(allocLive())
  {
    var v: Vec<str> = Vec.new()
    v.push("a" + strOf(1))
    v.push("c" + strOf(2))
    val f = move || v.len()
    println(f())
  }
  println(allocLive())
  {
    val s = "hi" + strOf(1)
    val f = move || s
    println(f())
  }
  println(allocLive())
  {
    val s = "hi" + strOf(1)
    val f = move || s.len()
    println("never called")
  }
  println(allocLive())
}
"""

CONDITIONAL_MOVE = """#strict
fn take(s: str) -> i64 { return s.len() }
fn main() {
  println(allocLive())
  {
    val s = "s" + strOf(1)
    val f = move |c: bool| -> str {
      if c { return s }
      return "x"
    }
    println(f(false))
  }
  println(allocLive())
  {
    val s = "s" + strOf(1)
    val f = move |c: bool| -> str {
      if c { return s }
      return "x"
    }
    val out = f(true)
    println(out)
    println(allocLive())
  }
  println(allocLive())
  {
    val s = "s" + strOf(1)
    val f = move || take(s)
    println(f())
  }
  println(allocLive())
}
"""

COPY_ESCAPE = """#strict
fn make() -> fn() -> i64 {
  val base = 40
  val g = |x: i64| x + base
  val h = || g(2)
  return h
}
fn main() {
  println(allocLive())
  {
    val h = make()
    println(h())
    println(allocLive())
  }
  println(allocLive())
  {
    val base = 40
    var g = || base + 2
    g = g
    val h = g
    g = || base + 3
    println(h())
    println(g())
  }
  println(allocLive())
}
"""

OPTION_ENUM_FN = """#strict
enum Wrap { F(fn() -> i64), N }
fn main() {
  println(allocLive())
  {
    val base = 40
    val g = || base + 2
    var o: Option<fn() -> i64> = Some(g)
    val o2 = o
    o = None
    println(o2.unwrap()())
    var w = Wrap.F(g)
    val w2 = w
    w = Wrap.N
    println(match w2 { Wrap.F(f) => f(), Wrap.N => 0 })
  }
  println(allocLive())
}
"""

SPAWN_PARALLEL = """#strict
fn main() {
  println(allocLive())
  {
    val s = "hi" + strOf(1)
    spawn move || println(s.len())
    sleepMs(100)
  }
  println(allocLive())
  {
    var fs: Vec<fn() -> i64> = Vec.new()
    val base = 40
    fs.push(|| base + 1)
    fs.push(|| base + 2)
    var total = mutex<i64>(0)
    parallel for f in fs {
      val v = f()
      total.lock { data -> data += v }
    }
    println(total.lock { data -> data })
  }
  sleepMs(100)
  println(allocLive() > 0)
}
"""

SCOPED = """#strict
fn early(v: Vec<i64>) -> i64 {
  val s = "cap" + strOf(4)
  val w = v.map(|x: i64| x + s.len())
  return w.len()
}
fn main() {
  println(allocLive())
  var v: Vec<i64> = Vec.new()
  v.push(1)
  v.push(2)
  val s = "cap" + strOf(7)
  val w = v.map(|x: i64| x + s.len())
  println(w[0])
  println(allocLive())
  val f = v.filter(|x: i64| x + s.len() > 4)
  println(f.len())
  println(allocLive())
  val o: Option<i64> = None
  println(o.unwrapOrElse(|| s.len()))
  println(allocLive())
  val m = mutex<i64>(5)
  println(m.lock { data => data + s.len() })
  println(allocLive())
  var i = 0
  while v.any(|x: i64| x + s.len() > i) && i < 3 {
    i += 1
    if i == 2 { continue }
    println(i)
  }
  println(allocLive())
  val nested = v.map(|x: i64| {
    val inner = v.map(|y: i64| x + y + s.len())
    return inner.len()
  })
  println(nested[0])
  println(allocLive())
  val base = 40
  val g = || base + 2
  val wg = v.map(|x: i64| x + g())
  println(wg[0])
  println(allocLive())
  println(early(v.clone()))
  println(allocLive())
  println(false && v.any(|x: i64| x == s.len()))
  println(allocLive())
}
"""

# Capture snapshot keeps source evaluation order: the receiver
# runs (and mutates n) before the scoped closure is created, so
# the copy capture sees 101, not 1. Hoisting the env to statement
# start would print 2.
SCOPED_ORDER = """#strict
fn bump(n: &mut i64) -> Vec<i64> {
  n += 100
  var v: Vec<i64> = Vec.new()
  v.push(1)
  return v
}
fn main() {
  var n = 1
  val w = bump(&mut n).map(|x: i64| x + n)
  println(w[0])
  println(n)
}
"""


class ClosureEnvDrop(unittest.TestCase):
    def run_both(self, src, expected):
        with tempfile.TemporaryDirectory() as td:
            kat = os.path.join(td, "prog.kat")
            with open(kat, "w", encoding="utf-8") as f:
                f.write(src)
            outs = []
            for target in (None, "llvm"):
                exe = os.path.join(td, "prog" + (target or "c"))
                cmd = KATC + ["build", kat, "-o", exe]
                if target:
                    if not shutil.which("clang"):
                        self.skipTest("clang not available")
                    cmd += ["--target", target]
                r = subprocess.run(cmd, capture_output=True,
                                   text=True, timeout=120)
                self.assertEqual(r.returncode, 0,
                                 r.stdout + r.stderr)
                r = subprocess.run([exe], capture_output=True,
                                   text=True, timeout=60)
                self.assertEqual(r.returncode, 0, r.stderr)
                outs.append(r.stdout)
            self.assertEqual(outs[0], outs[1])
            self.assertEqual(outs[0], expected)

    def test_move_captures_drop(self):
        self.run_both(MOVE_CAPTURES,
                      "0\n3\n0\n2\n0\nhi1\n0\nnever called\n0\n")

    def test_conditional_move_out(self):
        self.run_both(CONDITIONAL_MOVE,
                      "0\nx\n0\ns1\n2\n0\n2\n0\n")

    def test_copy_capture_escape(self):
        self.run_both(COPY_ESCAPE, "0\n42\n2\n0\n42\n43\n0\n")

    def test_option_enum_fn_copy(self):
        self.run_both(OPTION_ENUM_FN, "0\n42\n42\n0\n")

    def test_match_if_arm_copy(self):
        self.run_both("""#strict
fn makeMatch() -> fn() -> i64 {
  val base = 40
  val g = || base + 2
  val h = match 1 { 1 => g, _ => || 0 }
  return h
}
fn makeIf() -> fn() -> i64 {
  val base = 40
  val g = || base + 2
  val h = if true { g } else { || 0 }
  return h
}
fn main() {
  println(allocLive())
  {
    val h = makeMatch()
    println(h())
    println(allocLive())
  }
  println(allocLive())
  {
    val h = makeIf()
    println(h())
    println(allocLive())
  }
  println(allocLive())
}
""", "0\n42\n1\n0\n42\n1\n0\n")


    def test_scoped_combinator_env_drop(self):
        # Slice 26: scoped combinator/lock closure envs drop
        # at statement end (while-cond per iteration), both
        # backends, allocLive identical number for number.
        self.run_both(
            SCOPED,
            "0\n5\n3\n2\n4\n4\n4\n9\n6\n1\n3\n6\n2\n7\n"
            "43\n9\n2\n9\nfalse\n9\n")
        self.run_both(SCOPED_ORDER, "102\n101\n")

    def test_spawn_and_parallel_env_drop(self):
        # Slice 29: the Mutex + parallel done-chan are
        # refcounted and freed too, so allocLive is 0.
        self.run_both(SPAWN_PARALLEL, "0\n3\n0\n83\nfalse\n")

    @unittest.skipUnless(shutil.which("gcc") or
                         shutil.which("cc"), "no C compiler")
    def test_asan_clean(self):
        for src in (MOVE_CAPTURES, SCOPED, SCOPED_ORDER):
            with tempfile.TemporaryDirectory() as td:
                kat = os.path.join(td, "prog.kat")
                with open(kat, "w", encoding="utf-8") as f:
                    f.write(src)
                c = os.path.join(td, "prog.c")
                r = subprocess.run(
                    KATC + ["build", kat, "--emit-c", c,
                            "-o", os.path.join(td, "prog")],
                    capture_output=True, text=True, timeout=120)
                self.assertEqual(r.returncode, 0, r.stderr)
                exe = os.path.join(td, "prog-asan")
                cc = shutil.which("gcc") or shutil.which("cc")
                r = subprocess.run(
                    [cc, "-std=c99", "-Wall", "-Wextra", "-Werror",
                     "-fsanitize=address,undefined",
                     "-fno-sanitize-recover=all", "-g", c,
                     "-o", exe, "-lm", "-lpthread", "-ldl"],
                    capture_output=True, text=True, timeout=120)
                self.assertEqual(r.returncode, 0, r.stderr)
                env = dict(os.environ,
                           ASAN_OPTIONS="detect_leaks=1")
                r = subprocess.run([exe], capture_output=True,
                                   text=True, timeout=60, env=env)
                self.assertEqual(r.returncode, 0, r.stderr)

if __name__ == "__main__":
    unittest.main()
