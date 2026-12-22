"""Reminders: when they ring, how they repeat, and how two computers keep one list without Claude."""
import asyncio
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from alfredo import peers as peers_mod  # noqa: E402
from alfredo.auth import Auth  # noqa: E402
from alfredo.peers import Peers  # noqa: E402
from alfredo.reminders import (  # noqa: E402
    Reminders, clean_repeat, describe_repeat, last_at_or_before, merge, next_after, parse_when,
)

TZ = "Asia/Tehran"
Z = ZoneInfo(TZ)


def t(*a) -> float:
    return datetime(*a, tzinfo=Z).timestamp()


def rem(at, repeat=None, **kw):
    return {"id": "rtest01", "text": "x", "at": at, "tz": TZ, "repeat": clean_repeat(repeat), "snooze": None,
            "done": False, "paused": False, "deleted": False, "acked": None, "fired": None,
            "origin": {"id": "pc_a", "name": "a"}, "created": 0, "updated": 1, "by": "pc_a", **kw}


# ---- when ----
def test_parse_when_forms():
    now = t(2026, 12, 21, 18, 0)
    assert parse_when("21:00", TZ, now) == t(2026, 12, 21, 21, 0)
    assert parse_when("09:00", TZ, now) == t(2026, 12, 22, 9, 0)  # past today: tomorrow
    assert parse_when("2026-12-25T08:30", TZ, now) == t(2026, 12, 25, 8, 30)
    assert parse_when("2026-12-25T05:00Z", TZ, now) == t(2026, 12, 25, 8, 30)
    assert parse_when({"in_minutes": 20}, TZ, now) == now + 1200
    with pytest.raises(ValueError):
        parse_when("next tuesday-ish", TZ, now)


def test_one_off():
    r = rem(t(2026, 12, 21, 21, 0))
    assert last_at_or_before(r, t(2026, 12, 21, 20, 59)) is None
    assert last_at_or_before(r, t(2026, 12, 21, 21, 0)) == r["at"]
    assert next_after(r, t(2026, 12, 21, 20, 0)) == r["at"]
    assert next_after(r, t(2026, 12, 21, 22, 0)) is None


def test_daily_weekly_monthly_hourly():
    d = rem(t(2026, 12, 21, 8, 0), "daily")
    assert next_after(d, t(2026, 12, 23, 9, 0)) == t(2026, 12, 24, 8, 0)
    assert last_at_or_before(d, t(2026, 12, 23, 9, 0)) == t(2026, 12, 23, 8, 0)
    w = rem(t(2026, 12, 21, 8, 0), {"every": "week", "n": 2})
    assert next_after(w, t(2026, 12, 21, 9, 0)) == t(2027, 1, 4, 8, 0)
    m = rem(t(2026, 1, 31, 10, 0), {"every": "month"})
    assert next_after(m, t(2026, 2, 1, 0, 0)) == t(2026, 2, 28, 10, 0)  # short month: last day
    assert next_after(m, t(2026, 3, 1, 0, 0)) == t(2026, 3, 31, 10, 0)
    h = rem(t(2026, 12, 21, 8, 0), {"every": "hour", "n": 3})
    assert next_after(h, t(2026, 12, 21, 12, 0)) == t(2026, 12, 21, 14, 0)


def test_weekdays_and_until():
    r = rem(t(2026, 12, 21, 9, 0), {"every": "weekdays"})  # Monday
    assert r["repeat"]["days"] == ["mon", "tue", "wed", "thu", "fri"]
    assert describe_repeat(r["repeat"]) == "weekdays"
    assert next_after(r, t(2026, 12, 25, 10, 0)) == t(2026, 12, 28, 9, 0)  # Fri after 9 -> Mon
    assert last_at_or_before(r, t(2026, 12, 27, 12, 0)) == t(2026, 12, 25, 9, 0)  # Sunday -> Friday
    u = rem(t(2026, 12, 21, 9, 0), {"every": "day", "until": t(2026, 12, 23, 23, 0)})
    assert next_after(u, t(2026, 12, 23, 10, 0)) is None
    assert last_at_or_before(u, t(2026, 12, 30, 10, 0)) == t(2026, 12, 23, 9, 0)


def test_bad_repeat_refused():
    with pytest.raises(ValueError):
        clean_repeat({"every": "fortnight"})


# ---- ringing ----
@pytest.fixture
def store(tmp_path):
    rung = []

    async def ring(r, occ, late):
        rung.append((r["id"], occ, late))

    s = Reminders(tmp_path, ring)
    s.tz = TZ
    s.synced.set()
    return s, rung


def test_rings_once_then_done(store):
    s, rung = store
    r = asyncio.run(s.add("call mom", t(2026, 12, 21, 21, 0)))
    asyncio.run(s.tick(t(2026, 12, 21, 20, 59)))
    assert rung == []
    asyncio.run(s.tick(t(2026, 12, 21, 21, 0, 5)))
    asyncio.run(s.tick(t(2026, 12, 21, 21, 1)))
    assert len(rung) == 1
    assert s.public(s.items[r["id"]], t(2026, 12, 21, 21, 1))["state"] == "ringing"
    asyncio.run(s.done(r["id"]))
    assert s.public(s.items[r["id"]])["state"] == "done"


def test_snooze_rings_again(store):
    s, rung = store
    r = asyncio.run(s.add("stretch", t(2026, 12, 21, 21, 0)))
    asyncio.run(s.tick(t(2026, 12, 21, 21, 0, 5)))
    s.items[r["id"]]["snooze"] = t(2026, 12, 21, 21, 10)
    asyncio.run(s.tick(t(2026, 12, 21, 21, 5)))
    asyncio.run(s.tick(t(2026, 12, 21, 21, 10, 3)))
    assert [x[1] for x in rung] == [t(2026, 12, 21, 21, 0), t(2026, 12, 21, 21, 10)]


def test_missed_one_off_still_rings_but_waits_for_sync(store):
    s, rung = store
    s.synced.clear()
    asyncio.run(s.add("pay rent", t(2026, 12, 21, 9, 0)))
    asyncio.run(s.tick(t(2026, 12, 21, 15, 0)))
    assert rung == []  # late, and the other computers haven't been asked yet
    s.synced.set()
    asyncio.run(s.tick(t(2026, 12, 21, 15, 0)))
    assert len(rung) == 1 and rung[0][2] == 6 * 3600


def test_repeating_too_late_is_skipped_quietly(store):
    s, rung = store
    r = asyncio.run(s.add("water", t(2026, 12, 21, 8, 0), "hourly"))
    s.items[r["id"]]["fired"] = t(2026, 12, 21, 8, 0)
    asyncio.run(s.tick(t(2026, 12, 21, 10, 30)))  # 30 min late: rings
    assert len(rung) == 1
    s.items[r["id"]]["fired"] = t(2026, 12, 20, 8, 0)
    rung.clear()
    asyncio.run(s.tick(t(2026, 12, 21, 23, 0, 0)))  # on time again
    assert len(rung) == 1


def test_paused_and_deleted_never_ring(store):
    s, rung = store
    a = asyncio.run(s.add("a", t(2026, 12, 21, 9, 0)))
    b = asyncio.run(s.add("b", t(2026, 12, 21, 9, 0)))
    asyncio.run(s.update(a["id"], {"paused": True}))
    asyncio.run(s.delete(b["id"]))
    asyncio.run(s.tick(t(2026, 12, 21, 9, 0, 30)))
    assert rung == [] and [x["text"] for x in s.listing()] == ["a"]


# ---- merging ----
def test_merge_newer_wins_and_rings_take_the_max():
    a = rem(1, updated=10, fired=100.0, text="old")
    b = rem(1, updated=20, fired=50.0, text="new")
    out, changed = merge({"rtest01": a}, {"rtest01": b})
    assert changed and out["rtest01"]["text"] == "new" and out["rtest01"]["fired"] == 100.0
    out2, changed2 = merge(out, {"rtest01": a})
    assert out2["rtest01"]["text"] == "new"


def test_merge_ignores_junk():
    out, changed = merge({}, {"bad id!": rem(1), "rtest01": {"id": "rtest01"}, "rx": "nope"})
    assert out == {} and not changed


# ---- two computers ----
class Net:
    """Stands in for HTTP between two cores: routes _post(url, path, body, token) to the right one."""

    def __init__(self):
        self.cores = {}

    def post(self, url, path, body, token=None):
        auth, peers, rem = self.cores[url]
        if path == "/api/peers/accept":
            return peers.accept(body, "10.0.0.9")
        dev = auth.check(token)
        assert dev and dev["kind"] == "computer"
        if path == "/api/reminders/sync":
            assert body["from"]["id"] == dev["peer"]
            asyncio.run(rem.take(body))  # runs in a worker thread: its own loop
            return rem.wire()
        if path == "/api/peers/forget":
            asyncio.run(peers.forget(dev["peer"], tell=False))
            return {"ok": True}
        raise AssertionError(path)


def make(tmp_path, name, net, url):
    home = tmp_path / name
    home.mkdir()
    auth = Auth(home)

    async def ring(*_):
        pass

    rem = Reminders(home, ring)
    rem.me["name"] = name
    p = Peers(home, rem, auth, 47900, lambda: [url])
    net.cores[url] = (auth, p, rem)
    return auth, p, rem


def test_two_computers_link_and_sync(tmp_path, monkeypatch):
    net = Net()
    monkeypatch.setattr(peers_mod, "_post", net.post)
    a_auth, a, a_rem = make(tmp_path, "mac", net, "http://mac:47900")
    b_auth, b, b_rem = make(tmp_path, "linux", net, "http://linux:47900")

    code = b_auth.new_code("computer")
    assert not a_auth.redeem("123456", "x")  # phone codes and computer codes are separate
    asyncio.run(a.link("linux", code))
    assert list(a.items) == [b_rem.me["id"]] and list(b.items) == [a_rem.me["id"]]
    assert b.items[a_rem.me["id"]]["urls"][0] == "http://10.0.0.9:47900"  # learned from the call
    # a code works once
    with pytest.raises(Exception):
        asyncio.run(a.link("linux", code))

    r = asyncio.run(a_rem.add("text Morris", "2026-12-21T21:00"))
    asyncio.run(a.sync_all())
    assert b_rem.get(r["id"])["text"] == "text Morris"

    asyncio.run(b_rem.snooze(r["id"], 15))  # changed on the other computer
    b_rem.items[r["id"]]["fired"] = 123.0
    asyncio.run(a.sync_all())
    assert a_rem.get(r["id"])["snooze"] == b_rem.get(r["id"])["snooze"]
    assert a_rem.get(r["id"])["fired"] == 123.0

    asyncio.run(b_rem.delete(r["id"]))
    asyncio.run(a.sync_all())
    with pytest.raises(KeyError):
        a_rem.get(r["id"])

    asyncio.run(a.forget(b_rem.me["id"]))
    assert a.items == {} and b.items == {}
    assert not [d for d in b_auth.devices.values() if d["kind"] == "computer"]


def test_computer_keys_dont_open_alfred(tmp_path, monkeypatch):
    """A linked computer's key works only on the sync door."""
    import importlib
    monkeypatch.setenv("ALFREDO_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ALFREDO_WORKDIR", str(tmp_path))
    server = importlib.import_module("alfredo.server")
    server = importlib.reload(server)
    from fastapi.testclient import TestClient
    key = server.auth.issue("computer", "linux", peer="pc_other")
    phone = server.auth.issue("phone", "phone")
    c = TestClient(server.app)
    h = {"Authorization": f"Bearer {key}"}
    assert c.get("/api/memory", headers=h).status_code == 403
    assert c.post("/api/say", json={"text": "rm -rf"}, headers=h).status_code == 403
    assert c.post("/api/reminders/sync", json={"from": {"id": "pc_other"}, "items": {}}, headers=h).status_code == 200
    assert c.post("/api/reminders/sync", json={"from": {"id": "pc_liar"}, "items": {}}, headers=h).status_code == 403
    p = {"Authorization": f"Bearer {phone}"}
    assert c.post("/api/reminders/sync", json={"from": {"id": "pc_other"}, "items": {}}, headers=p).status_code == 403
    made = c.post("/api/reminders", json={"text": "tea", "at": {"in_minutes": 5}}, headers=p)
    assert made.status_code == 200 and made.json()["state"] == "waiting"
    rid = made.json()["id"]
    assert c.post(f"/api/reminders/{rid}/snooze", json={"minutes": 10}, headers=p).status_code == 200
    assert c.post(f"/api/reminders/{rid}/done", headers=p).json()["state"] == "done"
    assert c.post("/api/reminders/nope123/delete", headers=p).status_code == 404
    assert c.post("/api/reminders", json={"text": "", "at": "21:00"}, headers=p).status_code == 400


# ---- Alfred's own tools ----
def test_alfreds_reminder_tools(tmp_path):
    from alfredo.brain import Butler
    from alfredo.records import Records
    from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny

    async def bc(ev):
        pass

    home = tmp_path / "h"; home.mkdir()
    rec = Records(home); rec.set_access("ask")
    b = Butler(home, tmp_path, "tester", bc, rec)

    async def ring(*_):
        pass
    b.reminders = Reminders(home, ring)
    tools = {t.name: t.handler for t in b.tool_list}

    async def go():
        out = await tools["reminder_add"]({"text": "call Morris", "in_minutes": 30})
        assert "Set." in out["content"][0]["text"]
        rid = next(iter(b.reminders.items))
        out = await tools["reminder_change"]({"id": rid, "at": "2030-01-01T09:00", "repeat": {"every": "weekdays", "until": "2030-02-01T00:00"}})
        assert "weekdays until 2030-02-01" in out["content"][0]["text"], out
        out = await tools["reminders_list"]({})
        assert "Now:" in out["content"][0]["text"] and rid in out["content"][0]["text"]
        assert (await tools["reminder_change"]({"id": "nope"}))["is_error"]
        assert "Deleted" in (await tools["reminder_delete"]({"id": rid}))["content"][0]["text"]
        assert (await tools["reminder_add"]({"text": "x", "at": "whenever"}))["is_error"]
        # the gate: reminder tools never ask, but a scheduled rule may only look
        assert isinstance(await b._can_use_tool("mcp__alfred__reminder_add", {"text": "x"}, None), PermissionResultAllow)
        b.rule = {"name": "r", "at": "08:00"}
        assert isinstance(await b._can_use_tool("mcp__alfred__reminders_list", {}, None), PermissionResultAllow)
        assert isinstance(await b._can_use_tool("mcp__alfred__reminder_delete", {"id": "x"}, None), PermissionResultDeny)
    asyncio.run(go())


# ---- where it rings ----
def test_where_cleaning_and_names(store):
    from alfredo.reminders import clean_where
    s, _ = store
    s.me = {"id": "pc_mac000", "name": "AmirMarvis-MacBook-Pro"}
    s.known = lambda: [{"id": "pc_linux0", "name": "office-linux"}]
    assert clean_where(None) is None and clean_where("all") is None and clean_where(["phone", "all"]) is None
    assert clean_where(["phone", "phone", "bogus", "pc_linux0"]) == ["phone", "pc_linux0"]
    with pytest.raises(ValueError):
        clean_where(["bogus"])
    assert s.resolve_where("phone and the Mac") == ["phone", "pc_mac000"]
    assert s.resolve_where(["Linux"]) == ["pc_linux0"]
    assert s.resolve_where(["here"]) == ["pc_mac000"]
    assert s.resolve_where("everywhere") is None
    with pytest.raises(ValueError):
        s.resolve_where(["the toaster"])
    assert s.where_label(["phone", "pc_linux0"]) == "phone, office-linux"


def test_only_the_chosen_computer_rings_and_marks_it(store):
    s, rung = store
    s.me = {"id": "pc_mac000", "name": "mac"}
    other = asyncio.run(s.add("office only", t(2026, 12, 21, 9, 0), where=["pc_linux0"]))
    mine = asyncio.run(s.add("mac only", t(2026, 12, 21, 9, 0), where=["pc_mac000"]))
    phone = asyncio.run(s.add("phone only", t(2026, 12, 21, 9, 0), where=["phone"]))
    asyncio.run(s.tick(t(2026, 12, 21, 9, 0, 20)))
    assert sorted(x[0] for x in rung) == sorted([mine["id"], phone["id"]])  # every core relays phone rings
    assert s.items[other["id"]]["fired"] is None  # left for the office computer, so sync won't silence it there


def test_ring_event_says_where_it_sounds(tmp_path):
    from alfredo.brain import Butler
    from alfredo.records import Records
    events = []

    async def bc(ev):
        events.append(ev)
    home = tmp_path / "h"; home.mkdir()
    b = Butler(home, tmp_path, "tester", bc, Records(home))

    async def ring(*_):
        pass
    b.reminders = Reminders(home, ring)
    r = asyncio.run(b.reminders.add("tea", t(2026, 12, 21, 9, 0), where=["phone"]))
    asyncio.run(b.ring(b.reminders.public(r), r["at"], 0))
    ev = events[-1]
    assert ev["type"] == "reminder" and ev["phone"] is True and ev["here"] is False
