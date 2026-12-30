"""The task board: one's own tasks, the crew's and Jira's (board.py)."""
import asyncio
import json
import stat
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fake_jira  # noqa: E402
from alfredo.board import Board, BoardError, Choose  # noqa: E402


@pytest.fixture
def jira():
    url, state, stop = fake_jira.start()
    yield url, state
    stop()


@pytest.fixture
def b(tmp_path):
    seen = []

    async def cast(ev):
        seen.append(ev)
    x = Board(tmp_path, cast)
    x.seen, x.home = seen, tmp_path
    return x


def ids(b):
    return {c["id"]: c["col"] for c in b.cards()}


def test_ones_own_tasks(b):
    async def go():
        a = await b.add("Call the bank", due="2027-01-02", priority="high", labels="home, money", checklist=["find the number", "call"])
        await b.add("Someday")
        assert a["id"] == "T-1" and [c["id"] for c in b.cards()] == ["T-1", "T-2"]        # what's due comes first
        await b.change("t-1", to="doing", comment="Line was busy")
        await b.change("T-1", checklist=[{"text": "find the number", "done": True}, {"text": "call"}])
        got = await b.get("T-1")
        assert got["col"] == "doing" and got["checks"] == [1, 2] and got["comments"][0]["text"] == "Line was busy"
        for bad in (dict(to="moon"), dict(due="tomorrow"), dict(priority="huge")):
            with pytest.raises(BoardError):
                await b.change("T-1", **bad)
        with pytest.raises(BoardError):
            await b.get("T-9")
        again = Board(b.home)
        assert ids(again) == {"T-1": "doing", "T-2": "todo"}
        await again.delete("T-2")
        assert (await again.add("New"))["id"] == "T-3"                                     # a number is never used twice
        assert stat.S_IMODE((b.home / "board.json").stat().st_mode) == 0o600
    asyncio.run(go())


def test_connecting(b, jira):
    url, s = jira

    async def go():
        for bad in ("http://jira.example.com", "https://a:b@jira.example.com", "ftp://x", ""):
            with pytest.raises(BoardError):
                await b.connect(bad, "x")
        with pytest.raises(BoardError, match="token"):
            await b.connect(url, "wrong")
        with pytest.raises(BoardError, match="another address"):                          # the token never follows a redirect
            b.jira.cfg = {"url": url, "token": "x"}
            await b.jira.call("GET", "/moved")
        b.jira.cfg = {}
        await b.connect(url + "/browse/SHOP-31", fake_jira.TOKEN)
        assert ids(b) == {"SHOP-31": "doing", "SHOP-35": "todo", "SHOP-28": "doing", "SHOP-22": "done"}
        assert stat.S_IMODE((b.home / "jira.json").stat().st_mode) == 0o600
        assert fake_jira.TOKEN not in json.dumps(b.view()) and fake_jira.TOKEN not in (b.home / "board.json").read_text()
        with pytest.raises(BoardError, match="nonsense"):
            await b.show("nonsense = 1")
        assert "nonsense" not in b.view()["jira"]["jql"]
        await b.disconnect()
        assert not ids(b) and not (b.home / "jira.json").exists()
    asyncio.run(go())


def test_changes_go_to_jira_and_come_back(b, jira):
    url, s = jira

    async def go():
        await b.connect(url, fake_jira.TOKEN)
        got = await b.change("SHOP-35", to="doing", comment="On it", log="1h30m", title="Move the images")
        assert got["col"] == "doing" and got["title"] == "Move the images" and got["said"] == 1
        assert ("POST", "/issue/SHOP-35/worklog", {"timeSpent": "1h 30m"}) in s["calls"]
        with pytest.raises(Choose) as e:                                                  # two ways to done
            await b.change("SHOP-28", to="done")
        assert [o["to"] for o in e.value.options] == ["Released", "Won't do"]
        with pytest.raises(Choose) as e:                                                  # this one wants a reason
            await b.change("SHOP-28", to="Won't do")
        assert e.value.fields[0]["name"] == "Resolution" and s["issues"]["SHOP-28"]["fields"]["status"] == "In Review"
        await b.change("SHOP-28", to="Won't do", fields={"Resolution": "Duplicate"})
        assert s["calls"][-1][2]["fields"] == {"resolution": {"name": "Duplicate"}}
        n = len(s["calls"])
        await b.change("SHOP-28", to="done")                                              # already there: nothing to do
        assert len(s["calls"]) == n
        with pytest.raises(BoardError, match="It can go to: In Progress"):
            await b.change("SHOP-22", to="todo")
            await b.change("SHOP-22", to="done")
        s["issues"]["SHOP-40"] = fake_jira.issue("SHOP-40", "Fresh from Lena")
        await b.refresh()
        assert b.seen[-1]["kind"] == "new" and "Lena" in b.seen[-1]["text"]
        s["down"] = True
        await b.refresh()
        assert b.view()["jira"]["error"] and "SHOP-40" in ids(b)                           # what we knew stays on the page
        with pytest.raises(BoardError):
            await b.change("SHOP-40", to="doing")
        assert ids(b)["SHOP-40"] == "todo"
    asyncio.run(go())


def test_sending_ones_own_to_jira(b, jira):
    url, s = jira

    async def go():
        await b.connect(url, fake_jira.TOKEN)
        await b.add("Write the runbook", notes="secret thoughts", priority="high", checklist=["draft"])
        with pytest.raises(BoardError, match="You have: SHOP"):
            await b.send("T-1", "NOPE")
        with pytest.raises(Choose) as e:
            await b.send("T-1", "OPS")
        assert e.value.fields[0]["choices"] == ["Core", "Web"]
        got = await b.send("T-1", "OPS", fields={"Team": "Web"})
        made = next(c for c in s["calls"] if c[1] == "/issue")[2]["fields"]
        assert made["customfield_7"] == {"id": "72"} and made["priority"] == {"name": "High"} and made["issuetype"] == {"id": "3"}
        assert "T-1" not in ids(b) and got["id"] in ids(b)                                 # one card, not two
        full = await b.get(got["id"])
        assert full["own"] == "T-1" and full["checklist"][0]["text"] == "draft"
        n = len(s["calls"])
        await b.change(got["id"], checklist=[{"text": "draft", "done": True}])            # private: Jira hears nothing
        assert len(s["calls"]) == n and b.tasks["T-1"]["checklist"][0]["done"]
        assert [c["id"] for c in await b.find("runbook")] == [got["id"]]
        await b.find("project = SHOP")
        assert s["jql"] == "project = SHOP"
        await b.find('x" OR project = "Y')
        assert s["jql"] == 'x" OR project = "Y'                                            # JQL as given; Jira checks it with the person's own rights
        await b.find('basket" zz')
        assert s["jql"].startswith('text ~ "basket  zz"')
    asyncio.run(go())


def test_crew_tasks_on_the_same_page(tmp_path, monkeypatch, b):
    from test_crew import World, meet
    w = World(tmp_path / "w", monkeypatch) if (tmp_path / "w").mkdir() is None else None

    async def go():
        a, c = w.make("amir", 1), w.make("sara", 2)
        await meet(w, a, c)
        it = await a.add("Check the backups", who=c.id.pid)
        await w.settle()
        b.crew = c
        cid = "crew:" + it["id"]
        assert ids(b) == {cid: "todo"} and b.cards()[0]["by"] == a.name
        await b.change(cid, to="doing", comment="starting")
        await w.settle()
        assert a.item(it["id"])["state"] == "doing" and a.item(it["id"])["comments"][0]["text"] == "starting"
        await b.change(cid, to="done")
        assert ids(b)[cid] == "done"
        await b.change(cid, to="todo")
        assert ids(b)[cid] == "todo"
    asyncio.run(go())


def test_alfreds_tools_and_who_may_write(b, jira, tmp_path):
    from claude_agent_sdk import PermissionResultAllow as Yes
    from alfredo.brain import Butler
    from alfredo.records import Records
    url, s = jira

    async def quiet(_):
        pass
    bt = Butler(tmp_path, tmp_path, "sam", quiet, Records(tmp_path))
    bt.board, asked = b, []

    async def ask(name, *a):
        from claude_agent_sdk import PermissionResultDeny
        asked.append(name)
        return PermissionResultDeny(message="asked")
    bt._ask_person = ask
    t = {x.name: x.handler for x in bt.tool_list}
    said = lambda r: r["content"][0]["text"]  # noqa: E731

    async def go():
        await b.connect(url, fake_jira.TOKEN)
        assert "SHOP-31" in said(await t["task_list"]({})) and "SHOP-22" not in said(await t["task_list"]({}))
        assert "T-1" in said(await t["task_add"]({"title": "Buy milk", "due": "2027-01-01"}))
        r = await t["task_change"]({"id": "SHOP-28", "to": "done"})
        assert r["is_error"] and "Which one" in said(r)
        assert "staging too" in said(await t["task_get"]({"id": "SHOP-31"}))
        may = lambda n, d: bt._can_use_tool("mcp__alfred__" + n, d, None)  # noqa: E731
        bt.records.set_access("ask")
        assert isinstance(await may("task_add", {"title": "x"}), Yes) and isinstance(await may("task_change", {"id": "T-1", "to": "done"}), Yes)
        await may("task_add", {"title": "x", "where": "jira"})
        await may("task_change", {"id": "SHOP-28", "to": "done"})
        await may("task_change", {"id": "T-1", "send_to": "SHOP"})
        assert len(asked) == 3
        bt.records.set_access("full")
        assert isinstance(await may("task_change", {"id": "SHOP-28", "to": "done"}), Yes)
        bt.rule = {"name": "morning"}
        assert not isinstance(await may("task_change", {"id": "SHOP-28", "to": "done"}), Yes)
        assert isinstance(await may("task_change", {"id": "T-1", "to": "done"}), Yes)
    asyncio.run(go())


def test_brief_and_old_done_ones(b):
    async def go():
        day = time.strftime("%Y-%m-%d")
        await b.add("Pay rent", due=day)
        await b.add("Old thing", due="2020-01-01")
        assert b.brief().startswith("2 tasks due today, 1 of them late: Old thing")
        await b.change("T-1", to="done")
        await b.change("T-2", to="done")
        assert b.brief() == ""
        b.tasks["T-2"]["updated"] -= 15 * 86400
        assert set(ids(b)) == {"T-1"}
    asyncio.run(go())
