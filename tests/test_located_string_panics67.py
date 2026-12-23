#!/usr/bin/env python3
"""Slice 67: located string-size panics, both backends.

Slices 64-66 located arithmetic/method/channel/lock panics, but
the 256MiB string ceilings still printed bare: replace/repeat/
padStart/padEnd results too large gave "kat: panic: <msg>" with
no site. Now they carry the exact call site
("kat: panic: <file>:<line>: <msg>", exit 101), byte-identical
on C99 and LLVM, including an imported file. Runtime-internal
callers of the C helpers keep the plain form.
"""
import os, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

# name -> (body after #strict, panic line, message)
PANICS = {
    "repeat": (
        "fn main() {\n"
        "    println(len(repeat(\"abcd\", 9223372036854775807)))\n"
        "}\n",
        3, "repeat result too large"),
    "replace": (
        "fn main() {\n"
        "    val big = repeat(\"x\", 100000)\n"
        "    println(len(replace(big, \"x\", big)))\n"
        "}\n",
        4, "replace result too large"),
    "pad_start": (
        "fn main() {\n"
        "    println(len(padStart(\"x\", 268435457, \" \")))\n"
        "}\n",
        3, "pad result too large"),
    "pad_end": (
        "fn main() {\n"
        "    println(len(padEnd(\"x\", 9223372036854775807,"
        " \" \")))\n"
        "}\n",
        3, "pad result too large"),
}

OK_BODY = """fn main() {
    println(replace("a-b", "-", "+") + repeat("z", 2) +
            padStart("x", 3, "0") + padEnd("y", 3, "."))
    println(allocLive())
}
"""
OK_EXPECTED = "a+bzz00xy..\n0\n"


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


class LocatedStringPanics67(unittest.TestCase):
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
                        self.assertEqual(r.stdout, "")
                        self.assertEqual(
                            r.stderr,
                            f"kat: panic: {path}:{line}: {msg}\n")
                        outputs.append(r.stderr.replace(path,
                                                        "<file>"))
            self.assertEqual(outputs[0], outputs[1])

    def test_imported_file_location(self):
        lib = ("#strict\npub fn boom() {\n"
               "    println(len(repeat(\"abcd\","
               " 9223372036854775807)))\n}\n")
        main = ("#strict\nimport \"lib.kat\"\nfn main() {\n"
                "    boom()\n}\n")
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
                        f"kat: panic: {lib_path}:3: "
                        "repeat result too large\n")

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
