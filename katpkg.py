#!/usr/bin/env python3
"""katpkg — package manager for Kat, the way cargo/npm feel for Kat.

    katpkg init [name]          create kat.toml + main.kat
    katpkg add <name>[@ver]     add a dependency and install it
    katpkg install              install everything in kat.toml
    katpkg search <term>        search the registry
    katpkg list                 list installed packages (from kat.lock)
    katpkg remove <name>        drop a dependency

Packages land in kat_modules/<name>/ and kat.lock records the exact
version + source (+ tarball sha256 / git commit). Reinstalling the
same version+source verifies those pins — changed bytes under the
same identity are refused; editing kat.toml re-locks intentionally.
Archives may contain regular files only (no symlinks/devices), and
git sources/revs that look like flags are refused. Import them with a plain
relative import, no compiler magic:

    import "kat_modules/http/http.kat";

Registry: an index.json listing packages. Resolution order:
--registry <path-or-url>, $KAT_REGISTRY_URL, $KAT_REGISTRY,
./registry/index.json, registry/index.json next to katpkg.py.
A registry source may be a local directory (relative to the index),
a git URL (cloned), or an https tarball (.tar.gz/.tgz/.zip).
Dependencies may also be declared directly in kat.toml:

    [dependencies]
    http = "0.1.0"
    cool = { git = "https://github.com/someone/kat-cool", rev = "main" }
    local = { path = "../local-pkg" }

Stdlib-only Python, same as katc. Prototype, honest about it.
"""
import hashlib, io, json, os, re, shutil, subprocess, sys, tarfile
import urllib.request, zipfile

VERSION = "0.1.0"
NAME_RE = re.compile(r"^[a-z][a-z0-9_-]*$")

class PkgError(Exception):
    def __init__(self, msg, hint=None):
        super().__init__(msg)
        self.msg, self.hint = msg, hint
    def format(self):
        out = f"katpkg: error: {self.msg}"
        if self.hint:
            out += f"\n  hint: {self.hint}"
        return out

# ---------------------------------------------------------------- manifest
# kat.toml is a small TOML subset: [package] name/version/description,
# [dependencies] name = "x.y.z" | { git = "...", rev = "..." } |
# { path = "..." } | { tarball = "https://..." }.
# Reading uses tomllib when available (py3.11+), else a tiny parser for
# exactly this subset. Writing is canonical, comments are not kept.

def _parse_toml_fallback(text):
    data, section = {}, None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
            data[section] = {}
            continue
        m = re.match(r'^([A-Za-z0-9_-]+)\s*=\s*(.+)$', line)
        if not m or section is None:
            raise PkgError(f"cannot parse kat.toml line: {raw!r}",
                           "kat.toml is [package] + [dependencies] only")
        key, val = m.group(1), m.group(2).strip()
        if val.startswith("{"):
            inner = {}
            for part in re.findall(r'(\w+)\s*=\s*"([^"]*)"', val):
                inner[part[0]] = part[1]
            data[section][key] = inner
        elif val.startswith('"') and val.endswith('"'):
            data[section][key] = val[1:-1]
        else:
            data[section][key] = val
    return data

def read_manifest(root="."):
    path = os.path.join(root, "kat.toml")
    if not os.path.exists(path):
        raise PkgError("no kat.toml here",
                       "run `katpkg init` first, or cd into your project")
    with open(path, encoding="utf-8") as f:
        text = f.read()
    try:
        import tomllib
        data = tomllib.loads(text)
    except ModuleNotFoundError:
        data = _parse_toml_fallback(text)
    except Exception as e:
        raise PkgError(f"kat.toml is not valid TOML: {e}",
                       'shape: [package] name = "app" / [dependencies] '
                       'http = "0.1.0"')
    pkg = data.get("package", {})
    deps = data.get("dependencies", {})
    if not isinstance(deps, dict):
        raise PkgError("[dependencies] must be a table in kat.toml")
    return {"name": pkg.get("name", os.path.basename(
                os.path.abspath(root)) or "app"),
            "version": str(pkg.get("version", "0.1.0")),
            "description": pkg.get("description", ""),
            "dependencies": deps}

def _toml_str(s):
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'

def write_manifest(root, manifest):
    lines = ["[package]",
             f"name = {_toml_str(manifest['name'])}",
             f"version = {_toml_str(manifest['version'])}"]
    if manifest.get("description"):
        lines.append(f"description = {_toml_str(manifest['description'])}")
    lines += ["", "[dependencies]"]
    for name in sorted(manifest["dependencies"]):
        spec = manifest["dependencies"][name]
        if isinstance(spec, dict):
            inner = ", ".join(f"{k} = {_toml_str(v)}"
                              for k, v in sorted(spec.items()))
            lines.append(f"{name} = {{ {inner} }}")
        else:
            lines.append(f"{name} = {_toml_str(spec)}")
    with open(os.path.join(root, "kat.toml"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

# ---------------------------------------------------------------- registry
def find_registry(explicit=None):
    """Returns (index_dict, base) where base is a dir path or URL prefix
    that relative package sources resolve against."""
    candidates = []
    if explicit:
        candidates.append(explicit)
    for env in ("KAT_REGISTRY_URL", "KAT_REGISTRY"):
        if os.environ.get(env):
            candidates.append(os.environ[env])
    candidates += [os.path.join("registry", "index.json"),
                   os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "registry", "index.json"),
                   os.path.expanduser("~/.kat/registry/index.json")]
    for cand in candidates:
        if cand.startswith(("http://", "https://")):
            try:
                with urllib.request.urlopen(cand, timeout=15) as r:
                    index = json.loads(r.read().decode("utf-8"))
            except Exception as e:
                if explicit or cand == os.environ.get("KAT_REGISTRY_URL"):
                    raise PkgError(f"cannot fetch registry {cand}: {e}",
                                   "check the URL / your connection")
                continue
            return _normalise_index(index, cand), cand.rsplit("/", 1)[0] + "/"
        if os.path.exists(cand):
            with open(cand, encoding="utf-8") as f:
                index = json.load(f)
            return _normalise_index(index, cand), os.path.dirname(
                os.path.abspath(cand))
    raise PkgError("no package registry found",
                   "pass --registry <index.json|url>, set "
                   "KAT_REGISTRY_URL, or run from the Kat repo")

def _normalise_index(index, where):
    pkgs = index.get("packages") if isinstance(index, dict) else index
    if not isinstance(pkgs, list):
        raise PkgError(f"registry {where} has no \"packages\" list",
                       'index.json shape: {"packages": [{"name": ..., '
                       '"version": ..., "source": ...}]}')
    for p in pkgs:
        if not isinstance(p, dict) or "name" not in p:
            raise PkgError(f"registry {where} has a package with no name")
        p.setdefault("version", "0.1.0")
        p.setdefault("description", "")
        p.setdefault("entry", f"{p['name']}.kat")
    return pkgs

def _ver_key(v):
    parts = []
    for piece in re.split(r"[.\-+]", str(v)):
        parts.append((0, int(piece)) if piece.isdigit() else (1, piece))
    return parts

def resolve(packages, name, want=None):
    """Pick the registry entry for name: exact version if want is a
    version, else the highest version available."""
    hits = [p for p in packages if p["name"] == name]
    if not hits:
        near = [p["name"] for p in packages
                if name in p["name"] or p["name"] in name]
        raise PkgError(f"package '{name}' not in registry",
                       ("did you mean: " + ", ".join(sorted(set(near))))
                       if near else "try `katpkg search " + name + "`")
    if want and want not in ("*", "latest"):
        exact = [p for p in hits if str(p["version"]) == str(want)]
        if not exact:
            have = ", ".join(sorted({str(p["version"]) for p in hits}))
            raise PkgError(f"{name} {want} not in registry",
                           f"available versions: {have}")
        return exact[0]
    return max(hits, key=lambda p: _ver_key(p["version"]))

# ---------------------------------------------------------------- fetching
def _copy_tree(src, dest):
    if os.path.exists(dest):
        shutil.rmtree(dest)
    shutil.copytree(src, dest, ignore=shutil.ignore_patterns(
        ".git", "__pycache__", "kat_modules", "*.pyc"))

def _check_git_spec(git, rev):
    """A git URL / rev comes from kat.toml or a registry index — both
    can be attacker-controlled (a cloned project's kat.toml, a hosted
    registry). Neither may be parsed by git as a flag: a leading dash
    is how --upload-pack=<cmd> turns `katpkg install` into RCE, and
    ext::/fd:: transports run a shell command by design."""
    if not isinstance(git, str) or not git or git.startswith("-") \
            or any(c.isspace() or ord(c) < 32 for c in git) \
            or git.startswith(("ext::", "fd::")):
        raise PkgError(f"refusing unsafe git source {git!r}",
                       "git sources are URLs or paths, never flags "
                       "or ext::/fd:: transports")
    if rev is not None and (not isinstance(rev, str) or not rev
                            or rev.startswith(("-", "/", "."))
                            or ".." in rev or "@{" in rev
                            or any(c.isspace() or ord(c) < 32
                                   for c in rev)):
        raise PkgError(f"refusing unsafe git rev {rev!r}",
                       "rev is a branch, tag or commit, never a flag")

def _lock_identity_matches(locked, record):
    """Same package identity as the lockfile recorded? Version or
    source (or rev, when the lock has one) changing is an intentional
    manifest edit and re-locks; same identity with different bytes is
    tampering or a moved upstream and must not install silently."""
    if not locked:
        return False
    if str(locked.get("version")) != record["version"] \
            or locked.get("source") != record.get("source"):
        return False
    if "rev" in locked and locked.get("rev") != record.get("rev"):
        return False
    return True

def _verify_locked(locked, record, field):
    if _lock_identity_matches(locked, record) \
            and locked.get(field) and record.get(field) \
            and locked[field] != record[field]:
        raise PkgError(
            f"{record['name']} {field} mismatch: kat.lock pins "
            f"{locked[field]}, fetched {record[field]}",
            "upstream changed under the same version/source — "
            "if that is intended, delete kat.lock and reinstall")

def _fetch(entry, base, dest, root, locked=None):
    """Materialise one package into dest. Returns lockfile record.
    `locked` is the previous kat.lock record for this package, if any;
    a same-identity sha256/commit mismatch is refused."""
    name = entry["name"]
    record = {"name": name, "version": str(entry.get("version", "0.1.0")),
              "entry": entry.get("entry", f"{name}.kat")}
    git = entry.get("git")
    tarball = entry.get("tarball")
    source = entry.get("source") or entry.get("path")
    if git:
        rev = entry.get("rev")
        _check_git_spec(git, rev)
        if os.path.exists(dest):
            shutil.rmtree(dest)
        cmd = ["git", "clone", "--quiet", "--", git, dest]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            raise PkgError(f"git clone {git} failed: {r.stderr.strip()}",
                           "check the git URL in kat.toml / registry")
        if rev:
            r = subprocess.run(["git", "-C", dest, "checkout", "--quiet",
                                rev, "--"],
                               capture_output=True, text=True)
            if r.returncode != 0:
                raise PkgError(f"cannot checkout {rev} of {name}: "
                               f"{r.stderr.strip()}")
        head = subprocess.run(["git", "-C", dest, "rev-parse", "HEAD"],
                              capture_output=True, text=True)
        record["source"] = git
        if rev:
            record["rev"] = rev
        if head.returncode == 0:
            record["commit"] = head.stdout.strip()
        try:
            _verify_locked(locked, record, "commit")
        except PkgError:
            shutil.rmtree(dest, ignore_errors=True)
            raise
        shutil.rmtree(os.path.join(dest, ".git"), ignore_errors=True)
    elif tarball or (source and source.startswith(("http://", "https://"))):
        url = tarball or source
        if not url.startswith(("http://", "https://")):
            raise PkgError(f"refusing non-http(s) tarball {url!r}",
                           "tarballs are https URLs; local packages "
                           "use { path = \"...\" }")
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                blob = r.read()
        except Exception as e:
            raise PkgError(f"cannot download {url}: {e}")
        record["source"] = url
        record["sha256"] = hashlib.sha256(blob).hexdigest()
        # Verify before touching dest: tampered bytes never land.
        _verify_locked(locked, record, "sha256")
        if os.path.exists(dest):
            shutil.rmtree(dest)
        os.makedirs(dest)
        _extract(blob, url, dest)
        _flatten_single_dir(dest)
    elif source:
        if os.path.isabs(source):
            src = source
        elif base.startswith(("http://", "https://")):
            # Relative source in a hosted registry = URL join -> tarball.
            return _fetch({**entry, "source": None,
                           "tarball": base + source}, base, dest, root,
                          locked=locked)
        elif entry.get("_from_manifest_path"):
            src = os.path.normpath(os.path.join(root, source))
        else:
            src = os.path.normpath(os.path.join(base, source))
        if not os.path.isdir(src):
            raise PkgError(f"package '{name}' source not found: {src}",
                           "the registry entry points at a missing "
                           "directory")
        _copy_tree(src, dest)
        record["source"] = source
    else:
        raise PkgError(f"package '{name}' has no source/git/tarball "
                       "in the registry")
    entry_file = os.path.join(dest, record["entry"])
    if not os.path.exists(entry_file):
        # Common layouts: <name>.kat at root, or src/<name>.kat.
        for cand in (f"{name}.kat", os.path.join("src", f"{name}.kat"),
                     "main.kat", "lib.kat"):
            if os.path.exists(os.path.join(dest, cand)):
                record["entry"] = cand
                break
        else:
            raise PkgError(
                f"package '{name}' has no entry file "
                f"({record['entry']} missing in {dest})",
                f"a Kat package needs {name}.kat at its root")
    return record

def _check_member_path(name, dest):
    """Archive member names are attacker-controlled. The destination
    must stay inside dest after normalisation; absolute paths and
    .. escapes are refused before anything is written."""
    base = os.path.abspath(dest)
    target = os.path.abspath(os.path.join(dest, name))
    if target != base and os.path.commonpath([base, target]) != base:
        raise PkgError(f"archive contains unsafe path {name!r}",
                       "refusing to extract outside kat_modules/")

def _extract(blob, url, dest):
    """Extract a downloaded archive into dest. Only regular files and
    directories: symlinks/hardlinks/devices/fifos are refused outright
    (a symlink member followed by a file through it is the classic
    write-outside-the-destination escape, and abspath() alone cannot
    see it). Tar extraction also uses filter="data" where the Python
    version supports it, as a second belt."""
    if url.endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            for info in z.infolist():
                _check_member_path(info.filename, dest)
                mode = (info.external_attr >> 16) & 0o170000
                if mode == 0o120000:
                    raise PkgError(
                        f"archive contains symlink {info.filename!r}",
                        "packages are regular files only")
            for info in z.infolist():
                z.extract(info, dest)
    else:
        with tarfile.open(fileobj=io.BytesIO(blob)) as t:
            members = t.getmembers()
            for m in members:
                _check_member_path(m.name, dest)
                if not (m.isfile() or m.isdir()):
                    raise PkgError(
                        f"archive contains non-regular member "
                        f"{m.name!r} (link/device/fifo)",
                        "packages are regular files only")
            for m in members:
                try:
                    t.extract(m, dest, filter="data")
                except TypeError:
                    # Python without PEP 706 filters: the member
                    # checks above already refused links/devices
                    # and escaping paths.
                    t.extract(m, dest)

def _flatten_single_dir(dest):
    entries = [e for e in os.listdir(dest) if not e.startswith(".")]
    if len(entries) == 1 and os.path.isdir(os.path.join(dest, entries[0])):
        inner = os.path.join(dest, entries[0])
        for e in os.listdir(inner):
            shutil.move(os.path.join(inner, e), os.path.join(dest, e))
        os.rmdir(inner)

# ---------------------------------------------------------------- install
def install(root=".", registry=None, quiet=False):
    manifest = read_manifest(root)
    packages, base = find_registry(registry)
    # Previous lock pins sha256 (tarball) / commit (git). Reinstalling
    # the same version+source must reproduce those bytes; a mismatch
    # is refused in _fetch. Changing version/source/rev in kat.toml
    # re-locks intentionally.
    prev_locked = {rec["name"]: rec for rec in read_lock(root)
                   if isinstance(rec, dict) and "name" in rec}
    modules = os.path.join(root, "kat_modules")
    os.makedirs(modules, exist_ok=True)
    locked, queue, seen = {}, [], set()
    for name, spec in sorted(manifest["dependencies"].items()):
        queue.append((name, spec))
    while queue:
        name, spec = queue.pop(0)
        if not NAME_RE.match(name):
            raise PkgError(f"invalid package name {name!r}",
                           "names are lowercase letters, digits, - and _")
        if name in seen:
            continue
        seen.add(name)
        if isinstance(spec, dict):
            entry = {"name": name,
                     "version": str(spec.get("version", "0.1.0")),
                     "entry": spec.get("entry", f"{name}.kat"),
                     "git": spec.get("git"), "rev": spec.get("rev"),
                     "tarball": spec.get("tarball"),
                     "source": spec.get("path"),
                     "_from_manifest_path": bool(spec.get("path"))}
        else:
            entry = resolve(packages, name, spec)
        dest = os.path.join(modules, name)
        record = _fetch(entry, base, dest, root,
                        locked=prev_locked.get(name))
        locked[name] = record
        if not quiet:
            print(f"  installed {name} {record['version']} "
                  f"-> kat_modules/{name}/{record['entry']}")
        # Transitive deps: the package's own kat.toml, if it has one.
        sub = os.path.join(dest, "kat.toml")
        if os.path.exists(sub):
            try:
                sub_manifest = read_manifest(dest)
            except PkgError:
                sub_manifest = {"dependencies": {}}
            for dep_name, dep_spec in sorted(
                    sub_manifest["dependencies"].items()):
                if dep_name not in seen:
                    queue.append((dep_name, dep_spec))
    lock = {"katpkg": VERSION, "packages": [locked[n] for n in sorted(locked)]}
    with open(os.path.join(root, "kat.lock"), "w", encoding="utf-8") as f:
        json.dump(lock, f, indent=2)
        f.write("\n")
    # Keep vendored deps out of git by default.
    gitignore = os.path.join(root, ".gitignore")
    existing = ""
    if os.path.exists(gitignore):
        existing = open(gitignore, encoding="utf-8").read()
    if "kat_modules/" not in existing:
        with open(gitignore, "a", encoding="utf-8") as f:
            f.write("kat_modules/\n")
    return locked

def read_lock(root="."):
    path = os.path.join(root, "kat.lock")
    if not os.path.exists(path):
        return []
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f).get("packages", [])
    except (ValueError, AttributeError) as e:
        raise PkgError(f"kat.lock is not valid JSON: {e}",
                       "delete kat.lock and run `katpkg install` "
                       "to re-lock")

# ---------------------------------------------------------------- commands
def cmd_init(args):
    if len(args) > 1:
        raise PkgError("usage: katpkg init [name]",
                       f"unexpected argument {args[1]!r}")
    name = args[0] if args else os.path.basename(os.getcwd())
    if not NAME_RE.match(name):
        raise PkgError(f"invalid package name {name!r}",
                       "lowercase letters, digits, - and _")
    if os.path.exists("kat.toml"):
        raise PkgError("kat.toml already exists here",
                       "edit it directly, or `katpkg add <pkg>`")
    write_manifest(".", {"name": name, "version": "0.1.0",
                         "description": "", "dependencies": {}})
    if not os.path.exists("main.kat"):
        with open("main.kat", "w", encoding="utf-8") as f:
            f.write('#strict\nfn main() {\n'
                    '    println("hello from Kat");\n}\n')
    print(f"created kat.toml for '{name}'")
    print("next: katpkg add http   then   katc run main.kat")
    return 0

def cmd_add(args, registry):
    if not args:
        raise PkgError("usage: katpkg add <name>[@version]",
                       "try `katpkg search http`")
    manifest = read_manifest(".")
    # Resolve everything before mutating or printing: `add good bad`
    # used to print "added good to kat.toml" and then fail, leaving
    # kat.toml untouched — the message claimed a write that never
    # happened.
    resolved = []
    for spec_arg in args:
        name, _, ver = spec_arg.partition("@")
        if not NAME_RE.match(name):
            raise PkgError(f"invalid package name {name!r}")
        packages, _base = find_registry(registry)
        entry = resolve(packages, name, ver or None)
        resolved.append((name, entry))
    for name, entry in resolved:
        manifest["dependencies"][name] = str(entry["version"])
        print(f"added {name} {entry['version']} to kat.toml")
    write_manifest(".", manifest)
    locked = install(".", registry)
    for spec_arg in args:
        name = spec_arg.partition("@")[0]
        rec = locked[name]
        print(f'import it with:  import "kat_modules/{name}/'
              f'{rec["entry"]}";')
    return 0

def cmd_install(args, registry):
    if args:
        raise PkgError("usage: katpkg install",
                       f"unexpected argument {args[0]!r}; install takes "
                       "no package names (use `katpkg add <name>`)")
    locked = install(".", registry)
    print(f"{len(locked)} package(s) installed, kat.lock written")
    return 0

def cmd_search(args, registry):
    term = " ".join(args).lower()
    packages, _base = find_registry(registry)
    hits = {}
    for p in packages:
        if (not term or term in p["name"].lower()
                or term in p["description"].lower()):
            cur = hits.get(p["name"])
            if cur is None or _ver_key(p["version"]) > _ver_key(cur["version"]):
                hits[p["name"]] = p
    if not hits:
        print(f"no packages match {term!r}")
        return 0
    for name in sorted(hits):
        p = hits[name]
        print(f"{name} {p['version']} — {p['description']}")
    print("\ninstall with: katpkg add <name>")
    return 0

def cmd_list(args, registry):
    if args:
        raise PkgError("usage: katpkg list",
                       f"unexpected argument {args[0]!r}")
    locked = read_lock(".")
    if not locked:
        print("nothing installed (no kat.lock) — `katpkg install` first")
        return 0
    for rec in locked:
        extra = f" @ {rec['commit'][:10]}" if rec.get("commit") else ""
        print(f"{rec['name']} {rec['version']}{extra} "
              f"(kat_modules/{rec['name']}/{rec['entry']})")
    return 0

def cmd_remove(args, registry):
    if not args:
        raise PkgError("usage: katpkg remove <name>")
    manifest = read_manifest(".")
    # Validate every name before deleting anything: `remove foo nosuch`
    # used to delete kat_modules/foo, print "removed foo", then fail —
    # kat.toml still listed foo but its files were gone.
    seen = set()
    for name in args:
        if name in seen:
            raise PkgError(f"'{name}' given twice",
                           "name each package once")
        seen.add(name)
        if name not in manifest["dependencies"]:
            raise PkgError(f"'{name}' is not a dependency",
                           "see kat.toml [dependencies]")
    for name in args:
        del manifest["dependencies"][name]
        shutil.rmtree(os.path.join("kat_modules", name), ignore_errors=True)
        print(f"removed {name}")
    write_manifest(".", manifest)
    install(".", registry, quiet=True)
    return 0

USAGE = """katpkg {v} — package manager for Kat (prototype)
usage:
  katpkg init [name]            create kat.toml + main.kat
  katpkg add <name>[@version]   add + install a package
  katpkg install                install deps from kat.toml -> kat_modules/
  katpkg search [term]          search the registry
  katpkg list                   list installed packages
  katpkg remove <name>          remove a dependency
  aliases, because Kat: sniff = search, bring = add, fetch = install 🐾
  katpkg --registry <path|url> <command> ...
registry: --registry, $KAT_REGISTRY_URL, ./registry/index.json,
or the registry shipped with katpkg.""".format(v=VERSION)

def main(argv):
    registry = None
    rest = []
    i = 0
    while i < len(argv):
        if argv[i] == "--registry" or argv[i].startswith("--registry="):
            if argv[i] == "--registry":
                if i + 1 >= len(argv):
                    print("katpkg: error: option --registry needs a value",
                          file=sys.stderr)
                    return 2
                value = argv[i + 1]
                i += 2
            else:
                value = argv[i].split("=", 1)[1]
                i += 1
            if not value:
                print("katpkg: error: option --registry needs a value",
                      file=sys.stderr)
                return 2
            if registry is not None:
                print(f"katpkg: error: option --registry given twice "
                      f"({registry!r}, then {value!r}); pick one",
                      file=sys.stderr)
                return 2
            registry = value
        else:
            rest.append(argv[i])
            i += 1
    if not rest:
        print(USAGE)
        return 0
    if rest[0] in ("--help", "-h", "--version", "-V"):
        if len(rest) > 1:
            print(f"katpkg: error: {rest[0]} takes no arguments",
                  file=sys.stderr)
            return 2
        if rest[0] in ("--help", "-h"):
            print(USAGE)
        else:
            print(f"katpkg {VERSION}")
        return 0
    cmd, args = rest[0], rest[1:]
    try:
        if cmd == "init":
            return cmd_init(args)
        if cmd in ("add", "bring"):
            return cmd_add(args, registry)
        if cmd in ("install", "fetch"):
            return cmd_install(args, registry)
        if cmd in ("search", "sniff"):
            return cmd_search(args, registry)
        if cmd == "list":
            return cmd_list(args, registry)
        if cmd == "remove":
            return cmd_remove(args, registry)
        print(f"katpkg: error: unknown command {cmd!r}", file=sys.stderr)
        print(USAGE, file=sys.stderr)
        return 2
    except PkgError as e:
        print(e.format(), file=sys.stderr)
        return 1

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
