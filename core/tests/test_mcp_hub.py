"""Tests for Alfred's external MCP Hub (core/alfredo/mcp_hub.py), Butler gate & cross-engine exposure, and /api/mcp."""
from __future__ import annotations

import asyncio
import json
import os
import stat
import sys
from pathlib import Path

import pytest
from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny
from fastapi.testclient import TestClient

from alfredo import mcp_hub
from alfredo.antigravity import ToolBridge
from alfredo.api_engine import ApiEngine
from alfredo.brain import Butler, approval_text, describe_tool
from alfredo.codex import CodexEngine
from alfredo.records import Records

FAKE_MCP = Path(__file__).parent / "fake_mcp.py"


def _stdio_cfg(**extra) -> dict:
    return {
        "name": "Demo Service",
        "transport": "stdio",
        "command": sys.executable,
        "args": [str(FAKE_MCP)],
        "env": {"FAKE_SECRET": "s3cr3t-value"},
        "trust": "ask",
        **extra,
    }


def test_config_storage_permissions_and_secret_masking(tmp_path):
    async def go():
        hub = mcp_hub.McpHub(tmp_path)
        srv = await hub.add(_stdio_cfg(enabled=False))
        assert srv["id"] == "demo-service"
        assert srv["state"] == "off"
        assert srv["env_keys"] == ["FAKE_SECRET"]
        assert "env" not in srv
        assert "s3cr3t-value" not in json.dumps(hub.public())

        # File permissions must be 0600
        mode = stat.S_IMODE(os.stat(tmp_path / "mcp.json").st_mode)
        assert mode == 0o600

        # Updating with KEEP_SECRET preserves the original secret
        await hub.update("demo-service", {"name": "Demo Renamed", "env": {"FAKE_SECRET": mcp_hub.KEEP_SECRET, "EXTRA": "1"}})
        assert hub.servers["demo-service"]["env"] == {"FAKE_SECRET": "s3cr3t-value", "EXTRA": "1"}

        # Reserved id rejected
        with pytest.raises(ValueError):
            await hub.add(_stdio_cfg(id="alfred", name="alfred"))

        # Reload from disk
        hub2 = mcp_hub.McpHub(tmp_path)
        assert hub2.servers["demo-service"]["name"] == "Demo Renamed"
        assert hub2.servers["demo-service"]["env"]["FAKE_SECRET"] == "s3cr3t-value"
        await hub.close()

    asyncio.run(go())


def test_real_stdio_server_connect_call_disable_and_test_config(tmp_path):
    async def go():
        hub = mcp_hub.McpHub(tmp_path)
        try:
            # Test unsaved config without persisting
            probe = await hub.test_config(_stdio_cfg())
            assert probe["ok"] is True
            assert [t["name"] for t in probe["tools"]] == ["read_status", "create_item", "drop_table", "slow_task"]
            assert hub.servers == {}

            # Add & connect for real
            srv = await hub.add(_stdio_cfg())
            assert srv["state"] == "connected"
            assert srv["active_tools"] == 4
            tools_by_name = {t["name"]: t for t in srv["tools"]}
            assert tools_by_name["read_status"]["readOnly"] is True
            assert tools_by_name["drop_table"]["destructive"] is True

            # Call a real tool through the hub (env secret passed to subprocess)
            res = await hub.call("demo-service", "read_status", {"label": "health"})
            assert res["is_error"] is False
            assert res["content"][0]["text"] == "ok:health:s3cr3t-value"
            # Input schemas preserved from the MCP server
            read_tool = next(t for t in hub.sdk_tools() if t.name.endswith("read_status"))
            assert "label" in read_tool.input_schema.get("properties", {})
            # Error flag propagates from MCP server
            err_res = await hub.call("demo-service", "nonexistent_tool", {})
            assert err_res["is_error"] is True

            # Disable one tool: vanishes from sdk_tools & blocked on direct call
            await hub.update("demo-service", {"disabled_tools": ["drop_table"]})
            sdk_names = [t.name for t in hub.sdk_tools()]
            assert len(sdk_names) == 3
            assert not any("drop_table" in n for n in sdk_names)
            blocked = await hub.call("demo-service", "drop_table", {"table": "users"})
            assert blocked["is_error"] is True

            # Toggle off disconnects cleanly
            off = await hub.toggle("demo-service", False)
            assert off["state"] == "off"
            assert hub.sdk_tools() == []
        finally:
            await hub.close()

    asyncio.run(go())


def test_butler_gate_trust_modes_rules_heard_others_and_joint_isolation(tmp_path):
    async def go():
        sent: list[dict] = []

        async def bcast(ev: dict):
            sent.append(ev)

        rec = Records(tmp_path)
        hub = mcp_hub.McpHub(tmp_path)
        try:
            await hub.add(_stdio_cfg(trust="readonly_free"))
            b = Butler(tmp_path, tmp_path, "amir", bcast, rec)
            b.mcp = hub
            b._tools = b._make_tools()

            read_key = "mcp__alfred__" + next(t.name for t in hub.sdk_tools() if t.name.endswith("read_status"))
            create_key = "mcp__alfred__" + next(t.name for t in hub.sdk_tools() if t.name.endswith("create_item"))
            drop_key = "mcp__alfred__" + next(t.name for t in hub.sdk_tools() if t.name.endswith("drop_table"))

            # Margin notes & approval text
            assert describe_tool(read_key, {"label": "k8s"}, hub) == ("Used Demo Service", "read_status (label=k8s)")
            title, detail = approval_text(drop_key, {"table": "orders"}, hub)
            assert title == "Use Demo Service: drop_table (destructive)"
            assert "orders" in detail
            assert "Demo Service" in b._persona()

            # 1) trust="readonly_free", access="ask": read_status auto-runs, create_item asks
            rec.set_access("ask")
            assert isinstance(await b._can_use_tool(read_key, {"label": "x"}, None), PermissionResultAllow)

            # Mutating tool asks and receives risk="normal"; destructive receives risk="high"
            async def approve_next(allow: bool):
                for _ in range(100):
                    if b.pending:
                        aid, (_, ev) = next(iter(b.pending.items()))
                        b.answer(aid, allow, "Test")
                        return ev
                    await asyncio.sleep(0.01)
                raise AssertionError("no approval requested")

            t1 = asyncio.create_task(b._can_use_tool(create_key, {"title": "a"}, None))
            ev1 = await approve_next(True)
            assert ev1["risk"] == "normal"
            assert isinstance(await t1, PermissionResultAllow)

            # access="risky": normal mutating runs auto, destructive still asks with risk="high"
            rec.set_access("risky")
            assert isinstance(await b._can_use_tool(create_key, {"title": "b"}, None), PermissionResultAllow)
            t2 = asyncio.create_task(b._can_use_tool(drop_key, {"table": "users"}, None))
            ev2 = await approve_next(False)
            assert ev2["risk"] == "high"
            assert isinstance(await t2, PermissionResultDeny)

            # 2) Unattended daily rule: read-only under readonly_free allowed, mutating denied
            b.rule = {"name": "Morning check", "at": "08:00"}
            assert isinstance(await b._can_use_tool(read_key, {}, None), PermissionResultAllow)
            assert isinstance(await b._can_use_tool(create_key, {"title": "x"}, None), PermissionResultDeny)
            b.rule = None

            # 3) heard_others=True: even read_status under readonly_free must ask!
            b.heard_others = True
            t3 = asyncio.create_task(b._can_use_tool(read_key, {}, None))
            ev3 = await approve_next(False)
            assert ev3["title"] == "Use Demo Service: read_status"
            assert isinstance(await t3, PermissionResultDeny)
            b.heard_others = False

            # 4) trust="strict": ALWAYS asks even when access="full"
            await hub.update("demo-service", {"trust": "strict"})
            rec.set_access("full")
            t4 = asyncio.create_task(b._can_use_tool(read_key, {}, None))
            ev4 = await approve_next(True)
            assert ev4["title"] == "Use Demo Service: read_status"
            assert isinstance(await t4, PermissionResultAllow)

            # 5) Crew joint Butler never exposes external MCP tools
            joint = Butler(tmp_path, tmp_path, "amir", bcast, rec,
                           task={"crew": True, "id": "j1", "title": "t", "folder": tmp_path,
                                 "persona": lambda: "joint", "tools": [], "gate": lambda n, d: "no"})
            assert joint.mcp is None
            assert joint.tool_list == []
        finally:
            await hub.close()

    asyncio.run(go())


def test_cross_engine_exposure_api_antigravity_codex(tmp_path):
    async def go():
        rec = Records(tmp_path)
        rec.set_access("full")
        hub = mcp_hub.McpHub(tmp_path)
        try:
            await hub.add(_stdio_cfg(trust="readonly_free"))

            async def bcast(_ev):
                pass

            b = Butler(tmp_path, tmp_path, "amir", bcast, rec)
            b.mcp = hub
            b._tools = b._make_tools()
            ext_read = next(t.name for t in hub.sdk_tools() if t.name.endswith("read_status"))

            # 1) ApiEngine exposes external tool schema & executes it via _step
            api_eng = ApiEngine(b, "custom", {"url": "http://localhost:1", "key": "k", "model": "m"}, b._persona())
            schema_names = [s["function"]["name"] for s in api_eng.tool_schemas()]
            assert ext_read in schema_names
            out = await api_eng._step({"id": "c1", "function": {"name": ext_read, "arguments": json.dumps({"label": "api"})}})
            assert out == "ok:api:s3cr3t-value"

            # 2) Antigravity ToolBridge lists & calls external tool through Butler's gate
            bridge = ToolBridge(b)
            listed = await bridge.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
            assert ext_read in [t["name"] for t in listed["result"]["tools"]]
            called = await bridge.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                          "params": {"name": ext_read, "arguments": {"label": "agy"}}})
            assert called["result"]["isError"] is False
            assert called["result"]["content"][0]["text"] == "ok:agy:s3cr3t-value"

            # 3) CodexEngine exposes & calls external tool through _call_tool
            codex_eng = CodexEngine(b, {}, None, b._persona())
            assert ext_read in codex_eng.tools
            cres = await codex_eng._call_tool(ext_read, {"label": "codex"})
            assert cres["success"] is True
            assert cres["contentItems"][0]["text"] == "ok:codex:s3cr3t-value"

            # 4) Live reload updates ApiEngine tools immediately when server is toggled off
            b.api = api_eng
            await hub.toggle("demo-service", False)
            await b.reload_tools()
            assert ext_read not in api_eng.tools
        finally:
            await hub.close()

    asyncio.run(go())


def test_mcp_http_api_auth_and_crud(tmp_path, monkeypatch):
    monkeypatch.setenv("ALFREDO_HOME", str(tmp_path))
    monkeypatch.setenv("ALFREDO_WORKDIR", str(tmp_path))
    monkeypatch.setenv("ALFREDO_WATCH_CLUSTER", "off")
    import importlib
    from alfredo import server as srv_mod

    monkeypatch.setattr(srv_mod, "HOME", tmp_path)
    hub = mcp_hub.McpHub(tmp_path)
    monkeypatch.setattr(srv_mod, "mcp_hub", hub)
    monkeypatch.setattr(srv_mod.butler, "mcp", hub)

    async def noop_reload():
        srv_mod.butler._tools = srv_mod.butler._make_tools()

    monkeypatch.setattr(srv_mod.butler, "reload_tools", noop_reload)

    desktop_h = {"Authorization": f"Bearer {srv_mod.auth.desktop_token}"}
    phone_tok = srv_mod.auth.issue("phone", "Test Phone")
    phone_h = {"Authorization": f"Bearer {phone_tok}"}

    client = TestClient(srv_mod.app)
    try:
        # Unauthenticated blocked
        assert client.get("/api/mcp").status_code == 401

        # Phone sees list (editable=False) and cannot add/delete
        r = client.get("/api/mcp", headers=phone_h)
        assert r.status_code == 200
        assert r.json()["editable"] is False
        assert client.post("/api/mcp", json=_stdio_cfg(), headers=phone_h).status_code == 403

        # Desktop can test, add, toggle, update, and delete
        r = client.post("/api/mcp/test", json=_stdio_cfg(), headers=desktop_h)
        assert r.status_code == 200
        assert len(r.json()["tools"]) == 4

        r = client.post("/api/mcp", json=_stdio_cfg(), headers=desktop_h)
        assert r.status_code == 200
        created = r.json()
        assert created["id"] == "demo-service"
        assert created["state"] == "connected"

        # Phone can toggle an existing integration off and on
        r = client.post("/api/mcp/demo-service/toggle", json={"enabled": False}, headers=phone_h)
        assert r.status_code == 200
        assert r.json()["state"] == "off"

        # Phone cannot delete
        assert client.post("/api/mcp/demo-service/delete", headers=phone_h).status_code == 403

        # Desktop deletes cleanly
        r = client.post("/api/mcp/demo-service/delete", headers=desktop_h)
        assert r.status_code == 200
        assert client.get("/api/mcp", headers=desktop_h).json()["servers"] == []
    finally:
        asyncio.run(hub.close())
        srv_mod.auth.revoke_token(phone_tok)


def test_timeout_does_not_wedge_subsequent_mcp_calls(tmp_path, monkeypatch):
    """A single timed-out MCP tool call must return a clear timeout message and NEVER wedge later calls."""
    monkeypatch.setattr(mcp_hub, "CALL_TIMEOUT", 0.25)

    async def go():
        hub = mcp_hub.McpHub(tmp_path)
        try:
            srv = await hub.add(_stdio_cfg(trust="readonly_free"))
            assert srv["state"] == "connected"

            # 1) Trigger a timeout on slow_task (sleeps 1.5s > 0.25s timeout)
            timed = await hub.call("demo-service", "slow_task", {"seconds": 1.5})
            assert timed["is_error"] is True
            msg = timed["content"][0]["text"]
            assert "Timed out" in msg and not msg.rstrip().endswith("failed:")

            # 2) Immediately call read_status on the SAME live connection — must succeed fast, never wedge!
            fast = await asyncio.wait_for(hub.call("demo-service", "read_status", {"label": "after-timeout"}), 2.0)
            assert fast["is_error"] is False
            assert fast["content"][0]["text"] == "ok:after-timeout:s3cr3t-value"

            # 3) timeout_s validation works
            await hub.update("demo-service", {"timeout_s": 600})
            assert hub.servers["demo-service"]["timeout_s"] == 600.0
            with pytest.raises(ValueError):
                await hub.update("demo-service", {"timeout_s": 5})
        finally:
            await hub.close()

    asyncio.run(go())
