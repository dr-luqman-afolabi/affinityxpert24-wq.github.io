#!/usr/bin/env bash
# Builds the hand-over package for DIT: release/jeted-site-<version>.zip (+ .sha256).
# Usage: deploy/build-package.sh [version]     (default version = today's UTC date, e.g. 2026.12.15)
set -euo pipefail
cd "$(dirname "$0")/.."
VERSION="${1:-$(date -u +%Y.%m.%d)}"
NAME="jeted-site-$VERSION"
OUT="release"; STAGE="$(mktemp -d)"; PKG="$STAGE/$NAME"
mkdir -p "$PKG/public" "$PKG/server-configs" "$OUT"

# Runtime files only (explicit allow-list): no tests, no markdown, no dev files.
SITE=site
cp "$SITE/index.html" "$SITE/404.html" "$SITE/favicon.svg" "$SITE/robots.txt" "$SITE/.htaccess" "$SITE/web.config" "$PKG/public/"
cp -r "$SITE/css" "$SITE/js" "$PKG/public/"
cp -r deploy/nginx deploy/apache "$PKG/server-configs/"
cp deploy/README-FOR-DIT.md "$PKG/README-FOR-DIT.md"
cp 03-backend-plan.md "$PKG/03-backend-plan.md"

COMMIT="$(git rev-parse --short HEAD 2>/dev/null || echo unknown)"
{ echo "Package:  $NAME"; echo "Built:    $(date -u +%Y-%m-%dT%H:%MZ)"; echo "Commit:   $COMMIT"
  echo "Status:   PROTOTYPE — fictional sample data; not for real submissions"
  echo "Files:    $(find "$PKG/public" -type f | wc -l) in public/"; } > "$PKG/BUILD-INFO.txt"
( cd "$PKG" && find . -type f ! -name SHA256SUMS | LC_ALL=C sort | xargs sha256sum > SHA256SUMS )

( cd "$STAGE" && rm -f "$OLDPWD/$OUT/$NAME.zip" && zip -qr -X "$OLDPWD/$OUT/$NAME.zip" "$NAME" )
( cd "$OUT" && sha256sum "$NAME.zip" > "$NAME.zip.sha256" )
rm -rf "$STAGE"
echo "Built $OUT/$NAME.zip"; cat "$OUT/$NAME.zip.sha256"
