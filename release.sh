#!/bin/sh
# Build a Kat release tarball for install.sh to fetch.
#   ./release.sh [version]
# Produces dist/kat-<version>-<os>-<arch>.tar.gz (+ .sha256) and
# dist/kat-latest-<os>-<arch>.tar.gz. Hosting later: attach both to a
# GitHub release (or any static host) and point KAT_RELEASE_URL /
# the katlang.dev placeholder at it. Nothing is uploaded here.
set -eu
DIR="$(cd "$(dirname "$0")" && pwd)"
# Strict args: --help used to build kat---help-*.tar.gz and overwrite
# kat-latest, extra args were ignored, and a version with / escaped
# dist/ into the rm -rf below.
case "${1:-}" in
  -h|--help)
    [ $# -eq 1 ] || { echo "kat release: $1 takes no other arguments" >&2; exit 2; }
    echo "usage: release.sh [version]"; exit 0 ;;
esac
[ $# -le 1 ] || { echo "kat release: expected at most one version, got $# arguments" >&2
                  echo "usage: release.sh [version]" >&2; exit 2; }
if [ $# -eq 1 ]; then VERSION="$1"
else VERSION="$(python3 "$DIR/katc.py" --version | awk '{print $2}')"; fi
case "$VERSION" in
  ""|*[!A-Za-z0-9._-]*|.*|*..*)
    echo "kat release: invalid version '$VERSION': letters, digits, . _ - only" >&2
    exit 2 ;;
esac
OS="$(uname -s | tr '[:upper:]' '[:lower:]')"
[ "$OS" = "darwin" ] && OS="macos"
ARCH="$(uname -m)"
case "$ARCH" in
  x86_64|amd64) ARCH="x86_64" ;;
  arm64|aarch64) ARCH="arm64" ;;
esac
NAME="kat-$VERSION-$OS-$ARCH"
DIST="$DIR/dist"
STAGE="$DIST/$NAME"
rm -rf "$STAGE"
mkdir -p "$STAGE"
for f in kat katc.py llvm_backend.py llvm_gc.c llvm_stats.c katpkg.py katbind.py kat_lsp.py install.sh README.md ECOSYSTEM.md; do
  [ -f "$DIR/$f" ] && cp "$DIR/$f" "$STAGE/"
done
for d in packages registry examples site; do
  [ -d "$DIR/$d" ] && cp -r "$DIR/$d" "$STAGE/"
done
find "$STAGE" -name '__pycache__' -type d -exec rm -rf {} + 2>/dev/null || true
find "$STAGE" -name '*.o' -delete
chmod +x "$STAGE/install.sh"
tar -czf "$DIST/$NAME.tar.gz" -C "$DIST" "$NAME"
cp "$DIST/$NAME.tar.gz" "$DIST/kat-latest-$OS-$ARCH.tar.gz"
for t in "$DIST/$NAME.tar.gz" "$DIST/kat-latest-$OS-$ARCH.tar.gz"; do
  if command -v sha256sum >/dev/null 2>&1; then
    (cd "$DIST" && sha256sum "$(basename "$t")" > "$t.sha256")
  else
    (cd "$DIST" && shasum -a 256 "$(basename "$t")" > "$t.sha256")
  fi
  echo "🐾 $t ($(du -h "$t" | awk '{print $1}'))"
  cat "$t.sha256"
done
rm -rf "$STAGE"
echo "host it later: attach dist/*.tar.gz + .sha256 to a GitHub release,"
echo "then: KAT_RELEASE_URL=<release-url> sh install.sh"
