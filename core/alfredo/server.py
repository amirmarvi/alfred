"""Alfred's front door: the screens (phone app, PC window) connect here."""
from __future__ import annotations

import asyncio
import json
import mimetypes
import os
import re
import socket
import time
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .auth import Auth
from .brain import Butler
from .records import Records
from .watch import Watchdog, projects

HOME = Path(os.environ.get("ALFREDO_HOME", Path.home() / ".config" / "alfredo"))
WORKDIR = Path(os.environ.get("ALFREDO_WORKDIR", Path.home() / "projects"))
PORT = int(os.environ.get("ALFREDO_PORT", "47900"))
UI = Path(os.environ.get("ALFREDO_UI", Path(__file__).resolve().parents[2] / "ui"))
USER = os.environ.get("ALFREDO_USER") or os.environ.get("USER", "friend")
MAX_UPLOAD = 15 * 1024 * 1024

HOME.mkdir(parents=True, exist_ok=True, mode=0o700)
auth = Auth(HOME)
records = Records(HOME)
sockets: dict[WebSocket, str] = {}  # socket -> device id

# Events worth a push notification, numbered, for phones that aren't looking (long-poll /api/events).
NOTABLE = {"approval", "approval_closed", "turn_end", "alert", "file"}
feed: deque[dict] = deque(maxlen=200)
seq = 0
feed_changed = asyncio.Event()


async def broadcast(ev: dict) -> None:
    global seq
    if ev.get("type") in NOTABLE:
        seq += 1
        feed.append({"seq": seq, "at": int(time.time()), **ev})
        feed_changed.set()
    data = json.dumps(ev, ensure_ascii=False)
    for ws in list(sockets):
        try:
            await ws.send_text(data)
        except Exception:
            sockets.pop(ws, None)


butler = Butler(HOME, WORKDIR, USER, broadcast, records)
watchdog = Watchdog(WORKDIR, butler.alert)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await butler.start()
    task = asyncio.create_task(watchdog.run())
    yield
    task.cancel()
    await butler.stop()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
# Token-in-header auth, no cookies: any origin may call (the Android app's pages load from its own host).
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET", "POST", "PUT"], allow_headers=["Authorization", "Content-Type", "X-Filename"])


def _device(request: Request, desktop: bool = False) -> dict:
    dev = auth.check(request.headers.get("authorization", "").removeprefix("Bearer ").strip() or None)
    if not dev:
        raise HTTPException(401, "Not paired")
    if desktop and dev.get("kind") != "desktop":
        raise HTTPException(403, "Only the computer can do that")
    return dev


def _addresses() -> list[str]:
    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    try:  # the address used to reach the outside is the one a phone on the VPN sees
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    good = sorted(ip for ip in ips if not ip.startswith(("127.", "172.17.", "172.18.", "172.19.", "172.21.", "172.22.")))
    return [f"http://{ip}:{PORT}" for ip in good] or [f"http://127.0.0.1:{PORT}"]


@app.get("/api/health")
async def health():
    return {"ok": True, "name": "Alfred", "busy": butler.busy}


# ---- pairing and devices ----
@app.post("/api/pair/code")
async def pair_code(request: Request):
    _device(request, desktop=True)
    return {"code": auth.new_code(), "addresses": _addresses(), "ttl": 300}


@app.post("/api/pair/redeem")
async def pair_redeem(body: dict):
    if auth.locked_out:
        raise HTTPException(429, "Too many tries")
    await asyncio.sleep(0.4)  # slows guessing
    token = auth.redeem(str(body.get("code", "")).strip(), str(body.get("name", "Phone")))
    if not token:
        raise HTTPException(429 if auth.locked_out else 403, "Code not valid")
    return {"token": token}


@app.get("/api/devices")
async def devices(request: Request):
    me = _device(request)
    return {"me": me["id"], "devices": auth.listing()}


@app.post("/api/devices/{device_id}/revoke")
async def revoke(device_id: str, request: Request):
    _device(request, desktop=True)
    if not auth.revoke(device_id):
        raise HTTPException(404, "No such phone")
    for ws, dev_id in list(sockets.items()):
        if dev_id == device_id:
            await ws.close(code=4401)
    return {"ok": True}


# ---- what happened, what it cost ----
@app.get("/api/activity")
async def activity(request: Request):
    _device(request)
    return {"today": records.today(), "audit": records.recent_audit(150)}


# ---- the world outside the conversation ----
@app.get("/api/status")
async def status(request: Request):
    _device(request)
    return watchdog.state()


@app.post("/api/brief")
async def brief(request: Request):
    _device(request)
    text = await watchdog.briefing()
    await butler.alert(watchdog.health, text, "briefing")
    return {"text": text}


@app.get("/api/projects")
async def list_projects(request: Request):
    _device(request)
    return await projects(WORKDIR)


@app.get("/api/access")
async def get_access(request: Request):
    _device(request)
    return {"access": records.access()}


@app.put("/api/access")
async def put_access(body: dict, request: Request):
    _device(request)
    try:
        records.set_access(str(body.get("access")))
    except ValueError:
        raise HTTPException(400, "access is full, risky or ask")
    await broadcast({"type": "access", "access": records.access()})
    return {"access": records.access()}


@app.get("/api/memory")
async def get_memory(request: Request):
    _device(request)
    return {"text": records.memory()}


@app.put("/api/memory")
async def put_memory(body: dict, request: Request):
    _device(request)
    records.set_memory(str(body.get("text", ""))[:20000])
    return {"ok": True}


@app.get("/api/rituals")
async def get_rituals(request: Request):
    _device(request)
    return records.rituals()


@app.put("/api/rituals")
async def put_rituals(body: list[dict], request: Request):
    _device(request)
    records.set_rituals(body)
    return records.rituals()


@app.post("/api/upload")
async def upload(request: Request):
    _device(request)
    name = re.sub(r"[^\w.\-]+", "_", request.headers.get("x-filename", "file"))[-80:] or "file"
    data = await request.body()
    if not data or len(data) > MAX_UPLOAD:
        raise HTTPException(413, "Files up to 15 MB")
    path = butler.uploads / f"{time.strftime('%Y%m%d-%H%M%S')}-{name}"
    path.write_bytes(data)
    os.chmod(path, 0o600)
    return {"path": str(path), "name": name, "size": len(data)}


@app.get("/api/files/{fid}")
async def sent_file(fid: str, request: Request):
    """A file Alfred sent with send_to_phone. Any paired device may fetch it."""
    _device(request)
    path = butler.outbox_file(fid)
    if not path:
        raise HTTPException(404, "That file is no longer available")
    return FileResponse(path, media_type=mimetypes.guess_type(path.name)[0] or "application/octet-stream",
                        filename=path.name, headers={"Cache-Control": "private, no-store"})


# ---- for phones in the background: long-poll the notable events, answer approvals ----
@app.get("/api/events")
async def events(request: Request, since: int = 0, wait: int = 25):
    _device(request)
    if since > seq:  # the core restarted: start over
        since = 0
    deadline = time.monotonic() + min(max(wait, 0), 50)
    while not any(e["seq"] > since for e in feed) and time.monotonic() < deadline:
        feed_changed.clear()
        try:
            await asyncio.wait_for(feed_changed.wait(), deadline - time.monotonic())
        except asyncio.TimeoutError:
            break
    return {"seq": seq, "events": [e for e in feed if e["seq"] > since], "pending": [ev for _, ev in butler.pending.values()]}


@app.post("/api/approve")
async def approve(body: dict, request: Request):
    dev = _device(request)
    butler.answer(str(body.get("id")), bool(body.get("allow")), dev["name"])
    return {"ok": True}


@app.post("/api/say")
async def say(body: dict, request: Request):
    _device(request)
    text = str(body.get("text", "")).strip()
    if text:
        await butler.say(text[:8000], body.get("cid"))
    return {"ok": True}


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    dev = auth.check(ws.query_params.get("token"))
    await ws.accept()
    if not dev:
        await ws.close(code=4401)
        return
    sockets[ws] = dev["id"]
    hello = butler.snapshot() | {"watch": watchdog.state(), "device": dev["kind"]}
    await ws.send_text(json.dumps(hello, ensure_ascii=False))
    try:
        while True:
            msg = json.loads(await ws.receive_text())
            kind = msg.get("type")
            if kind == "say" and str(msg.get("text", "")).strip():
                await butler.say(str(msg["text"])[:8000], msg.get("cid"))
            elif kind == "approve":
                butler.answer(str(msg.get("id")), bool(msg.get("allow")), dev["name"])
            elif kind == "interrupt":
                await butler.interrupt()
            elif kind == "reset":
                await butler.reset()
    except (WebSocketDisconnect, json.JSONDecodeError):
        pass
    finally:
        sockets.pop(ws, None)


class UIFiles(StaticFiles):
    """The UI has no build step and no hashed file names, so browsers must ask before reusing a
    cached copy; otherwise the PC window keeps running old app.js after an update. An unchanged
    file costs only a 304."""

    def file_response(self, *args, **kwargs):
        resp = super().file_response(*args, **kwargs)
        resp.headers["Cache-Control"] = "no-cache"
        return resp


app.mount("/", UIFiles(directory=UI, html=True), name="ui")
