"""Alfredo's front door: the screens (phone app, PC window) connect here."""
from __future__ import annotations

import asyncio
import json
import os
import socket
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .auth import Auth
from .brain import Butler

HOME = Path(os.environ.get("ALFREDO_HOME", Path.home() / ".config" / "alfredo"))
WORKDIR = Path(os.environ.get("ALFREDO_WORKDIR", Path.home() / "projects"))
PORT = int(os.environ.get("ALFREDO_PORT", "47900"))
UI = Path(os.environ.get("ALFREDO_UI", Path(__file__).resolve().parents[2] / "ui"))
USER = os.environ.get("ALFREDO_USER") or os.environ.get("USER", "friend")

HOME.mkdir(parents=True, exist_ok=True, mode=0o700)
auth = Auth(HOME)
sockets: set[WebSocket] = set()


async def broadcast(ev: dict) -> None:
    data = json.dumps(ev, ensure_ascii=False)
    for ws in list(sockets):
        try:
            await ws.send_text(data)
        except Exception:
            sockets.discard(ws)


butler = Butler(HOME, WORKDIR, USER, broadcast)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await butler.start()
    yield
    await butler.stop()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
# Token-in-header auth, no cookies: any origin may call (the Android app's pages load from file://).
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET", "POST"], allow_headers=["Authorization", "Content-Type"])


def _device(request: Request) -> dict:
    header = request.headers.get("authorization", "")
    dev = auth.check(header.removeprefix("Bearer ").strip() or None)
    if not dev:
        raise HTTPException(401, "Not paired")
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
    return {"ok": True, "name": "Alfredo", "busy": butler.busy}


@app.post("/api/pair/code")
async def pair_code(request: Request):
    if _device(request).get("kind") != "desktop":
        raise HTTPException(403, "Make pairing codes on the computer")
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
    _device(request)
    return [{"name": d["name"], "kind": d["kind"], "paired": d["paired"], "seen": d.get("seen")} for d in auth.devices.values()]


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    if not auth.check(ws.query_params.get("token")):
        await ws.accept()
        await ws.close(code=4401)
        return
    await ws.accept()
    sockets.add(ws)
    await ws.send_text(json.dumps(butler.snapshot(), ensure_ascii=False))
    try:
        while True:
            msg = json.loads(await ws.receive_text())
            kind = msg.get("type")
            if kind == "say" and str(msg.get("text", "")).strip():
                await butler.say(str(msg["text"])[:8000], msg.get("cid"))
            elif kind == "approve":
                butler.answer(str(msg.get("id")), bool(msg.get("allow")))
            elif kind == "interrupt":
                await butler.interrupt()
            elif kind == "reset":
                await butler.reset()
    except (WebSocketDisconnect, json.JSONDecodeError):
        pass
    finally:
        sockets.discard(ws)


app.mount("/", StaticFiles(directory=UI, html=True), name="ui")
