"""The relay: a phone reaches its computer from anywhere, through the hub. No VPN, no open ports.

A computer's Alfred keeps one WebSocket open to the hub (/relay/link, with the person's hub key).
Each computer gets its own address, https://<rid>.<RELAY_DOMAIN>/, so its pages run on their own
origin: nothing served there can read the hub's cookies or another computer's storage.

Requests to that address travel down the link; the computer runs them against its own Alfred
and streams the answer back. The phone still needs its paired-device key, so the hub only carries
traffic: it can't open a computer by itself.

Frames on the link are JSON text:
  hub -> computer   req {id,m,p,q,h,b}   ws_open {id,p,q,h}   ws {id,x|bin}   ws_close {id,code}   cancel {id}
  computer -> hub   res {id,s,h}   body {id,d,end}   ws_ok {id}   ws {id,x|bin}   ws_close {id,code}
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import secrets
import time

RELAY_DOMAIN = os.environ.get("HUB_RELAY_DOMAIN", "relay.vayudev.ir").lower().strip(".")
MAX_BODY = 25 * 2**20          # one request from the phone (uploads)
MAX_OPEN = 64                  # requests and sockets in flight on one link
FIRST_BYTE = 120               # seconds to wait for the computer to answer (long-polls wait 50)
IDLE = 300                     # seconds a streaming answer may stay quiet
RID_RE = re.compile(r"^[a-z0-9]{16}$")

# Never passed on: hop-by-hop headers, the hub's own cookies, and what nginx adds.
REQ_DROP = {"host", "connection", "keep-alive", "proxy-connection", "transfer-encoding", "upgrade", "te", "trailer",
            "cookie", "x-real-ip", "x-forwarded-for", "x-forwarded-proto", "x-forwarded-host", "content-length",
            "sec-websocket-key", "sec-websocket-version", "sec-websocket-extensions", "sec-websocket-accept"}
RESP_DROP = {"connection", "keep-alive", "transfer-encoding", "set-cookie", "upgrade"}
SAFE = [(b"x-content-type-options", b"nosniff"), (b"referrer-policy", b"no-referrer")]


def new_rid() -> str:
    alphabet = "abcdefghijklmnopqrstuvwxyz0123456789"
    return "".join(secrets.choice(alphabet) for _ in range(16))  # ~82 bits: the address is also unguessable


def url_of(rid: str) -> str:
    return f"https://{rid}.{RELAY_DOMAIN}/"


class Link:
    """One computer's open connection to the hub."""

    def __init__(self, ws, rid: str, user_id: int):
        self.ws, self.rid, self.user_id = ws, rid, user_id
        self.since = time.time()
        self._lock = asyncio.Lock()
        self._next = 0
        self.waiting: dict[int, asyncio.Queue] = {}

    def open(self) -> tuple[int, asyncio.Queue] | None:
        if len(self.waiting) >= MAX_OPEN:
            return None
        self._next += 1
        q: asyncio.Queue = asyncio.Queue()
        self.waiting[self._next] = q
        return self._next, q

    async def send(self, msg: dict) -> None:
        async with self._lock:
            await self.ws.send_text(json.dumps(msg, separators=(",", ":")))

    def drop_all(self) -> None:
        for q in self.waiting.values():
            q.put_nowait(None)


LINKS: dict[str, Link] = {}


def online(rid: str) -> bool:
    return rid in LINKS


async def kick(rid: str, code: int = 4000) -> None:
    """Close a computer's link (it was removed, or a newer link from it replaced this one)."""
    link = LINKS.pop(rid, None)
    if link:
        link.drop_all()
        try:
            await link.ws.close(code=code)
        except Exception:
            pass


async def kick_user(user_id: int) -> None:
    for rid, link in list(LINKS.items()):
        if link.user_id == user_id:
            await kick(rid, 4401)


async def serve(link: Link) -> None:
    """Read the computer's answers and hand each to whoever is waiting for it. Returns when the link drops."""
    await kick(link.rid)
    LINKS[link.rid] = link
    try:
        while True:
            m = json.loads(await link.ws.receive_text())
            q = link.waiting.get(m.get("id")) if isinstance(m, dict) else None
            if q:
                q.put_nowait(m)
    except Exception:  # disconnect, bad frame: either way this link is done
        pass
    finally:
        if LINKS.get(link.rid) is link:
            del LINKS[link.rid]
        link.drop_all()


# ---- requests arriving at https://<rid>.<RELAY_DOMAIN>/ ----
def _rid_of(scope) -> str | None:
    host = ""
    for k, v in scope.get("headers", []):
        if k == b"host":
            host = v.decode("latin-1").split(":")[0].lower()
            break
    if host.endswith("." + RELAY_DOMAIN):
        return host[: -len(RELAY_DOMAIN) - 1]
    return None


def _headers(scope) -> list[list[str]]:
    out = []
    for k, v in scope.get("headers", []):
        name = k.decode("latin-1").lower()
        if name not in REQ_DROP:
            out.append([name, v.decode("latin-1")])
    return out


OFFLINE = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Alfred is offline</title><body style="font:16px system-ui,sans-serif;background:#03070C;color:#dbe4ee;display:grid;
place-items:center;min-height:90vh;margin:0;text-align:center"><div style="max-width:30em;padding:24px"><h1 style="font-weight:600">
Your computer isn't connected</h1><p>Alfred on this computer isn't reachable right now. Check that the computer is on and Alfred is
running, then try again.</p><p dir="rtl" style="color:#8a9bb0">رایانهٔ شما الان در دسترس نیست. روشن بودن رایانه و اجرای آلفرد را بررسی کنید.</p></div>"""


async def _plain(send, status: int, text: str, html: bool = False) -> None:
    body = text.encode()
    ctype = b"text/html; charset=utf-8" if html else b"application/json"
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", ctype), (b"content-length", str(len(body)).encode()), (b"cache-control", b"no-store")] + SAFE})
    await send({"type": "http.response.body", "body": body})


async def relay_http(scope, receive, send, rid: str) -> None:
    link = LINKS.get(rid) if RID_RE.match(rid) else None
    if not link:
        if scope["path"].startswith("/api/"):
            return await _plain(send, 503, json.dumps({"detail": "The computer isn't connected"}))
        return await _plain(send, 503, OFFLINE, html=True)
    body, more = b"", True
    while more:
        ev = await receive()
        if ev["type"] == "http.disconnect":
            return
        body += ev.get("body", b"")
        more = ev.get("more_body", False)
        if len(body) > MAX_BODY:
            return await _plain(send, 413, json.dumps({"detail": "Too large to send through the relay"}))
    slot = link.open()
    if not slot:
        return await _plain(send, 503, json.dumps({"detail": "The computer is busy. Try again."}))
    i, q = slot
    started = done = False
    try:
        await link.send({"t": "req", "id": i, "m": scope["method"], "p": scope["path"],
                         "q": scope.get("query_string", b"").decode("latin-1"), "h": _headers(scope),
                         "b": base64.b64encode(body).decode()})
        head = await asyncio.wait_for(q.get(), FIRST_BYTE)
        if not head or head.get("t") != "res":
            return await _plain(send, 502, json.dumps({"detail": "The computer dropped the request"}))
        out = [(k.lower().encode("latin-1"), str(v).encode("latin-1")) for k, v in head.get("h", [])
               if k.lower() not in RESP_DROP] + SAFE
        await send({"type": "http.response.start", "status": int(head.get("s", 502)), "headers": out})
        started = True
        while True:
            m = await asyncio.wait_for(q.get(), IDLE)
            if m is None:
                break
            end = bool(m.get("end"))
            await send({"type": "http.response.body", "body": base64.b64decode(m.get("d", "")), "more_body": not end})
            if end:
                done = True
                return
    except asyncio.TimeoutError:
        if not started:
            return await _plain(send, 504, json.dumps({"detail": "The computer didn't answer in time"}))
    finally:
        link.waiting.pop(i, None)
        if started and not done:
            try:
                await send({"type": "http.response.body", "body": b"", "more_body": False})
            except Exception:
                pass
        if not done:
            try:
                await link.send({"t": "cancel", "id": i})
            except Exception:
                pass


async def relay_ws(scope, receive, send, rid: str) -> None:
    if (await receive())["type"] != "websocket.connect":
        return
    # Accept first, so the computer's own close codes (4401 not paired, 4503 VPN down) reach the phone.
    await send({"type": "websocket.accept"})
    link = LINKS.get(rid) if RID_RE.match(rid) else None
    slot = link.open() if link else None
    if not slot:
        await send({"type": "websocket.close", "code": 4504})  # the app shows "Offline" and retries
        return
    i, q = slot
    try:
        await link.send({"t": "ws_open", "id": i, "p": scope["path"], "q": scope.get("query_string", b"").decode("latin-1"),
                         "h": _headers(scope)})
        first = await asyncio.wait_for(q.get(), 30)
        if not first or first.get("t") != "ws_ok":
            await send({"type": "websocket.close", "code": int((first or {}).get("code") or 4504)})
            return

        async def up():  # phone -> computer
            while True:
                ev = await receive()
                if ev["type"] == "websocket.receive":
                    msg = {"t": "ws", "id": i}
                    if ev.get("text") is not None:
                        msg["x"] = ev["text"]
                    else:
                        msg["bin"] = base64.b64encode(ev.get("bytes") or b"").decode()
                    await link.send(msg)
                elif ev["type"] == "websocket.disconnect":
                    await link.send({"t": "ws_close", "id": i, "code": ev.get("code", 1000)})
                    return

        async def down():  # computer -> phone
            while True:
                m = await q.get()
                if m is None:
                    await send({"type": "websocket.close", "code": 4504})
                    return
                if m.get("t") == "ws":
                    if "x" in m:
                        await send({"type": "websocket.send", "text": m["x"]})
                    else:
                        await send({"type": "websocket.send", "bytes": base64.b64decode(m.get("bin", ""))})
                elif m.get("t") == "ws_close":
                    await send({"type": "websocket.close", "code": int(m.get("code") or 1000)})
                    return

        tasks = [asyncio.ensure_future(up()), asyncio.ensure_future(down())]
        _, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for t in pending:
            t.cancel()
    except Exception:
        try:
            await send({"type": "websocket.close", "code": 1011})
        except Exception:
            pass
    finally:
        link.waiting.pop(i, None)


class RelayMiddleware:
    """Sends requests for <rid>.<RELAY_DOMAIN> down that computer's link; everything else is the hub."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            rid = _rid_of(scope)
            if rid is not None:
                handler = relay_http if scope["type"] == "http" else relay_ws
                return await handler(scope, receive, send, rid)
        await self.app(scope, receive, send)
