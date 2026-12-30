#!/usr/bin/env bash
# Builds Alfred as an Ubuntu package (no Python source of Alfred inside: compiled .pyc only), signs it, and
# publishes it from this computer's Alfred, where installed Alfreds look for updates (core/alfredo/release.py).
#
#   packaging/release.sh            build, sign, publish; the package also lands in dist/ for first installs
#   ALFRED_UPDATE_URL=http://host:47900 packaging/release.sh    where installed Alfreds check (default: this PC)
#
# The signing key is made once, in ~/.config/alfredo/release.key. Keep it: packages signed with another
# key are refused by every Alfred already installed.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
AHOME="${ALFREDO_HOME:-$HOME/.config/alfredo}"
VERSION="${ALFRED_VERSION:-$(date +%Y.%m.%d.%H%M)}"
# ALFRED_BUILD_ONLY=1 + ALFRED_RELEASE_PUB=<base64>: build without the signing key (on the hub server);
# the computer that holds the key signs the manifest afterwards (packaging/build-on-hub.sh).
BUILD_ONLY="${ALFRED_BUILD_ONLY:-}"
OUT="${ALFRED_DIST:-$ROOT/dist}"
NAME="alfred_${VERSION}_amd64.deb"
HUB_CFG="$AHOME/hub.json"  # {"url", "token"}: Alfred's hub; when present, packages update from it
if [ -z "${ALFRED_UPDATE_URL:-}" ] && [ -f "$HUB_CFG" ]; then
  ALFRED_UPDATE_URL=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["url"].rstrip("/"))' "$HUB_CFG")
fi
if [ -z "${ALFRED_UPDATE_URL:-}" ]; then
  IP=$(ip -4 route get 10.255.255.255 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p')
  ALFRED_UPDATE_URL="http://${IP:?no network address found; set ALFRED_UPDATE_URL}:${ALFREDO_PORT:-47900}"
fi
DEVPY="$ROOT/core/.venv/bin/python"
PYBIN="$(uv python find 3.13)"
PYROOT="$(dirname "$(dirname "$(readlink -f "$PYBIN")")")"
STAGE="$(mktemp -d)"; trap 'rm -rf "$STAGE"' EXIT
P="$STAGE/pkg"; A="$P/opt/alfred"
echo "Building Alfred $VERSION (updates from $ALFRED_UPDATE_URL)"

# 1. Its own Python, so it doesn't depend on which Ubuntu it lands on.
mkdir -p "$A"
cp -a "$PYROOT" "$A/python"
rm -rf "$A"/python/lib/python3.13/{test,idlelib,tkinter,turtledemo,ensurepip} "$A"/python/lib/{tcl,tk}* "$A"/python/include "$A"/python/share

# 2. Alfred and everything it needs, voice included, so installing needs no internet.
uv pip install -q --python "$A/python/bin/python3" --target "$A/lib" --compile-bytecode "alfredo[voice,docs] @ file://$ROOT/core"
rm -rf "$A/lib/bin" "$A"/lib/alfredo-*.dist-info/direct_url.json

# 3. No source: Alfred's own modules as compiled files only.
"$A/python/bin/python3" -m compileall -q -b -f "$A/lib/alfredo"
find "$A/lib/alfredo" -name '*.py' -delete
find "$A/lib/alfredo" -name '__pycache__' -prune -exec rm -rf {} +

# 4. Screens, the window, the updater, the version and the key that updates must be signed with.
cp -a "$ROOT/ui" "$A/ui"
mkdir -p "$A/linux" "$A/libexec"
cp "$ROOT/linux/alfred-app" "$ROOT/linux/alfredo-window" "$ROOT/linux/alfred-hands" "$A/linux/"
cp "$ROOT/packaging/alfred-apply-update" "$A/libexec/"
install -m755 "$ROOT/linux/tools.sh" "$A/libexec/alfred-tools"
echo "$VERSION" > "$A/VERSION"
if [ -n "$BUILD_ONLY" ]; then
  echo "${ALFRED_RELEASE_PUB:?set ALFRED_RELEASE_PUB to build without the key}" > "$A/release.pub"
else "$DEVPY" - "$AHOME/release.key" "$A/release.pub" <<'EOF'
import base64, os, sys
from pathlib import Path
from cryptography.hazmat.primitives import serialization as s
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
key_path, pub_path = Path(sys.argv[1]), Path(sys.argv[2])
if not key_path.exists():
    key_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    pem = Ed25519PrivateKey.generate().private_bytes(s.Encoding.PEM, s.PrivateFormat.PKCS8, s.NoEncryption())
    fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.write(fd, pem); os.close(fd)
    print(f"Made a new signing key: {key_path}")
key = s.load_pem_private_key(key_path.read_bytes(), None)
pub_path.write_text(base64.b64encode(key.public_key().public_bytes(s.Encoding.Raw, s.PublicFormat.Raw)).decode() + "\n")
EOF
fi

# 5. System files: the service every user gets, the launcher, the icon, the sudo rule for updates, settings.
install -Dm644 "$ROOT/packaging/debian/alfredo.service" "$P/usr/lib/systemd/user/alfredo.service"
install -Dm644 "$ROOT/packaging/debian/alfredo.desktop" "$P/usr/share/applications/alfredo.desktop"
# the screensaver and lock screen extension, for every user on GNOME (each one turns it on in Alfred's menu)
mkdir -p "$P/usr/share/gnome-shell/extensions/alfred@vayudev.ir"
cp -r "$ROOT/linux/gnome-extension/alfred@vayudev.ir/." "$P/usr/share/gnome-shell/extensions/alfred@vayudev.ir/"
install -Dm644 "$ROOT/ui/icon.svg" "$P/usr/share/icons/hicolor/scalable/apps/alfredo.svg"
install -Dm440 "$ROOT/packaging/debian/sudoers" "$P/etc/sudoers.d/alfred-update"
visudo -cqf "$P/etc/sudoers.d/alfred-update"
mkdir -p "$P/etc/alfred"
printf '# Where this Alfred checks for updates (a computer that publishes them with packaging/release.sh).\nALFREDO_UPDATE_URL=%s\n' "$ALFRED_UPDATE_URL" > "$P/etc/alfred/alfred.env"

# 6. The package. A new Depends breaks updating: installed Alfreds update with plain dpkg, which fetches nothing and
# would leave the package half installed. New tools go in linux/tools.sh (postinst runs it) and Recommends.
mkdir -p "$P/DEBIAN"
cat > "$P/DEBIAN/control" <<EOF
Package: alfred
Version: $VERSION
Architecture: amd64
Maintainer: Alfred <alfred@example.com>
Depends: python3-gi, gir1.2-webkit2-4.1, sudo, systemd, libpango-1.0-0, libpangoft2-1.0-0, fonts-dejavu-core
Recommends: python3-pil, gir1.2-gstreamer-1.0, gstreamer1.0-plugins-base, gstreamer1.0-pipewire, wl-clipboard, libnotify-bin, brightnessctl, gir1.2-ayatanaappindicator3-0.1
Section: utils
Priority: optional
Installed-Size: $(du -sk "$P" | cut -f1)
Description: Alfred, your butler
 A voice butler that runs Claude or Codex on this computer, with apps for
 the phone. Updates itself, after you approve, from the computer that
 publishes it.
EOF
echo /etc/alfred/alfred.env > "$P/DEBIAN/conffiles"
install -m755 "$ROOT/packaging/debian/postinst" "$ROOT/packaging/debian/prerm" "$P/DEBIAN/"
chmod -R u+rwX,go+rX,go-w "$P"
chmod 440 "$P/etc/sudoers.d/alfred-update"
chmod 755 "$A/libexec/alfred-apply-update" "$A/libexec/alfred-tools"
mkdir -p "$OUT"
dpkg-deb --root-owner-group -Zzstd --build "$P" "$OUT/$NAME" >/dev/null
if [ -n "$BUILD_ONLY" ]; then echo "Built $OUT/$NAME"; exit 0; fi

# 7. Sign and publish: installed Alfreds fetch /api/release/latest from this computer.
REL="$AHOME/release"; mkdir -p "$REL"; chmod 700 "$REL"
cp "$ROOT/dist/$NAME" "$REL/$NAME.tmp" && mv "$REL/$NAME.tmp" "$REL/$NAME"
"$DEVPY" - "$AHOME/release.key" "$REL" "$NAME" "$VERSION" <<'EOF'
import base64, hashlib, json, os, sys
from pathlib import Path
from cryptography.hazmat.primitives import serialization as s
key_path, rel, name, version = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4]
deb = rel / name
h = hashlib.sha256()
with open(deb, "rb") as f:
    for chunk in iter(lambda: f.read(1 << 20), b""):
        h.update(chunk)
manifest = json.dumps({"package": "alfred", "version": version, "file": name, "sha256": h.hexdigest(),
                       "size": deb.stat().st_size}, separators=(",", ":")).encode()
sig = base64.b64encode(s.load_pem_private_key(key_path.read_bytes(), None).sign(manifest)).decode()
(rel / "latest.sig.tmp").write_text(sig + "\n"); (rel / "latest.json.tmp").write_bytes(manifest)
os.replace(rel / "latest.sig.tmp", rel / "latest.sig"); os.replace(rel / "latest.json.tmp", rel / "latest.json")
for old in rel.glob("alfred_*.deb"):
    if old.name != name:
        old.unlink()
EOF
if [ -f "$HUB_CFG" ] && [ -z "${ALFRED_NO_HUB:-}" ]; then
  "$ROOT/packaging/publish-hub.sh" linux "$ROOT/dist/$NAME" "$VERSION"
fi
ls -lh "$ROOT/dist/$NAME" | awk '{print "Built and published:", $NF, "(" $5 ")"}'
