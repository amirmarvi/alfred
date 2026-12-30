"""A restart, a crash or a Claude that dies must not lose or hang a conversation."""
import asyncio
import json
import sys
import time
from pathlib import Path

import pytest
from claude_agent_sdk import AssistantMessage, ResultMessage, StreamEvent, SystemMessage, TextBlock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from alfredo import brain  # noqa: E402
from alfredo.brain import Butler  # noqa: E402
from alfredo.records import Records  # noqa: E402


def done(sid="s1"):
    return ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=False, num_turns=1, session_id=sid, total_cost_usd=0, usage={})


class Claude:
    """`plan` has one entry per request, across processes: what happens to it."""

    def __init__(self, plan, asked):
        self.plan, self.asked = plan, asked

    async def query(self, prompt): self.asked.append(prompt)
    async def disconnect(self): pass

    async def receive_response(self):
        how = self.plan.pop(0) if self.plan else "answer"
        yield SystemMessage(subtype="init", data={"session_id": "s1"})
        if how == "dead":
            raise RuntimeError("Command failed with exit code 143")
        if how in ("begins, dies", "begins, hangs", "begins, ends"):
            yield StreamEvent(uuid="u", session_id="s1", event={"type": "message_start"}, parent_tool_use_id=None)
            if how == "begins, hangs":
                await asyncio.sleep(999)
            if how == "begins, ends":
                return
            raise RuntimeError("Command failed with exit code 143")
        yield AssistantMessage(content=[TextBlock(text="All done")], model="m")
        yield done()


@pytest.fixture
def make(tmp_path, monkeypatch):
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir(); work.mkdir()

    def go(plan):
        async def broadcast(ev): b.sent.append(ev)
        b = Butler(home, work, "tester", broadcast, Records(home))
        b.sent, b.asked = [], []

        async def connect(quiet=True): b.client = Claude(plan, b.asked)
        monkeypatch.setattr(b, "_connect", connect)
        return b
    return go


async def until(what, secs=5):
    end = time.monotonic() + secs
    while not what():
        assert time.monotonic() < end, "never happened"
        await asyncio.sleep(.01)


def kinds(b, k): return [e for e in b.sent if e["type"] == k]


def test_a_restart_carries_on_with_the_request_and_the_ones_waiting(make):
    async def go():
        a = make(["begins, hangs"])
        await a.start()
        await a.say("deploy the shop", None, mid="m1")
        await until(lambda: a.progress and a.progress["phase"] == "thinking")
        await a.say("and tell Lena", None, mid="m2")
        assert kinds(a, "queued")[0]["mid"] == "m2" and a.snapshot()["waiting"][0]["text"] == "and tell Lena"
        a.close_soon()
        await a.stop()
        assert not kinds(a, "error")
        b = make([])
        await b.start()
        await until(lambda: len(kinds(b, "turn_end")) == 2)
        assert "never do such a step twice" in b.asked[0] and "deploy the shop" in b.asked[0] and b.asked[1].endswith("and tell Lena")
        assert kinds(b, "resumed")[0]["on"] and [e["text"] for e in kinds(b, "user")] == ["and tell Lena"]  # the first one was on screen already
        await b.stop()
        c = make([])
        await c.start(); await asyncio.sleep(.05)
        assert not c.asked and not c.waiting and not c.inflight
        await c.stop()
    asyncio.run(go())


def test_a_power_cut_is_the_same_but_never_loops_and_old_work_waits_for_a_word(make):
    async def go():
        a = make(["begins, hangs"])
        await a.start(); await a.say("clean up", None)
        await until(lambda: a.progress and a.progress["phase"] == "thinking")
        kept = a.state_file.read_text()  # what the disk has at the moment the power goes
        await a.stop(); a.state_file.write_text(kept)
        b = make(["begins, hangs"])
        await b.start(); await until(lambda: b.asked and b.inflight)
        again = b.state_file.read_text(); await b.stop(); b.state_file.write_text(again)
        c = make([]); await c.start(); await asyncio.sleep(.05)
        assert not c.asked and kinds(c, "resumed") == [{"type": "resumed", "on": False}]
        await c.stop()
        old = json.loads(kept); old["inflight"]["at"] -= 3 * 3600; c.state_file.write_text(json.dumps(old))
        d = make([]); await d.start(); await asyncio.sleep(.05)
        assert not d.asked and kinds(d, "resumed")[0]["on"] is False
        await d.stop()
    asyncio.run(go())


@pytest.mark.parametrize("how,told", [("dead", False), ("begins, dies", True), ("begins, ends", True)])
def test_claude_dying_is_mended_once_without_a_word_from_the_person(make, how, told):
    async def go():
        a = make([how])
        await a.start(); await a.say("what's up", None)
        await until(lambda: kinds(a, "turn_end"))
        assert kinds(a, "turn_end")[0]["text"] == "All done" and not kinds(a, "error")
        assert len(a.asked) == 2 and ("never do such a step twice" in a.asked[1]) is told
        a2 = a.asked[:]; await a.say("next", None); await until(lambda: len(kinds(a, "turn_end")) == 2)
        assert len(a.asked) == len(a2) + 1
        await a.stop()
    asyncio.run(go())


def test_twice_dead_is_said_and_the_next_request_still_works(make):
    async def go():
        a = make(["dead", "dead"])
        await a.start(); await a.say("one", None); await until(lambda: kinds(a, "turn_end"))
        assert len(kinds(a, "error")) == 1
        await a.say("two", None); await until(lambda: len(kinds(a, "turn_end")) == 2)
        assert kinds(a, "turn_end")[1]["text"] == "All done"
        await a.stop()
    asyncio.run(go())


def test_a_silent_claude_is_started_again_but_never_while_a_step_runs(make, monkeypatch):
    monkeypatch.setattr(brain, "QUIET_MAX", 1)

    async def go():
        a = make(["begins, hangs"])
        await a.start(); await a.say("hello", None)
        await until(lambda: a.progress and a.progress["phase"] == "thinking")
        await a._progress("running", "Run: a long build")
        await asyncio.sleep(6)
        assert len(a.asked) == 1
        await a._progress("thinking", "Thinking")
        await until(lambda: kinds(a, "turn_end"), 8)
        assert kinds(a, "turn_end")[0]["text"] == "All done"
        await a.stop()
    asyncio.run(go())


def test_the_same_message_twice_is_one_and_a_new_conversation_forgets_the_cut_one(make):
    async def go():
        a = make([])
        await a.start(); await a.say("hi", None, mid="x"); await a.say("hi", None, mid="x")
        await until(lambda: kinds(a, "turn_end")); await asyncio.sleep(.05)
        assert len(a.asked) == 1 and kinds(a, "user")[0]["mid"] == "x"
        await a.stop()
        b = make(["begins, hangs"])
        await b.start(); await b.say("hi", None, mid="x"); await b.say("long one", None, mid="y")
        await until(lambda: b.inflight); assert b.asked == b.asked[:1]
        await b.reset(); await asyncio.sleep(.05)
        assert not b.inflight and len(b.asked) == 1 and not kinds(b, "resumed")
        await b.stop()
    asyncio.run(go())
