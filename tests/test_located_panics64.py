#!/usr/bin/env python3
"""Slice 64: located panics, both backends.

SPEC promises panics print a clean Kat message with the source
location, but only panic() itself did: division/modulo by zero,
INT64_MIN / -1, bad shift counts, array/Vec index out of bounds,
Map index on a missing key, and unwrap/expect of None/Err all
printed a bare "kat: panic: <msg>" with no file or line, on C99
and LLVM alike. Now those carry the exact Kat site
("kat: panic: <file>:<line>: <msg>", exit 101), byte-identical
on both backends, including through an imported file. Method
panics (Vec.get/pop/first, ...) stay plain for now, matching
on both backends.
"""
import os, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

# name -> (body lines after #strict, panic line, message)
PANICS = {
    "div_zero": (
        "fn main() {\n    var z = 0\n    println(10 / z)\n}\n",
        4, "division by zero"),
    "mod_zero": (
        "fn main() {\n    var z = 0\n    println(10 % z)\n}\n",
        4, "modulo by zero"),
    "div_overflow": (
        "fn main() {\n    var m = -9223372036854775807 - 1\n"
        "    var n = 0 - 1\n    println(m / n)\n}\n",
        5, "division overflow: INT64_MIN / -1"),
    "mod_overflow": (
        "fn main() {\n    var m = -9223372036854775807 - 1\n"
        "    var n = 0 - 1\n    println(m % n)\n}\n",
        5, "modulo overflow: INT64_MIN % -1"),
    "shift_big": (
        "fn main() {\n    var n = 64\n    println(1 << n)\n}\n",
        4, "shift count out of range (0..=63)"),
    "shift_negative_assign": (
        "fn main() {\n    var x = 1\n    var n = 0 - 1\n"
        "    x >>= n\n    println(x)\n}\n",
        5, "shift count out of range (0..=63)"),
    "compound_div": (
        "fn main() {\n    var x = 10\n    var z = 0\n"
        "    x /= z\n    println(x)\n}\n",
        5, "division by zero"),
    "map_compound_div": (
        "fn main() {\n    var m: Map<str, i64> = Map.new()\n"
        "    m[\"a\"] = 10\n    var z = 0\n    m[\"a\"] /= z\n"
        "    println(m[\"a\"])\n}\n",
        6, "division by zero"),
    "array_index": (
        "fn main() {\n    val xs = [1, 2]\n    println(xs[7])\n}\n",
        4, "index 7 out of bounds for array of length 2"),
    "array_index_write": (
        "fn main() {\n    var xs = [1, 2]\n    xs[0 - 1] = 9\n}\n",
        4, "index -1 out of bounds for array of length 2"),
    "vec_index": (
        "fn main() {\n    var v: Vec<i64> = Vec.new()\n"
        "    v.push(1)\n    println(v[5])\n}\n",
        5, "index 5 out of bounds for array of length 1"),
    "vec_index_write": (
        "fn main() {\n    var v: Vec<i64> = Vec.new()\n"
        "    v.push(1)\n    v[5] = 9\n}\n",
        5, "index 5 out of bounds for array of length 1"),
    "map_index": (
        "fn main() {\n    val m: Map<str, i64> = Map.new()\n"
        "    println(m[\"nope\"])\n}\n",
        4, "Map key not found"),
    "unwrap_none": (
        "fn main() {\n    val o: Option<i64> = None\n"
        "    println(o.unwrap())\n}\n",
        4, "unwrap of None"),
    "unwrap_err": (
        "fn main() {\n    val r: Result<i64, str> = Err(\"bad\")\n"
        "    println(r.unwrap())\n}\n",
        4, "unwrap of Err"),
    "expect_none": (
        "fn main() {\n    val o: Option<i64> = None\n"
        "    println(o.expect(\"need it\"))\n}\n",
        4, "need it"),
    "in_called_fn": (
        "fn boom() -> i64 {\n    var z = 0\n    return 1 / z\n}\n"
        "fn main() {\n    println(boom())\n}\n",
        4, "division by zero"),
}

OK_BODY = """fn main() {
    var xs = [10, 20]
    xs[1] /= 4
    println(xs[1])
    println(7 % 3)
    println(1 << 10)
    {
        var v: Vec<i64> = Vec.new()
        v.push(3)
        println(v[0])
    }
    val o: Option<i64> = Some(9)
    println(o.unwrap())
    println(allocLive())
}
"""
OK_EXPECTED = "5\n1\n1024\n3\n9\n0\n"


def build_and_run(src, target, td, name="prog.kat"):
    path = os.path.join(td, name)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(src)
    exe = os.path.join(td, "prog")
    args = ["build", path, "-o", exe]
    if target:
        args += ["--target", target]
    r = subprocess.run(KATC + args, capture_output=True,
                       text=True, timeout=120, cwd=td)
    if r.returncode != 0:
        return path, r
    return path, subprocess.run([exe], capture_output=True,
                                text=True, timeout=30, cwd=td,
                                stdin=subprocess.DEVNULL)


class LocatedPanics64(unittest.TestCase):
    def test_located_panics_both_backends(self):
        for name, (body, line, msg) in PANICS.items():
            outputs = []
            for target in (None, "llvm"):
                with self.subTest(case=name,
                                  target=target or "c99"):
                    with tempfile.TemporaryDirectory() as td:
                        path, r = build_and_run(
                            "#strict\n" + body, target, td)
                        self.assertEqual(r.returncode, 101,
                                         r.stdout + r.stderr)
                        self.assertEqual(
                            r.stderr,
                            f"kat: panic: {path}:{line}: {msg}\n")
                        outputs.append(r.stderr.replace(path,
                                                        "<file>"))
            self.assertEqual(outputs[0], outputs[1])

    def test_imported_file_location(self):
        lib = ("#strict\npub fn boom() -> i64 {\n"
               "    var z = 0\n    return 1 / z\n}\n")
        main = ("#strict\nimport \"lib.kat\"\nfn main() {\n"
                "    println(boom())\n}\n")
        for target in (None, "llvm"):
            with self.subTest(target=target or "c99"):
                with tempfile.TemporaryDirectory() as td:
                    with open(os.path.join(td, "lib.kat"),
                              "w", encoding="utf-8") as fh:
                        fh.write(lib)
                    _path, r = build_and_run(main, target, td,
                                             "main.kat")
                    lib_path = os.path.join(td, "lib.kat")
                    self.assertEqual(r.returncode, 101,
                                     r.stdout + r.stderr)
                    self.assertEqual(
                        r.stderr,
                        f"kat: panic: {lib_path}:4: "
                        "division by zero\n")

    def test_method_panic_located_both_backends(self):
        body = ("fn main() {\n    var v: Vec<i64> = Vec.new()\n"
                "    v.push(1)\n    println(v.get(5))\n}\n")
        for target in (None, "llvm"):
            with self.subTest(target=target or "c99"):
                with tempfile.TemporaryDirectory() as td:
                    path, r = build_and_run("#strict\n" + body,
                                            target, td)
                    self.assertEqual(r.returncode, 101,
                                     r.stdout + r.stderr)
                    self.assertEqual(
                        r.stderr,
                        f"kat: panic: {path}:5: index 5 out of "
                        "bounds for array of length 1\n")

    def test_happy_path_unchanged(self):
        for target in (None, "llvm"):
            with self.subTest(target=target or "c99"):
                with tempfile.TemporaryDirectory() as td:
                    _path, r = build_and_run("#strict\n" + OK_BODY,
                                             target, td)
                    self.assertEqual(r.returncode, 0,
                                     r.stdout + r.stderr)
                    self.assertEqual(r.stdout, OK_EXPECTED)


if __name__ == "__main__":
    unittest.main()
