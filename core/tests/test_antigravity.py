"""Alfred on Antigravity (agy acp): the account, a whole turn, the gate, Alfred's tools over MCP, models,
usage; and Model and effort for every brain."""
import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from alfredo import antigravity, brains  # noqa: E402
from alfredo.accounts import AGY_DEFAULT, DEFAULT, FREE, Accounts  # noqa: E402
from alfredo.brain import Butler  # noqa: E402
from alfredo.records import Records  # noqa: E402

FAKE = str(Path(__file__).with_name("fake_agy.py"))


@pytest.fixture
def fake(tmp_path, monkeypatch):
    log = tmp_path / "fake.log"
    monkeypatch.setenv("ALFREDO_AGY", FAKE)
    monkeypatch.setenv("FAKE_LOG", str(log))
    brains.forget()

    def lines():
        return [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []
    return lines


@pytest.fixture
def butler(tmp_path, fake):
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir(); work.mkdir()
    sent = []

    async def broadcast(ev):
        sent.append(ev)
        if ev["type"] == "approval" and b.say_yes is not None:
            asyncio.get_running_loop().call_soon(b.answer, ev["id"], b.say_yes, "phone")

    b = Butler(home, work, "tester", broadcast, Records(home))
    b.sent, b.say_yes = sent, None
    b.records.set_access("ask")
    b.accounts.set_active(AGY_DEFAULT)
    return b


async def one_turn(b, text):
    n = len([e for e in b.sent if e["type"] == "turn_end"])
    await b.say(text, "c1")
    for _ in range(500):
        if len([e for e in b.sent if e["type"] == "turn_end"]) > n:
            return [e for e in b.sent if e["type"] == "turn_end"][-1]
        await asyncio.sleep(0.02)
    raise AssertionError("the turn never ended")


def test_account_is_listed_only_with_agy(tmp_path, monkeypatch):
    acc = Accounts(tmp_path)
    assert AGY_DEFAULT not in acc.names()  # conftest hides this computer's agy
    monkeypatch.setenv("ALFREDO_AGY", FAKE)
    assert acc.names() == [FREE, DEFAULT, AGY_DEFAULT]
    acc.set_active(AGY_DEFAULT)
    assert acc.engine() == "antigravity" and acc.env() == {}
    pub = acc.public()
    assert pub["agy_installed"] and pub["engine"] == "antigravity"
    assert next(a for a in pub["accounts"] if a["name"] == AGY_DEFAULT)["label"] == "This computer's Antigravity login"
    with pytest.raises(ValueError):
        acc.check_name("antigravity")


def test_models_group_levels():
    got = antigravity.group_models([("gemini-4-neon-high", "Gemini Neon (High)"), ("gemini-4-neon-low", "Gemini Neon (Low)"),
                                    ("gemini-4-neon-xhigh", "Gemini Neon (XHigh)"), ("gemini-pro-orchestrator", "Orchestrator (Carbon)")])
    assert got == [{"id": "gemini-4-neon", "label": "Gemini Neon", "efforts": ["low", "high", "xhigh"], "default_effort": "high"},
                   {"id": "gemini-pro-orchestrator", "label": "Orchestrator (Carbon)", "efforts": [], "default_effort": ""}]
    assert antigravity.closest("xhigh", ["low", "medium", "high"]) == "high"
    assert antigravity.closest("medium", ["low", "high"]) == "low"
    assert antigravity.closest("max", []) is None


def test_usage_meters(fake, monkeypatch):
    r = asyncio.run(antigravity.usage_report(AGY_DEFAULT))
    assert r["ok"]
    assert [(m["key"], m["label"], m["pct"]) for m in r["meters"]] == [
        ("seven_day", "Gemini, weekly", 12.0), ("five_hour", "Gemini, 5-hour", 4.0), ("seven_day", "Claude and GPT, weekly", 88.0)]
    monkeypatch.setenv("FAKE_SIGNED_OUT", "1")
    r = asyncio.run(antigravity.usage_report(AGY_DEFAULT))
    assert not r["ok"] and "agy login" in r["why"]


def test_turn_streams_and_keeps_its_session(butler, fake):
    async def go():
        await butler.start()
        try:
            end = await one_turn(butler, "hi")
            sid = butler.agy.session_id
            await one_turn(butler, "again")
            return end, sid
        finally:
            await butler.stop()
    end, sid = asyncio.run(go())
    assert end["text"] == "Hello"
    assert "".join(e["text"] for e in butler.sent if e["type"] == "delta").startswith("Hello")
    assert butler.codex_threads[AGY_DEFAULT] == sid
    new = next(m for m in fake() if m.get("method") == "session/new")["params"]
    assert "You're running on Antigravity" in new["_meta"]["antigravity"]["systemPrompt"]["append"]
    assert new["mcpServers"][0]["url"].startswith("http://127.0.0.1:")
    assert butler.records.today()["input"] >= 20


def test_session_resumes_and_restarts_when_gone(butler, fake):
    butler.codex_threads[AGY_DEFAULT] = "gone"

    async def go():
        await butler.start()
        try:
            return await one_turn(butler, "hi")
        finally:
            await butler.stop()
    assert asyncio.run(go())["text"] == "Hello"
    methods = [m.get("method") for m in fake()]
    assert methods.index("session/resume") < methods.index("session/new")
    assert butler.codex_threads[AGY_DEFAULT] != "gone"


def test_gate_read_only_runs_risky_asks(butler, fake):
    async def go():
        await butler.start()
        try:
            await one_turn(butler, "ls read")
            butler.say_yes = False
            await one_turn(butler, "rm")
        finally:
            await butler.stop()
    asyncio.run(go())
    perms = {p["permission"]: p["answer"]["result"]["outcome"]["optionId"] for p in fake() if "permission" in p}
    assert perms["run_command"] == "deny"  # the last one asked (rm) was declined by the person
    asks = [e for e in butler.sent if e["type"] == "approval"]
    assert len(asks) == 1 and "rm -rf /tmp/x" in asks[0]["detail"]
    tools = [(e["verb"], e["summary"]) for e in butler.sent if e["type"] == "tool"]
    assert ("Ran", "ls -la") in tools and ("Read", "/etc/hosts") in tools
    results = [e for e in butler.sent if e["type"] == "tool_result"]
    assert results[0]["ok"] and results[0]["output"] == "total 0"


def test_alfreds_tools_over_mcp(butler, fake, tmp_path):
    f = tmp_path / "report.txt"
    f.write_text("hello")

    async def go():
        await butler.start()
        try:
            await one_turn(butler, f"tool {f}")
        finally:
            await butler.stop()
    asyncio.run(go())
    m = next(x["mcp"] for x in fake() if "mcp" in x)
    assert m["discover"]["error"]["code"] == -32601  # so Antigravity falls back to initialize
    assert m["init"]["result"]["serverInfo"]["name"] == "alfred"
    assert "send_to_phone" in m["tools"] and "reminder_add" in m["tools"]
    assert not m["call"]["result"]["isError"]
    assert any(e["type"] == "file" and e["name"] == "report.txt" for e in butler.sent)
    assert ("Sent to your phone", str(f)) in [(e["verb"], e["summary"]) for e in butler.sent if e["type"] == "tool"]


def test_bridge_refuses_strangers(butler):
    async def go():
        bridge = antigravity.ToolBridge(butler)
        await bridge.start()
        try:
            r, w = await asyncio.open_connection("127.0.0.1", bridge.port)
            body = b'{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
            w.write(b"POST /mcp/" + bridge.secret.encode() + b" HTTP/1.1\r\nContent-Length: %d\r\n\r\n" % len(body) + body)
            await w.drain()
            no_token = await r.read()
            r, w = await asyncio.open_connection("127.0.0.1", bridge.port)
            w.write(b"POST /mcp/wrong HTTP/1.1\r\nAuthorization: Bearer " + bridge.secret.encode()
                    + b"\r\nContent-Length: %d\r\n\r\n" % len(body) + body)
            await w.drain()
            wrong_path = await r.read()
            return no_token, wrong_path
        finally:
            await bridge.close()
    a, b = asyncio.run(go())
    assert a.startswith(b"HTTP/1.1 403") and b.startswith(b"HTTP/1.1 403")


def test_rule_turn_stays_read_only(butler, fake):
    async def go():
        await butler.start()
        try:
            n = len([e for e in butler.sent if e["type"] == "turn_end"])
            await butler.run_rule({"name": "Morning", "prompt": "rm", "at": "08:00"})
            for _ in range(500):
                if len([e for e in butler.sent if e["type"] == "turn_end"]) > n:
                    break
                await asyncio.sleep(0.02)
        finally:
            await butler.stop()
    asyncio.run(go())
    assert not [e for e in butler.sent if e["type"] == "approval"]
    assert [p for p in fake() if "permission" in p][0]["answer"]["result"]["outcome"]["optionId"] == "deny"


def test_interrupt_cancels_the_session(butler, fake):
    async def go():
        await butler.start()
        try:
            await butler.say("slow", "c1")
            for _ in range(200):
                if butler.busy and butler.agy and butler.agy._busy:
                    break
                await asyncio.sleep(0.02)
            await butler.interrupt()
            for _ in range(300):
                if any(e["type"] == "turn_end" for e in butler.sent):
                    break
                await asyncio.sleep(0.02)
        finally:
            await butler.stop()
    asyncio.run(go())
    assert any(m.get("method") == "session/cancel" for m in fake())
    assert any(e["type"] == "turn_end" for e in butler.sent)


def test_model_and_effort_reach_the_session(butler, fake):
    butler.accounts.set_brain(AGY_DEFAULT, "gemini-4-carbon", "medium")

    async def go():
        await butler.start()
        try:
            await one_turn(butler, "hi")
            await butler.set_brain(AGY_DEFAULT, "gemini-4-neon", "xhigh")  # live, same session
            await one_turn(butler, "hi")
        finally:
            await butler.stop()
    asyncio.run(go())
    sets = [(m["params"]["configId"], m["params"]["value"]) for m in fake() if m.get("method") == "session/set_config_option"]
    # Carbon has no medium here: the closest below it is used
    assert sets == [("model", "gemini-4-carbon"), ("thought_level", "low"), ("model", "gemini-4-neon"), ("thought_level", "xhigh")]
    assert len([m for m in fake() if m.get("method") == "session/new"]) == 1
    assert any(e["type"] == "account" for e in butler.sent)


def test_choices_for_each_brain(butler, fake):
    got = asyncio.run(brains.choices(butler, AGY_DEFAULT))
    assert got["can_choose"] and got["engine"] == "antigravity"
    ids = [m["id"] for m in got["models"]]
    assert ids[0] == "" and "gemini-4-neon" in ids and "claude-opus-5-5" in ids
    neon = next(m for m in got["models"] if m["id"] == "gemini-4-neon")
    assert neon["efforts"] == ["low", "high", "xhigh"]
    free = asyncio.run(brains.choices(butler, FREE))
    assert not free["can_choose"] and "hub" in free["why"]
    with pytest.raises(KeyError):
        asyncio.run(brains.choices(butler, "nobody"))


def test_brain_choice_is_kept_per_account(tmp_path):
    acc = Accounts(tmp_path)
    assert acc.brain(DEFAULT) == {"model": "", "effort": ""}
    acc.set_brain(DEFAULT, "opus", "max")
    assert acc.brain(DEFAULT) == {"model": "opus", "effort": "max"}
    assert next(a for a in acc.public()["accounts"] if a["name"] == DEFAULT)["effort"] == "max"
    with pytest.raises(ValueError):
        acc.set_brain(DEFAULT, "opus; rm -rf /", "")
    with pytest.raises(ValueError):
        acc.set_brain(DEFAULT, "opus", "warp-speed")
    with pytest.raises(ValueError):
        acc.set_brain(FREE, "gpt-5", "")
    acc.set_brain(DEFAULT, "", "")
    assert "brains" in json.loads((tmp_path / "accounts.json").read_text())
    assert acc.brain(DEFAULT) == {"model": "", "effort": ""}
    acc.add_key("ds", "deepseek", "sk-" + "x" * 30, "deepseek-chat")
    acc.set_brain("ds", "deepseek-reasoner", "high")
    assert acc.get("ds")["model"] == "deepseek-reasoner" and acc.brain("ds") == {"model": "deepseek-reasoner", "effort": "high"}
    assert acc.api_conf("ds")["effort"] == "high"
    with pytest.raises(ValueError):
        acc.set_brain("ds", "", "low")
    acc.remove("ds")
    assert "ds" not in json.loads((tmp_path / "accounts.json").read_text())["brains"]


def test_claude_gets_model_and_effort(tmp_path):
    home = tmp_path / "h"
    home.mkdir()

    async def bc(ev):
        pass
    b = Butler(home, tmp_path, "tester", bc, Records(home))
    assert b._options(None).model is None and b._options(None).effort is None
    b.accounts.set_brain(DEFAULT, "sonnet", "low")
    o = b._options(None)
    assert o.model == "sonnet" and o.effort == "low"
