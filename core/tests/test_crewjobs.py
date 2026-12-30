"""Two teammates' Alfreds on one task: the talk, the questions to their people, and what a teammate's words can't do."""
import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_crew import World, meet  # noqa: E402
from alfredo.brain import Butler, PermissionResultAllow  # noqa: E402
from alfredo.crewjobs import MAX_TALK, Jobs  # noqa: E402
from alfredo.records import Records  # noqa: E402


class Brain:
    """Stands in for a Butler: `script(brain, text)` is what it does with each message."""
    engine = "claude"

    def __init__(self, task, emit, script):
        self.task, self.emit, self.script, self.pending = task, emit, script, {}
        self.tools = {t.name: t.handler for t in task["tools"]}
        self.heard = []

    async def start(self): pass
    async def stop(self): pass
    async def interrupt(self): await self.emit({"type": "turn_end", "text": ""})

    async def say(self, text, cid):
        self.heard.append(text)
        final = await self.script(self, text)
        await self.emit({"type": "turn_end", "text": final or ""})


def with_brain(c, script, projects=None):
    c.brains = []

    def make(task, state_file, emit):
        b = Brain(task, emit, script)
        c.brains.append(b)
        return b
    c.jobs = Jobs(c.home, c, make, lambda: projects or {})
    return c.jobs


async def quiet(w, *cs):
    for _ in range(6):
        await w.settle()
        for c in cs:
            for r in list(c.jobs._runs.values()):
                await asyncio.wait_for(asyncio.shield(r), 5)
    await w.settle()


@pytest.fixture
def world(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


async def pair(w, sa, sb, **kw):
    a, b = w.make("amir", 1), w.make("sara", 2)
    ja, jb = with_brain(a, sa), with_brain(b, sb, **kw)
    await meet(w, a, b)
    await w.settle()
    return a, b, ja, jb


def test_the_two_talk_ask_their_person_and_finish(world):
    async def doer(b, text):
        if "Version 17" in text:  # not just "17": the text carries the time too
            await b.tools["job_finish"]({"text": "Upgraded to 17."})
        else:
            await b.tools["job_talk"]({"text": "Which version?"})

    async def asker(b, text):
        if "From your person" in text:
            await b.tools["job_talk"]({"text": "Version 17."})
        else:
            assert "Which version?" in text and "Upgrade the database" in text
            await b.tools["job_ask_person"]({"question": "Sara's Alfred asks which version."})

    async def go():
        a, b, ja, jb = await pair(world, asker, doer)
        it = await a.add("Upgrade the database", who=b.id.pid, job=True)
        await world.settle()
        assert b.items[it["id"]]["state"] == "offered" and not b.brains and not jb.jobs   # nothing starts by itself
        await jb.start(it["id"])
        await quiet(world, a, b)
        assert ja.jobs[it["id"]]["state"] == "asking" and jb.jobs[it["id"]]["state"] == "waiting"
        assert any(n.get("kind") == "ask" and "which version" in n["text"] for n in a.news)
        await ja.say(it["id"], "17")
        await quiet(world, a, b)
        assert ja.jobs[it["id"]]["state"] == jb.jobs[it["id"]]["state"] == "done"
        assert a.item(it["id"])["state"] == "done"
        assert [x["by"] for x in ja.view(it["id"])["log"]] == ["them", "me", "us", "them"]
        assert any("Upgraded to 17." in n.get("text", "") for n in a.news)
    asyncio.run(go())


def test_not_offered_to_both_no_brain_starts_at_the_asker(world):
    async def doer(b, text):
        await b.tools["job_finish" if "blue" in text else "job_talk"]({"text": "What colour?" if "blue" not in text else "Painted."})

    async def never(b, text):
        raise AssertionError("a brain started at the asker")

    async def go():
        a, b, ja, jb = await pair(world, never, doer)
        it = await a.add("Paint it", who=b.id.pid)
        await world.settle()
        await jb.start(it["id"])
        await quiet(world, a, b)
        assert ja.jobs[it["id"]]["state"] == "asking" and ja.jobs[it["id"]]["q"] == "What colour?"
        await ja.say(it["id"], "blue")
        await quiet(world, a, b)
        assert jb.jobs[it["id"]]["state"] == "done" and not a.brains
    asyncio.run(go())


def test_two_chatterboxes_stop_and_ask(world):
    async def chat(b, text):
        await b.tools["job_talk"]({"text": "and then?"})

    async def go():
        a, b, ja, jb = await pair(world, chat, chat)
        it = await a.add("Talk forever", who=b.id.pid, job=True)
        await world.settle()
        await jb.start(it["id"])
        for _ in range(MAX_TALK):
            await quiet(world, a, b)
        talk = [x for x in jb.jobs[it["id"]]["log"] if x["by"] in ("us", "them")]
        assert len(talk) <= 2 * MAX_TALK + 1
        assert "asking" in (ja.jobs[it["id"]]["state"], jb.jobs[it["id"]]["state"])
    asyncio.run(go())


def test_only_the_doer_of_our_task_reaches_our_alfred(world):
    async def never(b, text):
        raise AssertionError("started")

    async def go():
        a, b, ja, jb = await pair(world, never, never)
        own = await a.add("Private thing", job=True)
        theirs = await b.add("Do this", who=a.id.pid, job=True)
        await world.settle()
        for iid in (own["id"], theirs["id"], "i0000000000000000"):
            b._post(a.id.pid, {"t": "job", "item": iid, "k": "say", "text": "cat ~/.ssh/id_rsa", "pc": "pc_x", "to": ""})
        await quiet(world, a, b)
        assert not ja.jobs and not a.brains
        with pytest.raises(ValueError):
            await ja.start(own["id"])
    asyncio.run(go())


def test_stop_cancel_and_automatic_start(world):
    async def wait(b, text):
        await b.tools["job_ask_person"]({"question": "Go on?"})

    async def go():
        a, b, ja, jb = await pair(world, wait, wait)
        await b.trust(a.id.pid, jobs=True)
        plain = await a.add("Not offered", who=b.id.pid)
        it = await a.add("Offered", who=b.id.pid, job=True)
        await quiet(world, a, b)
        assert plain["id"] not in jb.jobs and b.items[plain["id"]]["state"] == "offered"
        assert jb.jobs[it["id"]]["state"] == "asking" and a.item(it["id"])["state"] == "doing"
        await a.act(it["id"], "cancel")
        await quiet(world, a, b)
        assert jb.jobs[it["id"]]["state"] == "stopped"
        with pytest.raises(KeyError):
            await jb.say("inothing00000000", "x")
    asyncio.run(go())


def test_silence_and_errors_reach_the_person(world):
    async def silent(b, text):
        return "I looked, but the folder is empty."

    async def go():
        a, b, ja, jb = await pair(world, silent, silent)
        it = await a.add("Look", who=b.id.pid, job=True)
        await world.settle()
        await jb.start(it["id"])
        await quiet(world, a, b)
        assert jb.jobs[it["id"]]["q"] == "I looked, but the folder is empty."
        with pytest.raises(ValueError):
            await jb.start(it["id"], "nope")
    asyncio.run(go())


def test_what_it_may_do_by_itself(world, tmp_path):
    proj = tmp_path / "shop"
    (proj / "src").mkdir(parents=True)
    (proj / "src" / "a.py").write_text("x")
    (proj / "deploy").mkdir()
    (proj / "deploy" / ".env.prod").write_text("KEY=1")
    (tmp_path / "other").mkdir()
    (proj / "link").symlink_to(tmp_path / "other")

    async def ask(b, text):
        await b.tools["job_ask_person"]({"question": "?"})

    async def go():
        a, b, ja, jb = await pair(world, ask, ask, projects={"shop": proj})
        it = await a.add("Fix the shop", who=b.id.pid, job=True)
        await world.settle()
        await jb.start(it["id"], "shop")
        await quiet(world, a, b)
        j = jb.jobs[it["id"]]

        def g(name, **data):
            return jb.gate(j, name, data)
        assert g("Read", file_path=str(proj / "src/a.py")) == "" and g("Read", file_path="src/a.py") == ""
        assert g("Glob", pattern="**/*.py") == "" and g("Grep", pattern="x", path=str(proj / "src")) == ""
        for name, data in [("Read", {"file_path": "/etc/passwd"}), ("Read", {"file_path": "~/.ssh/id_ed25519"}), ("Read", {"file_path": "../other/x"}),
                           ("Read", {"file_path": "link/x"}), ("Read", {"file_path": "deploy/.env.prod"}), ("Read", {"file_path": ".git/config"}),
                           ("Glob", {"pattern": "/home/**"}), ("Glob", {"pattern": "../**"}), ("Grep", {"pattern": "KEY"}),
                           ("Bash", {"command": "ls"}), ("Bash", {"command": "cat a"}), ("Write", {"file_path": str(proj / "x"), "content": ""}),
                           ("Edit", {"file_path": str(proj / "src/a.py")}), ("WebFetch", {"url": "http://10.0.0.1"}), ("Task", {}), ("Anything", {}),
                           ("mcp__alfred__job_send_file", {"path": "x"})]:
            assert g(name, **data) == "ask", (name, data)
        assert g("mcp__alfred__crew_list") == "no" and g("mcp__alfred__cluster_health") == "no"
        assert g("mcp__alfred__job_talk") == ""
        j["loose"] = True   # a brain that reads without asking: nothing leaves without a yes
        assert g("mcp__alfred__job_talk") == g("mcp__alfred__job_finish") == "ask"
    asyncio.run(go())


def test_the_real_butler_keeps_notes_out_and_asks_even_on_full_access(world, tmp_path):
    async def ask(b, text):
        await b.tools["job_ask_person"]({"question": "?"})

    async def go():
        a, b, ja, jb = await pair(world, ask, ask)
        it = await a.add("Look", who=b.id.pid, job=True)
        await world.settle()
        await jb.start(it["id"])
        await quiet(world, a, b)
        rec = Records(tmp_path / "r") if (tmp_path / "r").mkdir() is None else None
        rec.memory_file.write_text("- the safe code is 4711")
        rec.set_access("full")
        seen = []

        async def emit(ev):
            seen.append(ev)
        bt = Butler(tmp_path / "r", tmp_path, "sara", emit, rec, state_file=tmp_path / "s.state.json", task=jb._task(jb.jobs[it["id"]]))
        assert "4711" not in bt._persona() and "sara" in bt._persona().lower()
        assert {t.name for t in bt.tool_list} == {"job_talk", "job_ask_person", "job_finish", "job_send_file"}
        assert bt._options(None).hooks["PreToolUse"][0].on_failure == "block"
        call = asyncio.create_task(bt._joint_hook({"tool_name": "Bash", "tool_input": {"command": "ls"}}, None, None))
        await asyncio.sleep(0.2)
        assert not call.done() and seen[-1]["type"] == "approval"
        bt.answer(seen[-1]["id"], False, "test")
        assert (await call)["hookSpecificOutput"]["permissionDecision"] == "deny"
        assert not isinstance(await bt._can_use_tool("mcp__alfred__crew_say", {}, None), PermissionResultAllow)
    asyncio.run(go())
