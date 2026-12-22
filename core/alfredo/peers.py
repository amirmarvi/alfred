"""Linked computers: Alfred's cores talk to each other directly to keep reminders in sync.

No Claude and no central server. Linking two computers is one exchange:
  1. Computer B makes a one-time code (POST /api/peers/invite; the phone asks for it, or B's window).
  2. Computer A is told B's address and the code (POST /api/peers/link {url, code}).
  3. A calls B: POST {url}/api/peers/accept {code, from, port, addresses, token}, where token is a
     new key A made for B. B checks the code, keeps A (address = where the call came from), and
     answers with its own new key for A. Both sides now hold a key for the other.
Keys of kind "computer" are good only for the sync endpoints, never for talking to Alfred.

peers.json (0600): {"<computer id>": {"id", "name", "urls": [...], "token": <their key for us>,
                    "ok": epoch of last good sync, "error": last problem or ""}}
"""
from __future__ import annotations

import asyncio
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

from .reminders import SYNC_SECONDS, Reminders

TIMEOUT = 8


def _post(url: str, path: str, body: dict, token: str | None = None) -> dict:
    data = json.dumps(body, ensure_ascii=False).encode()
    req = urllib.request.Request(url.rstrip("/") + path, data=data, method="POST",
                                 headers={"Content-Type": "application/json",
                                          **({"Authorization": f"Bearer {token}"} if token else {})})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read()).get("detail")
        except Exception:
            detail = None
        raise RuntimeError(f"{e.code} {detail or e.reason}") from None
    except (urllib.error.URLError, OSError, TimeoutError) as e:
        raise RuntimeError(f"can't reach it ({getattr(e, 'reason', e)})") from None


def clean_url(url: str) -> str:
    url = str(url or "").strip().rstrip("/")
    if not url:
        raise ValueError("no address")
    if "://" not in url:
        url = "http://" + url
    if not url.startswith(("http://", "https://")):
        raise ValueError("address must be http(s)")
    host = url.split("://", 1)[1]
    if ":" not in host.split("/")[0]:
        url += ":47900"
    return url


class Peers:
    def __init__(self, home: Path, reminders: Reminders, auth, port: int, addresses):
        self.file = home / "peers.json"
        self.rem, self.auth, self.port, self.addresses = reminders, auth, port, addresses
        self.items: dict[str, dict] = self._load()
        self._kick = asyncio.Event()

    def _load(self) -> dict:
        try:
            raw = json.loads(self.file.read_text())
            return {k: v for k, v in raw.items() if isinstance(v, dict) and v.get("token")}
        except (OSError, ValueError, AttributeError):
            return {}

    def _save(self) -> None:
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.items, ensure_ascii=False, indent=1))
        os.chmod(tmp, 0o600)
        tmp.replace(self.file)

    def public(self) -> list[dict]:
        now = time.time()
        return [{"id": p["id"], "name": p.get("name", ""), "url": (p.get("urls") or [""])[0],
                 "ok": p.get("ok"), "error": p.get("error", ""),
                 "online": bool(p.get("ok") and now - p["ok"] < SYNC_SECONDS * 3 and not p.get("error"))}
                for p in self.items.values()]

    # ---- linking ----
    async def link(self, url: str, code: str) -> dict:
        """This computer reaches out to another one that showed `code`."""
        url = clean_url(url)
        code = str(code or "").strip()
        if not code.isdigit() or len(code) != 6:
            raise ValueError("the code is six digits")
        mine = self.auth.issue("computer", f"Computer (linking from {self.rem.me['name']})")
        body = {"code": code, "from": self.rem.me, "port": self.port, "addresses": self.addresses(), "token": mine}
        try:
            ans = await asyncio.to_thread(_post, url, "/api/peers/accept", body)
            them = ans.get("from") or {}
            if not them.get("id") or not ans.get("token"):
                raise RuntimeError("it answered, but not like an Alfred")
            if them["id"] == self.rem.me["id"]:
                raise RuntimeError("that address is this same computer")
        except Exception:
            self.auth.revoke_token(mine)
            raise
        self.auth.rename_token(mine, them.get("name", "computer"), them["id"])
        old = self.items.get(them["id"])
        if old:  # linked before: drop the key we gave it then
            self.auth.revoke_peer(them["id"], keep=mine)
        self.items[them["id"]] = {"id": them["id"], "name": str(them.get("name", ""))[:60], "urls": [url],
                                  "token": ans["token"], "ok": None, "error": ""}
        self._save()
        self._kick.set()
        return self.public_one(them["id"])

    def accept(self, body: dict, caller_ip: str | None) -> dict:
        """Another computer used our code. Keep it and hand back our key for it."""
        them = body.get("from") or {}
        if not isinstance(them, dict) or not str(them.get("id", "")).startswith("pc_") or not body.get("token"):
            raise ValueError("not a linking request")
        if them["id"] == self.rem.me["id"]:
            raise ValueError("that's this same computer")
        if not self.auth.redeem_code(str(body.get("code", "")).strip(), "computer"):
            raise PermissionError("code not valid")
        port = int(body.get("port") or 47900)
        urls = []
        if caller_ip:
            urls.append(f"http://{caller_ip}:{port}")
        for u in body.get("addresses") or []:
            try:
                u = clean_url(u)
            except ValueError:
                continue
            if u not in urls and "127.0.0.1" not in u:
                urls.append(u)
        if self.items.get(them["id"]):
            self.auth.revoke_peer(them["id"])
        mine = self.auth.issue("computer", str(them.get("name", "computer"))[:60], peer=them["id"])
        self.items[them["id"]] = {"id": them["id"], "name": str(them.get("name", ""))[:60], "urls": urls[:6],
                                  "token": str(body["token"])[:200], "ok": None, "error": ""}
        self._save()
        self._kick.set()
        return {"from": self.rem.me, "token": mine}

    def public_one(self, pid: str) -> dict:
        return next(p for p in self.public() if p["id"] == pid)

    async def forget(self, pid: str, tell: bool = True) -> bool:
        p = self.items.pop(pid, None)
        if not p:
            return False
        self._save()
        self.auth.revoke_peer(pid)
        if tell:
            for url in p.get("urls", []):
                try:
                    await asyncio.to_thread(_post, url, "/api/peers/forget", {"from": self.rem.me}, p["token"])
                    break
                except Exception:
                    continue
        return True

    # ---- syncing ----
    async def sync_one(self, p: dict) -> bool:
        err = ""
        for i, url in enumerate(p.get("urls") or []):
            try:
                ans = await asyncio.to_thread(_post, url, "/api/reminders/sync", self.rem.wire(), p["token"])
            except Exception as e:
                err = str(e)
                if err.startswith("401"):
                    break  # they forgot us: no point trying other addresses
                continue
            if (ans.get("from") or {}).get("id") != p["id"]:
                err = "a different computer answers at that address now"
                continue
            await self.rem.take(ans)
            if i:  # this address works now: try it first next time
                p["urls"].insert(0, p["urls"].pop(i))
            if ans["from"].get("name"):
                p["name"] = str(ans["from"]["name"])[:60]
            p["ok"], p["error"] = time.time(), ""
            self._save()
            return True
        p["error"] = err or "no address"
        self._save()
        return False

    async def sync_all(self) -> None:
        await asyncio.gather(*(self.sync_one(p) for p in list(self.items.values())), return_exceptions=True)
        self.rem.synced.set()

    def kick(self) -> None:
        self._kick.set()

    async def loop(self) -> None:
        await asyncio.sleep(2)
        while True:
            try:
                self._kick.clear()
                self.rem.dirty.clear()
                await self.sync_all()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                print(f"[alfred sync] {e!r}", flush=True)
                self.rem.synced.set()
            # next round: on the clock, or at once after a local change
            waits = [asyncio.create_task(self._kick.wait()), asyncio.create_task(self.rem.dirty.wait())]
            try:
                await asyncio.wait(waits, timeout=SYNC_SECONDS, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for w in waits:
                    w.cancel()
            await asyncio.sleep(1)  # let a burst of edits settle
