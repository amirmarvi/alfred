"""Tests for Unified Night Shift Queue, Morning Newspaper, and One-Tap Workspace Modes."""
from __future__ import annotations

import asyncio
import datetime
from pathlib import Path

import pytest
from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny

from alfredo import desktop
from alfredo.brain import NIGHT_SHIFT, Butler, is_read_only_command
from alfredo.nightshift import NightShift, NightShiftError
from alfredo.records import Records


def test_nightshift_queue_safety_execution_and_morning_newspaper(tmp_path):
    events = []
    alerts = []

    async def cast(ev):
        events.append(ev)

    async def alert(lvl, msg, kind="watch"):
        alerts.append((lvl, msg, kind))

    async def turn(persona, prompt, folder, gate, label, limit=1200):
        assert gate("Bash", {"command": "rm -rf /"}) == "no"
        return "## Overnight Plan\n- Step 1: Ship cleanly."

    ns = NightShift(
        tmp_path, "Amir", cast,
        turn=turn, is_readonly_cmd=is_read_only_command,
    )
    ns.alert = alert

    async def go():
        # Destructive shell commands are rejected from Night Shift queue
        with pytest.raises(NightShiftError, match="read-only"):
            await ns.enqueue("command", "Dangerous", "rm -rf /tmp/x")

        # Enqueue a draft + a read-only diagnostic command
        j1 = await ns.enqueue("draft", "Architecture review", "Review auth layer")
        j2 = await ns.enqueue("command", "System check", "uname -s")
        assert len(ns.view()["queue"]) == 2

        # Run via tick() during night window (3 AM)
        await ns.tick(now=datetime.datetime(2026, 12, 31, 3, 0), busy=False)
        v = ns.view()
        assert len(v["queue"]) == 0 and len(v["history"]) == 2
        by_id = {h["id"]: h for h in v["history"]}
        assert by_id[j1["id"]]["state"] == "done" and "Overnight Plan" in by_id[j1["id"]]["result"]
        assert by_id[j2["id"]]["state"] == "done" and "Exit 0" in by_id[j2["id"]]["result"]

        # Morning Newspaper at 8 AM includes overnight results and fires morning alert once
        np = ns.newspaper()
        assert len(np["night_shift"]) == 2
        await ns.tick(now=datetime.datetime(2026, 12, 31, 8, 5), busy=False)
        assert any("Morning Newspaper" in msg for _, msg, _ in alerts)

    asyncio.run(go())


def test_workspace_modes_and_brain_tool_gates(tmp_path, monkeypatch):
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    events = []
    focus_calls = []
    sys_calls = []
    app_calls = []

    async def cast(ev):
        events.append(ev)

    async def focus(m, reason, clear):
        focus_calls.append((m, reason, clear))

    async def fake_sys(act, **kw):
        sys_calls.append((act, kw))
        return "ok"

    async def fake_app(act, target="", **kw):
        app_calls.append((act, target))
        return "ok"

    monkeypatch.setattr(desktop, "system_action", fake_sys)
    monkeypatch.setattr(desktop, "app_action", fake_app)

    records = Records(home)
    ns = NightShift(home, "Amir", cast, records.audit, focus_fn=focus, is_readonly_cmd=is_read_only_command)
    b = Butler(home, work, "amir", cast, records)
    b.nightshift = ns
    tools = {t.name: t for t in b.tool_list}

    async def go():
        # Create custom mode & activate it
        custom = ns.save_mode({
            "name": "Video Edit", "focus_min": 60, "volume": 40, "brightness": 80,
            "apps": ["Figma"], "urls": ["https://figma.com"], "ui_mode": "canvas",
        })
        res = await ns.activate_mode(custom["id"])
        assert res["ok"] and focus_calls[-1] == (60, "Mode: Video Edit", False)
        assert ("volume", {"level": 40}) in sys_calls and ("brightness", {"level": 80}) in sys_calls
        assert ("open", "Figma") in app_calls and ("open_url", "https://figma.com") in app_calls
        assert any(e.get("type") == "mode_changed" and e.get("ui_mode") == "canvas" for e in events)

        # Built-in modes cannot be deleted; custom modes can
        with pytest.raises(NightShiftError, match="Built-in"):
            await ns.delete_mode("deep_code")
        await ns.delete_mode(custom["id"])

        # Tool & security gate
        b.rule = {"name": "Morning"}
        assert isinstance(await b._can_use_tool(NIGHT_SHIFT, {"do": "newspaper"}, None), PermissionResultAllow)
        assert isinstance(await b._can_use_tool(NIGHT_SHIFT, {"do": "enqueue"}, None), PermissionResultDeny)
        b.rule = None

        r = await tools["night_shift"].handler({"do": "activate_mode", "mode": "on_call"})
        assert "On-Call Incident" in r["content"][0]["text"]

    asyncio.run(go())
