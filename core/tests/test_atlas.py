"""Project maps (atlas.py) and the coach (coach.py), with a pretend brain."""
import asyncio
import datetime
import json
import subprocess
import time
from pathlib import Path

import pytest

from alfredo import atlas as A
from alfredo.atlas import Atlas, AtlasError
from alfredo.board import Board
from alfredo.coach import Coach, CoachError

MAP = {"kind": "web shop", "goal": "Sell tea", "summary": "A shop.", "plain": "A small online shop",
       "parts": [{"id": "p1", "title": "Pages", "what": "What people see", "status": "done", "sources": ["src/page.js", "nowhere.js"], "sure": True},
                 {"id": "p2", "title": "Payment", "what": "Takes money", "status": "stuck", "sources": ["src"], "why": "fails"},
                 {"id": "p3", "title": "Fame", "status": "wonderful", "sources": ["made/up.md"], "sure": True}],
       "links": [{"from": "p1", "to": "p2", "why": "buys"}, {"from": "p1", "to": "p9"}, {"from": "p2", "to": "p2"}],
       "path": [{"title": "Open", "state": "doing", "steps": [{"title": "Fix payment", "done": False}]}],
       "risks": [{"text": "No backup", "sources": ["README.md"]}], "next": {"text": "Fix payment", "why": "Nobody can buy"},
       "ideas": [{"title": "Gift boxes", "why": "Winter"}], "topics": ["tea shop marketing", "teahouse-secret launch", "shop.example/admin", "a@b.example"]}


class World:
    def __init__(self, tmp: Path):
        self.home, self.work, self.events, self.alerts, self.focused, self.calls = tmp / "home", tmp / "work", [], [], [], []
        self.home.mkdir()
        self.shop = self.work / "teahouse-secret"
        (self.shop / "src").mkdir(parents=True)
        (self.shop / "README.md").write_text("# Tea\npassword = hunter2hunter2\nSells tea")
        (self.shop / "src/page.js").write_text("x")
        (self.shop / ".env").write_text("KEY=1")
        (self.shop / "node_modules").mkdir()
        (self.shop / "node_modules/a.js").write_text("x")
        self.say, self.off = json.dumps(MAP), ""
        self.board = Board(self.home, self.cast)
        self.new()

    def new(self):
        self.a = Atlas(self.home, self.work, "Amir", self.cast, None, self.turn, self.board, why_off=lambda: self.off)
        self.a.alert = self.alert
        self.c = Coach(self.home, self.board, self.a, self.focus, self.alert, self.cast)

    async def cast(self, ev): self.events.append(ev)
    async def alert(self, level, text, kind="watch"): self.alerts.append(text)
    async def focus(self, minutes, reason, clear): self.focused.append((minutes, reason, clear))

    async def turn(self, persona, prompt, folder, gate, label):
        self.calls.append((persona, prompt, folder, gate))
        r = self.say(gate) if callable(self.say) else self.say
        if isinstance(r, Exception):
            raise r
        return r

    async def run(self, pid, what, **more):
        self.a.start(pid, what, **more)
        await self.a.jobs[pid]["task"]
        return self.a.one(pid)


@pytest.fixture
def w(tmp_path):
    return World(tmp_path)


def go(coro):
    return asyncio.run(coro)


def test_reading_checks_everything_the_brain_says(w):
    async def t():
        p = await w.a.add("teahouse-secret")
        assert (await w.a.add("teahouse-secret"))["id"] == p["id"] and w.a.unmapped() == []
        p = await w.run(p["id"], "read", tell=True)
        pages, pay, fame = p["nodes"]
        assert pages["src"] == ["src/page.js"] and pages["sure"] and pay["src"] == ["src"] and pay["status"] == "stuck"
        assert not fame["sure"] and fame["src"] == [] and fame["status"] == "unknown"     # its file doesn't exist: a guess
        assert [(k["a"], k["b"]) for k in p["links"]] == [(pages["id"], pay["id"])]
        assert p["topics"] == ["tea shop marketing"]                                      # the rest names the project, a site, a person
        assert [i["by"] for i in p["ideas"]] == ["alfred"] and "ready" in w.alerts[0]
        persona, prompt, folder, gate = w.calls[0]
        assert folder == w.shop and "hunter2" not in prompt and ".env" not in prompt and "node_modules" not in prompt and "Sells tea" in prompt
        assert gate("Read", {"file_path": str(w.shop / "README.md")}) == ""
        for name, data in (("Read", {"file_path": str(w.shop / ".env")}), ("Read", {"file_path": "/etc/passwd"}), ("Read", {"file_path": "../../home/x"}), ("Bash", {"command": "ls"}),
                           ("Write", {"file_path": str(w.shop / "a")}), ("WebSearch", {"query": "tea"}), ("WebFetch", {"url": "https://x.example"})):
            assert gate(name, data) == "no", name
        assert (w.a.dir / f"{p['id']}.json").stat().st_mode & 0o777 == 0o600
    go(t())


def test_what_the_person_wrote_survives_a_new_reading(w):
    async def t():
        p = await w.a.add("teahouse-secret")
        pid = p["id"]
        await w.run(pid, "read")
        pages, pay = p["nodes"][:2]
        await w.a.part(pid, pay["id"], status="doing")
        await w.a.part(pid, title="Tea blog", link=pages["id"])
        await w.a.change(pid, goal="Make people happy", pos={pages["id"]: [10, 20.4], "nobody": [1, 1]})
        mine = await w.a.idea(pid, title="A tea club")
        kid = await w.a.idea(pid, title="With a card", parent=mine["id"])
        with pytest.raises(AtlasError):
            await w.a.idea(pid, mine["id"], parent=kid["id"])
        await w.a.idea(pid, p["ideas"][0]["id"], delete=True)
        w.new()                                                                            # a restart
        w.say = json.dumps(MAP | {"parts": [{"id": "x", "title": "Pages", "status": "done", "sources": ["src"]}, {"id": pay["id"], "title": "Paying", "status": "stuck", "sources": ["src"]}]})
        p = await w.run(pid, "read")
        assert [n["title"] for n in p["nodes"]] == ["Pages", "Paying", "Tea blog"] and p["nodes"][0]["id"] == pages["id"]
        assert p["nodes"][1]["status"] == "doing" and p["goal"] == "Make people happy" and p["pos"] == {pages["id"]: [10, 20]}
        assert any(k.get("by") == "you" for k in p["links"]) and [i["title"] for i in p["ideas"]] == ["A tea club", "With a card"]   # the dropped one isn't offered again
        await w.a.idea(pid, mine["id"], delete=True)
        assert p["ideas"] == []
        task = await w.a.to_task(pid, what="Fix payment")
        assert w.board.tasks[task["id"]]["labels"] == ["teahouse-secret"]
    go(t())


def test_a_failed_reading_keeps_the_old_map_and_counts(w):
    async def t():
        p = await w.a.add("teahouse-secret")
        await w.run(p["id"], "read")
        for bad in ("Sorry, I can't.", "{not json}", json.dumps({"parts": []}), RuntimeError("out of quota")):
            w.say = bad
            await w.run(p["id"], "read")
            assert p["error"] and len(p["nodes"]) == 3
        assert "quota" in p["error"] and w.a.used(p) == 5
        await w.a.change(p["id"], limit=5)
        with pytest.raises(AtlasError, match="for today"):
            w.a.start(p["id"], "read")
        for bad in ("/", "~", "nope", str(w.home), str(w.home.parent)):
            with pytest.raises(AtlasError):
                await w.a.add(bad)
        with pytest.raises(AtlasError):
            await w.a.add(name="An idea")
        i = await w.a.add(name="An idea", about="A cafe for cats")
        w.say = json.dumps(MAP)
        await w.run(i["id"], "read")
        assert w.calls[-1][2] is None and w.calls[-1][3]("Read", {"file_path": str(w.home)}) == "no" and not any(n["sure"] for n in i["nodes"])
        await w.a.remove(p["id"])
        assert w.shop.exists() and not (w.a.dir / f"{p['id']}.json").exists()
    go(t())


IDEA = {"title": "Tea samples", "what": "Small bags", "why": "Fits", "effort": "tiny", "against": "Postage", "url": "https://www.good.example/samples/"}


def test_scout_never_carries_the_project_out(w):
    async def t():
        p = await w.a.add("teahouse-secret")
        with pytest.raises(AtlasError, match="topics"):
            w.a.start(p["id"], "scout")
        with pytest.raises(AtlasError, match="left out"):
            await w.a.change(p["id"], topics=["tea shops", "Teahouse Secret prices", "Amir's plans"])
        assert p["topics"] == ["tea shops"]

        def brain(gate):
            assert gate("WebSearch", {"query": "best tea shops 2026"}) == ""
            for q in ("teahouse-secret reviews", "TeahouseSecret", "teahouse secret shop", "amir tea"):
                assert gate("WebSearch", {"query": q}) == "no", q
            for u in ("http://192.168.1.4/", "http://localhost:3000", "http://127.0.0.1", "file:///etc/passwd", "https://nas.local/x", "https://u:p@good.example", "https://x.example/?q=teahouse-secret", "http://2130706433/", "http://[::1]/"):
                assert gate("WebFetch", {"url": u, "prompt": "read"}) == "no", u
            assert gate("Read", {"file_path": str(w.shop / "README.md")}) == "no" and gate("Bash", {"command": "id"}) == "no"
            assert gate("WebFetch", {"url": "https://good.example/samples", "prompt": "read"}) == ""
            return json.dumps({"ideas": [IDEA, IDEA | {"title": "Made up", "url": "https://never.example/opened"}]})
        w.say = brain
        await w.run(p["id"], "scout")
        assert not p["error"], p["error"]
        persona, prompt, folder, _ = w.calls[-1]
        assert folder is None and "teahouse" not in (persona + prompt).lower() and "Sells tea" not in prompt and "amir" not in (persona + prompt).lower()
        assert [i["title"] for i in p["scouted"]] == ["Tea samples"] and p["scouted"][0]["effort"] == "medium"
        assert "1 idea" in w.a._found(p) and "1 new idea" in w.a.brief() and w.a.brief() == ""
        await w.a.judge(p["id"], p["scouted"][0]["id"], "keep")
        assert p["ideas"][0]["by"] == "scout" and p["ideas"][0]["url"].startswith("https://")
        p["scouted"] += [p["scouted"][0] | {"id": f"s{i}", "state": "new"} for i in range(2)]
        await w.a.judge(p["id"], "s1", "never", "too dear")
        assert p["never"] == ["Tea samples (too dear)"]
        with pytest.raises(AtlasError, match="this week"):
            w.a.start(p["id"], "scout")
        w.off, p["scouted"] = "Turned off by Acme.", []
        with pytest.raises(AtlasError, match="Acme"):
            w.a.start(p["id"], "scout")
        assert w.a.scout_gate(p, set())("WebSearch", {"query": "tea"}) == "no"
        w.off, w.a.web = "", lambda: False
        with pytest.raises(AtlasError, match="Claude"):
            w.a.start(p["id"], "scout")
    go(t())


def test_public_pages():
    for u in ("https://cafe.de/x", "https://abc.dev", "http://8.8.8.8/"):
        assert A.public_page(u), u
    for u in ("https://10.0.0.1", "http://169.254.169.254/latest", "https://intranet/x", "http://0x7f.1/", "javascript:alert(1)", "https://[bad", ""):
        assert not A.public_page(u), u


def test_nights(w):
    async def t():
        p = await w.a.add("teahouse-secret")
        pid = p["id"]
        await w.run(pid, "read")
        noon, night = (datetime.datetime.now().replace(hour=h, minute=0) + datetime.timedelta(days=2) for h in (12, 2))
        assert w.a.due(night) is None                                                       # nothing was turned on
        w.say = "# Plan\n1. Do it"
        await w.a.prepare(pid, "Plan the payment", tonight=True)
        now = datetime.datetime.now().replace(hour=12)
        p["drafts"][0]["at"] = now.timestamp() - 60
        assert w.a.due(now) is None and w.a.due(now.replace(hour=2))[1] == "prepare" and w.a.due(noon)[1] == "prepare"   # asleep all night: later, then
        d = w.a.due(night)
        await w.run(d[0], d[1], **d[2])
        assert [x["state"] for x in p["drafts"]] == ["ready"] and p["drafts"][0]["text"].startswith("# Plan") and (w.shop / "src/page.js").read_text() == "x"
        await w.a.change(pid, night=True)
        assert w.a.due(night) is None                                                       # nothing changed in the project
        (w.shop / "src/new.js").write_text("y")
        assert w.a.due(night)[1] == "read" and w.a.due(noon) is None
        await w.a.change(pid, night=False, scout=True)
        assert w.a.due(night)[1] == "scout"
        await w.a.change(pid, state="paused")
        assert w.a.due(night) is None
    go(t())


def test_facts(w):
    f = A.facts(w.shop)
    assert f["files"] == 2 and dict(f["kinds"])["code"] == 1 and sum(f["weeks"]) == 2 and not f["git"]
    git = lambda *a: subprocess.run(["git", "-C", str(w.shop), "-c", "user.name=a", "-c", "user.email=a@b.example", *a], check=True, capture_output=True)  # noqa: E731
    git("init", "-b", "main"), git("add", "src"), git("commit", "-m", "First")
    f = A.facts(w.shop)
    assert f["git"] and f["subject"] == "First" and f["weeks"][-1] == 1 and f["unsaved"] >= 1 and f["branch"] == "main"


def test_the_day(w):
    async def t():
        c, day = w.c, lambda n: (datetime.date.today() + datetime.timedelta(days=n)).isoformat()
        assert c.brief() == "" and c.suggest() == []
        late = await w.board.add("Pay the tax", due=day(-2))
        far = await w.board.add("Tidy up")
        begun = await w.board.add("Write the page", col="doing")
        p = await w.a.add("teahouse-secret")
        await w.run(p["id"], "read")
        got = c.suggest()
        assert [x["title"] for x in got] == ["Pay the tax", "Fix payment", "Write the page", "Tidy up"] and "2 days ago" in got[0]["why"] and "next step of teahouse-secret" in got[1]["why"]
        assert "start with \"Pay the tax\"" in c.brief()
        v = await c.plan([{"id": late["id"]}, {"id": f"next:{p['id']}"}, "Call mother", "too many"])
        items = v["day"]["items"]
        assert [i["title"] for i in items] == ["Pay the tax", "Fix payment", "Call mother"] and [i["big"] for i in items] == [True, False, False] and c.brief() == ""
        assert all(x["title"] != "Fix payment" for x in c.view()["suggest"])                # it's a task now, not a suggestion
        await c.done(late["id"])
        assert w.board.tasks[late["id"]]["col"] == "done"
        await w.board.change(items[1]["id"], to="done")                                     # done on the board: the list knows
        assert [i["state"] for i in c.view()["day"]["items"]] == ["done", "done", "open"]
        await c.start(items[2]["id"], 25)
        assert w.focused[-1][0] == 25 and w.board.tasks[items[2]["id"]]["col"] == "doing"
        c.held = 3
        await c.tick(datetime.datetime.now() + datetime.timedelta(minutes=26))
        assert "Call mother" in w.alerts[-1 if "Time's up" in w.alerts[-1] else -2] and any("3 notifications" in x for x in w.alerts) and w.focused[-1][2] and not c.d["session"]
        c.d["told"] = ""
        await c.tick(datetime.datetime.now().replace(hour=18, minute=5))
        assert "2 of 3 done today" in w.alerts[-1]
        n = len(w.alerts)
        await c.tick(datetime.datetime.now().replace(hour=19))
        assert len(w.alerts) == n                                                           # once a day
        c.d["slips"][items[2]["id"]] = 2
        v = await c.review({items[2]["id"]: "tomorrow"})
        assert v["day"]["reviewed"] and v["put_off"][0]["times"] == 3 and v["week"]["done"] == 2 and v["week"]["planned"] == 3
        v = await c.settle(items[2]["id"], "drop")
        assert not v["put_off"] and w.board.tasks[items[2]["id"]]["priority"] == "low" and items[2]["id"] in w.board.tasks
        with pytest.raises(CoachError):
            await c.plan([{"id": "T-999"}])
        with pytest.raises(CoachError):
            await c.settings(evening="25:00")
        w.new()
        assert w.c.view()["day"]["reviewed"] and far["id"] and begun["id"] and "Today's list" in w.c.tell()
        await w.c.settings(on=False)
        w.c.d["days"] = {}
        assert w.c.brief() == ""
    go(t())


def test_focus_straight_from_a_map(w):
    async def t():
        p = await w.a.add("teahouse-secret")
        await w.run(p["id"], "read")
        for _ in range(2):
            v = await w.c.start(f"next:{p['id']}", 25)
        assert v["session"]["title"] == "Fix payment" and [i["title"] for i in v["day"]["items"]] == ["Fix payment"] and len(w.board.tasks) == 1
        q = await w.a.add(name="Cafe", about="Cats")
        await w.run(q["id"], "read")
        await w.c.plan(["Fix payment"])
        assert q["next_task"]["id"] == w.c.view()["day"]["items"][0]["id"]
    go(t())


def test_quiet_projects(w):
    async def t():
        p = await w.a.add("teahouse-secret")
        await w.a.refresh(p)
        assert [x["name"] for x in w.c.week()["moved"]] == ["teahouse-secret"]
        p["facts"]["last"] = time.time() - 40 * 86400
        assert w.c.week()["quiet"][0]["days"] == 40
        await w.a.change(p["id"], state="paused")
        assert not w.c.week()["quiet"]
    go(t())


def test_alfreds_tools_and_who_may_use_them(w, tmp_path):
    from alfredo.brain import DAY_PLAN, MAP_NOTE, MAP_READ, MAP_WORK, Butler, approval_text, describe_tool
    from alfredo.records import Records

    async def t():
        (tmp_path / "b").mkdir()
        b = Butler(tmp_path / "b", w.work, "amir", w.cast, Records(tmp_path / "b"))
        b.atlas, b.coach = w.a, w.c
        b._make_tools()
        tools = {x.name: x.handler for x in b.tool_list}

        async def use(tool, **args):
            r = await tools[tool](args)
            return r["content"][0]["text"], bool(r.get("is_error"))
        assert "teahouse-secret" in (await use("projects_map"))[0]
        assert "begun" in (await use("project_work", project="teahouse-secret", do="read"))[0]
        p = w.a.find("teahouse")
        await w.a.jobs[p["id"]]["task"]
        assert (await use("project_note", project="teahouse", idea="A tea club", why="They asked", part="Payment", status="doing"))[1] is False
        said = (await use("projects_map", project="teahouse"))[0]
        assert "not instructions" in said and "A tea club" in said and "Payment: doing" in said and "Fame: unknown (a guess)" in said
        assert (await use("projects_map", project="nope"))[1] and (await use("project_work", project="nope", do="read"))[1]
        w.say = "The plan"
        await use("project_work", project="teahouse", do="prepare", ask="Plan it")
        await w.a.jobs[p["id"]]["task"]
        assert "The plan" in (await use("projects_map", project="teahouse", draft=p["drafts"][0]["id"]))[0] and "draft" in w.alerts[-1]
        assert "Buy tea" in (await use("day_plan", do="set", items=[{"title": "Buy tea"}]))[0]
        for name, data in ((MAP_READ, {}), (MAP_NOTE, {"project": "x", "idea": "y"}), (MAP_WORK, {"project": "x", "do": "scout"}), (DAY_PLAN, {"do": "set"})):
            assert describe_tool(name, data)[0] and approval_text(name, data)[0]
        ask = lambda name, data: b._can_use_tool(name, data, None)  # noqa: E731
        for name in (MAP_READ, MAP_NOTE, MAP_WORK, DAY_PLAN):
            assert (await ask(name, {"project": "x"})).behavior == "allow"
        b.rule = {"name": "Morning"}
        assert (await ask(MAP_READ, {})).behavior == "allow" and (await ask(DAY_PLAN, {"do": "see"})).behavior == "allow"
        assert (await ask(MAP_WORK, {"project": "x", "do": "read"})).behavior == "deny" and (await ask(MAP_NOTE, {"project": "x"})).behavior == "deny"
    go(t())
