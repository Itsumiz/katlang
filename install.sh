#!/bin/sh
# 🐾 Kat one-command install.
#
#   curl -fsSL https://katlang.dev/install.sh | sh
#   (domain is a placeholder, TBD — not registered/deployed yet;
#    until then run ./install.sh from a Kat checkout, or point
#    KAT_RELEASE_URL at a release tarball, e.g. a GitHub release)
#
# Options:
#   --prefix <dir>   install prefix (default: ~/.local)
#   --system         install to /usr/local (may need sudo)
#   --version <ver>  release version to fetch (default: latest)
# Env: KAT_RELEASE_URL (tarball URL), KAT_SHA256 (expected checksum),
#      KAT_PREFIX.
# Installs kat + katc + katpkg + katbind + kat_lsp to <prefix>/bin
# and the starter
# registry/packages to ~/.kat/. Needs python3 + clang/gcc at runtime.
set -eu

PREFIX="${KAT_PREFIX:-$HOME/.local}"
VERSION="${KAT_VERSION:-latest}"
# Strict args, like every other Kat tool: a missing value used to die
# with the shell's raw "parameter not set", --prefix= silently meant
# /bin, duplicates/conflicts last-won, and --help masked bad args.
SEEN_PREFIX="" SEEN_VERSION="" SEEN_SYSTEM=""
bad() { echo "kat install: $1" >&2
        echo "usage: install.sh [--prefix <dir>] [--system] [--version <ver>]" >&2
        exit 2; }
set_prefix() {
  [ -n "$1" ] || bad "option --prefix needs a non-empty value: the install directory"
  [ -z "$SEEN_PREFIX" ] || bad "option --prefix given twice ('$PREFIX', then '$1'); pick one"
  [ -z "$SEEN_SYSTEM" ] || bad "--prefix and --system conflict; pick one"
  SEEN_PREFIX=1; PREFIX="$1"
}
set_version() {
  [ -n "$1" ] || bad "option --version needs a non-empty value: the release version"
  [ -z "$SEEN_VERSION" ] || bad "option --version given twice ('$VERSION', then '$1'); pick one"
  case "$1" in
    *[!A-Za-z0-9._-]*|.*|*..*) bad "invalid version '$1': letters, digits, . _ - only" ;;
  esac
  SEEN_VERSION=1; VERSION="$1"
}
while [ $# -gt 0 ]; do
  case "$1" in
    --prefix)
      [ $# -ge 2 ] || bad "option --prefix needs a value: the install directory"
      set_prefix "$2"; shift 2 ;;
    --prefix=*) set_prefix "${1#--prefix=}"; shift ;;
    --system)
      [ -z "$SEEN_SYSTEM" ] || bad "option --system given twice; pick one"
      [ -z "$SEEN_PREFIX" ] || bad "--system and --prefix conflict; pick one"
      SEEN_SYSTEM=1; PREFIX="/usr/local"; shift ;;
    --version)
      [ $# -ge 2 ] || bad "option --version needs a value: the release version"
      set_version "$2"; shift 2 ;;
    --version=*) set_version "${1#--version=}"; shift ;;
    -h|--help)
      [ $# -eq 1 ] || bad "$1 takes no other arguments"
      echo "usage: install.sh [--prefix <dir>] [--system] [--version <ver>]"
      exit 0 ;;
    *) bad "unknown option $1" ;;
  esac
done

OS="$(uname -s | tr '[:upper:]' '[:lower:]')"
case "$OS" in
  linux) OS="linux" ;;
  darwin) OS="macos" ;;
  *) echo "kat install: unsupported OS '$OS' (linux/macos for now)" >&2
     exit 1 ;;
esac
ARCH="$(uname -m)"
case "$ARCH" in
  x86_64|amd64) ARCH="x86_64" ;;
  arm64|aarch64) ARCH="arm64" ;;
  *) echo "kat install: unsupported arch '$ARCH'" >&2; exit 1 ;;
esac

command -v python3 >/dev/null 2>&1 || {
  echo "kat install: python3 not found — Kat's compiler runs on it" >&2
  exit 1
}

# Local checkout? (./install.sh next to katc.py) — install from here.
SCRIPT_DIR="$(cd "$(dirname "$0")" 2>/dev/null && pwd || echo ".")"
SRC=""
TMP=""
cleanup() { if [ -n "$TMP" ]; then rm -rf "$TMP"; fi; }
trap cleanup EXIT INT TERM

if [ -f "$SCRIPT_DIR/katc.py" ]; then
  SRC="$SCRIPT_DIR"
  echo "🐾 installing Kat from local checkout ($OS/$ARCH)"
else
  URL="${KAT_RELEASE_URL:-https://katlang.dev/releases/kat-$VERSION-$OS-$ARCH.tar.gz}"
  echo "🐾 fetching Kat ($OS/$ARCH) from $URL"
  TMP="$(mktemp -d)"
  TARBALL="$TMP/kat.tar.gz"
  if command -v curl >/dev/null 2>&1; then
    curl -fsSL "$URL" -o "$TARBALL"
  elif command -v wget >/dev/null 2>&1; then
    wget -q "$URL" -O "$TARBALL"
  else
    echo "kat install: need curl or wget to download" >&2
    exit 1
  fi
  # Checksum: explicit env wins; else try <url>.sha256; else warn.
  EXPECTED="${KAT_SHA256:-}"
  if [ -z "$EXPECTED" ]; then
    if command -v curl >/dev/null 2>&1; then
      EXPECTED="$(curl -fsSL "$URL.sha256" 2>/dev/null | awk '{print $1}' || true)"
    fi
  fi
  if [ -n "$EXPECTED" ]; then
    if command -v sha256sum >/dev/null 2>&1; then
      ACTUAL="$(sha256sum "$TARBALL" | awk '{print $1}')"
    else
      ACTUAL="$(shasum -a 256 "$TARBALL" | awk '{print $1}')"
    fi
    if [ "$ACTUAL" != "$EXPECTED" ]; then
      echo "kat install: checksum mismatch!" >&2
      echo "  expected $EXPECTED" >&2
      echo "  got      $ACTUAL" >&2
      exit 1
    fi
    echo "🐾 checksum verified"
  else
    echo "kat install: warning: no checksum available, skipping verify" >&2
  fi
  tar -xzf "$TARBALL" -C "$TMP"
  SRC="$(find "$TMP" -maxdepth 2 -name katc.py -exec dirname {} \; | head -1)"
  [ -n "$SRC" ] || { echo "kat install: tarball has no katc.py" >&2; exit 1; }
fi

mkdir -p "$PREFIX/bin"
# kat (the unified CLI) and kat_lsp ship too: without them an install
# had no `kat new/run/lsp` at all. kat/kat_lsp resolve their sibling
# tools extensionlessly in an install layout (katc, not katc.py).
for tool in katc katpkg katbind kat_lsp; do
  if [ -f "$SRC/$tool.py" ]; then
    cp "$SRC/$tool.py" "$PREFIX/bin/$tool"
    chmod +x "$PREFIX/bin/$tool"
    echo "installed: $PREFIX/bin/$tool"
  fi
done
# llvm_backend.py is katc's LLVM IR emitter module; it must sit
# beside the installed katc or --target llvm cannot import it.
if [ -f "$SRC/llvm_backend.py" ]; then
  cp "$SRC/llvm_backend.py" "$PREFIX/bin/llvm_backend.py"
  echo "installed: $PREFIX/bin/llvm_backend.py"
fi
# llvm_gc.c/llvm_stats.c are compiled by the user's clang at
# --target llvm link time; they must sit beside llvm_backend.py.
for rt in llvm_gc.c llvm_stats.c; do
  if [ -f "$SRC/$rt" ]; then
    cp "$SRC/$rt" "$PREFIX/bin/$rt"
    echo "installed: $PREFIX/bin/$rt"
  fi
done
if [ -f "$SRC/kat" ]; then
  cp "$SRC/kat" "$PREFIX/bin/kat"
  chmod +x "$PREFIX/bin/kat"
  echo "installed: $PREFIX/bin/kat"
fi
if [ -d "$SRC/registry" ]; then
  mkdir -p "$HOME/.kat"
  rm -rf "$HOME/.kat/registry" "$HOME/.kat/packages"
  cp -r "$SRC/registry" "$HOME/.kat/registry"
  [ -d "$SRC/packages" ] && cp -r "$SRC/packages" "$HOME/.kat/packages"
  echo "installed: $HOME/.kat/registry (starter packages: http json mathx fs text collections csv)"
fi

# Via kat, not katc directly: kat loads katc as a module, which
# writes __pycache__ bytecode beside it, so the first real
# `kat check` is already fast instead of recompiling ~1MB of Python.
"$PREFIX/bin/kat" --version
case ":$PATH:" in
  *":$PREFIX/bin:"*) ;;
  *) echo "note: $PREFIX/bin is not on your PATH — add it:"
     echo "  export PATH=\"$PREFIX/bin:\$PATH\"" ;;
esac
cat <<'EOF'

🐾 Kat is in the house. Sharp claws, #strict, near-instant.

Try her:
  cat > hello.kat <<'KAT'
  #strict
  fn main() {
      println("hello from Kat");
  }
  KAT
  katc run hello.kat
  katpkg search          # find libraries
  katpkg add http        # grab one, nothing stopping you
EOF
