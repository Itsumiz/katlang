#!/usr/bin/env python3
"""Slice 49: fallible main's Ok is the exit code, so only
i64/bool/f64 Ok type-checks.

Before: `fn main() -> str ! str` ran on C99 with the exit
code truncated from a string pointer (nondeterministic),
`-> Vec<i64> ! str` ICE'd C99, and LLVM pointed both
E_TOOLCHAIN -- one program, three outcomes. Now the checker
rejects str/aggregate/borrow Ok with E_MAIN (expected/got/
hint) identically for both backends, while void, i64,
`! E`, and i64/bool/f64 `! E` mains keep byte-identical
stdout/stderr/exit codes on C99/LLVM x #strict/#nonstrict.
"""
import json, os, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

REJECTED = [
    'fn main() -> str ! str { return "hello" }',
    'fn main() -> Vec<i64> ! str { return Ok([1]) }',
    'struct P { x: i64 }\nfn main() -> P ! str { return P { x: 1 } }',
    'fn main() -> Option<i64> ! str { return Ok(Some(3)) }',
    'fn main() -> Map<str, i64> ! str { return Ok(Map.new()) }',
    'enum C { A, B }\nfn main() -> C ! str { return C.A }',
    'fn main() -> Result<str, str> { return Ok("x") }',
    'fn main() -> &str ! str { return Ok("x") }',
]

# (source body, exit code, stdout, stderr)
ACCEPTED = [
    ('fn main() { println("v") }', 0, "v\n", ""),
    ('fn main() -> i64 { println("i")\n    return 7 }', 7, "i\n", ""),
    ('fn main() ! str { println("bang") }', 0, "bang\n", ""),
    ('fn main() ! str { return Err("nope") }', 1, "",
     "error: nope\n"),
    ('fn main() -> i64 ! str { return 42 }', 42, "", ""),
    ('fn main() -> bool ! str { return true }', 1, "", ""),
    ('fn main() -> bool ! str { return false }', 0, "", ""),
    ('fn main() -> f64 ! str { return 2.9 }', 2, "", ""),
    ('fn main() -> Result<i64, str> { return Ok(3) }', 3, "", ""),
]


def build(src, target, extra=()):
    td = tempfile.mkdtemp()
    path = os.path.join(td, "prog.kat")
    with open(path, "w", encoding="utf-8") as f:
        f.write(src)
    exe = os.path.join(td, "prog")
    args = ["build", path, "-o", exe] + list(extra)
    if target:
        args += ["--target", target]
    r = subprocess.run(KATC + args, capture_output=True,
                       text=True, timeout=120, cwd=td)
    return r, exe


class MainSignature49(unittest.TestCase):
    def test_aggregate_ok_rejected_both_backends(self):
        for mode in ("#strict", "#nonstrict"):
            for body in REJECTED:
                src = mode + "\n" + body + "\n"
                for target in (None, "llvm"):
                    r, exe = build(src, target)
                    self.assertNotEqual(r.returncode, 0,
                                        (mode, body, target))
                    self.assertIn("E_MAIN", r.stderr)
                    self.assertIn("Ok must be i64/bool/f64",
                                  r.stderr)
                    self.assertIn("= expected:", r.stderr)
                    self.assertIn("= got:", r.stderr)
                    self.assertIn("= hint:", r.stderr)
                    self.assertNotIn("E_ICE", r.stderr)
                    self.assertNotIn("E_TOOLCHAIN", r.stderr)
                    self.assertFalse(os.path.exists(exe))

    def test_rejected_json_code(self):
        src = '#strict\nfn main() -> str ! str { return "x" }\n'
        r, _ = build(src, "llvm", extra=("--json",))
        self.assertNotEqual(r.returncode, 0)
        diag = json.loads(r.stdout)["diagnostics"][0]
        self.assertEqual(diag["code"], "E_MAIN")
        self.assertIn("Ok must be i64/bool/f64",
                      diag["message"])

    def test_accepted_mains_agree(self):
        for mode in ("#strict", "#nonstrict"):
            for body, rc, out, err in ACCEPTED:
                src = mode + "\n" + body + "\n"
                results = []
                for target in (None, "llvm"):
                    r, exe = build(src, target)
                    self.assertEqual(r.returncode, 0,
                                     (mode, body, target,
                                      r.stderr))
                    p = subprocess.run([exe], capture_output=True,
                                       text=True, timeout=30)
                    results.append((p.returncode, p.stdout,
                                    p.stderr))
                self.assertEqual(results[0], results[1],
                                 (mode, body))
                self.assertEqual(results[0], (rc, out, err),
                                 (mode, body))


if __name__ == "__main__":
    unittest.main()
