#!/usr/bin/env python3
"""Compile-check every ```kat block in the docs.

Extracts blocks from cookbook.md / AI-GUIDE.md / llms.txt into
docs/.check-tmp/ (so relative imports like ../packages/... resolve
the same way a reader in docs/ would write them... blocks are
written relative to docs/, so they are extracted into docs/ itself
as .check-N.kat and removed afterwards), runs `katc check` on each,
and reports pass/fail per block. Blocks without #strict/#nonstrict
or fn main are reported as fragments and skipped.
"""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
FILES = ["cookbook.md", "AI-GUIDE.md", "llms.txt"]


def blocks(path):
    text = path.read_text()
    return re.findall(r"```kat\n(.*?)```", text, re.S)


def main():
    total = passed = skipped = 0
    failures = []
    for name in FILES:
        for i, code in enumerate(blocks(DOCS / name)):
            if "#strict" not in code and "#nonstrict" not in code:
                skipped += 1
                continue
            if "fn main" not in code:
                skipped += 1
                continue
            total += 1
            tmp = DOCS / f".check-{name}-{i}.kat"
            tmp.write_text(code)
            try:
                r = subprocess.run(
                    [sys.executable, str(ROOT / "katc.py"), "check", str(tmp)],
                    capture_output=True, text=True, timeout=60,
                )
                if r.returncode == 0:
                    passed += 1
                    print(f"PASS {name} block {i}")
                else:
                    failures.append((name, i, r.stderr.strip()))
                    print(f"FAIL {name} block {i}")
            finally:
                tmp.unlink(missing_ok=True)
    print(f"\n{passed}/{total} kat blocks compile-check clean "
          f"({skipped} fragments skipped)")
    for name, i, err in failures:
        print(f"\n--- {name} block {i} ---\n{err}")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
