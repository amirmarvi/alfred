"""Smart Team Rituals: Rich Presence + Focus-aware On-Call/nudges, Auto Daily Standup, and Quorum + Persisted Two-Keys."""
import asyncio
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_crew import World, meet  # noqa: E402
from test_crewkit import given, pair, quiet, silent, told, with_kit  # noqa: E402
from alfredo.brain import Butler  # noqa: E402
from alfredo.crewkit import Kit  # noqa: E402
from alfredo.records import Records  # noqa: E402


@pytest.fixture
def w(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


def test_rich_presence_sync_and_focus_aware_on_call_and_nudge_routing(w):
    async def go():
        a, b, ka, kb = await pair(w)
        c = w.make("reza", 3)
        kc = with_kit(c)
        await meet(w, a, c)
        await w.settle()

        # Set up on-call rota: Sara -> Reza -> Amir
        await ka.change({"duty": True, "duty_skip_focus": True, "rota": [b.id.pid, c.id.pid, a.id.pid], "minutes": 5})
        await w.settle()
        await kb.agree_duty(a.id.pid, True)
        await kc.agree_duty(a.id.pid, True)
        await w.settle()

        # Anchor 'since' so Sara is at index 0
        ka.set["since"] = time.time() - 60
        assert ka._order()[0] == b.id.pid

        # Sara enters a meeting -> synced via card to Amir -> Reza moves ahead of Sara
        await b.set_presence("meeting", "Client architecture review", minutes=60)
        await w.settle()
        b_view = next(p for p in a.view()["people"] if p["pid"] == b.id.pid)
        assert b_view["presence"]["mode"] == "meeting"
        assert b_view["presence"]["note"] == "Client architecture review"
        assert ka._order()[0] == c.id.pid and ka._order()[-1] == b.id.pid

        # Even if EVERYONE is busy, rota is never empty (fail-safe)
        await c.set_presence("focus", "Deep work", minutes=60)
        await a.set_presence("dnd", "Quiet time", minutes=60)
        await w.settle()
        assert len(ka._order()) == 3 and ka._order()[0] == b.id.pid

        # Smart nudge deferral: Sara is in meeting, due is 45 min away (> 15 min) -> nudge deferred
        now = time.time()
        due = now + 2700  # 45 min from now (within pre-deadline window if created earlier)
        iid = await given(w, a, b, "Finish metrics PR", due=due)
        a.items[iid]["created"] = now - 20000  # 1/4 window = 7200s, so normally would nudge now
        await ka._follow_up(now)
        await w.settle()
        assert not told(b, "nudge")  # deferred while Sara is in a meeting!

        # Once Sara becomes available, nudge fires cleanly
        await b.set_presence("available")
        await w.settle()
        await ka._follow_up(now + 10)
        await w.settle()
        assert len(told(b, "nudge")) == 1

    asyncio.run(go())


def test_auto_daily_standup_compose_schedule_and_once_per_day(w):
    async def go():
        a, b, ka, kb = await pair(w)
        rm = await a.make_room("daily", [b.id.pid], topic="Daily standups")
        await w.settle()

        # Seed Amir's tasks: 1 done, 1 doing, 1 blocked
        i_done = await a.add("Fix TLS renewal")
        await a.act(i_done["id"], "done")
        i_doing = await a.add("Build Crew Rituals")
        await a.act(i_doing["id"], "start")
        i_blk = await a.add("Deploy staging")
        ka.follow[i_blk["id"]] = {"how": "blocked", "text": "waiting for DNS"}

        summary = ka.compose_standup()
        assert "Fix TLS renewal" in summary
        assert "Build Crew Rituals" in summary
        assert "Deploy staging" in summary and "waiting for DNS" in summary

        # Configure auto standup for Mon-Fri at 09:30 local
        await ka.change({"standup": True, "standup_room": rm["id"], "standup_at": "09:30",
                         "standup_days": ["mon", "tue", "wed", "thu", "fri"]})

        # Tuesday 2026-12-29 09:45 local time -> triggers standup
        tue_0945 = time.mktime((2026, 12, 29, 9, 45, 0, 0, 0, -1))
        await ka._standup_tick(tue_0945)
        await w.settle()
        msgs_b = b.room_messages(rm["id"])
        assert len(msgs_b) == 1 and "Daily Standup" in msgs_b[0]["text"] and "Build Crew Rituals" in msgs_b[0]["text"]

        # Running tick again the same day does NOT duplicate
        await ka._standup_tick(tue_0945 + 300)
        await w.settle()
        assert len(b.room_messages(rm["id"])) == 1

        # Sunday 2027-01-03 09:45 local time -> skipped (not in standup_days)
        sun_0945 = time.mktime((2027, 1, 3, 9, 45, 0, 0, 0, -1))
        await ka._standup_tick(sun_0945)
        await w.settle()
        assert len(b.room_messages(rm["id"])) == 1

    asyncio.run(go())


def test_quorum_two_keys_m_of_n_and_persisted_incoming_keys(w):
    async def go():
        a, b, ka, kb = await pair(w)
        c, d = w.make("reza", 3), w.make("mina", 4)
        kc, kd = with_kit(c), with_kit(d)
        await meet(w, a, c)
        await meet(w, a, d)
        await w.settle()

        # Configure 2-of-3 quorum across Sara, Reza, Mina
        await ka.change({"keys": True, "keys_with": [b.id.pid, c.id.pid, d.id.pid], "keys_scope": "high", "keys_quorum": 2})
        assert ka.set["keys_quorum"] == 2

        # Launch a dangerous action needing 2-of-3 keys
        req = asyncio.create_task(ka.second_key("Delete prod", "kubectl delete ns prod", "prod"))
        for _ in range(50):
            await asyncio.sleep(0.01)
            if ka.keys:
                break
        await w.settle()

        kid = next(iter(ka.keys))
        assert kb.keys[kid]["need"] == 2 and kc.keys[kid]["need"] == 2 and kd.keys[kid]["need"] == 2

        # Simulate Sara's Alfred restarting while the incoming key request is pending!
        kb_reloaded = Kit(b.home, b, lambda *args: None, lambda: {}, lambda: "claude")
        b.kit = kb_reloaded
        assert kid in kb_reloaded.keys and kb_reloaded.keys[kid]["title"] == "Delete prod"

        # 1st vote: Mina says NO -> still 2 teammates left (Sara, Reza), so quorum stays alive
        await kd.turn_key(kid, False)
        await w.settle()
        assert not req.done()

        # 2nd vote: Sara (after restart!) says YES -> 1 of 2, still waiting
        await kb_reloaded.turn_key(kid, True)
        await w.settle()
        assert not req.done() and len(ka.keys[kid]["yes_by"]) == 1

        # 3rd vote: Reza says YES -> 2 of 2 reached -> ALLOWED!
        await kc.turn_key(kid, True)
        await w.settle()
        ok, who_txt = await asyncio.wait_for(req, 5)
        assert ok is True and "Sara" in who_txt and "Reza" in who_txt

        # Now test early-reject when quorum becomes impossible (2 of 3 say NO)
        req2 = asyncio.create_task(ka.second_key("Drop DB", "kubectl delete pvc pgdata", "prod"))
        for _ in range(50):
            await asyncio.sleep(0.01)
            if ka.keys:
                break
        await w.settle()
        kid2 = next(iter(ka.keys))
        await kb_reloaded.turn_key(kid2, False)
        await w.settle()
        assert not req2.done()
        await kd.turn_key(kid2, False)
        await w.settle()
        ok2, why2 = await asyncio.wait_for(req2, 5)
        assert ok2 is False and "said no" in why2
        # Reza's pending key was automatically cancelled via keydone
        assert kid2 not in kc.keys

    asyncio.run(go())


def test_rituals_voice_tools_and_http_api(w, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from alfredo import server as srv

    async def setup():
        a, b, ka, kb = await pair(w)
        rm = await a.make_room("daily", [b.id.pid])
        await w.settle()
        return a, b, ka, rm["id"]

    a, b, ka, rid = asyncio.run(setup())

    # Voice tools: presence + standup
    async def voice_flow():
        async def emit(_ev):
            pass
        home = tmp_path / "bt_home"
        home.mkdir()
        bt = Butler(home, tmp_path, "amir", emit, Records(home))
        bt.crew = a
        tools = {t.name: t.handler for t in bt.tool_list}

        r1 = await tools["crew_together"]({"do": "presence", "how": "focus", "text": "Shipping v2"})
        assert "focus" in r1["content"][0]["text"].lower()
        assert a.my_presence()["mode"] == "focus"

        r2 = await tools["crew_together"]({"do": "standup", "text": "#daily"})
        assert "#daily" in r2["content"][0]["text"]
        assert any("Daily Standup" in m["text"] for m in a.room_messages(rid))

    asyncio.run(voice_flow())

    # FastAPI endpoints
    monkeypatch.setattr(srv, "crew", a)
    monkeypatch.setattr(srv, "kit", ka)
    monkeypatch.setattr(srv, "_device", lambda request, peer=False: {"id": "dev1", "name": "test"})
    client = TestClient(srv.app)

    pr = client.post("/api/crew/presence", json={"mode": "away", "note": "Lunch", "minutes": 30})
    assert pr.status_code == 200 and pr.json()["mode"] == "away" and pr.json()["note"] == "Lunch"

    prev = client.post("/api/crew/kit/standup_preview", json={})
    assert prev.status_code == 200 and "Daily Standup" in prev.json()["got"]["text"]

    posted = client.post("/api/crew/kit/standup_post", json={"room": rid, "text": "Custom standup update"})
    assert posted.status_code == 200 and posted.json()["got"]["text"] == "Custom standup update"
