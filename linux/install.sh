#!/usr/bin/env bash
# Installs Alfred for this user: the core as a service that starts at login, and the app in the launcher.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# everything he uses that this computer doesn't have yet (asks for your password if something is missing)
"$ROOT/linux/tools.sh" || echo "Alfred still runs; the parts that need these say so. Try again later: $ROOT/linux/tools.sh"
command -v uv >/dev/null || { curl -LsSf https://astral.sh/uv/install.sh | sh; export PATH="$HOME/.local/bin:$PATH"; }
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
# Global Quick Command shortcut on GNOME (Super+Shift+A -> floating pill)
if command -v gsettings >/dev/null; then
  SLOT="/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/alfred-quick/"
  SCHEMA="org.gnome.settings-daemon.plugins.media-keys"
  CUR="$(gsettings get "$SCHEMA" custom-keybindings 2>/dev/null || echo "[]")"
  if [[ "$CUR" != *"$SLOT"* ]]; then
    if [ "$CUR" = "@as []" ] || [ "$CUR" = "[]" ]; then NEW="['$SLOT']"; else NEW="${CUR%]}, '$SLOT']"; fi
    gsettings set "$SCHEMA" custom-keybindings "$NEW" 2>/dev/null || true
  fi
  gsettings set "$SCHEMA.custom-keybinding:$SLOT" name "Alfred Quick Command" 2>/dev/null || true
  gsettings set "$SCHEMA.custom-keybinding:$SLOT" command "$ROOT/linux/alfred-app --quick" 2>/dev/null || true
  gsettings set "$SCHEMA.custom-keybinding:$SLOT" binding "<Super><Shift>a" 2>/dev/null || true
fi
systemctl --user daemon-reload
systemctl --user enable --now alfredo.service
echo "Alfred is running on port 47900. Open it from your app launcher, or run: $ROOT/linux/alfredo-window"
