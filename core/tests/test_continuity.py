"""Tests for Live Watch & Point screen preview and Cross-OS Continuity (Clipboard & AirDrop)."""
from __future__ import annotations

import asyncio
import base64
import stat
import sys
from pathlib import Path

from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny

from alfredo import desktop
from alfredo import hands as H
from alfredo.brain import CONTINUITY_DROP, Butler
from alfredo.continuity import Continuity
from alfredo.records import Records

FAKE = Path(__file__).with_name("fake_hands.py")


class _FakePeers:
    def __init__(self):
        self.items = {
            "pc_office": {"id": "pc_office", "name": "Office Linux", "urls": ["http://10.0.0.5:47900"], "token": "peer-secret-tok", "ok": 1e12, "error": ""},
        }

    def public(self):
        return [{"id": "pc_office", "name": "Office Linux", "url": "http://10.0.0.5:47900", "online": True}]


def test_live_watch_frame_cache_and_tap_to_point(tmp_path, monkeypatch):
    monkeypatch.setattr(H.Hands, "missing", lambda self: "")
    events = []

    async def broadcast(ev):
        events.append(ev)

    h = H.Hands(tmp_path, broadcast, FAKE, sys.executable)

    async def go():
        await h.start("Export frame in Figma")
        assert h.screens == 2 and 1 in h._frames and 2 in h._frames

        # While acting, latest_frame serves the cached frame immediately without calling helper
        h.acting = True
        f = await h.latest_frame(screen=2)
        assert f["image"] == "aGk=" and f["width"] == 1280 and f["height"] == 800 and f["screen"] == 2
        h.acting = False

        # Tap on phone at normalized (0.5, 0.25) on screen 2 -> exact pixel (640, 200) steers Alfred!
        pt = h.point_steer(0.5, 0.25, screen=2, note="click Export")
        assert pt["x"] == 640 and pt["y"] == 200 and pt["screen"] == 2
        assert any("(640, 200)" in s and "click Export" in s for s in h.said)
        await h.stop()

    asyncio.run(go())


def test_continuity_clipboard_and_airdrop_local_and_peer(tmp_path, monkeypatch):
    events = []
    clip_state = {"val": "hello from mac"}
    posted = []

    async def broadcast(ev):
        events.append(ev)

    async def fake_read():
        return clip_state["val"]

    async def fake_write(txt):
        clip_state["val"] = txt

    def fake_post(url, path, body, token=None):
        posted.append((url, path, body, token))
        return {"ok": True}

    monkeypatch.setattr(desktop, "clipboard_read", fake_read)
    monkeypatch.setattr(desktop, "clipboard_write", fake_write)
    monkeypatch.setattr("alfredo.continuity._post", fake_post)

    peers = _FakePeers()
    ct = Continuity(tmp_path, "Amir-Mac", peers, broadcast)

    async def go():
        # Pull & push local clipboard
        pulled = await ct.clipboard_pull()
        assert pulled["text"] == "hello from mac"

        await ct.clipboard_push("copied from iPhone", sender="iPhone")
        assert clip_state["val"] == "copied from iPhone"
        assert any(e.get("type") == "continuity" and e.get("kind") == "clipboard" for e in events)

        # Beam clipboard to linked Office Linux peer
        res = await ct.clipboard_push("for office pc", sender="iPhone", target="pc_office")
        assert res["peer"] == "Office Linux"
        assert posted[-1][1] == "/api/peer/continuity/receive" and posted[-1][3] == "peer-secret-tok"

        # Save local file drop (0600) + beam file to peer + receive from peer
        dropped = await ct.save_drop("design.png", b"\x89PNG-demo", sender="iPhone", note="Final banner")
        p = ct.drop_path(dropped["id"])
        assert p.is_file() and p.read_bytes() == b"\x89PNG-demo" and stat.S_IMODE(p.stat().st_mode) == 0o600

        beamed = await ct.save_drop("clip.mp4", b"video-bytes", sender="Amir-Mac", target="Office Linux")
        assert beamed["peer"] == "Office Linux" and posted[-1][2]["kind"] == "drop"

        # Receive a drop from another linked computer
        rec = await ct.receive_from_peer({
            "kind": "drop", "name": "build.log", "from": "Office Linux",
            "data_b64": base64.b64encode(b"all tests passed").decode(),
        }, "Office Linux")
        assert ct.drop_path(rec["id"]).read_bytes() == b"all tests passed"

        # Delete removes file
        await ct.delete_drop(dropped["id"])
        assert not p.exists()

    asyncio.run(go())


def test_continuity_tool_and_security_gate(tmp_path, monkeypatch):
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    records = Records(home)
    ct = Continuity(home, "Amir-Mac", _FakePeers(), lambda _: asyncio.sleep(0), records.audit)
    b = Butler(home, work, "amir", lambda _: asyncio.sleep(0), records)
    b.continuity = ct
    tools = {t.name: t for t in b.tool_list}

    async def go():
        assert isinstance(await b._can_use_tool(CONTINUITY_DROP, {"do": "list"}, None), PermissionResultAllow)
        b.rule = {"name": "Morning"}
        assert isinstance(await b._can_use_tool(CONTINUITY_DROP, {"do": "drop_file"}, None), PermissionResultDeny)
        b.rule = None

        # Refuses dropping Alfred's own config files
        secret = home / "auth.json"
        secret.write_text("{}")
        bad = await tools["continuity_drop"].handler({"do": "drop_file", "path": str(secret)})
        assert bad.get("is_error") and "stay on this computer" in bad["content"][0]["text"]

        # Dropping a normal project file succeeds
        doc = work / "notes.txt"
        doc.write_text("hello")
        ok = await tools["continuity_drop"].handler({"do": "drop_file", "path": str(doc)})
        assert not ok.get("is_error") and "Dropped notes.txt" in ok["content"][0]["text"]

    asyncio.run(go())
