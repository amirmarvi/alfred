#!/usr/bin/env bash
# Builds the Linux package on the hub server and publishes it there, without uploading the package:
# only the source (~2 MB) goes up. The signing key never leaves this computer: the server reports the
# package's hash, this computer signs that manifest, and the hub checks the signature before publishing.
#
#   packaging/build-on-hub.sh            the Linux package
#   packaging/build-on-hub.sh windows    the Windows installer (packaging/release-windows.sh)
#
# Needs: ~/.config/alfredo/hub.json ({"url", "token"}), ~/.config/alfredo/release.key, and SSH to the server
# (ALFRED_HUB_SSH, default root@82.115.21.209; set SSH_ASKPASS etc. yourself if it uses a password).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
AHOME="${ALFREDO_HOME:-$HOME/.config/alfredo}"
SSH_TO="${ALFRED_HUB_SSH:-root@82.115.21.209}"
SRV=/srv/alfred-hub
VERSION="$(date +%Y.%m.%d.%H%M)"
PLATFORM="${1:-linux}"
case "$PLATFORM" in
  linux) NAME="alfred_${VERSION}_amd64.deb" ;;
  windows) NAME="alfred_${VERSION}_setup.exe" ;;
  *) echo "usage: $0 [linux|windows]" >&2; exit 2 ;;
esac
CFG="$AHOME/hub.json"
URL=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["url"].rstrip("/"))' "$CFG")
PUB=$("$ROOT/core/.venv/bin/python" - "$AHOME/release.key" <<'PY'
import base64, sys
from cryptography.hazmat.primitives import serialization as s
k = s.load_pem_private_key(open(sys.argv[1], "rb").read(), None)
print(base64.b64encode(k.public_key().public_bytes(s.Encoding.Raw, s.PublicFormat.Raw)).decode())
PY
)
ssh_srv() { ssh -o PubkeyAuthentication="${ALFRED_HUB_PUBKEY:-yes}" -o ConnectTimeout=10 "$SSH_TO" "$@"; }

echo "1/4 Sending the source…"
tar czf - -C "$ROOT" --exclude=.venv --exclude=build --exclude=__pycache__ --exclude='*.egg-info' core ui linux windows packaging \
  | ssh_srv "rm -rf $SRV/build/src && mkdir -p $SRV/build/src $SRV/build/cache && tar xzf - -C $SRV/build/src"

echo "2/4 Building $VERSION for $PLATFORM on the server (5-10 minutes)…"
if [ "$PLATFORM" = windows ]; then
ssh_srv "docker run --rm --memory=1200m --cpus=1.5 \
  -v $SRV/build/src:/src -v $SRV/data/incoming:/out -v $SRV/build/cache:/root/.cache \
  -e ALFRED_RELEASE_PUB=$PUB -e ALFRED_UPDATE_URL=$URL -e ALFRED_VERSION=$VERSION -e ALFRED_DIST=/out \
  python:3.13-slim bash -c 'set -e
    apt-get update -qq && apt-get install -y -qq nsis curl unzip >/dev/null
    pip install -q --root-user-action=ignore uv pillow
    bash /src/packaging/release-windows.sh
    chmod 644 /out/$NAME'"
else
ssh_srv "docker run --rm --memory=1200m --cpus=1.5 \
  -v $SRV/build/src:/src -v $SRV/data/incoming:/out -v $SRV/build/cache:/root/.cache \
  -e ALFRED_BUILD_ONLY=1 -e ALFRED_RELEASE_PUB=$PUB -e ALFRED_UPDATE_URL=$URL -e ALFRED_VERSION=$VERSION -e ALFRED_DIST=/out \
  python:3.12-slim bash -c 'set -e
    apt-get update -qq && apt-get install -y -qq sudo >/dev/null
    pip install -q --root-user-action=ignore uv
    uv python install -q 3.13
    bash /src/packaging/release.sh
    chmod 644 /out/$NAME'"
fi

echo "3/4 Signing the manifest here…"
read -r SHA SIZE < <(ssh_srv "sha256sum $SRV/data/incoming/$NAME | cut -d' ' -f1; stat -c %s $SRV/data/incoming/$NAME" | paste -sd' ')
BODY=$("$ROOT/core/.venv/bin/python" - "$AHOME/release.key" "$NAME" "$VERSION" "$SHA" "$SIZE" <<'PY'
import base64, json, sys
from cryptography.hazmat.primitives import serialization as s
key, name, version, sha, size = sys.argv[1:6]
manifest = json.dumps({"package": "alfred", "version": version, "file": name, "sha256": sha, "size": int(size)}, separators=(",", ":"))
sig = base64.b64encode(s.load_pem_private_key(open(key, "rb").read(), None).sign(manifest.encode())).decode()
print(json.dumps({"manifest": manifest, "sig": sig}))
PY
)

echo "4/4 Publishing…"
AUTH=$(mktemp); trap 'rm -f "$AUTH"' EXIT; chmod 600 "$AUTH"
python3 -c 'import json,sys; print("header = \"Authorization: Bearer " + json.load(open(sys.argv[1]))["token"] + "\"")' "$CFG" > "$AUTH"
curl -fsS -K "$AUTH" -H "Content-Type: application/json" --data-binary "$BODY" "$URL/api/publish/$PLATFORM/commit"
echo
