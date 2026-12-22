"""Who may talk to Alfred: device tokens and one-time pairing codes.

Only SHA-256 digests of tokens are stored. The computer's own window gets a
token from a 0600 file; a phone gets one by redeeming a six-digit code that the
computer's window shows, once, for five minutes.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
import time
from pathlib import Path

CODE_TTL = 300
MAX_FAILED = 10


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Auth:
    def __init__(self, home: Path):
        self.home = home
        self.devices_file = home / "devices.json"
        self.desktop_file = home / "desktop.token"
        self._lock = threading.Lock()
        self._codes: dict[str, tuple[float, str]] = {}  # code -> (expires, "phone" | "computer")
        self._failed = 0
        self.devices: dict[str, dict] = {}
        if self.devices_file.exists():
            self.devices = json.loads(self.devices_file.read_text())
        self.desktop_token = self._ensure_desktop_token()

    def _save(self) -> None:
        tmp = self.devices_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.devices, indent=2))
        os.chmod(tmp, 0o600)
        tmp.replace(self.devices_file)

    def _ensure_desktop_token(self) -> str:
        if self.desktop_file.exists():
            token = self.desktop_file.read_text().strip()
            if _digest(token) in self.devices:
                return token
        token = "alf_" + secrets.token_urlsafe(32)
        fd = os.open(self.desktop_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(token)
        with self._lock:
            self.devices[_digest(token)] = {"name": "This computer", "kind": "desktop", "paired": int(time.time())}
            self._save()
        return token

    def check(self, token: str | None) -> dict | None:
        if not token:
            return None
        digest = _digest(token)
        dev = self.devices.get(digest)
        if dev:
            dev["seen"] = int(time.time())
            dev["id"] = digest[:12]
        return dev

    def revoke(self, device_id: str) -> bool:
        with self._lock:
            for digest, dev in list(self.devices.items()):
                if digest.startswith(device_id) and len(device_id) >= 12 and dev.get("kind") != "desktop":
                    del self.devices[digest]
                    self._save()
                    return True
        return False

    def listing(self) -> list[dict]:
        return [{"id": d[:12], "name": v["name"], "kind": v["kind"], "paired": v["paired"], "seen": v.get("seen")}
                for d, v in self.devices.items() if v.get("kind") != "computer"]  # linked computers show under Sync

    def new_code(self, kind: str = "phone") -> str:
        with self._lock:
            now = time.time()
            self._codes = {c: t for c, t in self._codes.items() if t[0] > now}
            code = f"{secrets.randbelow(10**6):06d}"
            while code in self._codes:
                code = f"{secrets.randbelow(10**6):06d}"
            self._codes[code] = (now + CODE_TTL, kind)
            self._failed = 0
            return code

    def redeem_code(self, code: str, kind: str) -> bool:
        """Use up a one-time code of this kind. Too many misses void every code."""
        with self._lock:
            if self._failed >= MAX_FAILED:
                return False
            entry = self._codes.get(code)
            if not entry or entry[0] < time.time() or entry[1] != kind:
                self._failed += 1
                if self._failed >= MAX_FAILED:
                    self._codes.clear()
                return False
            del self._codes[code]
            return True

    def redeem(self, code: str, name: str) -> str | None:
        """A phone's token for a valid phone code, or None."""
        if not self.redeem_code(code, "phone"):
            return None
        return self.issue("phone", name or "Phone")

    # ---- keys for other things than phones: linked computers ----
    def issue(self, kind: str, name: str, peer: str | None = None) -> str:
        token = "alf_" + secrets.token_urlsafe(32)
        with self._lock:
            self.devices[_digest(token)] = {"name": (name or kind)[:60], "kind": kind, "paired": int(time.time()),
                                            **({"peer": peer} if peer else {})}
            self._save()
        return token

    def revoke_token(self, token: str) -> None:
        with self._lock:
            if self.devices.pop(_digest(token), None) is not None:
                self._save()

    def rename_token(self, token: str, name: str, peer: str) -> None:
        with self._lock:
            dev = self.devices.get(_digest(token))
            if dev:
                dev["name"], dev["peer"] = str(name)[:60], peer
                self._save()

    def revoke_peer(self, peer: str, keep: str | None = None) -> None:
        """Drop every key held by that linked computer (but `keep`, a token just made for it)."""
        keep_d = _digest(keep) if keep else None
        with self._lock:
            gone = [d for d, v in self.devices.items() if v.get("kind") == "computer" and v.get("peer") == peer and d != keep_d]
            for d in gone:
                del self.devices[d]
            if gone:
                self._save()

    @property
    def locked_out(self) -> bool:
        return self._failed >= MAX_FAILED
