"""Tests for Safety Undo stack (undo.py) and Calendar & Focus (calendar_sync.py)."""
from __future__ import annotations

import asyncio
import json
import os
import stat
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny
from fastapi.testclient import TestClient

from alfredo.brain import Butler
from alfredo.calendar_sync import CalendarHub, parse_ics
from alfredo.records import Records
from alfredo.undo import UndoStack


def test_undo_stack_edit_create_and_protections(tmp_path):
    home = tmp_path / "home"
    work = tmp_path / "work"
    home.mkdir()
    work.mkdir()

    stack = UndoStack(home)
    # 1) Existing file edited -> restored to exact previous bytes
    f = work / "app.py"
    f.write_text("v1 = True\n")
    e1 = stack.snapshot_file(f, "Edit")
    assert e1 is not None and e1["existed"] is True
    assert stat.S_IMODE(os.stat(home / "undo" / "index.json").st_mode) == 0o600
    f.write_text("v2 = broken\n")
    res1 = stack.undo(e1["id"])
    assert f.read_text() == "v1 = True\n"
    assert "Restored app.py" in res1["message"]
    with pytest.raises(ValueError, match="already undone"):
        stack.undo(e1["id"])

    # 2) Newly created file -> removed on undo
    created = work / "new_file.txt"
    e2 = stack.snapshot_file(created, "Write")
    assert e2 is not None and e2["existed"] is False
    created.write_text("hello")
    res2 = stack.undo()  # omits id -> reverts latest active
    assert not created.exists()
    assert "Removed newly created file" in res2["message"]

    # 3) Never snapshots files inside Alfred's own HOME
    secret = home / "desktop.token"
    secret.write_text("alf_secret")
    assert stack.snapshot_file(secret, "Edit") is None

    # 4) Reloads cleanly from disk
    stack2 = UndoStack(home)
    assert len(stack2.listing()) == 2
    assert stack2.latest_active() is None


def test_butler_auto_snapshots_before_edit_and_gates_undo_focus(tmp_path):
    home = tmp_path / "home"
    work = tmp_path / "work"
    home.mkdir()
    work.mkdir()
    target = work / "config.yaml"
    target.write_text("replicas: 2\n")

    async def go():
        rec = Records(home)
        b = Butler(home, work, "amir", lambda _e: asyncio.sleep(0), rec)

        async def approve_next(allow: bool):
            for _ in range(100):
                if b.pending:
                    aid, (_, ev) = next(iter(b.pending.items()))
                    b.answer(aid, allow, "Test")
                    return ev
                await asyncio.sleep(0.01)
            raise AssertionError("no approval prompt")

        # Auto-allowed edit (access="risky") creates a snapshot automatically
        rec.set_access("risky")
        res = await b._can_use_tool("Edit", {"file_path": str(target), "new_string": "replicas: 5"}, None)
        assert isinstance(res, PermissionResultAllow)
        assert len(b.undo.listing()) == 1
        target.write_text("replicas: 5\n")

        # Revert via undo stack restores original content
        b.undo.undo()
        assert target.read_text() == "replicas: 2\n"

        # Under access="ask", undo_last asks; undo_list & calendar_today & focus_mode run freely
        rec.set_access("ask")
        assert isinstance(await b._can_use_tool("mcp__alfred__undo_list", {}, None), PermissionResultAllow)
        assert isinstance(await b._can_use_tool("mcp__alfred__calendar_today", {}, None), PermissionResultAllow)
        assert isinstance(await b._can_use_tool("mcp__alfred__focus_mode", {"minutes": 30}, None), PermissionResultAllow)

        tk = asyncio.create_task(b._can_use_tool("mcp__alfred__undo_last", {}, None))
        await approve_next(False)
        assert isinstance(await tk, PermissionResultDeny)

        # heard_others forces focus_mode to ask
        b.heard_others = True
        tk2 = asyncio.create_task(b._can_use_tool("mcp__alfred__focus_mode", {"minutes": 30}, None))
        await approve_next(False)
        assert isinstance(await tk2, PermissionResultDeny)
        b.heard_others = False

    asyncio.run(go())


def test_ics_parser_rrule_and_calendar_focus(tmp_path):
    now = datetime.now().astimezone()
    in_meeting_start = (now - timedelta(minutes=10)).astimezone(timezone.utc)
    in_meeting_end = (now + timedelta(minutes=20)).astimezone(timezone.utc)
    later_start = (now + timedelta(hours=2)).astimezone(timezone.utc)
    later_end = (now + timedelta(hours=3)).astimezone(timezone.utc)
    fmt = lambda dt: dt.strftime("%Y%m%dT%H%M%SZ")

    ics = "\r\n".join([
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "BEGIN:VEVENT",
        f"DTSTART:{fmt(in_meeting_start)}",
        f"DTEND:{fmt(in_meeting_end)}",
        "SUMMARY:Platform Sync\\, Weekly",
        "LOCATION:Room A",
        "END:VEVENT",
        "BEGIN:VEVENT",
        f"DTSTART:{fmt(later_start)}",
        f"DTEND:{fmt(later_end)}",
        "SUMMARY:Daily Standup",
        "RRULE:FREQ=DAILY;COUNT=3",
        "END:VEVENT",
        "BEGIN:VEVENT",
        f"DTSTART:{fmt(in_meeting_start)}",
        f"DTEND:{fmt(in_meeting_end)}",
        "SUMMARY:Cancelled One",
        "STATUS:CANCELLED",
        "END:VEVENT",
        "END:VCALENDAR",
    ])

    win_s = now - timedelta(hours=1)
    win_e = now + timedelta(days=4)
    evs = parse_ics(ics, win_s, win_e, source="Work")
    titles = [e["title"] for e in evs]
    assert "Platform Sync, Weekly" in titles
    assert titles.count("Daily Standup") == 3
    assert "Cancelled One" not in titles

    async def go():
        hub = CalendarHub(tmp_path)
        feed = hub.add_feed("Work", "https://calendar.google.com/calendar/ical/secret-token-xyz/basic.ics")
        assert "secret-token-xyz" not in feed["url_masked"]
        assert stat.S_IMODE(os.stat(tmp_path / "calendar.json").st_mode) == 0o600

        hub._fetch_ics_sync = lambda _url: ics  # type: ignore[method-assign]
        pub = await hub.public(force=True)
        assert "secret-token-xyz" not in json.dumps(pub)
        assert pub["focus"]["in_meeting"] is True
        assert pub["focus"]["active"] is True
        assert "Platform Sync, Weekly" in pub["focus"]["reason"]
        assert "Calendar:" in hub.brief()

        # Manual focus overrides and clears cleanly
        st = hub.set_focus(45, "Deep work")
        assert st["manual"] is True and st["reason"] == "Deep work"
        st2 = hub.set_focus(clear=True)
        assert st2["manual"] is False

    asyncio.run(go())


def test_undo_and_calendar_http_api(tmp_path, monkeypatch):
    from alfredo import server as srv_mod
    home = tmp_path / "home"
    work = tmp_path / "work"
    home.mkdir()
    work.mkdir()
    stack = UndoStack(home)
    cal = CalendarHub(home)
    cal._fetch_ics_sync = lambda _u: "BEGIN:VCALENDAR\nEND:VCALENDAR"  # type: ignore[method-assign]
    monkeypatch.setattr(srv_mod, "undo_stack", stack)
    monkeypatch.setattr(srv_mod, "calendar_hub", cal)

    headers = {"Authorization": f"Bearer {srv_mod.auth.desktop_token}"}
    client = TestClient(srv_mod.app)

    assert client.get("/api/undo").status_code == 401
    assert client.get("/api/calendar").status_code == 401

    f = work / "note.txt"
    f.write_text("before")
    e = stack.snapshot_file(f, "Edit")
    f.write_text("after")

    assert len(client.get("/api/undo", headers=headers).json()["items"]) == 1
    r = client.post(f"/api/undo/{e['id']}", headers=headers)
    assert r.status_code == 200 and f.read_text() == "before"

    r_add = client.post("/api/calendar/feeds", json={"name": "Personal", "url": "https://example.com/secret.ics"}, headers=headers)
    assert r_add.status_code == 200
    fid = r_add.json()["id"]
    r_foc = client.post("/api/calendar/focus", json={"minutes": 30, "reason": "Coding"}, headers=headers)
    assert r_foc.status_code == 200 and r_foc.json()["manual"] is True
    # /api/events exposes active Focus state (used by Android for quiet notifications)
    r_ev = client.get("/api/events?since=999999999&wait=0", headers=headers)
    assert r_ev.status_code == 200 and r_ev.json()["focus"]["active"] is True
    # Focus suppresses non-urgent Web Push (iOS) while letting approvals & bad alerts through
    pushed: list[dict] = []
    monkeypatch.setattr(srv_mod.push, "notify", lambda ev, skip: pushed.append(ev))
    srv_mod._push_quietly({"type": "turn_end", "text": "done"}, set())
    srv_mod._push_quietly({"type": "alert", "level": "warn", "text": "minor"}, set())
    assert pushed == []
    srv_mod._push_quietly({"type": "approval", "title": "Run"}, set())
    srv_mod._push_quietly({"type": "alert", "level": "bad", "text": "node down"}, set())
    assert len(pushed) == 2
    assert client.post(f"/api/calendar/feeds/{fid}/delete", headers=headers).status_code == 200
