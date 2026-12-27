#!/usr/bin/env bash
# Builds Alfred for Mac (alfred_<version>_mac.zip) on Linux and publishes it to the hub.
#   packaging/release-mac.sh
# The package is the source the Mac needs (core, ui, macos) plus VERSION, release.pub and update.url;
# macos/install.sh on the Mac makes the Python environment and compiles Alfred.app there (swiftc).
# A Mac installed from it (in ~/Library/Alfred) updates itself: core/alfredo/release.py asks the hub for
# platform macos and runs macos/apply-update. First install on a Mac, with the update key:
#   mkdir -p ~/Library/Alfred && cd ~/Library/Alfred && unzip -o ~/Downloads/alfred_<v>_mac.zip && bash macos/install.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
AHOME="${ALFREDO_HOME:-$HOME/.config/alfredo}"
VERSION="${ALFRED_VERSION:-$(date +%Y.%m.%d.%H%M)}"
NAME="alfred_${VERSION}_mac.zip"
URL=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["url"].rstrip("/"))' "$AHOME/hub.json")
W="$(mktemp -d)"; trap 'rm -rf "$W"' EXIT

echo "Building Alfred $VERSION for Mac"
tar cf - -C "$ROOT" --exclude=.venv --exclude=__pycache__ --exclude='*.egg-info' --exclude=build --exclude=.pytest_cache \
  core ui macos | tar xf - -C "$W"
echo "$VERSION" > "$W/VERSION"
echo "$URL" > "$W/update.url"
"$ROOT/core/.venv/bin/python" - "$AHOME/release.key" > "$W/release.pub" <<'PY'
import base64, sys
from cryptography.hazmat.primitives import serialization as s
k = s.load_pem_private_key(open(sys.argv[1], "rb").read(), None)
print(base64.b64encode(k.public_key().public_bytes(s.Encoding.Raw, s.PublicFormat.Raw)).decode())
PY
mkdir -p "$ROOT/dist"
rm -f "$ROOT/dist/$NAME"
(cd "$W" && zip -qr -X "$ROOT/dist/$NAME" .)
"$ROOT/packaging/publish-hub.sh" macos "$ROOT/dist/$NAME" "$VERSION"
