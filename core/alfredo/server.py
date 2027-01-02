"""Alfred's front door: the screens (phone app, PC window) connect here."""
from __future__ import annotations

import asyncio
import json
import mimetypes
import os
import re
import secrets
import shutil
import socket
import time
import urllib.parse
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path

import sys
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .agents import Agents
from .auth import Auth
from .brain import Butler, is_read_only_command
from .board import Board, BoardError, Choose
from .atlas import Atlas
from .coach import Coach
from .radar import Radar, RadarError
from .recall import Recall, RecallError
from .workhub import WorkHub, WorkHubError
from .meetings import Meetings, MeetingError
from .nightshift import NightShift, NightShiftError
from .media import MediaStudio, MediaError
from .autopilot import Autopilot, AutopilotError
from .company import company
from .mattermost import ChatError, Mattermost
from .calendar_sync import CalendarHub
from .crew import MAX_ENVELOPE, MAX_FILE, Crew
from .crewjobs import Jobs
from .crewkit import Kit
from .crewbox import BadEnvelope
from .gate import Gate, GateError, status_file
from . import attach, desktop, skills
from .login import Login
from .hands import Hands, HandsError
from .continuity import Continuity, ContinuityError
from .remotelock import RemoteLock, RemoteLockError
from .mcp_hub import McpHub
from .codex import CodexLogin
from .release import Releases, Updater
from .tls import TLS
from .webpush import Push, payload_for
from .peers import Peers
from .relay import RELAY_HOST, Relay
from .api_engine import hub_url
from .usage import Usage
from .accounts import Pinned
from .accounts import label as account_label
from .records import Records
from .reminders import Reminders
from .schedule import Scheduler
from .team import Teams
from .triggers import Triggers
from .undo import UndoStack
from .vault import Locked, Vault, VaultError, generate
from .opsvault import OpsVault
from .voice import MAX_AUDIO, Voice, lang_of
from .watch import Watchdog, projects
from .machine import Machine

HOME = Path(os.environ.get("ALFREDO_HOME", Path.home() / ".config" / "alfredo"))
WORKDIR = Path(os.environ.get("ALFREDO_WORKDIR", Path.home() / "projects"))
PORT = int(os.environ.get("ALFREDO_PORT", "47900"))
UI = Path(os.environ.get("ALFREDO_UI", Path(__file__).resolve().parents[2] / "ui"))
USER = os.environ.get("ALFREDO_USER") or os.environ.get("USER", "friend")
MAX_UPLOAD = 15 * 1024 * 1024

HOME.mkdir(parents=True, exist_ok=True, mode=0o700)
auth = Auth(HOME)
records = Records(HOME)
gate = Gate(HOME, records.audit, is_readonly_cmd=is_read_only_command, status_path=status_file())
sockets: dict[WebSocket, str] = {}  # socket -> device id
hidden: set[WebSocket] = set()  # screens that said they're out of sight (the iPhone app in the background)
outbox: dict[WebSocket, asyncio.Queue] = {}  # socket -> what's waiting to go out to it (see broadcast)
push = Push(HOME)  # Web Push for the iPhone's Home Screen app (webpush.py)
HTTPS_PORT = int(os.environ.get("ALFREDO_HTTPS_PORT", "47943"))

# Events worth a push notification, numbered, for phones that aren't looking (long-poll /api/events).
NOTABLE = {"approval", "approval_closed", "turn_end", "alert", "file", "reminder", "crew"}
feed: deque[dict] = deque(maxlen=200)
seq = 0
feed_changed = asyncio.Event()


async def broadcast(ev: dict) -> None:
    global seq
    if ev.get("type") in NOTABLE:
        seq += 1
        feed.append({"seq": seq, "at": int(time.time()), **ev})
        feed_changed.set()
        if ev.get("type") != "approval_closed" and push.devices():
            # Devices with the app on screen see it there; the rest get a notification.
            looking = {dev for ws, dev in sockets.items() if ws not in hidden}
            asyncio.get_running_loop().run_in_executor(None, _push_quietly, dict(ev), looking)
    data = json.dumps(ev, ensure_ascii=False)
    # Never wait on a screen: each socket has its own queue and writer (_writer), so one dead or slow
    # connection (a phone that changed networks) can't hold up the reply for everyone else.
    for ws in list(sockets):
        q = outbox.get(ws)
        if q is None:
            continue
        if q.qsize() >= OUTBOX_MAX:  # it stopped reading long ago: let it go, it reconnects and gets a fresh hello
            _drop(ws)
            continue
        q.put_nowait(data)


OUTBOX_MAX = 5000
SEND_TIMEOUT = 20  # seconds one message may take to go out before the screen counts as gone
HEARTBEAT = 15  # seconds between "tick" messages: screens that hear nothing for a while reconnect


def _drop(ws: WebSocket) -> None:
    sockets.pop(ws, None)
    hidden.discard(ws)
    q = outbox.pop(ws, None)
    if q is not None:
        q.put_nowait(None)  # wakes the writer, which closes the socket


async def _writer(ws: WebSocket, q: asyncio.Queue) -> None:
    try:
        while True:
            data = await q.get()
            if data is None:
                break
            await asyncio.wait_for(ws.send_text(data), SEND_TIMEOUT)
    except Exception:  # noqa: BLE001  gone, too slow or closed: the screen reconnects
        pass
    finally:
        _drop(ws)
        try:
            await ws.close(code=1011)
        except Exception:  # noqa: BLE001
            pass


async def _heartbeat() -> None:
    while True:
        await asyncio.sleep(HEARTBEAT)
        data = json.dumps({"type": "tick", "at": int(time.time())})
        for ws in list(sockets):
            q = outbox.get(ws)
            if q is not None and q.qsize() < OUTBOX_MAX:
                q.put_nowait(data)


butler = Butler(HOME, WORKDIR, USER, broadcast, records)
undo_stack = butler.undo or UndoStack(HOME)
butler.undo = undo_stack
calendar_hub = CalendarHub(HOME)
butler.calendar = calendar_hub
mcp_hub = McpHub(HOME)  # external MCP servers (~/.config/alfredo/mcp.json), exposed across every brain
butler.mcp = mcp_hub
vault = Vault(HOME, broadcast, records.audit)  # passwords and keys (vault.py); the main conversation may use them, never read them
butler.vault = vault


async def _sign_in_page(url: str) -> None:
    try:
        await desktop.app_action("open_url", url)
    except (RuntimeError, OSError, ValueError):
        raise VaultError("Couldn't open the browser for the sign-in.") from None


ops = OpsVault(vault, _sign_in_page, lambda text: butler.alert("info", text, "opsvault"))  # the company's OpsVault, read through the vault
butler.ops = ops
hands = Hands(HOME, broadcast)  # the mouse and keyboard, for the main conversation only (hands.py)
remotelock = RemoteLock(HOME, records.audit)  # remote unlock & auto-relock across macOS/Linux/Windows (remotelock.py)


async def _relock_after_hands() -> None:
    try:
        msg = await remotelock.lock()
        await butler.alert("info", msg, "hands")
    except (RemoteLockError, OSError) as e:
        await butler.alert("warn", f"Couldn't re-lock automatically: {e}", "hands")


hands.on_relock = _relock_after_hands
butler.hands = hands
butler.remotelock = remotelock
desktop.PEEK = hands.peek
releases = Releases(HOME)  # what this computer hands out to installed Alfreds (release.py)
updater = Updater(broadcast, key_file=HOME / "update.json")  # an installed Alfred's own updates; off when running from source
claude_login = Login(butler.accounts)
codex_login = CodexLogin(butler.accounts)
login = claude_login  # the sign-in shown now: Claude's or Codex's, whichever was started last
usage = Usage(butler.accounts)
USAGE_EVERY = int(os.environ.get("ALFREDO_USAGE_SECONDS", "300"))
watchdog = Watchdog(WORKDIR, butler.alert)
machine = Machine(WORKDIR)  # the desktop's motion deck: this computer and the cluster in numbers
scheduler = Scheduler(HOME, records, butler.run_rule, lambda items: broadcast({"type": "rituals", "items": items}))
triggers = Triggers(HOME, WORKDIR, butler.alert, butler.run_rule, broadcast,
                    allowed=lambda: gate.state()["ok"], over_cap=records.over_cap)
butler.triggers = triggers
voice = Voice()
reminders_rev = 0  # counts every change to the reminder list; phones refetch it when this moves


async def _reminders_changed() -> None:
    global reminders_rev
    reminders_rev += 1
    await broadcast({"type": "reminders", "items": reminders.listing(), "rev": reminders_rev})


reminders = Reminders(HOME, butler.ring, _reminders_changed)
butler.reminders = reminders
# Reach this computer from anywhere: a link to the hub with the person's key (relay.py). Off until turned on.
relay = Relay(HOME, lambda: updater.key, hub_url, lambda: {"id": reminders.me["id"], "name": reminders.me["name"]})


async def _calendar_loop() -> None:
    """Refresh ICS feeds / macOS Calendar gently every 5 minutes so Focus and briefings stay fresh."""
    await asyncio.sleep(5)
    while True:
        try:
            if gate.state()["ok"] and (calendar_hub.feeds or calendar_hub.use_macos):
                await calendar_hub.refresh(days=7)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            print(f"[alfred calendar] {e!r}", flush=True)
        await asyncio.sleep(300)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await mcp_hub.start()
    butler._tools = butler._make_tools()
    await butler.start()
    tasks = [
        asyncio.create_task(watchdog.run()),
        asyncio.create_task(_heartbeat()),
        asyncio.create_task(scheduler.loop()),
        asyncio.create_task(triggers.loop()),
        asyncio.create_task(_calendar_loop()),
        asyncio.create_task(gate.loop()),
        asyncio.create_task(_gate_loop()),
        asyncio.create_task(_usage_loop()),
        asyncio.create_task(voice.tidy()),
        asyncio.create_task(reminders.loop()),
        asyncio.create_task(peers.loop()),
        asyncio.create_task(agents.tidy()),
        asyncio.create_task(updater.loop()),
        asyncio.create_task(relay.loop()),
        asyncio.create_task(crew.send_loop()),
        asyncio.create_task(crew.hub_loop()),
        asyncio.create_task(kit.loop()),
        asyncio.create_task(board.loop()),
        asyncio.create_task(mattermost.loop()),
        asyncio.create_task(atlas.loop(lambda: butler.busy or records.over_cap())),
        asyncio.create_task(coach.loop()),
        asyncio.create_task(radar.loop(lambda: butler.busy or records.over_cap())),
        asyncio.create_task(workhub.loop()),
        asyncio.create_task(nightshift.loop(lambda: butler.busy or records.over_cap())),
        asyncio.create_task(crew.own_loop(agents._call)),
    ]
    yield
    for task in tasks:
        task.cancel()
    claude_login.cancel()
    codex_login.cancel()
    await atlas.shutdown()
    await radar.shutdown()
    await recall.shutdown()
    await meetings.shutdown()
    await nightshift.shutdown()
    await agents.shutdown()
    await crew_jobs.shutdown()
    await kit.shutdown()
    await teams.shutdown()
    await butler.stop()
    await mcp_hub.close()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
relay.app = app  # requests from the relay run against this same app, in this process
def _company_says(method: str, path: str) -> str:
    """Why the company closed this, or "". Its settings file is company.py."""
    if path.startswith("/api/vault/ops-"):
        return company.why_off("opsvault") if path != "/api/vault/ops-disconnect" else ""
    if path == "/api/vault" or path.startswith("/api/vault/"):
        return company.why_off("vault")
    if path.startswith("/api/mattermost/") and path != "/api/mattermost/disconnect":
        return company.why_off("mattermost")
    if method != "GET" and path.startswith("/api/skills/"):
        return company.why_off("skills")
    return ""


# Token-in-header auth, no cookies: any origin may call (the Android app's pages load from its own host).
@app.middleware("http")
async def vpn_gate(request: Request, call_next):
    if no := _company_says(request.method, request.url.path):
        return JSONResponse({"detail": no}, 403)
    if request.url.path.startswith("/api/") and request.url.path not in ("/api/health", "/api/gate", "/api/gate/test"):
        st = gate.state()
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
        elif a["engine"] == "codex" and a["usage"] and a["usage"].get("ok"):  # Codex says who it's signed in as
            a["email"], a["plan"] = a["usage"].get("email") or a["email"], a["usage"].get("plan") or a["plan"]
    return pub


_alerted: dict[str, int] = {}  # account -> highest warning level already raised (0, 75, 90, 100)


async def _usage_loop() -> None:
    """Every few minutes: refresh every account's usage, update the screens, warn when one runs low."""
    await asyncio.sleep(20)
    while True:
        try:
            if gate.state()["ok"]:
                view = await usage_view(force=True)
                await broadcast({"type": "usage", **view})
                reports = {a["name"]: a["usage"] for a in view["accounts"]}
                for a in view["accounts"]:
                    u = a["usage"]
                    if not u or not u.get("ok") or u.get("stale"):
                        continue
                    worst = max((m for m in u["meters"] if m["key"] in ("five_hour", "seven_day", "daily")), key=lambda m: m["pct"], default=None)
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
    """When the configured network/startup guard drops: stop whatever Alfred is doing and close every screen."""
    was_ok = True
    while True:
        st = gate.state()
        ok = st["ok"]
        if was_ok and not ok:
            try:
                await butler.interrupt()
            except Exception:
                pass
            try:
                await teams.stop_all(f"Stopped: {st.get('why') or 'network guard blocked'}")
            except Exception:
                pass
            for ws in list(sockets):
                _drop(ws)
                try:
                    await ws.close(code=4503)
                except Exception:
                    pass
        was_ok = ok
        await asyncio.sleep(3)


app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET", "POST", "PUT"], allow_headers=["Authorization", "Content-Type", "X-Filename", "X-Vault"])  # X-Vault: the phone's vault session, else its browser blocks every request after unlock


def _device(request: Request, desktop: bool = False, peer: bool = False) -> dict:
    dev = auth.check(request.headers.get("authorization", "").removeprefix("Bearer ").strip() or None)
    if not dev:
        raise HTTPException(401, "Not paired")
    if (dev.get("kind") == "computer") != peer:  # a linked computer's key opens only the sync door, and only it does
        raise HTTPException(403, "Not for this key")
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


peers = Peers(HOME, reminders, auth, PORT, _addresses)
reminders.known = lambda: [{"id": x["id"], "name": x["name"]} for x in peers.public()]


def _make_task_butler(task: dict, state_file: Path, emit) -> Butler:
    b = Butler(HOME, WORKDIR, USER, emit, records, state_file=state_file, task=task)
    b.reminders = reminders
    b.mcp = mcp_hub
    b.calendar = calendar_hub
    b.undo = undo_stack
    b._tools = b._make_tools()
    return b


def _project_names() -> list[str]:
    try:
        return sorted(d.name for d in WORKDIR.iterdir() if d.is_dir() and not d.name.startswith("."))[:60]
    except OSError:
        return []


def _agent_info() -> dict:
    """What this Alfred tells the others about itself."""
    import sys as _sys
    return {"id": reminders.me["id"], "name": reminders.me["name"], "host": socket.gethostname().split(".")[0],
            "machine": {"darwin": "Mac", "win32": "Windows PC"}.get(_sys.platform, "Linux PC"), "busy": butler.busy,
            "doing": (butler.progress or {}).get("text", ""),
            "tasks_running": sum(1 for t in agents.tasks.values() if t["to"]["id"] == reminders.me["id"] and t["state"] in ("working", "waiting")),
            "projects": _project_names(), "workdir": str(WORKDIR), "access": records.access()}


agents = Agents(HOME, peers, broadcast, _make_task_butler, butler, _agent_info)
butler.agents = agents
continuity = Continuity(HOME, reminders.me["name"], peers, broadcast, records.audit)  # cross-OS clipboard & AirDrop (continuity.py)
butler.continuity = continuity
# Teammates' Alfreds (crew.py): sealed envelopes only, over the VPN or through the hub. No teammate gets a key to this computer.
crew = Crew(HOME, peers, reminders, broadcast, USER, hub_key=lambda: updater.key, hub_url=hub_url, addresses=_addresses,
            allowed=lambda: gate.state()["ok"])


def _crew_presence_status() -> dict:
    st = calendar_hub.focus_state()
    if st.get("in_meeting"):
        cur = st.get("current_event") or {}
        return {"mode": "meeting", "note": cur.get("title") or st.get("reason") or "In a meeting", "until": st.get("until") or 0}
    if st.get("active"):
        return {"mode": "focus", "note": st.get("reason") or "Focus", "until": st.get("until") or 0}
    return {"mode": "available", "note": "", "until": 0}


crew.status_fn = _crew_presence_status
butler.crew = crew
board = Board(HOME, broadcast, records.audit, crew)  # tasks: own, the crew's, Jira's (board.py)
butler.board = board


async def _side_turn(persona: str, prompt: str, folder: Path | None, gate, label: str, limit: float = 1200) -> str:
    """One turn of the active brain beside the conversation: it knows nothing of it, and every call of its tools goes through `gate`."""
    room, end, wrong = HOME / "atlas" / ".room", asyncio.get_running_loop().create_future(), []
    room.mkdir(mode=0o700, parents=True, exist_ok=True)
    tid = "a" + secrets.token_hex(6)
    state = HOME / "atlas" / f".{tid}.json"

    async def emit(ev: dict) -> None:
        if ev.get("type") == "error":
            wrong.append(str(ev.get("message"))[:300])
        elif ev.get("type") == "turn_end" and not end.done():
            end.set_result(str(ev.get("text") or ""))
    w = None
    try:
        w = Butler(HOME, folder or room, USER, emit, records, state_file=state, accounts=Pinned(HOME, butler.accounts.active(), **{"model": "", "effort": "", **butler.accounts.brain()}),
                   task={"crew": True, "id": tid, "title": label, "folder": folder or room, "tools": [], "gate": gate, "persona": lambda: persona})
        w._tools = w._make_tools()
        await w.start()
        await w.say(prompt, None)
        text = await asyncio.wait_for(end, limit)
        if not text.strip():
            raise ValueError(wrong[0] if wrong else "The brain gave no answer. Try another model.")
        return text
    finally:
        if w:
            try:
                await w.stop()
            except Exception:  # noqa: BLE001
                pass
        state.unlink(missing_ok=True)


async def _set_focus(minutes: int, reason: str, clear: bool) -> dict:
    st = calendar_hub.set_focus(minutes, reason, clear)
    await broadcast({"type": "focus_changed", "focus": st})
    if crew.id:
        crew.ping(False)
    return st


# what our gate sees of the brain's own file and web tools: all of it with Claude; with a chat API the files only
atlas = Atlas(HOME, WORKDIR, USER.title(), broadcast, records.audit, _side_turn, board,
              deep=lambda: butler.engine in ("claude", "api"), web=lambda: butler.engine == "claude", why_off=lambda: company.why_off("scout"))
coach = Coach(HOME, board, atlas, _set_focus, butler.alert, broadcast, calendar=calendar_hub, reminders=reminders)
radar = Radar(HOME, USER.title(), atlas, board, coach, broadcast, records.audit, _side_turn,
              web=lambda: butler.engine == "claude", why_off=lambda: company.why_off("scout"))
coach.radar = radar
radar.alert = butler.alert
atlas.alert, butler.atlas, butler.coach, butler.radar = butler.alert, atlas, coach, radar
mattermost = Mattermost(HOME, broadcast, records.audit)  # the team chat (mattermost.py)
butler.chat = mattermost
workhub = WorkHub(HOME, broadcast, records.audit)  # GitHub/GitLab PR & CI + IMAP Mail drafts (workhub.py)
recall = Recall(
    HOME, USER.title(), broadcast, records.audit,
    conversations=butler.conversations, atlas=atlas, board=board, coach=coach, radar=radar,
    crew=crew, mattermost=mattermost, reminders=reminders, calendar=calendar_hub,
    records=records, voice=voice, turn=_side_turn, state_fn=lambda: {"history": butler.history},
    workhub=workhub,
)
meetings = Meetings(
    HOME, USER.title(), broadcast, records.audit,
    voice=voice, turn=_side_turn, board=board, coach=coach, reminders=reminders, radar=radar, recall=recall,
)
recall.meetings = meetings
recall.alert = butler.alert
meetings.alert = butler.alert
butler.recall = recall
butler.workhub = workhub
butler.meetings = meetings
nightshift = NightShift(
    HOME, USER.title(), broadcast, records.audit,
    atlas=atlas, coach=coach, radar=radar, recall=recall, workhub=workhub,
    focus_fn=_set_focus, turn=_side_turn, is_readonly_cmd=is_read_only_command, over_cap=records.over_cap,
)
nightshift.alert = butler.alert
butler.nightshift = nightshift
media = MediaStudio(HOME, WORKDIR, butler.documents / "media", voice=voice, audit=records.audit)
autopilot = Autopilot(HOME, butler.accounts, broadcast, records.audit)
butler.media = media
butler.autopilot = autopilot
crew.vault = vault
def _make_crew_butler(task: dict, state_file: Path, emit) -> Butler:
    w = task.get("worker")
    pinned = Pinned(HOME, w["account"], w["model"], w.get("effort") or "") if isinstance(w, dict) and w.get("account") and w.get("model") else None
    return Butler(HOME, task["folder"], USER, emit, records, state_file=state_file, task=task, accounts=pinned)


crew.jobs = crew_jobs = Jobs(HOME, crew, _make_crew_butler,
                             lambda: {n: WORKDIR / n for n in _project_names()})
crew.kit = kit = Kit(HOME, crew, crew_jobs.make_butler, crew_jobs.projects, lambda: butler.engine, lambda text: butler.say(text, None), butler.documents)
Butler.keys = kit


def _more_brief() -> str:
    return " ".join(p for p in (calendar_hub.brief(), board.brief(), workhub.brief(), mattermost.brief(), kit.brief(mark=True), atlas.brief(), radar.brief(), coach.brief()) if p)


watchdog.on_issues, watchdog.more_brief = kit.issues, _more_brief


# ---- team tasks: one goal, planned by one model and done by several (team.py) ----
class _Meter:
    """The records, also telling a step what it used."""

    def __init__(self, note):
        self._note = note

    def __getattr__(self, name):
        return getattr(records, name)

    def add_usage(self, cost, usage_) -> None:
        records.add_usage(cost, usage_)
        self._note(cost, usage_)


def _make_team_butler(ctx: dict, state_file: Path, emit, meter) -> Butler:
    who = ctx["worker"]
    b = Butler(HOME, ctx["folder"], USER, emit, _Meter(meter), state_file=state_file, task=ctx,
               accounts=Pinned(HOME, who["account"], who["model"], who["effort"]))
    b.reminders = reminders
    b.mcp = mcp_hub
    b.calendar = calendar_hub
    b.undo = undo_stack
    b._tools = b._make_tools()
    return b


async def _team_catalog(force: bool = False) -> list[dict]:
    from . import brains
    return await brains.catalog(butler, usage.cache, force)


teams = Teams(HOME, WORKDIR, broadcast, _make_team_butler, _team_catalog)
butler.teams = teams
kit.teams = teams
teams.on_done = kit.sync_team_done
usage.in_use = teams.accounts_in_use


@app.get("/api/health")
async def health():
    return {"ok": True, "name": "Alfred", "host": socket.gethostname().split(".")[0], "busy": butler.busy, "vpn": gate.state(),
            "computer": reminders.me["id"]}


# ---- pairing and devices ----
@app.post("/api/pair/code")
async def pair_code(request: Request):
    _device(request, desktop=True)
    addrs, code, far = _addresses(), auth.new_code(), relay.online_url()
    # With the relay on, the QR opens this computer's own https address and pairs in one go (#pair=):
    # it works on any network and Safari has a real certificate. Otherwise: the local address.
    target = f"{far}#pair={code}" if far else (addrs[0].rstrip("/") + "/iphone.html" if addrs else "")
    return {"code": code, "addresses": addrs, "ttl": 300, "https_port": HTTPS_PORT, "http_port": PORT,
            "relay_url": far, "qr": _qr(target) if target else ""}


def _qr(text: str) -> str:
    """An SVG QR code the phone's camera opens (the welcome guide and Pair a phone)."""
    try:
        import io
        import segno
        buf = io.BytesIO()
        segno.make(text, error="m").save(buf, kind="svg", scale=5, border=2, dark="#0f1a2e", light="#ffffff", xmldecl=False)
        return buf.getvalue().decode()
    except Exception:  # noqa: BLE001  no QR is fine: the address is shown too
        return ""


def _urgent_during_focus(ev: dict) -> bool:
    """Only approvals, reminders, ringing alarms, and bad alerts break through Focus/meeting mode."""
    kind = ev.get("type")
    if kind in ("approval", "reminder"):
        return True
    if kind == "crew" and (ev.get("ring") or ev.get("kind") == "key"):
        return True
    if kind == "alert" and ev.get("level") == "bad":
        return True
    return False


def _push_quietly(ev: dict, skip: set[str]) -> None:
    try:
        if calendar_hub.focus_state().get("active") and not _urgent_during_focus(ev):
            coach.held += bool(payload_for(ev))
            return
        push.notify(ev, skip)
    except Exception as e:  # a notification must never break the conversation
        print(f"[alfred push] {e!r}", flush=True)


# ---- installed Alfreds and their updates (release.py) ----
@app.get("/api/release/latest")
async def release_latest():
    """The signed manifest of the newest package this computer publishes. Public: it's signed, and holds no secrets."""
    got = await asyncio.to_thread(releases.latest)
    if not got:
        raise HTTPException(404, "Nothing published")
    return {"manifest": got[0].decode(), "sig": got[1]}


@app.get("/api/release/file/{name}")
async def release_file(name: str):
    path = await asyncio.to_thread(releases.file, name)
    if not path:
        raise HTTPException(404, "No such release")
    return FileResponse(path, media_type="application/vnd.debian.binary-package", filename=name)


# ---- the phone app's update, fetched by this computer (phones whose own path to the hub stalls) ----
PHONE_APK = re.compile(r"^alfred_\d+(\.\d+){1,4}\.apk$")
_phone_apk_lock = asyncio.Lock()


def _fetch_phone_apk(name: str, key: str, dest: Path) -> None:
    import urllib.request
    from .release import _tls
    req = urllib.request.Request(f"{hub_url()}/api/release/file/{name}",
                                 headers={"User-Agent": "Alfred-updater", "Authorization": f"Bearer {key}"})
    tmp = dest.with_suffix(".part")
    with urllib.request.urlopen(req, timeout=30, context=_tls()) as r, open(tmp, "wb") as f:  # noqa: S310
        shutil.copyfileobj(r, f, 1 << 20)
    tmp.rename(dest)


@app.get("/api/phone-update/{name}")
async def phone_update(name: str, request: Request):
    """The Android app's update file, from the hub through this computer. The phone sends its update key
    (X-Update-Key) and checks size and sha256 against the signed manifest itself; Range requests resume."""
    _device(request)
    if not PHONE_APK.match(name):
        raise HTTPException(400, "Not an Alfred phone app")
    key = request.headers.get("x-update-key", "").strip() or updater.key
    if not key:
        raise HTTPException(404, "No update key")
    cache = HOME / "phone-update"
    dest = cache / name
    async with _phone_apk_lock:
        if not dest.is_file():
            cache.mkdir(exist_ok=True, mode=0o700)
            for old in cache.iterdir():
                old.unlink(missing_ok=True)
            try:
                await asyncio.to_thread(_fetch_phone_apk, name, key, dest)
            except Exception as e:  # noqa: BLE001
                raise HTTPException(502, f"Couldn't get it from the hub: {e}") from e
    return FileResponse(dest, media_type="application/vnd.android.package-archive")


@app.get("/api/update")
async def update_status(request: Request):
    _device(request)
    return updater.status()


@app.post("/api/update/check")
async def update_check(request: Request):
    """Check now (the app asks when its menu opens); at most every couple of minutes."""
    _device(request)
    if updater.enabled:
        await asyncio.to_thread(updater.check_soon)
    return updater.status()


@app.post("/api/update/key")
async def update_key(body: dict, request: Request):
    """The person's update key from the hub's download page."""
    _device(request)
    try:
        await asyncio.to_thread(updater.set_key, str(body.get("key", "")))
    except ValueError as e:
        raise HTTPException(400, str(e))
    usage.forget("free")  # the same key opens the free brain
    if butler.api and butler.accounts.active() == "free":
        butler.api.key = butler.accounts.update_key()
    await broadcast({"type": "account", **butler.accounts.public()})
    if updater.enabled:
        await asyncio.to_thread(updater.check)
    return updater.status()


@app.post("/api/update/install")
async def update_install(request: Request):
    _device(request)
    try:
        await updater.install_now()
    except ValueError as e:
        raise HTTPException(409, str(e))
    except Exception:
        raise HTTPException(500, updater.error or "Update failed")
    return updater.status()


# ---- the iPhone: a Home Screen web app over HTTPS (tls.py), with push (webpush.py) ----
@app.get("/alfred.mobileconfig")
async def iphone_profile():
    """The root certificate as an iOS profile. Public on purpose: it's what the phone installs first."""
    data = await asyncio.to_thread(TLS(HOME).mobileconfig)
    return Response(data, media_type="application/x-apple-aspen-config",
                    headers={"Content-Disposition": 'attachment; filename="Alfred.mobileconfig"'})


@app.get("/api/iphone")
async def iphone_info():
    """For the setup page: where the secure address is. No secrets."""
    return {"https_port": HTTPS_PORT, "host": socket.gethostname().split(".")[0]}


@app.get("/api/push/key")
async def push_key(request: Request):
    _device(request)
    return {"key": await asyncio.to_thread(push.public_key)}


@app.post("/api/push/subscribe")
async def push_subscribe(body: dict, request: Request):
    dev = _device(request)
    try:
        await asyncio.to_thread(push.subscribe, dev["id"], body.get("subscription") or {})
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.post("/api/push/unsubscribe")
async def push_unsubscribe(body: dict, request: Request):
    dev = _device(request)
    await asyncio.to_thread(push.unsubscribe, dev["id"], body.get("endpoint") or None)
    return {"ok": True}


@app.post("/api/push/test")
async def push_test(request: Request):
    dev = _device(request)
    n = await asyncio.to_thread(push.send, {"title": "Alfred", "body": "Notifications are on, sir. I'll keep them brief.",
                                            "tag": "test", "urgent": True}, frozenset(), dev["id"])
    if not n:
        raise HTTPException(502, "The push service didn't take it. Try turning notifications off and on again.")
    return {"ok": True, "sent": n}


# ---- reach from anywhere (relay.py) ----
@app.get("/api/relay")
async def relay_info(request: Request):
    _device(request)
    return relay.info()


@app.post("/api/relay")
async def relay_set(body: dict, request: Request):
    _device(request, desktop=True)
    if request.client and request.client.host == RELAY_HOST:
        raise HTTPException(403, "Turn this on or off on the computer itself")
    return relay.set_enabled(bool(body.get("enabled")))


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
    vault.bio_revoke(device_id)
    await asyncio.to_thread(push.unsubscribe, device_id)
    for ws, dev_id in list(sockets.items()):
        if dev_id == device_id:
            await ws.close(code=4401)
    return {"ok": True}


# ---- what happened, what it cost ----
@app.get("/api/activity")
async def activity(request: Request):
    _device(request)
    return {"today": records.today(), "audit": records.recent_audit(150)}


def _iso_epoch(ts: str) -> float:
    from datetime import datetime
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


@app.get("/api/chronicle")
async def chronicle(request: Request, kind: str = "", q: str = "", limit: int = 120):
    """Cave Chronicle: unified chronological timeline across actions, file snapshots, Crew, automations, and Team tasks."""
    _device(request)
    entries: list[dict] = []
    want = str(kind or "").strip().lower()
    needle = str(q or "").strip().lower()

    if want in ("", "all", "action"):
        for a in records.recent_audit(80):
            entries.append({
                "kind": "action",
                "at": _iso_epoch(a.get("ts", "")),
                "title": str(a.get("summary") or a.get("tool") or "Action"),
                "detail": " · ".join(x for x in (a.get("decision"), "high risk" if a.get("risk") == "high" else "",
                                                 f"on {a['context']}" if a.get("context") else "",
                                                 f"by {a['by']}" if a.get("by") else "") if x),
                "badge": str(a.get("decision") or ""),
                "risk": str(a.get("risk") or "normal"),
            })

    if want in ("", "all", "undo") and butler.undo:
        for u in butler.undo.listing(40):
            entries.append({
                "kind": "undo",
                "at": float(u.get("at") or 0),
                "title": f"{'Reverted' if u.get('undone') else ('Edited' if u.get('existed') else 'Created')} {u.get('name', 'file')}",
                "detail": str(u.get("path") or ""),
                "badge": "undone" if u.get("undone") else "snapshot",
                "undo_id": u.get("id") if not u.get("undone") else "",
            })

    if want in ("", "all", "crew") and crew:
        for it in list(crew.items.values()):
            if it.get("gone"):
                continue
            entries.append({
                "kind": "crew",
                "at": float(it.get("updated") or it.get("created") or 0),
                "title": str(it.get("title") or "Crew task"),
                "detail": f"Crew {it.get('kind', 'task')} · {it.get('state', '')}" + (f" · {crew.person(it['who'])}" if it.get("who") else ""),
                "badge": str(it.get("state") or ""),
                "crew_item": it.get("id", ""),
            })
        if kit:
            for al in list(kit.alarms.values())[:20]:
                txt = kit._text(al) if al.get("mine") else al.get("text", "On-call alarm")
                entries.append({
                    "kind": "crew",
                    "at": float(al.get("at") or 0),
                    "title": f"Alarm: {txt[:120]}",
                    "detail": f"On call · {al.get('state', '')}" + (f" · {al.get('cause', '')[:120]}" if al.get("cause") else ""),
                    "badge": str(al.get("state") or "alarm"),
                    "risk": "high" if al.get("state") == "ringing" else "normal",
                })

    if want in ("", "all", "trigger") and triggers:
        for tr in (triggers.public().get("items") or []):
            last_at = float(tr.get("last_fired") or tr.get("last_checked") or 0)
            if not last_at:
                continue
            entries.append({
                "kind": "trigger",
                "at": last_at,
                "title": str(tr.get("name") or "Automation"),
                "detail": f"{tr.get('kind', '')} · {tr.get('last_summary') or ('enabled' if tr.get('enabled') else 'paused')}",
                "badge": "fired" if tr.get("last_fired") else ("on" if tr.get("enabled") else "off"),
            })

    if want in ("", "all", "team") and teams:
        for tm in teams.list():
            entries.append({
                "kind": "team",
                "at": float(tm.get("updated") or tm.get("created") or 0),
                "title": str(tm.get("title") or "Team task"),
                "detail": f"Team task · {tm.get('done', 0)}/{tm.get('steps', 0)} steps · {tm.get('state', '')}",
                "badge": str(tm.get("state") or ""),
                "team_id": tm.get("id", ""),
            })

    if needle:
        entries = [e for e in entries if needle in (e["title"] + " " + e["detail"] + " " + e["badge"]).lower()]
    entries.sort(key=lambda e: -float(e.get("at") or 0))
    return {"items": entries[:max(1, min(int(limit or 120), 250))], "today": records.today()}


# ---- the world outside the conversation ----
@app.get("/api/status")
async def status(request: Request):
    _device(request)
    return watchdog.state()


@app.get("/api/overview")
async def overview(request: Request):
    """Everything the desktop's motion deck shows: this computer, the cluster, Alfred's day."""
    _device(request)
    computer, cluster, docker, repos = await asyncio.gather(asyncio.to_thread(machine.computer, _addresses()),
                                                         machine.cluster(), machine.docker(), machine.projects())
    soon = [{"text": r["text"], "next": r["next"], "state": r["state"], "repeat": r["repeat_label"]}
            for r in reminders.listing(include_done=False) if r["state"] in ("ringing", "waiting")][:4]
    return {"computer": computer, "cluster": cluster, "docker": docker, "projects": repos, "reminders": soon,
            "alfred": {"version": updater.current, "engine": butler.engine, "account": butler.accounts.active(),
                       "today": records.today(), "access": records.access(), "peers": peers.public(),
                       "health": watchdog.health, "issues": list(watchdog.issues.values())[:3]}}


# ---- the screensaver and lock: on Linux the GNOME extension linux/gnome-extension/alfred@vayudev.ir,
# on the Mac Alfred.app itself (macos/Alfred.swift, Saver). Both read screensaver.json. ----
SAVER_FILE = HOME / "screensaver.json"
SAVER_DEFAULTS = {"enabled": True, "after_min": 5, "lock_after_min": 10, "lock_screen": True, "lock_awake_min": 60}
# lock_awake_min (Mac): Alfred.app holds the display awake that long after the Mac locks (macOS would blank it in ~1 min)
SAVER_EXT = "alfred@vayudev.ir"


async def _saver_view() -> dict:
    try:
        saved = json.loads(SAVER_FILE.read_text())
    except (OSError, ValueError):
        saved = {}
    view = {**SAVER_DEFAULTS, **{k: saved[k] for k in SAVER_DEFAULTS if k in saved}}
    tool = shutil.which("gnome-extensions")
    installed = any((d / SAVER_EXT / "extension.js").exists() for d in
                    (Path.home() / ".local/share/gnome-shell/extensions", Path("/usr/share/gnome-shell/extensions")))
    state, blank = "", 0
    if sys.platform == "darwin":  # Alfred.app does it; the Mac's own display sleep may come first
        try:
            pm = await asyncio.create_subprocess_exec("pmset", "-g", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            out, _ = await pm.communicate()
            m = re.search(r"^\s*displaysleep\s+(\d+)", out.decode(errors="replace"), re.M)
            blank = int(m.group(1)) * 60 if m else 0
        except OSError:
            blank = 0
        return {**view, "mac": True, "gnome": False, "available": True, "state": "ACTIVE", "active": True,
                "display_sleep_after": blank}
    if tool and installed:
        p = await asyncio.create_subprocess_exec(tool, "info", SAVER_EXT, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        out, _ = await p.communicate()
        state = next((l.split(":", 1)[1].strip() for l in out.decode(errors="replace").splitlines() if l.strip().startswith("State:")), "")
        g = await asyncio.create_subprocess_exec("gsettings", "get", "org.gnome.desktop.session", "idle-delay",
                                                 stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        gout, _ = await g.communicate()
        blank = int(gout.split()[-1]) if gout.split() and gout.split()[-1].isdigit() else 0
    # GNOME loads a newly installed extension only at login: until then it is not ACTIVE
    return {**view, "gnome": bool(tool), "available": bool(tool and installed), "state": state.upper(), "active": state.upper() in ("ACTIVE", "ENABLED"),
            "gnome_blank_after": blank}


@app.get("/api/screensaver")
async def get_screensaver(request: Request):
    _device(request, desktop=True)
    return await _saver_view()


@app.put("/api/screensaver")
async def put_screensaver(body: dict, request: Request):
    _device(request, desktop=True)
    cur = await _saver_view()
    new = {k: cur[k] for k in SAVER_DEFAULTS}
    for k in ("enabled", "lock_screen"):
        if k in body:
            new[k] = bool(body[k])
    for k in ("after_min", "lock_after_min", "lock_awake_min"):
        if k in body:
            try:
                new[k] = max(0, min(240, int(body[k])))
            except (TypeError, ValueError):
                raise HTTPException(400, f"{k} must be a number of minutes")
    if new["lock_after_min"] and new["after_min"] and new["lock_after_min"] < new["after_min"]:
        new["lock_after_min"] = new["after_min"]  # it locks after the screensaver has started, never before
    SAVER_FILE.write_text(json.dumps({**new, "port": PORT}, indent=1))
    os.chmod(SAVER_FILE, 0o600)
    tool = shutil.which("gnome-extensions")
    if tool and cur["available"]:
        on = new["enabled"] or new["lock_screen"] or new["lock_after_min"] > 0
        p = await asyncio.create_subprocess_exec(tool, "enable" if on else "disable", SAVER_EXT,
                                                 stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        await p.wait()
    return await _saver_view()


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


# Model and effort, per account (menu: Model and effort). Each brain is asked for its own list (brains.py).
@app.get("/api/accounts/brain")
async def brain_choices(request: Request, name: str = "", force: int = 0):
    _device(request)
    from . import brains
    try:
        return await brains.choices(butler, name or butler.accounts.active(), force=bool(force))
    except KeyError:
        raise HTTPException(404, "No such account")


@app.post("/api/accounts/brain")
async def brain_set(body: dict, request: Request):
    _device(request)
    name = str(body.get("name", "") or butler.accounts.active())
    try:
        got = await butler.set_brain(name, str(body.get("model", "") or ""), str(body.get("effort", "") or ""))
    except KeyError:
        raise HTTPException(404, "No such account")
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    except Exception as e:  # the engine didn't come back up with it: say so, the choice is kept
        raise HTTPException(502, f"Saved, but {butler.engine_label} didn't start with it: {str(e)[:200]}")
    return {"name": name, **got}


# Open in GapCode: the person's own GapCode session in a terminal window on this computer (gapopen.py).
@app.get("/api/gapcode")
async def gapcode_choices(request: Request):
    _device(request)
    from . import gapopen
    return {"projects": _project_names(), "models": gapopen.models()}


@app.post("/api/gapcode/open")
async def gapcode_open(body: dict, request: Request):
    _device(request)
    from . import gapopen
    project, model = str(body.get("project") or ""), str(body.get("model") or "")
    if project and project not in _project_names():
        raise HTTPException(404, "No such project")
    try:
        await gapopen.open_window(WORKDIR / project, model)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    return {"ok": True}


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
        if login is codex_login and not codex_login.announced:  # Codex finishes on its own, no code pasted here
            codex_login.announced = True
            usage.forget(st["name"])
            await butler.alert("good", f"Added the {st['name']} Codex account. Switch to it from the menu: Account.", kind="account")
    return st


@app.post("/api/accounts/login")
async def login_start(body: dict, request: Request):
    _device(request)
    global login
    name = str(body.get("name", "")).strip()
    engine = "codex" if body.get("engine") == "codex" else "claude"
    if name in butler.accounts.names() and butler.accounts.get(name)["kind"] != "token":
        raise HTTPException(409, f"There's already an account called {name}. Pick another name or remove it first.")
    if name and name == butler.accounts.active():
        raise HTTPException(409, "Switch to another account first, then sign in to this one again.")
    (codex_login if engine == "claude" else claude_login).cancel()
    login = codex_login if engine == "codex" else claude_login
    try:
        return await login.start(name)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/accounts/login/code")
async def login_code(body: dict, request: Request):
    _device(request)
    if login is not claude_login:
        raise HTTPException(409, "This sign-in finishes on ChatGPT's page; there's no code to paste here.")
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


@app.post("/api/accounts/key/check")
async def key_check(body: dict, request: Request):
    """Your own API key: ask the service if it works and which models it has, before saving."""
    _device(request)
    from .accounts import check_key
    try:
        return await asyncio.to_thread(check_key, str(body.get("provider", "")), str(body.get("key", "")), str(body.get("url", "")))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/accounts/key")
async def key_add(body: dict, request: Request):
    _device(request)
    from .accounts import check_key
    name, provider, key = str(body.get("name", "")).strip(), str(body.get("provider", "")), str(body.get("key", ""))
    if name in butler.accounts.names():
        raise HTTPException(409, f"There's already an account called {name}. Pick another name or remove it first.")
    try:
        await asyncio.to_thread(check_key, provider, key, str(body.get("url", "")))
        butler.accounts.add_key(name, provider, key, str(body.get("model", "")), str(body.get("url", "")))
    except ValueError as e:
        raise HTTPException(400, str(e))
    usage.forget(name)
    await broadcast({"type": "account", **butler.accounts.public()})
    return butler.accounts.public()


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
    if _device(request).get("kind") == "desktop" and hands.live:  # it could be Alfred's own click
        raise HTTPException(409, "Alfred is using this computer. Change this when he's done, or from your phone.")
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


@app.get("/api/conversations")
async def conversations_list(request: Request, q: str = ""):
    """Past conversations, newest first; with q, those whose words contain it (and where)."""
    _device(request)
    found = await asyncio.to_thread(butler.conversations.search, q[:200])
    return {"items": found, "current": butler.conv_id}


@app.get("/api/conversations/{cid}")
async def conversation_read(cid: str, request: Request):
    _device(request)
    conv = await asyncio.to_thread(butler.conversations.get, cid)
    if not conv:
        raise HTTPException(404, "That conversation isn't kept any more.")
    return {k: conv.get(k) for k in ("id", "title", "started", "updated", "history")}


@app.post("/api/conversations/{cid}/open")
async def conversation_open(cid: str, request: Request):
    """Carry on a past conversation: it becomes the current one, the current one is kept."""
    _device(request)
    try:
        await butler.open_conversation(cid)
    except KeyError:
        raise HTTPException(404, "That conversation isn't kept any more.")
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    return {"ok": True}


@app.post("/api/conversations/{cid}/delete")
async def conversation_delete(cid: str, request: Request):
    _device(request)
    if not await asyncio.to_thread(butler.conversations.delete, cid):
        raise HTTPException(404, "That conversation isn't kept any more.")
    return {"ok": True}


@app.get("/api/skills")
async def get_skills(request: Request):
    """The skills every brain can load (skills.py): built in, and the person's own Markdown files."""
    _device(request)
    rows = [{"name": n, "description": d, "own": skills.own(HOME, n), "guide": body, "inputs": skills.inputs(body)}
            for n, (d, body) in skills.everything(HOME).items()]
    return {"skills": rows, "folder": str(HOME / "skills"), "talk": any(e.get("type") == "user" for e in butler.history)}


_drafts: dict[str, dict] = {}  # skills being written by a brain: {state, title, draft?, error?}


async def _write_skill(did: str, who: dict, prompt: str) -> None:
    """One turn of the chosen brain, with no tools and nothing but the request; the person sees the result before it's kept."""
    folder, end, wrong = HOME / "skills" / ".draft", asyncio.get_running_loop().create_future(), []
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    state = folder / f"{did}.json"

    async def emit(ev: dict) -> None:
        if ev.get("type") == "error":
            wrong.append(str(ev.get("message"))[:300])
        elif ev.get("type") == "turn_end" and not end.done():
            end.set_result(str(ev.get("text") or ""))
    d, w = _drafts[did], None
    try:
        w = Butler(HOME, folder, USER, emit, records, state_file=state, accounts=Pinned(HOME, who["account"], who["model"], who["effort"]),
                   task={"crew": True, "id": did, "title": "Writing a skill", "folder": folder, "tools": [], "gate": lambda name, data: "no",
                         "persona": lambda: skills.WRITER.format(user=USER.title())})
        w._tools = w._make_tools()
        await w.start()
        await w.say(prompt, None)
        text = await asyncio.wait_for(end, 420)
        if not text.strip():
            raise ValueError(wrong[0] if wrong else "The brain gave no answer. Try another model.")
        d |= {"state": "done", "draft": skills.read_draft(text)}
    except asyncio.TimeoutError:
        d |= {"state": "failed", "error": "It took too long. Try a faster model."}
    except Exception as e:  # noqa: BLE001
        d |= {"state": "failed", "error": str(e)[:300] or "That didn't work."}
    finally:
        if w:
            try:
                await w.stop()
            except Exception:  # noqa: BLE001
                pass
        state.unlink(missing_ok=True)
        await broadcast({"type": "skills", "draft": did})


def _said() -> str:
    """The conversation as material for a skill: what was said, and what Alfred ran."""
    out = []
    for e in butler.history[-160:]:
        k = e.get("type")
        if k in ("user", "text") and e.get("text"):
            out.append(f"{USER.title() if k == 'user' else 'Alfred'}: {str(e['text'])[:3000]}")
        elif k == "tool":
            out.append(f"  [{e.get('verb') or 'Used a tool'}] {str(e.get('summary') or '')[:300]}")
    return "\n".join(out)[-38000:]


@app.get("/api/skills/draft/{did}")
async def skill_draft(did: str, request: Request):
    _device(request)
    if did not in _drafts:
        raise HTTPException(404, "That draft isn't there any more. Start again.")
    return _drafts[did]


@app.get("/api/skills/{name}/versions")
async def skill_versions(name: str, request: Request):
    _device(request)
    return {"versions": skills.versions(HOME, name)}


@app.post("/api/skills/{what}")
async def do_skill(what: str, body: dict, request: Request):
    _device(request)
    text = lambda k: str(body.get(k) or "").strip()  # noqa: E731
    try:
        if what == "write":
            now = skills.everything(HOME).get(skills.slug(text("name"))) if text("name") else None
            talk = _said() if body.get("talk") else ""
            if not (text("what") or talk or (now and text("change"))):
                raise ValueError("Say what the skill should do.")
            if sum(d["state"] == "writing" for d in _drafts.values()) >= 3:
                raise ValueError("Three skills are being written already. Wait for one.")
            who = body.get("worker") if isinstance(body.get("worker"), dict) else {}
            who = {"account": str(who.get("account") or butler.accounts.active()), "model": str(who.get("model") or ""), "effort": str(who.get("effort") or "")} if who \
                else {"account": butler.accounts.active(), **butler.accounts.brain()}
            did = "d" + secrets.token_hex(6)
            for old in list(_drafts)[:-9]:
                if _drafts[old]["state"] != "writing":
                    del _drafts[old]
            _drafts[did] = {"id": did, "state": "writing", "at": time.time(), "name": skills.slug(text("name"))}
            task = asyncio.create_task(_write_skill(did, who, skills.ask(text("what"), text("how"), text("sample"), talk,
                                                                          skills.text(skills.slug(text("name")), *now) if now else "", text("change"))))
            _skill_jobs.add(task)
            task.add_done_callback(_skill_jobs.discard)
            return {"id": did}
        if what == "save":
            r = {"name": skills.save(HOME, text("name"), text("description"), text("guide"), text("was"))}
        elif what == "delete":
            skills.delete(HOME, text("name"))
            r = {"ok": True}
        else:
            raise HTTPException(404, "No such thing")
    except KeyError:
        raise HTTPException(404, "That skill isn't there any more.")
    except (ValueError, OSError) as e:
        raise HTTPException(400, str(e))
    await broadcast({"type": "skills"})
    return r


_skill_jobs: set[asyncio.Task] = set()


# ---- external MCP integrations (mcp_hub.py): one config works across Claude, Codex, Antigravity and API brains ----
async def _mcp_reload() -> None:
    await butler.reload_tools()
    await broadcast({"type": "mcp_changed"})


mcp_hub.on_change = _mcp_reload


@app.get("/api/mcp")
async def get_mcp(request: Request):
    dev = _device(request)
    return mcp_hub.public() | {"editable": dev.get("kind") == "desktop"}


@app.post("/api/mcp/test")
async def test_mcp_config(body: dict, request: Request):
    """Test an unsaved (or being-edited) MCP server before saving it."""
    _device(request, desktop=True)
    try:
        return await mcp_hub.test_config(body, sid=body.get("sid") or None)
    except (ValueError, RuntimeError) as e:
        raise HTTPException(400, str(e))


@app.post("/api/mcp")
async def add_mcp(body: dict, request: Request):
    _device(request, desktop=True)
    try:
        srv = await mcp_hub.add(body)
    except ValueError as e:
        raise HTTPException(400, str(e))
    await _mcp_reload()
    return srv


@app.put("/api/mcp/{sid}")
async def update_mcp(sid: str, body: dict, request: Request):
    _device(request, desktop=True)
    try:
        srv = await mcp_hub.update(sid, body)
    except KeyError:
        raise HTTPException(404, "No such integration.")
    except ValueError as e:
        raise HTTPException(400, str(e))
    await _mcp_reload()
    return srv


@app.post("/api/mcp/{sid}/toggle")
async def toggle_mcp(sid: str, body: dict, request: Request):
    _device(request)
    try:
        srv = await mcp_hub.toggle(sid, bool(body.get("enabled")))
    except KeyError:
        raise HTTPException(404, "No such integration.")
    await _mcp_reload()
    return srv


@app.post("/api/mcp/{sid}/test")
async def reconnect_mcp(sid: str, request: Request):
    _device(request)
    if sid not in mcp_hub.servers:
        raise HTTPException(404, "No such integration.")
    try:
        await mcp_hub.connect(sid)
    except Exception as e:
        await _mcp_reload()
        raise HTTPException(400, str(e))
    await _mcp_reload()
    return mcp_hub.public_server(sid)


@app.post("/api/mcp/{sid}/delete")
async def delete_mcp(sid: str, request: Request):
    _device(request, desktop=True)
    try:
        await mcp_hub.remove(sid)
    except KeyError:
        raise HTTPException(404, "No such integration.")
    await _mcp_reload()
    return {"ok": True}


# ---- screen vision & desktop context (desktop.py) ----
@app.get("/api/desktop/context")
async def get_desktop_context(request: Request):
    _device(request)
    return {"text": await desktop.context_snapshot()}


@app.post("/api/desktop/screenshot")
async def take_desktop_screenshot(request: Request):
    _device(request)
    try:
        got = await desktop.capture_screen(HOME)
    except (ValueError, RuntimeError, OSError) as e:
        raise HTTPException(400, str(e))
    records.audit("screen_capture", got["path"], "auto", "auto")
    return {k: got[k] for k in ("path", "name", "size", "app", "title")}


# ---- remote unlock & auto-relock (remotelock.py) ----
@app.get("/api/remotelock")
async def get_remotelock(request: Request):
    _device(request)
    st = await remotelock.status()
    vault_ready = False
    if vault.unlocked:
        try:
            vault.named(remotelock.vault_item)
            vault_ready = True
        except VaultError:
            vault_ready = False
    return {**st, "vault_exists": vault.exists, "vault_unlocked": vault.unlocked, "vault_ready": vault_ready}


@app.put("/api/remotelock")
async def put_remotelock(body: dict, request: Request):
    dev = _device(request)
    if dev.get("kind") == "desktop" and hands.live:  # never let Alfred's own click change remote-unlock settings
        raise HTTPException(409, "Alfred is using this computer. Change this when he's done, or from your phone.")
    try:
        out = remotelock.update(body if isinstance(body, dict) else {})
    except RemoteLockError as e:
        raise HTTPException(400, str(e))
    records.audit("remotelock_settings", f"enabled={out['enabled']} auto_relock={out['auto_relock']} method={out['method']}", "normal", "ok")
    return out


@app.post("/api/remotelock/lock")
async def post_remotelock_lock(request: Request):
    _device(request)
    try:
        msg = await remotelock.lock()
    except (RemoteLockError, OSError) as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "message": msg}


# ---- live Watch & Point screen preview for phone/screens (hands.py) ----
@app.get("/api/hands/frame")
async def get_hands_frame(request: Request, screen: int = 1):
    _device(request)
    try:
        return await hands.latest_frame(screen=screen)
    except (HandsError, OSError):
        # Fallback to one-shot desktop screenshot when hands helper isn't active
        try:
            got = await desktop.capture_screen(HOME, display=screen)
            raw = Path(got["path"]).read_bytes()
            import base64
            return {"image": base64.b64encode(raw).decode("ascii"), "width": 1280, "height": 800,
                    "screen": screen, "screens": max(1, hands.screens), "state": hands.state, "at": time.time()}
        except Exception as e:
            raise HTTPException(400, str(e) or "Couldn't capture screen frame.")


@app.post("/api/hands/point")
async def post_hands_point(body: dict, request: Request):
    _device(request)
    try:
        rx = float(body.get("rx", 0.5))
        ry = float(body.get("ry", 0.5))
        scr = int(body.get("screen") or 1)
        note = str(body.get("note") or "")
        return hands.point_steer(rx, ry, screen=scr, note=note)
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))


# ---- cross-OS Continuity: Universal Clipboard & Instant File Drop (continuity.py) ----
@app.get("/api/continuity")
async def get_continuity(request: Request):
    _device(request)
    return continuity.view()


@app.get("/api/continuity/clipboard")
async def get_continuity_clipboard(request: Request):
    _device(request)
    try:
        return await continuity.clipboard_pull()
    except ContinuityError as e:
        raise HTTPException(400, str(e))


@app.post("/api/continuity/clipboard")
async def post_continuity_clipboard(body: dict, request: Request):
    dev = _device(request)
    try:
        return await continuity.clipboard_push(
            str(body.get("text") or ""), sender=dev.get("name") or "device", target=str(body.get("target") or ""),
        )
    except ContinuityError as e:
        raise HTTPException(400, str(e))


@app.post("/api/continuity/drop")
async def post_continuity_drop(request: Request):
    dev = _device(request)
    name = urllib.parse.unquote(request.headers.get("x-filename", "file"))
    note = urllib.parse.unquote(request.headers.get("x-note", ""))
    target = urllib.parse.unquote(request.headers.get("x-target", ""))
    data = await request.body()
    try:
        return await continuity.save_drop(name, data, sender=dev.get("name") or "device", note=note, target=target)
    except ContinuityError as e:
        raise HTTPException(400, str(e))


@app.get("/api/continuity/drop/{did}")
async def get_continuity_drop_file(did: str, request: Request):
    _device(request)
    try:
        p = continuity.drop_path(did)
    except ContinuityError as e:
        raise HTTPException(404, str(e))
    return FileResponse(p, media_type=mimetypes.guess_type(p.name)[0] or "application/octet-stream", filename=p.name)


@app.delete("/api/continuity/drop/{did}")
async def delete_continuity_drop(did: str, request: Request):
    _device(request)
    try:
        await continuity.delete_drop(did)
        return {"ok": True}
    except ContinuityError as e:
        raise HTTPException(404, str(e))


@app.post("/api/peer/continuity/receive")
async def peer_continuity_receive(body: dict, request: Request):
    """Another of this person's linked computers beams a clipboard or file drop here. Linked-computer keys only."""
    dev = _device(request, peer=True)
    try:
        return await continuity.receive_from_peer(body if isinstance(body, dict) else {}, dev.get("name") or "linked computer")
    except ContinuityError as e:
        raise HTTPException(400, str(e))


@app.get("/api/company")
async def get_company(request: Request):
    _device(request)
    return company.public()


# ---- Mattermost (mattermost.py) ----
async def _chat_do(coro):
    try:
        return await coro
    except (ChatError, ValueError, TypeError, KeyError) as e:
        raise HTTPException(400, str(e) if isinstance(e, ChatError) else "That didn't work.")


@app.get("/api/mattermost")
async def get_mattermost(request: Request):
    _device(request)
    return mattermost.view()


@app.post("/api/mattermost/upload")
async def mattermost_upload(request: Request, chat: str, name: str):
    _device(request)
    if int(request.headers.get("content-length") or 0) > 50 * 2**20:
        raise HTTPException(413, "Files up to 50 MB.")
    return {"id": await _chat_do(mattermost.upload(chat, name, await request.body()))}


@app.post("/api/mattermost/{what}")
async def do_mattermost(what: str, body: dict, request: Request):
    _device(request)
    text = lambda k: str(body.get(k) or "")  # noqa: E731
    if what == "connect":
        _vault_device(request)  # a password or token: this computer, or HTTPS
        return await _chat_do(mattermost.connect(text("url"), text("token"), text("login"), text("password"), text("code")))
    if what == "posts":
        return await _chat_do(mattermost.posts(text("id"), text("before")))
    if what == "send":
        return await _chat_do(mattermost.send(text("id"), text("text"), text("thread"), [str(f) for f in body.get("files") or []][:10]))
    if what == "seen":
        await _chat_do(mattermost.read(text("id")))
        return mattermost.view()
    if what == "people":
        return {"people": await _chat_do(mattermost.find_people(text("words")))}
    if what == "direct":
        return await _chat_do(mattermost.direct(text("id")))
    if what == "search":
        return {"posts": await _chat_do(mattermost.search(text("words")))}
    if what == "notify":
        return await _chat_do(asyncio.to_thread(mattermost.set_notify, text("notify")))
    if what == "disconnect":
        return await _chat_do(mattermost.disconnect())
    raise HTTPException(404, "Unknown action")


# ---- project maps and the day (atlas.py, coach.py) ----
@app.get("/api/atlas")
async def get_atlas(request: Request):
    _device(request)
    return await asyncio.to_thread(atlas.view)


@app.get("/api/atlas/p/{pid}")
async def get_atlas_project(pid: str, request: Request):
    _device(request)
    return await _board_do(atlas.look(pid))


@app.post("/api/atlas/{what}")
async def do_atlas(what: str, body: dict, request: Request):
    _device(request)
    pid, iid = str(body.get("project") or ""), str(body.get("id") or "")
    how = {"lang": str(body.get("lang") or "")}
    some = lambda *keys: {k: body[k] for k in keys if k in body}  # noqa: E731

    async def begin():
        return atlas.start(pid, what, **how)

    async def stop():
        atlas.stop(pid)
    do = {
        "add": lambda: atlas.add(str(body.get("folder") or ""), str(body.get("name") or ""), str(body.get("about") or "")),
        "change": lambda: atlas.change(pid, **some("name", "about", "goal", "state", "scout", "night", "limit", "topics", "pos", "tidy")),
        "part": lambda: atlas.part(pid, iid, **some("title", "what", "status", "link", "delete")),
        "idea": lambda: atlas.idea(pid, iid, **some("title", "why", "parent", "delete")),
        "task": lambda: atlas.to_task(pid, iid, str(body.get("what") or "")),
        "judge": lambda: atlas.judge(pid, iid, str(body.get("say") or ""), str(body.get("why") or "")),
        "prepare": lambda: atlas.prepare(pid, str(body.get("ask") or ""), body.get("tonight") is True, **how),
        "drop": lambda: atlas.drop(pid, iid), "remove": lambda: atlas.remove(pid), "read": begin, "scout": begin, "stop": stop}.get(what)
    if not do:
        raise HTTPException(404, "No such thing")
    r = await _board_do(do())
    if isinstance(r, Response):
        return r
    return {"id": r["id"] if isinstance(r, dict) and "id" in r else pid, "ok": True}


@app.get("/api/coach")
async def get_coach(request: Request):
    _device(request)
    for p in list(atlas.maps.values()):  # what moved lately
        await atlas.refresh(p, 1800)
    return coach.view()


@app.post("/api/coach/{what}")
async def do_coach(what: str, body: dict, request: Request):
    _device(request)
    iid = str(body.get("id") or "")
    do = {
        "plan": lambda: coach.plan(body.get("items") if isinstance(body.get("items"), list) else []),
        "add": lambda: coach.add_item(iid, str(body.get("title") or ""), str(body.get("why") or "")),
        "remove": lambda: coach.remove_item(iid),
        "promote": lambda: coach.promote(iid),
        "done": lambda: coach.done(iid, body.get("on") is not False),
        "focus": lambda: coach.start(iid, body.get("minutes") or 45),
        "extend": lambda: coach.extend(body.get("minutes") or 15),
        "pause": coach.pause,
        "finish_focus": lambda: coach.finish_focus(body.get("mark_done") is not False),
        "stop": coach.stop,
        "settle": lambda: coach.settle(iid, str(body.get("say") or "")),
        "review": lambda: coach.review(body.get("choices") if isinstance(body.get("choices"), dict) else {}),
        "settings": lambda: coach.settings(**{k: body[k] for k in ("on", "evening", "weekday") if k in body}),
    }.get(what)
    if not do:
        raise HTTPException(404, "No such thing")
    return await _board_do(do())


# ---- personal profile, sparks inbox & World R&D Radar (radar.py) ----
@app.get("/api/radar")
async def get_radar(request: Request):
    _device(request)
    return radar.view()


@app.post("/api/radar/{what}")
async def do_radar(what: str, body: dict, request: Request):
    _device(request)
    sid = str(body.get("id") or "")
    some = lambda *keys: {k: body[k] for k in keys if k in body}  # noqa: E731

    async def start_research():
        return radar.start_research(sid, tell=bool(body.get("tell")), lang=str(body.get("lang") or "English"))

    async def start_scan():
        return radar.start_scan(tell=bool(body.get("tell")), lang=str(body.get("lang") or "English"), focus_topic=str(body.get("topic") or ""))

    do = {
        "profile": lambda: radar.update_profile(**some("bio", "interests", "capabilities", "goals", "tools", "avoid", "style", "merge")),
        "settings": lambda: radar.update_settings(**some("auto_scan", "cadence", "auto_capture", "max_per_scan", "daily_limit")),
        "capture": lambda: radar.capture(
            title=str(body.get("title") or ""), raw=str(body.get("raw") or ""), origin=str(body.get("origin") or "you"),
            project=str(body.get("project") or ""), tags=body.get("tags"), fit_why=str(body.get("fit_why") or ""),
            against=str(body.get("against") or ""), effort=str(body.get("effort") or "medium"),
            url=str(body.get("url") or ""), source=str(body.get("source") or ""),
        ),
        "judge": lambda: radar.judge_spark(sid, str(body.get("say") or ""), str(body.get("why") or "")),
        "promote": lambda: radar.promote(sid, str(body.get("to") or ""), str(body.get("project") or "")),
        "research": start_research,
        "scan": start_scan,
    }.get(what)
    if not do:
        raise HTTPException(404, "No such thing")
    try:
        return await do()
    except (RadarError, ValueError, TypeError, KeyError) as e:
        raise HTTPException(400, str(e) or "That didn't work.")


# ---- unified local Recall & Personal Library (recall.py) ----
@app.get("/api/recall")
async def get_recall(request: Request, q: str = "", kind: str = "", since_days: int = 0, limit: int = 25):
    _device(request)
    if q.strip():
        res = await asyncio.to_thread(recall.search, q, kind, since_days, limit)
        stats = await asyncio.to_thread(recall.stats)
        return {"stats": stats, "results": res, "kinds": list(recall.view("", "")["kinds"])}
    return await asyncio.to_thread(recall.view, "", kind)


@app.get("/api/recall/item/{lid}")
async def get_recall_item(lid: str, request: Request):
    _device(request)
    try:
        return recall.get_item(lid)
    except RecallError as e:
        raise HTTPException(404, str(e))


@app.get("/api/recall/file/{lid}")
async def get_recall_file(lid: str, request: Request):
    _device(request)
    try:
        p = recall.file_path(lid)
    except RecallError as e:
        raise HTTPException(404, str(e))
    return FileResponse(p, media_type=mimetypes.guess_type(p.name)[0] or "application/octet-stream", filename=p.name)


@app.post("/api/recall/url")
async def post_recall_url(body: dict, request: Request):
    _device(request)
    try:
        return await recall.add_url(
            str(body.get("url") or ""), str(body.get("title") or ""),
            body.get("tags"), str(body.get("note") or ""), str(body.get("project") or ""),
        )
    except RecallError as e:
        raise HTTPException(400, str(e))


@app.post("/api/recall/note")
async def post_recall_note(body: dict, request: Request):
    _device(request)
    try:
        return await recall.add_note(
            str(body.get("title") or ""), str(body.get("content") or body.get("note") or ""),
            body.get("tags"), str(body.get("project") or ""),
        )
    except RecallError as e:
        raise HTTPException(400, str(e))


@app.post("/api/recall/upload")
async def post_recall_upload(request: Request):
    _device(request)
    name = urllib.parse.unquote(request.headers.get("x-filename", "item"))
    title = urllib.parse.unquote(request.headers.get("x-title", ""))
    tags = urllib.parse.unquote(request.headers.get("x-tags", ""))
    note = urllib.parse.unquote(request.headers.get("x-note", ""))
    project = urllib.parse.unquote(request.headers.get("x-project", ""))
    mime = request.headers.get("content-type", "")
    data = await request.body()
    try:
        return await recall.add_file(name, data, title=title, tags=tags, note=note, project=project, mime=mime)
    except RecallError as e:
        raise HTTPException(400, str(e))


@app.post("/api/recall/summarize")
async def post_recall_summarize(body: dict, request: Request):
    _device(request)
    try:
        return recall.start_summarize(
            str(body.get("id") or ""),
            extract_sparks=body.get("extract_sparks") is not False,
            tell=bool(body.get("tell")),
            lang=str(body.get("lang") or "English"),
        )
    except RecallError as e:
        raise HTTPException(400, str(e))


@app.post("/api/recall/sync")
async def post_recall_sync(request: Request):
    _device(request)
    return await asyncio.to_thread(recall.sync, True)


@app.delete("/api/recall/item/{lid}")
async def delete_recall_item(lid: str, request: Request):
    _device(request)
    try:
        await recall.delete_item(lid)
        return {"ok": True}
    except RecallError as e:
        raise HTTPException(404, str(e))


# ---- work channels: GitHub/GitLab PR & CI + IMAP Mail drafts (workhub.py) ----
@app.get("/api/workhub")
async def get_workhub(request: Request):
    _device(request)
    return workhub.view()


@app.put("/api/workhub/git")
async def put_workhub_git(body: dict, request: Request):
    if _device(request).get("kind") == "desktop" and hands.live:
        raise HTTPException(409, "Alfred is using this computer. Change this when he's done, or from your phone.")
    try:
        cfg = workhub.configure_git(body if isinstance(body, dict) else {})
        if cfg["git"]["enabled"]:
            await workhub.refresh_git(force=True)
        return workhub.view()
    except WorkHubError as e:
        raise HTTPException(400, str(e))


@app.put("/api/workhub/mail")
async def put_workhub_mail(body: dict, request: Request):
    if _device(request).get("kind") == "desktop" and hands.live:
        raise HTTPException(409, "Alfred is using this computer. Change this when he's done, or from your phone.")
    try:
        cfg = workhub.configure_mail(body if isinstance(body, dict) else {})
        if cfg["mail"]["enabled"]:
            await workhub.refresh_mail(force=True)
        return workhub.view()
    except WorkHubError as e:
        raise HTTPException(400, str(e))


@app.post("/api/workhub/refresh")
async def post_workhub_refresh(request: Request):
    _device(request)
    await asyncio.gather(workhub.refresh_git(force=True), workhub.refresh_mail(force=True))
    return workhub.view()


@app.get("/api/workhub/mail/{uid}")
async def get_workhub_mail_msg(uid: str, request: Request):
    _device(request)
    msg = next((x for x in (workhub.mail_cache.get("messages") or []) if str(x.get("uid")) == uid), None)
    if not msg:
        raise HTTPException(404, "Message not found in cache; refresh Mail first.")
    return msg


@app.post("/api/workhub/mail/draft")
async def post_workhub_mail_draft(body: dict, request: Request):
    _device(request)
    try:
        return await workhub.save_draft(
            str(body.get("to") or ""), str(body.get("subject") or ""),
            str(body.get("body") or ""), str(body.get("reply_to") or ""),
        )
    except WorkHubError as e:
        raise HTTPException(400, str(e))


# ---- Meeting & Voice-Memo Co-Pilot (meetings.py) ----
@app.get("/api/meetings")
async def get_meetings(request: Request):
    _device(request)
    return meetings.view()


@app.get("/api/meetings/{mid}")
async def get_meeting_item(mid: str, request: Request):
    _device(request)
    try:
        return meetings.public_item(meetings.one(mid), full=True)
    except MeetingError as e:
        raise HTTPException(404, str(e))


@app.post("/api/meetings/notes")
async def post_meeting_notes(body: dict, request: Request):
    _device(request)
    try:
        return await meetings.create_from_text(
            str(body.get("transcript") or body.get("notes") or ""),
            title=str(body.get("title") or ""),
            lang=str(body.get("lang") or "English"),
            analyze=body.get("analyze") is not False,
        )
    except MeetingError as e:
        raise HTTPException(400, str(e))


@app.post("/api/meetings/audio")
async def post_meeting_audio(request: Request):
    _device(request)
    title = urllib.parse.unquote(request.headers.get("x-title", ""))
    lang = urllib.parse.unquote(request.headers.get("x-lang", "English"))
    data = await request.body()
    try:
        return await meetings.create_from_audio(data, title=title, lang=lang, analyze=True)
    except MeetingError as e:
        raise HTTPException(400, str(e))


@app.post("/api/meetings/{mid}/analyze")
async def post_meeting_analyze(mid: str, body: dict, request: Request):
    _device(request)
    try:
        return meetings.start_analyze(mid, tell=bool(body.get("tell")), lang=str(body.get("lang") or ""))
    except MeetingError as e:
        raise HTTPException(400, str(e))


@app.post("/api/meetings/{mid}/promote")
async def post_meeting_promote(mid: str, body: dict, request: Request):
    _device(request)
    try:
        return await meetings.promote_action(
            mid, str(body.get("action_id") or ""), str(body.get("to") or "task"), str(body.get("when") or ""),
        )
    except MeetingError as e:
        raise HTTPException(400, str(e))


@app.post("/api/meetings/{mid}/spark")
async def post_meeting_spark(mid: str, body: dict, request: Request):
    _device(request)
    try:
        return await meetings.save_spark(mid, str(body.get("spark_id") or ""))
    except MeetingError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/meetings/{mid}")
async def delete_meeting_item(mid: str, request: Request):
    _device(request)
    try:
        await meetings.delete(mid)
        return {"ok": True}
    except MeetingError as e:
        raise HTTPException(404, str(e))


# ---- Night Shift Queue, Morning Newspaper & Workspace Modes (nightshift.py) ----
@app.get("/api/nightshift")
async def get_nightshift(request: Request):
    _device(request)
    return nightshift.view()


@app.get("/api/nightshift/newspaper")
async def get_nightshift_newspaper(request: Request):
    _device(request)
    return nightshift.newspaper()


@app.post("/api/nightshift/enqueue")
async def post_nightshift_enqueue(body: dict, request: Request):
    _device(request)
    try:
        return await nightshift.enqueue(
            str(body.get("kind") or "draft"), str(body.get("title") or ""),
            str(body.get("prompt") or ""), str(body.get("project") or ""), str(body.get("lang") or "English"),
        )
    except NightShiftError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/nightshift/job/{jid}")
async def delete_nightshift_job(jid: str, request: Request):
    _device(request)
    return await nightshift.remove_job(jid)


@app.post("/api/nightshift/run")
async def post_nightshift_run(request: Request):
    _device(request)
    try:
        return nightshift.start_run(manual=True)
    except NightShiftError as e:
        raise HTTPException(400, str(e))


@app.put("/api/nightshift/settings")
async def put_nightshift_settings(body: dict, request: Request):
    _device(request)
    return await nightshift.update_settings(body if isinstance(body, dict) else {})


@app.post("/api/modes")
async def post_mode(body: dict, request: Request):
    _device(request)
    try:
        row = nightshift.save_mode(body if isinstance(body, dict) else {})
        await broadcast({"type": "nightshift"})
        return row
    except NightShiftError as e:
        raise HTTPException(400, str(e))


@app.post("/api/modes/{mid}/activate")
async def post_mode_activate(mid: str, request: Request):
    _device(request)
    try:
        return await nightshift.activate_mode(mid)
    except NightShiftError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/modes/{mid}")
async def delete_mode(mid: str, request: Request):
    _device(request)
    try:
        return await nightshift.delete_mode(mid)
    except NightShiftError as e:
        raise HTTPException(400, str(e))


# ---- Media Studio (media.py) & Smart Model Autopilot / Offline Local LLM (autopilot.py) ----
@app.get("/api/media/status")
async def get_media_status(request: Request):
    _device(request)
    return media.status()


@app.post("/api/media/run")
async def post_media_run(body: dict, request: Request):
    _device(request)
    do = str(body.get("do") or "")
    path = str(body.get("path") or "")
    try:
        if do == "probe":
            return await media.probe(path)
        if do == "trim":
            return await media.trim(path, float(body.get("start") or 0), float(body.get("end") or 0))
        if do == "cut_silences":
            return await media.cut_silences(path, float(body.get("threshold_db") or -32), float(body.get("min_silence") or 0.6))
        if do == "subtitles":
            return await media.subtitles(path, burn=bool(body.get("burn")))
        if do == "compress":
            return await media.compress(path, str(body.get("preset") or "phone"))
        if do == "thumbnail":
            return await media.thumbnail(path, body.get("at_sec"))
        raise MediaError("Unknown media action.")
    except (MediaError, ValueError, OSError) as e:
        raise HTTPException(400, str(e))


@app.get("/api/autopilot")
async def get_autopilot(request: Request):
    _device(request)
    local = await autopilot.discover_local()
    return {**autopilot.view(), "local_runtimes": local}


@app.put("/api/autopilot")
async def put_autopilot(body: dict, request: Request):
    if _device(request).get("kind") == "desktop" and hands.live:
        raise HTTPException(409, "Alfred is using this computer. Change this when he's done, or from your phone.")
    try:
        return await autopilot.update(body if isinstance(body, dict) else {})
    except AutopilotError as e:
        raise HTTPException(400, str(e))


@app.post("/api/autopilot/attach")
async def post_autopilot_attach(body: dict, request: Request):
    if _device(request).get("kind") == "desktop" and hands.live:
        raise HTTPException(409, "Alfred is using this computer. Change this when he's done, or from your phone.")
    try:
        return await autopilot.attach_local(
            str(body.get("runtime") or "ollama"), str(body.get("model") or ""),
            str(body.get("name") or ""), body.get("offline_fallback") is not False,
        )
    except AutopilotError as e:
        raise HTTPException(400, str(e))


@app.get("/api/gate")
async def get_gate(request: Request, discover: bool = True):
    _device(request)
    await gate.refresh()
    return await asyncio.to_thread(gate.public, discover)


@app.put("/api/gate")
async def put_gate(body: dict, request: Request):
    if _device(request).get("kind") == "desktop" and hands.live:
        raise HTTPException(409, "Alfred is using this computer. Change this when he's done, or from your phone.")
    try:
        return await asyncio.to_thread(gate.configure, body if isinstance(body, dict) else {})
    except GateError as e:
        raise HTTPException(400, str(e))


@app.post("/api/gate/test")
async def test_gate(body: dict, request: Request):
    _device(request)
    try:
        return await asyncio.to_thread(gate.test_candidate, body if isinstance(body, dict) else {})
    except GateError as e:
        raise HTTPException(400, str(e))


# ---- the task board, with Jira (board.py) ----
@app.get("/api/board")
async def get_board(request: Request):
    _device(request)
    return board.view()


@app.get("/api/board/card")
async def get_board_card(request: Request, id: str):
    _device(request)
    return await _board_do(board.get(id))


async def _board_do(coro):
    try:
        return await coro
    except Choose as e:
        return JSONResponse({"detail": str(e), "options": e.options, "fields": e.fields}, 409)
    except (BoardError, ValueError, TypeError, KeyError) as e:
        raise HTTPException(400, str(e) or "That didn't work.")


@app.post("/api/board/{what}")
async def do_board(what: str, body: dict, request: Request):
    _device(request)
    cid = str(body.get("id") or "")
    if what == "connect":
        _vault_device(request)  # a token: this computer, or HTTPS
        await _board_do(board.connect(body.get("url"), body.get("token"), body.get("email") or ""))
        return board.view() if board.jira.on else JSONResponse({"detail": "Not connected."}, 400)
    if what == "add":
        return await _board_do(board.add(body.get("title"), **{k: body[k] for k in ("notes", "due", "priority", "labels", "checklist", "where", "project", "kind", "parent", "col", "fields") if k in body}))
    if what == "change":
        return await _board_do(board.change(cid, **{k: body.get(k) for k in ("to", "title", "notes", "due", "priority", "labels", "checklist", "comment", "log", "assign", "private", "fields")}))
    if what == "send":
        return await _board_do(board.send(cid, str(body.get("project") or ""), str(body.get("kind") or ""), body.get("fields")))
    if what == "find":
        return {"cards": await _board_do(board.find(body.get("query")))}
    if what == "places":
        return {"projects": await _board_do(board.where())} if not body.get("project") else {"kinds": await _board_do(board.kinds(body["project"]))}
    todo = {"delete": lambda: board.delete(cid), "refresh": board.refresh, "show": lambda: board.show(body.get("jql")), "disconnect": board.disconnect}.get(what)
    if not todo:
        raise HTTPException(404, "No such thing")
    r = await _board_do(todo())
    return r if isinstance(r, JSONResponse) else board.view()


# ---- the vault (vault.py) ----
def _vault_device(request: Request) -> None:
    """The master password and values travel only inside this computer, or over HTTPS."""
    dev = _device(request)
    if dev.get("kind") != "desktop" and request.url.scheme != "https":
        raise HTTPException(403, "Open the vault on the computer: this connection isn't encrypted.")


@app.get("/api/vault/bio-status")
async def get_vault_bio_status(request: Request):
    """Works on any paired device (even LAN HTTP): returns biometric enrollment state & ephemeral P-256 transport key."""
    dev = _device(request)
    return vault.bio_status(dev["id"])


@app.post("/api/vault/bio-enroll")
async def post_vault_bio_enroll(body: dict, request: Request):
    """Enroll this paired device's hardware-protected biometric key. Accepts ECDH-sealed envelope (works over LAN HTTP or HTTPS)."""
    dev = _device(request)
    if hands.acting:
        raise HTTPException(409, "Alfred is typing just now. Try again in a moment.")
    try:
        if isinstance(body.get("sealed"), dict):
            payload = vault.open_bio_envelope(dev["id"], body["sealed"])
        elif dev.get("kind") == "desktop" or request.url.scheme == "https":
            payload = body
        else:
            raise HTTPException(403, "Biometric enrollment over HTTP must be ECDH-sealed.")
        sess = vault.bio_enroll(
            dev["id"],
            dev.get("name") or dev.get("kind") or "Phone",
            str(payload.get("bio_key") or ""),
            password=str(payload.get("password") or ""),
            session=request.headers.get("x-vault") or "",
        )
        await vault._tell()
        out: dict[str, Any] = {"ok": True, "enrolled": True, "devices": vault.bio_devices()}
        if dev.get("kind") == "desktop" or request.url.scheme == "https":
            out["session"] = sess
        return out
    except Locked as e:
        raise HTTPException(423, str(e))
    except VaultError as e:
        raise HTTPException(400, str(e))


@app.post("/api/vault/bio-unlock")
async def post_vault_bio_unlock(body: dict, request: Request):
    """Unlock the vault from an enrolled phone using Fingerprint / Face ID. Works over HTTPS AND end-to-end sealed LAN HTTP."""
    dev = _device(request)
    if hands.acting:
        raise HTTPException(409, "Alfred is typing just now. Try again in a moment.")
    try:
        if isinstance(body.get("sealed"), dict):
            payload = vault.open_bio_envelope(dev["id"], body["sealed"])
        elif dev.get("kind") == "desktop" or request.url.scheme == "https":
            payload = body
        else:
            raise HTTPException(403, "Biometric unlock over HTTP must be ECDH-sealed.")
        sess = vault.bio_unlock(dev["id"], str(payload.get("bio_key") or ""))
        await vault._tell()
        out: dict[str, Any] = {"ok": True, "unlocked": True}
        if dev.get("kind") == "desktop" or request.url.scheme == "https":
            out["session"] = sess
        return out
    except VaultError as e:
        raise HTTPException(400, str(e))


@app.post("/api/vault/bio-revoke")
async def post_vault_bio_revoke(body: dict, request: Request):
    """Revoke biometric unlock for this device (or any device from desktop with an active vault session)."""
    dev = _device(request)
    target = str((body or {}).get("device_id") or "").strip() or dev["id"]
    if target != dev["id"]:
        _vault_device(request)
        vault.check(request.headers.get("x-vault"))
    removed = vault.bio_revoke(target)
    return {"ok": True, "removed": removed, "devices": vault.bio_devices()}


@app.get("/api/vault")
async def get_vault(request: Request):
    _vault_device(request)
    v = vault.public()
    try:
        vault.check(request.headers.get("x-vault"))
    except Locked:  # open for Alfred, perhaps, but this window wasn't given the master password
        return {"exists": v["exists"], "unlocked": v["unlocked"], "session": False, "need": v["need"]}
    return v | {"session": True, "ops": ops.public(), "people": [{"pid": p["pid"], "name": p["name"], "vault": bool(p.get("vault"))}
                                            for p in crew.people.values() if p["state"] == "friend"]}


@app.post("/api/vault/{what}")
async def do_vault(what: str, body: dict, request: Request):
    _vault_device(request)
    text = lambda k: str(body.get(k) or "")  # noqa: E731
    try:
        if what in ("create", "unlock", "master"):
            if hands.acting:  # his keys and the person's would mix
                raise HTTPException(409, "Alfred is typing just now. Try again in a moment.")
            if what == "create":
                got = vault.create(text("password"))
                crew.ping()  # teammates learn they can send secrets here
            elif what == "unlock":
                got = {"session": vault.unlock(text("password"), bool(body.get("recovery")))}
            else:
                got = {"session": vault.new_master(text("password"), text("master"), bool(body.get("recovery")))}
            await vault._tell()
            return got
        if what == "generate":
            return {"value": generate(int(body.get("length") or 24), body.get("symbols", True) is not False)}
        if what == "lock":
            vault.lock()
            await vault._tell()
            return {"ok": True}
        vault.check(request.headers.get("x-vault"))
        if what == "reveal":
            if hands.live:  # he'd see it on the screen
                raise HTTPException(409, "Not while Alfred is using the computer.")
            return {"value": vault.reveal(text("id"), text("field"), int(body.get("version") or 0), why="Copied" if body.get("copy") else "Shown")}
        if what == "save":
            return vault.save(body)
        if what == "restore":
            return vault.restore(text("id"), text("field"), int(body.get("version") or 0))
        if what == "delete":
            vault.delete(text("id"), bool(body.get("forever")))
        elif what == "undelete":
            vault.undelete(text("id"))
        elif what == "ops-connect":
            if _device(request).get("kind") != "desktop":
                raise HTTPException(403, "Connect it on the computer: the sign-in page opens there.")
            return await ops.connect(text("url"))
        elif what == "ops-disconnect":
            await ops.disconnect()
        elif what == "ops-use":
            ops.set_use(text("use"))
        elif what == "ops-list":
            return {"items": await ops.rows(bool(body.get("force")))}
        elif what == "ops-item":
            return await ops.item(text("id"))
        elif what == "ops-reveal":
            if hands.live:
                raise HTTPException(409, "Not while Alfred is using the computer.")
            return {"value": await ops.value(text("id"), text("field"), "Copied in Alfred" if body.get("copy") else "Shown in Alfred", reason=text("reason"))}
        elif what == "settings":
            vault.set_lock(int(body.get("lock") or 0))
        elif what == "answer":
            vault.answer(text("id"), bool(body.get("keep")), text("folder"))
        elif what == "share":
            await _crew_do(crew.send_secret(text("id"), text("pid")))
        else:
            raise HTTPException(404, "No such thing")
        return {"ok": True}
    except Locked as e:
        raise HTTPException(423, str(e))
    except (VaultError, TypeError, ValueError, KeyError) as e:
        raise HTTPException(400, str(e) or "That didn't work.")


# ---- event-driven automations / triggers (triggers.py) ----
def _check_trigger_perm(dev: dict, body: dict, existing: dict | None = None) -> None:
    kind = str(body.get("kind", (existing or {}).get("kind", ""))).strip().lower()
    cmd = str(body.get("command", (existing or {}).get("command", ""))).strip()
    if kind == "command" and cmd and not is_read_only_command(cmd) and dev.get("kind") != "desktop":
        raise HTTPException(403, "Only this computer can save a mutating command automation")


@app.get("/api/triggers")
async def get_triggers(request: Request):
    dev = _device(request)
    return triggers.public() | {"editable": dev.get("kind") == "desktop"}


@app.post("/api/triggers")
async def add_trigger(body: dict, request: Request):
    dev = _device(request)
    _check_trigger_perm(dev, body)
    try:
        return await triggers.add(body)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.put("/api/triggers/{tid}")
async def update_trigger(tid: str, body: dict, request: Request):
    dev = _device(request)
    existing = triggers.items.get(tid)
    if not existing:
        raise HTTPException(404, "No such automation.")
    _check_trigger_perm(dev, body, existing)
    try:
        return await triggers.update(tid, body)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/triggers/{tid}/toggle")
async def toggle_trigger(tid: str, body: dict, request: Request):
    _device(request)
    try:
        return await triggers.toggle(tid, bool(body.get("enabled")))
    except KeyError:
        raise HTTPException(404, "No such automation.")


@app.post("/api/triggers/{tid}/run")
async def run_trigger_now(tid: str, request: Request):
    _device(request)
    try:
        return await triggers.check_one(tid, force=True)
    except KeyError:
        raise HTTPException(404, "No such automation.")


@app.post("/api/triggers/{tid}/delete")
async def delete_trigger(tid: str, request: Request):
    _device(request)
    try:
        await triggers.delete(tid)
    except KeyError:
        raise HTTPException(404, "No such automation.")
    return {"ok": True}


# ---- safety undo snapshots (undo.py) ----
@app.get("/api/undo")
async def list_undo(request: Request):
    _device(request)
    return {"items": undo_stack.listing(25)}


@app.post("/api/undo/{eid}")
async def apply_undo(eid: str, request: Request):
    dev = _device(request)
    try:
        res = undo_stack.undo(eid)
    except KeyError:
        raise HTTPException(404, "No such snapshot.")
    except ValueError as e:
        raise HTTPException(400, str(e))
    records.audit("undo", res["entry"]["path"], "normal", "allowed", dev["name"])
    return res


# ---- calendar & focus mode (calendar_sync.py) ----
@app.get("/api/calendar")
async def get_calendar(request: Request, force: bool = False):
    _device(request)
    return await calendar_hub.public(force=force)


@app.post("/api/calendar/feeds")
async def add_calendar_feed(body: dict, request: Request):
    _device(request)
    try:
        feed = calendar_hub.add_feed(str(body.get("name") or ""), str(body.get("url") or ""))
    except ValueError as e:
        raise HTTPException(400, str(e))
    await calendar_hub.refresh(days=7, force=True)
    return feed


@app.post("/api/calendar/feeds/{fid}/delete")
async def delete_calendar_feed(fid: str, request: Request):
    _device(request)
    try:
        calendar_hub.remove_feed(fid)
    except KeyError:
        raise HTTPException(404, "No such calendar feed.")
    return {"ok": True}


@app.post("/api/calendar/macos")
async def set_calendar_macos(body: dict, request: Request):
    _device(request)
    calendar_hub.set_macos(bool(body.get("enabled")))
    await calendar_hub.refresh(days=7, force=True)
    return {"use_macos": calendar_hub.use_macos}


@app.post("/api/calendar/focus")
async def set_focus_mode(body: dict, request: Request):
    _device(request)
    return await _set_focus(int(body.get("minutes") or 0), str(body.get("reason") or ""), bool(body.get("clear")))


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


# ---- reminders: plain alarms, rung by the core itself, synced with linked computers ----
def _rem_view() -> dict:
    return {"computer": reminders.me, "tz": reminders.tz, "items": reminders.listing(), "peers": peers.public(),
            "computers": reminders.computers(),
            "rev": f"{reminders.me['id']}:{reminders_rev}", "now": time.time()}


def _rem_call(fn):
    async def run(*a):
        try:
            return await fn(*a)
        except KeyError:
            raise HTTPException(404, "No such reminder (it may have been deleted on another computer)")
        except (ValueError, TypeError) as e:
            raise HTTPException(400, str(e))
    return run


@app.get("/api/reminders")
async def list_reminders(request: Request):
    _device(request)
    return _rem_view()


@app.post("/api/reminders")
async def add_reminder(body: dict, request: Request):
    _device(request)
    r = await _rem_call(reminders.add)(body.get("text"), body.get("at"), body.get("repeat"), body.get("tz"), body.get("where"))
    return reminders.public(r)


@app.put("/api/reminders/{rid}")
async def edit_reminder(rid: str, body: dict, request: Request):
    _device(request)
    fields = {k: body[k] for k in ("text", "at", "repeat", "paused", "done", "tz", "where") if k in body}
    return reminders.public(await _rem_call(reminders.update)(rid, fields))


@app.post("/api/reminders/{rid}/done")
async def reminder_done(rid: str, request: Request, body: dict | None = None):
    _device(request)
    occ = (body or {}).get("occurrence")
    r = reminders.public(await _rem_call(reminders.done)(rid, float(occ) if occ else None))
    await crew.rang_done(rid)
    return r


@app.post("/api/reminders/{rid}/snooze")
async def reminder_snooze(rid: str, request: Request, body: dict | None = None):
    _device(request)
    return reminders.public(await _rem_call(reminders.snooze)(rid, (body or {}).get("minutes") or 10))


@app.post("/api/reminders/{rid}/delete")
async def reminder_delete(rid: str, request: Request):
    _device(request)
    await _rem_call(reminders.delete)(rid)
    return {"ok": True}


@app.post("/api/reminders/sync")
async def reminders_sync(body: dict, request: Request):
    """Another linked computer brings its list and takes ours. Linked-computer keys only."""
    dev = _device(request, peer=True)
    them = (body or {}).get("from") or {}
    if them.get("id") != dev.get("peer"):
        raise HTTPException(403, "That key belongs to another computer")
    await reminders.take(body)
    return reminders.wire()


@app.get("/api/peers")
async def list_peers(request: Request):
    _device(request)
    return {"computer": reminders.me, "peers": peers.public()}


@app.post("/api/peers/invite")
async def peer_invite(request: Request):
    """A one-time code another computer can use to link with this one (5 minutes)."""
    _device(request)
    return {"code": auth.new_code("computer"), "computer": reminders.me, "addresses": _addresses(), "ttl": 300}


@app.post("/api/peers/link")
async def peer_link(body: dict, request: Request):
    """Link this computer with another: {url, code} where code came from the other's /api/peers/invite."""
    _device(request)
    try:
        p = await peers.link(str(body.get("url", "")), str(body.get("code", "")))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(502, f"Couldn't link: {e}")
    await broadcast({"type": "reminders", "items": reminders.listing(), "rev": reminders_rev})
    return p


@app.post("/api/peers/accept")
async def peer_accept(body: dict, request: Request):
    """The other half of linking: no key yet, the one-time code is the proof."""
    if request.client and request.client.host == RELAY_HOST:  # linking needs the other computer's real address
        raise HTTPException(403, "Link computers on the same network")
    if auth.locked_out:
        raise HTTPException(429, "Too many tries")
    await asyncio.sleep(0.4)
    try:
        return peers.accept(body or {}, request.client.host if request.client else None)
    except PermissionError:
        raise HTTPException(429 if auth.locked_out else 403, "Code not valid")
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))


@app.post("/api/peers/{pid}/remove")
async def peer_remove(pid: str, request: Request):
    _device(request)
    if not await peers.forget(pid):
        raise HTTPException(404, "Not linked with that computer")
    return {"ok": True}


@app.post("/api/peers/forget")
async def peer_forget(body: dict, request: Request):
    """A linked computer unlinked us: drop it too."""
    dev = _device(request, peer=True)
    await peers.forget(dev.get("peer", ""), tell=False)
    return {"ok": True}


# ---- the crew: teammates' Alfreds (crew.py) ----
async def _body(request: Request, most: int) -> bytes:
    """The request's body, never more than `most` bytes of it in memory."""
    got = bytearray()
    async for part in request.stream():
        got += part
        if len(got) > most:
            raise HTTPException(413, "Too large")
    return bytes(got)


@app.post("/api/crew/inbox")
async def crew_inbox(request: Request):
    """A teammate's sealed envelope. No key: only someone in the crew (or holding our invitation) can write one that opens."""
    raw = await _body(request, MAX_ENVELOPE)
    try:
        return {"ack": await crew.receive(json.loads(raw), "direct")}
    except (BadEnvelope, ValueError):
        raise HTTPException(400, "Not for this Alfred")


@app.get("/api/crew/blob/{fid}")
async def crew_blob(fid: str):
    """A sealed file for a teammate, by its unguessable id; the key to open it travelled in the message."""
    path = crew.blob(fid)
    if not path:
        raise HTTPException(404, "No such file")
    return FileResponse(path, media_type="application/octet-stream")


@app.post("/api/crew/own")
async def crew_own(body: dict, request: Request):
    """Another of this person's own linked computers copies the crew. Linked-computer keys only."""
    _device(request, peer=True)
    try:
        body = body or {}
        took = {"took": await crew.own_job(body["job"])} if isinstance(body.get("job"), dict) and crew.id and body.get("pid") == crew.id.pid else {}
        return crew.own_answer(body) | took
    except (ValueError, TypeError, KeyError, PermissionError):
        raise HTTPException(400, "Not a crew request")


async def _crew_do(coro):
    try:
        return await coro
    except KeyError:
        raise HTTPException(404, "That's not there any more")
    except PermissionError as e:
        raise HTTPException(403, str(e))
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(502, str(e))


@app.get("/api/crew")
async def crew_view(request: Request):
    _device(request)
    return crew.view()


@app.post("/api/crew/name")
async def crew_name(body: dict, request: Request):
    _device(request)
    await _crew_do(crew.rename(body.get("name")))
    return crew.view()


@app.post("/api/crew/presence")
async def crew_presence(body: dict, request: Request):
    _device(request)
    return await _crew_do(crew.set_presence(body.get("mode") or "available", body.get("note") or "", int(body.get("minutes") or 0)))


@app.post("/api/crew/invite")
async def crew_invite(request: Request):
    _device(request)
    raw = await request.body()
    body = json.loads(raw) if raw.strip() else {}
    inv = await _crew_do(crew.invite(
        squad=str(body.get("squad") or ""),
        rooms=body.get("rooms") or None,
        lists=body.get("lists") or None,
        uses=int(body.get("uses") or 1),
    ))
    return inv | {"qr": _qr(inv["link"])}


@app.post("/api/crew/look")
async def crew_look(body: dict, request: Request):
    _device(request)
    try:
        return {k: v for k, v in crew.look(body.get("link")).items() if not k.startswith("_")}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/crew/join")
async def crew_join(body: dict, request: Request):
    _device(request)
    return await _crew_do(crew.join(body.get("link")))


@app.get("/api/crew/people/{pid}/messages")
async def crew_messages(pid: str, request: Request):
    _device(request)
    try:
        return {"items": [{k: v for k, v in m.items() if k != "file"} | ({"file": {k: v for k, v in m["file"].items() if k != "key"}} if m.get("file") else {})
                          for m in crew.messages(pid)[-300:]]}
    except KeyError:
        raise HTTPException(404, "They aren't in your crew")


@app.post("/api/crew/people/{pid}/file")
async def crew_send_file(pid: str, request: Request):
    from urllib.parse import unquote
    _device(request)
    data = await _body(request, MAX_FILE)
    name = unquote(request.headers.get("x-filename", "file"))
    m = await _crew_do(crew.send_file(pid, data, name, mimetypes.guess_type(name)[0] or "application/octet-stream"))
    return {"id": m["id"]}


@app.post("/api/crew/people/{pid}/{what}")
async def crew_person(pid: str, what: str, body: dict, request: Request):
    _device(request)
    do = {"say": lambda: crew.say(pid, body.get("text")), "read": lambda: crew.read(pid), "accept": lambda: crew.accept(pid),
          "trust": lambda: crew.trust(pid, body.get("auto"), body.get("jobs")), "remove": lambda: crew.remove(pid)}.get(what)
    if not do:
        raise HTTPException(404, "No such thing")
    await _crew_do(do())
    return {"ok": True}


@app.post("/api/crew/items")
async def crew_add(body: dict, request: Request):
    _device(request)
    return await _crew_do(crew.add(body.get("title"), "reminder" if body.get("kind") == "reminder" else "task", body.get("who"), body.get("due"),
                                   body.get("notes") or "", body.get("checklist"), body.get("list"), body.get("tz"), bool(body.get("job"))))


# ---- follow-ups, questions, second keys, on call, missions (crewkit.py) ----
@app.post("/api/crew/kit/{what}")
async def crew_kit(what: str, body: dict, request: Request):
    _device(request)
    return {"ok": True, "got": await _crew_do(kit.do(what, body or {}))}


# ---- a task done by both Alfreds (crewjobs.py) ----
@app.get("/api/crew/jobs")
async def crew_job_choices(request: Request):
    _device(request)
    models = []
    try:
        cat = await _team_catalog(False)
        for a in cat:
            for m in (a.get("models") or [])[:12]:
                models.append({"account": a["account"], "account_label": a["label"], "engine": a["engine"],
                               "model": m["id"], "label": m["label"], "efforts": m.get("efforts") or []})
    except Exception:  # noqa: BLE001
        pass
    return {"projects": _project_names(), "brain": butler.engine_label, "asks_out": butler.engine not in ("claude", "api"),
            "models": models}


@app.get("/api/crew/jobs/{iid}")
async def crew_job_view(iid: str, request: Request):
    _device(request)
    if iid not in crew_jobs.jobs:
        raise HTTPException(404, "Alfred isn't on that one")
    return crew_jobs.view(iid)


@app.post("/api/crew/jobs/{iid}/{what}")
async def crew_job_do(iid: str, what: str, body: dict, request: Request):
    _device(request)
    do = {"start": lambda: crew_jobs.start(iid, str(body.get("folder") or ""), body.get("text") or "",
                                           folders=body.get("folders"), caps=body.get("caps"),
                                           worker=body.get("worker"), review=bool(body.get("review"))),
          "say": lambda: crew_jobs.say(iid, body.get("text")),
          "approve": lambda: crew_jobs.approve(iid, body.get("text")),
          "stop": lambda: crew_jobs.stop(iid)}.get(what)
    if not do:
        raise HTTPException(404, "No such thing")
    return await _crew_do(do())


@app.post("/api/crew/items/{iid}/{act}")
async def crew_act(iid: str, act: str, body: dict, request: Request):
    _device(request)
    return await _crew_do(crew.act(iid, act, **{k: body[k] for k in ("why", "due", "text", "item", "done", "fields") if k in body}))


@app.post("/api/crew/lists")
async def crew_list_new(body: dict, request: Request):
    _device(request)
    return await _crew_do(crew.make_list(body.get("name"), body.get("members") or []))


@app.post("/api/crew/lists/{lid}")
async def crew_list_change(lid: str, body: dict, request: Request):
    _device(request)
    await _crew_do(crew.change_list(lid, body.get("name"), body.get("members"), bool(body.get("delete"))))
    return {"ok": True}


# ---- crew group channels, war rooms & shared runbooks ----
@app.post("/api/crew/rooms")
async def crew_room_new(body: dict, request: Request):
    _device(request)
    rm = await _crew_do(crew.make_room(body.get("name"), body.get("members") or [], body.get("topic") or "",
                                       body.get("kind") or "channel", body.get("alarm") or ""))
    if body.get("opening"):
        await _crew_do(crew.room_say(rm["id"], str(body["opening"])))
    return rm


@app.post("/api/crew/rooms/{rid}")
async def crew_room_change(rid: str, body: dict, request: Request):
    _device(request)
    await _crew_do(crew.change_room(rid, body.get("name"), body.get("members"), body.get("topic"), bool(body.get("delete"))))
    return {"ok": True}


@app.get("/api/crew/rooms/{rid}/messages")
async def crew_room_messages(rid: str, request: Request):
    _device(request)
    try:
        return {"items": crew.room_messages(rid)[-300:]}
    except (KeyError, ValueError):
        raise HTTPException(404, "No such channel")


@app.post("/api/crew/rooms/{rid}/say")
async def crew_room_say(rid: str, body: dict, request: Request):
    _device(request)
    return await _crew_do(crew.room_say(rid, body.get("text")))


@app.post("/api/crew/rooms/{rid}/read")
async def crew_room_read(rid: str, request: Request):
    _device(request)
    await _crew_do(crew.read_room(rid))
    return {"ok": True}


@app.post("/api/crew/skills")
async def crew_skill_share(body: dict, request: Request):
    _device(request)
    name, desc, guide = body.get("name"), body.get("description") or "", body.get("guide") or ""
    if body.get("from_skill") and not guide:
        all_sk = skills.everything(HOME)
        key = str(body["from_skill"])
        if key not in all_sk:
            raise HTTPException(404, "No such local skill")
        name = name or key
        desc = desc or all_sk[key][0]
        guide = all_sk[key][1]
    return await _crew_do(crew.share_skill(name, desc, guide, body.get("members") or []))


@app.post("/api/crew/skills/{sid}/accept")
async def crew_skill_accept(sid: str, request: Request):
    _device(request)
    return await _crew_do(crew.accept_skill(sid))


@app.post("/api/crew/skills/{sid}/remove")
async def crew_skill_remove(sid: str, request: Request):
    _device(request)
    await _crew_do(crew.remove_skill(sid))
    return {"ok": True}


# ---- other Alfreds: tasks handed between linked computers ----
def _task_call(fn):
    async def run(*a):
        try:
            return await fn(*a)
        except KeyError:
            raise HTTPException(404, "No such task")
        except PermissionError as e:
            raise HTTPException(403, str(e))
        except ValueError as e:
            raise HTTPException(400, str(e))
        except RuntimeError as e:
            raise HTTPException(502, str(e))
    return run


@app.get("/api/agents")
async def agents_view(request: Request):
    _device(request)
    return {"me": _agent_info(), "peers": await agents.peers_info(), "tasks": agents.list()}


@app.get("/api/team")
async def team_list(request: Request):
    _device(request)
    return {"items": teams.list(), "projects": _project_names()}


@app.get("/api/team/models")
async def team_models(request: Request, force: int = 0):
    """Every account with its models and efforts, to choose the planner and each step's worker from."""
    _device(request)
    return {"accounts": await _team_catalog(bool(force)), "active": {"account": butler.accounts.active(), **butler.accounts.brain()}}


@app.post("/api/team")
async def team_new(body: dict, request: Request):
    """{goal, project?, planner: {account, model, effort}}: plan it. Nothing runs before /start."""
    _device(request)
    return await _task_call(teams.create)(body.get("goal"), body.get("project"), body.get("planner"))


@app.get("/api/team/{tid}")
async def team_view(tid: str, request: Request):
    _device(request)
    try:
        return teams.view(tid)
    except KeyError:
        raise HTTPException(404, "No such task")


@app.put("/api/team/{tid}/plan")
async def team_edit(tid: str, body: dict, request: Request):
    _device(request)
    return await _task_call(teams.edit)(tid, body.get("steps"))


@app.post("/api/team/{tid}/{act}")
async def team_act(tid: str, act: str, request: Request):
    """replan {text} | start | stop | delete"""
    _device(request)
    if act == "replan":
        return await _task_call(teams.replan)(tid, (await request.json()).get("text"))
    fn = {"start": teams.start, "stop": teams.stop, "delete": teams.delete}.get(act)
    if not fn:
        raise HTTPException(404, "No such action")
    return await _task_call(fn)(tid) or {"ok": True}


@app.get("/api/team/{tid}/steps/{sid}/log")
async def team_log(tid: str, sid: str, request: Request, since: int = 0):
    _device(request)
    try:
        return {"log": await asyncio.to_thread(teams.log, tid, sid, since)}
    except KeyError:
        raise HTTPException(404, "No such step")


@app.post("/api/team/{tid}/steps/{sid}/{act}")
async def team_step_act(tid: str, sid: str, act: str, body: dict, request: Request):
    """say {text} | stop | skip | retry {worker?} | assign {worker}"""
    _device(request)
    if act == "say":
        return await _task_call(teams.message)(tid, sid, body.get("text"))
    if act in ("retry", "assign"):
        return await _task_call(getattr(teams, act))(tid, sid, body.get("worker"))
    fn = {"stop": teams.stop_step, "skip": teams.skip}.get(act)
    if not fn:
        raise HTTPException(404, "No such action")
    return await _task_call(fn)(tid, sid)


@app.get("/api/agents/tasks/{tid}")
async def agent_task_view(tid: str, request: Request, since: int = 0):
    _device(request)
    try:
        return agents.view(tid, since)
    except KeyError:
        raise HTTPException(404, "No such task")


@app.post("/api/agents/tasks")
async def agent_task_new(body: dict, request: Request):
    """The person hands a task to another computer's Alfred straight from the app."""
    _device(request)
    t = await _task_call(agents.send)(str(body.get("to", "")), str(body.get("task", "")), str(body.get("title", "")), False)
    return agents.view(t["id"])


@app.post("/api/agents/tasks/{tid}/say")
async def agent_task_say(tid: str, body: dict, request: Request):
    dev = _device(request)
    await _task_call(agents.message)(tid, str(body.get("text", "")), dev["name"])
    return {"ok": True}


@app.post("/api/agents/tasks/{tid}/stop")
async def agent_task_stop(tid: str, request: Request):
    _device(request)
    await _task_call(agents.stop)(tid)
    return {"ok": True}


@app.post("/api/agents/tasks/{tid}/approve")
async def agent_task_approve(tid: str, body: dict, request: Request):
    """Go-ahead for a step of a task, from this computer's screen; relayed if the task runs elsewhere."""
    dev = _device(request)
    await _task_call(agents.relay_approval)(tid, str(body.get("id", "")), bool(body.get("allow")), dev["name"])
    return {"ok": True}


# (linked computers' keys only)
def _peer_task(tid: str, dev: dict) -> dict:
    t = agents.tasks.get(tid)
    if not t or t["from"]["id"] != dev.get("peer") or t["to"]["id"] != reminders.me["id"]:
        raise HTTPException(404, "No such task")
    return t


@app.get("/api/peer/info")
async def peer_info(request: Request):
    _device(request, peer=True)
    return _agent_info()


@app.post("/api/peer/tasks")
async def peer_task_new(body: dict, request: Request):
    dev = _device(request, peer=True)
    return await _task_call(agents.receive)(body or {}, dev.get("peer", ""))


@app.get("/api/peer/tasks/{tid}")
async def peer_task_view(tid: str, request: Request, since: int = 0):
    dev = _device(request, peer=True)
    _peer_task(tid, dev)
    return agents.view(tid, since)


@app.post("/api/peer/tasks/{tid}/say")
async def peer_task_say(tid: str, body: dict, request: Request):
    dev = _device(request, peer=True)
    t = _peer_task(tid, dev)
    by = f"{str(body.get('by') or 'someone')[:40]} via {t['from']['name']}"
    await _task_call(agents.message)(tid, str(body.get("text", "")), by)
    return {"ok": True}


@app.post("/api/peer/tasks/{tid}/stop")
async def peer_task_stop(tid: str, request: Request):
    dev = _device(request, peer=True)
    _peer_task(tid, dev)
    await _task_call(agents.stop)(tid)
    return {"ok": True}


@app.post("/api/peer/tasks/{tid}/approve")
async def peer_task_approve(tid: str, body: dict, request: Request):
    """A go-ahead relayed from the other computer's screen. Normal-risk steps only: a high-risk one
    needs a device paired with this computer (the phone, press-and-hold)."""
    dev = _device(request, peer=True)
    t = _peer_task(tid, dev)
    aid = str(body.get("id", ""))
    risk = agents.approval_risk(tid, aid)
    if risk is None:
        raise HTTPException(404, "That step isn't waiting any more")
    if risk == "high" and body.get("allow"):
        raise HTTPException(403, "High-risk steps need your phone: open Alfred on it and hold to run")
    agents.answer(aid, bool(body.get("allow")), f"{str(body.get('by') or 'someone')[:40]} via {t['from']['name']}")
    return {"ok": True}


@app.get("/api/peer/files/{tid}/{fid}")
async def peer_task_file(tid: str, fid: str, request: Request):
    dev = _device(request, peer=True)
    t = _peer_task(tid, dev)
    if not any(e["ev"].get("type") == "file" and e["ev"].get("id") == fid for e in t["log"]):
        raise HTTPException(404, "Not a file from this task")
    path = butler.outbox_file(fid)
    if not path:
        raise HTTPException(404, "That file is no longer available")
    return FileResponse(path, media_type=mimetypes.guess_type(path.name)[0] or "application/octet-stream", filename=path.name)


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
    return {"path": str(path), "file": path.name, "name": name, "size": len(data)}


_ATTACHED = "Have a look at what I've attached and tell me what matters."  # a prompt that is only attachments


@app.get("/api/uploads/{name}")
async def upload_file(name: str, request: Request):
    """An attachment sent with a prompt, for its thumbnail in the conversation (paired screens only)."""
    _device(request)
    found = attach.resolve([name], butler.uploads)
    if not found or "/" in name:
        raise HTTPException(404, "That file is no longer available")
    a = found[0]
    return FileResponse(a.path, media_type=a.mime, headers={"Cache-Control": "private, max-age=86400"})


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
        raise HTTPException(503, "No local speech engine is installed")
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
        raise HTTPException(503, f"No voice available for {lang}")
    audio = await voice.speak(text, lang)
    return Response(audio, media_type="audio/wav", headers={"Cache-Control": "no-store"})


@app.get("/api/files/{fid}")
async def sent_file(fid: str, request: Request):
    """A file Alfred sent with send_to_phone. Any paired device may fetch it."""
    _device(request)
    if "~" in fid:  # "<task>~<file>": a file a task on another computer sent, fetched from there
        tid, _, inner = fid.partition("~")
        try:
            got = await agents.fetch_file(tid, inner)
        except KeyError:
            got = None
        if not got:
            raise HTTPException(404, "That file is no longer available")
        return Response(got[0], media_type=got[1], headers={"Cache-Control": "private, no-store"})
    if fid.startswith("mm-"):  # a file in a Mattermost message
        data, name = await _chat_do(mattermost.file(fid[3:]))
        return Response(data, media_type="application/octet-stream", headers={"Cache-Control": "private, no-store", "Content-Disposition": f"attachment; filename*=UTF-8''{urllib.parse.quote(name)}"})
    path = butler.outbox_file(fid)
    if not path and (pid := crew.file_from(fid)):  # a teammate's file, by its message: opened here, fetched if need be
        path, f = await _crew_do(crew.fetch(pid, fid))
        return FileResponse(path, media_type="application/octet-stream", filename=f["name"], headers={"Cache-Control": "private, no-store"})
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
    return {"seq": seq, "events": [e for e in feed if e["seq"] > since], "pending": [ev for _, ev in butler.pending.values()] + agents.pending() + teams.pending() + crew_jobs.pending() + kit.pending(),
            "reminders_rev": f"{reminders.me['id']}:{reminders_rev}", "focus": calendar_hub.focus_state()}


@app.post("/api/approve")
async def approve(body: dict, request: Request):
    dev = _device(request)
    aid, allow = str(body.get("id")), bool(body.get("allow"))
    if allow and hands.acting and dev.get("kind") == "desktop":  # it could be Alfred's own click
        raise HTTPException(409, "Alfred is using the mouse just now. Try again in a second.")
    butler.answer(aid, allow, dev["name"]) or agents.answer(aid, allow, dev["name"]) or teams.answer(aid, allow, dev["name"]) or crew_jobs.answer(aid, allow, dev["name"]) or kit.answer(aid, allow, dev["name"])
    return {"ok": True}


@app.post("/api/say")
async def say(body: dict, request: Request):
    _device(request)
    text, files = str(body.get("text", "")).strip(), body.get("files") if isinstance(body.get("files"), list) else []
    if text or files:
        await butler.say(text[:8000] or _ATTACHED, body.get("cid"), files, body.get("mid"))
    return {"ok": True}


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    dev = auth.check(ws.query_params.get("token"))
    await ws.accept()
    if not dev or dev.get("kind") == "computer":
        await ws.close(code=4401)
        return
    if not gate.state()["ok"]:
        await ws.close(code=4503)
        return
    hello = butler.snapshot() | {"watch": watchdog.state(), "device": dev["kind"]}
    hello["pending"] = hello["pending"] + agents.pending() + teams.pending() + crew_jobs.pending() + kit.pending()
    q: asyncio.Queue = asyncio.Queue()
    q.put_nowait(json.dumps(hello, ensure_ascii=False))  # first in its queue, so nothing overtakes it
    outbox[ws] = q
    sockets[ws] = dev["id"]
    writer = asyncio.create_task(_writer(ws, q))
    try:
        while True:
            msg = json.loads(await ws.receive_text())
            kind = msg.get("type")
            files = msg.get("files") if isinstance(msg.get("files"), list) else []
            if kind == "say" and (str(msg.get("text", "")).strip() or files):
                await butler.say(str(msg.get("text", "")).strip()[:8000] or _ATTACHED, msg.get("cid"), files, msg.get("mid"))
                if msg.get("mid") and ws in outbox:
                    outbox[ws].put_nowait(json.dumps({"type": "got", "mid": msg["mid"]}))
            elif kind == "approve":
                aid, allow = str(msg.get("id")), bool(msg.get("allow"))
                if allow and hands.acting and dev.get("kind") == "desktop":  # it could be Alfred's own click
                    continue
                butler.answer(aid, allow, dev["name"]) or agents.answer(aid, allow, dev["name"]) or teams.answer(aid, allow, dev["name"]) or crew_jobs.answer(aid, allow, dev["name"]) or kit.answer(aid, allow, dev["name"])
            elif kind == "talk":  # the talk button is held down, or let go
                hands.talking(bool(msg.get("on")))
            elif kind == "interrupt":
                await butler.interrupt()
            elif kind == "reset":
                await butler.reset()
            elif kind == "visible":  # the screen went out of sight or came back (iPhone app to the background)
                (hidden.discard if msg.get("on") else hidden.add)(ws)
    except (WebSocketDisconnect, json.JSONDecodeError, RuntimeError):
        pass
    finally:
        _drop(ws)
        writer.cancel()


class UIFiles(StaticFiles):
    """The UI has no build step and no hashed file names, so browsers must ask before reusing a
    cached copy; otherwise the PC window keeps running old app.js after an update. An unchanged
    file costs only a 304."""

    def file_response(self, *args, **kwargs):
        resp = super().file_response(*args, **kwargs)
        resp.headers["Cache-Control"] = "no-cache"
        path = str(args[0]) if args else ""
        if path.endswith(".webmanifest"):
            resp.headers["Content-Type"] = "application/manifest+json"
        elif path.endswith("sw.js"):
            resp.headers["Service-Worker-Allowed"] = "/"
        return resp


app.mount("/", UIFiles(directory=UI, html=True), name="ui")
