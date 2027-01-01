"""Personal Profile, Sparks Inbox, World R&D Radar, and upgraded My day tests."""
from __future__ import annotations

import asyncio
import datetime
import json
import time
from pathlib import Path

import pytest
from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny

from alfredo.atlas import Atlas
from alfredo.board import Board
from alfredo.brain import DAY_PLAN, RADAR_SPARK, USER_PROFILE, Butler
from alfredo.calendar_sync import CalendarHub
from alfredo.coach import Coach, CoachError
from alfredo.radar import Radar, RadarError
from alfredo.records import Records


class _Env:
    def __init__(self, tmp_path: Path, web_mode: bool = False):
        self.home = tmp_path / "home"
        self.work = tmp_path / "work"
        self.home.mkdir()
        self.work.mkdir()
        self.events = []
        self.alerts = []
        self.focus_calls = []
        self.replies: list[str] = []
        self.prompts: list[str] = []

        async def cast(ev):
            self.events.append(ev)

        async def alert(level, text, kind="watch"):
            self.alerts.append((level, text, kind))

        async def focus(minutes, reason, clear):
            self.focus_calls.append((minutes, reason, clear))
            return self.cal.set_focus(minutes, reason, clear)

        async def turn(persona, prompt, folder, gate, label, limit=1200):
            self.prompts.append(prompt)
            assert gate("Bash", {"command": "ls"}) == "no"
            if web_mode and "World R&D" in label:
                # Verify privacy gate rejects private project names in WebSearch!
                assert gate("WebSearch", {"query": "secretfox-internal roadmap"}) == "no"
                assert gate("WebSearch", {"query": "local-first AI agents 2026"}) == ""
                assert gate("WebFetch", {"url": "http://127.0.0.1/admin"}) == "no"
                assert gate("WebFetch", {"url": "https://example.org/local-agents"}) == ""
            if self.replies:
                return self.replies.pop(0)
            return json.dumps({"ideas": []})

        self.records = Records(self.home)
        self.board = Board(self.home, cast, self.records.audit)
        self.cal = CalendarHub(self.home)
        self.atlas = Atlas(self.home, self.work, "Amir", cast, self.records.audit, turn, self.board)
        self.coach = Coach(self.home, self.board, self.atlas, focus, alert, cast, calendar=self.cal)
        self.radar = Radar(self.home, "Amir", self.atlas, self.board, self.coach, cast, self.records.audit, turn, web=lambda: web_mode)
        self.coach.radar = self.radar
        self.radar.alert = alert


def test_profile_inferred_capabilities_and_persona_injection(tmp_path):
    env = _Env(tmp_path)
    pdir = env.work / "secretfox"
    pdir.mkdir()
    (pdir / "app.swift").write_text("print(1)\n")
    (pdir / "main.py").write_text("print(1)\n")

    async def go():
        p = await env.atlas.add(folder="secretfox")
        p["seen"] = {"app.swift": [1, 10], "main.py": [1, 10], "ui.fig": [1, 10]}
        p["kind"] = "mac app"
        env.atlas._save(p)

        inferred = env.radar.inferred_capabilities()
        assert "Python" in inferred and "Swift / macOS" in inferred and "Figma / UI Design" in inferred

        await env.radar.update_profile(
            bio="Builder of personal AI agents",
            interests=["AI agents", "UI/UX design"],
            capabilities=["Python"],
            goals=["Ship Alfred 2.0"],
            style={"focus_min": 50},
        )
        # Merge adds without losing existing interests
        await env.radar.update_profile(interests=["video automation"], merge=True)
        assert env.radar.d["profile"]["interests"] == ["AI agents", "UI/UX design", "video automation"]

        summary = env.radar.persona_summary()
        assert "Builder of personal AI agents" in summary and "video automation" in summary and "secretfox" in summary

        # Verify Butler injects profile summary into _persona()
        b = Butler(env.home, env.work, "amir", lambda _: asyncio.sleep(0), env.records)
        b.radar = env.radar
        persona = b._persona()
        assert "Builder of personal AI agents" in persona and "video automation" in persona

    asyncio.run(go())


def test_sparks_capture_dedup_research_and_promote(tmp_path, monkeypatch):
    env = _Env(tmp_path, web_mode=False)
    monkeypatch.setattr(
        "alfredo.radar.public_web_search",
        lambda queries, private, limit=10: [
            {"title": "OpenTimelineIO", "url": "https://example.org/otio", "snippet": "Open-source video timeline interchange", "source": "GitHub"}
        ],
    )
    env.replies.append(
        "## What exists in the world\nOpenTimelineIO (https://example.org/otio)\n\n"
        "## Why it fits your skills & projects\nPython + video editing.\n\n"
        "## First 1-hour prototype\nExport a cut list.\n\n"
        "## Honest risks & reasons to skip\nNLE plugin APIs vary.\n"
        '```json\n{"fit_why": "Matches your Python and video stack", "against": "NLE plugin complexity", "effort": "small", '
        '"sources": [{"title": "OpenTimelineIO", "url": "https://example.org/otio"}]}\n```'
    )

    async def go():
        p = await env.atlas.add(name="VideoLab", about="Automated cuts")
        s1 = await env.radar.capture(title="Auto-edit video timelines from chat", raw="What if I cut videos via timeline scripts?", origin="chat", project="VideoLab", tags=["video", "python"])
        # Deduplication preserves existing spark ID and appends extra raw note
        s2 = await env.radar.capture(title="Auto-edit video timelines from chat!", raw="Also support markers", origin="chat")
        assert s1["id"] == s2["id"] and "markers" in s2["raw"]

        # Deep R&D research (non-Claude fallback path)
        env.radar.start_research(s1["id"], tell=True)
        await env.radar.jobs[s1["id"]]["task"]
        sp = env.radar._spark(s1["id"])
        assert "OpenTimelineIO" in sp["brief"] and sp["sources"][0]["url"] == "https://example.org/otio"
        assert sp["effort"] == "small" and sp["state"] == "kept"

        # Promote to Task, Project Idea, New Project, and Today
        await env.radar.promote(s1["id"], "task")
        assert any("Auto-edit video timelines" in c["title"] for c in env.board.cards())

        s3 = await env.radar.capture(title="Local voice diarization", origin="you")
        await env.radar.promote(s3["id"], "project_idea", project=p["id"])
        assert any("Local voice diarization" in i["title"] for i in env.atlas.one(p["id"])["ideas"])

        s4 = await env.radar.capture(title="Figma-to-Docs Syncer", raw="Sync frames automatically", origin="chat")
        await env.radar.promote(s4["id"], "new_project")
        assert any(m["name"] == "Figma-to-Docs Syncer" for m in env.atlas.maps.values())

        s5 = await env.radar.capture(title="Try 1-hour OTIO cut script", origin="you")
        await env.radar.promote(s5["id"], "today")
        assert any("Try 1-hour OTIO cut script" in i["title"] for i in env.coach.view()["day"]["items"])

    asyncio.run(go())


def test_world_rd_scan_privacy_and_cross_project_synergy(tmp_path):
    env = _Env(tmp_path, web_mode=True)
    # 1st reply: World R&D web scan (includes one valid opened URL + one hallucinated URL that must be dropped)
    env.replies.append(json.dumps({"ideas": [
        {"title": "Local-first Agent Sandbox", "what": "Lightweight sandboxing for local agents.", "why": "Fits your agent work.",
         "effort": "medium", "against": "Extra setup on macOS.", "url": "https://example.org/local-agents", "source": "Example 2026", "tags": ["agents"]},
        {"title": "Made Up Unopened Link", "what": "Should be dropped.", "why": "Nope",
         "effort": "small", "against": "Fake", "url": "https://never-opened.example.com/x", "source": "Fake"},
    ]}))
    # 2nd reply: Local cross-project synergy (no web)
    env.replies.append(json.dumps({"ideas": [
        {"title": "Reuse secretfox renderer in DesignKit", "what": "Share the canvas exporter across both repos.",
         "why": "Cuts duplicate rendering work in half.", "project": "DesignKit", "effort": "small", "against": "Tightens coupling", "tags": ["synergy"]},
    ]}))

    async def go():
        await env.atlas.add(name="secretfox-internal", about="Internal agent tool")
        await env.atlas.add(name="DesignKit", about="Canvas UI kit")
        await env.radar.update_profile(interests=["AI agents", "UI systems"], capabilities=["Python", "TypeScript"])

        env.radar.start_scan(tell=True)
        await env.radar.jobs["scan"]["task"]
        titles = [s["title"] for s in env.radar.d["sparks"]]
        assert "Local-first Agent Sandbox" in titles
        assert "Made Up Unopened Link" not in titles  # URL wasn't opened -> rejected
        assert "Reuse secretfox renderer in DesignKit" in titles
        assert any(s["origin"] == "cross" and s["project_name"] == "DesignKit" for s in env.radar.d["sparks"])
        assert "R&D Radar found" in env.radar.brief()
        assert env.radar.brief() == ""  # told once

        # Overnight due() respects opt-in setting and night window
        assert not env.radar.due(datetime.datetime(2026, 12, 31, 3, 0))
        await env.radar.update_settings(auto_scan=True, cadence="daily")
        env.radar.d["last_scan"] = 0
        assert env.radar.due(datetime.datetime(2026, 12, 31, 3, 0)) is True
        assert env.radar.due(datetime.datetime(2026, 12, 31, 14, 0)) is False

    asyncio.run(go())


def test_my_day_upgrades_preserve_done_calendar_and_focus_controls(tmp_path):
    env = _Env(tmp_path)
    now = time.time()
    # Meeting starting in 35 minutes -> free window should recommend 25 min focus!
    env.cal._cache = [{"title": "Design Sync", "start": now + 35 * 60, "end": now + 65 * 60, "all_day": False, "source": "work"}]

    async def go():
        t1 = await env.board.add("Ship Mac hands")
        t2 = await env.board.add("Write release notes")
        t3 = await env.board.add("Clean backlog")
        t4 = await env.board.add("Review PR")

        v = await env.coach.plan([{"id": t1["id"]}, {"id": t2["id"]}])
        assert v["free_window"]["next_title"] == "Design Sync"
        assert v["free_window"]["recommended_min"] == 25

        # Finish t1, then re-plan with t3 & t4 -> t1 MUST be preserved as done!
        await env.coach.done(t1["id"], True)
        v2 = await env.coach.plan([{"id": t3["id"]}, {"id": t4["id"]}])
        ids_states = {i["id"]: i["state"] for i in v2["day"]["items"]}
        assert ids_states[t1["id"]] == "done" and ids_states[t3["id"]] == "open" and ids_states[t4["id"]] == "open"

        # Promote t4 to #1 main focus
        v3 = await env.coach.promote(t4["id"])
        assert v3["day"]["items"][0]["id"] == t4["id"] and v3["day"]["items"][0]["big"] is True

        # Add 3rd open item, then 4th open item fails
        await env.coach.add_item(title="Quick extra")
        with pytest.raises(CoachError, match="Three open items"):
            await env.coach.add_item(title="Too many")

        # Focus: start -> extend -> pause -> resume -> finish_focus(mark_done=True)
        vf = await env.coach.start(t4["id"], minutes=25)
        u0 = vf["session"]["until"]
        vf2 = await env.coach.extend(15)
        assert vf2["session"]["until"] > u0 + 14 * 60
        vp = await env.coach.pause()
        assert vp["session"]["paused_left"] > 0
        vr = await env.coach.pause()
        assert not vr["session"]["paused_left"]
        vdone = await env.coach.finish_focus(mark_done=True)
        assert vdone["session"] is None
        assert next(i for i in vdone["day"]["items"] if i["id"] == t4["id"])["state"] == "done"

        # Remove open item
        await env.coach.remove_item(t3["id"])
        assert all(i["id"] != t3["id"] for i in env.coach.view()["day"]["items"])

    asyncio.run(go())


def test_radar_and_day_plan_tools_and_gate(tmp_path):
    env = _Env(tmp_path)
    b = Butler(env.home, env.work, "amir", lambda _: asyncio.sleep(0), env.records)
    b.atlas, b.coach, b.radar, b.board = env.atlas, env.coach, env.radar, env.board
    tools = {t.name: t for t in b.tool_list}

    async def go():
        # Interactive user can read & write profile/sparks freely
        assert isinstance(await b._can_use_tool(USER_PROFILE, {"do": "update"}, None), PermissionResultAllow)
        assert isinstance(await b._can_use_tool(RADAR_SPARK, {"do": "capture"}, None), PermissionResultAllow)

        # Unattended daily rule can read, never write
        b.rule = {"name": "Morning"}
        assert isinstance(await b._can_use_tool(USER_PROFILE, {"do": "see"}, None), PermissionResultAllow)
        assert isinstance(await b._can_use_tool(USER_PROFILE, {"do": "update"}, None), PermissionResultDeny)
        assert isinstance(await b._can_use_tool(RADAR_SPARK, {"do": "capture"}, None), PermissionResultDeny)
        assert isinstance(await b._can_use_tool(DAY_PLAN, {"do": "review"}, None), PermissionResultDeny)
        b.rule = None

        # Invoke tools directly
        r1 = await tools["user_profile"].handler({"do": "update", "interests": ["robotics", "AI"], "capabilities": ["Python"]})
        assert "robotics" in r1["content"][0]["text"]
        r2 = await tools["radar_spark"].handler({"do": "capture", "title": "Voice-driven video slicer", "raw": "Cut clips by speaking"})
        assert "Captured spark" in r2["content"][0]["text"]
        r3 = await tools["day_plan"].handler({"do": "add", "title": "Prototype voice slicer"})
        assert "Prototype voice slicer" in r3["content"][0]["text"]

    asyncio.run(go())
