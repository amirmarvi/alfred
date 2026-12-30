"""The company's OpsVault through Alfred's vault (opsvault.py): sign-in, reading, revealing, and what a brain gets."""
import asyncio
import json
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fake_opsvault as fake  # noqa: E402
from alfredo import opsvault as O  # noqa: E402
from alfredo import vault as V  # noqa: E402

MASTER = "correct horse battery"


@pytest.fixture
def v(tmp_path, monkeypatch):
    monkeypatch.setattr(V, "N", 2 ** 10)
    x = V.Vault(tmp_path)
    x.create(MASTER)
    return x


@pytest.fixture
def far():
    url, s, stop = fake.start()
    yield url, s
    stop()


def test_sign_in_read_and_reveal(v, far, tmp_path):
    url, s = far
    o = O.OpsVault(v, fake.browser(s))

    async def go():
        got = await o.connect(url)
        assert got == {"on": True, "url": url, "name": "Sam Reed", "use": "ask", "preset": "", "off": ""}
        ask = s["asks"][0]
        assert ask["client_id"] == "opsvault-alfred" and ask["redirect_uri"].startswith("http://127.0.0.1:") and ask["acr_values"] == "mfa" and "prompt" not in ask
        rows = await o.rows()
        assert [(r["folder"], r["name"]) for r in rows] == [("Tools", "Grafana"), ("Tools/Production", "pg-main admin"), ("Tools/Production", "Registry push")]
        assert await o.use("OpsVault/Tools/Production/pg-main admin", "Used in a command") == fake.SECRET
        assert await o.use("opsvault/grafana/username", "x") == "viewer"
        assert s["log"] == [("pg-main admin", "Alfred: Used in a command")]                 # their audit log says it was Alfred
        assert v.public()["log"][0]["item"] == "OpsVault/pg-main admin"
        with pytest.raises(V.VaultError, match="reason"):
            await o.value(fake.B, "password", "Shown", reason="no")
        with pytest.raises(V.VaultError, match="say why"):
            await o.value(fake.B, "password", "Shown in Alfred")                              # never a made-up reason
        with pytest.raises(V.VaultError, match="no item"):
            await o.named("OpsVault/nope")
        for f in [p for p in tmp_path.rglob("*") if p.is_file()]:                             # nothing of it is readable on disk
            assert not any(x.encode() in f.read_bytes() for x in (fake.SECRET, s["refresh"], "pg-main", url))
        with pytest.raises(V.VaultError):
            await o.item("../../me")
    asyncio.run(go())


def test_old_sessions_and_step_up(v, far):
    url, s = far
    o = O.OpsVault(v, fake.browser(s))

    async def go():
        await o.connect(url)
        o._until = 0
        await o.rows(True)                                                                   # refreshed quietly
        assert s["opened"] == 1
        s["access"] = "gone"
        await o.rows(True)                                                                   # refused once: refreshed again
        assert s["opened"] == 1
        s["auth_time"] = time.time() - 1000
        got = await asyncio.gather(*(o.value(fake.A, "password", "Shown") for _ in range(3)))  # too long ago for a secret: one page for all
        assert got == [fake.SECRET] * 3 and s["opened"] == 2 and s["asks"][-1]["prompt"] == "login"
        s["refresh"], o._until = "ended", 0
        await o.rows(True)
        assert s["opened"] == 3
        v.lock()
        assert not o._access and not o._rows and not o.on
        with pytest.raises(V.VaultError):
            await o.rows()
        v.unlock(MASTER)
        await o.rows()                                                                       # still connected after a lock
        await o.disconnect()
        assert not o.on and "ended" not in s["revoked"][0]
    asyncio.run(go())


def test_a_wrong_answer_never_signs_in(v, far, monkeypatch):
    url, s = far
    monkeypatch.setattr(O, "SIGN_IN", 0.8)

    async def go():
        for tamper in (lambda b: b.replace("state=", "state=x"), lambda b: b.replace("/opsvault?", "/other?")):
            with pytest.raises(V.VaultError, match="Nobody"):
                await O.OpsVault(v, fake.browser(s, tamper)).connect(url)
        with pytest.raises(V.VaultError, match="couldn't be finished"):
            await O.OpsVault(v, fake.browser(s, lambda b: b.replace("code=", "code=x"))).connect(url)
        for bad in ("http://ops.example.com", "https://a:b@ops.example.com", ""):
            with pytest.raises(V.VaultError):
                await O.OpsVault(v, fake.browser(s)).connect(bad)
        assert not (v._index.get("opsvault") or {})
    asyncio.run(go())


def test_what_the_brain_gets(v, far, tmp_path):
    from claude_agent_sdk import PermissionResultAllow as Yes, PermissionResultDeny as No
    from alfredo.brain import Butler
    from alfredo.records import Records
    url, s = far

    async def quiet(_):
        pass
    b = Butler(tmp_path, tmp_path, "sam", quiet, Records(tmp_path))
    b.vault, b.ops, asked = v, O.OpsVault(v, fake.browser(s)), []
    t = {x.name: x.handler for x in b.tool_list}

    async def ask(name, *a):
        asked.append(name)
        return No(message="asked")
    b._ask_person = ask
    said = lambda r: r["content"][0]["text"]  # noqa: E731
    run = lambda item: ("mcp__alfred__vault_run", {"command": "echo hi", "secrets": {"P": item}}, None)  # noqa: E731

    async def go():
        await b.ops.connect(url)
        b.records.set_access("full")
        out = said(await t["vault_find"]({"query": "production"}))
        assert "OpsVault/Tools/Production/pg-main admin" in out and "Grafana" not in out
        r = await t["vault_run"]({"command": 'echo "[$P]"; test "$P" = "Ops-Secret-90210!" && echo same', "secrets": {"P": "OpsVault/Tools/Production/pg-main admin"}})
        assert "same" in said(r) and fake.SECRET not in said(r)
        await b._can_use_tool(*run("OpsVault/Tools/Grafana"))
        assert len(asked) == 1
        b.ops.set_use("free")
        assert isinstance(await b._can_use_tool(*run("OpsVault/Tools/Grafana")), Yes)
        await b._can_use_tool(*run("OpsVault/Tools/Production/Registry push"))               # critical there: always asks
        assert len(asked) == 2
        b.ops.set_use("never")
        assert "may not use" in (await b._can_use_tool(*run("OpsVault/Tools/Grafana"))).message
        assert "OpsVault" not in said(await t["vault_find"]({}))
        assert fake.SECRET not in json.dumps(b.history)
    asyncio.run(go())
