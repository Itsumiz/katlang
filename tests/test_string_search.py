#!/usr/bin/env python3
"""String search/replace/repeat stdlib: indexOf (byte index, -1 when
absent, empty needle matches at 0), replace (all non-overlapping, one
allocation, empty from = unchanged copy), repeat (n <= 0 = "", huge
results panic instead of overflowing). Pure helpers: native + WASM.
python3 -m unittest tests.test_string_search -v
"""
import os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]


def run_src(src, extra=()):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as f:
            f.write(src)
        return subprocess.run(KATC + ["run", path] + list(extra),
                              capture_output=True, timeout=60)


class StringSearch(unittest.TestCase):
    def assert_run(self, src, expected):
        r = run_src(src)
        self.assertEqual(r.returncode, 0,
                         f"{src}\n{r.stdout!r}\n{r.stderr!r}")
        self.assertEqual(r.stdout.decode("utf-8").strip(), expected)

    def test_index_of(self):
        self.assert_run(
            'fn main() { println(indexOf("hello kat", "kat"));'
            ' println(indexOf("hello", "z"));'
            ' println(indexOf("hello", ""));'
            ' println(indexOf("", "x"));'
            ' println(indexOf("aaaa", "aa")); }',
            "6\n-1\n0\n-1\n0")

    def test_index_of_byte_index_utf8(self):
        # 🎀 is 4 bytes: "x" sits at byte 4, consistent with len/substring.
        self.assert_run(
            'fn main() { println(indexOf("\U0001F380x", "x"));'
            ' println(substring("\U0001F380x",'
            ' indexOf("\U0001F380x", "x"), 1)); }',
            "4\nx")

    def test_replace_all_non_overlapping(self):
        self.assert_run(
            'fn main() { println(replace("aaa", "aa", "b"));'
            ' println(replace("kat kat", "kat", "🎀"));'
            ' println(replace("hello", "z", "q"));'
            ' println(replace("hello", "", "q"));'
            ' println(replace("a-b-c", "-", "")); }',
            "ba\n🎀 🎀\nhello\nhello\nabc")

    def test_replace_grows_and_shrinks(self):
        self.assert_run(
            'fn main() { println(replace("x", "x", "longer"));'
            ' println(len(replace("ababab", "ab", "c"))); }',
            "longer\n3")

    def test_repeat(self):
        self.assert_run(
            'fn main() { println(repeat("ab", 3));'
            ' println(len(repeat("ab", 0)));'
            ' println(len(repeat("ab", -5)));'
            ' println(len(repeat("", 100)));'
            ' println(repeat("🎀", 2)); }',
            "ababab\n0\n0\n0\n🎀🎀")

    def test_repeat_huge_panics_not_overflows(self):
        r = run_src('fn main() { println(len(repeat("abcd",'
                    ' 9223372036854775807))); }')
        self.assertEqual(r.returncode, 101, f"{r.stdout!r} {r.stderr!r}")
        self.assertIn(b"repeat result too large", r.stderr)

    def test_replace_huge_panics_not_overflows(self):
        r = run_src('fn main() { val big = repeat("x", 100000);'
                    ' println(len(replace(big, "x", big))); }')
        self.assertEqual(r.returncode, 101, f"{r.stdout!r} {r.stderr!r}")
        self.assertIn(b"replace result too large", r.stderr)

    def test_nonstrict_gc_keeps_results(self):
        # Results are GC heap strings in #nonstrict like other stdlib strs.
        self.assert_run(
            '#nonstrict\nfn main() { var s = "";'
            ' for i in 0..2000 { s = replace("a-b", "-", strOf(i)); }'
            ' println(s); println(repeat("z", 4)); }',
            "a1999b\nzzzz")

    def test_type_error_is_pointed(self):
        r = run_src('fn main() { println(indexOf("a", 1)); }')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(b"E_TYPE", r.stderr + r.stdout)


if __name__ == "__main__":
    unittest.main()
