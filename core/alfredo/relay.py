"""Reach this computer from anywhere: the computer's half of the relay (the hub's half is hub/relay.py).

When it's on, Alfred keeps one WebSocket open to the hub with the person's hub key. The hub gives
this computer an address of its own (https://<rid>.relay.vayudev.ir/); whatever a phone sends
there comes down the link and runs here, inside this Alfred, exactly as if the phone were on the
same network. Every request still needs a paired device's key: the hub carries traffic, it
doesn't let anyone in.

Requests from the relay reach the app with client host "relay", so endpoints that only make sense
on the local network (linking computers) can refuse them.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import time
from pathlib import Path

CHUNK = 192 * 1024      # body bytes per frame back to the hub
RELAY_HOST = "relay"    # request.client.host for anything that came through the relay
WHY = {4401: "key", 4402: "plan", 4429: "limit", 4410: "forgotten"}


class Relay:
    def __init__(self, home: Path, key, hub_url, me):
        """key(): the person's hub key ("" if none); hub_url(): https://…; me(): {"id", "name"}."""
        self.file = home / "relay.json"
        self.key, self.hub_url, self.me = key, hub_url, me
        self.app = None                     # the ASGI app requests run against (set by server.py)
        self.cfg = {"enabled": False, "rid": "", "url": ""}
        try:
            self.cfg |= json.loads(self.file.read_text())
        except (OSError, ValueError):
            pass
        self.state = "off"                  # off | needs_key | connecting | on | plan | key | limit | error
        self.error = ""
        self.since = 0.0
        self._wake = asyncio.Event()
        self._ws = None
        self._send_lock = asyncio.Lock()
        self._tasks: dict[int, asyncio.Task] = {}
        self._cancel: dict[int, asyncio.Event] = {}
        self._sockets: dict[int, asyncio.Queue] = {}

    # ---- what the screens see ----
    def info(self) -> dict:
        return {"enabled": self.cfg["enabled"], "state": self.state, "url": self.cfg["url"] if self.cfg["enabled"] else "",
                "error": self.error, "has_key": bool(self.key()), "since": int(self.since) or None}

    def set_enabled(self, on: bool) -> dict:
        self.cfg["enabled"] = bool(on)
        self._save()
        self._wake.set()
        if not on and self._ws is not None:
            asyncio.ensure_future(self._ws.close())
        return self.info()

    def online_url(self) -> str:
        return self.cfg["url"] if self.state == "on" else ""

    def _save(self) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.cfg))
        os.chmod(tmp, 0o600)
        tmp.replace(self.file)

    # ---- the link ----
    async def loop(self) -> None:
        delay = 2.0
        while True:
            if not self.cfg["enabled"]:
                self.state, self.error = "off", ""
                await self._sleep(3600)
                continue
            if not self.key():
                self.state, self.error = "needs_key", ""
                await self._sleep(30)
                continue
            try:
                await self._session()
                delay = 2.0
            except asyncio.CancelledError:
                raise
            except _Refused as r:
                self.state, self.error = WHY.get(r.code, "error"), ""
                if r.code == 4410:  # forgotten on the hub: connect again for a new address
                    self.cfg["rid"] = self.cfg["url"] = ""
                    self._save()
                    continue
                await self._sleep(600 if r.code in (4402, 4429) else 120)
                continue
            except Exception as e:  # noqa: BLE001  network trouble: try again, slower each time
                self.state, self.error = "error", str(e)[:200] or e.__class__.__name__
            if self.cfg["enabled"]:
                await self._sleep(delay)
                delay = min(delay * 2, 60.0)

    async def _sleep(self, seconds: float) -> None:
        self._wake.clear()
        try:
            await asyncio.wait_for(self._wake.wait(), seconds)
        except asyncio.TimeoutError:
            pass

    async def _session(self) -> None:
        from websockets.asyncio.client import connect
        from websockets.exceptions import ConnectionClosed

        url = self.hub_url().replace("https://", "wss://", 1).replace("http://", "ws://", 1) + "/relay/link"
        me = self.me()
        headers = {"Authorization": f"Bearer {self.key()}", "X-Alfred-Computer": str(me.get("id", "")),
                   "X-Alfred-Name": str(me.get("name", ""))[:60]}
        self.state, self.error = "connecting", ""
        try:
            async with connect(url, additional_headers=headers, max_size=64 * 2**20, open_timeout=20,
                               ping_interval=25, ping_timeout=25) as ws:
                hello = json.loads(await asyncio.wait_for(ws.recv(), 20))
                if hello.get("t") != "hello":
                    raise RuntimeError("The hub didn't say hello")
                if hello["url"] != self.cfg["url"] or hello["rid"] != self.cfg["rid"]:
                    self.cfg["rid"], self.cfg["url"] = hello["rid"], hello["url"]
                    self._save()
                self._ws, self.state, self.since = ws, "on", time.time()
                try:
                    async for raw in ws:
                        self._dispatch(json.loads(raw))
                finally:
                    self._ws = None
                    self.since = 0
                    for t in list(self._tasks.values()):
                        t.cancel()
                    for q in list(self._sockets.values()):
                        q.put_nowait({"type": "websocket.disconnect", "code": 1012})
        except ConnectionClosed as e:
            code = e.rcvd.code if e.rcvd else None
            if code in WHY:
                raise _Refused(code) from None
            raise

    async def _send(self, msg: dict) -> None:
        ws = self._ws
        if ws is None:
            return
        async with self._send_lock:
            await ws.send(json.dumps(msg, separators=(",", ":")))

    def _dispatch(self, m: dict) -> None:
        t, i = m.get("t"), m.get("id")
        if t == "req":
            self._cancel[i] = asyncio.Event()
            self._spawn(i, self._http(m))
        elif t == "ws_open":
            self._sockets[i] = asyncio.Queue()
            self._spawn(i, self._websocket(m))
        elif t == "ws" and i in self._sockets:
            ev = {"type": "websocket.receive"}
            ev |= {"text": m["x"]} if "x" in m else {"bytes": base64.b64decode(m.get("bin", ""))}
            self._sockets[i].put_nowait(ev)
        elif t == "ws_close" and i in self._sockets:
            self._sockets[i].put_nowait({"type": "websocket.disconnect", "code": int(m.get("code") or 1000)})
        elif t == "cancel" and i in self._cancel:
            self._cancel[i].set()

    def _spawn(self, i: int, coro) -> None:
        task = asyncio.ensure_future(coro)
        self._tasks[i] = task
        task.add_done_callback(lambda _t: (self._tasks.pop(i, None), self._cancel.pop(i, None), self._sockets.pop(i, None)))

    @staticmethod
    def _scope(kind: str, m: dict) -> dict:
        path = str(m.get("p") or "/")
        headers = [(str(k).lower().encode("latin-1"), str(v).encode("latin-1")) for k, v in m.get("h", [])
                   if str(k).lower() != "x-alfred-relay"]
        scope = {"type": kind, "asgi": {"version": "3.0", "spec_version": "2.3"}, "http_version": "1.1", "scheme": "https",
                 "path": path, "raw_path": path.encode(), "query_string": str(m.get("q", "")).encode("latin-1"),
                 "root_path": "", "headers": headers + [(b"x-alfred-relay", b"1")], "client": (RELAY_HOST, 0),
                 "server": (RELAY_HOST, 443), "state": {}}
        if kind == "http":
            scope["method"] = str(m.get("m", "GET")).upper()
        else:
            scope["scheme"] = "wss"
            scope["subprotocols"] = []
        return scope

    async def _http(self, m: dict) -> None:
        i = m["id"]
        body = base64.b64decode(m.get("b", ""))
        cancel = self._cancel.get(i) or asyncio.Event()
        given = False
        started = finished = False

        async def receive():
            nonlocal given
            if not given:
                given = True
                return {"type": "http.request", "body": body, "more_body": False}
            await cancel.wait()
            return {"type": "http.disconnect"}

        async def send(ev):
            nonlocal started, finished
            if ev["type"] == "http.response.start":
                started = True
                await self._send({"t": "res", "id": i, "s": ev["status"],
                                  "h": [[k.decode("latin-1"), v.decode("latin-1")] for k, v in ev.get("headers", [])]})
            elif ev["type"] == "http.response.body" and not finished:
                data, more = ev.get("body", b""), ev.get("more_body", False)
                parts = [data[n:n + CHUNK] for n in range(0, len(data), CHUNK)] or [b""]
                for n, part in enumerate(parts):
                    last = n == len(parts) - 1 and not more
                    if part or last:
                        await self._send({"t": "body", "id": i, "d": base64.b64encode(part).decode(), "end": last})
                finished = not more

        try:
            await self.app(self._scope("http", m), receive, send)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001  the app failed: the phone gets a 500, not a hang
            import traceback
            print(f"relay: {m.get('m', 'GET')} {m.get('p')} failed:\n{traceback.format_exc()}", flush=True)
            if not started:
                await self._send({"t": "res", "id": i, "s": 500, "h": [["content-type", "text/plain"]]})
        if not finished:
            await self._send({"t": "body", "id": i, "d": "", "end": True})

    async def _websocket(self, m: dict) -> None:
        i = m["id"]
        inbox = self._sockets[i]
        inbox.put_nowait({"type": "websocket.connect"})
        closed = False

        async def send(ev):
            nonlocal closed
            kind = ev["type"]
            if kind == "websocket.accept":
                await self._send({"t": "ws_ok", "id": i})
            elif kind == "websocket.send":
                msg = {"t": "ws", "id": i}
                msg |= {"x": ev["text"]} if ev.get("text") is not None else {"bin": base64.b64encode(ev.get("bytes") or b"").decode()}
                await self._send(msg)
            elif kind == "websocket.close" and not closed:
                closed = True
                await self._send({"t": "ws_close", "id": i, "code": ev.get("code", 1000)})

        try:
            await self.app(self._scope("websocket", m), inbox.get, send)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            pass
        if not closed:
            await self._send({"t": "ws_close", "id": i, "code": 1000})


class _Refused(Exception):
    def __init__(self, code: int):
        super().__init__(code)
        self.code = code
