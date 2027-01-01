"""The configurable network & startup guard: optionally require a VPN, app, host:port, Wi-Fi,
or read-only system check before Alfred runs.

OFF by default so users are never forced into OpenVPN Connect or any specific tool.
Users can enable/disable it and choose any check on their system (macOS, Linux, Windows)
via Settings -> Network & Startup Guard (saved to HOME/gate.json, mode 0600).

Also preserves `vpn_state(path, now)` for backwards compatibility with legacy `vpn.json`
status files and tests.
"""
from __future__ import annotations

import asyncio
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable

STALE_AFTER = 20  # seconds; the guard writes every 5
VALID_KINDS = ("none", "any_vpn", "app", "host_port", "openvpn", "wifi", "command")

# Well-known VPN / proxy / tunnel apps discovered automatically on the user's machine.
KNOWN_VPN_APPS = (
    "OpenVPN Connect",
    "WireGuard",
    "Tailscale",
    "Cloudflare WARP",
    "Mullvad VPN",
    "ProtonVPN",
    "Proton VPN",
    "Viscosity",
    "Tunnelblick",
    "Cisco AnyConnect Secure Mobility Client",
    "Cisco Secure Client",
    "GlobalProtect",
    "FortiClient",
    "NordVPN",
    "ExpressVPN",
    "Surfshark",
    "Outline",
    "ClashX",
    "ClashX Pro",
    "Clash Verge",
    "V2RayU",
    "V2RayXS",
    "v2rayN",
    "Hiddify",
    "Nekoray",
    "Sing-box",
    "Shadowrocket",
    "Little Snitch",
    "ZeroTier",
)

DEFAULT_CONFIG: dict = {
    "enabled": False,
    "kind": "none",
    "label": "",
    "app": "",
    "host": "",
    "port": 0,
    "wifi": "",
    "command": "",
    "auto_launch": False,
}


class GateError(ValueError):
    """Invalid gate configuration."""


def status_file() -> Path | None:
    p = os.environ.get("ALFREDO_VPN_STATUS", "").strip()
    return Path(p).expanduser() if p else None


def vpn_state(path: Path | None = None, now: float | None = None) -> dict:
    """Legacy status-file reader: {"required": bool, "ok": bool, "host": str, "why": str}"""
    path = path if path is not None else status_file()
    if path is None:
        return {"required": False, "ok": True, "host": "", "why": ""}
    now = time.time() if now is None else now
    try:
        s = json.loads(path.read_text())
    except (OSError, ValueError):
        return {"required": True, "ok": False, "host": "", "why": "The VPN guard isn't running."}
    if s.get("enabled") is False:
        return {"required": False, "ok": True, "host": "", "why": ""}
    host = str(s.get("host", ""))
    if not isinstance(s.get("checked"), (int, float)) or now - s["checked"] > STALE_AFTER:
        return {"required": True, "ok": False, "host": host, "why": "The VPN guard has stopped reporting."}
    if s.get("up") is not True:
        why = str(s.get("why", "")).strip() or f"OpenVPN isn't connected to {host}."
        return {"required": True, "ok": False, "host": host, "why": why}
    return {"required": True, "ok": True, "host": host, "why": ""}


def _run_out(args: list[str], timeout: float = 2.5) -> tuple[int, str]:
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "").strip()
    except (OSError, subprocess.SubprocessError):
        return -1, ""


def _platform_name() -> str:
    if sys.platform == "darwin":
        return "macos"
    if sys.platform.startswith("win"):
        return "windows"
    return "linux"


def _normalize_app(name: str) -> str:
    n = str(name or "").strip()
    if n.lower().endswith(".app"):
        n = n[:-4]
    if n.lower().endswith(".exe"):
        n = n[:-4]
    return n.strip()


def _check_tcp(host: str, port: int, timeout: float = 2.5) -> tuple[bool, str]:
    host = str(host or "").strip()
    if not host or not (1 <= int(port or 0) <= 65535):
        return False, "Set both host and port (1–65535) to check reachability."
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True, ""
    except OSError:
        return False, f"Cannot reach {host}:{port}."


def _list_running_processes() -> list[str]:
    plat = _platform_name()
    if plat == "macos":
        rc, out = _run_out(["ps", "-axo", "comm="], timeout=2.0)
        if rc != 0:
            return []
        return [line.strip() for line in out.splitlines() if line.strip()]
    if plat == "windows":
        rc, out = _run_out(["tasklist", "/FO", "CSV", "/NH"], timeout=3.0)
        if rc != 0:
            return []
        names = []
        for line in out.splitlines():
            line = line.strip()
            if line.startswith('"'):
                parts = line.split('","')
                names.append(parts[0].lstrip('"'))
        return names
    rc, out = _run_out(["ps", "-eo", "comm=,args="], timeout=2.0)
    if rc != 0:
        return []
    return [line.strip() for line in out.splitlines() if line.strip()]


def _check_app_running(app: str, procs: list[str] | None = None) -> tuple[bool, str]:
    target = _normalize_app(app)
    if not target:
        return False, "Choose an app or process to require."
    needle = target.lower()
    entries = procs if procs is not None else _list_running_processes()
    for entry in entries:
        low = entry.lower()
        base = os.path.basename(entry.split()[0]).lower() if entry else ""
        if base.endswith(".exe"):
            base = base[:-4]
        if base == needle or needle in low:
            return True, ""
    return False, f"{target} is not running."


def _detect_active_vpns() -> list[str]:
    """Return human-readable active VPN connections / tunnel interfaces on this machine."""
    plat = _platform_name()
    found: list[str] = []
    if plat == "macos":
        rc, out = _run_out(["scutil", "--nc", "list"], timeout=2.0)
        if rc == 0:
            for line in out.splitlines():
                if "(Connected)" in line:
                    m = re.search(r'"([^"]+)"', line)
                    found.append(m.group(1) if m else "macOS VPN")
        rc, out = _run_out(["route", "-n", "get", "1.1.1.1"], timeout=2.0)
        if rc == 0:
            m = re.search(r"interface:\s*(\S+)", out)
            if m and re.match(r"^(utun|tun|tap|wg|ppp|ipsec)", m.group(1)):
                iface = m.group(1)
                if not any(iface in x for x in found):
                    found.append(f"Default route via {iface}")
        # Also detect split-tunnel VPNs (utun/wg/tun/ppp with a real IPv4 address)
        rc, out = _run_out(["ifconfig"], timeout=2.0)
        if rc == 0:
            cur_iface = ""
            is_up = False
            for line in out.splitlines():
                if not line.startswith(("\t", " ")):
                    cur_iface = line.split(":", 1)[0].strip()
                    is_up = "UP" in line and "RUNNING" in line
                elif is_up and re.match(r"^(utun|tun|tap|wg|ppp|ipsec)\d*", cur_iface):
                    m = re.search(r"\binet\s+(\d+\.\d+\.\d+\.\d+)", line)
                    if m and not m.group(1).startswith(("127.", "169.254.")):
                        tag = f"{cur_iface} ({m.group(1)})"
                        if not any(cur_iface in x for x in found):
                            found.append(tag)
        return found

    if plat == "linux":
        rc, out = _run_out(["nmcli", "-t", "-f", "NAME,TYPE,STATE", "con", "show", "--active"], timeout=2.0)
        if rc == 0:
            for line in out.splitlines():
                parts = line.split(":")
                if len(parts) >= 3 and parts[1] in ("vpn", "wireguard", "tun") and parts[2] == "activated":
                    found.append(f"{parts[0]} ({parts[1]})")
        net_dir = Path("/sys/class/net")
        if net_dir.is_dir():
            for p in sorted(net_dir.iterdir()):
                name = p.name
                if re.match(r"^(tun|tap|wg|tailscale|ppp|nordlynx|mullvad|zt)", name):
                    try:
                        st = (p / "operstate").read_text().strip().lower()
                    except OSError:
                        st = ""
                    if st in ("up", "unknown"):
                        if not any(name in x for x in found):
                            found.append(name)
        return found

    # Windows
    rc, out = _run_out(
        ["powershell", "-NoProfile", "-Command",
         "Get-NetAdapter | Where-Object { $_.Status -eq 'Up' -and ($_.InterfaceDescription -match 'VPN|WireGuard|TAP|Wintun|Tailscale|OpenVPN|ZeroTier|Cisco|Fortinet|PANGP') } | Select-Object -ExpandProperty Name"],
        timeout=3.5,
    )
    if rc == 0:
        for line in out.splitlines():
            line = line.strip()
            if line:
                found.append(line)
    return found


def _current_wifi_ssid() -> str:
    plat = _platform_name()
    if plat == "macos":
        rc, out = _run_out(["networksetup", "-listallhardwareports"], timeout=2.0)
        dev = "en0"
        if rc == 0:
            lines = out.splitlines()
            for i, line in enumerate(lines):
                if "Wi-Fi" in line or "AirPort" in line:
                    for nxt in lines[i + 1 : i + 4]:
                        if nxt.startswith("Device:"):
                            dev = nxt.split(":", 1)[1].strip()
                            break
                    break
        rc, out = _run_out(["networksetup", "-getairportnetwork", dev], timeout=2.0)
        if rc == 0 and ":" in out and "not associated" not in out.lower():
            ssid = out.split(":", 1)[1].strip()
            if ssid and ssid.lower() != "<redacted>":
                return ssid
        return ""
    if plat == "linux":
        rc, out = _run_out(["nmcli", "-t", "-f", "active,ssid", "dev", "wifi"], timeout=2.0)
        if rc == 0:
            for line in out.splitlines():
                if line.startswith("yes:"):
                    return line[4:].strip()
        rc, out = _run_out(["iwgetid", "-r"], timeout=2.0)
        return out if rc == 0 else ""
    rc, out = _run_out(["netsh", "wlan", "show", "interfaces"], timeout=2.5)
    if rc == 0:
        for line in out.splitlines():
            m = re.match(r"^\s*SSID\s*:\s*(.+)$", line)
            if m and not line.strip().startswith("BSSID"):
                return m.group(1).strip()
    return ""


def _discover_apps(procs: list[str] | None = None) -> tuple[list[dict], list[str]]:
    """Discover installed VPN/network apps and currently running apps on this machine."""
    plat = _platform_name()
    entries = procs if procs is not None else _list_running_processes()
    low_entries = [e.lower() for e in entries]

    def _is_running(name: str) -> bool:
        needle = _normalize_app(name).lower()
        return bool(needle) and any(needle in e for e in low_entries)

    vpn_apps: list[dict] = []
    seen_vpn: set[str] = set()
    known_low = {k.lower(): k for k in KNOWN_VPN_APPS}

    if plat == "macos":
        roots = [Path("/Applications"), Path.home() / "Applications"]
        candidates: list[Path] = []
        for root in roots:
            if not root.is_dir():
                continue
            try:
                for p in root.iterdir():
                    if p.suffix == ".app":
                        candidates.append(p)
                    elif p.is_dir() and not p.name.startswith("."):
                        try:
                            for sub in p.iterdir():
                                if sub.suffix == ".app":
                                    candidates.append(sub)
                        except OSError:
                            pass
            except OSError:
                pass
        for app_path in sorted(candidates, key=lambda x: x.name.lower()):
            stem = app_path.stem
            low = stem.lower()
            is_vpn = low in known_low or any(tok in low for tok in ("vpn", "wireguard", "tailscale", "warp", "clash", "v2ray", "hiddify", "outline", "nekoray", "proxy", "zerotier", "tunnel", "viscosity"))
            if is_vpn and low not in seen_vpn:
                seen_vpn.add(low)
                vpn_apps.append({"name": stem, "path": str(app_path), "running": _is_running(stem)})

        # Running GUI apps (from /Applications/.../*.app/Contents/MacOS/...)
        running_gui: list[str] = []
        seen_gui: set[str] = set()
        for e in entries:
            m = re.search(r"/([^/]+)\.app/Contents/MacOS/", e)
            if m:
                nm = m.group(1)
                if nm.lower() not in seen_gui and not nm.startswith(("Alfred", "com.apple.")):
                    seen_gui.add(nm.lower())
                    running_gui.append(nm)
        running_gui.sort(key=str.lower)
        return vpn_apps, running_gui[:40]

    if plat == "linux":
        for cli, label in (
            ("openvpn", "OpenVPN"),
            ("wg", "WireGuard"),
            ("tailscale", "Tailscale"),
            ("warp-cli", "Cloudflare WARP"),
            ("mullvad", "Mullvad VPN"),
            ("protonvpn-cli", "Proton VPN"),
            ("clash", "Clash"),
            ("v2ray", "V2Ray"),
            ("sing-box", "Sing-box"),
            ("hiddify", "Hiddify"),
            ("zerotier-cli", "ZeroTier"),
        ):
            found_bin = shutil.which(cli)
            if found_bin and label.lower() not in seen_vpn:
                seen_vpn.add(label.lower())
                vpn_apps.append({"name": cli, "label": label, "path": found_bin, "running": _is_running(cli)})
        running: list[str] = []
        seen_r: set[str] = set()
        for e in entries:
            nm = os.path.basename(e.split()[0]) if e else ""
            if nm and nm.lower() not in seen_r and not nm.startswith(("[", "kworker", "systemd")):
                seen_r.add(nm.lower())
                running.append(nm)
        running.sort(key=str.lower)
        return vpn_apps, running[:40]

    # Windows
    prog_dirs = [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")),
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")),
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs",
    ]
    for root in prog_dirs:
        if not root.is_dir():
            continue
        try:
            for p in root.iterdir():
                low = p.name.lower()
                if any(tok in low for tok in ("vpn", "wireguard", "tailscale", "cloudflare", "clash", "v2ray", "hiddify", "outline", "zerotier")):
                    if low not in seen_vpn:
                        seen_vpn.add(low)
                        vpn_apps.append({"name": p.name, "path": str(p), "running": _is_running(p.name)})
        except OSError:
            pass
    running_w: list[str] = []
    seen_w: set[str] = set()
    for e in entries:
        nm = _normalize_app(e)
        if nm and nm.lower() not in seen_w and nm.lower() not in ("svchost", "system", "registry", "csrss", "smss", "wininit"):
            seen_w.add(nm.lower())
            running_w.append(nm)
    running_w.sort(key=str.lower)
    return vpn_apps, running_w[:40]


class Gate:
    """User-configurable startup / network prerequisite guard persisted in HOME/gate.json."""

    def __init__(
        self,
        home: Path,
        audit: Callable[..., None] | None = None,
        is_readonly_cmd: Callable[[str], bool] | None = None,
        status_path: Path | None = None,
    ):
        self.home = Path(home)
        self.file = self.home / "gate.json"
        self.status_path = status_path if status_path is not None else status_file()
        self._audit = audit or (lambda *_a, **_k: None)
        self._is_readonly_cmd = is_readonly_cmd
        self._config: dict = dict(DEFAULT_CONFIG)
        self._status: dict = {"required": False, "ok": True, "host": "", "why": "", "kind": "none", "label": "", "app": "", "checked": 0}
        self._load()
        self.refresh_sync()

    def _load(self) -> None:
        if not self.file.exists():
            self._config = dict(DEFAULT_CONFIG)
            return
        try:
            raw = json.loads(self.file.read_text())
            if isinstance(raw, dict):
                self._config = self._sanitize(raw, strict=False)
        except (OSError, ValueError):
            self._config = dict(DEFAULT_CONFIG)

    def _save(self) -> None:
        self.home.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = self.file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self._config, indent=2, ensure_ascii=False))
        os.chmod(tmp, 0o600)
        tmp.replace(self.file)

    def _write_status_file(self, st: dict) -> None:
        if self.status_path is None:
            return
        try:
            self.status_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "enabled": bool(st.get("required", False)),
                "up": bool(st.get("ok", True)),
                "kind": st.get("kind", "none"),
                "label": st.get("label", ""),
                "app": st.get("app", ""),
                "host": st.get("host", ""),
                "why": st.get("why", ""),
                "checked": round(time.time(), 2),
            }
            tmp = self.status_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False))
            tmp.replace(self.status_path)
        except OSError:
            pass

    def _sanitize(self, data: dict, strict: bool = True) -> dict:
        enabled = bool(data.get("enabled", False))
        kind = str(data.get("kind", "none") or "none").strip().lower()
        if kind not in VALID_KINDS:
            if strict:
                raise GateError(f"Unknown guard type: {kind}. Choose from {', '.join(VALID_KINDS)}.")
            kind = "none"
        if not enabled:
            # Keep user's saved rule fields so toggling back ON remembers their previous setup!
            pass
        elif kind == "none":
            enabled = False

        label = str(data.get("label", "") or "").strip()[:80]
        app = str(data.get("app", "") or "").strip()[:120]
        host = str(data.get("host", "") or "").strip()[:200]
        try:
            port = int(data.get("port", 0) or 0)
        except (TypeError, ValueError):
            if strict:
                raise GateError("Port must be a number between 1 and 65535.")
            port = 0
        if port < 0 or port > 65535:
            if strict:
                raise GateError("Port must be between 1 and 65535.")
            port = 0
        wifi = str(data.get("wifi", "") or "").strip()[:100]
        command = str(data.get("command", "") or "").strip()[:400]
        auto_launch = bool(data.get("auto_launch", False))

        if strict and enabled:
            if kind == "app" and not app:
                raise GateError("Pick an app or process name to require.")
            if kind == "host_port" and (not host or not (1 <= port <= 65535)):
                raise GateError("Enter both a host and a port (1–65535).")
            if kind == "wifi" and not wifi:
                raise GateError("Enter the Wi-Fi network name (SSID) to require.")
            if kind == "command":
                if not command:
                    raise GateError("Enter a read-only check command.")
                if self._is_readonly_cmd and not self._is_readonly_cmd(command):
                    raise GateError("Only read-only check commands are allowed (no writes, deletes, or shell pipes).")
            if kind == "openvpn":
                if not app:
                    app = "OpenVPN Connect"
                if host and not (1 <= port <= 65535):
                    raise GateError("Enter a valid port (1–65535) for the OpenVPN server, or leave host empty to check any OpenVPN tunnel.")

        return {
            "enabled": enabled,
            "kind": kind,
            "label": label,
            "app": app,
            "host": host,
            "port": port,
            "wifi": wifi,
            "command": command,
            "auto_launch": auto_launch,
        }

    def evaluate(self, cfg: dict) -> dict:
        """Synchronously evaluate a gate config dict without mutating saved state."""
        now = time.time()
        enabled = bool(cfg.get("enabled", False))
        kind = str(cfg.get("kind", "none") or "none")
        label = str(cfg.get("label", "") or "")
        app = str(cfg.get("app", "") or "")
        host = str(cfg.get("host", "") or "")
        port = int(cfg.get("port", 0) or 0)
        wifi = str(cfg.get("wifi", "") or "")
        command = str(cfg.get("command", "") or "")

        if not enabled or kind == "none":
            return {"required": False, "ok": True, "kind": "none", "label": "", "app": "", "host": "", "why": "", "checked": now}

        ok = False
        why = ""
        detail = ""

        if kind == "any_vpn":
            vpns = _detect_active_vpns()
            if vpns:
                ok = True
                detail = ", ".join(vpns[:3])
            else:
                why = "No active VPN connection detected."

        elif kind == "app":
            ok, why = _check_app_running(app)
            if ok:
                detail = f"{_normalize_app(app)} is running"

        elif kind == "host_port":
            ok, why = _check_tcp(host, port)
            if ok:
                detail = f"{host}:{port} reachable"

        elif kind == "openvpn":
            app_name = app or "OpenVPN Connect"
            app_ok, _ = _check_app_running(app_name)
            if not app_ok:
                app_ok, _ = _check_app_running("openvpn")
            vpns = _detect_active_vpns()
            if host and port:
                tcp_ok, _ = _check_tcp(host, port)
                if app_ok and (vpns or tcp_ok):
                    ok = True
                    detail = f"OpenVPN up ({host}:{port})"
                else:
                    why = f"OpenVPN isn't connected to {host}."
            else:
                if app_ok and vpns:
                    ok = True
                    detail = f"OpenVPN up ({', '.join(vpns[:2])})"
                else:
                    why = "OpenVPN isn't connected."
            app = app_name

        elif kind == "wifi":
            cur = _current_wifi_ssid()
            if cur and cur.lower() == wifi.lower():
                ok = True
                detail = f"Connected to Wi-Fi {cur}"
            else:
                why = f"Not connected to Wi-Fi \"{wifi}\"" + (f" (current: {cur})." if cur else ".")

        elif kind == "command":
            if self._is_readonly_cmd and not self._is_readonly_cmd(command):
                ok = False
                why = "Guard command blocked: only read-only commands are permitted."
            else:
                try:
                    p = subprocess.run(command, shell=True, capture_output=True, text=True, timeout=4.0)
                    ok = p.returncode == 0
                    if ok:
                        detail = (p.stdout or "Command exited 0").strip()[:120]
                    else:
                        err = (p.stderr or p.stdout or "").strip()[:120]
                        why = f"Check command failed (exit {p.returncode})" + (f": {err}" if err else ".")
                except subprocess.TimeoutExpired:
                    why = "Check command timed out."
                except OSError as e:
                    why = f"Check command couldn't run: {e}"

        display = label or (
            app if kind in ("app", "openvpn")
            else f"{host}:{port}" if kind == "host_port"
            else f"Wi-Fi: {wifi}" if kind == "wifi"
            else "Any active VPN" if kind == "any_vpn"
            else "Custom check"
        )
        return {
            "required": True,
            "ok": ok,
            "kind": kind,
            "label": display,
            "app": app,
            "host": host,
            "why": "" if ok else why,
            "detail": detail,
            "checked": now,
        }

    def refresh_sync(self) -> dict:
        # Pick up external edits to gate.json (e.g. macOS Alfred.app "Turn off guard" button)
        self._load()
        st = self.evaluate(self._config)
        self._status = st
        self._write_status_file(st)
        return dict(st)

    async def refresh(self) -> dict:
        return await asyncio.to_thread(self.refresh_sync)

    def state(self) -> dict:
        """Fast cached state for middleware & loops (refreshed every 5s and on config changes)."""
        return dict(self._status)

    def config(self) -> dict:
        return dict(self._config)

    def configure(self, data: dict) -> dict:
        clean = self._sanitize(data, strict=True)
        self._config = clean
        self._save()
        st = self.refresh_sync()
        self._audit("gate_settings", f"enabled={clean['enabled']} kind={clean['kind']} label={st.get('label', '')}", "normal", "ok")
        return {"config": self.config(), "status": st}

    def test_candidate(self, data: dict) -> dict:
        clean = self._sanitize(data, strict=True)
        # Force evaluation as enabled during test if a non-none kind was chosen
        test_cfg = dict(clean)
        if test_cfg["kind"] != "none":
            test_cfg["enabled"] = True
        return self.evaluate(test_cfg)

    def discover(self) -> dict:
        procs = _list_running_processes()
        vpn_apps, running_apps = _discover_apps(procs)
        active_vpns = _detect_active_vpns()
        wifi = _current_wifi_ssid()
        presets = [
            {"label": "Off (always allow Alfred)", "enabled": False, "kind": "none"},
            {"label": "Any active VPN / tunnel", "enabled": True, "kind": "any_vpn"},
        ]
        for a in vpn_apps[:6]:
            presets.append({"label": f"App: {a['name']}", "enabled": True, "kind": "app", "app": a["name"]})
        presets.append({"label": "Local proxy (127.0.0.1:7890)", "enabled": True, "kind": "host_port", "host": "127.0.0.1", "port": 7890})
        if wifi:
            presets.append({"label": f"Wi-Fi: {wifi}", "enabled": True, "kind": "wifi", "wifi": wifi})
        return {
            "platform": _platform_name(),
            "vpn_apps": vpn_apps,
            "running_apps": running_apps,
            "active_vpns": active_vpns,
            "wifi": wifi,
            "presets": presets,
        }

    def public(self, include_discover: bool = True) -> dict:
        out = {
            "config": self.config(),
            "status": self.state(),
            "kinds": list(VALID_KINDS),
        }
        if include_discover:
            out["discovered"] = self.discover()
        return out

    async def loop(self) -> None:
        """Keep cached status and vpn.json fresh every 5 seconds."""
        while True:
            try:
                await self.refresh()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                print(f"[alfred gate] {e!r}", flush=True)
            await asyncio.sleep(5)
