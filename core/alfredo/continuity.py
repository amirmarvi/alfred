"""Cross-OS Continuity: Universal Clipboard & Instant AirDrop across Mac, Linux, Windows, Android & iPhone.

Reuses Alfred's existing paired-device tokens and linked computer peers (`peers.py`):
- Shared Clipboard:
    * Pull this computer's OS clipboard straight to your phone/browser.
    * Push clipboard text from phone/browser to this computer OR forward to any linked peer computer.
    * Broadcasts a `continuity` event so paired screens show a one-tap Copy toast/card.
- Instant File Drop (`HOME/drops/`, mode 0600, max 25 MB per file, newest 40 kept):
    * Drop any file from Phone <-> Mac <-> Linux <-> Windows.
    * Optional `target` peer computer ID beams the file directly over the authenticated peer link
      (`/api/peer/continuity/receive`).
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import secrets
import time
from pathlib import Path
from typing import Any

from . import desktop
from .atlas import line
from .peers import _post

MAX_DROP_BYTES = 25 * 1024 * 1024
MAX_CLIP_CHARS = 100_000
KEEP_DROPS = 40


class ContinuityError(ValueError):
    """Safe user-facing message."""


class Continuity:
    """Universal Clipboard & Instant File Drop across devices and linked computers."""

    def __init__(self, home: Path, me_name: str, peers, broadcast, audit=None):
        self.dir = home / "drops"
        self.dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.index_file = self.dir / "index.json"
        self.me_name = me_name
        self.peers = peers
        self.broadcast = broadcast
        self.audit = audit or (lambda *a, **k: None)
        self.last_clip: dict[str, Any] = {"text": "", "from": "", "at": 0.0}
        self.drops: list[dict[str, Any]] = self._load()

    def _load(self) -> list[dict[str, Any]]:
        try:
            raw = json.loads(self.index_file.read_text())
            if isinstance(raw, list):
                return [x for x in raw if isinstance(x, dict) and x.get("id")]
        except (OSError, ValueError):
            pass
        return []

    def _save(self) -> None:
        self.dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        if len(self.drops) > KEEP_DROPS:
            stale = self.drops[:-KEEP_DROPS]
            self.drops = self.drops[-KEEP_DROPS:]
            for s in stale:
                if s.get("stored"):
                    (self.dir / s["stored"]).unlink(missing_ok=True)
        tmp = self.index_file.with_suffix(".tmp")
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            json.dump(self.drops, f, ensure_ascii=False)
        tmp.replace(self.index_file)

    def _peer(self, target: str) -> dict[str, Any]:
        if not self.peers:
            raise ContinuityError("No linked computers are configured.")
        t = str(target or "").strip()
        if t in self.peers.items:
            return self.peers.items[t]
        matches = [p for p in self.peers.items.values() if p.get("name", "").lower() == t.lower()]
        if len(matches) == 1:
            return matches[0]
        raise ContinuityError(f"Unknown linked computer '{t}'.")

    async def _send_to_peer(self, target: str, payload: dict[str, Any]) -> dict[str, Any]:
        peer = self._peer(target)
        urls = peer.get("urls") or []
        if not urls:
            raise ContinuityError(f"{peer.get('name') or peer['id']} has no reachable address.")
        last_err = "unreachable"
        for u in urls:
            try:
                ans = await asyncio.to_thread(_post, u, "/api/peer/continuity/receive", payload, peer["token"])
                return {"peer": peer.get("name") or peer["id"], "id": peer["id"], "ok": True, **ans}
            except RuntimeError as e:
                last_err = str(e)
        raise ContinuityError(f"Couldn't reach {peer.get('name') or peer['id']}: {last_err}")

    # ---- Clipboard ----

    async def clipboard_pull(self) -> dict[str, Any]:
        try:
            txt = await desktop.clipboard_read()
        except Exception as e:
            raise ContinuityError(str(e) or "Couldn't read clipboard.") from None
        return {"text": txt[:MAX_CLIP_CHARS], "from": self.me_name, "at": time.time()}

    async def clipboard_push(self, text: str, sender: str = "phone", target: str = "") -> dict[str, Any]:
        val = str(text or "")
        if not val or len(val) > MAX_CLIP_CHARS:
            raise ContinuityError(f"Clipboard text must be 1 to {MAX_CLIP_CHARS} characters.")
        if target and target not in ("here", "local"):
            res = await self._send_to_peer(target, {"kind": "clipboard", "text": val, "from": sender or self.me_name})
            self.audit("continuity_clip_peer", f"to={res['peer']} len={len(val)}", "normal", "ok")
            return res
        try:
            await desktop.clipboard_write(val)
        except Exception as e:
            raise ContinuityError(str(e) or "Couldn't write clipboard.") from None
        self.last_clip = {"text": val[:4000], "from": line(sender, 60) or "device", "at": time.time()}
        self.audit("continuity_clip", f"from={self.last_clip['from']} len={len(val)}", "auto", "ok")
        await self.broadcast({"type": "continuity", "kind": "clipboard", "from": self.last_clip["from"], "preview": val[:180], "at": self.last_clip["at"]})
        return {"ok": True, "where": self.me_name, "length": len(val)}

    # ---- File Drops ----

    async def save_drop(self, filename: str, data: bytes, sender: str = "phone", note: str = "", target: str = "") -> dict[str, Any]:
        if not data or len(data) > MAX_DROP_BYTES:
            raise ContinuityError(f"Drop files must be 1 byte to {MAX_DROP_BYTES // 1024 // 1024} MB.")
        safe_name = re.sub(r"[^\w.\- ()]+", "_", Path(filename or "file").name)[-120:] or "file"
        if target and target not in ("here", "local"):
            res = await self._send_to_peer(target, {
                "kind": "drop", "name": safe_name, "note": line(note, 200),
                "from": sender or self.me_name, "data_b64": base64.b64encode(data).decode("ascii"),
            })
            self.audit("continuity_drop_peer", f"{safe_name} -> {res['peer']} ({len(data)} B)", "normal", "ok")
            return res

        did = "d" + secrets.token_hex(6)
        stored = f"{did}-{safe_name}"
        dest = self.dir / stored
        with os.fdopen(os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
            f.write(data)
        item = {
            "id": did, "name": safe_name, "stored": stored, "size": len(data),
            "from": line(sender, 60) or "device", "note": line(note, 200), "at": time.time(),
        }
        self.drops.append(item)
        self._save()
        self.audit("continuity_drop", f"{safe_name} from={item['from']} ({len(data)} B)", "auto", "ok")
        pub = {k: item[k] for k in ("id", "name", "size", "from", "note", "at")}
        await self.broadcast({"type": "continuity", "kind": "drop", "item": pub})
        return pub

    async def receive_from_peer(self, payload: dict[str, Any], peer_name: str) -> dict[str, Any]:
        kind = str(payload.get("kind") or "")
        sender = line(payload.get("from") or peer_name, 60)
        if kind == "clipboard":
            return await self.clipboard_push(str(payload.get("text") or ""), sender=sender, target="here")
        if kind == "drop":
            raw_b64 = str(payload.get("data_b64") or "")
            try:
                data = base64.b64decode(raw_b64, validate=True)
            except ValueError:
                raise ContinuityError("Corrupted drop payload.") from None
            return await self.save_drop(str(payload.get("name") or "file"), data, sender=sender, note=str(payload.get("note") or ""), target="here")
        raise ContinuityError("Unknown continuity payload kind.")

    def drop_path(self, did: str) -> Path:
        item = next((x for x in self.drops if x["id"] == str(did or "")), None)
        if not item or not item.get("stored"):
            raise ContinuityError("That dropped file is no longer available.")
        p = (self.dir / item["stored"]).resolve()
        if not p.is_relative_to(self.dir.resolve()) or not p.is_file():
            raise ContinuityError("Dropped file missing.")
        return p

    async def delete_drop(self, did: str) -> None:
        item = next((x for x in self.drops if x["id"] == str(did or "")), None)
        if not item:
            raise ContinuityError("That dropped file isn't there.")
        self.drops = [x for x in self.drops if x["id"] != item["id"]]
        if item.get("stored"):
            (self.dir / item["stored"]).unlink(missing_ok=True)
        self._save()
        await self.broadcast({"type": "continuity", "kind": "deleted", "id": did})

    def view(self) -> dict[str, Any]:
        return {
            "me": self.me_name,
            "peers": self.peers.public() if self.peers else [],
            "last_clip": self.last_clip,
            "drops": [{k: x[k] for k in ("id", "name", "size", "from", "note", "at")} for x in reversed(self.drops)],
        }
