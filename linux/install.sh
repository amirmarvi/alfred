#!/usr/bin/env bash
# Installs Alfred for this user: the core as a service that starts at login, and the app in the launcher.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT/core"
[ -x .venv/bin/python ] || uv venv -q .venv
uv pip install -q --python .venv/bin/python -e .
mkdir -p ~/.config/systemd/user ~/.local/share/applications ~/.local/share/icons/hicolor/scalable/apps
sed "s#%h/projects/myjarvis#$ROOT#g" "$ROOT/linux/alfredo.service" > ~/.config/systemd/user/alfredo.service
sed "s#%h/projects/myjarvis#$ROOT#g" "$ROOT/linux/alfredo.desktop" > ~/.local/share/applications/alfredo.desktop
cp "$ROOT/ui/icon.svg" ~/.local/share/icons/hicolor/scalable/apps/alfredo.svg
# the screensaver and Alfred on the lock screen (GNOME only); GNOME loads it at the next login
if command -v gnome-extensions >/dev/null; then
  EXT=~/.local/share/gnome-shell/extensions/alfred@vayudev.ir
  mkdir -p "$EXT" && cp -r "$ROOT/linux/gnome-extension/alfred@vayudev.ir/." "$EXT/"
  gnome-extensions enable alfred@vayudev.ir 2>/dev/null || true
fi
systemctl --user daemon-reload
systemctl --user enable --now alfredo.service
/usr/bin/python3 -c 'import gi; gi.require_version("WebKit2", "4.1")' 2>/dev/null \
  || echo "For the native window install: sudo apt install python3-gi gir1.2-webkit2-4.1 (until then Alfred opens in Chrome)"
echo "Alfred is running on port 47900. Open it from your app launcher, or run: $ROOT/linux/alfredo-window"
