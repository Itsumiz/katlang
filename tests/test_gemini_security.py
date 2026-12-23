"""Security fixes from the 2026-12-24 Gemini review of Kat:
katpkg tar symlink traversal, git flag injection, lockfile pins never
verified, katbind null-handle dereference. Each test attacks the old
hole and proves the legit path still works."""
import hashlib, io, os, shutil, subprocess, sys, tarfile, tempfile
import unittest, zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import katpkg  # noqa: E402
import katbind  # noqa: E402

KATBIND = os.path.join(ROOT, "katbind.py")


def make_tar(members):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for name, data, link in members:
            ti = tarfile.TarInfo(name)
            if link is not None:
                ti.type = tarfile.SYMTYPE
                ti.linkname = link
                t.addfile(ti)
            else:
                ti.size = len(data)
                t.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


class TestArchiveExtraction(unittest.TestCase):
    def test_tar_symlink_write_through_blocked(self):
        with tempfile.TemporaryDirectory() as td:
            outside = os.path.join(td, "outside")
            dest = os.path.join(td, "dest")
            os.makedirs(outside)
            os.makedirs(dest)
            blob = make_tar([("evil", None, outside),
                             ("evil/pwned.txt", b"PWNED", None)])
            with self.assertRaises(katpkg.PkgError):
                katpkg._extract(blob, "x.tar.gz", dest)
            self.assertFalse(os.path.exists(
                os.path.join(outside, "pwned.txt")))

    def test_tar_dotdot_and_absolute_blocked(self):
        with tempfile.TemporaryDirectory() as td:
            dest = os.path.join(td, "dest")
            os.makedirs(dest)
            for name in ("../escape.txt", "/tmp/escape.txt"):
                blob = make_tar([(name, b"x", None)])
                with self.assertRaises(katpkg.PkgError):
                    katpkg._extract(blob, "x.tar.gz", dest)

    def test_zip_symlink_blocked(self):
        with tempfile.TemporaryDirectory() as td:
            dest = os.path.join(td, "dest")
            os.makedirs(dest)
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as z:
                info = zipfile.ZipInfo("evil")
                info.external_attr = 0o120777 << 16
                z.writestr(info, td)
                z.writestr("evil/pwned.txt", "PWNED")
            with self.assertRaises(katpkg.PkgError):
                katpkg._extract(buf.getvalue(), "x.zip", dest)
            self.assertFalse(os.path.exists(
                os.path.join(td, "pwned.txt")))

    def test_legit_tarball_still_extracts(self):
        with tempfile.TemporaryDirectory() as td:
            dest = os.path.join(td, "dest")
            os.makedirs(dest)
            blob = make_tar([("pkg.kat", b"#strict\n", None),
                             ("sub/util.kat", b"#strict\n", None)])
            katpkg._extract(blob, "x.tar.gz", dest)
            self.assertTrue(os.path.exists(os.path.join(dest, "pkg.kat")))
            self.assertTrue(os.path.exists(
                os.path.join(dest, "sub", "util.kat")))


class TestGitSpec(unittest.TestCase):
    def test_flag_shaped_git_and_rev_rejected(self):
        for git, rev in [("--upload-pack=touch /tmp/pwn", None),
                         ("-c", None),
                         ("ext::sh -c id", None),
                         ("fd::1", None),
                         ("https://example.com/x.git", "--force"),
                         ("https://example.com/x.git", "-f"),
                         ("https://example.com/x.git", "a b")]:
            with self.assertRaises(katpkg.PkgError, msg=(git, rev)):
                katpkg._check_git_spec(git, rev)
        katpkg._check_git_spec("https://example.com/x.git", "main")
        katpkg._check_git_spec("git@github.com:a/b.git", "v1.0.0")
        katpkg._check_git_spec("/local/path/repo", "HEAD~1")

    @unittest.skipUnless(shutil.which("git"), "needs git")
    def test_local_git_clone_and_rev_still_work(self):
        with tempfile.TemporaryDirectory() as td:
            repo = os.path.join(td, "repo")
            os.makedirs(repo)
            def git(*a):
                subprocess.run(["git", "-C", repo] + list(a), check=True,
                               capture_output=True, text=True,
                               env=dict(os.environ,
                                        GIT_AUTHOR_NAME="t",
                                        GIT_AUTHOR_EMAIL="t@t",
                                        GIT_COMMITTER_NAME="t",
                                        GIT_COMMITTER_EMAIL="t@t"))
            git("init", "--quiet", "-b", "main")
            with open(os.path.join(repo, "cool.kat"), "w") as f:
                f.write("#strict\n")
            git("add", ".")
            git("commit", "--quiet", "-m", "one")
            dest = os.path.join(td, "dest")
            rec = katpkg._fetch(
                {"name": "cool", "git": repo, "rev": "main"},
                td, dest, td)
            self.assertTrue(os.path.exists(
                os.path.join(dest, "cool.kat")))
            self.assertEqual(rec["rev"], "main")
            self.assertTrue(rec["commit"])
            # Same identity, wrong pinned commit: refused, dest gone.
            locked = dict(rec, commit="0" * 40)
            with self.assertRaises(katpkg.PkgError) as cm:
                katpkg._fetch({"name": "cool", "git": repo,
                               "rev": "main"}, td, dest, td,
                              locked=locked)
            self.assertIn("commit mismatch", cm.exception.msg)
            self.assertFalse(os.path.exists(dest))
            # Changed rev re-locks intentionally (no mismatch error).
            rec2 = katpkg._fetch(
                {"name": "cool", "git": repo, "rev": "HEAD"},
                td, dest, td, locked=locked)
            self.assertEqual(rec2["commit"], rec["commit"])


class TestLockfileVerify(unittest.TestCase):
    def _fetch_tarball(self, blob, dest, locked=None):
        url = "https://example.com/cool-0.1.0.tar.gz"
        fake = mock.MagicMock()
        fake.__enter__.return_value.read.return_value = blob
        with mock.patch.object(katpkg.urllib.request, "urlopen",
                               return_value=fake):
            return katpkg._fetch(
                {"name": "cool", "version": "0.1.0", "tarball": url},
                ".", dest, ".", locked=locked)

    def test_tampered_tarball_refused_before_landing(self):
        good = make_tar([("cool.kat", b"#strict\n", None)])
        evil = make_tar([("cool.kat", b"#strict\n// evil\n", None)])
        with tempfile.TemporaryDirectory() as td:
            dest = os.path.join(td, "cool")
            rec = self._fetch_tarball(good, dest)
            self.assertEqual(rec["sha256"],
                             hashlib.sha256(good).hexdigest())
            with open(os.path.join(dest, "cool.kat")) as f:
                before = f.read()
            with self.assertRaises(katpkg.PkgError) as cm:
                self._fetch_tarball(evil, dest, locked=rec)
            self.assertIn("sha256 mismatch", cm.exception.msg)
            with open(os.path.join(dest, "cool.kat")) as f:
                self.assertEqual(f.read(), before)  # untouched
            # Same bytes again: fine. New version: re-locks.
            self._fetch_tarball(good, dest, locked=rec)
            rec2 = dict(rec, version="0.2.0")
            self._fetch_tarball(evil, dest, locked=rec2)

    def test_non_http_tarball_refused(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(katpkg.PkgError):
                katpkg._fetch(
                    {"name": "cool", "tarball": "file:///etc/passwd"},
                    ".", os.path.join(td, "cool"), ".")


class TestKatbindNullHandle(unittest.TestCase):
    SPEC = ("lib boom\nheader <vector>\nheader <cstdint>\n"
            "link stdc++\n"
            "class Boom = std::vector<int64_t>\n"
            "  ctor new(n: i64)\n"
            "  dtor free()\n"
            "  fn len(self) -> i64 = size\n")

    def test_shim_guards_self(self):
        shim = katbind.gen_shim(katbind.parse_spec(self.SPEC))
        self.assertIn("if (!self)", shim)
        self.assertIn("kat_bind_fail_null", shim)

    @unittest.skipUnless(shutil.which("g++") or shutil.which("clang++"),
                         "needs a C++ compiler")
    def test_throwing_ctor_handle_zero_not_dereferenced(self):
        with tempfile.TemporaryDirectory() as d:
            spec = os.path.join(d, "boom.purr")
            main = os.path.join(d, "main.kat")
            with open(spec, "w") as f:
                f.write(self.SPEC)
            with open(main, "w") as f:
                f.write('#strict\nimport "boom.kat";\n'
                        'fn main() {\n'
                        '    val v: i64 = boomNew(-1);\n'
                        '    println(v);\n'
                        '    println(boomLen(v));\n'
                        '    boomFree(v);\n'
                        '    println("survived");\n}\n')
            out = os.path.join(d, "demo")
            r = subprocess.run(
                [sys.executable, KATBIND, "build", spec, main,
                 "-o", out],
                capture_output=True, text=True, timeout=180, cwd=d)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            r = subprocess.run([out], capture_output=True, text=True,
                               timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout.split(),
                             ["0", "0", "survived"])
            self.assertIn("null handle", r.stderr)


if __name__ == "__main__":
    unittest.main()
