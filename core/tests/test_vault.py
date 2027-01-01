"""The vault (vault.py): nothing readable on disk, values only to the person, and Alfred uses without seeing."""
import sys
import asyncio
import base64
import json
import stat

from pathlib import Path

import pytest

from alfredo import vault as V

MASTER = "correct horse battery 9"


@pytest.fixture
def v(tmp_path, monkeypatch):
    monkeypatch.setattr(V, "N", 2 ** 10)  # quick for the tests; each file remembers its own cost
    x = V.Vault(tmp_path)
    x.got = x.create(MASTER)
    return x


def login(v, name="Jira", pw="s3cret-Value!42", **k):
    return v.save({"name": name, "kind": "login", "folder": "Work", "fields": [
        {"name": "username", "value": "amir"}, {"name": "password", "value": pw}, {"name": "url", "value": "https://jira.example"}], **k})


def test_nothing_readable_on_disk_and_names_neither(v, tmp_path):
    it = login(v)
    raw = "".join(f.read_text() for f in (tmp_path / "vault").iterdir())
    for w in ("s3cret-Value!42", "Jira", "amir", "jira.example", "Work", MASTER, v.got["recovery"]):
        assert w not in raw
    assert stat.S_IMODE(v.file.stat().st_mode) == 0o600
    assert "s3cret" not in json.dumps(v.public()) and it["fields"][1]["set"] and it["fields"][1]["strength"] >= 3
    again = V.Vault(tmp_path)
    assert again.exists and not again.unlocked and "items" not in again.public()
    with pytest.raises(V.VaultError, match="not the master"):
        again.unlock("wrong password 123")
    again.unlock(MASTER)
    assert again.reveal(it["id"], "password") == "s3cret-Value!42"


def test_recovery_code_and_a_new_master_password(v, tmp_path):
    it = login(v)
    x = V.Vault(tmp_path)
    with pytest.raises(V.VaultError):
        x.new_master("AAAAA-BBBBB", "another good one 77", recovery=True)
    x.new_master(v.got["recovery"].lower().replace("-", " "), "another good one 77", recovery=True)
    y = V.Vault(tmp_path)
    with pytest.raises(V.VaultError):
        y.unlock(MASTER)
    y.unlock("another good one 77")
    assert y.reveal(it["id"], "password") == "s3cret-Value!42"
    with pytest.raises(V.VaultError, match="longer"):
        y.new_master("another good one 77", "short")


def test_wrong_tries_slow_down(v):
    v.lock()
    for _ in range(5):
        with pytest.raises(V.VaultError):
            v.unlock("nope nope nope")
    with pytest.raises(V.VaultError, match="Wait"):
        v.unlock(MASTER)


def test_values_cannot_be_swapped_between_items(v):
    a, b = login(v, "A", "first-Password-1"), login(v, "B", "second-Password-2")
    vals = v._disk["values"]
    vals[f"{a['id']}/password/1"] = vals[f"{b['id']}/password/1"]
    with pytest.raises(V.VaultError, match="changed or damaged"):
        v.reveal(a["id"], "password")


def test_versions_restore_trash_and_health(v):
    a = login(v)
    v.save({"id": a["id"], "fields": [{"name": "username"}, {"name": "password", "value": "New-Value-999!x"}, {"name": "url"}]})
    it = v.public()["items"][0]
    assert [x["v"] for x in it["fields"][1]["versions"]] == [2, 1] and it["fields"][0]["value"] == "amir"
    v.save({"id": a["id"], "name": "Jira 2"})   # a rename keeps the values and makes no version
    assert v.reveal(a["id"], "password") == "New-Value-999!x" and len(v.public()["items"][0]["fields"][1]["versions"]) == 2
    v.restore(a["id"], "password", 1)
    assert v.reveal(a["id"], "password") == "s3cret-Value!42"
    b = login(v, "Other")
    login(v, "Weak", "abc", rotate=30)
    v._index["items"][b["id"]].update(rotate=1, rotated=1)
    h = v.public()["health"]
    assert set(h["reused"]) == {a["id"], b["id"]} and len(h["weak"]) == 1 and h["due"] == [b["id"]]
    v.delete(b["id"])
    assert len(v.public()["trash"]) == 1 and v.find("other") == []
    v.undelete(b["id"])
    v.delete(b["id"]), v.delete(b["id"], forever=True)
    assert not [k for k in v._disk["values"] if k.startswith(b["id"])]
    with pytest.raises(V.VaultError, match="already"):
        login(v, "Weak")


def test_only_a_window_that_gave_the_password_reads_values(v):
    v.check(v.got["session"])
    for bad in (None, "", "guess"):
        with pytest.raises(V.Locked):
            v.check(bad)
    v.lock()
    with pytest.raises(V.Locked):
        v.check(v.got["session"])


def test_it_locks_by_itself(v):
    login(v)
    v._used -= 61 * 60
    assert not v.unlocked and v._index == {}
    with pytest.raises(V.Locked):
        v.find()


def test_alfred_names_items_and_never_ones_kept_from_him(v):
    login(v), login(v, "Bank", alfred="never")
    assert [x["item"] for x in v.find()] == ["Work/Jira"] and "s3cret" not in json.dumps(v.find())
    assert v.use("work/jira", "x") == v.use("Jira/password", "x") == "s3cret-Value!42" and v.use("Jira/username", "x") == "amir"
    with pytest.raises(V.VaultError, match="no item"):
        v.use("Work/Bank", "x")
    assert any(e["by"] == "Alfred" and e["item"] == "Jira" for e in v.public()["log"])


def test_he_waits_until_it_is_open(v):
    v.lock()

    async def go():
        t = asyncio.create_task(v.wait_open("Jira"))
        await asyncio.sleep(0.05)
        assert not t.done() and v.waiting == "Jira"
        v.unlock(MASTER)
        assert await asyncio.wait_for(t, 1) and not v.waiting
    asyncio.run(go())


@pytest.mark.parametrize("pre", ["", "a", "ab", "user:"])
def test_values_are_hidden_in_every_usual_disguise(pre):
    s = "p@ss/W0rd+x y&z"
    b = base64.b64encode((pre + s + "tail").encode()).decode()
    out = V.hide(f"plain {pre}{s} b64 {b} hex {s.encode().hex()} url p%40ss%2FW0rd%2Bx%20y%26z json {json.dumps(s)}", [s])
    assert s not in out and s.encode().hex() not in out and "%40ss" not in out
    left = out.split("b64 ")[1].split(" ")[0]
    assert "[hidden]" in left and len(left) < 30


def test_sharing_reaches_only_that_vault(v, tmp_path):
    a = login(v)
    sara, eve = V.Vault(tmp_path / "s"), V.Vault(tmp_path / "e")
    sara.create(MASTER), eve.create(MASTER)
    blob = v.pack(a["id"], sara.public_key, "amir", "sara")
    assert "s3cret" not in blob and "Jira" not in blob
    sara.lock()
    sara.receive(blob, "amir", "Amir", "sara")   # locked: stays sealed
    sara.unlock(MASTER)
    m = sara.public()["inbox"][0]
    assert (m["name"], m["who"]) == ("Jira", "Amir") and not sara.public()["items"]
    got = sara.answer(m["id"], True, "Shared")
    assert sara.reveal(got["id"], "password") == "s3cret-Value!42" and got["from"] == "Amir" and not sara.public()["inbox"]
    eve.receive(blob, "amir", "Amir", "eve")
    sara.receive(blob, "mallory", "Mallory", "sara")   # passed off as someone else's
    assert not eve.public()["inbox"] and not sara.public()["inbox"]


# ---- Alfred's side: the gate, the tools, the API ----
@pytest.fixture
def butler(v, tmp_path):
    import sys
    from pathlib import Path
    from alfredo import hands as H
    from alfredo.brain import Butler
    from alfredo.records import Records

    async def quiet(_ev):
        pass
    b = Butler(tmp_path, tmp_path, "sam", quiet, Records(tmp_path))
    b.vault = v
    b.hands = H.Hands(tmp_path, quiet, Path(__file__).with_name("fake_hands.py"), sys.executable)
    b.hands.missing = lambda: ""
    b.asked = []

    async def ask(name, data, summary, risk, ctx):
        from claude_agent_sdk import PermissionResultDeny
        b.asked.append((name, risk))
        return PermissionResultDeny(message="asked")
    b._ask_person = ask

    async def no(*_):
        pass
    b._notify = no
    b.t = {t.name: t for t in b.tool_list}
    return b


def said(r):
    return r["content"][0]["text"]


def test_a_command_gets_the_secret_and_the_brain_does_not(butler):
    login(butler.vault)

    async def go():
        r = await butler.t["vault_run"].handler({"command": 'echo "[$PW]"; echo -n "$PW" | base64; echo ok; test "$PW" = \'s3cret-Value!42\' && echo same', "secrets": {"PW": "Work/Jira"}})
        assert "same" in said(r) and "s3cret" not in said(r) and base64.b64encode(b"s3cret-Value!42").decode() not in said(r)
        r = await butler.t["vault_run"].handler({"command": "true", "secrets": {"LD_PRELOAD": "Work/Jira"}})
        assert r["is_error"]
        r = await butler.t["vault_run"].handler({"command": "sleep 30", "secrets": {"PW": "Work/Jira"}, "timeout": 1})
        return r
    from alfredo import brain
    assert brain and "too long" in said(asyncio.run(go()))


def test_who_may_use_the_vault(butler):
    from claude_agent_sdk import PermissionResultAllow as Yes
    a = login(butler.vault)
    run = ("mcp__alfred__vault_run", {"command": "echo hi", "secrets": {"P": "Work/Jira"}})

    async def go():
        butler.records.set_access("full")
        assert isinstance(await butler._can_use_tool("mcp__alfred__vault_find", {}, None), Yes)
        await butler._can_use_tool(*run, None)
        assert len(butler.asked) == 1                                   # asks, even with full access
        butler.vault.save({"id": a["id"], "alfred": "free"})
        assert isinstance(await butler._can_use_tool(*run, None), Yes)
        butler.heard_others = True                                       # a teammate's words were read
        await butler._can_use_tool(*run, None)
        butler.heard_others = False
        butler.vault.save({"id": a["id"], "critical": True})
        await butler._can_use_tool(*run, None)
        assert len(butler.asked) == 3
        butler.vault.save({"id": a["id"], "critical": False, "alfred": "never"})
        r = await butler._can_use_tool(*run, None)
        assert "no item" in r.message and len(butler.asked) == 3
        butler.rule = {"name": "morning"}
        r = await butler._can_use_tool("mcp__alfred__vault_find", {}, None)
        assert not isinstance(r, Yes)
    asyncio.run(go())


def test_the_gate_waits_for_the_unlock_and_goes_on(butler):
    from claude_agent_sdk import PermissionResultAllow as Yes
    butler.vault.lock()

    async def go():
        t = asyncio.create_task(butler._can_use_tool("mcp__alfred__vault_find", {"query": "x"}, None))
        await asyncio.sleep(0.1)
        assert not t.done()
        butler.vault.unlock(MASTER)
        assert isinstance(await asyncio.wait_for(t, 2), Yes)
    asyncio.run(go())
    assert any("unlock the vault" in e.get("text", "") for e in butler.history)


def test_typing_and_made_up_passwords_never_show(butler):
    async def go():
        r = await butler.t["vault_new"].handler({"name": "Shop", "kind": "login", "fields": {"username": "amir"}, "make": "password"})
        pw = butler.vault.use("Shop/password", "x")
        assert len(pw) == 24 and pw not in said(r)
        r = await butler.t["vault_type"].handler({"item": "Shop", "where": "shop.example"})
        assert r["is_error"]
        await butler.hands.start("x")
        r = await butler.t["vault_type"].handler({"item": "Shop", "where": "shop.example", "enter": True})
        await butler.hands.stop()
        assert len(r["content"]) == 1 and pw not in said(r) and "Did 3 of 3" in said(r)
    asyncio.run(go())
    assert butler.vault.use("Shop", "x") not in json.dumps(butler.history)


def test_api_needs_the_windows_own_key(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from alfredo import server
    monkeypatch.setattr(V, "N", 2 ** 10)
    x = V.Vault(tmp_path / "api")
    monkeypatch.setattr(server, "vault", x)
    monkeypatch.setattr(server.ops, "vault", x)
    from alfredo.auth import Auth
    (tmp_path / "auth").mkdir()
    monkeypatch.setattr(server, "auth", Auth(tmp_path / "auth"))   # never the real ones of this computer
    monkeypatch.setattr(server.crew, "ping", lambda *a, **k: None)
    c = TestClient(server.app)
    desk = {"Authorization": "Bearer " + server.auth.desktop_token}
    r = c.post("/api/vault/create", json={"password": MASTER}, headers=desk).json()
    key = desk | {"X-Vault": r["session"]}
    it = c.post("/api/vault/save", json={"name": "A", "kind": "login", "fields": [{"name": "password", "value": "Hidden-Value-1"}]}, headers=key).json()
    ask = {"id": it["id"], "field": "password"}
    assert c.post("/api/vault/reveal", json=ask, headers=key).json()["value"] == "Hidden-Value-1"
    assert c.post("/api/vault/reveal", json=ask, headers=desk).status_code == 423   # Alfred's shell has the desktop token, not this
    seen = c.get("/api/vault", headers=desk).json()
    assert seen["unlocked"] and not seen["session"] and "items" not in seen
    assert "Hidden-Value-1" not in c.get("/api/vault", headers=key).text
    phone = {"Authorization": "Bearer " + server.auth.issue("phone", "Phone")}
    assert c.get("/api/vault", headers=phone).status_code == 403                      # plain HTTP
    assert c.get("https://testserver/api/vault", headers=phone).status_code == 200


def test_a_secret_travels_sealed_to_a_teammate(tmp_path, monkeypatch):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_crew import World, meet, titles
    monkeypatch.setattr(V, "N", 2 ** 10)
    w = World(tmp_path, monkeypatch)

    async def go():
        a, b = w.make("amir", 1), w.make("sara", 2)
        a.vault, b.vault = V.Vault(a.home), V.Vault(b.home)
        a.vault.create(MASTER)
        a.vault.unlock(MASTER)
        await meet(w, a, b)
        it = login(a.vault)
        with pytest.raises(ValueError, match="no vault"):
            await a.send_secret(it["id"], b.id.pid)
        b.vault.create(MASTER)
        b.vault.lock()                                     # it arrives while theirs is locked
        b.ping()
        await w.settle()
        assert a.view()["people"][0]["vault"] is True
        w.down |= {b.url}
        await a.send_secret(it["id"], b.id.pid)
        for f in [p for p in a.home.rglob("*") if p.is_file()]:   # waiting in our queue: sealed
            assert b"s3cret-Value!42" not in f.read_bytes()
        w.down.clear()
        await w.settle()
        assert titles(b, "secret")
        b.vault.unlock(MASTER)
        m = b.vault.public()["inbox"][0]
        assert m["who"] == a.name
        b.vault.answer(m["id"], True)
        assert b.vault.use("Jira/password", "x") == "s3cret-Value!42"
    asyncio.run(go())


def test_phone_biometric_ecdh_enroll_unlock_replay_and_revoke(tmp_path, monkeypatch):
    """Phone Fingerprint / Face ID unlock works over plain HTTP via ECDH P-256 + HKDF + AES-GCM,
    rejects replays and wrong keys, wakes vault.wait_open(), and revokes cleanly."""
    import os
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    from fastapi.testclient import TestClient
    from alfredo import server
    from alfredo.auth import Auth

    monkeypatch.setattr(V, "N", 2 ** 10)
    x = V.Vault(tmp_path / "bio")
    monkeypatch.setattr(server, "vault", x)
    monkeypatch.setattr(server.ops, "vault", x)
    (tmp_path / "auth").mkdir()
    monkeypatch.setattr(server, "auth", Auth(tmp_path / "auth"))
    monkeypatch.setattr(server.crew, "ping", lambda *a, **k: None)

    def seal_for_server(pub_b64: str, ch_b64: str, plain_obj: dict) -> dict:
        srv_pub = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), V.unb64(pub_b64))
        c_priv = ec.generate_private_key(ec.SECP256R1())
        shared = c_priv.exchange(ec.ECDH(), srv_pub)
        ch_bytes = V.unb64(ch_b64)
        aes_key = HKDF(algorithm=hashes.SHA256(), length=32, salt=ch_bytes, info=b"alfred-vault-bio-v1").derive(shared)
        iv = os.urandom(12)
        ct = AESGCM(aes_key).encrypt(iv, json.dumps(plain_obj).encode(), ch_bytes)
        c_pub = c_priv.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        return {"challenge": ch_b64, "pub": V.b64(c_pub), "iv": V.b64(iv), "ct": V.b64(ct)}

    c = TestClient(server.app)
    desk = {"Authorization": "Bearer " + server.auth.desktop_token}
    c.post("/api/vault/create", json={"password": MASTER}, headers=desk)
    c.post("/api/vault/lock", json={}, headers=desk)
    assert not x.unlocked

    phone_tok = server.auth.issue("phone", "Amir Phone")
    phone = {"Authorization": "Bearer " + phone_tok}

    # 1) Plain GET /api/vault still requires HTTPS, while /api/vault/bio-status works on HTTP
    assert c.get("/api/vault", headers=phone).status_code == 403
    st = c.get("/api/vault/bio-status", headers=phone).json()
    assert st["exists"] is True and st["unlocked"] is False and st["enrolled"] is False

    # 2) Unsealed HTTP enroll is refused
    bio_key = V.b64(os.urandom(32))
    assert c.post("/api/vault/bio-enroll", json={"bio_key": bio_key, "password": MASTER}, headers=phone).status_code == 403

    # 3) ECDH-sealed HTTP enroll succeeds and unlocks the vault (without leaking session over HTTP)
    env = seal_for_server(st["transport_pub"], st["challenge"], {"bio_key": bio_key, "password": MASTER})
    r = c.post("/api/vault/bio-enroll", json={"sealed": env}, headers=phone)
    assert r.status_code == 200 and r.json()["enrolled"] is True and "session" not in r.json()
    assert x.unlocked

    # Replaying the exact same envelope fails (one-time challenge consumed)
    assert c.post("/api/vault/bio-enroll", json={"sealed": env}, headers=phone).status_code == 400

    # 4) Lock the vault, then unlock remotely from phone over plain HTTP with Fingerprint/Face ID
    c.post("/api/vault/lock", json={}, headers=desk)
    assert not x.unlocked
    st2 = c.get("/api/vault/bio-status", headers=phone).json()
    assert st2["enrolled"] is True
    # Wrong bio_key rejected
    bad_env = seal_for_server(st2["transport_pub"], st2["challenge"], {"bio_key": V.b64(os.urandom(32))})
    assert c.post("/api/vault/bio-unlock", json={"sealed": bad_env}, headers=phone).status_code == 400
    assert not x.unlocked

    # Real bio_key unlocks vault cleanly!
    st3 = c.get("/api/vault/bio-status", headers=phone).json()
    good_env = seal_for_server(st3["transport_pub"], st3["challenge"], {"bio_key": bio_key})
    r2 = c.post("/api/vault/bio-unlock", json={"sealed": good_env}, headers=phone)
    assert r2.status_code == 200 and r2.json()["unlocked"] is True and "session" not in r2.json()
    assert x.unlocked

    # Over HTTPS, bio-unlock also returns a vault session for opening the Vault drawer
    c.post("/api/vault/lock", json={}, headers=desk)
    st4 = c.get("https://testserver/api/vault/bio-status", headers=phone).json()
    good_https = seal_for_server(st4["transport_pub"], st4["challenge"], {"bio_key": bio_key})
    r3 = c.post("https://testserver/api/vault/bio-unlock", json={"sealed": good_https}, headers=phone)
    assert r3.status_code == 200 and r3.json().get("session")

    # 5) Revoking removes biometric access
    assert c.post("/api/vault/bio-revoke", json={}, headers=phone).status_code == 200
    c.post("/api/vault/lock", json={}, headers=desk)
    st5 = c.get("/api/vault/bio-status", headers=phone).json()
    assert st5["enrolled"] is False
    env5 = seal_for_server(st5["transport_pub"], st5["challenge"], {"bio_key": bio_key})
    assert c.post("/api/vault/bio-unlock", json={"sealed": env5}, headers=phone).status_code == 400
