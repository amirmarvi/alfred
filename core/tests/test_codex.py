"""Alfred on Codex: accounts, a whole turn through the app-server protocol, the gate, switching, sign-in."""
import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from alfredo import codex  # noqa: E402
from alfredo.accounts import CODEX_DEFAULT, DEFAULT, FREE, Accounts  # noqa: E402
from alfredo.brain import Butler  # noqa: E402
from alfredo.records import Records  # noqa: E402

FAKE = str(Path(__file__).with_name("fake_codex.py"))


@pytest.fixture
def fake(tmp_path, monkeypatch):
    log = tmp_path / "fake.log"
    monkeypatch.setenv("ALFREDO_CODEX", FAKE)
    monkeypatch.setenv("FAKE_LOG", str(log))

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
    b.accounts.add_codex("cx", b.accounts.new_codex_dir("cx"), "me@example.com", "plus")
    return b


async def one_turn(b, text):
    n = len([e for e in b.sent if e["type"] == "turn_end"])
    await b.say(text, "c1")
    for _ in range(400):
        if len([e for e in b.sent if e["type"] == "turn_end"]) > n:
            return [e for e in b.sent if e["type"] == "turn_end"][-1]
        await asyncio.sleep(0.02)
    raise AssertionError("the turn never ended")


def test_accounts_know_codex(tmp_path, monkeypatch):
    acc = Accounts(tmp_path)
    assert acc.names() == [FREE, DEFAULT]  # no Codex here (conftest gives an empty CODEX_HOME)
    own = tmp_path / "own-codex"
    own.mkdir()
    (own / "auth.json").write_text("{}")
    monkeypatch.setenv("CODEX_HOME", str(own))
    monkeypatch.setenv("ALFREDO_CODEX", FAKE)
    assert acc.names() == [FREE, DEFAULT, CODEX_DEFAULT]
    folder = acc.new_codex_dir("Work")
    acc.add_codex("work", folder, "w@example.com", "pro")
    acc.set_active("work")
    assert acc.engine() == "codex" and acc.env() == {"CODEX_HOME": str(folder)}
    pub = acc.public()
    assert pub["engine"] == "codex"
    assert {a["name"]: a["engine"] for a in pub["accounts"]} == {FREE: "api", DEFAULT: "claude", CODEX_DEFAULT: "codex", "work": "codex"}
    acc.set_active(CODEX_DEFAULT)
    assert acc.env() == {} and acc.engine() == "codex"
    with pytest.raises(ValueError):
        acc.check_name("codex")
    acc.set_active(DEFAULT)
    acc.remove("work")
    assert not folder.exists()


def test_unwrap_and_meters():
    assert codex.unwrap("/bin/bash -lc 'kubectl get pods -A'") == "kubectl get pods -A"
    assert codex.unwrap("ls -la") == "ls -la"
    snap = {"primary": {"usedPercent": 95, "windowDurationMins": 300, "resetsAt": 1900000000},
            "secondary": {"usedPercent": 10, "windowDurationMins": 10080, "resetsAt": None}}
    ms = codex.meters(snap)
    assert [(m["key"], m["label"], m["pct"]) for m in ms] == [("five_hour", "5-hour", 95.0), ("seven_day", "Weekly", 10.0)]
    assert ms[0]["resets_at"].startswith("2030-")
    info = codex.limit_info(snap)
    assert (info.status, info.rate_limit_type, info.utilization, info.resets_at) == ("allowed_warning", "five_hour", 0.95, 1900000000)
    assert codex.limit_info({**snap, "rateLimitReachedType": "primary"}).status == "rejected"


def test_a_turn_on_codex(butler, fake, tmp_path):
    report = tmp_path / "work" / "report.txt"
    report.write_text("numbers")

    async def go():
        butler.accounts.set_active("cx")
        await butler.start()
        end = await one_turn(butler, f"tool {report} ls")
        await butler.stop()
        return end
    end = asyncio.run(go())
    assert end["text"] == "Hello"
    kinds = [e["type"] for e in butler.sent]
    assert "delta" in kinds and {"type": "text", "text": "Hello"} in butler.sent
    files = [e for e in butler.sent if e["type"] == "file"]
    assert files and files[0]["name"] == "report.txt"  # Alfred's own tool ran for Codex
    tools = [e for e in butler.sent if e["type"] == "tool"]
    assert [t["verb"] for t in tools] == ["Sent to your phone", "Ran"] and tools[1]["summary"] == "ls -la"
    assert [p for p in butler.sent if p["type"] == "progress"][0]["text"] == "Sending to Codex"
    log = fake()
    assert any(x.get("approval") == "ls -la" and x["reply"]["result"]["decision"] == "accept" for x in log)  # read-only: no asking
    assert not [e for e in butler.sent if e["type"] == "approval"]
    start = next(x for x in log if x.get("got") == "thread/start")["params"]
    assert start["approvalPolicy"] == "untrusted" and "Alfred" in start["developerInstructions"]
    assert "send_to_phone" in [t["name"] for t in start["dynamicTools"]]
    assert butler.codex_threads == {"cx": "t1"}
    assert json.loads(butler.state_file.read_text())["codex_threads"] == {"cx": "t1"}
    assert butler.records.today()["turns"] == 1


def test_risky_steps_wait_for_the_person(butler, fake):
    async def go(yes):
        butler.say_yes = yes
        await one_turn(butler, "rm")

    async def both():
        butler.accounts.set_active("cx")
        await butler.start()
        await go(False)
        await go(True)
        await butler.stop()
    asyncio.run(both())
    asked = [e for e in butler.sent if e["type"] == "approval"]
    assert len(asked) == 2 and asked[0]["risk"] == "high" and "rm -rf /tmp/x" in asked[0]["detail"]
    decisions = [x["reply"]["result"]["decision"] for x in fake() if x.get("approval") == "rm -rf /tmp/x"]
    assert decisions == ["decline", "accept"]


def test_file_changes_go_through_the_gate(butler, fake):
    async def go():
        butler.accounts.set_active("cx")
        await butler.start()
        butler.records.set_access("ask")  # every change asks (the default lets ordinary edits go)
        await one_turn(butler, f"edit {butler.records.memory_file}")  # Alfred's own notes: never asks
        butler.say_yes = False
        await one_turn(butler, f"edit {butler.workdir / 'app.py'}")
        await butler.stop()
    asyncio.run(go())
    decisions = [x["reply"]["result"]["decision"] for x in fake() if x.get("approval") == "edit"]
    assert decisions == ["accept", "decline"]
    asked = [e for e in butler.sent if e["type"] == "approval"]
    assert len(asked) == 1 and asked[0]["title"] == "Change app.py"


def test_switching_to_codex_carries_the_conversation(butler, fake):
    butler.history = [{"type": "user", "text": "How are the pods?"}, {"type": "text", "text": "All 12 pods are running."}]

    async def go():
        await butler.switch_account("cx")  # from this computer's Claude login
        assert butler.handoff and "All 12 pods are running." in butler.handoff
        await one_turn(butler, "and now?")
        await butler.stop()
    asyncio.run(go())
    prompt = next(x for x in fake() if x.get("got") == "turn/start")["params"]["input"][0]["text"]
    assert "taken over this conversation on Codex" in prompt and "Tester: How are the pods?" in prompt
    assert prompt.endswith("and now?")
    assert butler.handoff is None
    alerts = [e["text"] for e in butler.sent if e["type"] == "alert"]
    assert any("cx account (Codex)" in t for t in alerts)


def test_the_thread_resumes_after_a_restart(butler, fake, tmp_path):
    async def go():
        butler.accounts.set_active("cx")
        await butler.start()
        await one_turn(butler, "hi")
        await butler.stop()
        again = Butler(butler.home, butler.workdir, "tester", butler.broadcast, butler.records)
        await again.start()
        await again.stop()
    asyncio.run(go())
    assert [x["params"]["threadId"] for x in fake() if x.get("got") == "thread/resume"] == ["t1"]


def test_codex_errors_and_limits_reach_the_screens(butler, fake):
    async def go():
        butler.accounts.set_active("cx")
        await butler.start()
        await one_turn(butler, "limit")
        await one_turn(butler, "fail")
        await butler.stop()
    asyncio.run(go())
    assert {"type": "error", "message": "Quota exceeded"} in butler.sent
    alerts = [e for e in butler.sent if e["type"] == "alert"]
    assert any("95% of its 5-hour limit" in a["text"] for a in alerts)


def test_adding_a_codex_account(tmp_path, fake):
    acc = Accounts(tmp_path)

    async def go():
        login = codex.CodexLogin(acc)
        st = await login.start("personal")
        assert st["state"] == "waiting" and st["code"] == "ABCD-1234" and st["url"].startswith("https://")
        for _ in range(200):
            if login.status()["state"] != "waiting":
                break
            await asyncio.sleep(0.02)
        return login.status()
    st = asyncio.run(go())
    assert st["state"] == "done", st
    entry = acc.get("personal")
    assert entry["kind"] == "codex" and entry["email"] == "someone@example.com" and Path(entry["dir"]).is_dir()


def test_codex_usage_report(tmp_path, fake):
    from alfredo.usage import Usage
    acc = Accounts(tmp_path)
    acc.add_codex("cx", acc.new_codex_dir("cx"))
    r = asyncio.run(Usage(acc).report("cx"))
    assert r["ok"] and r["email"] == "someone@example.com"
    assert [(m["key"], m["pct"]) for m in r["meters"]] == [("five_hour", 12.0), ("seven_day", 40.0)]


def test_model_and_effort_reach_codex(butler, fake):
    butler.accounts.set_brain("cx", "gpt-6.2-sol", "high")
    butler.accounts.set_active("cx")

    async def go():
        await butler.start()
        try:
            await one_turn(butler, "hi")
        finally:
            await butler.stop()
    asyncio.run(go())
    start = next(m for m in fake() if m.get("got") == "thread/start")["params"]
    turn = next(m for m in fake() if m.get("got") == "turn/start")["params"]
    assert start["model"] == "gpt-6.2-sol"
    assert turn["model"] == "gpt-6.2-sol" and turn["effort"] == "high"


def test_finding_codex_asks_a_program_only_when_it_must(tmp_path, monkeypatch):
    from alfredo import codex as C
    monkeypatch.delenv("ALFREDO_CODEX", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setattr(C.glob, "glob", lambda *_: [])
    asked, real = [], C.os.path.isfile
    monkeypatch.setattr(C.os.path, "isfile", lambda p: str(p).startswith(str(tmp_path)) and real(p))
    monkeypatch.setattr(C, "_version", lambda p: asked.append(p) or ((2, 0, 0) if "/b/" in p else (1, 0, 0)))
    monkeypatch.setattr(C, "_found", {})
    for d in "ab":
        (tmp_path / d).mkdir()
        (tmp_path / d / "codex").write_text("x")
        (tmp_path / d / "codex").chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path / "a"))
    assert C.find_codex() == str(tmp_path / "a" / "codex") and not asked   # only one: nothing to compare
    monkeypatch.setenv("PATH", f"{tmp_path / 'a'}:{tmp_path / 'b'}")
    assert C.find_codex(fresh=True) == str(tmp_path / "b" / "codex") and len(asked) == 2
    assert C.find_codex(fresh=True) == str(tmp_path / "b" / "codex") and len(asked) == 2   # remembered
    (tmp_path / "a" / "codex").write_text("changed")
    C.find_codex(fresh=True)
    assert len(asked) == 3


def test_starting_a_program_keeps_its_words_and_process():
    """codex.launch: the shell in between becomes the program, so stopping it stops the program, and nothing in the words is read as shell."""
    async def go():
        words = ["a b", "$HOME; echo no", "*", "", "'q\""]
        p = await asyncio.create_subprocess_exec(*codex.launch(sys.executable, "-c", "import os,sys,json; print(json.dumps([os.getpid(), sys.argv[1:]]))", *words), stdout=asyncio.subprocess.PIPE)
        pid, got = json.loads((await p.communicate())[0])
        assert got == words and pid == p.pid and p.returncode == 0
        p = await asyncio.create_subprocess_exec(*codex.launch("/no/such/program"), stderr=asyncio.subprocess.DEVNULL)
        assert await p.wait() != 0
    asyncio.run(go())
