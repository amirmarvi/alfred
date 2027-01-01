#!/usr/bin/env bash
# Builds Alfred's Windows installer (alfred_<version>_setup.exe) on Linux: no Windows machine needed.
# Windows' own "embeddable" Python from python.org, Alfred's packages as Windows wheels (uv picks them for
# x86_64-pc-windows-msvc), Alfred as compiled files only, the launcher (windows/alfred.pyw) and an NSIS installer.
#
# Meant to run inside a Linux container with Python 3.13, makensis, curl and unzip (packaging/build-on-hub.sh
# windows does that on the hub server). Settings from the environment:
#   ALFRED_VERSION       the version (default: now, as yyyy.mm.dd.HHMM)
#   ALFRED_RELEASE_PUB   the public key (base64) updates must be signed with
#   ALFRED_UPDATE_URL    where this Alfred looks for updates (the hub)
#   ALFRED_DIST          where the installer goes (default: dist/)
#   ALFRED_WIN_EXTRAS    Alfred's optional parts to include (default: voice)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VERSION="${ALFRED_VERSION:-$(date +%Y.%m.%d.%H%M)}"
OUT="${ALFRED_DIST:-$ROOT/dist}"
PYV=3.13
EXTRAS="${ALFRED_WIN_EXTRAS-voice}"
NAME="alfred_${VERSION}_setup.exe"
CACHE="${XDG_CACHE_HOME:-$HOME/.cache}/alfred-windows"
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
S="$WORK/stage"
mkdir -p "$S" "$CACHE" "$OUT"
echo "Building Alfred $VERSION for Windows"

# 1. Windows' embeddable Python: the newest 3.13 that python.org has one for.
EMBED=$(ls "$CACHE"/python-$PYV.*-embed-amd64.zip 2>/dev/null | sort -V | tail -1 || true)
if [ -z "$EMBED" ]; then
  for v in $(curl -fsS https://www.python.org/ftp/python/ | grep -o "href=\"$PYV\.[0-9]*/\"" | grep -o "$PYV\.[0-9]*" | sort -Vr); do
    if curl -fsSL -o "$CACHE/python-$v-embed-amd64.zip" "https://www.python.org/ftp/python/$v/python-$v-embed-amd64.zip"; then
      EMBED="$CACHE/python-$v-embed-amd64.zip"; break
    fi
    rm -f "$CACHE/python-$v-embed-amd64.zip"
  done
fi
[ -n "$EMBED" ] || { echo "No Windows Python $PYV found on python.org" >&2; exit 1; }
echo "  Python: $(basename "$EMBED")"
unzip -q "$EMBED" -d "$S/python"
# The embeddable Python ignores PYTHONPATH unless its ._pth file says otherwise: point it at lib\ and turn site on.
PTH=$(ls "$S"/python/python3*._pth)
printf 'python%s.zip\n.\n..\\lib\nimport site\n' "${PYV/./}" > "$PTH"

# 2. Alfred and what it needs, as Windows wheels. WeasyPrint (PDF) needs GTK, which Windows lacks:
#    Word and Excel documents work; PDFs say so.
mkdir -p "$WORK/core"
tar cf - -C "$ROOT/core" --exclude=.venv --exclude=build --exclude=__pycache__ --exclude='*.egg-info' . | tar xf - -C "$WORK/core"
uv build -q --wheel --out-dir "$WORK/wheel" "$WORK/core"
WHEEL=$(ls "$WORK"/wheel/alfredo-*.whl)
SPEC="alfredo${EXTRAS:+[$EXTRAS]} @ file://$WHEEL"
uv pip install -q --target "$S/lib" --python-platform x86_64-pc-windows-msvc --python-version $PYV --only-binary :all: \
  "$SPEC" "markdown>=3.6" "python-docx>=1.1" "openpyxl>=3.1"
rm -rf "$S/lib/bin" "$S"/lib/alfredo-*.dist-info/direct_url.json
# lib\ is on the path but isn't a site folder, so its .pth files (pywin32's, which sets up pywintypes) would be
# skipped: make Python treat it as one.
printf 'import os, site\nsite.addsitedir(os.path.dirname(os.path.abspath(__file__)))\n' > "$S/lib/sitecustomize.py"

# 3. No source: Alfred's own modules as compiled files only (same Python version, so the same bytecode).
python$PYV -m compileall -q -b -f "$S/lib/alfredo"
find "$S/lib/alfredo" -name '*.py' -delete
find "$S/lib/alfredo" -name '__pycache__' -prune -exec rm -rf {} +

# 4. Screens, launcher, icon, version, the update key and where updates come from.
cp -a "$ROOT/ui" "$S/ui"
cp "$ROOT/windows/alfred.pyw" "$S/"
mkdir -p "$S/windows"
cp "$ROOT/windows/alfred-hands.py" "$S/windows/"
python$PYV - "$ROOT/ui/icons/icon-512.png" "$S/alfred.ico" <<'PY'
import sys
from PIL import Image
Image.open(sys.argv[1]).save(sys.argv[2], sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
PY
echo "$VERSION" > "$S/VERSION"
echo "${ALFRED_RELEASE_PUB:?set ALFRED_RELEASE_PUB}" > "$S/release.pub"
echo "${ALFRED_UPDATE_URL:?set ALFRED_UPDATE_URL}" > "$S/update.url"

# 5. The installer.
makensis -V2 -DVERSION="$VERSION" -DSTAGE="$S" -DOUTFILE="$OUT/$NAME" "$ROOT/windows/installer.nsi"
echo "Built $OUT/$NAME ($(du -h "$OUT/$NAME" | cut -f1))"
