"""The hub end to end: sign-in, admin, publishing (signed), downloads and update keys.
Run: cd hub && ../core/.venv/bin/python -m pytest -q test_hub.py"""
import base64
import hashlib
import importlib
import json
import sys
import re
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization as s
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

KEY = Ed25519PrivateKey.generate()
PUB = base64.b64encode(KEY.public_key().public_bytes(s.Encoding.Raw, s.PublicFormat.Raw)).decode()


@pytest.fixture()
def hub(tmp_path, monkeypatch):
    monkeypatch.setenv("HUB_DATA", str(tmp_path))
    monkeypatch.setenv("HUB_PUBLISH_TOKEN", "pub-token")
    monkeypatch.setenv("HUB_RELEASE_PUB", PUB)
    monkeypatch.setenv("HUB_DIRECT", "1")
    monkeypatch.setenv("HUB_INSECURE_COOKIE", "1")
    sys.modules.pop("hub", None)
    sys.modules.pop("billing", None)
    sys.modules.pop("i18n", None)
    sys.modules.pop("relay", None)
    mod = importlib.import_module("hub")
    mod.add_user("amirmarvi", "admin-pass-1", admin=True)
    return mod


def login(c, user, pw):
    return c.post("/login", data={"username": user, "password": pw}, follow_redirects=False)


def publish(c, version="2026.12.23.0900", data=b"deb!", key=KEY, platform="linux", name=None):
    name = name or f"alfred_{version}_amd64.deb"
    auth = {"Authorization": "Bearer pub-token"}
    assert c.put(f"/api/publish/{platform}/{name}", content=data, headers=auth).status_code == 200
    manifest = json.dumps({"package": "alfred", "version": version, "file": name,
                           "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)})
    sig = base64.b64encode(key.sign(manifest.encode())).decode()
    return c.post(f"/api/publish/{platform}/commit", json={"manifest": manifest, "sig": sig}, headers=auth)


def test_sign_in_and_admin(hub):
    c = TestClient(hub.app)
    assert c.get("/account", follow_redirects=False).headers["location"] == "/login"
    landing = c.get("/", follow_redirects=False)
    assert landing.status_code == 200 and 'id="prices"' in landing.text and "Your key" not in landing.text
    assert login(c, "amirmarvi", "wrong").headers["location"] == "/login?e=1"
    assert login(c, "amirmarvi", "admin-pass-1").headers["location"] == "/"
    assert "Your key" in c.get("/").text
    c.post("/admin/users", data={"username": "shpp", "password": "their-pass-1"})
    assert "shpp" in c.get("/admin").text

    other = TestClient(hub.app)
    assert login(other, "shpp", "their-pass-1").headers["location"] == "/"
    assert other.get("/admin").status_code == 403  # not an admin
    assert other.post("/admin/users", data={"username": "x1", "password": "xxxxxxxx"}).status_code == 403


def test_no_sign_up_route(hub):
    c = TestClient(hub.app)
    assert c.post("/register", data={"username": "a", "password": "b"}).status_code in (404, 405)


def test_publish_download_and_update_key(hub):
    c = TestClient(hub.app)
    assert publish(c).json()["ok"]
    assert c.get("/download/linux", follow_redirects=False).status_code == 303  # needs sign-in
    login(c, "amirmarvi", "admin-pass-1")
    assert c.get("/download/linux").content == b"deb!"
    ukey = hub.db().execute("SELECT ukey FROM users WHERE username='amirmarvi'").fetchone()[0]
    api = TestClient(hub.app)
    assert api.get("/api/release/latest").status_code == 401
    got = api.get("/api/release/latest?platform=linux", headers={"Authorization": f"Bearer {ukey}"}).json()
    name = json.loads(got["manifest"])["file"]
    assert api.get(f"/api/release/file/{name}", headers={"Authorization": f"Bearer {ukey}"}).content == b"deb!"


def test_forged_or_mismatched_releases_are_refused(hub):
    c = TestClient(hub.app)
    assert publish(c, key=Ed25519PrivateKey.generate()).status_code == 400  # not our key
    auth = {"Authorization": "Bearer pub-token"}
    c.put("/api/publish/linux/alfred_2026.12.24.1_amd64.deb", content=b"real", headers=auth)
    manifest = json.dumps({"package": "alfred", "version": "2026.12.24.1", "file": "alfred_2026.12.24.1_amd64.deb",
                           "sha256": hashlib.sha256(b"other").hexdigest(), "size": 5})
    r = c.post("/api/publish/linux/commit", json={"manifest": manifest, "sig": base64.b64encode(KEY.sign(manifest.encode())).decode()}, headers=auth)
    assert r.status_code == 400
    assert c.put("/api/publish/linux/x.deb", content=b"x", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert c.put("/api/publish/linux/..%2f..%2fetc.deb", content=b"x", headers=auth).status_code in (400, 404)


def test_keeps_newest_three(hub):
    c = TestClient(hub.app)
    for v in ("2026.1.1", "2026.1.2", "2026.1.10", "2026.1.3"):
        assert publish(c, version=v, name=f"alfred_{v}_amd64.deb").status_code == 200
    versions = sorted(r[0] for r in hub.db().execute("SELECT version FROM releases"))
    assert versions == ["2026.1.10", "2026.1.2", "2026.1.3"]
    assert hub.latest("linux")["version"] == "2026.1.10"


def test_disabled_people_lose_access(hub):
    hub.add_user("shpp", "their-pass-1")
    c = TestClient(hub.app)
    login(c, "amirmarvi", "admin-pass-1")
    uid = hub.db().execute("SELECT id FROM users WHERE username='shpp'").fetchone()[0]
    ukey = hub.db().execute("SELECT ukey FROM users WHERE id=?", (uid,)).fetchone()[0]
    c.post(f"/admin/users/{uid}/disable")
    assert login(TestClient(hub.app), "shpp", "their-pass-1").headers["location"] == "/login?e=1"
    publish(c)
    assert TestClient(hub.app).get("/api/release/latest", headers={"Authorization": f"Bearer {ukey}"}).status_code == 401


# ---------- the free brain ----------
import httpx  # noqa: E402


def fake_model(hub, monkeypatch, seen):
    def answer(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        seen.append({"auth": req.headers.get("authorization"), "body": body, "url": str(req.url)})
        if body.get("stream"):
            sse = (b'data: {"choices":[{"delta":{"content":"Hi"}}]}\n\n'
                   b'data: {"choices":[],"usage":{"total_tokens":42}}\n\ndata: [DONE]\n\n')
            return httpx.Response(200, content=sse, headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json={"model": body["model"], "choices": [{"message": {"role": "assistant", "content": "Hello"}}],
                                         "usage": {"total_tokens": 7}})
    monkeypatch.setattr(hub, "LLM_KEY", "sk-cluster-secret")
    monkeypatch.setattr(hub, "_llm", httpx.AsyncClient(transport=httpx.MockTransport(answer)))


def person_key(hub, name, plan="office"):
    hub.add_user(name, "their-pass-1", plan=plan)
    return hub.db().execute("SELECT id, ukey FROM users WHERE username=?", (name,)).fetchone()


def test_free_brain_relays_with_the_server_key(hub, monkeypatch):
    seen = []
    fake_model(hub, monkeypatch, seen)
    uid, ukey = person_key(hub, "shpp")
    c = TestClient(hub.app)
    r = c.post("/api/llm/v1/chat/completions", headers={"Authorization": f"Bearer {ukey}"},
               json={"model": "anything", "messages": [{"role": "user", "content": "hi"}], "max_tokens": 99999, "api_key": "x"})
    assert r.status_code == 200 and r.json()["choices"][0]["message"]["content"] == "Hello"
    assert r.json()["model"] == "alfred-free" and "sk-cluster" not in r.text
    assert seen[0]["auth"] == "Bearer sk-cluster-secret"           # the person's key never goes upstream
    assert seen[0]["body"]["model"] == hub.LLM_MODEL and seen[0]["body"]["max_tokens"] == 4096 and "api_key" not in seen[0]["body"]
    assert r.headers["x-alfred-daily-remaining"] == str(hub.LLM_DAILY - 1)
    q = c.get("/api/llm/v1/quota", headers={"Authorization": f"Bearer {ukey}"}).json()
    assert q["used"] == 1 and q["tokens"] == 7


def test_free_brain_streams_and_counts_tokens(hub, monkeypatch):
    seen = []
    fake_model(hub, monkeypatch, seen)
    uid, ukey = person_key(hub, "shpp")
    c = TestClient(hub.app)
    r = c.post("/api/llm/v1/chat/completions", headers={"Authorization": f"Bearer {ukey}"},
               json={"messages": [{"role": "user", "content": "hi"}], "stream": True})
    assert r.status_code == 200 and b'"Hi"' in r.content
    assert seen[0]["body"]["stream_options"] == {"include_usage": True}
    assert c.get("/api/llm/v1/quota", headers={"Authorization": f"Bearer {ukey}"}).json()["tokens"] == 42


def test_free_brain_allowance_and_access(hub, monkeypatch):
    seen = []
    fake_model(hub, monkeypatch, seen)
    uid, ukey = person_key(hub, "shpp")
    auth = {"Authorization": f"Bearer {ukey}"}
    msg = {"messages": [{"role": "user", "content": "hi"}]}
    c = TestClient(hub.app)
    assert c.post("/api/llm/v1/chat/completions", json=msg).status_code == 401
    admin = TestClient(hub.app)
    login(admin, "amirmarvi", "admin-pass-1")
    admin.post(f"/admin/users/{uid}/llm", data={"daily": "2"})
    assert "0 of 2" in admin.get("/admin").text
    assert c.post("/api/llm/v1/chat/completions", json=msg, headers=auth).status_code == 200
    assert c.post("/api/llm/v1/chat/completions", json=msg, headers=auth).status_code == 200
    r = c.post("/api/llm/v1/chat/completions", json=msg, headers=auth)
    assert r.status_code == 429 and "used up" in r.json()["detail"] and len(seen) == 2
    admin.post(f"/admin/users/{uid}/llm", data={"daily": "0"})
    assert c.post("/api/llm/v1/chat/completions", json=msg, headers=auth).status_code == 403
    admin.post(f"/admin/users/{uid}/llm", data={"daily": ""})   # back to the default
    admin.post(f"/admin/users/{uid}/disable")
    assert c.post("/api/llm/v1/chat/completions", json=msg, headers=auth).status_code == 401


def test_free_brain_offline_is_not_counted(hub, monkeypatch):
    def down(req):
        raise httpx.ConnectError("no tunnel")
    monkeypatch.setattr(hub, "LLM_KEY", "k")
    monkeypatch.setattr(hub, "_llm", httpx.AsyncClient(transport=httpx.MockTransport(down)))
    uid, ukey = person_key(hub, "shpp")
    c = TestClient(hub.app)
    r = c.post("/api/llm/v1/chat/completions", json={"messages": [{"role": "user", "content": "hi"}]},
               headers={"Authorization": f"Bearer {ukey}"})
    assert r.status_code == 503 and "offline" in r.json()["detail"]
    assert c.get("/api/llm/v1/quota", headers={"Authorization": f"Bearer {ukey}"}).json()["used"] == 0


# ---------- plans, the paid model, crypto payments ----------
WALLET = "TQn9Y2khEsLJW1ChVWFMSMeRDow5KcbLSE"


def test_free_plan_uses_the_paid_model_and_office_the_cluster(hub, monkeypatch):
    seen = []
    fake_model(hub, monkeypatch, seen)
    _, office = person_key(hub, "shpp")
    _, free = person_key(hub, "stranger", plan="free")
    c = TestClient(hub.app)
    msg = {"messages": [{"role": "user", "content": "hi"}]}
    r = c.post("/api/llm/v1/chat/completions", json=msg, headers={"Authorization": f"Bearer {free}"})
    assert r.status_code == 503 and "isn't set up" in r.json()["detail"]      # no paid key yet: nothing leaks to the cluster
    monkeypatch.setattr(hub, "PAID_KEY", "sk-or-paid")
    monkeypatch.setattr(hub, "PAID_MODEL", "deepseek/deepseek-chat")
    assert c.post("/api/llm/v1/chat/completions", json=msg, headers={"Authorization": f"Bearer {free}"}).status_code == 200
    assert c.post("/api/llm/v1/chat/completions", json=msg, headers={"Authorization": f"Bearer {office}"}).status_code == 200
    assert seen[0]["auth"] == "Bearer sk-or-paid" and seen[0]["body"]["model"] == "deepseek/deepseek-chat"
    assert seen[0]["url"].startswith(hub.PAID_URL)
    assert seen[1]["auth"] == "Bearer sk-cluster-secret" and seen[1]["url"].startswith(hub.LLM_URL)
    q = c.get("/api/llm/v1/quota", headers={"Authorization": f"Bearer {free}"}).json()
    assert q["plan"] == "free" and q["limit"] == hub.billing.PLANS["free"]["daily"]


def test_people_from_before_plans_are_office(tmp_path, monkeypatch):
    import sqlite3
    db = sqlite3.connect(tmp_path / "hub.db")
    db.executescript("CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL COLLATE NOCASE, pw TEXT NOT NULL, "
                     "admin INTEGER NOT NULL DEFAULT 0, ukey TEXT UNIQUE NOT NULL, disabled INTEGER NOT NULL DEFAULT 0, "
                     "created INTEGER NOT NULL, last_seen INTEGER, llm_daily INTEGER);"
                     "INSERT INTO users(username,pw,ukey,created) VALUES('old','x','ak_old',1);")
    db.commit()
    db.close()
    monkeypatch.setenv("HUB_DATA", str(tmp_path))
    sys.modules.pop("hub", None)
    sys.modules.pop("billing", None)
    sys.modules.pop("i18n", None)
    mod = importlib.import_module("hub")
    mod.init()
    assert mod.db().execute("SELECT plan FROM users WHERE username='old'").fetchone()[0] == "office"


def test_paying_in_usdt_turns_the_plan_on(hub, monkeypatch):
    import time as t
    b = hub.billing
    monkeypatch.setattr(b, "ADDRESS", WALLET)
    uid, _ = person_key(hub, "buyer", plan="free")
    c = TestClient(hub.app)
    login(c, "buyer", "their-pass-1")
    assert "Get Pro" in c.get("/").text
    r = c.post("/billing/checkout", data={"plan": "pro", "months": "3"}, follow_redirects=False)
    assert r.status_code == 303
    page = c.get(r.headers["location"]).text
    inv = hub.db().execute("SELECT * FROM invoices").fetchone()
    assert inv["micro"] // 1_000_000 == 27 and inv["micro"] % 1_000_000 and b.usdt(inv["micro"]) in page and WALLET in page
    assert "<svg" in page
    # same request again: the same invoice, not a second amount
    c.post("/billing/checkout", data={"plan": "pro", "months": "3"})
    assert hub.db().execute("SELECT COUNT(*) FROM invoices").fetchone()[0] == 1
    now = int(t.time())
    wrong = {"txid": "aa", "from": "TX", "micro": inv["micro"] + 100, "at": now}
    right = {"txid": "bb", "from": "TX", "micro": inv["micro"], "at": now}
    with hub.db() as con:
        assert b.match(con, [wrong, right]) == [inv["id"]]
        assert b.match(con, [right]) == []                      # seen once only
    u = hub.db().execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    assert b.plan_of(u) == "pro" and u["plan_until"] > now + 89 * 86400
    assert "Paid" in c.get(r.headers["location"]).text
    admin = TestClient(hub.app)
    login(admin, "amirmarvi", "admin-pass-1")
    text = admin.get("/admin").text
    assert "matched nothing" in text and b.usdt(wrong["micro"]) in text
    # it runs out: back to free
    assert b.plan_of(u, now=u["plan_until"] + 1) == "free"


def test_trongrid_answer_is_read(hub, monkeypatch):
    import asyncio
    b = hub.billing
    monkeypatch.setattr(b, "ADDRESS", WALLET)

    def answer(req):
        assert req.url.params["only_confirmed"] == "true" and req.url.params["contract_address"] == b.USDT_TRC20
        return httpx.Response(200, json={"data": [
            {"transaction_id": "t1", "from": "TA", "to": WALLET, "value": "9037100", "block_timestamp": 1797900000000,
             "token_info": {"address": b.USDT_TRC20}},
            {"transaction_id": "t2", "from": "TA", "to": WALLET, "value": "5", "block_timestamp": 1797900000000,
             "token_info": {"address": "TFakeToken"}}]})
    client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    got = asyncio.run(b.transfers_since(1797899000, client))
    assert got == [{"txid": "t1", "from": "TA", "micro": 9037100, "at": 1797900000}]


def test_admin_sets_a_plan_and_marks_paid(hub, monkeypatch):
    monkeypatch.setattr(hub.billing, "ADDRESS", WALLET)
    uid, _ = person_key(hub, "late", plan="free")
    admin = TestClient(hub.app)
    login(admin, "amirmarvi", "admin-pass-1")
    admin.post(f"/admin/users/{uid}/plan", data={"plan": "team", "days": "10"})
    u = hub.db().execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    assert hub.billing.plan_of(u) == "team" and hub.allowance(u) == hub.billing.PLANS["team"]["daily"]
    with hub.db() as con:
        inv = hub.billing.create(con, uid, "pro", 1)
    admin.post(f"/admin/invoices/{inv['id']}/paid")
    assert hub.db().execute("SELECT status FROM invoices").fetchone()[0] == "paid"
    assert hub.billing.plan_of(hub.db().execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()) == "pro"


def test_no_wallet_no_checkout(hub):
    person_key(hub, "buyer", plan="free")
    c = TestClient(hub.app)
    login(c, "buyer", "their-pass-1")
    home = c.get("/").text
    assert "/billing/manual" in home and "/billing/checkout\"" not in home.replace('action="/billing/manual"', "")
    r = c.post("/billing/checkout", data={"plan": "pro", "months": "1"}, follow_redirects=False)
    assert "set+up" in r.headers["location"] or "set%20up" in r.headers["location"]


# ---------- sign-up, email, reset, languages ----------
def test_every_page_string_is_translated():
    import ast
    import i18n
    tree = ast.parse(open(Path(__file__).with_name("hub.py")).read())
    keys = {n.args[0].value for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "t"
            and n.args and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str)}
    consts = {n.targets[0].id: n.value for n in tree.body if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)}
    for name in ("IPHONE", "INTRO", "KEY_NOTE", "EXPIRED", "EXACT", "MANUAL_NOTE"):
        keys.add(ast.literal_eval(consts[name]))
    keys |= set(ast.literal_eval(consts["LOGIN_MSG"]).values())
    keys |= {x for pair in ast.literal_eval(consts["HOW"]).values() for x in pair}
    keys |= {"Free", "Pro", "Team", "Office"}
    for lang in ("fa", "ar", "tr"):
        missing = sorted(k for k in keys if k not in i18n.TEXT[lang])
        assert not missing, (lang, missing[:5])


def test_approve_mode_signup_waits_for_the_admin(hub):
    assert hub.SIGNUP == "approve"  # no mail set up
    c = TestClient(hub.app)
    r = c.post("/signup", data={"email": "new@example.com", "username": "newbie", "password": "a-long-pass"})
    assert "on the list" in r.text
    r = c.post("/login", data={"username": "new@example.com", "password": "a-long-pass"}, follow_redirects=False)
    assert r.headers["location"] == "/login?e=4"
    admin = TestClient(hub.app)
    login(admin, "amirmarvi", "admin-pass-1")
    uid = hub.db().execute("SELECT id FROM users WHERE username='newbie'").fetchone()[0]
    assert "waiting" in admin.get("/admin").text
    admin.post(f"/admin/users/{uid}/approve")
    r = c.post("/login", data={"username": "NEW@example.com", "password": "a-long-pass"}, follow_redirects=False)
    assert r.headers["location"] == "/"
    u = hub.db().execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    assert hub.billing.plan_of(u) == "free"


def test_open_signup_confirms_by_email_and_resets(hub, monkeypatch):
    sent = []

    async def fake_mail(to, subject, text):
        sent.append((to, subject, text))
        return True
    monkeypatch.setattr(hub, "SIGNUP", "open")
    monkeypatch.setitem(hub.SMTP, "host", "smtp.example.com")
    monkeypatch.setattr(hub, "send_mail", fake_mail)
    c = TestClient(hub.app)
    assert "Check your email" in c.post("/signup", data={"email": "a@example.com", "username": "anna", "password": "pass-pass-1"}).text
    assert c.post("/login", data={"username": "anna", "password": "pass-pass-1"}, follow_redirects=False).headers["location"] == "/login?e=3"
    link = re.search(r"https://\S+/verify/(\S+)", sent[-1][2]).group(1)
    r = c.get(f"/verify/{link}", follow_redirects=False)
    assert r.headers["location"] == "/" and hub.COOKIE in r.cookies
    assert c.get(f"/verify/{link}", follow_redirects=False).headers["location"] == "/login?e=5"   # once only
    # the same email again: refused
    assert "already an account" in TestClient(hub.app).post("/signup", data={"email": "A@example.com", "username": "anna2", "password": "pass-pass-1"}).text
    # forgot -> reset -> signed in with the new password
    TestClient(hub.app).post("/forgot", data={"email": "a@example.com"})
    tok = re.search(r"/reset/(\S+)", sent[-1][2]).group(1)
    r = TestClient(hub.app).post(f"/reset/{tok}", data={"password": "brand-new-pass"}, follow_redirects=False)
    assert r.headers["location"] == "/"
    assert TestClient(hub.app).post("/login", data={"username": "anna", "password": "brand-new-pass"}, follow_redirects=False).headers["location"] == "/"
    # unknown email: same answer, nothing sent
    n = len(sent)
    assert "on its way" in TestClient(hub.app).post("/forgot", data={"email": "nobody@example.com"}).text
    assert len(sent) == n


def test_signup_guards(hub):
    c = TestClient(hub.app)
    assert "look right" in c.post("/signup", data={"email": "nope", "username": "x1", "password": "pass-pass-1"}).text
    r = c.post("/signup", data={"email": "bot@example.com", "username": "bot1", "password": "pass-pass-1", "website": "spam"})
    assert hub.db().execute("SELECT COUNT(*) FROM users WHERE username='bot1'").fetchone()[0] == 0
    for i in range(6):
        r = c.post("/signup", data={"email": f"p{i}@example.com", "username": f"person{i}", "password": "pass-pass-1"})
    assert "Too many" in r.text


def test_pages_speak_the_persons_language(hub):
    c = TestClient(hub.app)
    r = c.get("/login?lang=fa")
    assert 'dir="rtl"' in r.text and "ورود" in r.text and r.cookies.get("lang") == "fa"
    assert "ورود" in c.get("/login").text                         # remembered
    assert "Giriş yap" in TestClient(hub.app).get("/login", headers={"accept-language": "tr-TR,tr;q=0.9"}).text
    assert 'dir="ltr"' in TestClient(hub.app).get("/login").text


def test_outgoing_mail_has_date_and_message_id(hub, monkeypatch):
    """Gmail scores mail without Date/Message-ID as spam; smtplib doesn't add them for us."""
    import smtplib
    got = []

    class FakeSSL:
        def __init__(self, host, port, timeout=None): got.append((host, port))
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def login(self, user, pw): pass
        def send_message(self, msg): got.append(msg)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSSL)
    monkeypatch.setattr(hub, "SMTP", {"host": "mail.example.com", "port": "465", "user": "info@example.com",
                                      "password": "x", "sender": "Alfred <info@example.com>"})
    hub._send("a@example.org", "Hi", "Body")
    msg = got[-1]
    assert got[0] == ("mail.example.com", 465)
    assert msg["Date"] and msg["From"] == "Alfred <info@example.com>"
    assert msg["Message-ID"].endswith("@example.com>")



# ---------- relay: the phone reaches the computer through the hub ----------
def _key(hub, user="amirmarvi"):
    """The person's key; amirmarvi is on the Office plan, which includes the relay."""
    import sqlite3
    c = sqlite3.connect(hub.DATA / "hub.db")
    if user == "amirmarvi":
        c.execute("UPDATE users SET plan='office' WHERE username='amirmarvi'")
        c.commit()
    return c.execute("SELECT ukey FROM users WHERE username=?", (user,)).fetchone()[0]


def _fake_computer(ws, stop):
    """Plays the computer's side of the link: answers requests and echoes socket messages."""
    import base64 as b64
    while not stop.is_set():
        try:
            m = ws.receive_json()
        except Exception:
            return
        if m["t"] == "req":
            heads = dict(m["h"])
            if m["p"] == "/stream":
                ws.send_json({"t": "res", "id": m["id"], "s": 200, "h": [["content-type", "text/plain"], ["set-cookie", "x=1"]]})
                for part in (b"one,", b"two,", b"three"):
                    ws.send_json({"t": "body", "id": m["id"], "d": b64.b64encode(part).decode(), "end": part == b"three"})
                continue
            out = json.dumps({"method": m["m"], "path": m["p"], "query": m["q"], "auth": heads.get("authorization", ""),
                              "cookie": heads.get("cookie", ""), "body": b64.b64decode(m["b"]).decode()}).encode()
            ws.send_json({"t": "res", "id": m["id"], "s": 201, "h": [["content-type", "application/json"]]})
            ws.send_json({"t": "body", "id": m["id"], "d": b64.b64encode(out).decode(), "end": True})
        elif m["t"] == "ws_open":
            if "token=bad" in m["q"]:
                ws.send_json({"t": "ws_ok", "id": m["id"]})
                ws.send_json({"t": "ws_close", "id": m["id"], "code": 4401})
            else:
                ws.send_json({"t": "ws_ok", "id": m["id"]})
                ws.send_json({"t": "ws", "id": m["id"], "x": "hello from the computer"})
        elif m["t"] == "ws":
            ws.send_json({"t": "ws", "id": m["id"], "x": "echo:" + m["x"]})


def test_relay_carries_requests_and_sockets(hub):
    import threading
    with TestClient(hub.app) as c:
        with c.websocket_connect("/relay/link", headers={"Authorization": f"Bearer {_key(hub)}", "X-Alfred-Computer": "pc-1",
                                                         "X-Alfred-Name": "Amir's PC"}) as link:
            hello = link.receive_json()
            rid = hello["rid"]
            assert hello["t"] == "hello" and re.fullmatch(r"[a-z0-9]{16}", rid)
            assert hello["url"] == f"https://{rid}.relay.vayudev.ir/"
            stop = threading.Event()
            th = threading.Thread(target=_fake_computer, args=(link, stop), daemon=True)
            th.start()
            host = {"host": f"{rid}.relay.vayudev.ir"}
            r = c.post("/api/say?x=1", content=b"hi there", headers={**host, "Authorization": "Bearer alf_dev", "Cookie": "alfred_session=secret"})
            assert r.status_code == 201
            j = r.json()
            assert j == {"method": "POST", "path": "/api/say", "query": "x=1", "auth": "Bearer alf_dev", "cookie": "", "body": "hi there"}
            assert r.headers["x-content-type-options"] == "nosniff"
            r = c.get("/stream", headers=host)
            assert r.text == "one,two,three" and "set-cookie" not in r.headers   # streamed; the computer can't set hub cookies
            with c.websocket_connect("/ws?token=good", headers=host) as phone:
                assert phone.receive_text() == "hello from the computer"
                phone.send_text("ping")
                assert phone.receive_text() == "echo:ping"
            with c.websocket_connect("/ws?token=bad", headers=host) as phone:
                with pytest.raises(Exception) as e:
                    phone.receive_text()
                assert getattr(e.value, "code", None) == 4401   # the computer's "not paired" reaches the phone
            # the same computer reconnecting keeps its address
            stop.set()
        with c.websocket_connect("/relay/link", headers={"Authorization": f"Bearer {_key(hub)}", "X-Alfred-Computer": "pc-1"}) as link:
            assert link.receive_json()["rid"] == rid
        r = c.get("/", headers={"host": f"{rid}.relay.vayudev.ir"})
        assert r.status_code == 503 and "isn't connected" in r.text   # gone again: a page saying so
        assert c.get("/api/health", headers={"host": f"{rid}.relay.vayudev.ir"}).status_code == 503
        assert c.get("/healthz").json() == {"ok": True}   # the hub itself is untouched


def test_relay_needs_a_key_and_a_plan_with_it(hub):
    from starlette.websockets import WebSocketDisconnect
    with TestClient(hub.app) as c:
        for headers, code in (({"X-Alfred-Computer": "pc"}, 4401), ({"Authorization": "Bearer ak_wrong", "X-Alfred-Computer": "pc"}, 4401)):
            with c.websocket_connect("/relay/link", headers=headers) as link:
                with pytest.raises(WebSocketDisconnect) as e:
                    link.receive_json()
                assert e.value.code == code
        hub.add_user("fran", "pass-pass-1")
        import sqlite3
        db = sqlite3.connect(hub.DATA / "hub.db")
        db.execute("UPDATE users SET plan='free' WHERE username='fran'")
        db.commit()
        with c.websocket_connect("/relay/link", headers={"Authorization": f"Bearer {_key(hub, 'fran')}", "X-Alfred-Computer": "pc"}) as link:
            with pytest.raises(WebSocketDisconnect) as e:
                link.receive_json()
            assert e.value.code == 4402   # the relay is a Pro feature
        login(c, "fran", "pass-pass-1")
        assert "part of the Pro plan" in c.get("/account").text


def test_account_lists_and_forgets_computers(hub):
    with TestClient(hub.app) as c:
        with c.websocket_connect("/relay/link", headers={"Authorization": f"Bearer {_key(hub)}", "X-Alfred-Computer": "pc-9",
                                                         "X-Alfred-Name": "Office <PC>"}) as link:
            rid = link.receive_json()["rid"]
            login(c, "amirmarvi", "admin-pass-1")
            page = c.get("/account").text
            assert "Your computers" in page and f"https://{rid}.relay.vayudev.ir/" in page and "online" in page
            assert "Office PC" in page and "<PC>" not in page
            r = c.post(f"/account/computers/{rid}/forget", follow_redirects=False)
            assert r.status_code == 303
            with pytest.raises(Exception):
                link.receive_json()   # its link was closed
        assert rid not in c.get("/account").text



# ---------- paying another way: a request the admin handles by hand ----------
def test_asking_to_pay_another_way_reaches_the_admin(hub, monkeypatch):
    mails = []

    async def fake_mail(to, subject, text):
        mails.append((to, subject, text))
        return True
    monkeypatch.setattr(hub, "send_mail", fake_mail)
    monkeypatch.setattr(hub, "ADMIN_EMAIL", "boss@example.com")
    monkeypatch.setattr(hub, "PAY_CONTACT", "Telegram @alfred_pay")
    monkeypatch.setattr(hub.billing, "ADDRESS", WALLET)
    uid, _ = person_key(hub, "buyer", plan="free")
    with hub.db() as con:
        con.execute("UPDATE users SET email='buyer@example.com' WHERE id=?", (uid,))
    c = TestClient(hub.app)
    login(c, "buyer", "their-pass-1")
    home = c.get("/").text
    assert "/billing/manual" in home and "/billing/checkout" in home and "@alfred_pay" in home
    r = c.post("/billing/manual", data={"plan": "team", "months": "3"}, follow_redirects=False)
    assert r.status_code == 303 and "ok=" in r.headers["location"] and "buyer%40example.com" in r.headers["location"]
    to, subject, text = mails[0]
    assert to == "boss@example.com" and "buyer" in subject and "57 USDT" in text and "buyer@example.com" in text
    admin = TestClient(hub.app)
    login(admin, "amirmarvi", "admin-pass-1")
    page = admin.get("/admin").text
    assert "Asked to pay another way" in page and "buyer@example.com" in page
    rid = hub.db().execute("SELECT id FROM pay_requests").fetchone()[0]
    admin.post(f"/admin/requests/{rid}/done")
    assert "Asked to pay another way" not in admin.get("/admin").text
    # bad input and too many open requests are refused
    assert "e=" in c.post("/billing/manual", data={"plan": "office", "months": "1"}, follow_redirects=False).headers["location"]
    for _ in range(3):
        c.post("/billing/manual", data={"plan": "pro", "months": "1"})
    r = c.post("/billing/manual", data={"plan": "pro", "months": "1"}, follow_redirects=False)
    assert "e=" in r.headers["location"] and hub.db().execute("SELECT COUNT(*) FROM pay_requests WHERE done=0").fetchone()[0] == 3


# ---------- the public page ----------
def test_landing_shows_plans_and_speaks_the_language(hub):
    c = TestClient(hub.app)
    page = c.get("/").text
    assert "noindex" not in page and "/signup" in page
    for key in ("free", "pro", "team"):
        p = hub.billing.PLANS[key]
        assert f'{p["daily"]} brain requests a day' in page
    assert f'<span class="m">{hub.billing.PLANS["pro"]["usd"]}</span><span class="y">{hub.billing.price("pro", 12)}</span>' in page
    assert "noindex" in c.get("/login").text                      # app pages stay out of search engines
    fa = c.get("/?lang=fa").text
    assert 'dir="rtl"' in fa and "پیشخدمتی که روی کامپیوتر خودتان زندگی می‌کند." in fa
    assert c.get("/fonts/unbounded-latin.woff2").headers["content-type"] == "font/woff2"
    assert c.get("/fonts/..%2Fhub.py").status_code == 404


def test_brand_files_and_link_previews(hub):
    c = TestClient(hub.app)
    page = c.get("/").text
    assert 'property="og:image" content="https://alfred.vayudev.ir/brand/og.png"' in page and "/brand/icon.svg" in page
    assert "og:image" not in c.get("/login").text
    assert c.get("/brand/og.png").headers["content-type"] == "image/png"
    assert c.get("/brand/icon.svg").headers["content-type"].startswith("image/svg+xml")
    assert c.get("/brand/..%2Fhub.py").status_code == 404 and c.get("/brand/nope.png").status_code == 404


def test_landing_sky_files(hub):
    c = TestClient(hub.app)
    page = c.get("/").text
    assert 'id="sky"' in page and "/land/land.js" in page and 'data-form="4"' in page
    r = c.get("/land/land.js")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/javascript") and "webgl" in r.text
    assert c.get("/land/..%2Fhub.py").status_code == 404 and c.get("/land/nope.js").status_code == 404
