"""Tests for screen vision, desktop control & browser inspection (core/alfredo/desktop.py)."""
from __future__ import annotations

import asyncio
import os
import stat
from pathlib import Path

import pytest
from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny
from fastapi.testclient import TestClient

from alfredo import desktop
from alfredo.antigravity import ToolBridge
from alfredo.api_engine import ApiEngine
from alfredo.brain import Butler, approval_text, describe_tool
from alfredo.codex import CodexEngine
from alfredo.records import Records


def test_url_validation_and_html_extraction():
    assert desktop._valid_http_url("http://localhost:3000/app") == "http://localhost:3000/app"
    assert desktop._valid_http_url("https://example.com/x") == "https://example.com/x"
    for bad in ("", "file:///etc/passwd", "javascript:alert(1)", "ftp://example.com", "not-a-url"):
        with pytest.raises(ValueError):
            desktop._valid_http_url(bad)

    raw = """
    <html><head><title>  Cave   Dashboard </title>
    <style>body{color:red}</style><script>alert('x')</script></head>
    <body><h1>Status</h1><p>All <b>3</b> nodes healthy.</p>
    <a href="/pods">Pods</a><a href="javascript:void(0)">Ignore</a></body></html>
    """
    txt = desktop._extract_html(raw, "http://localhost:8080/home", "text")
    assert "Title: Cave Dashboard" in txt
    assert "All 3 nodes healthy." in txt
    assert "alert" not in txt and "color:red" not in txt

    links = desktop._extract_html(raw, "http://localhost:8080/home", "links")
    assert "- Pods: http://localhost:8080/pods" in links
    assert "javascript:" not in links


def test_safe_argv_passing_macos_linux_windows(monkeypatch, tmp_path):
    calls: list[tuple[tuple, dict]] = []

    async def fake_exec(*args, **kwargs):
        calls.append((args, kwargs))
        # Simulate screencapture creating the destination file
        if args and args[0] == "screencapture":
            Path(args[-1]).write_bytes(b"\xff\xd8\xffFAKEJPG")
        if args and args[0] == "pbpaste":
            return 0, b"copied text", b""
        if args and args[0] == "osascript" and "volume settings" in args[2]:
            return 0, b"45,false", b""
        return 0, b"Safari\tDocs", b""

    monkeypatch.setattr(desktop, "_exec", fake_exec)
    monkeypatch.setattr(desktop, "_platform", lambda: "darwin")

    async def go():
        # Injection attempt in app name must be passed via argv after '--', never embedded in script
        evil = 'Safari"; do shell script "rm -rf /'
        out = await desktop.app_action("focus", evil)
        assert "Focused" in out
        args, _ = calls[-1]
        assert args[0] == "osascript" and "--" in args and args[-1] == evil
        assert evil not in args[2]

        # Clipboard read & write
        assert await desktop.clipboard_read() == "copied text"
        assert "Copied 5 characters" in await desktop.clipboard_write("hello")
        assert calls[-1][1]["stdin_data"] == b"hello"

        # System control volume & notify pass arguments safely
        assert await desktop.system_action("volume", level=60) == "Volume set to 60%."
        assert calls[-1][0][-1] == "60"
        with pytest.raises(ValueError):
            await desktop.system_action("volume", level=150)

        assert "Notification shown" in await desktop.system_action("notify", title='Hi"', message="Done")
        assert calls[-1][0][-2:] == ("Done", 'Hi"')

        # Screen capture writes 0600 file in HOME/captures/ and returns base64
        cap = await desktop.capture_screen(tmp_path)
        p = Path(cap["path"])
        assert p.is_file() and p.parent == tmp_path / "captures"
        assert stat.S_IMODE(os.stat(p).st_mode) == 0o600
        assert cap["b64"]
        assert cap["app"] == "Safari" and cap["title"] == "Docs"

        # Windows open_url uses env var, never interpolated into PS command; volume & mute also work on Windows
        monkeypatch.setattr(desktop, "_platform", lambda: "win32")
        await desktop.app_action("open_url", "https://example.com/?a=1&b=2")
        wargs, wkw = calls[-1]
        assert wargs[0] == "powershell"
        assert "example.com" not in wargs[-1]
        assert wkw["env_extra"]["ALFRED_ARG1"] == "https://example.com/?a=1&b=2"

        assert await desktop.system_action("volume", level=50) == "Volume set to 50%."
        assert calls[-1][1]["env_extra"]["ALFRED_VOL"] == "0.50"
        assert await desktop.system_action("mute", on=True) == "Audio muted."
        assert "SetMute($true)" in calls[-1][0][-1]

    asyncio.run(go())


def test_share_file_allows_captures_but_blocks_config_secrets(tmp_path):
    async def go():
        sent: list[dict] = []

        async def bcast(ev: dict):
            sent.append(ev)

        b = Butler(tmp_path, tmp_path, "amir", bcast, Records(tmp_path))
        cap = desktop.captures_dir(tmp_path) / "screen-1.jpg"
        cap.write_bytes(b"img")
        ev = await b.share_file(str(cap), "Current screen")
        assert ev["name"] == "screen-1.jpg"

        secret = tmp_path / "desktop.token"
        secret.write_text("alf_secret")
        with pytest.raises(ValueError, match="settings and keys"):
            await b.share_file(str(secret))

    asyncio.run(go())


def test_butler_desktop_gate_risks_rules_heard_others_and_joint(tmp_path):
    async def go():
        async def bcast(_ev):
            pass

        rec = Records(tmp_path)
        b = Butler(tmp_path, tmp_path, "amir", bcast, rec)

        async def approve_next(allow: bool):
            for _ in range(100):
                if b.pending:
                    aid, (_, ev) = next(iter(b.pending.items()))
                    b.answer(aid, allow, "Test")
                    return ev
                await asyncio.sleep(0.01)
            raise AssertionError("expected approval prompt")

        # Margin notes & approval text
        assert describe_tool("mcp__alfred__screen_capture", {"target": "screen"}) == ("Looked at the screen", "screen")
        assert describe_tool("mcp__alfred__app_control", {"action": "open", "target": "Slack"}) == ("Opened", "Slack")
        assert approval_text("mcp__alfred__system_control", {"action": "lock"})[0] == "Lock this computer's screen"

        # 1) Interactive turn under access="ask": read-only auto-allows, mutations ask
        rec.set_access("ask")
        for name, data in (
            ("mcp__alfred__screen_capture", {"target": "screen"}),
            ("mcp__alfred__desktop_context", {}),
            ("mcp__alfred__clipboard", {"action": "read"}),
            ("mcp__alfred__app_control", {"action": "list"}),
            ("mcp__alfred__system_control", {"action": "status"}),
            ("mcp__alfred__browser_inspect", {"url": "http://localhost:3000", "mode": "text"}),
        ):
            assert isinstance(await b._can_use_tool(name, data, None), PermissionResultAllow)

        # Mutating normal action asks under access="ask"
        t1 = asyncio.create_task(b._can_use_tool("mcp__alfred__clipboard", {"action": "write", "text": "abc"}, None))
        ev1 = await approve_next(True)
        assert ev1["risk"] == "normal"
        assert isinstance(await t1, PermissionResultAllow)

        # 2) Under access="risky": volume runs freely, lock & sleep require high-risk approval!
        rec.set_access("risky")
        assert isinstance(await b._can_use_tool("mcp__alfred__system_control", {"action": "volume", "level": 30}, None), PermissionResultAllow)
        t2 = asyncio.create_task(b._can_use_tool("mcp__alfred__system_control", {"action": "lock"}, None))
        ev2 = await approve_next(False)
        assert ev2["risk"] == "high"
        assert isinstance(await t2, PermissionResultDeny)

        t3 = asyncio.create_task(b._can_use_tool("mcp__alfred__system_control", {"action": "sleep"}, None))
        ev3 = await approve_next(False)
        assert ev3["risk"] == "high"
        assert isinstance(await t3, PermissionResultDeny)

        # 3) Unattended daily rule: screen_capture, clipboard read, and mutations DENIED; status/browser allowed
        b.rule = {"name": "Morning", "at": "08:00"}
        assert isinstance(await b._can_use_tool("mcp__alfred__screen_capture", {}, None), PermissionResultDeny)
        assert isinstance(await b._can_use_tool("mcp__alfred__clipboard", {"action": "read"}, None), PermissionResultDeny)
        assert isinstance(await b._can_use_tool("mcp__alfred__app_control", {"action": "open", "target": "Safari"}, None), PermissionResultDeny)
        assert isinstance(await b._can_use_tool("mcp__alfred__desktop_context", {}, None), PermissionResultAllow)
        assert isinstance(await b._can_use_tool("mcp__alfred__browser_inspect", {"url": "http://localhost:8080"}, None), PermissionResultAllow)
        b.rule = None

        # 4) heard_others=True: even screen_capture, clipboard read, and browser_inspect MUST ask!
        b.heard_others = True
        for name, data in (
            ("mcp__alfred__screen_capture", {"target": "screen"}),
            ("mcp__alfred__clipboard", {"action": "read"}),
            ("mcp__alfred__browser_inspect", {"url": "http://localhost:3000"}),
        ):
            tk = asyncio.create_task(b._can_use_tool(name, data, None))
            await approve_next(False)
            assert isinstance(await tk, PermissionResultDeny)
        b.heard_others = False

        # 5) Crew joint Butler never has desktop tools
        joint = Butler(tmp_path, tmp_path, "amir", bcast, rec,
                       task={"crew": True, "id": "j1", "title": "t", "folder": tmp_path,
                             "persona": lambda: "joint", "tools": [], "gate": lambda n, d: "no"})
        assert not any(t.name in ("screen_capture", "clipboard", "app_control", "system_control") for t in joint.tool_list)

    asyncio.run(go())


def test_desktop_tools_exposed_across_all_engines_and_http_api(tmp_path, monkeypatch):
    async def fake_cap(home: Path, target: str = "screen", display: int = 1):
        p = desktop.captures_dir(home) / "shot.jpg"
        p.write_bytes(b"jpgdata")
        return {"path": str(p), "name": "shot.jpg", "mime": "image/jpeg", "size": 7, "b64": "anBnZGF0YQ==", "app": "Code", "title": "alfred"}

    async def fake_ctx():
        return "Frontmost app: Code — alfred"

    monkeypatch.setattr(desktop, "capture_screen", fake_cap)
    monkeypatch.setattr(desktop, "context_snapshot", fake_ctx)

    async def go():
        rec = Records(tmp_path)
        b = Butler(tmp_path, tmp_path, "amir", lambda _e: asyncio.sleep(0), rec)

        # ApiEngine
        api_eng = ApiEngine(b, "custom", {"url": "http://localhost:1", "key": "k", "model": "m"}, b._persona())
        names = {s["function"]["name"] for s in api_eng.tool_schemas()}
        assert {"screen_capture", "desktop_context", "clipboard", "app_control", "system_control", "browser_inspect"} <= names
        out = await api_eng._step({"id": "c1", "function": {"name": "desktop_context", "arguments": "{}"}})
        assert "Code — alfred" in out

        # Antigravity ToolBridge
        bridge = ToolBridge(b)
        called = await bridge.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                      "params": {"name": "screen_capture", "arguments": {}}})
        assert called["result"]["isError"] is False
        assert any(c.get("type") == "image" for c in called["result"]["content"])

        # CodexEngine
        codex_eng = CodexEngine(b, {}, None, b._persona())
        cres = await codex_eng._call_tool("screen_capture", {})
        assert cres["success"] is True
        assert any(c.get("type") == "inputImage" for c in cres["contentItems"])

    asyncio.run(go())

    # HTTP endpoints
    from alfredo import server as srv_mod
    monkeypatch.setattr(srv_mod, "HOME", tmp_path)
    headers = {"Authorization": f"Bearer {srv_mod.auth.desktop_token}"}
    client = TestClient(srv_mod.app)
    assert client.post("/api/desktop/screenshot").status_code == 401
    r = client.get("/api/desktop/context", headers=headers)
    assert r.status_code == 200 and "Code — alfred" in r.json()["text"]
    r2 = client.post("/api/desktop/screenshot", headers=headers)
    assert r2.status_code == 200 and r2.json()["app"] == "Code" and r2.json()["name"] == "shot.jpg"
