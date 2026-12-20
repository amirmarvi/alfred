"""The network gate: Alfred works only while a required VPN is up.

Off unless ALFREDO_VPN_STATUS names a status file. On macOS, `macos/vpn-guard watch` writes it
every few seconds as {"up": bool, "host": str, "checked": unix-seconds}. Fails closed: a missing,
unreadable, stale or "down" file means Alfred stays shut.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

STALE_AFTER = 20  # seconds; the guard writes every 5


def status_file() -> Path | None:
    p = os.environ.get("ALFREDO_VPN_STATUS", "").strip()
    return Path(p).expanduser() if p else None


def vpn_state(path: Path | None = None, now: float | None = None) -> dict:
    """{"required": bool, "ok": bool, "host": str, "why": str}"""
    path = path if path is not None else status_file()
    if path is None:
        return {"required": False, "ok": True, "host": "", "why": ""}
    now = time.time() if now is None else now
    try:
        s = json.loads(path.read_text())
    except (OSError, ValueError):
        return {"required": True, "ok": False, "host": "", "why": "The VPN guard isn't running."}
    host = str(s.get("host", ""))
    if not isinstance(s.get("checked"), (int, float)) or now - s["checked"] > STALE_AFTER:
        return {"required": True, "ok": False, "host": host, "why": "The VPN guard has stopped reporting."}
    if s.get("up") is not True:
        return {"required": True, "ok": False, "host": host, "why": f"OpenVPN isn't connected to {host}."}
    return {"required": True, "ok": True, "host": host, "why": ""}
