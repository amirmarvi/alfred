"""Alfred's hub: where people Alfred is shared with download it, and where installed Alfreds get updates.

Accounts: people sign up (HUB_SIGNUP: "open" = email confirmed by a link, needs HUB_SMTP_*; "approve" = an admin
approves each one, the default without mail; "off"), or an admin adds them, or Google (HUB_GOOGLE_CLIENT_ID/SECRET).
Pages speak English, Persian, Arabic and Turkish (i18n.py). Three ways in:
- people: username or email + password -> a session cookie -> the download page;
- installed Alfreds: the person's update key (Bearer) -> /api/release/* and /api/llm/v1/* (the free brain);
- the build: the publish token (Bearer, HUB_PUBLISH_TOKEN) -> /api/publish/*.
The free brain: an OpenAI-style chat API in front of the office cluster's model. The cluster dials out to this
server over SSH (user alfredlink, which may only open 127.0.0.1:8021) and LiteLLM answers there; the hub adds
the LiteLLM key (HUB_LLM_KEY, never sent to anyone) and counts each person's requests against a daily allowance.
Only "office" people (colleagues) use the cluster. Everyone else uses a model the hub pays for (HUB_PAID_URL,
HUB_PAID_KEY, HUB_PAID_MODEL: any OpenAI-style service, e.g. OpenRouter, which takes crypto). Plans (free, pro,
team, office) and USDT payments: billing.py.
Files sit in DATA/files/<platform>/ and nginx sends them (X-Accel-Redirect to /_files/) once the hub has
said yes. Every release is a manifest signed with Alfred's release key (Ed25519, see core/alfredo/release.py);
the hub checks the signature on publish, and installed Alfreds check it again, so the hub can't forge one.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import sqlite3
import sys
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import asyncio

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import FastAPI, HTTPException, Request, WebSocket
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse

DATA = Path(os.environ.get("HUB_DATA", "/data"))
PUBLISH_TOKEN = os.environ.get("HUB_PUBLISH_TOKEN", "")
RELEASE_PUB = os.environ.get("HUB_RELEASE_PUB", "")
DIRECT = os.environ.get("HUB_DIRECT") == "1"  # tests / no nginx: send files ourselves
SECURE = os.environ.get("HUB_INSECURE_COOKIE") != "1"
LLM_URL = os.environ.get("HUB_LLM_URL", "http://127.0.0.1:8021/v1").rstrip("/")
LLM_KEY = os.environ.get("HUB_LLM_KEY", "")
LLM_MODEL = os.environ.get("HUB_LLM_MODEL", "gemma4")
LLM_DAILY = int(os.environ.get("HUB_LLM_DAILY", "300"))   # office plan: requests a day per person, unless set on the admin page
PAID_URL = os.environ.get("HUB_PAID_URL", "https://openrouter.ai/api/v1").rstrip("/")  # everyone who isn't office
PAID_KEY = os.environ.get("HUB_PAID_KEY", "")
PAID_MODEL = os.environ.get("HUB_PAID_MODEL", "")
LLM_PARALLEL = int(os.environ.get("HUB_LLM_PARALLEL", "2"))  # at once per person
LLM_PASS = {"messages", "tools", "tool_choice", "stream", "max_tokens", "max_completion_tokens", "temperature", "top_p",
            "stop", "stream_options", "response_format", "seed", "presence_penalty", "frequency_penalty"}
SITE = os.environ.get("HUB_URL", "https://alfred.vayudev.ir").rstrip("/")
SMTP = {k: os.environ.get(f"HUB_SMTP_{k.upper()}", "") for k in ("host", "port", "user", "password", "sender")}
SIGNUP = os.environ.get("HUB_SIGNUP") or ("open" if SMTP["host"] else "approve")  # open | approve | off
GOOGLE_ID = os.environ.get("HUB_GOOGLE_CLIENT_ID", "")
GOOGLE_SECRET = os.environ.get("HUB_GOOGLE_CLIENT_SECRET", "")
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[A-Za-z]{2,24}$")
SESSION_DAYS = 30
COOKIE = "alfred_session"

PLATFORMS = {
    "linux": {"name": "Linux", "file": re.compile(r"^alfred_\d+(\.\d+){1,4}_amd64\.deb$"), "type": "application/vnd.debian.binary-package"},
    "windows": {"name": "Windows", "file": re.compile(r"^alfred_\d+(\.\d+){1,4}_setup\.exe$"), "type": "application/vnd.microsoft.portable-executable"},
    "android": {"name": "Android", "file": re.compile(r"^alfred_\d+(\.\d+){1,4}\.apk$"), "type": "application/vnd.android.package-archive"},
    "macos": {"name": "Mac", "file": re.compile(r"^alfred_\d+(\.\d+){1,4}_mac\.zip$"), "type": "application/zip"},
}
VERSION_RE = re.compile(r"^\d+(\.\d+){1,4}$")
USER_RE = re.compile(r"^[a-zA-Z0-9_.-]{2,32}$")

import billing  # noqa: E402
import i18n  # noqa: E402
import relay  # noqa: E402
import crew  # noqa: E402
from i18n import t  # noqa: E402

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


# ---------- storage ----------
def db() -> sqlite3.Connection:
    c = sqlite3.connect(DATA / "hub.db", timeout=10)
    c.row_factory = sqlite3.Row
    return c


def init() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / "files").mkdir(exist_ok=True)
    (DATA / "incoming").mkdir(exist_ok=True)
    os.chmod(DATA / "files", 0o755)  # nginx reads files from here
    with closing(db()) as c, c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL COLLATE NOCASE,
            pw TEXT NOT NULL, admin INTEGER NOT NULL DEFAULT 0, ukey TEXT UNIQUE NOT NULL, disabled INTEGER NOT NULL DEFAULT 0,
            created INTEGER NOT NULL, last_seen INTEGER);
        CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS releases(id INTEGER PRIMARY KEY, platform TEXT NOT NULL, version TEXT NOT NULL,
            file TEXT NOT NULL, sha256 TEXT NOT NULL, size INTEGER NOT NULL, manifest TEXT NOT NULL, sig TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '', created INTEGER NOT NULL, UNIQUE(platform, version));
        CREATE TABLE IF NOT EXISTS fails(ip TEXT NOT NULL, at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS pay_requests(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, plan TEXT NOT NULL,
            months INTEGER NOT NULL, usd INTEGER NOT NULL, created INTEGER NOT NULL, done INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS llm_use(user_id INTEGER NOT NULL, day TEXT NOT NULL, requests INTEGER NOT NULL DEFAULT 0,
            tokens INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(user_id, day));
        """)
        cols = {r["name"] for r in c.execute("PRAGMA table_info(users)")}
        if "llm_daily" not in cols:  # NULL: the plan's allowance; 0: no brain
            c.execute("ALTER TABLE users ADD COLUMN llm_daily INTEGER")
        billing.migrate(c)
        cols = {r["name"] for r in c.execute("PRAGMA table_info(users)")}
        if "email" not in cols:  # people added before sign-up have no email and are trusted
            c.execute("ALTER TABLE users ADD COLUMN email TEXT")
            c.execute("ALTER TABLE users ADD COLUMN verified INTEGER NOT NULL DEFAULT 1")
            c.execute("ALTER TABLE users ADD COLUMN pending INTEGER NOT NULL DEFAULT 0")
        c.executescript("""
        CREATE UNIQUE INDEX IF NOT EXISTS users_email ON users(email COLLATE NOCASE) WHERE email IS NOT NULL;
        CREATE TABLE IF NOT EXISTS tokens(token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, kind TEXT NOT NULL,
            email TEXT, expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS signups(ip TEXT NOT NULL, at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS computers(rid TEXT PRIMARY KEY, user_id INTEGER NOT NULL, cid TEXT NOT NULL,
            name TEXT NOT NULL DEFAULT '', created INTEGER NOT NULL, last_seen INTEGER, UNIQUE(user_id, cid));
        """)


def hash_pw(pw: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${h.hex()}"


def check_pw(pw: str, stored: str) -> bool:
    try:
        _, salt, _h = stored.split("$")
        return hmac.compare_digest(hash_pw(pw, bytes.fromhex(salt)), stored)
    except ValueError:
        return False


def new_key() -> str:
    return "ak_" + secrets.token_urlsafe(24)


def sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def add_user(username: str, password: str, admin: bool = False, plan: str = "free", email: str | None = None,
             verified: bool = True, pending: bool = False) -> int:
    if not USER_RE.match(username):
        raise ValueError(t("Usernames are 2-32 letters, digits, dots, dashes or underscores."))
    if len(password) < 8:
        raise ValueError(t("Passwords need at least 8 characters."))
    with closing(db()) as c, c:
        if email and c.execute("SELECT 1 FROM users WHERE email=? COLLATE NOCASE", (email,)).fetchone():
            raise ValueError(t("There's already an account with that email. Sign in, or reset your password."))
        try:
            cur = c.execute("INSERT INTO users(username, pw, admin, ukey, created, plan, email, verified, pending, disabled) "
                            "VALUES(?,?,?,?,?,?,?,?,?,?)",
                            (username, hash_pw(password), int(admin), new_key(), int(time.time()),
                             plan if plan in billing.PLANS else "free", email, int(verified), int(pending), int(pending)))
        except sqlite3.IntegrityError:
            raise ValueError(t("That username is taken."))
        return int(cur.lastrowid)


def vkey(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in v.split("."))


def latest(platform: str) -> sqlite3.Row | None:
    with closing(db()) as c:
        rows = c.execute("SELECT * FROM releases WHERE platform=?", (platform,)).fetchall()
    return max(rows, key=lambda r: vkey(r["version"]), default=None)


# ---------- who's asking ----------
def session_user(request: Request) -> sqlite3.Row | None:
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    with closing(db()) as c:
        return c.execute("SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token=? AND s.expires>? AND u.disabled=0",
                         (sha(token), int(time.time()))).fetchone()


def bearer(request: Request) -> str:
    return request.headers.get("authorization", "").removeprefix("Bearer ").strip()


def key_user(request: Request) -> sqlite3.Row:
    k = bearer(request)
    with closing(db()) as c, c:
        u = c.execute("SELECT * FROM users WHERE ukey=? AND disabled=0", (k,)).fetchone() if k else None
        if not u:
            raise HTTPException(401, "Update key missing or not valid")
        c.execute("UPDATE users SET last_seen=? WHERE id=?", (int(time.time()), u["id"]))
    return u


def publisher(request: Request) -> None:
    if not PUBLISH_TOKEN or not hmac.compare_digest(bearer(request), PUBLISH_TOKEN):
        raise HTTPException(401, "Not allowed")


def ip(request: Request) -> str:
    return request.headers.get("x-real-ip") or (request.client.host if request.client else "?")


def too_many_fails(addr: str) -> bool:
    with closing(db()) as c, c:
        c.execute("DELETE FROM fails WHERE at<?", (int(time.time()) - 900,))
        return c.execute("SELECT COUNT(*) FROM fails WHERE ip=?", (addr,)).fetchone()[0] >= 8


# ---------- pages ----------
CSS = """
@font-face{font-family:"Vazirmatn";src:url(/fonts/vazirmatn-latin.woff2) format("woff2");font-weight:100 900;font-display:swap;unicode-range:U+0000-00FF,U+0131,U+0152-0153,U+02C6,U+02DA,U+02DC,U+2000-206F,U+20AC,U+2122,U+2212}
@font-face{font-family:"Vazirmatn";src:url(/fonts/vazirmatn-arabic.woff2) format("woff2");font-weight:100 900;font-display:swap;unicode-range:U+0600-06FF,U+0750-077F,U+0870-08FF,U+200C-200E,U+FB50-FDFF,U+FE70-FEFC}
@font-face{font-family:"Unbounded";src:url(/fonts/unbounded-latin.woff2) format("woff2");font-weight:200 900;font-display:swap;unicode-range:U+0000-00FF,U+2000-206F}
:root{--night:#0D1726;--night-2:#15233A;--paper:#E9EEF4;--sheet:#F7F9FB;--ink:#0D1726;--slate:#556274;--rule:#CBD4DF;
  --amber:#F4C430;--amber-ink:#2A2104;--lens:#4FD8FF;--done:#2E9C6A;--bad:#C2413B;
  --wide:"Unbounded","Vazirmatn",system-ui,sans-serif;--body:"Vazirmatn",system-ui,-apple-system,"Segoe UI",sans-serif}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--paper);color:var(--ink);font:17px/1.6 var(--body);min-height:100vh;display:flex;flex-direction:column}
a{color:inherit;text-underline-offset:3px}
:focus-visible{outline:3px solid var(--lens);outline-offset:2px;border-radius:4px}
.wrap{width:100%;max-width:1120px;margin-inline:auto;padding-inline:24px}
main.wrap{flex:1;padding-block:36px 72px}
/* header */
.top{position:relative;z-index:2}
.top .wrap{display:flex;align-items:center;justify-content:space-between;gap:20px;padding-block:20px;flex-wrap:wrap}
.top.on-night{background:var(--night);color:#fff}
.brand{display:flex;align-items:center;gap:12px;font:600 19px/1 var(--wide);letter-spacing:-.01em;text-decoration:none}
.mk{width:32px;height:32px;flex:none;border-radius:8px;box-shadow:0 4px 14px -6px rgba(13,23,38,.5)}
nav{display:flex;align-items:center;gap:22px;font-size:15px;flex-wrap:wrap}
nav a{text-decoration:none;opacity:.85}nav a:hover{opacity:1;text-decoration:underline}
nav form{margin:0}nav .who{opacity:.6}
/* buttons: amber means you're deciding something */
.btn{display:inline-flex;align-items:center;justify-content:center;gap:8px;border:0;border-radius:999px;padding:12px 22px;font:600 16px/1.2 var(--body);
  cursor:pointer;background:var(--amber);color:var(--amber-ink);text-decoration:none;transition:transform .12s ease,filter .12s ease}
.btn:hover{filter:brightness(1.05);text-decoration:none}.btn:active{transform:translateY(1px)}
.btn.ghost{background:transparent;color:inherit;box-shadow:inset 0 0 0 1.5px currentColor}
.btn.quiet{background:var(--night);color:#fff}
.btn.small{padding:8px 14px;font-size:14px}.btn.danger{background:transparent;color:var(--bad);box-shadow:inset 0 0 0 1.5px var(--bad)}
.btn[aria-disabled=true]{background:var(--rule);color:var(--slate);cursor:default}
.btn.block{width:100%}
/* type */
h1,h2,h3{font-family:var(--wide);font-weight:600;letter-spacing:-.02em;line-height:1.15;margin:0}
.meta{color:var(--slate);font-size:14px}
p{margin:0 0 1em}
code,.mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:14px}code{direction:ltr;unicode-bidi:isolate;overflow-wrap:anywhere}
/* landing: hero */
.hero{background:var(--night);color:#fff;overflow:hidden}
.hero .wrap{display:grid;grid-template-columns:minmax(0,1.15fr) minmax(300px,.85fr);gap:56px;align-items:center;padding-block:56px 88px}
.hero h1{font-size:clamp(38px,6.2vw,76px);font-weight:700;line-height:1.02;letter-spacing:-.035em;max-width:11ch}
.hero .lede{font-size:clamp(17px,1.6vw,20px);color:#B9C6D8;max-width:34em;margin:26px 0 34px}
.hero .ctas{display:flex;gap:14px;flex-wrap:wrap;align-items:center}
.hero .fine{margin-top:18px;font-size:14px;color:#8496AE}
/* the phone */
.phone{justify-self:center;width:min(340px,100%);background:#060C16;border-radius:42px;padding:14px;box-shadow:0 40px 80px -30px rgba(0,0,0,.8),inset 0 0 0 1.5px #2A3A55}
.screen{background:linear-gradient(180deg,#0F1D31,#0A1424);border-radius:30px;padding:18px 14px 16px;min-height:470px;display:flex;flex-direction:column;gap:10px;font-size:15px;line-height:1.45}
.screen .bar{display:flex;align-items:center;gap:10px;padding:2px 4px 12px;border-bottom:1px solid #1F2E46;margin-bottom:4px}
.screen .bar .mk{width:22px;height:22px;box-shadow:none;border-radius:0}.screen .bar b{font:600 14px var(--wide)}.screen .bar span{font-size:12px;color:#7FA8C4;margin-inline-start:auto}
.msg{max-width:86%;padding:10px 13px;border-radius:18px;opacity:0;transform:translateY(6px);transition:opacity .35s ease,transform .35s ease}
.msg.show{opacity:1;transform:none}
.msg.you{align-self:flex-end;background:#25406A;color:#fff;border-end-end-radius:6px}
.msg.alf{align-self:flex-start;background:#16263D;color:#DCE7F5;border-end-start-radius:6px}
.ask{align-self:stretch;background:#1B2A40;border-radius:18px;padding:14px;border-inline-start:4px solid var(--amber)}
.ask p{margin:0 0 12px;color:#fff}.ask .row{gap:8px}.ask .btn{padding:9px 16px;font-size:14px}
.ask .btn.ghost{color:#C7D3E3}
.msg.done{background:rgba(46,156,106,.18);color:#BFF0D6}
/* landing: sections */
.band{padding-block:88px}
.band h2{font-size:clamp(28px,3.6vw,44px);max-width:18ch}
.band .intro{color:var(--slate);max-width:38em;margin:18px 0 0;font-size:18px}
.asks{margin-top:44px;display:grid;gap:0}
.asks div{display:grid;grid-template-columns:minmax(0,1.2fr) minmax(0,1fr);gap:32px;padding-block:28px;border-top:1.5px solid var(--rule);align-items:baseline}
.asks q{font:500 clamp(20px,2.3vw,28px)/1.3 var(--wide);letter-spacing:-.015em;quotes:"\\201C" "\\201D"}
.asks p{margin:0;color:var(--slate)}
.charge{background:var(--sheet)}
.levels{margin-top:40px;display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:0;border-radius:20px;overflow:hidden;box-shadow:inset 0 0 0 1.5px var(--rule)}
.levels div{padding:26px 24px}.levels div+div{border-inline-start:1.5px solid var(--rule)}
.levels h3{font-size:18px;margin-bottom:8px}.levels p{margin:0;color:var(--slate);font-size:15px}
.levels .pick{background:var(--night);color:#fff}.levels .pick p{color:#B9C6D8}
.levels .pick h3::after{content:"";display:inline-block;width:9px;height:9px;border-radius:50%;background:var(--amber);margin-inline-start:10px;vertical-align:middle}
.split{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:56px;align-items:start}
.list{list-style:none;padding:0;margin:28px 0 0}
.list li{display:flex;justify-content:space-between;gap:16px;padding:14px 0;border-top:1.5px solid var(--rule)}
.list li span:last-child{color:var(--slate);text-align:end}
/* pricing */
.prices-band{background:var(--sheet)}.prices-band .bill{background:var(--paper)}.prices-band .tier{background:var(--paper)}.prices-band .tier.lead{background:var(--night)}
.bill{display:inline-flex;margin-top:28px;background:var(--sheet);border-radius:999px;padding:4px;box-shadow:inset 0 0 0 1.5px var(--rule)}
#bill-m,#bill-y{position:absolute;width:1px;height:1px;margin:0;padding:0;opacity:0;pointer-events:none}
.bill label{padding:8px 18px;border-radius:999px;cursor:pointer;font-size:15px;color:var(--slate)}
#bill-m:checked~.bill label[for=bill-m],#bill-y:checked~.bill label[for=bill-y]{background:var(--night);color:#fff}
#bill-m:focus-visible~.bill label[for=bill-m],#bill-y:focus-visible~.bill label[for=bill-y]{outline:3px solid var(--lens)}
.tiers{margin-top:40px;display:grid;grid-template-columns:repeat(3,minmax(0,1fr));align-items:end}
.tier{background:var(--sheet);padding:30px 28px;display:flex;flex-direction:column;gap:6px;min-height:430px;box-shadow:inset 0 0 0 1.5px var(--rule)}
.tier:first-child{border-start-start-radius:22px;border-end-start-radius:22px}.tier:last-child{border-start-end-radius:22px;border-end-end-radius:22px}
.tier.lead{background:var(--night);color:#fff;border-radius:22px;min-height:480px;box-shadow:0 30px 60px -30px rgba(13,23,38,.6);position:relative;z-index:1}
.tier h3{font-size:20px}.tier .price{font:700 44px/1 var(--wide);letter-spacing:-.03em;margin:18px 0 2px;display:flex;align-items:baseline;gap:8px}
.tier .price small{font:500 15px var(--body);letter-spacing:0;color:var(--slate)}.tier.lead .price small{color:#9FB0C6}
.tier .note{font-size:14px;color:var(--slate);min-height:1.5em}.tier.lead .note{color:#9FB0C6}
.tier ul{list-style:none;padding:0;margin:20px 0 26px;display:grid;gap:10px;flex:1;font-size:15px}
.tier li{padding-inline-start:22px;position:relative}
.tier li::before{content:"";position:absolute;inset-inline-start:0;top:.62em;width:10px;height:2px;background:currentColor;opacity:.55}
.tier .y{display:none}#bill-y:checked~.tiers .y{display:inline}#bill-y:checked~.tiers .m{display:none}
.tier form{margin:0}
.pay-note{margin-top:22px;color:var(--slate);font-size:15px}
/* faq */
.faq details{border-top:1.5px solid var(--rule);padding:20px 0}
.faq details:last-child{border-bottom:1.5px solid var(--rule)}
.faq summary{cursor:pointer;font:500 19px/1.35 var(--wide);letter-spacing:-.01em;list-style:none;display:flex;justify-content:space-between;gap:16px}
.faq summary::-webkit-details-marker{display:none}
.faq summary::after{content:"+";font-weight:400;transition:transform .2s ease}.faq details[open] summary::after{transform:rotate(45deg)}
.faq details p{margin:12px 0 0;color:var(--slate);max-width:40em}
.closing{background:var(--night);color:#fff;text-align:center}
.closing h2{margin-inline:auto;max-width:16ch}.closing p{color:#B9C6D8;margin:16px auto 30px;max-width:30em}
/* app pages */
.panel{background:var(--sheet);border-radius:22px;padding:28px;box-shadow:inset 0 0 0 1.5px var(--rule)}
main .panel+.panel,main .panel+section,main section+section{margin-top:28px}
.panel h2{font-size:22px}
.dash-head{display:flex;justify-content:space-between;align-items:end;gap:20px;flex-wrap:wrap;margin-bottom:28px}
.dash-head h1{font-size:clamp(28px,3.4vw,40px)}
.plan-now{display:flex;justify-content:space-between;align-items:center;gap:24px;flex-wrap:wrap}
.meter{min-width:240px;flex:1;max-width:420px}.meter .track{height:8px;border-radius:99px;background:var(--rule);overflow:hidden;margin-top:8px}
.meter .fill{height:100%;background:var(--night);border-radius:99px}
.offers{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:16px;margin-top:22px}
.offer{border-radius:18px;padding:22px;background:var(--paper);display:flex;flex-direction:column;gap:6px}
.offer.lead{background:var(--night);color:#fff}.offer.lead .meta{color:#9FB0C6}
.offer h3{font-size:18px}.offer select{margin:12px 0;width:100%}
.offer .row{margin-top:auto}
.platforms{margin:0;padding:0;list-style:none}
.platforms li{display:grid;grid-template-columns:140px minmax(0,1fr) auto;gap:24px;align-items:center;padding:22px 0;border-top:1.5px solid var(--rule)}
.platforms li:first-child{border-top:0}.platforms h3{font-size:18px}.platforms p{margin:0;color:var(--slate);font-size:15px}
section>h3{font-size:22px;margin:0 0 14px}
.card{background:var(--sheet);border-radius:22px;padding:28px;box-shadow:inset 0 0 0 1.5px var(--rule);display:flex;flex-direction:column;gap:10px}
.card h2{font-size:22px}.card p{color:var(--slate)}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:16px}
.keybox{display:flex;gap:10px;align-items:center;flex-wrap:wrap}.keybox input{flex:1;min-width:240px}
input,select{background:#fff;border:1.5px solid var(--rule);color:var(--ink);border-radius:12px;padding:11px 13px;font:inherit;font-size:16px;width:100%}
input:focus,select:focus{outline:none;border-color:var(--night);box-shadow:0 0 0 3px rgba(79,216,255,.35)}
label{display:block;font-size:14px;color:var(--slate);margin:14px 0 6px}
.login{max-width:430px;margin:5vh auto 0}.login .card{padding:34px}.login h2{font-size:26px;margin-bottom:8px}
.flash{border-radius:14px;padding:12px 16px;margin:0 0 22px;font-size:15px;background:#DDF3E8;color:#185C3E}.flash.err{background:#F8E1DF;color:#8C2620}
table{width:100%;border-collapse:collapse;font-size:15px}th,td{padding:12px 8px;border-bottom:1.5px solid var(--rule);text-align:start;vertical-align:middle}th{color:var(--slate);font-weight:500}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}.row form{margin:0}
.pill{font-size:12px;padding:2px 9px;border-radius:99px;box-shadow:inset 0 0 0 1px var(--rule);color:var(--slate)}.pill.sig{background:var(--amber);color:var(--amber-ink);box-shadow:none}
.qr{display:flex;justify-content:center;margin:12px 0}.qr svg{width:200px;height:200px}
.alt{text-align:center;margin-top:16px;font-size:15px}.sep{display:flex;align-items:center;gap:10px;color:var(--slate);font-size:14px;margin:18px 0}.sep:before,.sep:after{content:"";flex:1;border-top:1.5px solid var(--rule)}
.hp{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);opacity:0;pointer-events:none}
input[type=email],input[type=password],input.mono,#u{direction:ltr}
/* footer */
footer{background:var(--night);color:#8496AE;font-size:14px}
footer .wrap{display:flex;justify-content:space-between;align-items:center;gap:16px;flex-wrap:wrap;padding-block:28px}
footer .brand{color:#fff;font-size:16px}footer .brand .mk{width:26px;height:26px}
.langs{display:flex;gap:14px}.langs a{text-decoration:none}.langs a[aria-current]{color:#fff}
@media (max-width:860px){
  .hero .wrap,.split{grid-template-columns:1fr;gap:44px}.hero .wrap{padding-block:28px 64px}
  .asks div{grid-template-columns:1fr;gap:8px}
  .levels{grid-template-columns:1fr}.levels div+div{border-inline-start:0;border-top:1.5px solid var(--rule)}
  .tiers{grid-template-columns:1fr;gap:14px}.tier,.tier.lead{border-radius:22px;min-height:0}
  .platforms li{grid-template-columns:1fr;gap:10px}
  .band{padding-block:64px}nav{gap:14px}
}
@media (prefers-reduced-motion:reduce){*{transition:none!important;animation:none!important}.msg{opacity:1;transform:none}}
"""

ICON = "/brand/icon.svg"


def page(title: str, body: str, user=None, flash: str = "", err: bool = False, full: bool = False, index: bool = False,
         head: str = "") -> HTMLResponse:
    """full: the body brings its own full-width bands (the landing page). index: let search engines list it.
    head: more for <head>, after the site's CSS (the landing page's own styles)."""
    if user:
        admin = '<a href="/admin">Admin</a>' if user["admin"] else ""
        nav = (f'<nav><span class="who">{html.escape(user["username"])}</span><a href="/">{t("Downloads")}</a><a href="/account">{t("Account")}</a>{admin}'
               f'<form method="post" action="/logout"><button class="btn ghost small">{t("Sign out")}</button></form></nav>')
    else:
        start = (f'<a class="btn small" href="/signup">{t("Start free")}</a>' if SIGNUP in ("open", "approve") else "")
        nav = f'<nav><a href="/#prices">{t("Prices")}</a><a href="/login">{t("Sign in")}</a>{start}</nav>'
    lang = i18n.current.get()
    langs = "".join(f'<a href="?lang={k}"{" aria-current=true" if k == lang else ""}>{v}</a>' for k, v in i18n.LANGS.items())
    foot = {"open": t("Anyone can sign up."), "approve": t("New accounts are approved by an admin."),
            "off": t("Alfred is shared by invitation.")}[SIGNUP if SIGNUP in ("open", "approve") else "off"]
    note = f'<div class="flash{" err" if err else ""}" role="status">{html.escape(flash)}</div>' if flash else ""
    brand = '<a class="brand" href="/"><img class="mk" src="/brand/icon.svg" alt="" width="32" height="32">Alfred</a>'
    inner = (f'{f"<div class=wrap style=padding-top:20px>{note}</div>" if note else ""}{body}' if full
             else f'<main class="wrap">{note}{body}</main>')
    robots = "" if index else '<meta name="robots" content="noindex">'
    desc = html.escape(t("Alfred is a butler that lives on your computer. Ask from your phone; it does the work on your own machine and asks before it changes anything."))
    doc = f"""<!DOCTYPE html><html lang="{lang}" dir="{i18n.direction(lang)}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
{robots}<meta name="description" content="{desc}"><meta name="theme-color" content="#0D1726"><title>{html.escape(title)}</title><link rel="icon" href="{ICON}" type="image/svg+xml">
<link rel="apple-touch-icon" href="/brand/apple-touch-icon.png">{share(title, desc) if index else ""}
<link rel="preload" href="/fonts/unbounded-latin.woff2" as="font" type="font/woff2" crossorigin><style>{CSS}</style>{head}</head>
<body><header class="top{" on-night" if full else ""}"><div class="wrap">{brand}{nav}</div></header>{inner}
<footer><div class="wrap">{brand}<span>{foot}</span><span class="langs">{langs}</span></div></footer></body></html>"""
    return HTMLResponse(doc, headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY", "Referrer-Policy": "same-origin"})


def share(title: str, desc: str) -> str:
    """What a link to the site shows when pasted into Telegram, WhatsApp, X and the like."""
    img = f"{SITE}/brand/og.png"
    return (f'<meta property="og:type" content="website"><meta property="og:url" content="{SITE}/"><meta property="og:title" content="{html.escape(title)}">'
            f'<meta property="og:description" content="{desc}"><meta property="og:image" content="{img}"><meta property="og:image:width" content="1200">'
            f'<meta property="og:image:height" content="630"><meta name="twitter:card" content="summary_large_image"><meta name="twitter:image" content="{img}">')


BRAND_TYPES = {".svg": "image/svg+xml", ".png": "image/png"}


@app.get("/brand/{name}")
async def brand_file(name: str):
    path = Path(__file__).with_name("static") / "brand" / name
    if not re.fullmatch(r"[a-z0-9-]+\.(svg|png)", name) or not path.is_file():
        raise HTTPException(404, "Not found")
    return FileResponse(path, media_type=BRAND_TYPES[path.suffix], headers={"Cache-Control": "public, max-age=86400"})


@app.get("/fonts/{name}")
async def font(name: str):
    path = Path(__file__).with_name("static") / "fonts" / name
    if not re.fullmatch(r"[a-z-]+\.woff2", name) or not path.is_file():
        raise HTTPException(404, "Not found")
    return FileResponse(path, media_type="font/woff2", headers={"Cache-Control": "public, max-age=31536000, immutable"})


def back(path: str, ok: str = "", e: str = "") -> RedirectResponse:
    q = f"?ok={quote(ok)}" if ok else (f"?e={quote(e)}" if e else "")
    return RedirectResponse(path + q, 303)


def need_user(request: Request):
    u = session_user(request)
    if not u:
        raise HTTPException(303, headers={"Location": "/login"})
    return u


def need_admin(request: Request):
    u = need_user(request)
    if not u["admin"]:
        raise HTTPException(403, "Admins only")
    return u


def fmt_size(n: int) -> str:
    return f"{n / 1e6:.0f} MB" if n >= 1e6 else f"{n / 1e3:.0f} KB"


def fmt_day(t: int) -> str:
    return time.strftime("%d %b %Y", time.gmtime(t))


def start_session(c, u) -> RedirectResponse:
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    c.execute("DELETE FROM sessions WHERE expires<?", (now,))
    c.execute("INSERT INTO sessions(token, user_id, expires) VALUES(?,?,?)", (sha(token), u["id"], now + SESSION_DAYS * 86400))
    c.execute("UPDATE users SET last_seen=? WHERE id=?", (now, u["id"]))
    r = RedirectResponse("/", 303)
    r.set_cookie(COOKIE, token, max_age=SESSION_DAYS * 86400, httponly=True, secure=SECURE, samesite="lax")
    return r


def card_page(title: str, inner: str, flash: str = "", err: bool = False, user=None) -> HTMLResponse:
    return page(f"{title} · Alfred", f'<div class="login"><div class="card">{inner}</div></div>', user, flash=flash, err=err)


def google_button() -> str:
    if not GOOGLE_ID:
        return ""
    return (f'<div class="sep">{t("or")}</div><a class="btn ghost" style="width:100%" href="/auth/google">'
            f'{t("Continue with Google")}</a>')


LOGIN_MSG = {"1": "That username and password don't match.", "2": "Too many tries. Wait a few minutes.",
             "3": "Confirm your email first: open the link we sent you. Didn't get it? Use \"Forgot your password\" to get a new one.",
             "4": "Your account is waiting for an admin to approve it.", "5": "That link is old or was used already.",
             "6": "Google sign-in didn't work. Try again."}


@app.get("/login")
async def login_page(request: Request, e: str = "", ok: str = ""):
    if session_user(request):
        return RedirectResponse("/", 303)
    signup = f'<p class="alt">{t("New here?")} <a href="/signup">{t("Create an account")}</a></p>' if SIGNUP in ("open", "approve") else ""
    forgot = f'<a href="/forgot">{t("Forgot your password?")}</a>' if SMTP["host"] else ""
    inner = f"""<h2>{t("Good evening.")}</h2>
<p>{t("Sign in to download Alfred and manage your plan.")}</p>
<form method="post" action="/login"><label for="u">{t("Username or email")}</label><input id="u" name="username" autocomplete="username" required autofocus>
<label for="p">{t("Password")}</label><input id="p" name="password" type="password" autocomplete="current-password" required>
<p style="margin-top:18px"><button class="btn" style="width:100%">{t("Sign in")}</button></p></form>
{google_button()}<p class="alt">{forgot}</p>{signup}"""
    msg = t(LOGIN_MSG[e]) if e in LOGIN_MSG else ok
    return card_page(t("Sign in"), inner, msg, err=bool(e in LOGIN_MSG))


@app.post("/login")
async def login(request: Request):
    addr = ip(request)
    if too_many_fails(addr):
        return RedirectResponse("/login?e=2", 303)
    form = await request.form()
    who, password = str(form.get("username", "")).strip(), str(form.get("password", ""))
    with closing(db()) as c, c:
        u = c.execute("SELECT * FROM users WHERE username=? OR email=? COLLATE NOCASE", (who, who)).fetchone()
        if not u or not check_pw(password, u["pw"]) or (u["disabled"] and not u["pending"]):
            c.execute("INSERT INTO fails(ip, at) VALUES(?,?)", (addr, int(time.time())))
            return RedirectResponse("/login?e=1", 303)
        if u["pending"]:
            return RedirectResponse("/login?e=4", 303)
        if not u["verified"]:
            return RedirectResponse("/login?e=3", 303)
        return start_session(c, u)


# ---------- sign-up, email, password reset ----------
def make_token(c, uid: int, kind: str, hours: int, email: str | None = None) -> str:
    token = secrets.token_urlsafe(32)
    c.execute("DELETE FROM tokens WHERE expires<?", (int(time.time()),))
    c.execute("INSERT INTO tokens(token, user_id, kind, email, expires) VALUES(?,?,?,?,?)",
              (sha(token), uid, kind, email, int(time.time()) + hours * 3600))
    return token


def take_token(c, token: str, kind: str):
    row = c.execute("SELECT * FROM tokens WHERE token=? AND kind=? AND expires>?", (sha(token), kind, int(time.time()))).fetchone()
    if row:
        c.execute("DELETE FROM tokens WHERE token=?", (row["token"],))
    return row


def _send(to: str, subject: str, text: str) -> None:
    import smtplib
    from email.message import EmailMessage
    from email.utils import formatdate, make_msgid, parseaddr
    msg = EmailMessage()
    sender = SMTP["sender"] or SMTP["user"]
    msg["From"], msg["To"], msg["Subject"] = sender, to, subject
    # Spam filters (Gmail especially) distrust mail without these, and smtplib doesn't add them.
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=parseaddr(sender)[1].rpartition("@")[2] or None)
    msg.set_content(text)
    port = int(SMTP["port"] or 587)
    cls = smtplib.SMTP_SSL if port == 465 else smtplib.SMTP
    with cls(SMTP["host"], port, timeout=20) as m:
        if port != 465:
            m.starttls()
        if SMTP["user"]:
            m.login(SMTP["user"], SMTP["password"])
        m.send_message(msg)


async def send_mail(to: str, subject: str, text: str) -> bool:
    try:
        await asyncio.to_thread(_send, to, subject, text)
        return True
    except Exception as ex:  # noqa: BLE001  shown to the person as "couldn't send", logged here
        print(f"[hub mail] to {to.split('@')[-1]}: {ex}", file=sys.stderr, flush=True)
        return False


def too_many_signups(addr: str) -> bool:
    with closing(db()) as c, c:
        c.execute("DELETE FROM signups WHERE at<?", (int(time.time()) - 3600,))
        if c.execute("SELECT COUNT(*) FROM signups WHERE ip=?", (addr,)).fetchone()[0] >= 5:
            return True
        c.execute("INSERT INTO signups(ip, at) VALUES(?,?)", (addr, int(time.time())))
    return False


@app.get("/signup")
async def signup_page(request: Request, e: str = ""):
    if SIGNUP not in ("open", "approve"):
        return RedirectResponse("/login", 303)
    if session_user(request):
        return RedirectResponse("/", 303)
    how = t("We'll email you a link to confirm your address.") if SIGNUP == "open" else t("An admin approves new accounts, usually within a day.")
    inner = f"""<h2>{t("Create your account")}</h2><p>{t("Free to start: Alfred's hosted brain with a daily allowance, or your own Claude, Codex or API key.")} {how}</p>
<form method="post" action="/signup"><label for="em">{t("Email")}</label><input id="em" name="email" type="email" autocomplete="email" required autofocus>
<label for="un">{t("Username")}</label><input id="un" name="username" autocomplete="username" required pattern="[A-Za-z0-9_.-]{{2,32}}">
<label for="pw">{t("Password (8+ characters)")}</label><input id="pw" name="password" type="password" minlength="8" autocomplete="new-password" required>
<input class="hp" name="website" tabindex="-1" autocomplete="off" aria-hidden="true">
<p style="margin-top:18px"><button class="btn" style="width:100%">{t("Create account")}</button></p></form>
{google_button()}<p class="alt">{t("Have an account?")} <a href="/login">{t("Sign in")}</a></p>"""
    return card_page(t("Sign up"), inner, e, err=bool(e))


@app.post("/signup")
async def signup(request: Request):
    if SIGNUP not in ("open", "approve"):
        raise HTTPException(404, "Not found")
    form = await request.form()
    if form.get("website"):  # a bot filled the hidden field
        return back("/login", ok=t("Thanks."))
    email, username, password = str(form.get("email", "")).strip(), str(form.get("username", "")).strip(), str(form.get("password", ""))
    if not EMAIL_RE.match(email):
        return back("/signup", e=t("That email address doesn't look right."))
    if too_many_signups(ip(request)):
        return back("/signup", e=t("Too many sign-ups from here. Try again in an hour."))
    try:
        uid = add_user(username, password, email=email, verified=SIGNUP != "open", pending=SIGNUP == "approve")
    except ValueError as ex:
        return back("/signup", e=str(ex))
    if SIGNUP == "approve":
        return card_page(t("Thanks"), f'<h2>{t("Thanks. You are on the list.")}</h2><p>{t("An admin will approve your account soon. Then sign in with your username and password.")}</p>')
    with closing(db()) as c, c:
        token = make_token(c, uid, "verify", 48)
    sent = await send_mail(email, t("Confirm your email for Alfred"),
                           t("Hello {name},\n\nOpen this link to confirm your email and start using Alfred:\n{link}\n\nIt works for 48 hours. If you didn't sign up, ignore this email.",
                             name=username, link=f"{SITE}/verify/{token}"))
    note = t("We sent a link to {email}. Open it to finish.", email=html.escape(email)) if sent else \
        t("We couldn't send the email just now. Try \"Forgot your password\" in a few minutes to get a new link.")
    return card_page(t("Check your email"), f'<h2>{t("Check your email")}</h2><p>{note}</p>')


@app.get("/verify/{token}")
async def verify(token: str):
    with closing(db()) as c, c:
        row = take_token(c, token, "verify")
        if not row:
            return RedirectResponse("/login?e=5", 303)
        if row["email"]:  # a changed address
            try:
                c.execute("UPDATE users SET email=? WHERE id=?", (row["email"], row["user_id"]))
            except sqlite3.IntegrityError:
                return back("/login", e=t("There's already an account with that email. Sign in, or reset your password."))
        c.execute("UPDATE users SET verified=1 WHERE id=?", (row["user_id"],))
        u = c.execute("SELECT * FROM users WHERE id=? AND disabled=0", (row["user_id"],)).fetchone()
        if not u:
            return RedirectResponse("/login?e=4", 303)
        return start_session(c, u)


@app.get("/forgot")
async def forgot_page(ok: str = ""):
    if not SMTP["host"]:
        return card_page(t("Forgot your password?"), f'<h2>{t("Forgot your password?")}</h2><p>{t("Ask the person who runs this site to set a new one for you.")}</p>')
    inner = f"""<h2>{t("Forgot your password?")}</h2><p>{t("Enter your email and we'll send a link to choose a new one.")}</p>
<form method="post" action="/forgot"><label for="em">{t("Email")}</label><input id="em" name="email" type="email" required autofocus>
<p style="margin-top:18px"><button class="btn" style="width:100%">{t("Send the link")}</button></p></form>"""
    return card_page(t("Forgot your password?"), inner, ok)


@app.post("/forgot")
async def forgot(request: Request):
    form = await request.form()
    email = str(form.get("email", "")).strip()
    if SMTP["host"] and EMAIL_RE.match(email) and not too_many_signups("f:" + ip(request)):
        with closing(db()) as c, c:
            u = c.execute("SELECT * FROM users WHERE email=? COLLATE NOCASE AND (disabled=0 OR pending=1)", (email,)).fetchone()
            token = make_token(c, u["id"], "reset", 2) if u else ""
        if u:
            await send_mail(email, t("Your Alfred password"),
                            t("Hello {name},\n\nOpen this link to choose a new password (it also confirms your email):\n{link}\n\nIt works for 2 hours. If you didn't ask for this, ignore this email.",
                              name=u["username"], link=f"{SITE}/reset/{token}"))
    return back("/forgot", ok=t("If that email has an account, a link is on its way."))


@app.get("/reset/{token}")
async def reset_page(token: str, e: str = ""):
    inner = f"""<h2>{t("Choose a new password")}</h2><form method="post" action="/reset/{html.escape(token)}">
<label for="pw">{t("Password (8+ characters)")}</label><input id="pw" name="password" type="password" minlength="8" autocomplete="new-password" required autofocus>
<p style="margin-top:18px"><button class="btn" style="width:100%">{t("Save and sign in")}</button></p></form>"""
    return card_page(t("New password"), inner, e, err=bool(e))


@app.post("/reset/{token}")
async def reset(token: str, request: Request):
    form = await request.form()
    pw = str(form.get("password", ""))
    if len(pw) < 8:
        return back(f"/reset/{token}", e=t("Passwords need at least 8 characters."))
    with closing(db()) as c, c:
        row = take_token(c, token, "reset")
        if not row:
            return RedirectResponse("/login?e=5", 303)
        c.execute("UPDATE users SET pw=?, verified=1 WHERE id=?", (hash_pw(pw), row["user_id"]))
        c.execute("DELETE FROM sessions WHERE user_id=?", (row["user_id"],))
        u = c.execute("SELECT * FROM users WHERE id=?", (row["user_id"],)).fetchone()
        if u["pending"]:
            return RedirectResponse("/login?e=4", 303)
        if u["disabled"]:
            return RedirectResponse("/login?e=1", 303)
        return start_session(c, u)


# ---------- Google ----------
@app.get("/auth/google")
async def google_start():
    if not GOOGLE_ID:
        raise HTTPException(404, "Not found")
    state = secrets.token_urlsafe(16)
    q = {"client_id": GOOGLE_ID, "redirect_uri": f"{SITE}/auth/google/callback", "response_type": "code",
         "scope": "openid email", "state": state, "prompt": "select_account"}
    r = RedirectResponse("https://accounts.google.com/o/oauth2/v2/auth?" + "&".join(f"{k}={quote(v)}" for k, v in q.items()), 303)
    r.set_cookie("g_state", state, max_age=600, httponly=True, secure=SECURE, samesite="lax")
    return r


async def google_email(code: str) -> str:
    async with httpx.AsyncClient(timeout=20) as h:
        tok = await h.post("https://oauth2.googleapis.com/token", data={
            "code": code, "client_id": GOOGLE_ID, "client_secret": GOOGLE_SECRET,
            "redirect_uri": f"{SITE}/auth/google/callback", "grant_type": "authorization_code"})
        tok.raise_for_status()
        info = (await h.get("https://oauth2.googleapis.com/tokeninfo", params={"id_token": tok.json()["id_token"]})).json()
    if info.get("aud") != GOOGLE_ID or str(info.get("email_verified")).lower() != "true" or not info.get("email"):
        raise ValueError("not a verified Google email")
    return str(info["email"])


@app.get("/auth/google/callback")
async def google_back(request: Request, code: str = "", state: str = ""):
    if not GOOGLE_ID or not code or not state or not hmac.compare_digest(state, request.cookies.get("g_state", "")):
        return RedirectResponse("/login?e=6", 303)
    try:
        email = await google_email(code)
    except (httpx.HTTPError, ValueError, KeyError) as ex:
        print(f"[hub google] {ex}", file=sys.stderr, flush=True)
        return RedirectResponse("/login?e=6", 303)
    with closing(db()) as c:
        u = c.execute("SELECT * FROM users WHERE email=? COLLATE NOCASE", (email,)).fetchone()
    if not u:
        if SIGNUP not in ("open", "approve"):
            return back("/login", e=t("Alfred is shared by invitation."))
        base = re.sub(r"[^A-Za-z0-9_.-]", "", email.split("@")[0])[:24] or "user"
        name = base if len(base) >= 2 else base + "00"
        for n in range(2, 200):
            with closing(db()) as c:
                if not c.execute("SELECT 1 FROM users WHERE username=?", (name,)).fetchone():
                    break
            name = f"{base}{n}"
        add_user(name, secrets.token_urlsafe(24), email=email, verified=True, pending=SIGNUP == "approve")
    with closing(db()) as c, c:
        u = c.execute("SELECT * FROM users WHERE email=? COLLATE NOCASE", (email,)).fetchone()
        if u["pending"]:
            return RedirectResponse("/login?e=4", 303)
        if u["disabled"]:
            return RedirectResponse("/login?e=1", 303)
        c.execute("UPDATE users SET verified=1 WHERE id=?", (u["id"],))
        r = start_session(c, u)
    r.delete_cookie("g_state")
    return r


@app.post("/logout")
async def logout(request: Request):
    token = request.cookies.get(COOKIE)
    if token:
        with closing(db()) as c, c:
            c.execute("DELETE FROM sessions WHERE token=?", (sha(token),))
    r = RedirectResponse("/login", 303)
    r.delete_cookie(COOKIE)
    return r


HOW = {
    "linux": ("Ubuntu 22.04 or newer.", "Install with <code>sudo apt install ./FILE</code>. Alfred starts by itself."),
    "windows": ("Windows 10 or 11.", "Run the file. Windows may warn about an unknown publisher: choose More info, then Run anyway. "
                "Allow Alfred on private networks when asked, so your phone can reach it."),
    "android": ("Android 8 or newer.", "Open the file on your phone and allow installing from your browser when asked."),
    "macos": ("macOS 13 or newer.", "Unzip, move Alfred to Applications, then right-click it and choose Open the first time."),
}


IPHONE = ("The iPhone uses the Alfred on your computer. Install Alfred there first, then on the computer open the menu and "
          "choose <b>Pair a phone</b>: it shows the address to open in Safari.")
INTRO = ("Alfred runs on your own computer, with apps for your phone. Its brain is included: a model we host, or your own "
         "Claude, Codex or API key. Install it once; it keeps itself up to date from here.")
KEY_NOTE = ("Installed Alfreds use this key to fetch updates and to use Alfred's hosted brain. In Alfred, open the menu, choose "
            "<b>Set up updates</b> and paste it. Keep it to yourself.")


# ---------- the public page: what Alfred is and what it costs ----------
def tier_list(key: str) -> list[str]:
    p = billing.PLANS[key]
    items = [t("{n} brain requests a day", n=p["daily"])]
    if key == "free":
        items += [t("Apps for Linux, Windows, Android and iPhone"), t("Use your own Claude, ChatGPT or API key too"),
                  t("Approvals on your phone at home or on your VPN")]
        if p.get("relay"):
            items.append(t("Reach your computer from anywhere"))
    else:
        items += [t("Reach your computer from anywhere, no VPN"), t("Up to {n} computers", n=MAX_COMPUTERS), t("Everything in Free")]
    return items


def pricing(u=None) -> str:
    """The three plans side by side, monthly or yearly. Signed out: start here. Signed in: pay from here."""
    cols = []
    for key in ("free", *billing.SOLD):
        p, lead = billing.PLANS[key], key == "pro"
        if key == "free":
            price = '<div class="price">0<small>USDT</small></div>'
            note = t("Free for as long as you like")
            act = (f'<a class="btn {"quiet" if not lead else ""} block" href="/signup">{t("Start free")}</a>' if not u
                   else f'<span class="btn block" aria-disabled="true">{t("Included")}</span>')
        else:
            price = (f'<div class="price"><span class="m">{p["usd"]}</span><span class="y">{billing.price(key, 12)}</span>'
                     f'<small><span class="m">{t("USDT a month")}</span><span class="y">{t("USDT a year")}</span></small></div>')
            note = f'<span class="m">{t("Or 3 months for {n} USDT", n=billing.price(key, 3))}</span><span class="y">{t("Two months free")}</span>'
            label = t("Get {plan}", plan=t(p["label"]))
            act = (f'<a class="btn{"" if lead else " quiet"} block" href="/signup">{label}</a>' if not u else
                   f'<form method="post" action="/billing/{"checkout" if billing.ADDRESS else "manual"}"><input type="hidden" name="plan" value="{key}">'
                   f'<input type="hidden" name="months" value="1" class="m-months"><button class="btn{"" if lead else " quiet"} block">{label}</button></form>')
        items = "".join(f"<li>{x}</li>" for x in tier_list(key))
        cols.append(f'<div class="tier{" lead" if lead else ""}"><h3>{t(p["label"])}</h3>{price}<div class="note">{note}</div><ul>{items}</ul>{act}</div>')
    pay = t("Pay with USDT on TRON, or ask us for another way such as a bank transfer. Plans don't renew by themselves: when your time is up you're back on Free.")
    return (f'<input type="radio" name="bill" id="bill-m" checked><input type="radio" name="bill" id="bill-y">'
            f'<div class="bill" role="radiogroup" aria-label="{t("Billing period")}"><label for="bill-m">{t("Monthly")}</label><label for="bill-y">{t("Yearly")}</label></div>'
            f'<div class="tiers">{"".join(cols)}</div><p class="pay-note">{pay}</p>')


LAND_CSS = (Path(__file__).with_name("static") / "land" / "land.css").read_text()
LAND_TYPES = {".js": "application/javascript", ".css": "text/css"}


@app.get("/land/{name}")
async def land_file(name: str):
    path = Path(__file__).with_name("static") / "land" / name
    if not re.fullmatch(r"[a-z0-9-]+\.(js|css)", name) or not path.is_file():
        raise HTTPException(404, "Not found")
    return FileResponse(path, media_type=LAND_TYPES[path.suffix], headers={"Cache-Control": "public, max-age=3600"})


def landing() -> HTMLResponse:
    """One night sky (static/land/land.js) with the page floating over it. Each scene's data-form picks the
    shape the motes of light gather into: 0 Alfred's mark, 1 a conversation, 2 the amber yes, 3 your
    screens, 4 a galaxy. data-x/y/s/dim place it on wide screens, data-my/mdim on phones."""
    signup = SIGNUP in ("open", "approve")
    start = (f'<a class="btn" href="/signup">{t("Start free")}</a>' if signup else f'<a class="btn" href="/login">{t("Sign in")}</a>')
    hero = f"""<section class="scene hero" data-form="0" data-x="1.22" data-y=".04" data-s=".6" data-my=".62" data-mdim=".8"><div class="wrap"><div class="copy">
<h1 data-split>{t("A butler that lives on your computer.")}</h1>
<p class="lede rv" style="--d:350ms">{t("Ask from your phone. Alfred checks the servers, finds the file, writes the report and reminds you at five, on your own machine, and asks before it changes anything.")}</p>
<div class="ctas rv" style="--d:500ms">{start}<a class="btn ghost" href="#prices">{t("See prices")}</a></div>
<p class="fine rv" style="--d:600ms">{t("Free to start. No card needed.")}</p></div></div>
<a class="cue" href="#ask"><span>{t("Scroll to see how it works")}</span><i></i></a></section>"""
    asks = [("Make a PDF of this week's commits for the team.", "A tidy two-page summary, sent to your phone."),
            ("Remind me at 5 to call the bank.", "At five, your phone and your computer both ring."),
            ("Why is the site slow today?", "It checks the server, the database and the logs, then tells you what it found and what would fix it."),
            ("Find the contract I signed in March.", "It searches your files and sends you the one you mean.")]
    asks_html = "".join(f'<li class="rv" style="--d:{i * 90}ms"><q>{t(a)}</q><p>{t(b)}</p></li>' for i, (a, b) in enumerate(asks))
    what = f"""<section class="scene flip" id="ask" data-form="1" data-x="-1.1" data-y=".02" data-s=".6"><div class="wrap"><div class="copy">
<h2 data-split>{t("Say it the way you'd say it to a person.")}</h2>
<p class="intro rv">{t("Alfred understands plain requests in English, Persian, Arabic and Turkish, and works with what's on your computer: files, terminals, servers, your calendar of reminders.")}</p>
<ul class="asks">{asks_html}</ul></div></div></section>"""
    phone = f"""<div class="phone rv" aria-label="{t("An example conversation with Alfred")}"><div class="screen" id="demo">
<div class="bar"><img class="mk" src="/brand/mark.svg" alt="" width="22" height="22"><b>Alfred</b><span>{t("on your computer")}</span></div>
<div class="msg you" data-step>{t("Is anything wrong with the servers?")}</div>
<div class="msg alf" data-step>{t("payments-api keeps restarting: it runs out of memory. Giving it 1 GB fixes it.")}</div>
<div class="ask msg" data-step><p>{t("Raise payments-api to 1 GB and restart it?")}</p><div class="row">
<button class="btn" type="button" data-answer="yes">{t("Approve")}</button><button class="btn ghost" type="button" data-answer="no">{t("Not now")}</button></div></div>
<div class="msg alf done" id="demo-yes" hidden>{t("Done. All 3 copies are running, no restarts since.")}</div>
<div class="msg alf" id="demo-no" hidden>{t("Left as it is. I'll keep an eye on it and tell you if it gets worse.")}</div>
</div></div>"""
    levels = [("Watch only", "Alfred can look at anything but changes nothing."),
              ("Ask first", "It does the reading on its own and asks you before every change."),
              ("Trusted", "Routine work runs without asking; anything risky still waits for you.")]
    lv = "".join(f'<li class="rv{" pick" if i == 1 else ""}" style="--d:{i * 90}ms"><h3>{t(a)}</h3><p>{t(b)}</p></li>' for i, (a, b) in enumerate(levels))
    charge = f"""<section class="scene charge" data-form="2" data-x="1.2" data-y=".04" data-s=".66" data-dim=".95" data-my=".2" data-mdim=".38"><div class="wrap"><div class="copy">
<h2 data-split>{t("You stay in charge.")}</h2>
<p class="intro rv">{t("When Alfred wants to change something, your phone shows exactly what and waits for your answer. Pick how careful it should be; most people start with Ask first.")}</p>
<ul class="levels">{lv}</ul></div>{phone}</div></section>"""
    plats = [f'<li><span>{p["name"]}</span><span>{t("Ready to download") if latest(key) else t("Coming soon")}</span></li>' for key, p in PLATFORMS.items()]
    plats.append(f'<li><span>iPhone</span><span>{t("Home Screen app, set up from your computer")}</span></li>')
    brains = [("Alfred's own brain", "Included with every plan"), ("Your Claude account", "Pro or Max"),
              ("Your ChatGPT account", "Through Codex"), ("Any API key", "Anthropic, OpenAI, DeepSeek, OpenRouter")]
    br = "".join(f"<li><span>{t(a)}</span><span>{t(b)}</span></li>" for a, b in brains)
    where = f"""<section class="scene flip where" data-form="3" data-x="-1.3" data-y=".02" data-s=".54"><div class="wrap"><div class="copy">
<h2 data-split>{t("On every screen you own.")}</h2>
<p class="intro rv">{t("Install it on your computer once. It keeps itself up to date, and your phone pairs with a code.")}</p>
<div class="duo"><div class="rv"><h3>{t("Apps")}</h3><ul class="list">{"".join(plats)}</ul></div>
<div class="rv" style="--d:120ms"><h3>{t("Comes with a brain. Or bring yours.")}</h3><ul class="list">{br}</ul></div></div></div></div></section>"""
    prices = f"""<section class="scene prices" id="prices" data-form="4" data-s="1" data-dim=".5" data-my="0" data-mdim=".35"><div class="wrap">
<h2 data-split>{t("Simple prices.")}</h2>
<p class="intro rv">{t("Start free. Upgrade when you want more each day, or to reach your computer from anywhere.")}</p><div class="rv">{pricing()}</div></div></section>"""
    faqs = [("Where does Alfred run?", "On your own computer. Your phone is a remote control for it, so your files and servers stay where they are."),
            ("Who sees my messages?", "With Alfred's own brain, your messages pass through our server to the model and aren't kept. With your own Claude, ChatGPT or API key, they go straight to that service."),
            ("Can it break something?", "Not without you. Before any change it shows you exactly what it will do and waits for your approval, unless you've chosen to trust it with routine work."),
            ("How do I pay?", "With USDT on the TRON network, confirmed in about a minute. Prefer a bank transfer or another way? Ask from your account page and we'll arrange it."),
            ("What happens when my plan ends?", "Nothing renews by itself. You're back on Free, with everything still working at the free daily allowance.")]
    fq = "".join(f'<details class="rv" style="--d:{i * 70}ms"><summary>{t(q)}</summary><p>{t(a)}</p></details>' for i, (q, a) in enumerate(faqs))
    faq = f"""<section class="scene faqs" data-form="4" data-x=".9" data-s="1.15" data-dim=".4" data-my="0" data-mdim=".3"><div class="wrap">
<h2 data-split>{t("Questions people ask.")}</h2><div class="faq">{fq}</div></div></section>"""
    closing = f"""<section class="scene closing" data-form="0" data-y=".64" data-s=".42" data-my=".5" data-mdim=".95"><div class="wrap">
<h2 data-split>{t("Let Alfred take the next one.")}</h2>
<p class="rv">{t("Sign up in a minute, install it on your computer, pair your phone.")}</p><div class="rv" style="--d:150ms">{start}</div></div></section>"""
    sky = '<canvas id="sky" aria-hidden="true"></canvas><div class="scroll-line" aria-hidden="true"></div>'
    body = f'{sky}<div class="land">{hero}{what}{charge}{where}{prices}{faq}{closing}</div><script src="/land/land.js" defer></script>'
    head = f"<script>document.documentElement.classList.add('js')</script><style>{LAND_CSS}</style>"
    return page(t("Alfred: a butler that lives on your computer"), body, full=True, index=True, head=head)


@app.get("/")
async def home(request: Request):
    u = session_user(request)
    if not u:
        return landing()
    rows = []
    for key, p in PLATFORMS.items():
        r = latest(key)
        req, steps = (t(x) for x in HOW[key])
        if r:
            steps = steps.replace("FILE", html.escape(r["file"]))
            btn = f'<a class="btn" href="/download/{key}">{t("Download for {name}", name=p["name"])}</a>'
            meta = f'{t("Version")} {html.escape(r["version"])}, {fmt_size(r["size"])}'
        else:
            btn = f'<span class="btn" aria-disabled="true">{t("Coming soon")}</span>'
            meta = t("Not published yet")
        rows.append(f'<li><div><h3>{p["name"]}</h3><div class="meta">{meta}</div></div><p>{req} {steps}</p>{btn}</li>')
    rows.append(f'<li><div><h3>iPhone</h3><div class="meta">{t("Home Screen app")}</div></div><p>{t(IPHONE)}</p>'
                f'<span class="btn" aria-disabled="true">{t("Set up from your computer")}</span></li>')
    copied, copy = t("Copied"), t("Copy")
    body = (f'<div class="dash-head"><h1>{t("Hello, {name}.", name=html.escape(u["username"]))}</h1><p class="meta" style="margin:0;max-width:34em">{t(INTRO)}</p></div>'
            f'{plan_section(u)}'
            f'<section class="panel"><h2 style="margin-bottom:6px">{t("Install Alfred")}</h2><ul class="platforms">{"".join(rows)}</ul></section>'
            f'<section class="panel"><h2 style="margin-bottom:10px">{t("Your key")}</h2><p class="meta">{t(KEY_NOTE)}</p>'
            f'<div class="keybox"><input class="mono" id="k" value="{html.escape(u["ukey"])}" readonly onclick="this.select()" aria-label="{t("Your key")}">'
            f'<button class="btn small" type="button" onclick="navigator.clipboard.writeText(document.getElementById(\'k\').value);'
            f'this.textContent=\'{copied}\'">{copy}</button></div></section>')
    return page("Alfred", body, u)


def plan_section(u) -> str:
    plan = billing.plan_of(u)
    info = billing.PLANS[plan]
    r = used_today(u["id"])
    allow = allowance(u)
    used = r["requests"] if r else 0
    until = " " + t("until {day}", day=fmt_day(u["plan_until"])) if plan in billing.SOLD else ""
    today_line = t("Today: {used} of {limit} brain requests", used=used, limit=allow)
    pct = min(100, round(100 * used / allow)) if allow else 0
    head = (f'<section class="panel"><div class="plan-now"><h2>{t("Your plan: {plan}", plan=t(info["label"]))}{until}</h2>'
            f'<div class="meter"><span class="meta">{today_line}</span><div class="track" role="progressbar" aria-valuenow="{used}" aria-valuemin="0" '
            f'aria-valuemax="{allow}" aria-label="{today_line}"><div class="fill" style="width:{pct}%"></div></div></div></div>')
    if plan == "office":
        return head + "<p class=meta style='margin:14px 0 0'>" + t("Your Alfred uses the office model. Nothing to pay.") + "</p></section>"
    usdt_on = bool(billing.ADDRESS)
    offers = []
    for key in billing.SOLD:
        p = billing.PLANS[key]
        terms = "".join(f'<option value="{m}">{t("{n} months", n=m) if m > 1 else t("1 month")}: {billing.price(key, m)} USDT'
                        + (" (" + t("2 months free") + ")" if m == 12 else "") + "</option>" for m in billing.TERMS)
        verb = t("Extend {plan}", plan=t(p["label"])) if key == plan else t("Get {plan}", plan=t(p["label"]))
        buttons = ((f'<button class="btn small" formaction="/billing/checkout">{verb}: {t("pay with USDT")}</button> ' if usdt_on else "")
                   + f'<button class="btn small{" ghost" if usdt_on else ""}" formaction="/billing/manual">{t("Ask to pay another way") if usdt_on else verb}</button>')
        perks = "".join(f"<li>{x}</li>" for x in tier_list(key)[:2])
        offers.append(f'<form method="post" action="/billing/manual" class="offer{" lead" if key == "pro" else ""}"><h3>{t(p["label"])}: {t("{usd} USDT a month", usd=p["usd"])}</h3>'
                      f'<ul class="meta" style="margin:6px 0 0;padding-inline-start:18px">{perks}</ul><input type="hidden" name="plan" value="{key}">'
                      f'<select name="months" aria-label="{t("How long")}">{terms}</select><div class="row">{buttons}</div></form>')
    ways = ([t("Pay with USDT on TRON (TRC20). Your plan starts as soon as the payment is confirmed, about a minute.")] if usdt_on else []) + \
           [t(MANUAL_NOTE)]
    contact = f'<p class="meta" style="margin:14px 0 0">{t("Or reach us directly: {contact}", contact=html.escape(PAY_CONTACT))}</p>' if PAY_CONTACT else ""
    return head + f'<div class="offers">{"".join(offers)}</div><p class="meta" style="margin:16px 0 0">{" ".join(ways)}</p>{contact}</section>'


MANUAL_NOTE = ("Prefer another way to pay, like a bank transfer? Ask, and we'll write to you to arrange it; "
               "your plan starts once we've received the payment.")
# Manual payments: who gets the request, and what people see as a way to reach you (any text: an email, a Telegram handle).
ADMIN_EMAIL = os.environ.get("HUB_ADMIN_EMAIL", "").strip()
PAY_CONTACT = os.environ.get("HUB_PAY_CONTACT", "").strip()


@app.post("/billing/manual")
async def manual_request(request: Request):
    """Pay another way: saved for the admin page and emailed to the admin, who sets the plan by hand once paid."""
    u = need_user(request)
    form = await request.form()
    plan = str(form.get("plan", ""))
    try:
        months = int(str(form.get("months", "1")) or 1)
    except ValueError:
        months = 0
    if plan not in billing.SOLD or months not in billing.TERMS:
        return back("/", e=t("Pick a plan and a term."))
    now = int(time.time())
    with closing(db()) as c, c:
        if c.execute("SELECT COUNT(*) FROM pay_requests WHERE user_id=? AND done=0", (u["id"],)).fetchone()[0] >= 3:
            return back("/", e=t("You already asked; we'll be in touch soon."))
        c.execute("INSERT INTO pay_requests(user_id,plan,months,usd,created) VALUES(?,?,?,?,?)",
                  (u["id"], plan, months, billing.price(plan, months), now))
    if ADMIN_EMAIL:
        lines = [f"{u['username']} wants {billing.PLANS[plan]['label']} for {months} month(s): {billing.price(plan, months)} USDT or the same in another currency.",
                 f"Their email: {u['email'] or '(none on file)'}",
                 "", f"Once they've paid, set their plan on {SITE}/admin (Set plan, days: {months * 30}) and mark the request done."]
        await send_mail(ADMIN_EMAIL, f"Alfred: {u['username']} wants to pay for {billing.PLANS[plan]['label']}", "\n".join(lines))
    reach = u["email"] or t("the contact details on your account")
    return back("/", ok=t("Sent. We'll write to you at {email} to arrange the payment.", email=reach))


# ---------- billing ----------
@app.post("/billing/checkout")
async def checkout(request: Request):
    u = need_user(request)
    form = await request.form()
    try:
        with closing(db()) as c, c:
            inv = billing.create(c, u["id"], str(form.get("plan", "")), int(str(form.get("months", "1")) or 1))
    except ValueError as ex:
        return back("/", e=str(ex))
    return RedirectResponse(f"/billing/{inv['id']}", 303)


def plan_words(plan: str, months: int) -> str:
    return f'{t(billing.PLANS[plan]["label"])}, {t("{n} months", n=months) if months > 1 else t("1 month")}'


@app.get("/billing/{inv_id}")
async def invoice_page(inv_id: str, request: Request):
    u = need_user(request)
    with closing(db()) as c:
        inv = c.execute("SELECT * FROM invoices WHERE id=? AND user_id=?", (inv_id, u["id"])).fetchone()
    if not inv:
        raise HTTPException(404, "Not found")
    what = plan_words(inv["plan"], inv["months"])
    amount = billing.usdt(inv["micro"])
    back_btn = f'<p><a class="btn" href="/">{t("Back")}</a></p>'
    if inv["status"] == "paid":
        return card_page(t("Paid"), f'<h2>{t("Paid. Thank you.")}</h2><p>{t("{what} is on. Your Alfred has its new allowance right away.", what=what)}</p>{back_btn}', user=u)
    left = inv["expires"] - int(time.time())
    if inv["status"] == "expired" or left <= 0:
        return card_page(t("Expired"), f'<h2>{t("This payment request expired")}</h2><p>{t(EXPIRED)}</p>{back_btn}', user=u)
    copy = (f'<button class="btn small" type="button" onclick="navigator.clipboard.writeText(this.previousElementSibling.value);'
            f'this.textContent=\'{t("Copied")}\'">{t("Copy")}</button>')
    body = (f'<meta http-equiv="refresh" content="20"><div class="login" style="margin-top:0;max-width:520px"><div class="card">'
            f'<h2>{t("Pay {amount} USDT", amount=amount)}</h2><p class="meta">{what}. {t("Waiting for your payment; this page updates by itself.")}</p>'
            f'<div class="qr" aria-hidden="true">{billing.qr_svg(inv["address"])}</div>'
            f'<label>{t("Network")}</label><p><b>TRON (TRC20)</b>. {t("Only USDT on TRON reaches this address; other networks are lost.")}</p>'
            f'<label>{t("Amount, exactly")}</label><div class="keybox"><input class="mono" value="{amount}" readonly onclick="this.select()" aria-label="{t("Amount, exactly")}">{copy}</div>'
            f'<p class="meta">{t(EXACT)}</p>'
            f'<label>{t("To address")}</label><div class="keybox"><input class="mono" value="{html.escape(inv["address"])}" readonly onclick="this.select()" aria-label="{t("To address")}">{copy}</div>'
            f'<p class="meta">{t("Open for {n} more minutes.", n=max(1, left // 60))}</p></div></div>')
    return page(t("Pay") + " · Alfred", body, u)


EXPIRED = "If you already sent the money, it will still be found for two more hours. Otherwise start again from your page."
EXACT = ("Send exactly this amount: the last digits tell us it's yours. If your wallet adds a fee, make sure the amount that "
         "arrives is this.")


def send_file(platform: str, name: str) -> Response:
    headers = {"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "private, no-store"}
    if DIRECT:
        return FileResponse(DATA / "files" / platform / name, media_type=PLATFORMS[platform]["type"], headers=headers)
    return Response(headers={**headers, "X-Accel-Redirect": f"/_files/{platform}/{name}", "Content-Type": PLATFORMS[platform]["type"]})


@app.get("/download/{platform}")
async def download(platform: str, request: Request):
    need_user(request)
    if platform not in PLATFORMS:
        raise HTTPException(404, "Not found")
    r = latest(platform)
    if not r:
        raise HTTPException(404, "Not published yet")
    return send_file(platform, r["file"])


# ---------- account ----------
@app.get("/account")
async def account(request: Request, ok: str = "", e: str = ""):
    u = need_user(request)
    state = (t("confirmed") if u["verified"] else t("not confirmed yet")) if u["email"] else t("none yet")
    body = f"""<div class="login" style="margin-top:0"><div class="card"><h2>{t("Email")}</h2>
<p class="meta">{html.escape(u["email"] or "")} ({state}). {t("Used to sign in and to reset your password.")}</p>
<form method="post" action="/account/email"><label for="em">{t("New email")}</label><input id="em" name="email" type="email" required autocomplete="email">
<p style="margin-top:18px"><button class="btn">{t("Save")}</button></p></form></div>
<div class="card" style="margin-top:16px"><h2>{t("Change your password")}</h2>
<form method="post" action="/account/password"><label>{t("Current password")}</label><input type="password" name="old" required autocomplete="current-password">
<label>{t("Password (8+ characters)")}</label><input type="password" name="new" required minlength="8" autocomplete="new-password">
<p style="margin-top:18px"><button class="btn">{t("Save")}</button></p></form></div>{computers_card(u)}</div>"""
    return page(t("Account") + " · Alfred", body, u, flash=ok or e, err=bool(e))


def computers_card(u) -> str:
    """The connection centre on the hub: each computer that reaches out through the relay, and its address."""
    if not billing.PLANS[billing.plan_of(u)].get("relay"):
        return f'<div class="card" style="margin-top:16px"><h2>{t("Your computers")}</h2><p class="meta">{t("Reaching your computer from anywhere (the relay) is part of the Pro plan.")}</p></div>'
    with closing(db()) as c:
        rows = c.execute("SELECT * FROM computers WHERE user_id=? ORDER BY last_seen DESC", (u["id"],)).fetchall()
    items = ""
    for r in rows:
        on = relay.online(r["rid"])
        when = datetime.fromtimestamp(r["last_seen"] or r["created"], timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        state = f'<b style="color:#5fd38d">{t("online")}</b>' if on else f'{t("offline")}, {t("last seen {when}", when=when)}'
        items += f"""<li style="margin:12px 0"><b>{html.escape(r["name"] or "Computer")}</b> · {state}<br>
<a href="{relay.url_of(r["rid"])}" dir="ltr">{relay.url_of(r["rid"])}</a>
<form method="post" action="/account/computers/{r["rid"]}/forget" style="display:inline" onsubmit="return confirm(this.dataset.q)" data-q="{html.escape(t("Forget this computer? Its address stops working; it gets a new one the next time it connects."))}">
<button class="btn ghost" style="padding:4px 10px;margin-inline-start:8px">{t("Forget")}</button></form></li>"""
    inner = f'<ul style="list-style:none;padding:0;margin:0">{items}</ul>' if items else \
        f'<p class="meta">{t("None yet. In Alfred on your computer, open Devices and turn on Reach from anywhere.")}</p>'
    return f"""<div class="card" style="margin-top:16px"><h2>{t("Your computers")}</h2>
<p class="meta">{t("Open a computer's address on your phone to use Alfred away from home. Your phone still needs to be paired with that computer.")}</p>{inner}</div>"""


@app.post("/account/computers/{rid}/forget")
async def account_forget_computer(rid: str, request: Request):
    u = need_user(request)
    with closing(db()) as c, c:
        gone = c.execute("DELETE FROM computers WHERE rid=? AND user_id=?", (rid, u["id"])).rowcount
    if gone:
        await relay.kick(rid, 4410)
    return back("/account", ok=t("Forgotten. Its old address no longer works.") if gone else "")


# ---------- relay: a computer's link to the hub (relay.py) ----------
MAX_COMPUTERS = 10


@app.websocket("/relay/link")
async def relay_link(ws: WebSocket):
    """A computer's Alfred opens this with the person's key and keeps it open; its address goes in the hello."""
    key = ws.headers.get("authorization", "").removeprefix("Bearer ").strip()
    cid = re.sub(r"[^A-Za-z0-9_.-]", "", ws.headers.get("x-alfred-computer", ""))[:64]
    name = re.sub(r"[\x00-\x1f<>]", "", ws.headers.get("x-alfred-name", "")).strip()[:60] or "Computer"
    await ws.accept()
    now = int(time.time())
    with closing(db()) as c, c:
        u = c.execute("SELECT * FROM users WHERE ukey=? AND disabled=0", (key,)).fetchone() if key else None
        if not u or not cid:
            await ws.close(code=4401)  # no key, or not a valid one
            return
        if not billing.PLANS[billing.plan_of(u)].get("relay"):
            await ws.close(code=4402)  # the plan doesn't include the relay
            return
        row = c.execute("SELECT rid FROM computers WHERE user_id=? AND cid=?", (u["id"], cid)).fetchone()
        if row:
            rid = row["rid"]
        elif c.execute("SELECT COUNT(*) FROM computers WHERE user_id=?", (u["id"],)).fetchone()[0] >= MAX_COMPUTERS:
            await ws.close(code=4429)
            return
        else:
            rid = relay.new_rid()
            c.execute("INSERT INTO computers(rid, user_id, cid, name, created) VALUES(?,?,?,?,?)", (rid, u["id"], cid, name, now))
        c.execute("UPDATE computers SET name=?, last_seen=? WHERE rid=?", (name, now, rid))
        c.execute("UPDATE users SET last_seen=? WHERE id=?", (now, u["id"]))
    await ws.send_text(json.dumps({"t": "hello", "rid": rid, "url": relay.url_of(rid)}))
    try:
        await relay.serve(relay.Link(ws, rid, u["id"]))
    finally:
        with closing(db()) as c, c:
            c.execute("UPDATE computers SET last_seen=? WHERE rid=?", (int(time.time()), rid))


@app.post("/account/email")
async def account_email(request: Request):
    u = need_user(request)
    form = await request.form()
    email = str(form.get("email", "")).strip()
    if not EMAIL_RE.match(email):
        return back("/account", e=t("That email address doesn't look right."))
    with closing(db()) as c, c:
        if c.execute("SELECT 1 FROM users WHERE email=? COLLATE NOCASE AND id<>?", (email, u["id"])).fetchone():
            return back("/account", e=t("There's already an account with that email. Sign in, or reset your password."))
        if not SMTP["host"]:
            c.execute("UPDATE users SET email=?, verified=1 WHERE id=?", (email, u["id"]))
            return back("/account", ok=t("Saved."))
        token = make_token(c, u["id"], "verify", 48, email)
    sent = await send_mail(email, t("Confirm your email for Alfred"),
                           t("Hello {name},\n\nOpen this link to confirm your email and start using Alfred:\n{link}\n\nIt works for 48 hours. If you didn't sign up, ignore this email.",
                             name=u["username"], link=f"{SITE}/verify/{token}"))
    return back("/account", ok=t("We sent a link to {email}. Open it to finish.", email=email) if sent else "",
                e="" if sent else t("We couldn't send the email just now. Try again in a few minutes."))


@app.post("/account/password")
async def account_password(request: Request):
    u = need_user(request)
    form = await request.form()
    if not check_pw(str(form.get("old", "")), u["pw"]):
        return back("/account", e=t("Your current password isn't right."))
    new = str(form.get("new", ""))
    if len(new) < 8:
        return back("/account", e=t("Passwords need at least 8 characters."))
    with closing(db()) as c, c:
        c.execute("UPDATE users SET pw=? WHERE id=?", (hash_pw(new), u["id"]))
    return back("/account", ok=t("Password changed."))


# ---------- admin ----------
@app.get("/admin")
async def admin(request: Request, ok: str = "", e: str = ""):
    me = need_admin(request)
    with closing(db()) as c:
        users = c.execute("SELECT * FROM users ORDER BY pending DESC, created").fetchall()
        used = {r["user_id"]: r for r in c.execute("SELECT * FROM llm_use WHERE day=?", (today(),))}
        rels = c.execute("SELECT * FROM releases ORDER BY created DESC LIMIT 12").fetchall()
        invs = c.execute("SELECT invoices.*, users.username FROM invoices LEFT JOIN users ON users.id=invoices.user_id "
                         "ORDER BY created DESC LIMIT 20").fetchall()
        strays = c.execute("SELECT * FROM payments WHERE invoice IS NULL ORDER BY at DESC LIMIT 10").fetchall()
        asks = c.execute("SELECT pay_requests.*, users.username, users.email FROM pay_requests LEFT JOIN users ON users.id=pay_requests.user_id "
                         "WHERE done=0 ORDER BY created").fetchall()
    rows = []
    for u in users:
        uid, name = u["id"], html.escape(u["username"])
        tags = ('<span class="pill sig">admin</span> ' if u["admin"] else "") + \
            ('<span class="pill sig">waiting</span>' if u["pending"] else '<span class="pill">disabled</span>' if u["disabled"] else "") + \
            (f'<div class="meta">{html.escape(u["email"])}{"" if u["verified"] else " (not confirmed)"}</div>' if u["email"] else "")
        seen = fmt_day(u["last_seen"]) if u["last_seen"] else "never"
        acts = [f'<form method="post" action="/admin/users/{uid}/password" class="row"><input name="password" type="password" placeholder="New password" minlength="8" style="width:150px" required aria-label="New password for {name}"><button class="btn ghost small">Set</button></form>',
                f'<form method="post" action="/admin/users/{uid}/key"><button class="btn ghost small" title="The old key stops working">New update key</button></form>']
        if u["pending"]:
            acts.insert(0, f'<form method="post" action="/admin/users/{uid}/approve"><button class="btn small">Approve</button></form>')
        elif uid != me["id"]:
            acts.append(f'<form method="post" action="/admin/users/{uid}/{"enable" if u["disabled"] else "disable"}"><button class="btn ghost small">{"Enable" if u["disabled"] else "Disable"}</button></form>')
            acts.append(f'<form method="post" action="/admin/users/{uid}/delete" onsubmit="return confirm(\'Delete {name}?\')"><button class="btn danger small">Delete</button></form>')
        plan = billing.plan_of(u)
        opts = "".join(f'<option value="{k}" {"selected" if k == plan else ""}>{v["label"]}</option>' for k, v in billing.PLANS.items())
        acts.append(f'<form method="post" action="/admin/users/{uid}/plan" class="row"><select name="plan" aria-label="Plan for {name}" style="width:auto">{opts}</select>'
                    f'<input name="days" inputmode="numeric" pattern="[0-9]*" placeholder="days" style="width:64px" title="For Pro and Team: days from now (default 30)" aria-label="Days">'
                    f'<button class="btn ghost small">Set plan</button></form>')
        u_today = used.get(uid)
        allow = allowance(u)
        brain = (f'{u_today["requests"] if u_today else 0} of {allow}' if allow else "off")
        acts.append(f'<form method="post" action="/admin/users/{uid}/llm" class="row"><input name="daily" inputmode="numeric" pattern="[0-9]*" '
                    f'placeholder="{billing.PLANS[plan]["daily"]}" value="{"" if u["llm_daily"] is None else u["llm_daily"]}" style="width:80px" '
                    f'title="Brain requests a day. Empty: the plan\'s ({billing.PLANS[plan]["daily"]}). 0: off." aria-label="Brain allowance for {name}">'
                    f'<button class="btn ghost small">Set allowance</button></form>')
        until = f', until {fmt_day(u["plan_until"])}' if plan in billing.SOLD else ""
        rows.append(f'<tr><td><b>{name}</b> {tags}<div class="meta">{billing.PLANS[plan]["label"]}{until}</div></td><td class="meta">{seen}</td><td class="meta">{brain}</td><td><div class="row">{"".join(acts)}</div></td></tr>')
    rel_rows = "".join(f'<tr><td>{PLATFORMS[r["platform"]]["name"]}</td><td class="mono">{html.escape(r["version"])}</td>'
                       f'<td>{fmt_size(r["size"])}</td><td class="meta">{fmt_day(r["created"])}</td></tr>' for r in rels if r["platform"] in PLATFORMS) \
        or '<tr><td colspan="4" class="meta">Nothing published yet.</td></tr>'
    body = f"""<div class="hero"><h1 style="font-size:34px">People</h1><p>{ {"open": "Anyone can sign up with a confirmed email.", "approve": "People who sign up wait here until you approve them.", "off": "Only the people you add here can sign in."}.get(SIGNUP, "")} {sum(1 for x in users if x["pending"])} waiting.</p></div>
<div class="card"><form method="post" action="/admin/users" class="row" style="align-items:end">
<div style="flex:1;min-width:150px"><label for="nu">Username</label><input id="nu" name="username" required pattern="[A-Za-z0-9_.\\-]{{2,32}}"></div>
<div style="flex:1;min-width:150px"><label for="np">Password (8+)</label><input id="np" name="password" type="password" minlength="8" required></div>
<div><label for="npl">Plan</label><select id="npl" name="plan" style="width:auto">{"".join(f'<option value="{k}">{v["label"]}</option>' for k, v in billing.PLANS.items())}</select></div>
<div><label><input type="checkbox" name="admin" value="1" style="width:auto"> Admin</label></div>
<div><button class="btn">Add person</button></div></form></div>
<div class="card" style="margin-top:16px"><table><tr><th>Person</th><th>Last seen</th><th>Brain today</th><th></th></tr>{''.join(rows)}</table></div>
{manual_table(asks)}<section><h3>Payments</h3><div class="card">{payments_table(invs, strays)}</div></section>
<section><h3>Releases</h3><div class="card"><table><tr><th>Platform</th><th>Version</th><th>Size</th><th>Published</th></tr>{rel_rows}</table></div></section>"""
    return page("Admin · Alfred", body, me, flash=ok or e, err=bool(e))


def manual_table(asks) -> str:
    if not asks:
        return ""
    rows = "".join(
        f'<tr><td><b>{html.escape(a["username"] or "?")}</b><div class="meta">{html.escape(a["email"] or "no email")}</div></td>'
        f'<td>{billing.PLANS[a["plan"]]["label"]}, {a["months"]} mo</td><td class="mono">{a["usd"]} USDT</td><td class="meta">{fmt_day(a["created"])}</td>'
        f'<td><form method="post" action="/admin/requests/{a["id"]}/done"><button class="btn ghost small" title="After setting their plan above">Done</button></form></td></tr>'
        for a in asks)
    return (f'<section><h3>Asked to pay another way</h3><div class="card"><p class="meta">Contact them, and once they have paid, use '
            f'<b>Set plan</b> on their row above (days: 30 per month), then mark the request done.</p>'
            f'<table><tr><th>Person</th><th>What</th><th>Price</th><th>Asked</th><th></th></tr>{rows}</table></div></section>')


@app.post("/admin/requests/{req_id}/done")
async def admin_request_done(req_id: int, request: Request):
    need_admin(request)
    with closing(db()) as c, c:
        c.execute("UPDATE pay_requests SET done=1 WHERE id=?", (req_id,))
    return back("/admin", ok="Request marked done.")


def payments_table(invs, strays) -> str:
    if not billing.ADDRESS:
        return '<p class="meta">USDT payments are off. Set HUB_USDT_TRC20 (your TRON wallet address) in .env to turn them on.</p>'
    rows = []
    for i in invs:
        mark = (f'<form method="post" action="/admin/invoices/{html.escape(i["id"])}/paid" onsubmit="return confirm(\'Mark paid and give the plan?\')">'
                f'<button class="btn ghost small">Mark paid</button></form>') if i["status"] != "paid" else \
            (f'<span class="mono meta" title="{html.escape(i["txid"] or "")}">{html.escape((i["txid"] or "by hand")[:10])}</span>')
        rows.append(f'<tr><td>{html.escape(i["username"] or "?")}</td><td>{billing.PLANS[i["plan"]]["label"]}, {i["months"]} mo</td>'
                    f'<td class="mono">{billing.usdt(i["micro"])}</td><td>{i["status"]}</td><td class="meta">{fmt_day(i["created"])}</td><td>{mark}</td></tr>')
    stray = "".join(f'<li class="mono">{billing.usdt(t["micro"])} USDT from {html.escape(t["sender"] or "?")} on {fmt_day(t["at"])} '
                    f'({html.escape(t["txid"][:12])}…)</li>' for t in strays)
    return (f'<p class="meta">USDT (TRC20) to <span class="mono">{html.escape(billing.ADDRESS)}</span>, checked every 30 seconds while requests wait.</p>'
            + (f'<table><tr><th>Person</th><th>What</th><th>USDT</th><th>Status</th><th>Asked</th><th></th></tr>{"".join(rows)}</table>' if rows
               else '<p class="meta">No payments yet.</p>')
            + (f'<h3>Payments that matched nothing</h3><p class="meta">Wrong amount or too late. Find the person and mark their request paid.</p><ul>{stray}</ul>' if stray else ""))


@app.post("/admin/invoices/{inv_id}/paid")
async def admin_paid(inv_id: str, request: Request):
    need_admin(request)
    try:
        with closing(db()) as c, c:
            billing.settle(c, inv_id, note="marked paid by an admin")
    except ValueError as ex:
        return back("/admin", e=str(ex))
    return back("/admin", ok="Marked paid; their plan is on.")


@app.post("/admin/users")
async def admin_add(request: Request):
    need_admin(request)
    form = await request.form()
    try:
        add_user(str(form.get("username", "")).strip(), str(form.get("password", "")), form.get("admin") == "1",
                 str(form.get("plan", "free")))
    except ValueError as ex:
        return back("/admin", e=str(ex))
    return back("/admin", ok="Added.")


@app.post("/admin/users/{uid}/{action}")
async def admin_act(uid: int, action: str, request: Request):
    me = need_admin(request)
    form = await request.form()
    kick = False
    with closing(db()) as c, c:
        if not c.execute("SELECT 1 FROM users WHERE id=?", (uid,)).fetchone():
            raise HTTPException(404, "No such person")
        if action == "password":
            pw = str(form.get("password", ""))
            if len(pw) < 8:
                return back("/admin", e="Use at least 8 characters.")
            c.execute("UPDATE users SET pw=? WHERE id=?", (hash_pw(pw), uid))
            c.execute("DELETE FROM sessions WHERE user_id=? AND user_id<>?", (uid, me["id"]))
        elif action == "llm":
            v = str(form.get("daily", "")).strip()
            if v and not v.isdigit():
                return back("/admin", e="The allowance is a whole number, or empty for the default.")
            c.execute("UPDATE users SET llm_daily=? WHERE id=?", (int(v) if v else None, uid))
        elif action == "plan":
            plan = str(form.get("plan", ""))
            if plan not in billing.PLANS:
                return back("/admin", e="Pick a plan.")
            days = str(form.get("days", "")).strip()
            if days and not days.isdigit():
                return back("/admin", e="Days is a whole number.")
            until = int(time.time()) + int(days or 30) * 86400 if plan in billing.SOLD else None
            c.execute("UPDATE users SET plan=?, plan_until=? WHERE id=?", (plan, until, uid))
            kick = True  # a plan without the relay: the computer reconnects and is told why
        elif action == "approve":
            c.execute("UPDATE users SET pending=0, disabled=0 WHERE id=?", (uid,))
        elif action == "key":
            c.execute("UPDATE users SET ukey=? WHERE id=?", (new_key(), uid))
            kick = True
        elif action in ("disable", "enable", "delete") and uid != me["id"]:
            kick = True
            if action == "delete":
                c.execute("DELETE FROM users WHERE id=?", (uid,))
                c.execute("DELETE FROM computers WHERE user_id=?", (uid,))
                c.execute("DELETE FROM pay_requests WHERE user_id=?", (uid,))
            else:
                c.execute("UPDATE users SET disabled=? WHERE id=?", (int(action == "disable"), uid))
            c.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
        else:
            raise HTTPException(400, "Not allowed")
    if kick:  # an old key, or a person who may no longer use Alfred: their computers' links close now
        await relay.kick_user(uid)
    return back("/admin", ok="Done.")


# ---------- installed Alfreds ----------
@app.get("/api/release/latest")
async def api_latest(request: Request, platform: str = "linux"):
    key_user(request)
    r = latest(platform) if platform in PLATFORMS else None
    if not r:
        raise HTTPException(404, "Nothing published")
    return {"manifest": r["manifest"], "sig": r["sig"]}


@app.get("/api/release/file/{name}")
async def api_file(name: str, request: Request):
    key_user(request)
    with closing(db()) as c:
        r = c.execute("SELECT platform, file FROM releases WHERE file=?", (name,)).fetchone()
    if not r:
        raise HTTPException(404, "No such release")
    return send_file(r["platform"], r["file"])


# ---------- the free brain ----------
def today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def allowance(u) -> int:
    return billing.PLANS[billing.plan_of(u)]["daily"] if u["llm_daily"] is None else int(u["llm_daily"])


def upstream(u) -> tuple[str, str, str]:
    """(url, key, model): the office cluster for colleagues, the paid service for everyone else."""
    if billing.PLANS[billing.plan_of(u)]["brain"] == "office":
        return LLM_URL, LLM_KEY, LLM_MODEL
    return PAID_URL, PAID_KEY, PAID_MODEL


def used_today(uid: int) -> sqlite3.Row | None:
    with closing(db()) as c:
        return c.execute("SELECT * FROM llm_use WHERE user_id=? AND day=?", (uid, today())).fetchone()


def count(uid: int, requests: int = 0, tokens: int = 0) -> None:
    with closing(db()) as c, c:
        c.execute("INSERT INTO llm_use(user_id, day, requests, tokens) VALUES(?,?,?,?) ON CONFLICT(user_id, day) DO UPDATE "
                  "SET requests=requests+excluded.requests, tokens=tokens+excluded.tokens", (uid, today(), requests, tokens))


def quota_headers(u, used: int) -> dict:
    tomorrow = (int(time.time()) // 86400 + 1) * 86400
    allow = allowance(u)
    return {"x-alfred-daily-limit": str(allow), "x-alfred-daily-remaining": str(max(0, allow - used)),
            "x-alfred-daily-reset": str(tomorrow)}


_running: dict[int, int] = {}  # person -> requests in flight
_llm = httpx.AsyncClient(timeout=httpx.Timeout(300, connect=10))


@app.get("/api/llm/v1/models")
async def llm_models(request: Request):
    key_user(request)
    return {"object": "list", "data": [{"id": "alfred-free", "object": "model", "owned_by": "alfred"}]}


@app.get("/api/llm/v1/quota")
async def llm_quota(request: Request):
    u = key_user(request)
    r = used_today(u["id"])
    used = r["requests"] if r else 0
    h = quota_headers(u, used)
    plan = billing.plan_of(u)
    return {"limit": int(h["x-alfred-daily-limit"]), "used": used, "remaining": int(h["x-alfred-daily-remaining"]),
            "resets_at": int(h["x-alfred-daily-reset"]), "tokens": r["tokens"] if r else 0,
            "plan": plan, "plan_label": billing.PLANS[plan]["label"], "plan_until": u["plan_until"] if plan in billing.SOLD else None}


@app.post("/api/llm/v1/chat/completions")
async def llm_chat(request: Request):
    u = key_user(request)
    up_url, up_key, up_model = upstream(u)
    if not up_key or not up_model:
        raise HTTPException(503, "Alfred's brain isn't set up on this server yet.")
    allow = allowance(u)
    if allow <= 0:
        raise HTTPException(403, "The free brain is off for your account. Ask the person who gave you Alfred.")
    r = used_today(u["id"])
    used = r["requests"] if r else 0
    if used >= allow:
        more = " Upgrade your plan on the Alfred site for more." if billing.plan_of(u) == "free" else ""
        return JSONResponse({"detail": f"Today's {allow} brain requests are used up. They renew at midnight UTC.{more}"},
                            429, headers=quota_headers(u, used))
    if _running.get(u["id"], 0) >= LLM_PARALLEL:
        return JSONResponse({"detail": "Too many requests at once. Try again in a moment."}, 429, headers={"retry-after": "3"})
    raw = await request.body()
    if len(raw) > 8 * 1024 * 1024:
        raise HTTPException(413, "That request is too large.")
    try:
        body = json.loads(raw)
        assert isinstance(body, dict) and isinstance(body.get("messages"), list) and body["messages"]
    except (ValueError, AssertionError):
        raise HTTPException(400, "Send an OpenAI-style chat request with messages.")
    out = {k: v for k, v in body.items() if k in LLM_PASS}
    out["model"] = up_model
    for k in ("max_tokens", "max_completion_tokens"):
        if isinstance(out.get(k), int):
            out[k] = max(1, min(out[k], 4096))
    stream = bool(out.get("stream"))
    if stream:
        out["stream_options"] = {"include_usage": True}
    count(u["id"], requests=1)
    headers = {**quota_headers(u, used + 1)}
    auth = {"Authorization": f"Bearer {up_key}"}
    _running[u["id"]] = _running.get(u["id"], 0) + 1
    try:
        req = _llm.build_request("POST", f"{up_url}/chat/completions", json=out, headers=auth)
        resp = await _llm.send(req, stream=True)
    except httpx.HTTPError:
        _running[u["id"]] -= 1
        count(u["id"], requests=-1)  # not their fault: don't count it
        raise HTTPException(503, "The free brain is offline right now. Try again in a few minutes.")
    if resp.status_code != 200:
        text = (await resp.aread())[:2000].decode(errors="replace")
        await resp.aclose()
        _running[u["id"]] -= 1
        if resp.status_code >= 500 or resp.status_code == 429:
            count(u["id"], requests=-1)
        msg = "The free brain is busy. Try again in a moment." if resp.status_code == 429 else \
            "The free brain had a problem with that request." if resp.status_code < 500 else "The free brain is offline right now."
        print(f"[hub llm] upstream {resp.status_code}: {text[:300]}", file=sys.stderr, flush=True)
        return JSONResponse({"detail": msg, "upstream_status": resp.status_code}, 503 if resp.status_code >= 500 else resp.status_code,
                            headers=headers)
    if not stream:
        try:
            data = json.loads(await resp.aread())
        finally:
            await resp.aclose()
            _running[u["id"]] -= 1
        count(u["id"], tokens=int((data.get("usage") or {}).get("total_tokens") or 0))
        data["model"] = "alfred-free"
        return JSONResponse(data, headers=headers)

    async def relay():
        tokens, tail = 0, b""
        try:
            async for chunk in resp.aiter_bytes():
                tail = (tail + chunk)[-4096:]
                yield chunk
        finally:
            await resp.aclose()
            _running[u["id"]] -= 1
            m = re.findall(rb'"total_tokens":\s*(\d+)', tail)
            if m:
                tokens = int(m[-1])
            count(u["id"], tokens=tokens)

    return StreamingResponse(relay(), media_type="text/event-stream",
                             headers={**headers, "Cache-Control": "no-store", "X-Accel-Buffering": "no"})


# ---------- publishing (the build) ----------
@app.put("/api/publish/{platform}/{name}")
async def publish_upload(platform: str, name: str, request: Request):
    publisher(request)
    if platform not in PLATFORMS or not PLATFORMS[platform]["file"].match(name):
        raise HTTPException(400, "Bad platform or file name")
    tmp = DATA / "incoming" / (name + ".part")
    h, size = hashlib.sha256(), 0
    with open(tmp, "wb") as f:
        async for chunk in request.stream():
            f.write(chunk)
            h.update(chunk)
            size += len(chunk)
    os.replace(tmp, DATA / "incoming" / name)
    return {"sha256": h.hexdigest(), "size": size}


@app.post("/api/publish/{platform}/commit")
async def publish_commit(platform: str, body: dict, request: Request):
    publisher(request)
    if platform not in PLATFORMS or not RELEASE_PUB:
        raise HTTPException(400, "Bad platform, or no release key configured")
    manifest, sig = str(body.get("manifest", "")), str(body.get("sig", ""))
    try:
        Ed25519PublicKey.from_public_bytes(base64.b64decode(RELEASE_PUB)).verify(base64.b64decode(sig), manifest.encode())
        m = json.loads(manifest)
    except (InvalidSignature, ValueError, TypeError):
        raise HTTPException(400, "Bad signature")
    name = m.get("file", "") if isinstance(m, dict) else ""
    if m.get("package") != "alfred" or not VERSION_RE.match(m.get("version", "")) or not PLATFORMS[platform]["file"].match(name):
        raise HTTPException(400, "Bad manifest")
    src = DATA / "incoming" / name
    if not src.is_file():
        raise HTTPException(400, "Upload the file first")
    h = hashlib.sha256()
    with open(src, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    if h.hexdigest() != m.get("sha256") or src.stat().st_size != m.get("size"):
        raise HTTPException(400, "The file doesn't match the manifest")
    dest = DATA / "files" / platform
    dest.mkdir(exist_ok=True)
    os.chmod(dest, 0o755)
    os.replace(src, dest / name)
    os.chmod(dest / name, 0o644)
    with closing(db()) as c, c:
        c.execute("INSERT OR REPLACE INTO releases(platform, version, file, sha256, size, manifest, sig, notes, created) VALUES(?,?,?,?,?,?,?,?,?)",
                  (platform, m["version"], name, m["sha256"], m["size"], manifest, sig, str(body.get("notes", ""))[:2000], int(time.time())))
        rows = c.execute("SELECT id, file, version FROM releases WHERE platform=?", (platform,)).fetchall()
        for r in sorted(rows, key=lambda r: vkey(r["version"]), reverse=True)[3:]:  # keep the newest three
            (dest / r["file"]).unlink(missing_ok=True)
            c.execute("DELETE FROM releases WHERE id=?", (r["id"],))
    return {"ok": True, "version": m["version"]}


@app.middleware("http")
async def language(request: Request, call_next):
    asked = request.query_params.get("lang", "")
    i18n.current.set(asked if asked in i18n.LANGS else i18n.pick(request.cookies.get("lang", ""), request.headers.get("accept-language", "")))
    resp = await call_next(request)
    if asked in i18n.LANGS:
        resp.set_cookie("lang", asked, max_age=365 * 86400, samesite="lax", secure=SECURE)
    return resp


@app.on_event("startup")
async def start_watching() -> None:
    app.state.billing = asyncio.create_task(billing.watch(db))


@app.get("/healthz")
async def healthz():
    return {"ok": True}


@app.exception_handler(HTTPException)
async def errors(request: Request, exc: HTTPException):
    if exc.status_code == 303:
        return RedirectResponse(exc.headers["Location"], 303)
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": exc.detail}, exc.status_code)
    r = page("Alfred", f'<div class="hero"><h1 style="font-size:30px">{html.escape(str(exc.detail))}</h1><p><a href="/">Back</a></p></div>',
             session_user(request))
    r.status_code = exc.status_code
    return r


# ---------- the crew: teammates' Alfreds (crew.py) ----------
def crew_landing(request: Request):
    """Where an invitation link lands. The invitation is after the #, which browsers never send: the page reads it itself."""
    body = f"""<div class="card" style="max-width:34em;margin:8vh auto"><h1>{t("Join a crew on Alfred")}</h1>
<p>{t("A teammate invited your Alfred to work with theirs. Copy the invitation, then in Alfred open the menu, Crew, and paste it.")}</p>
<p><button class="btn" id="copy" type="button" data-done="{html.escape(t("Copied"))}">{t("Copy the invitation")}</button></p>
<p class="meta">{t("No Alfred yet?")} <a href="/">{t("Get it here")}</a></p></div>
<script>document.getElementById("copy").onclick=async(e)=>{{const b=e.target;try{{await navigator.clipboard.writeText(location.href)}}catch{{prompt("",location.href);return}}b.textContent=b.dataset.done}}</script>"""
    return page(t("Join a crew on Alfred"), body, None)


# Outermost: requests for <rid>.<relay domain> go to that computer and never reach the hub's pages.
app.add_middleware(relay.RelayMiddleware)

init()
crew.setup(app, db, key_user, DATA, crew_landing)


if __name__ == "__main__":  # python hub.py adduser <name> [--admin]   (password on stdin)
    if len(sys.argv) >= 3 and sys.argv[1] == "adduser":
        add_user(sys.argv[2], sys.stdin.readline().rstrip("\n"), "--admin" in sys.argv)
        print(f"added {sys.argv[2]}")
    else:
        print("usage: hub.py adduser <name> [--admin]  (password on stdin)")
