"""Tests for event-driven automations / triggers (core/alfredo/triggers.py)."""
from __future__ import annotations

import asyncio
import json
import os
import stat
from pathlib import Path

import pytest
from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny
from fastapi.testclient import TestClient

from alfredo import triggers as TR
from alfredo.brain import Butler
from alfredo.records import Records


def _harness(tmp_path: Path):
    alerts: list[tuple[str, str, str]] = []
    rules: list[dict] = []
    events: list[dict] = []

    async def alert(level: str, text: str, kind: str = "trigger"):
        alerts.append((level, text, kind))

    async def run_rule(rule: dict):
        rules.append(rule)

    async def bcast(ev: dict):
        events.append(ev)

    mgr = TR.Triggers(tmp_path, tmp_path, alert, run_rule, bcast)
    return mgr, alerts, rules, events


def test_folder_trigger_baseline_cooldown_cap_and_persistence(tmp_path):
    watch_dir = tmp_path / "inbox"
    watch_dir.mkdir()
    (watch_dir / "old.pdf").write_bytes(b"%PDF-old")

    async def go():
        mgr, alerts, rules, _ = _harness(tmp_path)
        t = await mgr.add({
            "name": "PDF watcher",
            "kind": "folder",
            "path": str(watch_dir),
            "pattern": "*.pdf",
            "action": "both",
            "cooldown": 60,
            "max_per_day": 1,
            "message": "Got {file}",
            "prompt": "Summarize {file} now",
        })
        assert stat.S_IMODE(os.stat(tmp_path / "triggers.json").st_mode) == 0o600

        # Baseline ignores existing old.pdf and non-matching .txt
        (watch_dir / "ignore.txt").write_text("hi")
        res0 = await mgr.check_one(t["id"])
        assert res0["fired"] is False and not alerts and not rules

        # New PDF fires both alert and read-only ask turn with {file} substituted
        new_pdf = watch_dir / "invoice.pdf"
        new_pdf.write_bytes(b"%PDF-new")
        res1 = await mgr.check_one(t["id"])
        assert res1["fired"] is True
        assert len(alerts) == 1 and str(new_pdf) in alerts[0][1]
        assert len(rules) == 1 and rules[0]["kind"] == "trigger" and str(new_pdf) in rules[0]["prompt"]

        # Second PDF right away is blocked by cooldown/daily cap
        (watch_dir / "invoice2.pdf").write_bytes(b"%PDF-2")
        res2 = await mgr.check_one(t["id"])
        assert res2["fired"] is False and len(rules) == 1

        # Reloads cleanly from disk
        mgr2, _, _, _ = _harness(tmp_path)
        assert t["id"] in mgr2.items and mgr2.items[t["id"]]["fired_today"] == 1

    asyncio.run(go())


def test_http_trigger_edge_fire_and_recovery(tmp_path, monkeypatch):
    state = {"bad": False, "msg": "HTTP 200 OK"}
    monkeypatch.setattr(TR, "_probe_http_sync", lambda _t: (state["bad"], state["msg"]))

    async def go():
        mgr, alerts, _, _ = _harness(tmp_path)
        t = await mgr.add({"name": "API health", "kind": "http", "url": "https://example.com/healthz", "action": "alert", "cooldown": 5})

        # Initially healthy -> no alert
        assert (await mgr.check_one(t["id"]))["fired"] is False
        assert not alerts

        # Transition ok -> failing fires once
        state["bad"], state["msg"] = True, "HTTP 503 from https://example.com/healthz"
        assert (await mgr.check_one(t["id"]))["fired"] is True
        assert len(alerts) == 1 and "503" in alerts[0][1]

        # Still failing -> edge-triggered, no duplicate alert
        assert (await mgr.check_one(t["id"]))["fired"] is False
        assert len(alerts) == 1

        # Recovery failing -> ok sends an "ok" recovery alert
        state["bad"], state["msg"] = False, "HTTP 200 OK"
        assert (await mgr.check_one(t["id"]))["fired"] is False
        assert len(alerts) == 2 and alerts[1][0] == "ok" and "Recovered" in alerts[1][1]

    asyncio.run(go())


def test_docker_and_command_triggers(tmp_path, monkeypatch):
    docker_state = {"issues": {"api": "Container api: Restarting (1) 5 seconds ago"}, "overview": "Checked 2"}

    async def fake_docker(_t):
        return dict(docker_state["issues"]), docker_state["overview"]

    monkeypatch.setattr(TR, "_probe_docker", fake_docker)

    async def go():
        mgr, alerts, rules, _ = _harness(tmp_path)
        dt = await mgr.add({"name": "Docker watch", "kind": "docker", "action": "both", "prompt": "Check {container}: {event}"})
        res = await mgr.check_one(dt["id"])
        assert res["fired"] is True
        assert len(rules) == 1 and "Check api:" in rules[0]["prompt"]

        # Same container still bad -> no repeat; then heals -> recovery alert
        assert (await mgr.check_one(dt["id"]))["fired"] is False
        docker_state["issues"] = {}
        await mgr.check_one(dt["id"])
        assert any(a[0] == "ok" and "api" in a[1] for a in alerts)

        # Real command triggers: fail, output, match
        c_fail = await mgr.add({"name": "Fail check", "kind": "command", "command": "exit 2", "on": "fail", "action": "alert"})
        assert (await mgr.check_one(c_fail["id"]))["fired"] is True

        c_match = await mgr.add({"name": "Regex check", "kind": "command", "command": "echo 'WARN: disk slow'", "on": "match", "match": "WARN:", "action": "alert"})
        assert (await mgr.check_one(c_match["id"]))["fired"] is True

        # Validation rejects bad regex and bad URL
        with pytest.raises(ValueError):
            await mgr.add({"name": "Bad", "kind": "command", "command": "echo hi", "on": "match", "match": "[unclosed"})
        with pytest.raises(ValueError):
            await mgr.add({"name": "Bad URL", "kind": "http", "url": "file:///etc/passwd"})

    asyncio.run(go())


def test_butler_trigger_gate_and_http_api(tmp_path, monkeypatch):
    async def go():
        rec = Records(tmp_path)
        b = Butler(tmp_path, tmp_path, "amir", lambda _e: asyncio.sleep(0), rec)
        mgr, _, _, _ = _harness(tmp_path)
        b.triggers = mgr

        async def approve_next(allow: bool):
            for _ in range(100):
                if b.pending:
                    aid, (_, ev) = next(iter(b.pending.items()))
                    b.answer(aid, allow, "Test")
                    return ev
                await asyncio.sleep(0.01)
            raise AssertionError("no approval requested")

        # Read-only listing + safe folder/http/read-only-command triggers allowed on interactive turns
        rec.set_access("ask")
        assert isinstance(await b._can_use_tool("mcp__alfred__triggers_list", {}, None), PermissionResultAllow)
        assert isinstance(await b._can_use_tool("mcp__alfred__trigger_add", {"name": "w", "kind": "http", "url": "https://a.test"}, None), PermissionResultAllow)
        assert isinstance(await b._can_use_tool("mcp__alfred__trigger_add", {"name": "df", "kind": "command", "command": "df -h /"}, None), PermissionResultAllow)

        # Mutating command trigger asks with high risk if destructive!
        tk = asyncio.create_task(b._can_use_tool("mcp__alfred__trigger_add", {"name": "rm", "kind": "command", "command": "rm -rf /tmp/foo"}, None))
        ev = await approve_next(False)
        assert ev["risk"] == "high"
        assert isinstance(await tk, PermissionResultDeny)

        # Unattended rule cannot create triggers
        b.rule = {"name": "Daily", "at": "08:00"}
        assert isinstance(await b._can_use_tool("mcp__alfred__trigger_add", {"name": "w", "kind": "http", "url": "https://a.test"}, None), PermissionResultDeny)
        b.rule = None

        # heard_others forces asking even for http triggers
        b.heard_others = True
        tk2 = asyncio.create_task(b._can_use_tool("mcp__alfred__trigger_add", {"name": "w", "kind": "http", "url": "https://a.test"}, None))
        await approve_next(False)
        assert isinstance(await tk2, PermissionResultDeny)
        b.heard_others = False

    asyncio.run(go())

    # HTTP API & permission checks
    from alfredo import server as srv_mod
    mgr, _, _, _ = _harness(tmp_path)
    monkeypatch.setattr(srv_mod, "triggers", mgr)
    desktop_h = {"Authorization": f"Bearer {srv_mod.auth.desktop_token}"}
    phone_tok = srv_mod.auth.issue("phone", "Phone")
    phone_h = {"Authorization": f"Bearer {phone_tok}"}
    client = TestClient(srv_mod.app)
    try:
        assert client.get("/api/triggers").status_code == 401
        # Phone can add an HTTP trigger
        r = client.post("/api/triggers", json={"name": "Site", "kind": "http", "url": "https://example.com"}, headers=phone_h)
        assert r.status_code == 200
        tid = r.json()["id"]
        # Phone cannot add a mutating command trigger
        r_bad = client.post("/api/triggers", json={"name": "Bad", "kind": "command", "command": "rm -rf /tmp/x"}, headers=phone_h)
        assert r_bad.status_code == 403
        # Toggle & delete work
        assert client.post(f"/api/triggers/{tid}/toggle", json={"enabled": False}, headers=phone_h).json()["enabled"] is False
        assert client.post(f"/api/triggers/{tid}/delete", headers=desktop_h).status_code == 200
        assert client.get("/api/triggers", headers=desktop_h).json()["items"] == []
    finally:
        srv_mod.auth.revoke_token(phone_tok)
