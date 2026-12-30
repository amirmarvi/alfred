#!/usr/bin/env bash
# The outside programs and libraries Alfred uses on Linux: finds the ones that are missing and installs them.
#   linux/tools.sh           install what's missing (asks for the password when it isn't root)
#   linux/tools.sh --check   only say what's missing (exit 1 when something is)
# The .deb runs it by itself after every install and update (packaging/debian/postinst), since the updater
# installs with plain dpkg, which fetches nothing. Never removes a package.
set -u
CHECK=""; [ "${1:-}" = --check ] && CHECK=1
PY=/usr/bin/python3
typelib() { "$PY" -c "import gi; gi.require_version('$1', '$2')" 2>/dev/null; }
gst() { "$PY" -c "
import gi; gi.require_version('Gst', '1.0')
from gi.repository import Gst
Gst.init(None); raise SystemExit(0 if Gst.ElementFactory.find('$1') else 1)" 2>/dev/null; }
has() { command -v "$1" >/dev/null 2>&1; }
x11() { for s in $(loginctl list-sessions --no-legend 2>/dev/null | awk '{print $1}'); do [ "$(loginctl show-session "$s" -p Type --value 2>/dev/null)" = x11 ] && return 0; done; return 1; }

if   has apt-get; then PM=apt; elif has dnf; then PM=dnf; elif has pacman; then PM=pacman; elif has zypper; then PM=zypper; else PM=""; fi
MISSING=()
need() {  # need <test...> -- <apt> <dnf> <pacman> <zypper>
  local t=(); while [ "$1" != -- ]; do t+=("$1"); shift; done; shift
  "${t[@]}" && return
  case "$PM" in apt) MISSING+=("$1");; dnf) MISSING+=("$2");; pacman) MISSING+=("$3");; zypper) MISSING+=("$4");; *) MISSING+=("$1");; esac
}
look() {
  MISSING=()
  # the window, and the tray icon
  need "$PY" -c 'import gi' 2>/dev/null   -- python3-gi python3-gobject python-gobject python3-gobject
  need typelib WebKit2 4.1                -- gir1.2-webkit2-4.1 webkit2gtk4.1 webkit2gtk-4.1 typelib-1_0-WebKit2-4_1
  need typelib AyatanaAppIndicator3 0.1   -- gir1.2-ayatanaappindicator3-0.1 libayatana-appindicator-gtk3 libayatana-appindicator typelib-1_0-AyatanaAppIndicator3-0_1
  # seeing the screen and using the mouse and keyboard (alfred-hands)
  need "$PY" -c 'import PIL' 2>/dev/null  -- python3-pil python3-pillow python-pillow python3-Pillow
  need typelib Gst 1.0                    -- gir1.2-gstreamer-1.0 gstreamer1 gstreamer typelib-1_0-Gst-1_0
  need gst videoconvert                   -- gstreamer1.0-plugins-base gstreamer1-plugins-base gst-plugins-base gstreamer-plugins-base
  need gst pipewiresrc                    -- gstreamer1.0-pipewire pipewire-gstreamer gst-plugin-pipewire gstreamer-plugin-pipewire
  need has wl-copy                        -- wl-clipboard wl-clipboard wl-clipboard wl-clipboard
  # notifications and brightness
  need has notify-send                    -- libnotify-bin libnotify libnotify libnotify-tools
  need has brightnessctl                  -- brightnessctl brightnessctl brightnessctl brightnessctl
  if x11; then  # the older kind of desktop session needs its own
    need has xclip -- xclip xclip xclip xclip; need has xdotool -- xdotool xdotool xdotool xdotool
    need has wmctrl -- wmctrl wmctrl wmctrl wmctrl; need has scrot -- scrot scrot scrot scrot
  fi
}
install() {
  case "$PM" in
    apt) DEBIAN_FRONTEND=noninteractive NEEDRESTART_SUSPEND=1 $SUDO env DEBIAN_FRONTEND=noninteractive NEEDRESTART_SUSPEND=1 \
           apt-get install -y -q --no-remove --no-install-recommends -o DPkg::Lock::Timeout=900 "$@" ;;
    dnf) $SUDO dnf install -y -q "$@" ;;
    pacman) $SUDO pacman -S --needed --noconfirm "$@" ;;
    zypper) $SUDO zypper --non-interactive install --no-recommends "$@" ;;
  esac
}

look
[ ${#MISSING[@]} -eq 0 ] && { echo "Alfred has every tool he needs."; exit 0; }
echo "Missing: ${MISSING[*]}"
[ -n "$CHECK" ] && exit 1
[ -n "$PM" ] || { echo "I don't know this Linux's package manager; install them yourself." >&2; exit 1; }
SUDO=""; [ "$(id -u)" = 0 ] || SUDO=sudo
for try in 1 2 3; do
  [ "$PM" = apt ] && { [ "$try" -gt 1 ] || [ -z "$(ls /var/lib/apt/lists/*_Packages* 2>/dev/null | head -1)" ]; } && $SUDO apt-get update -q >/dev/null 2>&1
  install "${MISSING[@]}" >/dev/null 2>&1 || for p in "${MISSING[@]}"; do install "$p" >/dev/null 2>&1 || true; done  # one unknown name mustn't stop the rest
  look
  [ ${#MISSING[@]} -eq 0 ] && { echo "Installed. Alfred has every tool he needs."; exit 0; }
  [ "$try" -lt 3 ] && sleep "${ALFRED_TOOLS_WAIT:-10}"
done
echo "Still missing: ${MISSING[*]} (is this computer online?)" >&2
exit 1
