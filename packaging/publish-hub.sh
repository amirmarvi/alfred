#!/usr/bin/env bash
# Publishes one built file to Alfred's hub (hub/hub.py), signed with ~/.config/alfredo/release.key.
#   packaging/publish-hub.sh linux   dist/alfred_2026.12.22.1041_amd64.deb 2026.12.22.1041
#   packaging/publish-hub.sh android dist/alfred_2026.12.22.1041.apk       2026.12.22.1041
#   packaging/publish-hub.sh macos   dist/alfred_2026.12.22.1041_mac.zip   2026.12.22.1041
# The hub's address and publish token are in ~/.config/alfredo/hub.json ({"url", "token"}, 0600).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
AHOME="${ALFREDO_HOME:-$HOME/.config/alfredo}"
PLATFORM="$1"; FILE="$2"; VERSION="$3"
NAME="$(basename "$FILE")"
CFG="$AHOME/hub.json"
[ -f "$CFG" ] || { echo "No $CFG: nothing to publish to." >&2; exit 1; }
URL=${HUB_URL:-}; [ -n "$URL" ] || URL=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["url"].rstrip("/"))' "$CFG")
AUTH=$(mktemp); trap 'rm -f "$AUTH" "$AUTH.body"' EXIT; chmod 600 "$AUTH"
python3 -c 'import json,sys; print("header = \"Authorization: Bearer " + json.load(open(sys.argv[1]))["token"] + "\"")' "$CFG" > "$AUTH"
# The signed manifest, the same kind installed Alfreds already verify (core/alfredo/release.py).
"$ROOT/core/.venv/bin/python" - "$AHOME/release.key" "$FILE" "$NAME" "$VERSION" > "$AUTH.body" <<'PY'
import base64, hashlib, json, os, sys
from cryptography.hazmat.primitives import serialization as s
key, path, name, version = sys.argv[1:5]
h = hashlib.sha256()
with open(path, "rb") as f:
    for chunk in iter(lambda: f.read(1 << 20), b""):
        h.update(chunk)
manifest = json.dumps({"package": "alfred", "version": version, "file": name, "sha256": h.hexdigest(),
                       "size": os.path.getsize(path)}, separators=(",", ":"))
sig = base64.b64encode(s.load_pem_private_key(open(key, "rb").read(), None).sign(manifest.encode())).decode()
print(json.dumps({"manifest": manifest, "sig": sig}))
PY
echo "Uploading $NAME to $URL…"
curl -fsS --retry 2 -K "$AUTH" -T "$FILE" "$URL/api/publish/$PLATFORM/$NAME" >/dev/null
curl -fsS -K "$AUTH" -H "Content-Type: application/json" --data-binary @"$AUTH.body" "$URL/api/publish/$PLATFORM/commit"
echo
