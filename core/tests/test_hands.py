"""Alfred at the mouse and keyboard (hands.py): the person comes first, and nobody else can start him."""
import asyncio
import stat
import sys
from pathlib import Path

import pytest
from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny

from alfredo import hands as H
from alfredo.brain import HANDS_ACT, HANDS_START, HANDS_WAIT, Butler, approval_text, describe_tool
from alfredo.records import Records

FAKE = Path(__file__).with_name("fake_hands.py")
TYPE = [{"do": "click", "x": 1, "y": 2}, {"do": "type", "text": "hello"}]


@pytest.fixture
def made(tmp_path, monkeypatch):
    monkeypatch.setattr(H, "PATIENCE", 0.5)
    monkeypatch.setattr(H, "BUMP", 0.5)
    monkeypatch.setattr(H, "TICK", 0.05)
    monkeypatch.setattr(H.Hands, "missing", lambda self: "")
    seen = []

    async def broadcast(ev):
        seen.append(ev)
    records = Records(tmp_path)
    b = Butler(tmp_path, tmp_path, "sam", broadcast, records)
    b.hands = H.Hands(tmp_path, broadcast, FAKE, sys.executable)
    return b, seen


def test_a_session_from_start_to_end(made, tmp_path):
    b, seen = made

    async def go():
        got = await b.hands.start("Fill in the form")
        assert got["image"] and b.hands.live and b.hands.screens == 2
        pic, text = await b.hands.act(TYPE)
        assert pic and "Did 2 of 2" in text and not b.hands.acting
        await b.hands.stop()
        assert not b.hands.live and b.hands.proc is None
        with pytest.raises(H.HandsError):
            await b.hands.act(TYPE)
        await b.hands.start("Again")
        await b.hands.stop()
    asyncio.run(go())
    assert [e["state"] for e in seen if e["type"] == "hands"][:2] == ["starting", "on"] and seen[-1]["state"] == "off"
    assert "after-after-none" in b.hands.file.read_text()  # each answer's token is used the next time
    assert stat.S_IMODE(b.hands.file.stat().st_mode) == 0o600


def test_the_person_uses_the_mouse_and_lets_go(made):
    b, seen = made

    async def go():
        await b.hands.start("x")
        for n in range(5):   # however often
            pic, text = await b.hands.act([TYPE[0], {"do": "type", "text": "person"}])
            assert pic and "after 1 of 2" in text and "go on from there" in text and b.hands.state == "on"
        await b.hands.stop()
    asyncio.run(go())
    assert "paused" in [e.get("state") for e in seen]


def test_how_soon_he_goes_on_depends_on_what_they_did():
    ok = H._let_go
    assert not ok({"idle": 0.4, "changed": 0}, 0.6) and ok({"idle": 0.8, "changed": 0}, 1.0)        # a bump
    assert not ok({"idle": 0.6, "changed": 0.5}, 9) and ok({"idle": 1.2, "changed": 0.5}, 9)        # picked something
    assert not ok({"idle": 1.4, "changed": 0.01}, 9) and ok({"idle": 2.1, "changed": 0.01}, 9)      # maybe still at it
    assert not ok({"idle": None, "changed": 0}, 1.0) and ok({"idle": None, "changed": 0}, 2.1)


def test_he_waits_for_what_only_the_person_can_do(made, monkeypatch):
    b, seen = made
    monkeypatch.setattr(H, "DONE", 0.1)

    async def go():
        with pytest.raises(H.HandsError):
            await b.hands.wait_for_person("x")
        await b.hands.start("Sign in")
        pic, text = await b.hands.wait_for_person("Type your password")
        assert pic and "go straight on" in text and b.hands.state == "on" and not b.hands.need
        monkeypatch.setattr(H, "WAIT", 0.0)   # nobody came
        pic, text = await b.hands.wait_for_person("Type your password")
        assert pic and "Nothing has happened yet" in text and b.hands.live
        monkeypatch.setattr(H, "WAIT", 60.0)
        monkeypatch.setattr(H, "DONE", 1e9)
        monkeypatch.setattr(H, "UNSURE", 1e9)
        t = asyncio.create_task(b.hands.wait_for_person("Type your password"))
        await asyncio.sleep(0.2)
        assert (await b._can_use_tool(HANDS_WAIT, {"need": "x"}, None)).behavior == "allow" and not t.done()
        await b.hands.stop("The person pressed Stop.")   # Stop works while he waits
        pic, text = await asyncio.wait_for(t, 3)
        assert pic is None and not b.hands.live
    asyncio.run(go())
    assert ("waiting", "Type your password") in [(e.get("state"), e.get("need")) for e in seen]


def test_all_screens_at_once_and_the_tools_at_hand(made):
    b, _ = made
    tools = {t.name: t for t in b.tool_list}

    async def go():
        got = await tools["use_computer"].handler({"goal": "x"})
        await b.hands.stop()
        return got
    assert [c["type"] for c in asyncio.run(go())["content"]] == ["text", "image", "text", "image"]
    from alfredo import brain
    from claude_agent_sdk import SdkMcpTool  # noqa: F401
    import claude_agent_sdk as sdk
    real, seen = sdk._build_meta, {}
    make = brain.create_sdk_mcp_server
    brain.create_sdk_mcp_server = lambda **k: seen.update({t.name: sdk._build_meta(t) for t in k["tools"]})
    try:
        brain._tool_server(b.tool_list)
    finally:
        brain.create_sdk_mcp_server = make
    assert seen["computer"]["anthropic/alwaysLoad"] and not (seen["crew_list"] or {}).get("anthropic/alwaysLoad") and sdk._build_meta is real


def test_the_person_takes_over_and_speaks(made):
    b, _ = made

    async def go():
        await b.hands.start("x")
        t = asyncio.create_task(b.hands.act([{"do": "type", "text": "person"}]))
        await asyncio.sleep(0.2)
        b.hands.talking(True)          # still holding the talk button when the pause would have run out
        await asyncio.sleep(0.7)
        assert not t.done()
        b.hands.steer("the blue one, not the red")
        pic, text = await t
        assert pic and "the blue one" in text and b.hands.state == "on"
        b.hands.steer("wait, scroll up first")   # said between two steps: what was planned isn't done
        pic, text = await b.hands.act(TYPE)
        assert pic and "Nothing was done yet" in text and "scroll up" in text and b.hands.steps == 1
        await b.hands.stop()
    asyncio.run(go())


def test_stopping_the_desktops_sharing_sign_ends_it(made):
    b, _ = made

    async def go():
        await b.hands.start("x")
        with pytest.raises(H.HandsError, match="stopped the screen sharing"):
            await b.hands.act([{"do": "type", "text": "sign"}])
        await asyncio.sleep(0.2)
        assert not b.hands.live
    asyncio.run(go())


def test_a_look_at_the_screen_needs_no_screenshot_program(made, tmp_path, monkeypatch):
    from alfredo import desktop
    b, seen = made
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-9")
    monkeypatch.setattr(desktop, "_platform", lambda: "linux")
    monkeypatch.setattr(desktop.shutil, "which", lambda *_: None)
    monkeypatch.setattr(desktop, "PEEK", b.hands.peek)
    got = asyncio.run(desktop.capture_screen(tmp_path))
    assert got["mime"] == "image/jpeg" and Path(got["path"]).read_bytes() == b"hi"
    assert not b.hands.live and not [e for e in seen if e["type"] == "hands"]


def test_missing_parts_are_named(made, tmp_path):
    b, _ = made
    b.hands.helper = tmp_path / "h.py"
    b.hands.helper.write_text("print('{\"event\": \"missing\", \"what\": \"No module named PIL\"}', flush=True)")
    with pytest.raises(H.HandsError, match="No module named PIL.*sudo .*tools"):
        asyncio.run(b.hands.start("x"))
    assert not b.hands.live


def test_a_new_tool_is_never_a_hard_dependency():
    """Installed Alfreds update with plain dpkg: a Depends they don't have would leave them half installed."""
    sh = (Path(__file__).parents[2] / "packaging" / "release.sh").read_text()
    line = next(x for x in sh.splitlines() if x.startswith("Depends:"))
    assert line == ("Depends: python3-gi, gir1.2-webkit2-4.1, sudo, systemd, libpango-1.0-0, libpangoft2-1.0-0, fonts-dejavu-core")


def test_at_most_so_many_steps(made, monkeypatch):
    b, _ = made
    monkeypatch.setattr(H, "MAX_STEPS", 2)

    async def go():
        await b.hands.start("x")
        await b.hands.act([]), await b.hands.act([])
        pic, text = await b.hands.act([])
        assert pic is None and "2 steps" in text and not b.hands.live
    asyncio.run(go())


def test_who_may_start_it_and_what_asks(made):
    b, seen = made

    async def answered(name, data, allow=True):
        t = asyncio.create_task(b._can_use_tool(name, data, None))
        await asyncio.sleep(0.05)
        asked = bool(b.pending)
        if asked:
            b.answer(next(iter(b.pending)), allow)
        return asked, await t

    async def go():
        for access, asks in (("ask", True), ("risky", True), ("full", False)):
            b.records.set_access(access)
            asked, got = await answered(HANDS_START, {"goal": "Order paper"})
            assert asked is asks and isinstance(got, PermissionResultAllow), access
        await b.hands.start("Order paper")
        assert (await answered(HANDS_ACT, {"actions": TYPE}))[0] is False
        asked, got = await answered(HANDS_ACT, {"actions": TYPE, "confirm": "Place the order"}, False)
        assert asked and isinstance(got, PermissionResultDeny) and b.hands.state == "on"
        b.heard_others = True    # a teammate's words are in this turn: every step asks, even with full access
        assert (await answered(HANDS_ACT, {"actions": TYPE}))[0] is True
        b.heard_others = False
        await b.hands.stop()
        b.rule = {"name": "Morning"}
        for n in (HANDS_START, HANDS_ACT):
            asked, got = await answered(n, {"goal": "x", "actions": []})
            assert not asked and isinstance(got, PermissionResultDeny)
        b.rule, b.hands = None, None   # any other conversation (team, crew) has none
        assert isinstance((await answered(HANDS_START, {"goal": "x"}))[1], PermissionResultDeny)
    asyncio.run(go())
    assert approval_text(HANDS_ACT, {"actions": TYPE, "confirm": "Place the order"}) == ("Place the order", 'click, type "hello"')
    assert describe_tool(HANDS_START, {"goal": "Order paper"}) == ("Started using the computer", "Order paper")


def test_words_steer_him_only_while_hes_at_it(made):
    b, seen = made

    async def go():
        await b.say("first", "c1")
        assert b.queue.qsize() == 1
        await b.hands.start("x")
        b.busy = True
        await b.say("not that one", "c1")
        assert b.queue.qsize() == 1 and b.hands.said == ["not that one"]
        assert [e["text"] for e in seen if e["type"] == "user"] == ["not that one"]
        await b.interrupt()
        assert not b.hands.live and b.hands.leftover() == ["not that one"]
    asyncio.run(go())


def test_his_own_click_cant_loosen_anything(tmp_path, monkeypatch):
    monkeypatch.setenv("ALFREDO_HOME", str(tmp_path))
    monkeypatch.setenv("ALFREDO_WORKDIR", str(tmp_path))
    monkeypatch.setenv("ALFREDO_WATCH_CLUSTER", "off")
    from fastapi.testclient import TestClient
    from alfredo import server
    monkeypatch.setattr(server, "_device", lambda r, **k: {"kind": r.headers.get("x-kind", "desktop"), "name": "x"})
    monkeypatch.setattr(server.records, "set_access", lambda v: None)
    c = TestClient(server.app)
    assert c.put("/api/access", json={"access": "full"}).status_code == 200
    monkeypatch.setattr(server.hands, "state", "on")
    assert c.put("/api/access", json={"access": "full"}).status_code == 409
    assert c.put("/api/access", json={"access": "full"}, headers={"x-kind": "phone"}).status_code == 200
    monkeypatch.setattr(server.hands, "acting", True)
    assert c.post("/api/approve", json={"id": "a", "allow": True}).status_code == 409
    assert c.post("/api/approve", json={"id": "a", "allow": False}).status_code == 200


def test_macos_platform_support_and_missing(tmp_path, monkeypatch):
    async def silent(_ev):
        pass

    app_dir = tmp_path / "app"
    app_dir.mkdir()
    bin_path = app_dir / "alfred-hands"
    bin_path.write_text("#!/bin/sh\nexit 0\n")
    bin_path.chmod(0o755)
    home_dir = tmp_path / "home"
    home_dir.mkdir()

    monkeypatch.setattr(H.sys, "platform", "darwin")
    monkeypatch.setattr(H, "MAC_HELPERS", (bin_path,))
    h = H.Hands(home_dir, silent)
    assert h.helper == bin_path and h.python == "" and h.missing() == ""

    # Missing binary and no swiftc -> actionable macOS install message
    monkeypatch.setattr(H, "MAC_HELPERS", (tmp_path / "nope",))
    monkeypatch.setattr(H.shutil, "which", lambda *_: None)
    h2 = H.Hands(home_dir, silent)
    assert "macos/install.sh" in h2.missing()

    # Windows platform support
    win_helper = app_dir / "alfred-hands.py"
    win_helper.write_text("# windows helper\n")
    monkeypatch.setattr(H.sys, "platform", "win32")
    monkeypatch.setattr(H, "WIN_HELPERS", (win_helper,))
    h_win = H.Hands(home_dir, silent)
    assert h_win.helper == win_helper and h_win.python == sys.executable and h_win.missing() == ""

    # Unsupported platform reports all three supported OSes
    monkeypatch.setattr(H.sys, "platform", "freebsd14")
    assert "Linux, macOS, and Windows" in h2.missing()


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS native helper test")
def test_native_macos_helper_end_to_end(tmp_path, monkeypatch):
    import shutil
    import subprocess

    if not shutil.which("swiftc"):
        pytest.skip("swiftc not available")
    binary = tmp_path / "alfred-hands"
    modcache = tmp_path / "swift-modcache"
    modcache.mkdir()
    r = subprocess.run(
        ["swiftc", "-O", "-module-cache-path", str(modcache), "-Xcc", f"-fmodules-cache-path={modcache}",
         "-o", str(binary), str(H.MAC_SRC)],
        capture_output=True, text=True,
    )
    assert r.returncode == 0, r.stderr

    monkeypatch.setenv("ALFREDO_HANDS_MOCK", "1")
    monkeypatch.setattr(H, "PATIENCE", 0.3)
    monkeypatch.setattr(H, "BUMP", 0.3)
    monkeypatch.setattr(H, "DONE", 0.1)
    monkeypatch.setattr(H, "TICK", 0.05)

    seen = []

    async def broadcast(ev):
        seen.append(ev)

    h = H.Hands(tmp_path, broadcast, binary, "")
    assert h.missing() == ""

    async def go():
        peeked = await h.peek()
        assert peeked["image"] and peeked["screens"] == 2 and not h.live

        got = await h.start("Open Chrome and Figma")
        assert got["guarded"] is True and got["screens"] == 2 and len(got["more"]) == 1 and h.live

        actions = [
            {"do": "move", "x": 100, "y": 200},
            {"do": "click", "x": 120, "y": 220},
            {"do": "double_click", "x": 120, "y": 220},
            {"do": "right_click", "x": 120, "y": 220},
            {"do": "middle_click", "x": 120, "y": 220},
            {"do": "drag", "x": 10, "y": 20, "to_x": 300, "to_y": 400},
            {"do": "scroll", "x": 200, "y": 200, "amount": -3},
            {"do": "scroll", "amount": 2, "sideways": True},
            {"do": "type", "text": "hello world"},
            {"do": "type", "text": "سلام دنیا"},
            {"do": "key", "text": "cmd+l"},
            {"do": "key", "text": "cmd++"},
            {"do": "key", "text": "shift+tab", "times": 2},
            {"do": "wait", "seconds": 0.05},
        ]
        pic, text = await h.act(actions, screen=2)
        assert pic and f"Did {len(actions)} of {len(actions)}" in text

        # Out of bounds, blocked command box, unknown key
        _, err_oob = await h.act([{"do": "click", "x": 9999, "y": 5}])
        assert "outside the 1280x800 picture" in err_oob
        _, err_box = await h.act([{"do": "key", "text": "alt+f2"}])
        assert "shell tool" in err_box
        _, err_key = await h.act([{"do": "key", "text": "cmd+boguskey"}])
        assert "don't know the key" in err_key

        # Person takeover & resume
        pic, text = await h.act([{"do": "click", "x": 10, "y": 10}, {"do": "type", "text": "person"}])
        assert pic and "after 1 of 2" in text and "go on from there" in text and h.state == "on"

        # Wait for person
        pic, text = await h.wait_for_person("Sign in to Figma")
        assert pic and "go straight on" in text and h.state == "on"

        await h.stop()
        assert not h.live and h.proc is None

    asyncio.run(go())
    assert "paused" in [e.get("state") for e in seen] and seen[-1]["state"] == "off"


def test_the_helper_carries_alfreds_app_id_so_allow_is_remembered(tmp_path, monkeypatch):
    """Portals before 1.19 know the app only from the systemd unit; xdg-desktop-portal's own pattern must read "alfredo"."""
    import re
    (tmp_path / "systemd").mkdir()
    (tmp_path / "systemd" / "private").touch()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setattr(H.shutil, "which", lambda name: "/usr/bin/systemd-run")
    cmd = H.as_app(["/usr/bin/python3", "alfred-hands"])
    assert cmd[:3] == ["/usr/bin/systemd-run", "--user", "--scope"] and cmd[-2:] == ["/usr/bin/python3", "alfred-hands"]
    unit = next(a for a in cmd if a.startswith("--unit=")).split("=", 1)[1]
    portal = r"^app-(?:[A-Za-z0-9]+\-)?(.+?)(?:\-[A-Za-z0-9]*)(?:\.scope|\.slice)$"  # xdp-utils.c, 1.18
    assert re.match(portal, unit).group(1) == H.APP_ID == "alfredo"
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "none"))
    assert H.as_app(["x"]) == ["x"]  # no user systemd: as before
