#!/usr/bin/env python3
"""katbind — use C++ libraries from Kat. 🐾

Kat talks C ABI (extern fn). C++ classes/templates don't have a C ABI,
so katbind generates the bridge for you:

    spec (.purr)  ->  <name>_shim.cpp   extern "C" wrappers around the
                                        real C++ types (templates are
                                        instantiated here, concretely)
                  ->  <name>.kat        extern declarations + tidy Kat
                                        wrapper fns (handles are i64)
    katbind build spec.purr main.kat -o app
                  ->  g++ compiles the shim, katc links it + libstdc++

Spec format (line based, # comments):

    lib stdcxx
    header <vector>
    header <string>
    link stdc++

    class IntVec = std::vector<int64_t>
      ctor new()
      dtor free()
      fn push(self, value: i64) -> void = push_back
      fn get(self, index: i64) -> i64 = at
      fn len(self) -> i64 = size

    class CppStr = std::string
      ctor new(s: &str)
      dtor free()
      fn len(self) -> i64 = size
      fn cstr(self) -> str = c_str

    fn cpp_sqrt(x: f64) -> f64 = std::sqrt   # free function (header <cmath>)

Types crossing the boundary: i64 f64 bool str &str void, plus class
handles (i64 in Kat, opaque pointer in C++). Strings returned from C++
are copied into a thread-local buffer — copy them in Kat (concat) if
you need them past the next call. Exceptions never cross: every shim
function is try/catch-wrapped; a C++ exception prints to stderr and
aborts the call with a zero/null result (ctor failure = handle 0).
Handle 0 is never dereferenced: every generated wrapper checks self
and class-typed arguments first, prints a katbind null-handle error,
and returns the zero result instead of segfaulting.

Honest limits: no direct template import (instantiate concrete types
in the spec, that's the point), no callbacks into Kat, no
struct-by-value, no references/iterators — wrap what you need.
"""
import os, re, shutil, subprocess, sys

VERSION = "0.1.0"
SCALARS = {"i64", "f64", "bool", "str", "&str", "void"}
CPP_TYPE = {"i64": "int64_t", "f64": "double", "bool": "bool",
            "str": "const char*", "&str": "const char*", "void": "void"}

class BindError(Exception):
    pass

def parse_spec(text, where="<spec>"):
    lib = {"name": None, "headers": [], "link": [], "classes": [],
           "fns": []}
    cur = None
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        def err(msg):
            raise BindError(f"{where}:{lineno}: {msg}\n  {raw.strip()}")
        if line.startswith("lib "):
            lib["name"] = line[4:].strip()
            cur = None
        elif line.startswith("header "):
            lib["headers"].append(line[7:].strip())
        elif line.startswith("link "):
            lib["link"] += line[5:].replace(",", " ").split()
        elif line.startswith("class "):
            m = re.match(r"class\s+(\w+)\s*=\s*(.+)$", line)
            if not m:
                err("want: class Name = cpp::Type<...>")
            cur = {"name": m.group(1), "cpp": m.group(2).strip(),
                   "methods": []}
            lib["classes"].append(cur)
        elif line.startswith(("ctor ", "dtor ", "fn ")):
            kind = line.split(None, 1)[0]
            rest = line[len(kind):].strip()
            m = re.match(
                r"(\w+)\(([^)]*)\)\s*(?:->\s*([\w&]+))?\s*(?:=\s*(.+))?$",
                rest)
            if not m:
                err(f"want: {kind} name(args) -> ret = cpp_name")
            name, argstr, ret, cpp = m.groups()
            params = []
            for part in [p.strip() for p in argstr.split(",") if p.strip()]:
                if part == "self":
                    params.append(("self", "self"))
                    continue
                pm = re.match(r"(\w+)\s*:\s*([\w&]+)$", part)
                if not pm:
                    err(f"bad parameter {part!r}, want name: type")
                params.append((pm.group(1), pm.group(2)))
            fn = {"kind": kind, "name": name, "params": params,
                  "ret": ret or "void", "cpp": (cpp or name).strip()}
            if cur is not None and kind in ("ctor", "dtor") or \
               cur is not None and any(p[1] == "self" for p in params):
                cur["methods"].append(fn)
            elif kind == "fn" and not any(p[1] == "self" for p in params):
                lib["fns"].append(fn)
            else:
                err(f"{kind} {name} must be inside a class block")
        else:
            err("unknown directive (lib/header/link/class/ctor/dtor/fn)")
    if not lib["name"]:
        raise BindError(f"{where}: missing 'lib <name>' line")
    # Validate types.
    class_names = {c["name"] for c in lib["classes"]}
    def check_type(t, ctx):
        if t not in SCALARS and t not in class_names and t != "self":
            raise BindError(f"{where}: {ctx} uses unknown type {t!r} "
                            f"(have scalars {sorted(SCALARS)} and "
                            f"classes {sorted(class_names)})")
    for c in lib["classes"]:
        kinds = [m["kind"] for m in c["methods"]]
        if "ctor" not in kinds or "dtor" not in kinds:
            raise BindError(f"{where}: class {c['name']} needs both "
                            "ctor and dtor (handles must be freed)")
        for m in c["methods"]:
            for _pn, pt in m["params"]:
                check_type(pt, f"{c['name']}.{m['name']}")
            check_type(m["ret"], f"{c['name']}.{m['name']} return")
    for f in lib["fns"]:
        for _pn, pt in f["params"]:
            check_type(pt, f["name"])
        check_type(f["ret"], f"{f['name']} return")
    return lib

def _snake(name):
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()

def _camel(name):
    """Kat-side binding name: camelCase, no underscores.
    IntVec + new -> intVecNew; read_file -> readFile."""
    parts = [p for p in name.split("_") if p]
    out = parts[0][:1].lower() + parts[0][1:] if parts else name
    for part in parts[1:]:
        out += part[:1].upper() + part[1:]
    return out

def _kat_method_name(cls_name, method):
    base = _camel(cls_name)
    m = _camel(method)
    return base + m[:1].upper() + m[1:]

def _cpp_param(ptype, classes):
    if ptype in classes:
        return "int64_t"
    return CPP_TYPE[ptype]

def _cpp_arg(pname, ptype, classes):
    if ptype in classes:
        return f"({classes[ptype]}*)(intptr_t){pname}"
    if ptype in ("str", "&str"):
        return f"std::string({pname} ? {pname} : \"\")" \
            if False else pname  # const char* converts implicitly
    return pname

def _wrap_ret(expr, ret, classes):
    if ret == "void":
        return f"{expr}; return;"
    if ret in classes:
        return f"return (int64_t)(intptr_t)({expr});"
    if ret == "str":
        return (f"const char* kat_r = ({expr});\n"
                f"        kat_str_buf = kat_r ? kat_r : \"\";\n"
                f"        return kat_str_buf.c_str();")
    if ret == "i64":
        return f"return (int64_t)({expr});"
    if ret == "f64":
        return f"return (double)({expr});"
    if ret == "bool":
        return f"return (bool)({expr});"
    return f"return {expr};"

def _zero(ret):
    return {"void": "", "i64": "return 0;", "f64": "return 0.0;",
            "bool": "return false;", "str": "return \"\";"}.get(
                ret, "return 0;")

def _null_guards(handles, what, ret):
    """Guard lines for handle arguments (self + class-typed params).
    A failed ctor returns handle 0; dereferencing it in the next
    method call used to segfault. Same failure shape as a caught
    C++ exception: stderr message + zero result, never UB."""
    lines = []
    for h in handles:
        lines += [f"    if (!{h}) {{",
                  f"        kat_bind_fail_null(\"{what}\");",
                  "        " + _zero(ret) if ret != "void"
                  else "        return;",
                  "    }"]
    return lines

def gen_shim(lib):
    classes = {c["name"]: c["cpp"] for c in lib["classes"]}
    out = [f"// Generated by katbind {VERSION} from lib {lib['name']} "
           "— do not edit.",
           "// C++ -> extern \"C\" shim. Exceptions never cross: "
           "caught,",
           "// reported on stderr, zero/null result returned.",
           "#include <cstdint>", "#include <cstdio>",
           "#include <string>"]
    for h in lib["headers"]:
        out.append(f"#include {h}" if h.startswith("<")
                   else f'#include "{h}"')
    out += ["", "static thread_local std::string kat_str_buf;",
            "static void kat_bind_fail(const char* what) {",
            "    std::fprintf(stderr, \"katbind: C++ exception in "
            "%s\\n\", what);",
            "}",
            "static void kat_bind_fail_null(const char* what) {",
            "    std::fprintf(stderr, \"katbind: null handle in %s "
            "(ctor failed or handle already freed?)\\n\", what);",
            "}", 'extern "C" {', ""]
    for c in lib["classes"]:
        prefix = _snake(c["name"])
        for m in c["methods"]:
            params = [(pn, pt) for pn, pt in m["params"]
                      if pt != "self"]
            sig_params = ", ".join(
                f"{_cpp_param(pt, classes)} {pn}" for pn, pt in params)
            args = ", ".join(_cpp_arg(pn, pt, classes)
                             for pn, pt in params)
            fname = f"katbind_{prefix}_{m['name']}"
            if m["kind"] == "ctor":
                out += [f"int64_t {fname}({sig_params or 'void'}) {{"]
                out += _null_guards(
                    [pn for pn, pt in params if pt in classes],
                    f"{c['name']} ctor", "i64")
                out += ["    try {",
                        f"        return (int64_t)(intptr_t)"
                        f"(new {c['cpp']}({args}));",
                        "    } catch (...) {",
                        f"        kat_bind_fail(\"{c['name']} ctor\");",
                        "        return 0;",
                        "    }", "}", ""]
            elif m["kind"] == "dtor":
                # delete nullptr is defined-safe, but say it plainly:
                # freeing a failed ctor's handle 0 is a no-op.
                out += [f"void {fname}(int64_t self) {{",
                        "    if (!self) return;",
                        f"    delete ({c['cpp']}*)(intptr_t)self;",
                        "}", ""]
            else:
                ret_cpp = _cpp_param(m["ret"], classes) \
                    if m["ret"] != "void" else "void"
                full_params = "int64_t self" + (
                    ", " + sig_params if sig_params else "")
                call = (f"(({c['cpp']}*)(intptr_t)self)->{m['cpp']}"
                        f"({args})")
                out += [f"{ret_cpp} {fname}({full_params}) {{"]
                out += _null_guards(
                    ["self"] + [pn for pn, pt in params
                                if pt in classes],
                    f"{c['name']}.{m['name']}", m["ret"])
                out += ["    try {",
                        "        " + _wrap_ret(call, m["ret"], classes)
                        .replace("\n", "\n        "),
                        "    } catch (...) {",
                        f"        kat_bind_fail(\"{c['name']}."
                        f"{m['name']}\");",
                        "        " + _zero(m["ret"]),
                        "    }", "}", ""]
    for f in lib["fns"]:
        sig_params = ", ".join(
            f"{_cpp_param(pt, classes)} {pn}" for pn, pt in f["params"])
        args = ", ".join(_cpp_arg(pn, pt, classes)
                         for pn, pt in f["params"])
        ret_cpp = _cpp_param(f["ret"], classes) \
            if f["ret"] != "void" else "void"
        out += [f"{ret_cpp} katbind_{f['name']}({sig_params or 'void'}) {{"]
        out += _null_guards(
            [pn for pn, pt in f["params"] if pt in classes],
            f["name"], f["ret"])
        out += ["    try {",
                "        " + _wrap_ret(f"{f['cpp']}({args})",
                                       f["ret"], classes)
                .replace("\n", "\n        "),
                "    } catch (...) {",
                f"        kat_bind_fail(\"{f['name']}\");",
                "        " + _zero(f["ret"]),
                "    }", "}", ""]
    out.append('}  // extern "C"')
    return "\n".join(out) + "\n"

def gen_kat(lib):
    classes = {c["name"]: c["cpp"] for c in lib["classes"]}
    out = ["#strict",
           f"// Generated by katbind {VERSION} — C++ lib "
           f"'{lib['name']}' bindings. Do not edit; edit the .purr spec.",
           "// Handles are i64 opaque pointers. Free what you create",
           "// (defer xFree(h) is your friend). Returned str values",
           "// live in a thread-local buffer: concat to keep a copy.",
           ""]
    for c in lib["classes"]:
        prefix = _snake(c["name"])
        out.append(f"// {c['name']} = {c['cpp']}")
        for m in c["methods"]:
            params = [(pn, pt) for pn, pt in m["params"]
                      if pt != "self"]
            if m["kind"] == "ctor":
                sig = ", ".join(f"{pn}: {pt}" for pn, pt in params)
                out.append(f'extern fn {_kat_method_name(c["name"], m["name"])}({sig}) '
                           f'-> i64 = "katbind_{prefix}_{m["name"]}";')
            elif m["kind"] == "dtor":
                out.append(f'extern fn {_kat_method_name(c["name"], m["name"])}'
                           f'(self: i64) = "katbind_{prefix}_'
                           f'{m["name"]}";')
            else:
                sig = ", ".join([f"self: i64"] +
                                [f"{pn}: {pt}" for pn, pt in params])
                ret = m["ret"]
                kat_ret = "i64" if ret in classes else ret
                arrow = f" -> {kat_ret}" if kat_ret != "void" else ""
                out.append(f'extern fn {_kat_method_name(c["name"], m["name"])}({sig})'
                           f'{arrow} = "katbind_{prefix}_{m["name"]}";')
        out.append("")
    for f in lib["fns"]:
        sig = ", ".join(f"{pn}: {pt}" for pn, pt in f["params"])
        kat_ret = "i64" if f["ret"] in classes else f["ret"]
        arrow = f" -> {kat_ret}" if kat_ret != "void" else ""
        out.append(f'extern fn {_camel(f["name"])}({sig}){arrow} '
                   f'= "katbind_{f["name"]}";')
    return "\n".join(out) + "\n"

def load_spec(path):
    with open(path, encoding="utf-8") as f:
        return parse_spec(f.read(), path)

def cmd_gen(spec_path, outdir):
    lib = load_spec(spec_path)
    os.makedirs(outdir, exist_ok=True)
    shim = os.path.join(outdir, f"{lib['name']}_shim.cpp")
    kat = os.path.join(outdir, f"{lib['name']}.kat")
    with open(shim, "w", encoding="utf-8") as f:
        f.write(gen_shim(lib))
    with open(kat, "w", encoding="utf-8") as f:
        f.write(gen_kat(lib))
    print(f"🐾 generated {kat}")
    print(f"🐾 generated {shim}")
    print(f'import it:  import "{kat}"')
    return lib, shim, kat

def find_cxx():
    for cand in (os.environ.get("KAT_CXX"), "g++", "clang++", "c++"):
        if cand and shutil.which(cand):
            return cand
    return None

def cmd_build(spec_path, main_kat, out, extra_link):
    lib, shim, _kat = cmd_gen(spec_path,
                              os.path.dirname(os.path.abspath(main_kat)))
    cxx = find_cxx()
    if not cxx:
        raise BindError("no C++ compiler found (need g++ or clang++; "
                        "set KAT_CXX)")
    obj = shim[:-4] + ".o"
    r = subprocess.run([cxx, "-O2", "-std=c++17", "-c", shim, "-o", obj],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise BindError(f"C++ shim failed to compile:\n{r.stderr.strip()}")
    katc = shutil.which("katc") or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "katc.py")
    katc_cmd = [katc] if os.access(katc, os.X_OK) and \
        not katc.endswith(".py") else [sys.executable, katc]
    links = [obj] + lib["link"] + extra_link
    if "stdc++" not in links and cxx != "clang++":
        links.append("stdc++")
    cmd = katc_cmd + ["build", main_kat, "-o", out]
    for libname in links:
        cmd += ["--link", libname]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise BindError(f"katc build failed:\n{r.stdout}{r.stderr}")
    print(f"🐾 built {out} (Kat + C++ {lib['name']}, linked "
          f"{', '.join(links)})")
    return 0

USAGE = f"""katbind {VERSION} — use C++ libraries from Kat 🐾
usage:
  katbind gen <spec.purr> [--out <dir>]      generate shim + .kat bindings
  katbind build <spec.purr> <main.kat> [-o <out>] [--link <lib>]...
                                             gen + compile shim + katc build
spec: see examples/cpp/stdcxx.purr in the Kat repo."""

def _usage_error(msg):
    print(f"katbind: error: {msg}", file=sys.stderr)
    print(USAGE, file=sys.stderr)
    return 2

def _parse_args(cmd, argv, value_opts, repeat_opts):
    """Strict option parsing: returns (positionals, {opt: value},
    {opt: [values]}) or (None, error_message, None). Unknown options,
    stray positionals, missing/empty values and duplicate single-value
    options are usage errors -- never silently ignored or last-wins,
    and never an IndexError traceback. `--` ends option parsing so a
    spec named like a flag stays reachable; a value flag consumes the
    next token verbatim."""
    pos, vals, reps = [], {}, {o: [] for o in repeat_opts}
    i, opts_done = 0, False
    while i < len(argv):
        a = argv[i]
        if opts_done or not a.startswith("-") or a == "-":
            pos.append(a); i += 1; continue
        if a == "--":
            opts_done = True; i += 1; continue
        name, eq, inline = a.partition("=")
        if name in value_opts or name in repeat_opts:
            if eq:
                value = inline
                if not value:
                    return None, f"option {name} needs a value (got '{a}')", None
                i += 1
            elif i + 1 < len(argv):
                value = argv[i + 1]; i += 2
                if not value:
                    return None, f"option {name} needs a non-empty value", None
            else:
                return None, f"option {name} needs a value", None
            if name in repeat_opts:
                reps[name].append(value)
            elif name in vals:
                return None, (f"option {name} given twice "
                              f"('{vals[name]}', then '{value}'); pick one"), None
            else:
                vals[name] = value
        elif len(a) > 2 and a[:2] in value_opts and not a.startswith("--"):
            name, value = a[:2], a[2:].lstrip("=")
            if not value:
                return None, f"option {name} needs a value (got '{a}')", None
            if name in vals:
                return None, (f"option {name} given twice "
                              f"('{vals[name]}', then '{value}'); pick one"), None
            vals[name] = value; i += 1
        else:
            return None, f"unknown option '{a}' for 'katbind {cmd}'", None
    return pos, vals, reps

def main(argv):
    if not argv:
        print(USAGE)
        return 0
    if argv[0] in ("--help", "-h", "--version", "-V"):
        if len(argv) > 1:
            return _usage_error(
                f"'katbind {argv[0]}' takes no arguments "
                f"(got '{argv[1]}')")
        print(USAGE if argv[0] in ("--help", "-h")
              else f"katbind {VERSION}")
        return 0
    cmd = argv[0]
    if cmd not in ("gen", "build"):
        return _usage_error(f"unknown command '{cmd}'")
    if len(argv) == 2 and argv[1] in ("--help", "-h"):
        print(USAGE)
        return 0
    try:
        if cmd == "gen":
            pos, vals, _ = _parse_args(cmd, argv[1:], ("--out",), ())
            if pos is None:
                return _usage_error(vals)
            if len(pos) != 1:
                got = ", ".join(f"'{x}'" for x in pos) or "none"
                return _usage_error(
                    f"'katbind gen' needs exactly one <spec.purr> "
                    f"(got {got})")
            cmd_gen(pos[0], vals.get("--out", "."))
            return 0
        pos, vals, reps = _parse_args(cmd, argv[1:], ("-o",), ("--link",))
        if pos is None:
            return _usage_error(vals)
        if len(pos) != 2:
            got = ", ".join(f"'{x}'" for x in pos) or "none"
            return _usage_error(
                f"'katbind build' needs <spec.purr> and <main.kat> "
                f"(got {got})")
        return cmd_build(pos[0], pos[1], vals.get("-o", "app"),
                         reps["--link"])
    except (BindError, OSError) as e:
        print(f"katbind: error: {e}", file=sys.stderr)
        return 1

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
