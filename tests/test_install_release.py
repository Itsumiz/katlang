"""install.sh / release.sh strictness + installed-layout CLI.

Before: `install.sh --prefix` died with the shell's raw
"parameter not set", --prefix= silently meant /bin, duplicates and
--prefix/--system conflicts last-won, --help masked bad args, and an
install had no `kat`/`kat_lsp` at all (no kat new/run/lsp).
`release.sh --help` built kat---help-*.tar.gz and overwrote
kat-latest; a version with / escaped dist/ into its rm -rf.
"""
import os
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def sh(script, *args, env=None):
    e = dict(os.environ)
    e.update(env or {})
    return subprocess.run(["sh", os.path.join(ROOT, script), *args],
                          capture_output=True, text=True, env=e, cwd=ROOT)


class InstallArgs(unittest.TestCase):
    def test_missing_and_empty_values(self):
        for args in (["--prefix"], ["--prefix="], ["--version"],
                     ["--version="]):
            r = sh("install.sh", *args)
            self.assertEqual(r.returncode, 2, args)
            self.assertIn("needs a", r.stderr)
            self.assertNotIn("parameter not set", r.stderr)

    def test_duplicates_conflicts_and_help(self):
        for args, needle in (
                (["--prefix", "/tmp/a", "--prefix=/tmp/b"], "given twice"),
                (["--version", "1", "--version", "2"], "given twice"),
                (["--prefix", "/tmp/a", "--system"], "conflict"),
                (["--system", "--prefix", "/tmp/a"], "conflict"),
                (["--help", "extra"], "takes no other arguments"),
                (["--bogus"], "unknown option --bogus")):
            r = sh("install.sh", *args)
            self.assertEqual(r.returncode, 2, args)
            self.assertIn(needle, r.stderr)

    def test_version_cannot_escape(self):
        for v in ("../evil", "a/b", "..", ".hidden"):
            r = sh("install.sh", "--version", v)
            self.assertEqual(r.returncode, 2, v)
            self.assertIn("invalid version", r.stderr)


class ReleaseArgs(unittest.TestCase):
    def test_help_builds_nothing(self):
        r = sh("release.sh", "--help")
        self.assertEqual(r.returncode, 0)
        self.assertIn("usage: release.sh", r.stdout)
        self.assertFalse(os.path.exists(
            os.path.join(ROOT, "dist", "kat---help-linux-x86_64.tar.gz")))

    def test_extra_and_escaping_versions(self):
        for args in (["a", "b"], ["../../evil"], ["--help", "x"], [""]):
            r = sh("release.sh", *args)
            self.assertEqual(r.returncode, 2, args)


class InstalledLayout(unittest.TestCase):
    def test_installed_kat_and_lsp_work(self):
        with tempfile.TemporaryDirectory() as td:
            prefix = os.path.join(td, "prefix")
            r = sh("install.sh", "--prefix", prefix,
                   env={"HOME": td})
            self.assertEqual(r.returncode, 0, r.stderr)
            for tool in ("kat", "katc", "katpkg", "katbind", "kat_lsp"):
                self.assertTrue(os.access(
                    os.path.join(prefix, "bin", tool), os.X_OK), tool)
            src = os.path.join(td, "h.kat")
            with open(src, "w") as f:
                f.write('#strict\nfn main() { println("installed ok") }\n')
            r = subprocess.run([os.path.join(prefix, "bin", "kat"),
                                "run", src], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("installed ok", r.stdout)
            # LSP finds the extensionless installed katc beside it and
            # exits cleanly on EOF instead of "katc.py not found".
            r = subprocess.run([os.path.join(prefix, "bin", "kat"), "lsp"],
                               input="", capture_output=True, text=True,
                               timeout=10)
            self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
