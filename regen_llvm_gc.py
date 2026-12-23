#!/usr/bin/env python3
"""Regenerate the GC IR embedded in llvm_backend.py from llvm_gc.c.

The LLVM backend embeds the conservative GC (llvm_gc.c) as textual
IR at the tail of _RUNTIME. Editing llvm_gc.c without regenerating
that IR silently ships the old collector, and hand-stripping clang
output is error-prone, so this script does the whole splice:

    python3 regen_llvm_gc.py           # rewrite llvm_backend.py
    python3 regen_llvm_gc.py --check   # exit 1 if embedded IR is stale

Transform: clang -O1 -fno-unroll-loops -S -emit-llvm, then drop
target/attribute/metadata lines, strip parameter/call attributes
(keeping align/dereferenceable on memory intrinsics, as embedded),
drop declares _RUNTIME already provides earlier, rename the two
string constants out of the @.str namespace, restore noinline on
the entry points attribute-stripping would lose (inlining the
collector would put roots above the scanned stack range)
and returns_twice on @_setjmp. Validated slice 24: regenerating
the pre-slice llvm_gc.c reproduced the embedded IR byte-for-byte
except the then-missing returns_twice.
"""
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent

import re
# symbols already declared earlier in _RUNTIME (before GC section)
DROP_DECL = {"malloc","free","realloc","getenv","pthread_mutex_lock","pthread_mutex_unlock",
 "pthread_mutex_init","pthread_cond_init","qsort","clock_gettime",
 "llvm.smax.i64","llvm.lifetime.start.p0","llvm.lifetime.end.p0",
 "pthread_cond_wait","pthread_cond_broadcast","llvm.umax.i64"}
# kat_gc_malloc/kat_gc_free deliberately NOT noinline (perf
# 2026-12-23): LTO may inline the freelist fast path into
# callers. Root safety does not need them out of line --
# the collector entry points stay noinline, and any live
# root must be spilled to a callee-saved register or stack
# slot across the collect call inside an inlined malloc,
# exactly as across a malloc call; the scan covers both.
NOINLINE = {"kat_gc_init","kat_gc_collect","kat_gc_collect_impl",
 "kat_gc_realloc","kat_gc_thread_register"}
PARAM_ATTRS = r"(?:noundef|nonnull|readonly|writeonly|nofree|nocapture|noalias|allocptr|returned|inaccessiblememonly|willreturn|nest|signext|zeroext|inreg|byval\([^)]*\)|align \d+|dereferenceable\(\d+\)|dereferenceable_or_null\(\d+\)|captures\([^)]*\)|range\([^)]*\))"
def strip_param_attrs(s):
    s=re.sub(r"\b(?:noundef|nonnull|readnone|readonly|writeonly|nofree|nocapture|noalias|allocptr|returned|signext|zeroext)\s+", "", s)
    s=re.sub(r"\bcaptures\([^)]*\)\s*", "", s)
    s=re.sub(r"\brange\([^)]*\)\s+", "", s)
    return s
def transform(text):
    out=[]
    for line in text.splitlines():
        if line.startswith(("; ModuleID","source_filename","target ","attributes #","!llvm","; Function Attrs")):
            continue
        if re.match(r"^!\d+ = ", line): continue
        if line.startswith("declare "):
            m=re.search(r"@([\w.]+)\(", line)
            if m and m.group(1) in DROP_DECL: continue
            line=re.sub(r"\s+local_unnamed_addr", "", line)
            line=re.sub(r"\s+#\d+\s*$", "", line)
            line=re.sub(r"^declare (?:noalias |noundef )+", "declare ", line)
            # strip captures(...) etc but keep noundef in declares (embedded style)
            line=re.sub(r"\s+captures\([^)]*\)", "", line)
            for _ in range(4):
                line=re.sub(r"\s+(?:readonly|writeonly|noalias|allocptr)(?=[,)])", "", line)
            if "@_setjmp(" in line and "returns_twice" not in line:
                line=line.rstrip()+" returns_twice"
            out.append(line); continue
        if line.startswith("define "):
            line=re.sub(r"\bdso_local\s+", "", line)
            line=re.sub(r"\blocal_unnamed_addr\s+", "", line)
            line=re.sub(r"\s+#\d+(?=\s*\{)", "", line)
            line=re.sub(r"^define (internal )?(fastcc )?(?:range\([^)]*\) )?(?:noundef |noalias )+", r"define \1\2", line)
            line=strip_param_attrs(line)
            m=re.search(r"@([\w.]+)\(", line)
            if m and m.group(1) in NOINLINE and "noinline" not in line:
                line=line.replace(" {", " noinline {")
            out.append(line); continue
        # body lines
        line=re.sub(r", ![\w.]+ !\d+", "", line)
        if "llvm.lifetime." in line: continue
        line=re.sub(r"\s+#\d+\s*$", "", line)
        if " call " in line or line.strip().startswith(("call ","tail call","musttail call")):
            line=strip_param_attrs(line)
            line=re.sub(r"call (?:noundef |noalias )+", "call ", line)
        out.append(line)
    text="\n".join(out)
    text=text.replace("@.str.1", "@.kat.gc.str.threshold").replace("@.str", "@.kat.gc.str.stress")
    # collapse 3+ blank lines to 2 (embedded style varies; normalize both sides in diff)
    return text.strip()+"\n"

def embedded_span(src):
    start = src.index("; Conservative GC + alloc tracking")
    end = src.index('\n""".strip()', start)
    # keep the comment header, replace the IR after it
    lines = src[start:end].splitlines(keepends=True)
    i = 0
    while lines[i].startswith(";"):
        i += 1
    body_start = start + sum(len(x) for x in lines[:i])
    return body_start, end


def main():
    check = "--check" in sys.argv[1:]
    with tempfile.TemporaryDirectory() as td:
        ll = Path(td) / "llvm_gc.ll"
        subprocess.run(
            ["clang", "-O1", "-fno-unroll-loops", "-S",
             "-emit-llvm", "-o", str(ll), str(ROOT / "llvm_gc.c")],
            check=True)
        ir = transform(ll.read_text())
    path = ROOT / "llvm_backend.py"
    src = path.read_text()
    a, b = embedded_span(src)
    if src[a:b].strip() == ir.strip():
        print("embedded GC IR is current")
        return 0
    if check:
        print("embedded GC IR is STALE: run regen_llvm_gc.py")
        return 1
    path.write_text(src[:a] + ir.rstrip("\n") + src[b:])
    print("llvm_backend.py GC IR regenerated from llvm_gc.c")
    return 0


if __name__ == "__main__":
    sys.exit(main())
