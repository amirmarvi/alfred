"""The crew together: follow-ups, briefing, handing over, questions, second keys, on call, missions, and their limits."""
import asyncio
import json
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_crew import World, meet  # noqa: E402
from test_crewjobs import Brain  # noqa: E402
from alfredo.brain import Butler, PermissionResultAllow, PermissionResultDeny  # noqa: E402
from alfredo.crewjobs import Jobs  # noqa: E402
from alfredo.crewkit import ASKS_A_DAY, Kit, redact  # noqa: E402
from alfredo.records import Records  # noqa: E402


async def silent(b, text):
    return ""


def with_kit(c, script=silent, projects=None, engine="claude"):
    c.brains = []

    def make(task, state_file, emit):
        b = Brain(task, emit, script)
        c.brains.append(b)
        return b
    c.jobs = Jobs(c.home, c, make, lambda: projects or {})
    c.kit = Kit(c.home, c, make, lambda: projects or {}, lambda: engine, documents=c.home / "docs")
    return c.kit


@pytest.fixture
def world(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


async def quiet(w, *cs):
    for _ in range(6):
        await w.settle()
        for c in cs:
            for t in list(c.kit._tasks):
                await asyncio.wait_for(asyncio.shield(t), 5)
    await w.settle()


async def pair(w, sa=silent, sb=silent, **kw):
    a, b = w.make("amir", 1), w.make("sara", 2)
    ka, kb = with_kit(a, sa), with_kit(b, sb, **kw)
    await meet(w, a, b)
    await w.settle()
    assert ka.mates() == [b.id.pid] and kb.mates() == [a.id.pid]
    return a, b, ka, kb


def told(c, kind):
    return [e["title"] + "|" + e["text"] for e in c.news if e.get("type") == "crew" and e["kind"] == kind]


async def given(w, a, b, title, due=None, accept=True):
    it = await a.add(title, who=b.id.pid, due=due)
    await w.settle()
    if accept:
        await b.act(it["id"], "accept")
        await w.settle()
    return it["id"]


# ---------------------------------------------------------------- care
def test_follow_up_asks_once_before_it_is_due_and_rings_only_when_stuck_or_late(world):
    async def go():
        a, b, ka, kb = await pair(world)
        due = time.time() + 8000
        i = await given(world, a, b, "Backup", due)
        await ka._follow_up(due - 7000)
        await world.settle()
        assert not told(b, "nudge")                         # too early
        for _ in range(3):
            await ka._follow_up(due - 100)
        await world.settle()
        assert len(told(b, "nudge")) == 1 and kb.follow[i]["asking"] == a.id.pid
        n = len(told(a, "item"))
        await kb.status(i, "fine")
        await world.settle()
        assert ka.follow[i]["how"] == "fine" and len(told(a, "item")) == n
        await kb.status(i, "blocked", "no access")
        await world.settle()
        assert any("Sara is blocked" in t or "sara is blocked" in t for t in told(a, "item"))
        await ka._follow_up(due + 1000)
        await ka._follow_up(due + 2000)
        assert sum(t.startswith("Late:") for t in told(a, "item")) == 1
        brief = ka.brief()
        assert "blocked" in brief and "no access" in brief
    asyncio.run(go())


def test_a_stranger_or_the_wrong_person_cannot_report_on_a_task(world):
    async def go():
        a, b, ka, kb = await pair(world)
        i = (await a.add("Mine alone"))["id"]
        with pytest.raises(Exception):
            await ka._on_status(b.id.pid, {"item": i, "how": "fine"}, "")
        await ka.receive("p" * 32, {"t": "ask", "id": "q" + "a" * 16, "text": "hi"})
        assert not ka.asks
    asyncio.run(go())


def test_handoff_offers_own_work_and_asks_the_owner_for_the_rest(world):
    async def go():
        a, b, ka, kb = await pair(world)
        c = world.make("omid", 3)
        with_kit(c)
        await c.join((await a.invite())["link"])
        await world.settle()
        await a.accept(c.id.pid)
        await world.settle()
        own = (await a.add("Write the docs"))["id"]
        theirs = await given(world, b, a, "Fix the login")
        got = await ka.handoff(c.id.pid, [own, theirs], "I'm off tomorrow", {own: "Half written."})
        await world.settle()
        assert got == {"given": 1, "asked": 1, "kept": []}
        assert c.items[own]["state"] == "offered" and "Half written." in json.dumps(c.items[own]["comments"])
        assert b.item(theirs)["who"] == a.id.pid and b.item(theirs)["passto"] == c.id.pid    # nothing moves before Sara agrees
        with pytest.raises(Exception):
            await b.act(theirs, "agree")                                                        # she doesn't know Omid
    asyncio.run(go())


# ---------------------------------------------------------------- ask
def test_nothing_shared_means_the_person_answers_and_no_brain_runs(world):
    async def go():
        a, b, ka, kb = await pair(world)
        q = await ka.ask("Where are the backups?")
        await quiet(world, a, b)
        assert not b.brains and told(b, "ask")
        await kb.reply(q["id"], "On the NAS")
        await world.settle()
        assert ka.asks[q["id"]]["answers"][0]["text"] == "On the NAS" and told(a, "answer")
    asyncio.run(go())


def test_the_answer_comes_only_from_shared_folders(world, tmp_path):
    shared, private = tmp_path / "ops", tmp_path / "private"
    for d in (shared, private):
        d.mkdir()
        (d / "notes.md").write_text("x")
    (shared / ".env").write_text("KEY=1")
    seen = {}

    async def answerer(b, text):
        g = b.task["gate"]
        for name, data in {"ok": ("Read", {"file_path": str(shared / "notes.md")}), "private": ("Read", {"file_path": str(private / "notes.md")}),
                           "env": ("Read", {"file_path": str(shared / ".env")}), "bash": ("Bash", {"command": "ls"}), "web": ("WebFetch", {"url": "http://x"}),
                           "up": ("Read", {"file_path": str(shared / "../private/notes.md")})}.items():
            seen[name] = g(*data)
        await b.tools["kit_answer"]({"text": "On the NAS. password: hunter22"})

    async def go():
        a, b, ka, kb = await pair(world, sb=answerer, projects={"ops": shared, "private": private})
        await kb.change({"share": True, "folders": ["ops", "nonsense"]})
        assert kb.set["folders"] == ["ops"]
        q = await ka.ask("Where are the backups?")
        await quiet(world, a, b)
        x = ka.asks[q["id"]]["answers"][0]
        assert x["alfred"] and "NAS" in x["text"] and "hunter22" not in x["text"]
        assert seen == {"ok": "", "private": "no", "env": "no", "bash": "no", "web": "no", "up": "no"}
        kb.asked_us[a.id.pid] = [time.time()] * ASKS_A_DAY
        await ka.ask("Again?")
        await quiet(world, a, b)
        assert len(b.brains) == 1 and told(b, "ask")         # a flood of questions reaches the person, not the brain
    asyncio.run(go())


# ---------------------------------------------------------------- keys
def gated(tmp_path, monkeypatch, kit, access="full"):
    async def emit(_ev):
        pass
    home = tmp_path / "butler"
    home.mkdir()
    rec = Records(home)
    monkeypatch.setattr(rec, "access", lambda: access)
    bt = Butler(home, tmp_path, "amir", emit, rec)
    monkeypatch.setattr(Butler, "keys", kit)
    return bt


@pytest.mark.parametrize("say", [True, False])
def test_a_dangerous_action_waits_for_the_second_person(world, tmp_path, monkeypatch, say):
    async def go():
        a, b, ka, kb = await pair(world)
        with pytest.raises(ValueError):
            await ka.change({"keys": True})
        await ka.change({"keys": True, "keys_with": [b.id.pid], "keys_scope": "high"})
        bt = gated(tmp_path, monkeypatch, ka)
        run = asyncio.create_task(bt._can_use_tool("Bash", {"command": "sudo rm -rf /srv/old --token=abc123secret"}, None))
        for _ in range(100):
            await asyncio.sleep(0.01)
            if bt.pending:
                break
        assert bt.pending, "even with full access the person confirms first"
        assert not ka.keys
        bt.answer(next(iter(bt.pending)), True, "phone")
        for _ in range(100):
            await asyncio.sleep(0.01)
            if ka.keys:
                break
        await world.settle()
        k = next(iter(kb.keys.values()))
        assert "rm -rf /srv/old" in k["detail"] and "abc123secret" not in k["detail"] and not run.done()
        with pytest.raises(ValueError):
            await ka.turn_key(k["id"], True)                  # never one's own
        await kb.turn_key(k["id"], say)
        await world.settle()
        r = await asyncio.wait_for(run, 5)
        assert isinstance(r, PermissionResultAllow if say else PermissionResultDeny)
        assert not ka.keys and not kb.keys
    asyncio.run(go())


def test_a_key_fails_closed(world, monkeypatch):
    from alfredo import crewkit
    monkeypatch.setattr(crewkit, "KEY_WAIT", 0.2)

    async def go():
        a, b, ka, kb = await pair(world)
        await ka.change({"keys": True, "keys_with": [b.id.pid]})
        assert ka.needs_key("high", "prod") and not ka.needs_key("high", None) and not ka.needs_key("normal", "prod") and ka.needs_key("high", None, "argocd app sync shop")
        ok, why = await ka.second_key("Delete", "kubectl delete ns x", "prod")
        assert not ok and "no answer" in why
        t = asyncio.create_task(ka.second_key("Delete", "kubectl delete ns x", "prod"))
        await asyncio.sleep(0.02)
        kid = next(iter(ka.keys))
        await ka._on_keyed("p" * 32, {"id": kid, "yes": True, "digest": ""}, "")       # not asked
        await ka._on_keyed(b.id.pid, {"id": kid, "yes": True, "digest": "other"}, "")   # yes to something else
        assert not (await t)[0]
        a.people[b.id.pid]["state"] = "gone"
        assert not (await ka.second_key("Delete", "x", "prod"))[0]
        assert not (await ka.second_key("Delete", "x" * 5000, "prod"))[0]
    asyncio.run(go())


# ---------------------------------------------------------------- on call
async def on_call(w, a, b, ka, kb):
    await ka.change({"duty": True, "rota": [b.id.pid, a.id.pid], "minutes": 5})
    await w.settle()
    assert kb.duty_in[a.id.pid] == "asked" and ka.on_duty() == a.id.pid     # not theirs until they agree
    await kb.agree_duty(a.id.pid, True)
    await w.settle()
    assert ka.on_duty() == b.id.pid


def test_an_alarm_rings_the_next_person_after_five_minutes_and_ends_in_a_report(world, monkeypatch):
    from alfredo import devops
    monkeypatch.setattr(devops, "find_logs", lambda *a, **k: "ERROR db password=hunter22 refused")

    async def cause(b, text):
        assert "hunter22" not in text
        return "The database refuses connections."

    async def go():
        a, b, ka, kb = await pair(world, sa=cause)
        await on_call(world, a, b, ka, kb)
        bad = {"pod:shop/api-1": "shop/api-1 is in CrashLoopBackOff (3 restarts)."}
        await ka.issues(bad)
        assert not ka.alarms                                    # once may be a hiccup
        await ka.issues(bad)
        await quiet(world, a, b)
        x = next(iter(ka.alarms.values()))
        assert len(told(b, "alarm")) == 1 and not told(a, "alarm")
        assert "refuses" in kb.alarms[x["id"]]["cause"]
        await ka._escalate(time.time() + 200)
        assert not told(a, "alarm")
        await ka._escalate(time.time() + 301)
        await quiet(world, a, b)
        assert len(told(a, "alarm")) == 1
        await kb.take(x["id"], True)
        await world.settle()
        assert x["state"] == "taken" and x["who"] == b.id.pid
        await ka._escalate(time.time() + 9999)
        await quiet(world, a, b)
        assert len(told(a, "alarm")) == 1                       # taken: nobody else is rung
        await ka.issues({})
        await ka.issues(bad)
        await ka.issues({})
        await ka.issues({})
        assert x["state"] == "taken" and len(ka.alarms) == 1    # a crash loop runs for a moment between crashes
        await ka.issues({})
        await quiet(world, a, b)
        assert x["state"] == kb.alarms[x["id"]]["state"] == "over"
        text = Path(x["report"]).read_text()
        assert "CrashLoopBackOff" in text and "took it" in text and "hunter22" not in text
    asyncio.run(go())


def test_no_goes_to_the_next_at_once_and_nobody_is_rung_who_did_not_agree(world):
    async def go():
        a, b, ka, kb = await pair(world)
        await kb.receive(a.id.pid, {"t": "alarm", "id": "x" + "a" * 16, "state": "ringing", "text": "wake up", "ring": True})
        assert not kb.alarms and not told(b, "alarm")
        await on_call(world, a, b, ka, kb)
        await ka.issues({"node:w1": "Node w1 is not Ready."})  # a node doesn't wait
        await quiet(world, a, b)
        x = next(iter(ka.alarms.values()))
        await kb.take(x["id"], False)
        await world.settle()
        await ka._escalate(time.time())
        await quiet(world, a, b)
        assert told(a, "alarm")
        await ka.close(x["id"])
        await ka.issues({"node:w1": "Node w1 is not Ready."})
        assert len(ka.alarms) == 1                              # closed by hand: not again within the hour
    asyncio.run(go())


# ---------------------------------------------------------------- missions
PLAN = {"title": "Release 2.0", "steps": [
    {"id": "a", "title": "Build", "prompt": "Build it", "who": "p2", "needs": [], "alfred": True, "due": ""},
    {"id": "b", "title": "Announce", "prompt": "Write it", "who": "p1", "needs": ["a"], "alfred": False, "due": "2030-01-01T10:00"}]}


def test_a_mission_runs_in_order_and_passes_results_on(world):
    async def planner(b, text):
        if "Split this goal" in text:
            return "We build, then tell.\n```json\n" + json.dumps(PLAN) + "\n```"
        return "Released."

    async def go():
        a, b, ka, kb = await pair(world, sa=planner)
        m = await ka.mission("Release 2.0 by Thursday", [b.id.pid])
        await quiet(world, a, b)
        m = ka.missions[m["id"]]
        assert m["state"] == "ready" and not b.items               # nothing leaves before the person starts it
        await ka.launch(m["id"])
        await quiet(world, a, b)
        s1, s2 = m["steps"]
        assert b.items[s1["item"]]["state"] == "offered" and b.items[s1["item"]]["job"] and not s2["item"]
        assert kb.missions[m["id"]]["title"] == "Release 2.0"
        await b.act(s1["item"], "accept")
        await b.act(s1["item"], "comment", text="Image 2.0 is pushed")
        await b.act(s1["item"], "done")
        await quiet(world, a, b)
        await ka._advance()
        assert s1["state"] == "done" and "Image 2.0 is pushed" in a.item(s2["item"])["notes"]
        await a.act(s2["item"], "done")
        await ka._advance()
        await quiet(world, a, b)
        assert m["state"] == "done" and m["report"] == "Released." and kb.missions[m["id"]]["report"] == "Released."
        with pytest.raises(ValueError):
            await kb.stop_mission(m["id"])
    asyncio.run(go())


def test_bad_plans_and_foreign_boards_are_refused(world):
    async def rubbish(b, text):
        return "```json\n" + json.dumps({"steps": [{"id": "a", "prompt": "x", "who": "p1", "needs": ["b"]}, {"id": "b", "prompt": "y", "who": "p1", "needs": ["a"]}]}) + "\n```"

    async def go():
        a, b, ka, kb = await pair(world, sa=rubbish)
        m = await ka.mission("Go", [b.id.pid])
        await quiet(world, a, b)
        assert ka.missions[m["id"]]["state"] == "failed" and "circle" in ka.missions[m["id"]]["error"]
        with pytest.raises(PermissionError):
            await ka._on_mission(b.id.pid, {"m": {"id": m["id"], "state": "done"}}, "")
    asyncio.run(go())


def test_state_survives_a_restart(world):
    async def go():
        a, b, ka, kb = await pair(world)
        await ka.change({"duty": True, "rota": [a.id.pid]})
        await ka.issues({"node:w1": "Node w1 is not Ready."})
        await ka.ask("Where?")
        again = with_kit(a)
        assert again.set["duty"] and len(again.asks) == 1 and next(iter(again.alarms.values()))["state"] == "ringing"
        assert (ka.file.stat().st_mode & 0o777) == 0o600
    asyncio.run(go())


def test_redaction():
    assert redact("postgres://u:pw@h/db") == "postgres://u:***@h/db"
    assert "abcdefgh1234" not in redact("Authorization: Bearer abcdefgh1234")
    assert redact("kubectl delete pod api-1 -n shop") == "kubectl delete pod api-1 -n shop"
