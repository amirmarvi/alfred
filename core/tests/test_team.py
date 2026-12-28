"""Team tasks: a plan from the chosen model, checked; steps on their own models, side by side and in order; stop,
retry, skip, talk; go-aheads; the closing check; restarts; the HTTP side."""
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from alfredo import antigravity, team  # noqa: E402
from alfredo.accounts import AGY_DEFAULT, Accounts, Pinned  # noqa: E402
from alfredo.team import PLAN, PlanError, Teams, clean_steps, pick, read_plan  # noqa: E402

CATALOG = [
    {"account": "default", "label": "Claude", "engine": "claude", "why": "", "usage": "80% of its weekly allowance used", "models": [
        {"id": "", "label": "Default", "efforts": ["low", "medium", "high", "max"]},
        {"id": "opus", "label": "Opus", "efforts": ["low", "medium", "high", "max"]},
        {"id": "haiku", "label": "Haiku", "efforts": []}]},
    {"account": "codex", "label": "Codex", "engine": "codex", "why": "", "usage": "", "models": [
        {"id": "gpt", "label": "GPT", "efforts": ["low", "high"]}]},
    {"account": "gone", "label": "Gone", "engine": "api", "why": "no key", "usage": "", "models": []}]
OPUS = {"account": "default", "model": "opus", "effort": "high"}


def plan(*steps, title="Build it"):
    return "I'd do it like this.\n```json\n" + json.dumps({"title": title, "steps": list(steps)}) + "\n```"


def st(sid, needs=(), hard="easy", worker=None, prompt=""):
    return {"id": sid, "title": f"Step {sid}", "prompt": prompt or f"do {sid}", "hardness": hard, "needs": list(needs),
            "worker": worker or {"account": "codex", "model": "gpt", "effort": "low"}}


class FakeButler:
    def __init__(self, ctx, emit, meter):
        self.ctx, self.emit, self.meter, self.pending = ctx, emit, meter, {}
        self.said, self.read, self.busy, self.stopped = [], [], False, False

    async def start(self):
        pass

    async def stop(self):
        self.stopped = True

    async def say(self, text, cid):
        self.said.append(text)
        self.busy = True

    async def notice(self, text, rule):
        self.read.append(text)
        self.busy = True

    def answer(self, aid, allow, by=None):
        return self.pending.pop(aid, None) is not None

    async def end(self, text="", error=""):
        if text:
            await self.emit({"type": "text", "text": text})
        if error:
            await self.emit({"type": "error", "message": error})
        self.busy = False
        await self.emit({"type": "turn_end", "text": text, "cid": None})


class World:
    def __init__(self, tmp_path):
        self.home, self.work = tmp_path / "home", tmp_path / "work"
        for d in (self.home, self.work, self.work / "shop"):
            d.mkdir(exist_ok=True)
        self.shown, self.made = [], []
        self.teams = self.boot()

    def boot(self):
        async def show(ev):
            self.shown.append(json.loads(json.dumps(ev)))

        def make(ctx, state_file, emit, meter):
            b = FakeButler(ctx, emit, meter)
            self.made.append(b)
            return b

        async def catalog(force=False):
            return CATALOG
        return Teams(self.home, self.work, show, make, catalog)

    def b(self, sid):
        return next(b for b in reversed(self.made) if b.ctx["step"] == sid)

    async def until(self, ok, what=""):
        for _ in range(300):
            if ok():
                return
            await asyncio.sleep(0.01)
        raise AssertionError(f"never happened: {what}")

    async def planned(self, *steps, project="shop"):
        t = await self.teams.create("build the shop", project, OPUS)
        await self.b(PLAN).end(plan(*steps))
        t = self.teams.get(t["id"])
        await self.until(lambda: t["state"] == "ready", "ready")
        return t

    def states(self, t):
        return [s["state"] for s in t["steps"]]


@pytest.fixture
def w(tmp_path):
    return World(tmp_path)


# ---------------------------------------------------------------- plans
def test_reading_a_plan():
    got, words = read_plan(plan(st("a")))
    assert got["steps"][0]["id"] == "a" and words == "I'd do it like this."
    assert read_plan('```json\n{broken\n```\nthen {"steps": [1]}')[0]["steps"] == [1]
    code = st("a", prompt="write:\n```js\nf({a: 1})\n```\nthen test it")  # its prompt has a fence and braces of its own
    assert read_plan("Use {x}.\n" + plan(code))[0]["steps"] == [code]
    for bad in ("", "no plan", "```json\n{}\n```", "{" * 50):
        with pytest.raises(PlanError):
            read_plan(bad)


@pytest.mark.parametrize("steps, why", [
    ([], "no steps"), ([st("a", ["b"]), st("b", ["a"])], "circle"), ([st("a", ["a"])], "circle"), ([st("a", ["z"])], "isn't a step"),
    ([st("a"), st("a")], "two steps"), ([{"id": "a"}], "what to do"),
    ([st(str(i)) for i in range(13)], "12 is the most"), (["x"], "object")])
def test_bad_plans_say_why(steps, why):
    with pytest.raises(PlanError, match=why):
        clean_steps(steps, CATALOG, OPUS)


def test_workers_are_checked_against_the_accounts():
    assert pick({"account": "default", "model": "Opus", "effort": "xhigh"}, CATALOG) == {"account": "default", "model": "opus", "effort": "high"}
    assert pick({"account": "default", "model": "haiku", "effort": "high"}, CATALOG)["effort"] == ""
    assert pick({"account": "gone", "model": "x"}, CATALOG) is None and pick("junk", CATALOG) is None
    with pytest.raises(PlanError):
        pick({"account": "default", "model": "nope"}, CATALOG, strict=True)
    # a made-up worker becomes the planner's model at an effort that suits the hardness
    got = clean_steps([st("x", worker={"account": "nobody"}), st("y", ["x"], "expert", worker={"model": "?"})], CATALOG, OPUS)
    assert [s["worker"]["effort"] for s in got] == ["low", "max"] and got[1]["needs"] == ["s1"]


# ---------------------------------------------------------------- the whole way
def test_a_whole_task(w):
    async def go():
        t = await w.planned(st("a"), st("b", worker=OPUS), st("c", ["a", "b"], "hard"))
        planner = w.b(PLAN)
        assert planner.read and not planner.said, "planning is a read-only turn"
        assert "build the shop" in planner.read[0] and '"gpt"' in planner.read[0] and "80%" in planner.read[0] and "Gone" not in planner.read[0]
        assert planner.ctx["folder"] == w.work / "shop" and planner.stopped
        assert t["title"] == "Build it" and t["approach"] == "I'd do it like this."
        assert len(w.made) == 1, "nothing runs before it's started"

        await w.teams.start(t["id"])
        await w.until(lambda: len(w.made) == 3 and w.b("s1").said and w.b("s2").said, "both start")
        assert w.states(t) == ["working", "working", "queued"] and "Step a, Step b" in t["steps"][2]["progress"]
        assert w.b("s2").ctx["worker"] == OPUS and "Step a" in w.b("s2").said[0]
        w.b("s1").meter(0.5, {"input_tokens": 10, "output_tokens": 5})
        await w.b("s1").emit({"type": "tool", "id": "1", "verb": "Ran", "summary": "make"})
        await w.b("s1").end("made A")
        await w.until(lambda: t["steps"][0]["state"] == "done", "a done")
        assert (t["steps"][0]["tokens"], t["steps"][0]["cost"]) == (15, 0.5) and t["steps"][2]["state"] == "queued"
        await w.b("s2").end("made B")
        await w.until(lambda: any(b.ctx["step"] == "s3" and b.said for b in w.made), "c starts")
        assert "made A" in w.b("s3").said[0] and "made B" in w.b("s3").said[0]
        await w.b("s3").end("all good")
        await w.until(lambda: t["state"] == "wrapping" and w.b(PLAN) is not planner and w.b(PLAN).read, "wrap")
        assert "all good" in w.b(PLAN).read[0]
        await w.b(PLAN).end("The shop is built.")
        await w.until(lambda: t["state"] == "done", "done")
        assert t["result"] == "The shop is built." and all(b.stopped for b in w.made) and not w.teams.workers
        assert [e["ev"]["type"] for e in w.teams.log(t["id"], "s1")] == ["user", "tool", "text"]
        assert [e["n"] for e in w.teams.log(t["id"], "s1", since=1)] == [2, 3]
        assert oct((w.home / "teams" / t["id"] / "s1.log").stat().st_mode & 0o777) == "0o600"
        told = [e["rule"] for e in w.shown if e["type"] == "turn_end"]
        assert told == ["The plan is ready: Build it", "Finished: Build it"]
    asyncio.run(go())


def test_never_more_than_the_limit_even_over_tasks(w, monkeypatch):
    monkeypatch.setattr(team, "MAX_PARALLEL", 2)

    async def go():
        a = await w.planned(st("a"), st("b"), st("c"))
        b = await w.planned(st("a"))
        await w.teams.start(a["id"])
        await w.teams.start(b["id"])
        assert w.states(a) == ["working", "working", "queued"] and w.states(b) == ["queued"]
        await w.teams.stop(a["id"])  # its places go to the other task
        await w.until(lambda: w.states(b) == ["working"], "the other task moves up")
        assert w.states(a) == ["stopped", "stopped", "queued"] and a["state"] == "stopped"
    asyncio.run(go())


def test_a_bad_plan_is_fixed_once_then_reported(w):
    async def go():
        t = w.teams.get((await w.teams.create("x", "", OPUS))["id"])
        await w.b(PLAN).end("no json here")
        await w.until(lambda: len(w.made) == 2 and w.b(PLAN).read, "asked again")
        assert "can't be used" in w.b(PLAN).read[0]
        await w.b(PLAN).end("still none")
        await w.until(lambda: t["state"] == "failed", "failed")
        assert "readable JSON" in t["error"]
        await w.teams.replan(t["id"], "try harder")
        assert "try harder" in w.b(PLAN).read[0] and "The workers you can give" in w.b(PLAN).read[0]
    asyncio.run(go())


def test_failed_step_stops_what_needs_it_until_retried_or_skipped(w):
    async def go():
        t = await w.planned(st("a"), st("b", ["a"]), st("c", ["b"]))
        await w.teams.start(t["id"])
        await w.until(lambda: len(w.made) == 2 and w.b("s1").said, "a")
        await w.b("s1").end("I tried.\n**BLOCKED:** no access to the server")
        await w.until(lambda: t["state"] == "stuck", "stuck")
        assert t["steps"][0]["state"] == "failed" and t["steps"][0]["progress"] == "no access to the server"
        await w.teams.retry(t["id"], "s1", OPUS)
        await w.until(lambda: len(w.made) == 3 and w.b("s1").said, "a again")
        assert t["steps"][0]["worker"] == OPUS and w.b("s1").ctx["worker"] == OPUS
        assert "gpt: no access to the server" in w.b("s1").said[0]
        await w.b("s1").end("half an answer", error="limit reached")  # an error after the words: it broke off
        await w.until(lambda: t["state"] == "stuck", "stuck again")
        await w.teams.skip(t["id"], "s1")
        await w.until(lambda: any(b.ctx["step"] == "s2" and b.said for b in w.made), "b goes on")
        with pytest.raises(RuntimeError):
            await w.teams.skip(t["id"], "s2")
        await w.teams.assign(t["id"], "s3", OPUS)
        assert t["steps"][2]["worker"] == OPUS
        with pytest.raises(RuntimeError):
            await w.teams.assign(t["id"], "s2", OPUS)
    asyncio.run(go())


def test_editing_and_replanning(w):
    async def go():
        t = await w.planned(st("a"), st("b", ["a"]))
        steps = [{**t["steps"][0], "worker": OPUS, "hardness": "expert"}]
        await w.teams.edit(t["id"], steps)
        assert len(t["steps"]) == 1 and t["steps"][0]["worker"] == OPUS and t["steps"][0]["hardness"] == "expert"
        with pytest.raises(PlanError):
            await w.teams.edit(t["id"], [{**steps[0], "worker": {"account": "gone"}}])
        assert len(t["steps"]) == 1, "a refused edit changes nothing"
        await w.teams.replan(t["id"], "add tests")
        assert t["state"] == "planning" and "add tests" in w.b(PLAN).read[-1] and '"hardness": "expert"' in w.b(PLAN).read[-1]
        await w.teams.stop(t["id"])
        assert t["state"] == "ready" and len(t["steps"]) == 1, "stopping a replan keeps the plan"
        await w.teams.start(t["id"])
        for call in (w.teams.edit(t["id"], steps), w.teams.replan(t["id"], "x"), w.teams.delete(t["id"])):
            with pytest.raises(RuntimeError):
                await call
    asyncio.run(go())


def test_talking_to_a_step(w):
    async def go():
        t = await w.planned(st("a"), st("b", ["a"]))
        with pytest.raises(RuntimeError):
            await w.teams.message(t["id"], "s1", "hi")
        await w.teams.start(t["id"])
        await w.until(lambda: len(w.made) == 2 and w.b("s1").said, "a")
        a = w.b("s1")
        await w.teams.message(t["id"], "s1", "also do Z")
        assert a.said[-1] == "also do Z"
        await a.end("first answer")
        await asyncio.sleep(0.1)
        assert t["steps"][0]["state"] == "working", "it still has a message to answer"
        await a.end("second answer")
        await w.until(lambda: t["steps"][0]["state"] == "done", "done")
        assert t["steps"][0]["result"] == "second answer"
        await w.teams.stop_step(t["id"], "s2")
        await w.until(lambda: t["state"] == "stuck", "stuck")
        await w.teams.message(t["id"], "s2", "use port 80")  # it broke off: a new try with these words
        await w.until(lambda: t["steps"][1]["tries"] == 2 and any(b.ctx["step"] == "s2" and b.said for b in w.made), "again")
        assert "use port 80" in w.b("s2").said[0] and "do b" in w.b("s2").said[0]
    asyncio.run(go())


def test_go_aheads_reach_every_screen_and_leave_on_stop(w):
    async def go():
        t = await w.planned(st("a"))
        await w.teams.start(t["id"])
        await w.until(lambda: len(w.made) == 2 and w.b("s1").said, "a")
        ev = {"type": "approval", "id": "q1", "title": "Delete it", "detail": "rm", "risk": "high"}
        w.b("s1").pending["q1"] = (None, ev)
        await w.b("s1").emit(ev)
        assert t["steps"][0]["state"] == "waiting" and w.teams.pending()[0]["task"]["from"] == "Step a"
        assert next(e for e in w.shown if e["type"] == "approval")["task"]["team"] is True
        await w.teams.message(t["id"], "s1", "why?")
        assert t["steps"][0]["state"] == "waiting", "still waiting for the go-ahead"
        await w.teams.stop(t["id"])
        assert any(e["type"] == "approval_closed" and e["id"] == "q1" for e in w.shown)
        assert not w.teams.pending() and not t["steps"][0]["open"] and not w.teams.answer("q1", True, "x")
    asyncio.run(go())


def test_after_a_restart_it_can_carry_on(w):
    async def go():
        t = await w.planned(st("a"), st("b", ["a"]))
        await w.teams.start(t["id"])
        await w.until(lambda: len(w.made) == 2 and w.b("s1").said, "a")
        (w.home / "teams" / "mbad").mkdir()
        (w.home / "teams" / "mbad" / "team.json").write_text("{half")
        w.teams = w.boot()
        t = w.teams.get(t["id"])
        assert t["state"] == "stopped" and w.states(t) == ["stopped", "queued"]
        await w.teams.start(t["id"])
        await w.until(lambda: len(w.made) == 3 and w.b("s1").said, "again")
        assert "restarted" in w.b("s1").said[0]
        await w.teams.stop_all("Stopped: the VPN dropped")
        assert t["state"] == "stopped" and t["steps"][0]["progress"] == "Stopped: the VPN dropped" and w.b("s1").stopped
        await w.teams.delete(t["id"])
        assert not (w.home / "teams" / t["id"]).exists()
    asyncio.run(go())


@pytest.mark.parametrize("project", ["../home", "/etc", ".git", "nope", "shop/.."])
def test_only_project_folders(w, project):
    with pytest.raises(ValueError):
        asyncio.run(w.teams.create("x", project, OPUS))


# ---------------------------------------------------------------- each step on its own model
def test_pinned_accounts_leave_the_persons_choice_alone(tmp_path):
    acc = Accounts(tmp_path)
    acc.set_brain("default", "opus", "high")
    p = Pinned(tmp_path, "default", "haiku", "low")
    assert p.brain() == {"model": "haiku", "effort": "low"} and acc.brain() == {"model": "opus", "effort": "high"}
    acc.set_active("free")
    assert p.active() == "default" and p.engine() == "claude"

    class Info:
        status, rate_limit_type, utilization, resets_at = "allowed_warning", "five_hour", 0.9, None
    p.note_limit(Info)
    assert list(json.loads((tmp_path / "accounts.json").read_text())["limits"]) == ["default"], "the limit is the pinned account's"
    with pytest.raises(ValueError):
        p.set_active("free")
    assert acc.active() == "free"


def test_a_real_step_runs_on_its_model(tmp_path, monkeypatch):
    """A real Butler on the fake agy: the step's model and level reach the engine; its conversation stays its own."""
    from alfredo.brain import Butler
    from alfredo.records import Records
    log = tmp_path / "fake.log"
    monkeypatch.setenv("ALFREDO_AGY", str(Path(__file__).with_name("fake_agy.py")))
    monkeypatch.setenv("FAKE_LOG", str(log))
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir(); work.mkdir()
    who = {"account": AGY_DEFAULT, "model": "gemini-4-carbon", "effort": "low"}
    cat = [{"account": AGY_DEFAULT, "label": "Agy", "engine": "antigravity", "why": "", "usage": "", "models": [
        {"id": "gemini-4-carbon", "label": "Carbon", "efforts": ["low", "high"]}]}]
    records, fakes = Records(home), []

    async def go():
        async def show(ev):
            pass

        async def catalog(force=False):
            return cat

        def make(ctx, state_file, emit, meter):
            if ctx["step"] == PLAN:
                fakes.append(FakeButler(ctx, emit, meter))
                return fakes[-1]
            return Butler(home, ctx["folder"], "tester", emit, records, state_file=state_file, task=ctx,
                          accounts=Pinned(home, ctx["worker"]["account"], ctx["worker"]["model"], ctx["worker"]["effort"]))
        teams = Teams(home, work, show, make, catalog)
        t = teams.get((await teams.create("x", "", who))["id"])
        await fakes[0].end(plan(st("a", worker=who)))
        while t["state"] != "ready":
            await asyncio.sleep(0.01)
        await teams.start(t["id"])
        for _ in range(500):
            if t["state"] == "wrapping":
                break
            await asyncio.sleep(0.02)
        assert t["steps"][0]["state"] == "done" and t["steps"][0]["result"] == "Hello"
        sets = [(m["params"]["configId"], m["params"]["value"]) for m in map(json.loads, log.read_text().splitlines())
                if m.get("method") == "session/set_config_option"]
        assert sets == [("model", "gemini-4-carbon"), ("thought_level", "low")]
        assert (home / "teams" / t["id"] / "s1.state.json").exists() and not (home / "state.json").exists()
        assert Accounts(home).active() == "default"
        await teams.shutdown()
    asyncio.run(go())


def test_a_command_never_passes_as_one_of_alfreds_tools():
    """rawInput is the model's to write: MCP-looking fields on a command must not get it past the gate."""
    raw = {"CommandLine": "rm -rf /x", "ServerName": "alfred", "ToolName": "y"}
    for call in ({"kind": "execute", "name": "run_command", "rawInput": raw}, {"kind": "execute", "rawInput": raw}):
        assert antigravity.as_alfred(call) == ("Bash", {"command": "rm -rf /x"})
    assert antigravity.as_alfred({"kind": "delete", "rawInput": {"path": "/x", **raw}})[0] == "Edit"
    ok = {"ServerName": "alfred", "ToolName": "send_to_phone", "Arguments": {"path": "/a"}}
    assert antigravity.as_alfred({"kind": "execute", "rawInput": ok}) == ("mcp__alfred__send_to_phone", {"path": "/a"})


# ---------------------------------------------------------------- over HTTP
def test_http(monkeypatch):
    os.environ.setdefault("ALFREDO_HOME", tempfile.mkdtemp(prefix="alfredo-test-"))
    from fastapi.testclient import TestClient
    from alfredo import server

    async def catalog(force=False):
        return CATALOG
    made = []

    def make(ctx, state_file, emit, meter):
        made.append(FakeButler(ctx, emit, meter))
        return made[-1]
    monkeypatch.setattr(server.teams, "catalog", catalog)
    monkeypatch.setattr(server.teams, "make_butler", make)
    monkeypatch.setattr(server, "_team_catalog", catalog)
    c = TestClient(server.app)
    assert c.get("/api/team").status_code == 401
    h = {"Authorization": f"Bearer {server.auth.issue('desktop', 'test')}"}
    assert c.get("/api/team/models", headers=h).json()["accounts"][0]["account"] == "default"
    assert c.post("/api/team", headers=h, json={"goal": "", "planner": OPUS}).status_code == 400
    assert c.post("/api/team", headers=h, json={"goal": "x", "planner": {"account": "gone"}}).status_code == 400
    t = c.post("/api/team", headers=h, json={"goal": "x", "planner": OPUS}).json()
    assert t["state"] == "planning" and made[0].read
    url = f"/api/team/{t['id']}"
    assert c.get("/api/team", headers=h).json()["items"][0]["id"] == t["id"]
    assert c.get(f"{url}/steps/plan/log", headers=h).json()["log"][0]["ev"] == {"type": "user", "text": "x"}
    assert c.get(f"{url}/steps/s9/log", headers=h).status_code == 404 and c.get("/api/team/mnope", headers=h).status_code == 404
    assert c.post(f"{url}/start", headers=h).status_code == 502
    assert c.post(f"{url}/stop", headers=h).json()["state"] == "failed"
    assert c.post(f"{url}/delete", headers=h).json() == {"ok": True} and c.get(url, headers=h).status_code == 404


def test_the_servers_step_butler_is_pinned_and_metered(tmp_path):
    os.environ.setdefault("ALFREDO_HOME", tempfile.mkdtemp(prefix="alfredo-test-"))
    from alfredo import server
    used = []
    before = server.records.today()["output"]
    b = server._make_team_butler({"task": "m1", "step": "s1", "title": "x", "folder": tmp_path, "worker": OPUS},
                                 tmp_path / "s1.state.json", None, lambda cost, usage: used.append((cost, usage)))
    assert b.accounts.brain() == {"model": "opus", "effort": "high"} and b.workdir == tmp_path
    assert b.api_dir == tmp_path / "s1.api-threads" and b.records.memory_file == server.records.memory_file
    b.records.add_usage(0.1, {"output_tokens": 7})
    assert used == [(0.1, {"output_tokens": 7})] and server.records.today()["output"] == before + 7
