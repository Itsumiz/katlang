import os
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent


class MakefileTest(unittest.TestCase):
    def test_katc_invoked_via_python3_not_exec_bit(self):
        # katc.py rewrites (editor/loop) can strip the +x bit; the gate
        # must not depend on it. Regression: make check died with
        # "Permission denied" on every example while katc.py itself was fine.
        makefile = (ROOT / "Makefile").read_text()
        self.assertNotIn("./katc.py", makefile)
        self.assertIn("python3 katc.py check", makefile)

    def test_katc_py_is_executable_for_direct_use(self):
        self.assertTrue(os.access(ROOT / "katc.py", os.X_OK))


if __name__ == "__main__":
    unittest.main()
