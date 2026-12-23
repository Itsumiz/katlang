#!/usr/bin/env python3
"""str method sugar: s.toUpper() is toUpper(s) for the pure str-first
helpers (contains/trim/split/len/...), receiver borrowed never moved,
chaining works, &str receivers work. File/env builtins stay free
functions. Unknown methods suggest the closest str method instead of
the impossible `impl str` hint (impl on builtin types is forbidden).
python3 -m unittest tests.test_str_methods -v
"""
import os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]


def run_src(src, cmd="run"):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as f:
            f.write(src)
        return subprocess.run(KATC + [cmd, path], capture_output=True,
                              text=True, timeout=60)


class StrMethods(unittest.TestCase):
    def test_chain_and_owner_not_moved(self):
        r = run_src(
            '#strict\nfn main() {\n'
            '    val s = "  Hello, Kaity  "\n'
            '    println(s.trim().toUpper())\n'
            '    println(s.contains("Kaity"))\n'
            '    println(s.trim().len())\n'
            '    println(s)\n}\n')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(),
                         ["HELLO, KAITY", "true", "12",
                          "  Hello, Kaity  "])

    def test_split_parse_substring_borrow_receiver(self):
        r = run_src(
            '#strict\nfn main() {\n'
            '    println("a,b,c".split(",").len())\n'
            '    println("42".parseI64() + 1)\n'
            '    val s = "hello kat"\n'
            '    val r: &str = &s\n'
            '    println(r.substring(6, 9).toUpper())\n'
            '    println("x".repeat(3).replace("x", "y"))\n}\n')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["3", "43", "KAT", "yyy"])

    def test_nonstrict_alias(self):
        r = run_src(
            '#nonstrict\nfn main() {\n'
            '    var s = "hi"\n'
            '    val t = s\n'
            '    println(t.toUpper())\n'
            '    println(s.toUpper())\n}\n')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["HI", "HI"])

    def test_moved_receiver_is_error(self):
        r = run_src(
            '#strict\nfn eat(s: str) { println(s) }\n'
            'fn main() { val s = "hi"; eat(s); println(s.toUpper()) }\n',
            cmd="check")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("use of moved value 's'", r.stderr)

    def test_unknown_method_suggests_str_method(self):
        r = run_src(
            '#strict\nfn main() { val s = "hi"; println(s.toUper()) }\n',
            cmd="check")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("did you mean 'toUpper'?", r.stderr)
        self.assertNotIn("impl str", r.stderr)

    def test_file_builtin_is_not_a_method(self):
        r = run_src(
            '#strict\nfn main() { val s = "hi"; println(s.readFile()) }\n',
            cmd="check")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("str has no method 'readFile'", r.stderr)
        self.assertIn("str methods:", r.stderr)

    def test_method_arity_counts_receiver(self):
        r = run_src(
            '#strict\nfn main() { val s = "hi"; println(s.contains()) }\n',
            cmd="check")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("str.contains takes 1 argument(s), got 0", r.stderr)

    def test_unknown_name_suggests_builtin(self):
        r = run_src('#strict\nfn main() { println(prntln) }\n',
                    cmd="check")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("did you mean 'println'?", r.stderr)


if __name__ == "__main__":
    unittest.main()
