#!/usr/bin/env python3
"""Slice 65: located Vec/Map method panics, both backends.

Slice 64 located operator/index/unwrap panics but method
panics stayed bare: Vec.get/set/pop/first/last/insert/remove/
swapRemove/swap and Map.get printed "kat: panic: <msg>" with
no site. Now they carry the exact call site
("kat: panic: <file>:<line>: <msg>", exit 101), byte-identical
on C99 and LLVM, including the retained-copy (str element)
and &T view paths and an imported file. Channel/lock misuse
panics stay bare on both backends for now.
"""
import os, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

# name -> (body lines after #strict, panic line, message)
PANICS = {
    "vec_get": (
        "fn main() {\n    var v: Vec<i64> = Vec.new()\n"
        "    v.push(1)\n    println(v.get(5))\n}\n",
        5, "index 5 out of bounds for array of length 1"),
    "vec_get_str_retained": (
        "fn main() {\n    var v: Vec<str> = Vec.new()\n"
        "    v.push(\"a\")\n    println(v.get(5))\n}\n",
        5, "index 5 out of bounds for array of length 1"),
    "vec_set": (
        "fn main() {\n    var v: Vec<i64> = Vec.new()\n"
        "    v.set(0, 9)\n}\n",
        4, "index 0 out of bounds for array of length 0"),
    "vec_pop_empty": (
        "fn main() {\n    var v: Vec<i64> = Vec.new()\n"
        "    println(v.pop())\n}\n",
        4, "pop from empty Vec"),
    "vec_first_empty": (
        "fn main() {\n    val v: Vec<i64> = Vec.new()\n"
        "    println(v.first())\n}\n",
        4, "first of empty Vec"),
    "vec_last_empty_str": (
        "fn main() {\n    val v: Vec<str> = Vec.new()\n"
        "    println(v.last())\n}\n",
        4, "last of empty Vec"),
    "vec_insert": (
        "fn main() {\n    var v: Vec<i64> = Vec.new()\n"
        "    v.push(1)\n    v.insert(9, 2)\n}\n",
        5, "insert index out of bounds for Vec"),
    "vec_remove": (
        "fn main() {\n    var v: Vec<i64> = Vec.new()\n"
        "    println(v.remove(0))\n}\n",
        4, "index 0 out of bounds for array of length 0"),
    "vec_swap_remove": (
        "fn main() {\n    var v: Vec<i64> = Vec.new()\n"
        "    println(v.swapRemove(0))\n}\n",
        4, "index 0 out of bounds for array of length 0"),
    "vec_swap": (
        "fn main() {\n    var v: Vec<i64> = Vec.new()\n"
        "    v.push(1)\n    v.swap(0, 7)\n}\n",
        5, "index 7 out of bounds for array of length 1"),
    "map_get": (
        "fn main() {\n    val m: Map<str, i64> = Map.new()\n"
        "    println(m.get(\"nope\"))\n}\n",
        4, "Map key not found"),
    "map_get_str_retained": (
        "fn main() {\n    val m: Map<str, str> = Map.new()\n"
        "    println(m.get(\"nope\"))\n}\n",
        4, "Map key not found"),
}

OK_BODY = """fn main() {
    var v: Vec<i64> = Vec.new()
    v.push(3)
    v.push(1)
    v.insert(1, 2)
    v.swap(0, 2)
    v.set(1, 9)
    println(v.get(0))
    println(v.first())
    println(v.last())
    println(v.pop())
    println(v.remove(0))
    println(v.swapRemove(0))
    var m: Map<str, i64> = Map.new()
    m.set("a", 42)
    println(m.get("a"))
    println(allocLive())
}
"""
OK_EXPECTED = "1\n1\n3\n3\n1\n9\n42\n2\n"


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


class LocatedMethodPanics65(unittest.TestCase):
    def test_located_method_panics_both_backends(self):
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
               "    var v: Vec<i64> = Vec.new()\n"
               "    return v.pop()\n}\n")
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
                        "pop from empty Vec\n")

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
