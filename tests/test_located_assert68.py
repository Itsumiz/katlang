#!/usr/bin/env python3
"""Slice 68: located assert failures, both backends.

Slices 64-67 located the runtime panics, but assert still printed
"assertion failed at line N" with no file -- and N was the global
concatenated-source line, so an assert in an imported file named a
line that does not exist in that file. Now assert prints
"kat: panic: <file>:<line>: assertion failed[: msg]", exit 101,
byte-identical on C99 and LLVM, imported files included. The
message expression still evaluates only on failure.
"""
import os, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]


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


CASES = {
    "with_msg": (
        "fn main() {\n"
        "    val n = 0 - 3\n"
        "    assert(n > 0, \"n must be positive, got {n}\")\n"
        "}\n",
        4, ": assertion failed: n must be positive, got -3"),
    "no_msg": (
        "fn main() {\n"
        "    assert(false)\n"
        "}\n",
        3, ": assertion failed"),
}


class LocatedAssert68(unittest.TestCase):
    def test_located_assert_both_backends_modes(self):
        for name, (body, line, tail) in CASES.items():
            for mode in ("#strict", "#nonstrict"):
                outputs = []
                for target in (None, "llvm"):
                    with self.subTest(case=name, mode=mode,
                                      target=target or "c99"):
                        with tempfile.TemporaryDirectory() as td:
                            path, r = build_and_run(
                                mode + "\n" + body, target, td)
                            self.assertEqual(
                                r.returncode, 101,
                                r.stdout + r.stderr)
                            self.assertEqual(r.stdout, "")
                            self.assertEqual(
                                r.stderr,
                                f"kat: panic: {path}:{line}"
                                f"{tail}\n")
                            outputs.append(
                                r.stderr.replace(path, "<file>"))
                self.assertEqual(outputs[0], outputs[1])

    def test_imported_file_location(self):
        lib = ("#strict\npub fn checkIt() {\n"
               "    assert(false, \"from lib\")\n}\n")
        main = ("#strict\nimport \"lib.kat\"\nfn main() {\n"
                "    checkIt()\n}\n")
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
                        "assertion failed: from lib\n")

    def test_happy_path_message_not_evaluated(self):
        src = ("#strict\n"
               "fn boom() -> str { println(\"EVALUATED\"); "
               "return \"x\"; }\n"
               "fn main() {\n"
               "    assert(true, boom())\n"
               "    assert(1 + 1 == 2)\n"
               "    println(\"ok\")\n"
               "    println(allocLive())\n"
               "}\n")
        for target in (None, "llvm"):
            with self.subTest(target=target or "c99"):
                with tempfile.TemporaryDirectory() as td:
                    _path, r = build_and_run(src, target, td)
                    self.assertEqual(r.returncode, 0,
                                     r.stdout + r.stderr)
                    self.assertEqual(r.stdout, "ok\n0\n")
                    self.assertEqual(r.stderr, "")


if __name__ == "__main__":
    unittest.main()
