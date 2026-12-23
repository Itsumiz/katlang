#!/usr/bin/env python3
"""Slice 101: other-language habits get pointed translations.

Rust/Go/Python muscle memory (let, let mut, mut x, println!,
Vec::new, &self, func, String, nil, True) used to die with a
generic statement-end or spelling error that taught nothing.
Each now names the Kat spelling at the exact spot. The guards
matter as much: a user struct named String, a variable named
nil, `if let`, `!=`, labels and map literals must keep working.
"""
import os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KAT = os.path.join(ROOT, "kat")


def check(src):
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "probe.kat")
        with open(path, "w") as f:
            f.write(src)
        r = subprocess.run([KAT, "check", path],
                           capture_output=True, text=True, timeout=60)
        return r.returncode, r.stdout + r.stderr


def run(src):
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "probe.kat")
        with open(path, "w") as f:
            f.write(src)
        r = subprocess.run([KAT, "run", path],
                           capture_output=True, text=True, timeout=120)
        return r.returncode, r.stdout + r.stderr


BAD = [
    ("let", "#strict\nfn main() {\n    let x = 41\n    println(x)\n}\n",
     "val x = ..."),
    ("let mut", "#strict\nfn main() {\n    let mut x = 41\n"
     "    println(x)\n}\n", "var x = ..."),
    ("mut binding", "#strict\nfn main() {\n    mut x = 41\n"
     "    println(x)\n}\n", "var x = ..."),
    ("macro bang", '#strict\nfn main() {\n    println!("hi")\n}\n',
     "drop the '!'"),
    ("colon path", "#strict\nfn main() {\n"
     "    val xs: Vec<i64> = Vec::new()\n    println(len(xs))\n}\n",
     "Vec.new"),
    ("&self impl", "#strict\nstruct U { name: str }\n"
     "impl U { fn label(&self) -> str { return self.name } }\n"
     "fn main() { println(1) }\n", "plain self"),
    ("&self trait", "#strict\ntrait Named { fn label(&self) -> str }\n"
     "fn main() { println(1) }\n", "plain self"),
    ("func", "func main() { println(1) }\n", "spells it fn"),
    ("def", "def main() { println(1) }\n", "spells it fn"),
    ("class", "class U { name: str }\nfn main() { println(1) }\n",
     "spells it struct"),
    ("String", '#strict\nfn main() {\n    val s: String = "hi"\n'
     "    println(s)\n}\n", "strings are str"),
    ("i32", "#strict\nfn main() {\n    val n: i32 = 1\n"
     "    println(n)\n}\n", "integers are i64"),
    ("HashMap", "#strict\nfn main() {\n"
     "    val m: HashMap<str, i64> = [:]\n    println(len(m))\n}\n",
     "maps are Map<K, V>"),
    ("nil", "#strict\nfn main() {\n    val o: Option<i64> = nil\n"
     "    println(o else 0)\n}\n", "empty Option is None"),
    ("null", "#strict\nfn main() {\n    val o: Option<i64> = null\n"
     "    println(o else 0)\n}\n", "empty Option is None"),
    ("True", "#strict\nfn main() {\n    val b = True\n"
     "    println(b)\n}\n", "lowercase: true"),
]


class ForeignHints(unittest.TestCase):
    def test_pointed(self):
        for name, src, want in BAD:
            with self.subTest(name=name):
                rc, out = check(src)
                self.assertNotEqual(rc, 0, out)
                self.assertIn(want, out)

    def test_guards_still_run(self):
        # User type named String, variable named nil, if let,
        # !=, a label, and a map literal: none may trip a hint.
        rc, out = run("""#strict
struct String { n: i64 }
fn main() {
    val s = String { n: 40 }
    val nil = 2
    val o: Option<i64> = Some(s.n)
    if let Some(x) = o {
        println(x + nil)
    }
    val m: Map<str, i64> = ["a": 1]
    outer: for i in 0..3 {
        if i != 1 { continue outer }
        println(m["a"] + i)
    }
}
""")
        self.assertEqual(rc, 0, out)
        self.assertIn("42", out)
        self.assertIn("2", out)


if __name__ == "__main__":
    unittest.main()
