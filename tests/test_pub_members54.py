"""Slice 54: per-field pub + pub methods.

Marking any field pub opts the struct into a private-by-default
field surface; marking any inherent method pub does the same for
methods. No pub field/method keeps the legacy rule (fields and
methods follow their type), so existing packages are unchanged.
Private field read/write/borrow/construct and private method /
associated-fn calls from another file are pointed E_VIS; trait
impl methods take no pub (E_PARSE).
"""
import os, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

LIB = """#strict
pub struct P {
    pub x: i64,
    y: i64,
}
impl P {
    pub fn getX(self) -> i64 { return self.x }
    fn getY(self) -> i64 { return self.y }
    pub fn origin() -> P { return P { x: 0, y: 0 } }
    fn hidden() -> P { return P { x: 9, y: 9 } }
    pub fn sum(self) -> i64 { return self.getY() + self.x }
}
pub fn mk() -> P { return P { x: 1, y: 2 } }
pub struct Q { a: i64, b: i64 }
impl Q {
    fn total(self) -> i64 { return self.a + self.b }
}
pub struct Wrap<T> { pub v: T, tag: i64 }
pub fn mkWrap() -> Wrap<i64> { return Wrap { v: 5, tag: 1 } }
"""


class PubMembers54(unittest.TestCase):
    def run_prog(self, main, cmd="run", files=None):
        with tempfile.TemporaryDirectory() as td:
            for name, text in (files or {"lib.kat": LIB}).items():
                open(os.path.join(td, name), "w").write(text)
            p = os.path.join(td, "main.kat")
            open(p, "w").write(main)
            return subprocess.run(KATC + [cmd, p],
                                  capture_output=True, text=True,
                                  timeout=60)

    def ok(self, main, want):
        r = self.run_prog(main)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, want)

    def vis(self, main, needle):
        r = self.run_prog(main, cmd="check")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("E_VIS", r.stderr)
        self.assertIn(needle, r.stderr)

    def main(self, body):
        return '#strict\nimport "lib.kat"\nfn main() {\n' + body + '\n}\n'

    def test_pub_field_and_method(self):
        self.ok(self.main(
            '    val p = mk()\n'
            '    println(p.x)\n'
            '    println(p.getX())\n'
            '    println(p.sum())\n'
            '    println(P.origin().x)'),
            "1\n1\n3\n0\n")

    def test_private_field_read(self):
        self.vis(self.main(
            '    val p = mk()\n    println(p.y)'), "'P.y' is private")

    def test_private_field_write_and_borrow(self):
        self.vis(self.main(
            '    var p = mk()\n    p.y = 9'), "'P.y' is private")
        self.vis(self.main(
            '    val p = mk()\n    println(&p.y)'),
            "'P.y' is private")

    def test_private_field_construct(self):
        self.vis(self.main(
            '    val p = P { x: 1, y: 2 }\n    println(p.x)'),
            "'P.y' is private")
        self.vis(self.main(
            '    val p = P(1, 2)\n    println(p.x)'),
            "'P.y' is private")

    def test_private_method_and_assoc(self):
        self.vis(self.main(
            '    val p = mk()\n    println(p.getY())'),
            "'P.getY' is private")
        self.vis(self.main(
            '    println(P.hidden().x)'), "'P.hidden' is private")

    def test_legacy_no_pub_members(self):
        # Q marks nothing pub: fields/methods follow the type.
        self.ok(self.main(
            '    val q = Q { a: 1, b: 2 }\n'
            '    println(q.b)\n'
            '    println(q.total())'),
            "2\n3\n")

    def test_generic_struct_fields(self):
        self.ok(self.main(
            '    val w = mkWrap()\n    println(w.v)'), "5\n")
        self.vis(self.main(
            '    val w = mkWrap()\n    println(w.tag)'),
            "'Wrap.tag' is private")
        self.vis(self.main(
            '    val w = Wrap { v: 1, tag: 2 }\n'
            '    println(w.v)'), "'Wrap.tag' is private")

    def test_trait_impl_pub_rejected(self):
        r = self.run_prog(
            '#strict\n'
            'struct R { v: i64 }\n'
            'impl Display for R {\n'
            '    pub fn display(self) -> str { return "r" }\n'
            '}\n'
            'fn main() { println(R { v: 1 }) }\n',
            cmd="check", files={})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("E_PARSE", r.stderr)
        self.assertIn("trait impl methods take no 'pub'", r.stderr)

    def test_fmt_preserves_pub_members(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "lib.kat")
            open(p, "w").write(LIB)
            r = subprocess.run(KATC + ["fmt", p],
                               capture_output=True, text=True,
                               timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("pub x: i64", r.stdout)
            self.assertIn("pub fn getX", r.stdout)
            self.assertIn("pub v: T", r.stdout)

    def test_llvm_build(self):
        with tempfile.TemporaryDirectory() as td:
            open(os.path.join(td, "lib.kat"), "w").write(LIB)
            p = os.path.join(td, "main.kat")
            open(p, "w").write(self.main(
                '    val p = mk()\n'
                '    println(p.x + p.sum())'))
            exe = os.path.join(td, "prog")
            r = subprocess.run(
                KATC + ["build", p, "-o", exe, "--target", "llvm"],
                capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run([exe], capture_output=True,
                               text=True, timeout=30)
            self.assertEqual(r.stdout, "4\n")


if __name__ == "__main__":
    unittest.main()
