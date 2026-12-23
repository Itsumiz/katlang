#!/usr/bin/env python3
"""Slice 100: capture mutation diagnostics tell the truth.

Assigning to a captured name in #strict used to say "'n' is a
val (immutable); use var to mutate" even when the outer binding
was a var -- the capture binding is an immutable copy/borrow,
not a val the user wrote. It now names the capture and its mode
(copy/borrow/move) with a fix hint, for assign, compound assign,
++/--, field assign, and swap.

In #nonstrict the same code compiles and mutates the closure's
own copy (outer binding unchanged -- unlike Go/JS capture by
reference), silently. It now warns W_CAPTURE_MUT once per
capture. Borrow captures alias the outer value and mutating
methods on copy captures are handles (chan send), so neither
warns; a shadowing local is not a capture.
"""
import os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]


def check(src, td, mode="#strict"):
    path = os.path.join(td, "prog.kat")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(mode + "\n" + src)
    return subprocess.run(KATC + ["check", path],
                          capture_output=True, text=True, timeout=60)


def run(src, td, mode="#nonstrict"):
    path = os.path.join(td, "prog.kat")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(mode + "\n" + src)
    return subprocess.run(KATC + ["run", path],
                          capture_output=True, text=True, timeout=60)


class StrictCaptureError(unittest.TestCase):
    def assert_capture_error(self, src, mode_word):
        with tempfile.TemporaryDirectory() as td:
            r = check(src, td)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("error[E_IMMUTABLE]", r.stderr)
        self.assertIn("captured by this closure", r.stderr)
        self.assertIn(mode_word, r.stderr)
        self.assertNotIn("is a val", r.stderr)

    def test_copy_capture_assign(self):
        self.assert_capture_error(
            "fn main() {\n"
            "    var n = 0\n"
            "    val inc = |x: i64| { n = n + x; return n }\n"
            "    println(inc(5))\n"
            "}\n", "a copy of the outer value")

    def test_copy_capture_incdec_and_compound(self):
        self.assert_capture_error(
            "fn main() {\n"
            "    var n = 0\n"
            "    val inc = || { n++; return n }\n"
            "    println(inc())\n"
            "}\n", "a copy of the outer value")
        self.assert_capture_error(
            "fn main() {\n"
            "    var n = 0\n"
            "    val inc = || { n += 1; return n }\n"
            "    println(inc())\n"
            "}\n", "a copy of the outer value")

    def test_borrow_capture_field_assign(self):
        self.assert_capture_error(
            "struct Cat { name: str }\n"
            "fn main() {\n"
            "    var c = Cat { name: \"mimi\" }\n"
            "    val rename = || { c.name = \"x\"; return c.name }\n"
            "    println(rename())\n"
            "}\n", "an immutable borrow of the outer value")

    def test_move_capture_assign(self):
        self.assert_capture_error(
            "fn main() {\n"
            "    var s = \"hi\"\n"
            "    val f = move || { s = s + \"!\"; return s }\n"
            "    println(f())\n"
            "}\n", "moved into the closure")

    def test_copy_capture_swap(self):
        self.assert_capture_error(
            "fn main() {\n"
            "    var n = 0\n"
            "    var m = 1\n"
            "    val f = || { swap(n, m); return n }\n"
            "    println(f())\n"
            "}\n", "a copy of the outer value")

    def test_plain_val_still_says_val(self):
        with tempfile.TemporaryDirectory() as td:
            r = check("fn main() {\n"
                      "    val n = 0\n"
                      "    n = 1\n"
                      "}\n", td)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("'n' is a val (immutable)", r.stderr)


class NonstrictCaptureWarning(unittest.TestCase):
    def test_copy_capture_mutation_warns_once_and_runs(self):
        src = ("fn main() {\n"
               "    var n = 0\n"
               "    val inc = |x: i64| { n = n + x; n += 1; "
               "return n }\n"
               "    println(inc(5))\n"
               "    println(n)\n"
               "}\n")
        with tempfile.TemporaryDirectory() as td:
            r = run(src, td)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "6\n0\n")
        self.assertEqual(r.stderr.count("W_CAPTURE_MUT"), 1,
                         r.stderr)
        self.assertIn("outer 'n' will not change", r.stderr)

    def test_borrow_capture_field_mutation_is_silent(self):
        src = ("struct Cat { name: str }\n"
               "fn main() {\n"
               "    var c = Cat { name: \"mimi\" }\n"
               "    val rename = || { c.name = \"x\"; "
               "return c.name }\n"
               "    println(rename())\n"
               "    println(c.name)\n"
               "}\n")
        with tempfile.TemporaryDirectory() as td:
            r = run(src, td)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("W_CAPTURE_MUT", r.stderr)

    def test_chan_handle_send_is_silent(self):
        src = ("fn main() {\n"
               "    val msgs = chan<i64>()\n"
               "    spawn { msgs.send(7) }\n"
               "    println(msgs.recv())\n"
               "}\n")
        with tempfile.TemporaryDirectory() as td:
            r = check(src, td, mode="#nonstrict")
        self.assertNotIn("W_CAPTURE_MUT", r.stderr)

    def test_shadowing_local_is_silent(self):
        src = ("fn main() {\n"
               "    var n = 0\n"
               "    val f = || { var n = 10; n += 1; return n }\n"
               "    println(f())\n"
               "    println(n)\n"
               "}\n")
        with tempfile.TemporaryDirectory() as td:
            r = run(src, td)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "11\n0\n")
        self.assertNotIn("W_CAPTURE_MUT", r.stderr)

    def test_capture_read_marks_outer_used(self):
        src = ("fn main() {\n"
               "    val n = 41\n"
               "    val f = || n + 1\n"
               "    println(f())\n"
               "}\n")
        with tempfile.TemporaryDirectory() as td:
            r = check(src, td, mode="#nonstrict")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("W_UNUSED", r.stderr)

    def test_explain_registered(self):
        r = subprocess.run(KATC + ["explain", "W_CAPTURE_MUT"],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("capture", r.stdout.lower())


if __name__ == "__main__":
    unittest.main()
