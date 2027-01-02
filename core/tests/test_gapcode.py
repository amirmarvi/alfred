"""Alfred on GapCode: the Codex engine with GapGPT's program, sign-in and models."""
import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from alfredo import brains, codex  # noqa: E402
from alfredo.accounts import DEFAULT, FREE, GAPCODE_DEFAULT, Accounts  # noqa: E402
from alfredo.brain import Butler  # noqa: E402
from alfredo.records import Records  # noqa: E402
from alfredo.usage import Usage  # noqa: E402

FAKE = str(Path(__file__).with_name("fake_codex.py"))


@pytest.fixture
def gap(tmp_path, monkeypatch):
    """GapCode is here and signed in; Codex isn't."""
    own = tmp_path / "gapcode"
    own.mkdir()
    (own / "auth.json").write_text("{}")
    log = tmp_path / "fake.log"
    monkeypatch.setenv("GAPCODE_HOME", str(own))
    monkeypatch.setenv("ALFREDO_GAPCODE", FAKE)
    monkeypatch.setenv("FAKE_LOG", str(log))
    monkeypatch.setattr(codex, "find_codex", lambda fresh=False: None)
    return lambda: [json.loads(x) for x in log.read_text().splitlines()]


def test_listed_only_when_signed_in(tmp_path, gap):
    acc = Accounts(tmp_path)
    assert acc.names() == [FREE, DEFAULT, GAPCODE_DEFAULT]
    acc.set_active(GAPCODE_DEFAULT)
    assert acc.engine() == "codex" and acc.active() == GAPCODE_DEFAULT
    with pytest.raises(ValueError):
        acc.check_name("gapcode")
    (tmp_path / "gapcode" / "auth.json").unlink()
    assert GAPCODE_DEFAULT not in acc.names()


@pytest.mark.parametrize("chosen", ["", "glm-5.3"])
def test_a_turn_on_gapcode(tmp_path, gap, chosen):
    home, work, sent = tmp_path / "home", tmp_path / "work", []
    home.mkdir(); work.mkdir()

    async def broadcast(ev):
        sent.append(ev)
    b = Butler(home, work, "tester", broadcast, Records(home))
    b.accounts.set_active(GAPCODE_DEFAULT)
    if chosen:
        b.accounts.set_brain(GAPCODE_DEFAULT, chosen)

    async def go():
        await b.start()
        try:
            await b.say("hi", "c1")
            for _ in range(400):
                if any(e["type"] == "turn_end" for e in sent):
                    return
                await asyncio.sleep(0.02)
            raise AssertionError("the turn never ended")
        finally:
            await b.stop()
    asyncio.run(go())
    assert next(e for e in sent if e["type"] == "turn_end")["text"] == "Hello"
    assert b.engine_label == "GapCode" and b.codex_threads == {GAPCODE_DEFAULT: "t1"}
    log = gap()
    hello = next(m for m in log if m.get("got") == "initialize")["params"]
    assert hello["clientInfo"]["name"] == "alfred"  # never poses as another program
    for what in ("thread/start", "turn/start"):  # GapCode's own default is a GPT model, which its key refuses us
        assert next(m for m in log if m.get("got") == what)["params"]["model"] == (chosen or codex.GapServer.MODEL)


def test_models_leave_out_what_the_key_refuses(tmp_path, gap, monkeypatch):
    async def request(self, method, params=None, timeout=None):
        return {"data": [{"model": m, "displayName": m} for m in ("gpt-6.3-astra", "claude-opus-5-6", "glm-5.3", "kimi-3")]}

    async def nothing(self):
        return {}
    monkeypatch.setattr(codex.AppServer, "start", nothing)
    monkeypatch.setattr(codex.AppServer, "request", request)

    class B:
        accounts = Accounts(tmp_path)
    got = asyncio.run(brains._codex(B, GAPCODE_DEFAULT))
    assert [m["id"] for m in got] == ["", "glm-5.3", "kimi-3"] and got[0]["note"] == codex.GapServer.MODEL


def test_usage_and_a_missing_program(tmp_path, gap, monkeypatch):
    u = Usage(Accounts(tmp_path))
    r = asyncio.run(u.report(GAPCODE_DEFAULT))
    assert r["ok"] and [m["pct"] for m in r["meters"]] == [12.0, 40.0]
    monkeypatch.setenv("ALFREDO_GAPCODE", "")
    with pytest.raises(codex.AppServerError, match="GapCode isn't installed"):
        asyncio.run(codex.GapServer().start())


def test_open_in_gapcode(tmp_path, gap, monkeypatch):
    """The person's own session: every model GapCode lists, no prompt from Alfred."""
    import subprocess

    from alfredo import gapopen
    assert gapopen.models() == []
    (tmp_path / "gapcode" / "models_cache.json").write_text(json.dumps({"models": [
        {"slug": "claude-opus-5-6", "display_name": "Claude Opus 5.6", "visibility": "list"},
        {"slug": "old", "display_name": "Old", "visibility": "hide"}]}))
    assert gapopen.models() == [{"id": "claude-opus-5-6", "label": "Claude Opus 5.6"}]

    folder = tmp_path / "it's $(touch bad)"
    folder.mkdir()
    exe = tmp_path / "gap code"
    exe.write_text('#!/bin/bash\npwd -P > "$OUT"\nprintf "%s\\n" "$@" >> "$OUT"\n')
    exe.chmod(0o700)
    run, out = tmp_path / "run.command", tmp_path / "out"
    run.write_text(gapopen.script(str(exe), folder, "claude-opus-5-6"))
    subprocess.run(["bash", str(run)], env={"OUT": str(out), "SHELL": "/usr/bin/true", "PATH": "/usr/bin:/bin"}, check=True)
    assert out.read_text().splitlines() == [str(folder.resolve()), "--model", "claude-opus-5-6"]
    assert not run.exists() and not (folder / "bad").exists()

    with pytest.raises(ValueError, match="doesn't offer"):
        asyncio.run(gapopen.open_window(folder, "old"))
    with pytest.raises(ValueError, match="isn't on this computer"):
        asyncio.run(gapopen.open_window(tmp_path / "nowhere"))
    monkeypatch.setenv("ALFREDO_GAPCODE", "")
    with pytest.raises(RuntimeError, match="isn't installed"):
        asyncio.run(gapopen.open_window(folder))


def test_open_in_gapcode_on_windows(tmp_path):
    """The Windows terminal script: GapCode in the project, the chosen model, a shell left open."""
    from alfredo import gapopen
    folder = tmp_path / "my project"
    folder.mkdir()
    exe = r"C:\Users\me\.gapcode\bin\gapcode.cmd"
    lines = gapopen.script_win(exe, folder, "glm-5.3").splitlines()
    assert lines[0] == "@echo off"
    assert lines[1] == f'cd /d "{folder}"'
    assert lines[2] == f'"{exe}" --model "glm-5.3"'
    assert lines[3] == "cmd /k"
    assert gapopen.script_win(exe, folder).splitlines()[2] == f'"{exe}"'
