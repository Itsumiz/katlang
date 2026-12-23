#!/usr/bin/env python3
"""Guard: no pre-generated GC/stats IR embedded in llvm_backend.py.

History: _RUNTIME used to embed ~6k lines of Clang-23 textual
IR generated from llvm_gc.c + llvm_stats.c, and this script
regenerated/spliced it. That broke on clang <= 22 (LLVM 23
f0x hex-float syntax: E_ICE_CODEGEN "expected value token",
104/115 test_llvm_backend failures in the 2026-12-24 Gemini
review) and baked the dev machine's glibc layouts
(pthread_cond/ucontext/sem_t/sigaction) into every binary.

Now llvm_backend.runtime_objects() compiles llvm_gc.c and
llvm_stats.c to cached bitcode with the user's clang at link
time; _RUNTIME only declares the symbols. This script keeps
its name/--check interface (tests call it) and verifies:
  * no f0x hex-float literals in llvm_backend.py
  * no embedded defines of the GC/stats entry points
  * the declares _RUNTIME needs are present
  * llvm_gc.c / llvm_stats.c sit beside llvm_backend.py
  * collector entry points keep noinline in llvm_gc.c
    (inlining them would put roots above the scanned stack)
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent

DECLARES = [
    "declare double @kat_llvm_stat(i64, ptr, i64, double, ptr)",
    "@kat_gc_strict = external global i64",
    "declare void @kat_gc_init(ptr, i64) noinline",
    "declare ptr @kat_gc_malloc(i64)",
    "declare void @kat_gc_free(ptr)",
    "declare ptr @kat_gc_realloc(ptr, i64) noinline",
    "declare i64 @kat_gc_collect() noinline",
]
NOINLINE_C = ["kat_gc_init", "kat_gc_thread_register",
              "kat_gc_collect_impl", "kat_gc_collect",
              "kat_gc_realloc"]


def main():
    problems = []
    backend = (ROOT / "llvm_backend.py").read_text()
    if re.search(r"f0x[0-9A-Fa-f]{16}", backend):
        problems.append("f0x hex-float literal in llvm_backend.py "
                        "(embedded Clang-23 IR is back)")
    for sym in ("kat_gc_malloc", "kat_gc_collect", "kat_llvm_stat",
                "kat_gc_collect_impl"):
        if re.search(rf"^define[^@]*@{sym}\(", backend, re.M):
            problems.append(f"embedded define of @{sym} in "
                            f"llvm_backend.py")
    for decl in DECLARES:
        if decl not in backend:
            problems.append(f"missing _RUNTIME declare: {decl}")
    # Mode-specialized alloc entries (perf 2026-12-24):
    # assembly renames generated @kat_gc_malloc( calls to
    # these, so the wrapper must exist in llvm_gc.c.
    gc_src = (ROOT / "llvm_gc.c").read_text() \
        if (ROOT / "llvm_gc.c").is_file() else ""
    for sym in ("kat_gc_malloc_strict", "kat_gc_malloc",
                "kat_gc_free_strict", "kat_llvm_drop_ptr_strict",
                "kat_llvm_retain_ptr_strict",
                "kat_llvm_set_drop_strict"):
        if not re.search(rf"\b{sym}\(", gc_src):
            problems.append(f"llvm_gc.c missing {sym} wrapper")
    for name in ("llvm_gc.c", "llvm_stats.c"):
        if not (ROOT / name).is_file():
            problems.append(f"{name} missing beside llvm_backend.py")
    gc = (ROOT / "llvm_gc.c").read_text() \
        if (ROOT / "llvm_gc.c").is_file() else ""
    for fn in NOINLINE_C:
        if not re.search(
                r"__attribute__\(\(noinline\)\)\s*\n[^\n]*"
                + fn + r"\(", gc):
            problems.append(f"{fn} lost noinline in llvm_gc.c")
    if problems:
        for p in problems:
            print("embedded-IR guard FAILED:", p)
        return 1
    print("no embedded GC/stats IR; runtime compiles from "
          "llvm_gc.c + llvm_stats.c at link time")
    return 0


if __name__ == "__main__":
    sys.exit(main())
