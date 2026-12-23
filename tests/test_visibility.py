"""Module visibility (priority 3: pub/namespaces properly).

A file that declares any pub decl is a module with a public
surface: its non-pub fn/struct/enum/trait/extern decls are
private to that file however they are reached -- flat import,
selective import, or qualified ns.member. A file with no pub at
all keeps the legacy flat rule (everything visible), so packages
that never opted into pub keep working unchanged. Qualified
construction (lib.Point(1, 2), lib.Shape.Circle(1.5),
lib.Point.origin()) and qualified type names (lib.Point,
Vec<lib.Point>) work and canonicalize to the plain decl name.
"""
import os, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

LIB = """#strict
pub fn greet() -> str { return "hi" }
fn secret() -> str { return "shh" }
pub struct Point { x: i64, y: i64 }
struct Hidden { v: i64 }
pub fn makeHidden() -> Hidden { return Hidden { v: 7 } }
pub enum Shape { Dot, Circle(f64) }
enum Secret { A, B }
impl Point {
  fn sum(self) -> i64 { return self.x + self.y }
  fn origin() -> Point { return Point { x: 0, y: 0 } }
}
impl Hidden {
  fn get(self) -> i64 { return self.v }
}
"""

LEGACY = """#strict
fn helper() -> i64 { return 42 }
struct Box { v: i64 }
"""


class Visibility(unittest.TestCase):
    def run_prog(self, main, files=None, cmd="run"):
        with tempfile.TemporaryDirectory() as td:
            for name, text in (files or {"lib.kat": LIB}).items():
                open(os.path.join(td, name), "w").write(text)
            p = os.path.join(td, "main.kat")
            open(p, "w").write(main)
            return subprocess.run(KATC + [cmd, p],
                                  capture_output=True, text=True,
                                  timeout=60)

    def ok(self, main, want, files=None):
        r = self.run_prog(main, files)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(want, r.stdout)

    def vis(self, main, files=None):
        r = self.run_prog(main, files, cmd="check")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("E_VIS", r.stderr)

    # --- private reached every way is E_VIS ---
    def test_flat_private_fn(self):
        self.vis('#strict\nimport "lib.kat"\n'
                 'fn main() {\n  println(secret())\n}\n')

    def test_selective_private_fn(self):
        self.vis('#strict\nimport "lib.kat": secret\n'
                 'fn main() {\n  println(secret())\n}\n')

    def test_qualified_private_fn(self):
        self.vis('#strict\nimport "lib.kat" as lib\n'
                 'fn main() {\n  println(lib.secret())\n}\n')

    def test_flat_private_type_annotation(self):
        self.vis('#strict\nimport "lib.kat"\n'
                 'fn main() {\n'
                 '  val h: Hidden = makeHidden()\n'
                 '  println(h.v)\n}\n')

    def test_qualified_private_type_is_e_vis_not_e_name(self):
        self.vis('#strict\nimport "lib.kat" as lib\n'
                 'fn main() {\n'
                 '  val h: lib.Hidden = lib.makeHidden()\n'
                 '  println(h.v)\n}\n')

    def test_inferred_private_value_is_opaque(self):
        # Naming it is not required to leak it: field and method
        # access on an inferred private value are E_VIS too.
        self.vis('#strict\nimport "lib.kat"\n'
                 'fn main() {\n'
                 '  val h = makeHidden()\n'
                 '  println(h.v)\n}\n')
        self.vis('#strict\nimport "lib.kat"\n'
                 'fn main() {\n'
                 '  val h = makeHidden()\n'
                 '  println(h.get())\n}\n')

    def test_private_enum_variants(self):
        self.vis('#strict\nimport "lib.kat"\n'
                 'fn main() {\n  val s = Secret.A\n'
                 '  println(s)\n}\n')
        self.vis('#strict\nimport "lib.kat" as lib\n'
                 'fn main() {\n  val s = lib.Secret.A\n'
                 '  println(s)\n}\n')

    def test_private_enum_match_pattern(self):
        lib = LIB + "pub fn makeSecret() -> Secret " \
            "{ return Secret.A }\n"
        self.vis('#strict\nimport "lib.kat"\n'
                 'fn main() {\n  val s = makeSecret()\n'
                 '  match s {\n'
                 '    Secret.A => println("a")\n'
                 '    Secret.B => println("b")\n  }\n}\n',
                 files={"lib.kat": lib})

    def test_private_fn_as_value(self):
        self.vis('#strict\nimport "lib.kat"\n'
                 'fn main() {\n  val f = secret\n'
                 '  println(f())\n}\n')

    def test_impl_on_private_type_from_outside(self):
        self.vis('#strict\nimport "lib.kat"\n'
                 'impl Hidden {\n'
                 '  fn twice(self) -> i64 { return self.v * 2 }\n'
                 '}\nfn main() { println(1) }\n')

    # --- pub surface works every way ---
    def test_pub_flat_and_selective(self):
        self.ok('#strict\nimport "lib.kat"\n'
                'fn main() {\n  println(greet())\n}\n', "hi")
        self.ok('#strict\nimport "lib.kat": greet\n'
                'fn main() {\n  println(greet())\n}\n', "hi")

    def test_qualified_construction_and_types(self):
        self.ok('#strict\nimport "lib.kat" as lib\n'
                'fn main() {\n'
                '  val p = lib.Point(1, 2)\n'
                '  val o = lib.Point.origin()\n'
                '  val s: lib.Shape = lib.Shape.Circle(1.5)\n'
                '  val d: lib.Shape = lib.Shape.Dot\n'
                '  println("{p.sum()} {o.x} {s} {d}")\n'
                '  val xs: Vec<lib.Point> = [p, o]\n'
                '  println(xs.len())\n}\n',
                "3 0 Circle(1.5) Dot\n2")

    def test_same_file_private_is_fine(self):
        self.ok('#strict\n'
                'pub fn api() -> i64 { return inner() }\n'
                'fn inner() -> i64 { return 3 }\n'
                'fn main() {\n'
                '  println("{api()} {inner()}")\n}\n', "3 3",
                files={})

    def test_legacy_no_pub_file_stays_flat(self):
        self.ok('#strict\nimport "legacy.kat"\n'
                'fn main() {\n'
                '  val b = Box { v: helper() }\n'
                '  println(b.v)\n}\n', "42",
                files={"legacy.kat": LEGACY})

    def test_pub_api_not_unused_warning(self):
        r = self.run_prog(
            '#strict\nimport "lib.kat"\n'
            'fn main() {\n  println(greet())\n}\n', cmd="check")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("unused fn 'makeHidden'", r.stderr)
        self.assertNotIn("unused fn 'Point.sum'", r.stderr)
        # Private dead code still warns.
        self.assertIn("unused fn 'secret'", r.stderr)


if __name__ == "__main__":
    unittest.main()
