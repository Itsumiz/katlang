"""Option/Result combinators beyond map/unwrapOr: unwrapOrElse,
mapErr, andThen, okOr, okOrElse, withContext.

Semantics pinned here: the *Else closures are lazy (never run on
Some/Ok), Result.unwrapOrElse receives the error value, andThen
chains within the same family (Result keeps its error type), okOr /
okOrElse convert Option -> Result, withContext prepends context to a
str error. Owned str payloads move through without leak/double-free
(also exercised under ASan by hand; see loop-state). Wrong-family
methods are pointed E_NAME errors naming the right family.
"""
import os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = os.path.join(ROOT, "katc.py")


def run_src(src, *args):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "prog.kat")
        with open(p, "w") as f:
            f.write(src)
        return subprocess.run([sys.executable, KATC, *args, p],
                              capture_output=True, text=True, timeout=60)


class TestCombinatorsRuntime(unittest.TestCase):
    def test_all_combinators_owned_str(self):
        r = run_src(
            "#strict\nfn main() {\n"
            "    val a: Option<i64> = None\n"
            "    println(a.unwrapOrElse(|| 42))\n"
            "    val b: Option<str> = Some(\"hi\" + \"!\")\n"
            "    println(b.okOr(\"missing\").unwrapOr(\"x\"))\n"
            "    val c: Result<i64, str> = Err(\"bad\" + \"!\")\n"
            "    println(c.mapErr(|e| e + \"?\").unwrapOrElse(|e| len(e)))\n"
            "    val d: Result<str, str> = Ok(\"yo\" + \"!\")\n"
            "    println(d.andThen(|s| Ok(s + \"?\")).unwrapOr(\"z\"))\n"
            "    val e: Option<i64> = Some(3)\n"
            "    println(e.andThen(|v| Some(v * 2)).unwrapOr(0))\n"
            "    val f: Result<i64, str> = Err(\"ctx\" + \"!\")\n"
            "    println(f.withContext(\"loading\")"
            ".unwrapOrElse(|e| len(e)))\n"
            "    val g: Option<i64> = None\n"
            "    println(g.okOrElse(|| \"gone\" + \"!\").isErr())\n"
            "}\n", "run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "42\nhi!\n5\nyo!?\n6\n13\ntrue\n")

    def test_else_closures_are_lazy(self):
        r = run_src(
            "#strict\n"
            "fn boom() -> i64 { println(\"BOOM\"); return 9 }\n"
            "fn main() {\n"
            "    val a: Option<i64> = Some(1)\n"
            "    println(a.unwrapOrElse(|| boom()))\n"
            "    val b: Result<i64, str> = Ok(2)\n"
            "    println(b.unwrapOrElse(|_e| boom()))\n"
            "    val c: Option<i64> = Some(3)\n"
            "    println(c.okOrElse(|| boom()).unwrapOr(0))\n"
            "}\n", "run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "1\n2\n3\n")

    def test_and_then_short_circuits(self):
        r = run_src(
            "#strict\nfn main() {\n"
            "    val a: Option<i64> = None\n"
            "    println(a.andThen(|v| Some(v + 1)).unwrapOr(7))\n"
            "    val b: Result<i64, str> = Err(\"no\")\n"
            "    println(b.andThen(|v| Ok(v + 1)).unwrapOr(8))\n"
            "    val c: Result<i64, str> = Ok(1)\n"
            "    println(c.mapErr(|e| e + \"!\").unwrapOr(9))\n"
            "}\n", "run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "7\n8\n1\n")

    def test_nonstrict_combinators(self):
        r = run_src(
            "#nonstrict\nfn main() {\n"
            "    val a: Option<str> = None\n"
            "    println(a.unwrapOrElse(|| \"d\" + \"ef\"))\n"
            "    val b: Result<i64, str> = Err(\"e\")\n"
            "    println(b.andThen(|v| Ok(v)).unwrapOrElse(|e| len(e)))\n"
            "}\n", "run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "def\n1\n")


class TestCombinatorsErrors(unittest.TestCase):
    def check_err(self, src, code, needle):
        r = run_src(src, "check")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(f"error[{code}]", r.stderr)
        self.assertIn(needle, r.stderr)

    def test_option_has_no_map_err(self):
        self.check_err(
            "#strict\nfn main() { val a: Option<i64> = None; "
            "println(a.mapErr(|e| e)); }\n",
            "E_NAME", "Option has no mapErr(); it is a Result method")

    def test_result_has_no_ok_or(self):
        self.check_err(
            "#strict\nfn main() { val a: Result<i64, str> = Ok(1); "
            "println(a.okOr(\"x\").isOk()); }\n",
            "E_NAME", "Result has no okOr(); it is an Option method")

    def test_with_context_needs_str_error(self):
        self.check_err(
            "#strict\nfn main() { val a: Result<i64, i64> = Err(1); "
            "println(a.withContext(\"x\").unwrapOr(0)); }\n",
            "E_TYPE", "withContext needs Result<T, str>")

    def test_result_unwrap_or_else_closure_takes_error(self):
        self.check_err(
            "#strict\nfn main() { val a: Result<i64, str> = Ok(1); "
            "println(a.unwrapOrElse(|| 2)); }\n",
            "E_ARITY", "closure takes 0 parameter(s), expected 1")

    def test_and_then_wrong_family_rejected(self):
        r = run_src(
            "#strict\nfn main() { val a: Option<i64> = Some(1); "
            "println(a.andThen(|v| Ok(v)).unwrapOr(0)); }\n", "check")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("error[E_TYPE]", r.stderr)


class TestFilterOkErr(unittest.TestCase):
    def test_filter_and_ok_err_owned_str(self):
        r = run_src(
            "#strict\nfn main() {\n"
            "    val a: Option<str> = Some(\"hello\" + \"!\")\n"
            "    println(a.filter(|s| len(s) > 3).unwrapOr(\"gone\"))\n"
            "    val b: Option<str> = Some(\"hi\" + \"!\")\n"
            "    println(b.filter(|s| len(s) > 3).unwrapOr(\"gone\"))\n"
            "    val c: Option<i64> = None\n"
            "    println(c.filter(|v| v > 0).unwrapOr(7))\n"
            "    val d: Result<str, str> = Ok(\"yes\" + \"!\")\n"
            "    println(d.ok().unwrapOr(\"no\"))\n"
            "    val e: Result<str, str> = Err(\"bad\" + \"!\")\n"
            "    println(e.err().unwrapOr(\"no\"))\n"
            "    val f: Result<str, str> = Err(\"bad\" + \"!\")\n"
            "    println(f.ok().unwrapOr(\"none\"))\n"
            "    val g: Result<i64, str> = Ok(5)\n"
            "    println(g.err().unwrapOr(\"none\"))\n"
            "}\n", "run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout,
                         "hello!\ngone\n7\nyes!\nbad!\nnone\nnone\n")

    def test_filter_nonstrict(self):
        r = run_src(
            "#nonstrict\nfn main() {\n"
            "    val a: Option<str> = Some(\"hi\" + \"!\")\n"
            "    println(a.filter(|s| len(s) > 5).unwrapOr(\"gone\"))\n"
            "    val r: Result<i64, str> = Err(\"e\" + \"!\")\n"
            "    println(r.ok().unwrapOr(3))\n}\n", "run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "gone\n3\n")

    def test_wrong_family_filter_ok_err(self):
        for src, needle in (
                ("val a: Result<i64, str> = Ok(1); "
                 "println(a.filter(|v| v > 0).unwrapOr(0));",
                 "Result has no filter()"),
                ("val a: Option<i64> = Some(1); "
                 "println(a.ok().unwrapOr(0));",
                 "Option has no ok()"),
                ("val a: Option<i64> = Some(1); "
                 "println(a.err().unwrapOr(0));",
                 "Option has no err()")):
            r = run_src("#strict\nfn main() { " + src + " }\n",
                        "check")
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("error[E_NAME]", r.stderr)
            self.assertIn(needle, r.stderr)


class TestVariantTestsBorrow(unittest.TestCase):
    def test_is_tests_do_not_move_receiver(self):
        # isSome/isOk/... borrow: the value is still usable after,
        # and a temporary receiver's payload drops after the test
        # (ASan-verified by hand; see loop-state).
        r = run_src(
            "#strict\n"
            "fn mk() -> Option<str> { return Some(\"temp\" + \"!\") }\n"
            "fn main() {\n"
            "    val o: Option<str> = Some(\"hi\" + \"!\")\n"
            "    println(o.isSome())\n"
            "    println(o.isSomeAnd(|s| len(s) > 2))\n"
            "    println(o.unwrap())\n"
            "    val r: Result<i64, str> = Err(\"bad\" + \"!\")\n"
            "    println(r.isErrAnd(|e| len(e) == 4))\n"
            "    println(r.isOkAnd(|v| v > 0))\n"
            "    println(r.unwrapOr(7))\n"
            "    val n: Option<i64> = None\n"
            "    println(n.isSomeAnd(|v| v > 0))\n"
            "    println(mk().isSome())\n"
            "    println(mk().isSomeAnd(|s| len(s) == 5))\n"
            "}\n", "run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout,
                         "true\ntrue\nhi!\ntrue\nfalse\n7\n"
                         "false\ntrue\ntrue\n")

    def test_and_predicate_short_circuits_and_nonstrict(self):
        r = run_src(
            "#nonstrict\n"
            "fn boom(v: i64) -> bool { println(\"BOOM\"); "
            "return v > 0 }\n"
            "fn main() {\n"
            "    val a: Option<i64> = None\n"
            "    println(a.isSomeAnd(|v| boom(v)))\n"
            "    val b: Result<i64, str> = Err(\"e\")\n"
            "    println(b.isOkAnd(|v| boom(v)))\n"
            "    val c: Result<i64, str> = Ok(3)\n"
            "    println(c.isErrAnd(|e| len(e) > 0))\n"
            "    println(c.isOkAnd(|v| v > 1))\n"
            "}\n", "run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "false\nfalse\nfalse\ntrue\n")

    def test_and_wrong_family_and_type_errors(self):
        for src, code, needle in (
                ("val a: Option<i64> = Some(1); "
                 "println(a.isOkAnd(|v| v > 0));",
                 "E_NAME", "Option has no isOkAnd()"),
                ("val a: Result<i64, str> = Ok(1); "
                 "println(a.isSomeAnd(|v| v > 0));",
                 "E_NAME", "Result has no isSomeAnd()"),
                ("val a: Option<i64> = Some(1); "
                 "println(a.isSomeAnd(|v| v + 1));",
                 "E_TYPE", "closure returns bool, got i64"),
                ("val a: Option<i64> = Some(1); "
                 "println(a.isSomeAnd());",
                 "E_ARITY", "isSomeAnd takes 1 argument(s)")):
            r = run_src("#strict\nfn main() { " + src + " }\n",
                        "check")
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn(f"error[{code}]", r.stderr)
            self.assertIn(needle, r.stderr)

    def test_flatten_owned_str(self):
        r = run_src(
            "#strict\nfn main() {\n"
            "    val a: Option<Option<str>> = Some(Some(\"hi\" + \"!\"))\n"
            "    println(a.flatten().unwrap())\n"
            "    val b: Option<Option<str>> = Some(None)\n"
            "    println(b.flatten().isNone())\n"
            "    val c: Option<Option<i64>> = None\n"
            "    println(c.flatten().isNone())\n"
            "    val d: Result<Result<str, str>, str> = "
            "Ok(Ok(\"yo\" + \"?\"))\n"
            "    println(d.flatten().unwrap())\n"
            "    val e: Result<Result<i64, str>, str> = "
            "Ok(Err(\"in\" + \"!\"))\n"
            "    println(e.flatten().unwrapOrElse(|x| len(x)))\n"
            "    val f: Result<Result<i64, str>, str> = "
            "Err(\"out\" + \"!\")\n"
            "    println(f.flatten().unwrapOrElse(|x| len(x)))\n"
            "}\n", "run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "hi!\ntrue\ntrue\nyo?\n3\n4\n")

    def test_flatten_nonstrict_and_errors(self):
        r = run_src(
            "#nonstrict\nfn main() {\n"
            "    val a: Option<Option<i64>> = Some(Some(5))\n"
            "    println(a.flatten().unwrapOr(0))\n"
            "}\n", "run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "5\n")
        for src, code, needle in (
                ("val a: Option<i64> = Some(1); "
                 "println(a.flatten().isSome());",
                 "E_TYPE", "Option.flatten needs a nested Option"),
                ("val a: Result<Result<i64, str>, i64> = Err(3); "
                 "println(a.flatten().isOk());",
                 "E_TYPE", "Result.flatten needs a nested Result"),
                ("val a: Option<Option<i64>> = None; "
                 "println(a.flatten(1).isSome());",
                 "E_ARITY", "flatten takes 0 argument(s)")):
            r = run_src("#strict\nfn main() { " + src + " }\n",
                        "check")
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn(f"error[{code}]", r.stderr)
            self.assertIn(needle, r.stderr)

    def test_inspect_owned_str_and_short_circuit(self):
        r = run_src(
            "#strict\nfn main() {\n"
            "    val a: Option<str> = Some(\"hi\" + \"!\")\n"
            "    println(a.inspect(|v| println(v)).unwrap())\n"
            "    val b: Option<str> = None\n"
            "    println(b.inspect(|v| println(\"BOOM\")).isNone())\n"
            "    val c: Result<str, str> = Ok(\"yo\" + \"?\")\n"
            "    println(c.inspect(|v| println(v))"
            ".inspectErr(|e| println(\"BOOM\")).unwrap())\n"
            "    val d: Result<i64, str> = Err(\"bad\" + \"!\")\n"
            "    println(d.inspect(|v| println(\"BOOM\"))"
            ".inspectErr(|e| println(e)).unwrapOr(7))\n"
            "    val e: Option<i64> = Some(3)\n"
            "    println(e.inspect(|v| println(v + 1))"
            ".map(|v| v * 2).unwrap())\n"
            "}\n", "run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout,
                         "hi!\nhi!\ntrue\nyo?\nyo?\nbad!\n7\n4\n6\n")

    def test_inspect_nonstrict_and_vec_payload(self):
        r = run_src(
            "#nonstrict\nfn main() {\n"
            "    val a: Option<i64> = Some(5)\n"
            "    println(a.inspect(|v| println(v)).unwrapOr(0))\n"
            "}\n", "run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "5\n5\n")
        r = run_src(
            "#strict\nfn main() {\n"
            "    var xs: Vec<i64> = vecNew<i64>()\n"
            "    xs.push(1); xs.push(2)\n"
            "    val a: Option<Vec<i64>> = Some(xs)\n"
            "    println(a.inspect(|v| println(v.len()))"
            ".unwrap().len())\n"
            "}\n", "run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "2\n2\n")

    def test_inspect_errors(self):
        for src, code, needle in (
                ("val a: Option<i64> = Some(1); "
                 "println(a.inspectErr(|e| println(e)).isSome());",
                 "E_NAME", "Option has no inspectErr()"),
                ("val a: Option<i64> = Some(1); "
                 "println(a.inspect(|v| v + 1).isSome());",
                 "E_TYPE", "closure must return void, got i64"),
                ("val a: Result<i64, str> = Ok(1); "
                 "println(a.inspectErr().isOk());",
                 "E_ARITY", "inspectErr takes 1 argument(s)")):
            r = run_src("#strict\nfn main() { " + src + " }\n",
                        "check")
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn(f"error[{code}]", r.stderr)
            self.assertIn(needle, r.stderr)


class TestScopedClosureCaptures(unittest.TestCase):
    """Closure literals handed to synchronous builtin consumers
    (lock/read/write, Vec/Map/Option/Result combinators) are
    invoked before the call returns and never stored, so they
    may borrow-capture owned values. Move captures stay
    call-once, and a user fn taking fn(T) -> U still rejects
    borrow captures (it could store the closure)."""

    def test_borrow_capture_in_combinators_and_lock(self):
        r = run_src(
            "#strict\nfn main() {\n"
            " val xs = [10, 20]\n"
            " var ys = vecNew<i64>()\n ys.push(1)\n ys.push(2)\n"
            " val zs = ys.map(|x: i64| x + xs[0])\n"
            " println(zs[1])\n"
            " val m = mutex<i64>(0)\n"
            " m.lock { d => d += xs[1] }\n"
            " println(m.lock { d => d })\n"
            " val o: Option<i64> = Some(5)\n"
            " println(o.map(|v: i64| v + xs[0]).unwrapOr(-1))\n"
            " println(ys.fold(0, |acc: i64, x: i64|"
            " acc + x + xs[1]))\n"
            "}\n", "run")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout, "12\n20\n15\n43\n")

    def test_move_capture_and_user_fn_still_rejected(self):
        r = run_src(
            "#strict\nfn main() {\n"
            " var ys = vecNew<i64>()\n ys.push(1)\n"
            " val xs = [10, 20]\n"
            " val zs = ys.map(move |x: i64| x + xs[0])\n"
            " println(zs[0])\n}\n", "check")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("move closure is call-once", r.stderr)
        r = run_src(
            "#strict\n"
            "fn apply(f: fn(i64) -> i64) -> i64 { return f(1) }\n"
            "fn main() {\n val xs = [10, 20]\n"
            " println(apply(|x: i64| x + xs[0]))\n}\n", "check")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("borrow-capture closure is local-only",
                      r.stderr)


class TestDiscardedErrPayloadDrop(unittest.TestCase):
    """Regression (2026-12-23 fuzz): paths that discard a Result's
    Err payload leaked it in #strict -- unwrapOr, plain else
    fallback, else err -> fallback/block (binding never dropped),
    else fail. Enum/Option/Result printing and padStart/padEnd
    leaked their formatting intermediates the same way. Every
    shape must end at allocLive() == 0."""

    def test_err_payload_dropped_everywhere(self):
        r = run_src(
            "#strict\n"
            "struct Bag { name: str, n: i64 }\n"
            "enum Tag { Named(str), Count(i64), Unit }\n"
            "fn mk() -> Result<str, str> "
            "{ return Err(\"neg\" + strOf(1)) }\n"
            "fn mkBag() -> Result<str, Bag> "
            "{ return Err(Bag { name: \"b\" + strOf(1), n: 1 }) }\n"
            "fn failer() -> Result<str, str> "
            "{ val s = mk() else fail \"wrapped\"\n"
            "  return Ok(s) }\n"
            "fn diver() -> str "
            "{ val s = mk() else err -> { println(err)\n"
            "    return \"dived\" }\n"
            "  return s }\n"
            "fn main() {\n"
            "    { println(mk().unwrapOr(\"fb\")) }\n"
            "    println(allocLive())\n"
            "    { println(mkBag().unwrapOr(\"fb\")) }\n"
            "    println(allocLive())\n"
            "    { val s = mk() else \"fb\"\n      println(s) }\n"
            "    println(allocLive())\n"
            "    { val s = mk() else err -> \"fb\"\n"
            "      println(s) }\n"
            "    println(allocLive())\n"
            "    { val s = mk() else err -> err + \"!\"\n"
            "      println(s) }\n"
            "    println(allocLive())\n"
            "    { val s = mk() else err -> err\n"
            "      println(s) }\n"
            "    println(allocLive())\n"
            "    { val s = mk() else err -> { println(err)\n"
            "        \"fb\" }\n      println(s) }\n"
            "    println(allocLive())\n"
            "    { val s = mk() else err -> { err }\n"
            "      println(s) }\n"
            "    println(allocLive())\n"
            "    { println(failer().unwrapOr(\"fb\")) }\n"
            "    println(allocLive())\n"
            "    { println(diver()) }\n"
            "    println(allocLive())\n"
            "    { println(Tag.Named(\"x\" + strOf(1))) }\n"
            "    println(allocLive())\n"
            "    { val o: Option<str> = Some(\"s\" + strOf(1))\n"
            "      println(o) }\n"
            "    println(allocLive())\n"
            "    { val s = strOf(Tag.Count(3))\n"
            "      println(s) }\n"
            "    println(allocLive())\n"
            "    { val s = padStart(\"x\", 5, \"ab\")\n"
            "      println(s) }\n"
            "    println(allocLive())\n"
            "    { val s = padEnd(\"x\", 5, \"ab\")\n"
            "      println(s) }\n"
            "    println(allocLive())\n"
            "    { val s = mk() else err -> "
            "{ var t = \"a\" + strOf(1)\n        t }\n"
            "      println(s) }\n"
            "    println(allocLive())\n"
            "}\n", "run")
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = r.stdout.splitlines()
        zeros = [ln for ln in lines if ln == "0"]
        self.assertEqual(len(zeros), 16, r.stdout)


class TestConditionalMoveDrop(unittest.TestCase):
    """Regression (2026-12-23): a move inside an if/match arm, an
    else-err fallback, or the RHS of &&/|| cleared the local's drop
    flag after the whole statement, so the untaken path leaked.
    The flag now clears where the move is evaluated; every shape
    must end at allocLive() == 0 on both paths."""

    def test_conditional_moves_drop_on_untaken_path(self):
        r = run_src(
            "#strict\n"
            "struct Bag { name: str, n: i64 }\n"
            "fn mk() -> Result<str, str> "
            "{ return Err(\"neg\" + strOf(1)) }\n"
            "fn pick(c: bool) -> str {\n"
            "    val e = \"a\" + strOf(1)\n"
            "    return if c { e } else { \"x\" }\n"
            "}\n"
            "fn take(s: str) -> bool { return s.len() > 0 }\n"
            "fn main() {\n"
            "    println(pick(true))\n    println(allocLive())\n"
            "    println(pick(false))\n    println(allocLive())\n"
            "    { val s = mk() else err -> if true { err } "
            "else { \"x\" }\n      println(s) }\n"
            "    println(allocLive())\n"
            "    { val s = mk() else err -> if false { err } "
            "else { \"x\" }\n      println(s) }\n"
            "    println(allocLive())\n"
            "    { val e = \"a\" + strOf(1)\n"
            "      val s = if false { e } else { \"x\" }\n"
            "      println(s) }\n"
            "    println(allocLive())\n"
            "    { val e = \"a\" + strOf(1)\n"
            "      val s = match 2 { 1 => e, _ => \"x\" }\n"
            "      println(s) }\n"
            "    println(allocLive())\n"
            "    { val e = \"a\" + strOf(1)\n"
            "      val b = false && take(e)\n      println(b) }\n"
            "    println(allocLive())\n"
            "    { val e = \"a\" + strOf(1)\n"
            "      val b = true || take(e)\n      println(b) }\n"
            "    println(allocLive())\n"
            "    { var s = \"a\" + strOf(1)\n"
            "      s = if false { s } else { \"x\" }\n"
            "      println(s) }\n"
            "    println(allocLive())\n"
            "    { val b = Bag { name: \"a\" + strOf(1), n: 1 }\n"
            "      val c = if false { b } else "
            "{ Bag { name: \"x\", n: 2 } }\n"
            "      println(c.name) }\n"
            "    println(allocLive())\n"
            "    { val o: Option<str> = Some(\"a\" + strOf(1))\n"
            "      val s = if false { o.unwrap() } else { \"x\" }\n"
            "      println(s) }\n"
            "    println(allocLive())\n"
            "}\n", "run")
        self.assertEqual(r.returncode, 0, r.stderr)
        zeros = [ln for ln in r.stdout.splitlines() if ln == "0"]
        self.assertEqual(len(zeros), 11, r.stdout)


if __name__ == "__main__":
    unittest.main()
