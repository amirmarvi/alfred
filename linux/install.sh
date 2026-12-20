#!/usr/bin/env bash
# Installs Alfredo for this user: the core as a service that starts at login, and the app in the launcher.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT/core"
[ -x .venv/bin/python ] || uv venv -q .venv
uv pip install -q --python .venv/bin/python -e .
mkdir -p ~/.config/systemd/user ~/.local/share/applications ~/.local/share/icons/hicolor/scalable/apps
sed "s#%h/projects/myjarvis#$ROOT#g" "$ROOT/linux/alfredo.service" > ~/.config/systemd/user/alfredo.service
sed "s#%h/projects/myjarvis#$ROOT#g" "$ROOT/linux/alfredo.desktop" > ~/.local/share/applications/alfredo.desktop
cp "$ROOT/ui/icon.svg" ~/.local/share/icons/hicolor/scalable/apps/alfredo.svg
systemctl --user daemon-reload
systemctl --user enable --now alfredo.service
echo "Alfredo is running on port 47900. Open it from your app launcher, or run: $ROOT/linux/alfredo-window"
