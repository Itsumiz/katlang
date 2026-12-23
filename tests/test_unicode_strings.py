#!/usr/bin/env python3
"""Unicode string stdlib: chr() encodes a codepoint as UTF-8 (not one
raw byte), substring() never splits a UTF-8 sequence, charCount /
codepointAt give codepoint access over the byte-indexed str, and
toUpper/toLower cover Latin-1/Greek/Cyrillic, not just ASCII.
python3 -m unittest tests.test_unicode_strings -v
"""
import os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]


def run_src(src):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as f:
            f.write(src)
        return subprocess.run(KATC + ["run", path], capture_output=True,
                              timeout=60)


class UnicodeStrings(unittest.TestCase):
    def assert_run(self, src, expected):
        r = run_src(src)
        self.assertEqual(r.returncode, 0,
                         f"{src}\n{r.stdout!r}\n{r.stderr!r}")
        # Output must be valid UTF-8: no split sequences, no raw bytes.
        self.assertEqual(r.stdout.decode("utf-8").strip(), expected)
        return r

    def test_chr_encodes_utf8(self):
        self.assert_run(
            'fn main() { println(chr(65)); println(chr(233));'
            ' println(chr(0x1F380)); println(len(chr(233)));'
            ' println(len(chr(0x1F380))); }',
            "A\né\n\U0001F380\n2\n4")

    def test_chr_invalid_is_empty(self):
        # Negative, surrogate, and > U+10FFFF are not scalar values;
        # chr(0) is "" because Kat str is NUL-terminated.
        self.assert_run(
            'fn main() { println(len(chr(-1))); println(len(chr(0)));'
            ' println(len(chr(55296))); println(len(chr(1114112)));'
            ' println(len(chr(9223372036854775807))); }',
            "0\n0\n0\n0\n0")

    def test_chr_ascii_unchanged(self):
        # kat-tunnel relies on chr(27) etc.
        self.assert_run(
            'fn main() { println(byteAt(chr(27), 0));'
            ' println(chr(126)); }',
            "27\n~")

    def test_substring_never_splits_utf8(self):
        # "héllo": h=0, é=1..2, l=3, l=4, o=5 (byte indices).
        self.assert_run(
            'fn main() { val s = "héllo";'
            ' println(substring(s, 1, 2));'   # exactly é
            ' println(len(substring(s, 1, 1)));'  # half of é -> ""
            ' println(substring(s, 2, 2));'   # starts inside é -> "l"
            ' println(substring(s, 0, 2));'   # ends inside é -> "h"
            ' println(substring(s, 0, 99)); }',
            "é\n0\nl\nh\nhéllo")

    def test_char_count_and_codepoint_at(self):
        self.assert_run(
            'fn main() { val s = "hé\U0001F380";'
            ' println(len(s)); println(charCount(s));'
            ' println(codepointAt(s, 0)); println(codepointAt(s, 1));'
            ' println(codepointAt(s, 3));'
            ' println(codepointAt(s, 2));'    # inside é -> -1
            ' println(codepointAt(s, 99));'   # out of bounds -> -1
            ' println(codepointAt(s, -1));'
            ' println(charCount("")); }',
            "7\n3\n104\n233\n127872\n-1\n-1\n-1\n0")

    def test_case_mapping_beyond_ascii(self):
        self.assert_run(
            'fn main() { println(toUpper("héllo"));'
            ' println(toLower("HÉLLO"));'
            ' println(toUpper("αβγ")); println(toLower("ΑΒΓ"));'
            ' println(toUpper("привет")); println(toLower("ПРИВЕТ"));'
            ' println(toUpper("a×b÷c")); }',  # × ÷ are not letters
            "HÉLLO\nhéllo\nΑΒΓ\nαβγ\nПРИВЕТ\nпривет\nA×B÷C")

    def test_trim_vertical_whitespace(self):
        self.assert_run(
            r'fn main() { println(trim("\x0b\x0c hi \x0b")); }',
            "hi")

    def test_nonstrict_gc_strings_still_work(self):
        self.assert_run(
            '#nonstrict\nfn main() { var s = chr(0x1F380);'
            ' s = s + substring("héllo", 1, 2); println(s);'
            ' println(charCount(s)); }',
            "\U0001F380é\n2")


if __name__ == "__main__":
    unittest.main()
