#!/usr/bin/env python3
"""Slice 50: fallible main's f64 Ok converts like toI64.

Slice 49 restricted Ok to i64/bool/f64, but the f64 arm still
converted with a bare cast: C99 `(int)Ok` (UB for NaN/huge)
vs LLVM `fptosi double %ok to i32` (poison out of range).
The same `-> f64 ! str` main returning NaN or 1e30 exited
88 on C99 and 136 on LLVM. Now both convert exactly like
toI64 -- NaN -> 0, clamp to INT64_MIN/MAX, truncate toward
zero -- then truncate to the i32 exit code, so NaN exits 0,
+inf/1e30 exit 255 (INT64_MAX truncates to -1), and
-inf/-1e30 exit 0 (INT64_MIN truncates to 0). Plain i64
main and exit() huge codes already truncated identically
and are pinned here too. Byte-identical on C99/LLVM x
#strict/#nonstrict.
"""
import os, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]

# (source body, exit code)
CASES = [
    ('fn main() -> f64 ! str { return Ok(0.0 / 0.0) }', 0),
    ('fn main() -> f64 ! str { return Ok(1.0 / 0.0) }', 255),
    ('fn main() -> f64 ! str { return Ok(-1.0 / 0.0) }', 0),
    ('fn main() -> f64 ! str { return Ok(1e30) }', 255),
    ('fn main() -> f64 ! str { return Ok(-1e30) }', 0),
    ('fn main() -> f64 ! str { return Ok(-1.5) }', 255),
    ('fn main() -> f64 ! str { return Ok(300.7) }', 44),
    ('fn main() -> f64 ! str { return 2.9 }', 2),
    ('fn main() -> i64 { return 4294967297 }', 1),
    ('fn main() { exit(4294967297) }', 1),
    ('fn main() { exit(-1) }', 255),
]


def build(src, target):
    td = tempfile.mkdtemp()
    path = os.path.join(td, "prog.kat")
    with open(path, "w", encoding="utf-8") as f:
        f.write(src)
    exe = os.path.join(td, "prog")
    args = ["build", path, "-o", exe]
    if target:
        args += ["--target", target]
    r = subprocess.run(KATC + args, capture_output=True,
                       text=True, timeout=120, cwd=td)
    return r, exe


class MainExit50(unittest.TestCase):
    def test_exit_codes_agree(self):
        for mode in ("#strict", "#nonstrict"):
            for body, rc in CASES:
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
                self.assertEqual(results[0], (rc, "", ""),
                                 (mode, body))


if __name__ == "__main__":
    unittest.main()
