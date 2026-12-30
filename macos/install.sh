#!/usr/bin/env bash
# Installs Alfred for this user on macOS: the core as a launchd agent that starts at login,
# and Alfred.app in ~/Applications (Launchpad, Spotlight, Dock).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APP="$HOME/Applications/Alfred.app"

export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
# What he needs and this Mac doesn't have yet. uv brings its own Python; the Command Line Tools build Alfred.app.
command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | sh
command -v uv >/dev/null || { echo "Couldn't install uv. Is this Mac online?"; exit 1; }
if ! xcode-select -p >/dev/null 2>&1; then
  echo "Apple's Command Line Tools are missing: press Install in the window that opens. This goes on by itself afterwards."
  xcode-select --install >/dev/null 2>&1 || true
  for _ in $(seq 360); do xcode-select -p >/dev/null 2>&1 && break; sleep 5; done
fi
cd "$ROOT/core"
[ -x .venv/bin/python ] || uv venv -q --python 3.12 .venv
EXTRAS="docs"
if [ "$(uname -m)" = "arm64" ] && .venv/bin/python -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)'; then
  EXTRAS="docs,tinyasr"
fi
uv pip install -q --python .venv/bin/python -e ".[$EXTRAS]"
if [[ "$EXTRAS" == *tinyasr* ]]; then
  .venv/bin/python -m alfredo.voice download >/dev/null 2>&1 || true
fi
# PDFs (make_document) need Pango: brew install pango. Without it Alfred still runs; it says PDFs aren't available.
command -v brew >/dev/null && for f in pango brightness; do brew list "$f" >/dev/null 2>&1 || brew install -q "$f" >/dev/null 2>&1 || true; done

# OpenVPN Connect: connect the latest profile (live) whenever it starts, and never give up retrying.
OVPN="/Applications/OpenVPN Connect/OpenVPN Connect.app/Contents/MacOS/OpenVPN Connect"
if [ -x "$OVPN" ]; then
  "$OVPN" --set-setting=launch-options --value=connect-latest >/dev/null 2>&1 || true
  "$OVPN" --set-setting=timeout --value=0 >/dev/null 2>&1 || true
else
  echo "Warning: OpenVPN Connect isn't installed; Alfred will stay closed until the VPN is up."
fi

# A packaged install (from the hub: VERSION and release.pub beside core/) updates itself from the hub;
# a git checkout leaves these empty and is updated with git.
INSTALL_DIR=""; UPDATE_URL=""
if [ -f "$ROOT/VERSION" ] && [ -f "$ROOT/release.pub" ]; then
  INSTALL_DIR="$ROOT"
  UPDATE_URL="$(cat "$ROOT/update.url" 2>/dev/null || echo https://alfred.vayudev.ir)"
fi

# Two agents, started at login and kept alive: the VPN guard (keeps the Mac awake and the tunnel
# up, writes ~/.config/alfredo/vpn.json) and the core (refuses to work unless that file says up).
mkdir -p "$HOME/Library/LaunchAgents" "$HOME/Library/Logs" "$HOME/.config/alfredo"
chmod +x "$ROOT/macos/vpn-guard"
for label in com.alfredo.vpn com.alfredo.core; do
  plist="$HOME/Library/LaunchAgents/$label.plist"
  sed -e "s#__ROOT__#$ROOT#g" -e "s#__HOME__#$HOME#g" -e "s#__INSTALL__#$INSTALL_DIR#g" -e "s#__UPDATE_URL__#$UPDATE_URL#g" \
    "$ROOT/macos/$label.plist" > "$plist"
  launchctl bootout "gui/$(id -u)/$label" 2>/dev/null || true
  for _ in $(seq 20); do launchctl print "gui/$(id -u)/$label" >/dev/null 2>&1 || break; sleep 0.5; done  # bootout finishes in the background
  launchctl bootstrap "gui/$(id -u)" "$plist"
done

# The app: a native window (Swift, WebKit), built here with the Command Line Tools.
command -v swiftc >/dev/null || { echo "Building Alfred.app needs the Command Line Tools: xcode-select --install"; exit 1; }
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
swiftc -O -o "$APP/Contents/MacOS/Alfred" "$ROOT/macos/Alfred.swift"
cp "$ROOT/macos/Info.plist" "$APP/Contents/Info.plist"
chmod +x "$ROOT/macos/alfredo-window"

# Icon: render ui/icon.svg to an .icns (Quick Look draws the SVG).
TMP="$(mktemp -d)"
if qlmanage -t -s 1024 -o "$TMP" "$ROOT/ui/icon.svg" >/dev/null 2>&1 && [ -f "$TMP/icon.svg.png" ]; then
  mkdir -p "$TMP/alfredo.iconset"
  for s in 16 32 128 256 512; do
    sips -z $s $s "$TMP/icon.svg.png" --out "$TMP/alfredo.iconset/icon_${s}x${s}.png" >/dev/null
    sips -z $((s*2)) $((s*2)) "$TMP/icon.svg.png" --out "$TMP/alfredo.iconset/icon_${s}x${s}@2x.png" >/dev/null
  done
  iconutil -c icns "$TMP/alfredo.iconset" -o "$APP/Contents/Resources/alfredo.icns" || true
fi
rm -rf "$TMP"
codesign --force --sign - "$APP" >/dev/null 2>&1 || true  # a stable identity, so mic permission sticks
touch "$APP"

[ -n "$INSTALL_DIR" ] && echo "Alfred $(cat "$ROOT/VERSION") installed in $ROOT; it updates itself from $UPDATE_URL (menu: Set up updates)."
echo "Alfred is running on port 47900. Open Alfred from Launchpad or Spotlight: open \"$APP\""
echo "Logs: tail -f ~/Library/Logs/alfredo.log ~/Library/Logs/alfredo-vpn.log"
echo "Alfred works only while OpenVPN is connected to live. To keep it up with the lid closed too, run once:"
echo "  sudo pmset -a disablesleep 1"
