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
:root{--bg:#0b0d12;--line:#232835;--ink:#e9ecf2;--dim:#8b93a5;--sig:#f3c64b;--ok:#7fd1a8;--bad:#ff7b7b}
*{box-sizing:border-box}html,body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,"Vazirmatn",sans-serif}
body{min-height:100vh;background:radial-gradient(1200px 500px at 70% -10%,rgba(243,198,75,.07),transparent 60%),radial-gradient(900px 400px at -10% 110%,rgba(120,140,190,.08),transparent 60%),var(--bg)}
a{color:var(--sig);text-decoration:none}a:hover{text-decoration:underline}
.wrap{max-width:1040px;margin:0 auto;padding:28px 22px 64px}
header{display:flex;align-items:center;justify-content:space-between;gap:16px;margin-bottom:40px;flex-wrap:wrap}
.brand{display:flex;align-items:center;gap:12px;font-family:Georgia,"Times New Roman",serif;font-size:22px;letter-spacing:.02em}
.drop{width:28px;height:28px;border-radius:50% 50% 50% 0;transform:rotate(-45deg);background:radial-gradient(circle at 35% 35%,#3a4152,#0d0f14 70%);box-shadow:0 0 18px rgba(243,198,75,.35),inset 0 0 0 1px #2c3240}
nav{display:flex;gap:18px;align-items:center;color:var(--dim);font-size:14px;flex-wrap:wrap}nav form{margin:0}
.hero h1{font-family:Georgia,"Times New Roman",serif;font-weight:400;font-size:clamp(30px,5vw,46px);line-height:1.15;margin:0 0 12px}
.hero p{color:var(--dim);max-width:620px;margin:0 0 34px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:16px}
.card{background:linear-gradient(180deg,#141821,#10131a);border:1px solid var(--line);border-radius:16px;padding:22px;display:flex;flex-direction:column;gap:10px}
.card h2{margin:0;font-size:18px;font-weight:600}.meta{color:var(--dim);font-size:13px}
.card p{margin:0;color:var(--dim);font-size:14px;flex:1}
.btn{display:inline-flex;justify-content:center;align-items:center;gap:8px;border:0;border-radius:10px;padding:11px 16px;font:inherit;font-weight:600;cursor:pointer;background:var(--sig);color:#14110a;text-decoration:none}
.btn:hover{filter:brightness(1.07);text-decoration:none}.btn.ghost{background:transparent;color:var(--ink);border:1px solid var(--line)}.btn.small{padding:7px 11px;font-size:13px}.btn.danger{background:transparent;color:var(--bad);border:1px solid #4a2a2a}
.btn[aria-disabled=true]{background:#1c2029;color:var(--dim);cursor:default;border:0}
code,.mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:13px}.card p code{overflow-wrap:anywhere}
section{margin-top:44px}section>h3{font-family:Georgia,serif;font-weight:400;font-size:24px;margin:0 0 14px}
.keybox{display:flex;gap:10px;align-items:center;flex-wrap:wrap}.keybox input{flex:1;min-width:240px}
.plan{margin-bottom:22px}.offers{gap:14px;margin-top:10px}.offer{flex:1;min-width:230px;border:1px solid var(--line);border-radius:12px;padding:14px}.offer h3{margin:0 0 4px}.offer select{width:auto;margin:8px 8px 0 0;background:#0e1016;border:1px solid var(--line);color:var(--ink);border-radius:10px;padding:8px}.qr{display:flex;justify-content:center;margin:12px 0}.qr svg{width:190px;height:190px}
input{background:#0e1016;border:1px solid var(--line);color:var(--ink);border-radius:10px;padding:10px 12px;font:inherit;width:100%}
input:focus{outline:2px solid rgba(243,198,75,.5);outline-offset:1px}
label{display:block;font-size:13px;color:var(--dim);margin:12px 0 6px}
.login{max-width:380px;margin:9vh auto 0}.login .card{padding:30px}
.flash{border-radius:10px;padding:10px 14px;margin:0 0 18px;font-size:14px;background:#14201a;border:1px solid #2b4a3a;color:var(--ok)}.flash.err{background:#2a1416;border-color:#4a2a2a;color:var(--bad)}
table{width:100%;border-collapse:collapse;font-size:14px}th,td{padding:10px 8px;border-bottom:1px solid var(--line);text-align:left;vertical-align:middle}th{color:var(--dim);font-weight:500}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}.row form{margin:0}
.pill{font-size:12px;padding:2px 8px;border-radius:99px;border:1px solid var(--line);color:var(--dim)}.pill.sig{color:var(--sig);border-color:#5a4a1c}
footer{margin-top:56px;color:var(--dim);font-size:13px;display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap}.langs a{color:var(--dim)}.langs a[aria-current]{color:var(--ink)}
.alt{text-align:center;margin-top:14px;font-size:14px}.sep{display:flex;align-items:center;gap:10px;color:var(--dim);font-size:13px;margin:16px 0}.sep:before,.sep:after{content:"";flex:1;border-top:1px solid var(--line)}
.hp{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);opacity:0;pointer-events:none}
input[type=email],input[type=password],input.mono,#u{direction:ltr}code{direction:ltr;unicode-bidi:isolate}
"""

ICON = ("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Ccircle cx='16' cy='16' r='12' "
        "fill='%230b0d12' stroke='%23f3c64b' stroke-width='2'/%3E%3C/svg%3E")


def page(title: str, body: str, user=None, flash: str = "", err: bool = False) -> HTMLResponse:
    nav = ""
    if user:
        admin = '<a href="/admin">Admin</a>' if user["admin"] else ""
        nav = (f'<nav><span>{html.escape(user["username"])}</span><a href="/">{t("Downloads")}</a><a href="/account">{t("Account")}</a>{admin}'
               f'<form method="post" action="/logout"><button class="btn ghost small">{t("Sign out")}</button></form></nav>')
    lang = i18n.current.get()
    langs = " · ".join(f'<a href="?lang={k}"{" aria-current=true" if k == lang else ""}>{v}</a>' for k, v in i18n.LANGS.items())
    foot = {"open": t("Anyone can sign up."), "approve": t("New accounts are approved by an admin."),
            "off": t("Alfred is shared by invitation.")}[SIGNUP if SIGNUP in ("open", "approve") else "off"]
    note = f'<div class="flash{" err" if err else ""}" role="status">{html.escape(flash)}</div>' if flash else ""
    doc = f"""<!DOCTYPE html><html lang="{lang}" dir="{i18n.direction(lang)}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex"><title>{html.escape(title)}</title><link rel="icon" href="{ICON}"><style>{CSS}</style></head>
<body><div class="wrap"><header><div class="brand"><div class="drop"></div>Alfred</div>{nav}</header>{note}{body}
<footer>{foot} <span class="langs">{langs}</span></footer></div></body></html>"""
    return HTMLResponse(doc, headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY", "Referrer-Policy": "same-origin"})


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
    inner = f"""<h2 style="font-family:Georgia,serif;font-weight:400;font-size:26px">{t("Good evening.")}</h2>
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


@app.get("/")
async def home(request: Request):
    u = need_user(request)
    cards = []
    for key, p in PLATFORMS.items():
        r = latest(key)
        req, steps = (t(x) for x in HOW[key])
        if r:
            steps = steps.replace("FILE", html.escape(r["file"]))
            btn = f'<a class="btn" href="/download/{key}">{t("Download for {name}", name=p["name"])}</a>'
            meta = f'{t("Version")} {html.escape(r["version"])} · {fmt_size(r["size"])} · {fmt_day(r["created"])}'
        else:
            btn = f'<span class="btn" aria-disabled="true">{t("Coming soon")}</span>'
            meta = t("Not published yet")
        cards.append(f'<div class="card"><h2>{p["name"]}</h2><div class="meta">{meta}</div><p>{req} {steps}</p>{btn}</div>')
    cards.append(f'<div class="card"><h2>iPhone</h2><div class="meta">{t("Home Screen app")}</div><p>{t(IPHONE)}</p>'
                 f'<span class="btn" aria-disabled="true">{t("Set up from your computer")}</span></div>')
    copied, copy = t("Copied"), t("Copy")
    body = (f'{plan_section(u)}<div class="hero"><h1>{t("Your butler,<br>on every screen you own.")}</h1><p>{t(INTRO)}</p></div>'
            f'<div class="grid">{"".join(cards)}</div>'
            f'<section><h3>{t("Your key")}</h3><div class="card"><p>{t(KEY_NOTE)}</p>'
            f'<div class="keybox"><input class="mono" id="k" value="{html.escape(u["ukey"])}" readonly onclick="this.select()" aria-label="{t("Your key")}">'
            f'<button class="btn small" type="button" onclick="navigator.clipboard.writeText(document.getElementById(\'k\').value);'
            f'this.textContent=\'{copied}\'">{copy}</button></div></div></section>')
    return page("Alfred", body, u)


def plan_section(u) -> str:
    plan = billing.plan_of(u)
    info = billing.PLANS[plan]
    r = used_today(u["id"])
    allow = allowance(u)
    until = " " + t("until {day}", day=fmt_day(u["plan_until"])) if plan in billing.SOLD else ""
    today_line = t("Today: {used} of {limit} brain requests", used=r["requests"] if r else 0, limit=allow)
    head = (f'<div class="card plan"><div class="row" style="justify-content:space-between;align-items:baseline">'
            f'<h2>{t("Your plan: {plan}", plan=t(info["label"]))}{until}</h2><span class="meta">{today_line}</span></div>')
    if plan == "office":
        return head + "<p>" + t("Your Alfred uses the office model. Nothing to pay.") + "</p></div>"
    usdt_on = bool(billing.ADDRESS)
    offers = []
    for key in billing.SOLD:
        p = billing.PLANS[key]
        terms = "".join(f'<option value="{m}">{t("{n} months", n=m) if m > 1 else t("1 month")}: {billing.price(key, m)} USDT'
                        + (" (" + t("2 months free") + ")" if m == 12 else "") + "</option>" for m in billing.TERMS)
        verb = t("Extend {plan}", plan=t(p["label"])) if key == plan else t("Get {plan}", plan=t(p["label"]))
        buttons = ((f'<button class="btn small" formaction="/billing/checkout">{verb}: {t("pay with USDT")}</button> ' if usdt_on else "")
                   + f'<button class="btn small{" ghost" if usdt_on else ""}" formaction="/billing/manual">{t("Ask to pay another way") if usdt_on else verb}</button>')
        offers.append(f'<form method="post" action="/billing/manual" class="offer"><h3>{t(p["label"])}: {t("{usd} USDT a month", usd=p["usd"])}</h3>'
                      f'<p class="meta">{t("{n} brain requests a day", n=p["daily"])}</p><input type="hidden" name="plan" value="{key}">'
                      f'<select name="months" aria-label="{t("How long")}">{terms}</select> <div class="row">{buttons}</div></form>')
    ways = ([t("Pay with USDT on TRON (TRC20). Your plan starts as soon as the payment is confirmed, about a minute.")] if usdt_on else []) + \
           [t(MANUAL_NOTE)]
    contact = f'<p class="meta">{t("Or reach us directly: {contact}", contact=html.escape(PAY_CONTACT))}</p>' if PAY_CONTACT else ""
    return head + f'<p class="meta">{" ".join(ways)}</p><div class="row offers">{"".join(offers)}</div>{contact}</div>'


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


# Outermost: requests for <rid>.<relay domain> go to that computer and never reach the hub's pages.
app.add_middleware(relay.RelayMiddleware)

init()


if __name__ == "__main__":  # python hub.py adduser <name> [--admin]   (password on stdin)
    if len(sys.argv) >= 3 and sys.argv[1] == "adduser":
        add_user(sys.argv[2], sys.stdin.readline().rstrip("\n"), "--admin" in sys.argv)
        print(f"added {sys.argv[2]}")
    else:
        print("usage: hub.py adduser <name> [--admin]  (password on stdin)")
