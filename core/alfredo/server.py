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
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .auth import Auth
from .brain import Butler
from .gate import vpn_state
from .login import Login
from .usage import Usage
from .accounts import label as account_label
from .records import Records
from .schedule import Scheduler
from .voice import MAX_AUDIO, Voice, lang_of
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
login = Login(butler.accounts)
usage = Usage(butler.accounts)
USAGE_EVERY = int(os.environ.get("ALFREDO_USAGE_SECONDS", "300"))
watchdog = Watchdog(WORKDIR, butler.alert)
scheduler = Scheduler(HOME, records, butler.run_rule, lambda items: broadcast({"type": "rituals", "items": items}))
voice = Voice()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await butler.start()
    tasks = [
        asyncio.create_task(watchdog.run()),
        asyncio.create_task(scheduler.loop()),
        asyncio.create_task(_gate_loop()),
        asyncio.create_task(_usage_loop()),
        asyncio.create_task(voice.tidy()),
    ]
    yield
    for task in tasks:
        task.cancel()
    login.cancel()
    await butler.stop()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
# Token-in-header auth, no cookies: any origin may call (the Android app's pages load from its own host).
@app.middleware("http")
async def vpn_gate(request: Request, call_next):
    if request.url.path.startswith("/api/") and request.url.path != "/api/health":
        st = vpn_state()
        if not st["ok"]:
            return JSONResponse({"detail": st["why"], "vpn": st}, status_code=503)
    return await call_next(request)


_me: dict = {}  # this computer's own login: email and plan, asked once


def _whoami() -> dict:
    from .login import newest_claude
    import subprocess
    try:
        env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN")}
        st = json.loads(subprocess.run([newest_claude(), "auth", "status", "--json"], capture_output=True, text=True, timeout=30, env=env).stdout or "{}")
        return {"email": st.get("email", ""), "plan": st.get("subscriptionType") or st.get("planTier") or ""}
    except Exception:
        return {}


async def usage_view(force: bool = False) -> dict:
    """Every account with its usage, for the screens."""
    if not _me:
        _me.update(await asyncio.to_thread(_whoami) or {"email": ""})
    reports = await usage.all(force)
    pub = butler.accounts.public()
    for a in pub["accounts"]:
        a["usage"] = reports.get(a["name"])
        if a["name"] == "default":
            a["email"], a["plan"] = _me.get("email", ""), _me.get("plan", "")
    return pub


_alerted: dict[str, int] = {}  # account -> highest warning level already raised (0, 75, 90, 100)


async def _usage_loop() -> None:
    """Every few minutes: refresh every account's usage, update the screens, warn when one runs low."""
    await asyncio.sleep(20)
    while True:
        try:
            if vpn_state()["ok"]:
                view = await usage_view(force=True)
                await broadcast({"type": "usage", **view})
                reports = {a["name"]: a["usage"] for a in view["accounts"]}
                for a in view["accounts"]:
                    u = a["usage"]
                    if not u or not u.get("ok") or u.get("stale"):
                        continue
                    worst = max((m for m in u["meters"] if m["key"] in ("five_hour", "seven_day")), key=lambda m: m["pct"], default=None)
                    if not worst:
                        continue
                    level = 100 if worst["pct"] >= 100 else 90 if worst["pct"] >= 90 else 75 if worst["pct"] >= 75 else 0
                    if level > _alerted.get(a["name"], 0):
                        other = butler.accounts.best_other(reports) if a["active"] else None
                        hint = f" Switch to {account_label(other)} from the menu: Account." if other else ""
                        what = "is out of" if level == 100 else f"has used {round(worst['pct'])}% of"
                        await butler.alert("bad" if level >= 90 else "warn",
                                           f"The {account_label(a['name'])} account {what} its {worst['label'].lower()} limit.{hint}",
                                           kind="account")
                    _alerted[a["name"]] = level
        except asyncio.CancelledError:
            raise
        except Exception as e:  # never let the watch die
            print(f"[alfred usage] {e!r}", flush=True)
        await asyncio.sleep(USAGE_EVERY)


async def _gate_loop() -> None:
    """When the VPN drops: stop whatever Alfred is doing and close every screen."""
    was_ok = True
    while True:
        ok = vpn_state()["ok"]
        if was_ok and not ok:
            try:
                await butler.interrupt()
            except Exception:
                pass
            for ws in list(sockets):
                try:
                    await ws.close(code=4503)
                except Exception:
                    pass
                sockets.pop(ws, None)
        was_ok = ok
        await asyncio.sleep(3)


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
    return {"ok": True, "name": "Alfred", "host": socket.gethostname().split(".")[0], "busy": butler.busy, "vpn": vpn_state()}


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


@app.get("/api/accounts")
async def get_accounts(request: Request):
    _device(request)
    return butler.accounts.public()


@app.post("/api/accounts/active")
async def set_account(body: dict, request: Request):
    _device(request)
    try:
        await butler.switch_account(str(body.get("name", "")))
    except KeyError:
        raise HTTPException(404, "No such account")
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    return butler.accounts.public()


# Adding an account from the app: Alfred runs `claude setup-token`, the screen gets only the link,
# the person pastes back the code from the sign-in page, the token goes straight to accounts.json.
@app.get("/api/usage")
async def get_usage(request: Request, force: int = 0):
    _device(request)
    return await usage_view(force=bool(force))


@app.get("/api/accounts/login")
async def login_status(request: Request):
    _device(request)
    st = login.status()
    if st["state"] == "done":
        await broadcast({"type": "account", **butler.accounts.public()})
    return st


@app.post("/api/accounts/login")
async def login_start(body: dict, request: Request):
    _device(request)
    name = str(body.get("name", "")).strip()
    if name in butler.accounts.names() and butler.accounts.get(name)["kind"] != "token":
        raise HTTPException(409, f"There's already an account called {name}. Pick another name or remove it first.")
    if name and name == butler.accounts.active():
        raise HTTPException(409, "Switch to another account first, then sign in to this one again.")
    try:
        return await login.start(name)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/accounts/login/code")
async def login_code(body: dict, request: Request):
    _device(request)
    try:
        st = await login.submit(str(body.get("code", "")))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    if st["state"] == "done":
        usage.forget(st["name"])
        await broadcast({"type": "account", **butler.accounts.public()})
        await butler.alert("good", f"Added the {st['name']} account. Switch to it from the menu: Account.", kind="account")
    return st


@app.post("/api/accounts/login/cancel")
async def login_cancel(request: Request):
    _device(request)
    login.cancel()
    return login.status()


@app.post("/api/accounts/remove")
async def remove_account(body: dict, request: Request):
    _device(request, desktop=True)
    name = str(body.get("name", ""))
    if name == butler.accounts.active():
        raise HTTPException(409, "Switch to another account before removing this one.")
    try:
        butler.accounts.remove(name)
    except KeyError:
        raise HTTPException(404, "No such account")
    usage.forget(name)
    _alerted.pop(name, None)
    await broadcast({"type": "account", **butler.accounts.public()})
    return butler.accounts.public()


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


# ---- Alfred's own ears and voice (Whisper, Piper), on this PC ----
@app.get("/api/voice")
async def voice_info(request: Request):
    _device(request)
    return voice.available()


@app.post("/api/hear")
async def hear(request: Request):
    """Recorded speech (raw body, any common audio format) -> {text, lang}."""
    _device(request)
    data = await request.body()
    if not data or len(data) > MAX_AUDIO:
        raise HTTPException(413, "Recordings up to 10 MB")
    if not voice.available()["hear"]:
        raise HTTPException(503, "Whisper isn't installed")
    try:
        return await voice.hear(data)
    except Exception as e:  # undecodable audio, mostly
        raise HTTPException(422, f"Couldn't hear that recording: {type(e).__name__}")


@app.post("/api/speak")
async def speak(body: dict, request: Request):
    """{text, lang?} -> WAV in Piper's voice for that language (fa or en, guessed from the text if absent)."""
    _device(request)
    text = str(body.get("text", "")).strip()
    if not text:
        raise HTTPException(400, "Nothing to say")
    lang = body.get("lang")
    lang = lang[:2] if isinstance(lang, str) and lang[:2] in ("en", "fa") else lang_of(text)
    if not voice.available()["speak"].get(lang):
        raise HTTPException(503, f"No Piper voice for {lang}")
    audio = await voice.speak(text, lang)
    return Response(audio, media_type="audio/wav", headers={"Cache-Control": "no-store"})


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
    if not vpn_state()["ok"]:
        await ws.close(code=4503)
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
