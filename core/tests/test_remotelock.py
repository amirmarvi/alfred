"""Cross-platform Remote Unlock, Auto-Re-Lock, RFB (Apple DH + VNC DES), and Windows Hands tests."""
from __future__ import annotations

import asyncio
import hashlib
import secrets
import socket
import struct
import sys
import threading
from pathlib import Path

import pytest
from claude_agent_sdk import PermissionResultAllow
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from alfredo import hands as H
from alfredo import remotelock as RL
from alfredo.brain import HANDS_START, Butler, approval_text
from alfredo.records import Records
from alfredo.vault import Vault

WIN_HELPER = Path(__file__).parents[2] / "windows" / "alfred-hands.py"
FAKE = Path(__file__).with_name("fake_hands.py")


# ---- Fake local RFB server to test real socket handshakes (Type 30 Apple DH & Type 2 VNC DES) ----

def _start_fake_rfb(monkeypatch, sec_type: int, expect_user: str = "", expect_pass: str = "", on_return=None):
    client_sock, conn = socket.socketpair()
    port = 5900
    got: dict = {}

    def fake_connect(addr, timeout=10.0):
        got["addr"] = addr
        return client_sock

    monkeypatch.setattr(RL.socket, "create_connection", fake_connect)

    def serve():
        with conn:
            conn.settimeout(5)
            conn.sendall(b"RFB 003.889\n")
            got["client_ver"] = conn.recv(12)
            conn.sendall(bytes([1, sec_type]))
            chosen = conn.recv(1)[0]
            got["chosen"] = chosen
            if chosen == 30:
                # 32-byte test prime (safe enough for fast unit test)
                prime_int = (1 << 255) - 19
                prime = prime_int.to_bytes(32, "big")
                gen = 2
                s_priv = 123456789
                s_pub = pow(gen, s_priv, prime_int).to_bytes(32, "big")
                conn.sendall(struct.pack(">HH", gen, 32) + prime + s_pub)
                payload = bytearray()
                while len(payload) < 128 + 32:
                    payload.extend(conn.recv(256))
                creds = bytes(payload[:128])
                c_pub = int.from_bytes(payload[128:160], "big")
                shared = pow(c_pub, s_priv, prime_int).to_bytes(32, "big")
                key = hashlib.md5(shared).digest()
                dec = Cipher(algorithms.AES(key), modes.ECB()).decryptor()
                plain = dec.update(creds) + dec.finalize()
                user = plain[:64].split(b"\x00", 1)[0].decode("utf-8")
                pw = plain[64:128].split(b"\x00", 1)[0].decode("utf-8")
                got["user"], got["pass"] = user, pw
                ok = (user == expect_user and pw == expect_pass)
                conn.sendall(struct.pack(">I", 0 if ok else 1))
                if not ok:
                    msg = b"Authentication failed"
                    conn.sendall(struct.pack(">I", len(msg)) + msg)
                    return
            elif chosen == 2:
                challenge = secrets.token_bytes(16)
                conn.sendall(challenge)
                resp = conn.recv(16)
                expected = RL._vnc_des_response(expect_pass, challenge)
                ok = (resp == expected)
                got["vnc_ok"] = ok
                conn.sendall(struct.pack(">I", 0 if ok else 1))
                if not ok:
                    return
            # ClientInit + ServerInit
            got["shared"] = conn.recv(1)
            name = b"TestDesktop"
            conn.sendall(b"\x00" * 20 + struct.pack(">I", len(name)) + name)
            if on_return is None:
                return
            # The lock screen: collect key presses until the viewer leaves.
            got["keys"], buf = [], b""
            while chunk := conn.recv(256):
                buf += chunk
                while len(buf) >= 8:
                    kind, down, _, sym = struct.unpack(">BBHI", buf[:8])
                    buf = buf[8:]
                    assert kind == 4
                    if down:
                        got["keys"].append(sym)
                        if sym == 0xFF0D:
                            on_return()

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    return port, got, t


def test_rfb_apple_diffie_hellman_unlock_and_wrong_password(monkeypatch):
    port, got, t = _start_fake_rfb(monkeypatch, 30, expect_user="amir", expect_pass="s3cr3t-mac!")
    via = RL.rfb_unlock_sync("127.0.0.1", port, "amir", "s3cr3t-mac!")
    t.join(timeout=3)
    assert via == "rfb:30" and got["user"] == "amir" and got["pass"] == "s3cr3t-mac!" and got["shared"] == b"\x01"

    port2, _, t2 = _start_fake_rfb(monkeypatch, 30, expect_user="amir", expect_pass="right")
    with pytest.raises(RL.RemoteLockError, match="Authentication failed"):
        RL.rfb_unlock_sync("127.0.0.1", port2, "amir", "wrong")
    t2.join(timeout=3)


def test_rfb_vnc_des_unlock_and_loopback_guard(monkeypatch):
    port, got, t = _start_fake_rfb(monkeypatch, 2, expect_pass="vncpass!")
    via = RL.rfb_unlock_sync("127.0.0.1", port, "", "vncpass!")
    t.join(timeout=3)
    assert via == "rfb:2" and got["vnc_ok"] is True

    with pytest.raises(RL.RemoteLockError, match="localhost"):
        RL.rfb_unlock_sync("192.168.1.50", 5900, "amir", "pw")


def test_password_is_never_typed_into_an_unlocked_desktop(monkeypatch):
    # unlocked from the start, and unlocked by hand while the password box is being woken
    for answers in ([False], [True, False]):
        port, got, t = _start_fake_rfb(monkeypatch, 30, expect_user="amir", expect_pass="mac-pw", on_return=lambda: None)
        done = threading.Event()
        RL.rfb_unlock_sync("127.0.0.1", port, "amir", "mac-pw", release=done, typed=lambda via, e=done: e.set(),
                           still_locked=lambda left=list(answers): left.pop(0))
        t.join(timeout=3)
        assert not [k for k in got["keys"] if k < 0x100 or k == 0xFF0D]


def test_remotelock_platform_flows_mac_linux_windows(tmp_path, monkeypatch):
    audits = []
    rl = RL.RemoteLock(tmp_path, lambda *a: audits.append(a))
    assert not rl.enabled and rl.auto_relock is True

    # 1. macOS unlock via local RFB (Apple DH) + auto-wait unlocked
    # The login alone doesn't clear the macOS lock: it opens once the password is typed and Return pressed.
    locked = [True]
    port, got, t = _start_fake_rfb(monkeypatch, 30, expect_user="amir", expect_pass="mac-pw",
                                   on_return=lambda: locked.__setitem__(0, False))
    rl.update({"enabled": True, "port": port, "method": "rfb"})
    monkeypatch.setattr(RL, "_platform", lambda: "darwin")

    async def fake_run(*args, **kw):
        return 0, "", ""

    async def fake_is_locked(self):
        return locked[0]

    monkeypatch.setattr(RL, "_run", fake_run)
    monkeypatch.setattr(RL.RemoteLock, "is_locked", fake_is_locked)
    msg = asyncio.run(rl.unlock("amir", "mac-pw"))
    # macOS locks again when the viewer leaves, so it stays until lock() hangs up
    t.join(timeout=1)
    assert t.is_alive()
    asyncio.run(rl.lock())
    t.join(timeout=3)
    assert not t.is_alive()
    assert "rfb:30" in msg and got["user"] == "amir"
    assert "".join(chr(k) for k in got["keys"] if k < 0x100) == "mac-pw" and got["keys"].count(0xFF0D) == 1

    # 2. Linux unlock via PAM-authenticated sudo loginctl unlock-session (password on stdin ONLY)
    monkeypatch.setattr(RL, "_platform", lambda: "linux")
    rl.update({"method": "loginctl"})
    monkeypatch.setattr(RL.shutil, "which", lambda cmd: f"/usr/bin/{cmd}")
    seen_cmds = []
    locked[0] = True

    async def fake_linux_run(*args, stdin_bytes=None, **kw):
        seen_cmds.append((args, stdin_bytes))
        if "unlock-session" in args:
            locked[0] = False
            assert stdin_bytes == b"lin-pw\n"
            assert all("lin-pw" not in str(a) for a in args)  # never in argv
        return 0, "42\n" if "list-sessions" in args else "", ""

    async def fake_sid():
        return "42"

    monkeypatch.setattr(RL, "_run", fake_linux_run)
    monkeypatch.setattr(RL, "_linux_session_id", fake_sid)
    msg_lin = asyncio.run(rl.unlock("amir", "lin-pw"))
    assert "Unlocked Linux session 42" in msg_lin

    # 3. Windows unlock via tscon fallback
    monkeypatch.setattr(RL, "_platform", lambda: "windows")
    rl.update({"method": "tscon"})
    locked[0] = True

    async def fake_win_sid():
        return 2

    async def fake_win_run(*args, **kw):
        if args and args[0] == "tscon":
            locked[0] = False
        return 0, "", ""

    monkeypatch.setattr(RL.RemoteLock, "_windows_session_id", staticmethod(fake_win_sid))
    monkeypatch.setattr(RL, "_run", fake_win_run)
    msg_win = asyncio.run(rl.unlock("amir", "win-pw"))
    assert "Unlocked Windows session 2" in msg_win


def test_use_computer_unlocks_with_vault_approval_and_relocks_on_stop(tmp_path, monkeypatch):
    monkeypatch.setattr(H.Hands, "missing", lambda self: "")
    events = []

    async def broadcast(ev):
        events.append(ev)

    records = Records(tmp_path)
    records.set_access("full")  # even with full access, unlocking a locked PC MUST ask!
    vault = Vault(tmp_path, broadcast, records.audit)
    vault.create("StrongMasterPass!2026")
    vault.save({
        "name": "Desktop Unlock",
        "kind": "login",
        "alfred": "ask",
        "fields": [
            {"name": "username", "value": "amir", "secret": False},
            {"name": "password", "value": "MyMacPass!99", "secret": True},
        ],
    })

    rl = RL.RemoteLock(tmp_path, records.audit)
    rl.update({"enabled": True, "auto_relock": True})

    state = {"locked": True, "unlocked_with": None, "relocked": 0}

    async def fake_is_locked():
        return state["locked"]

    async def fake_unlock(u, p):
        state["unlocked_with"] = (u, p)
        state["locked"] = False
        return "Unlocked Mac via rfb:30."

    async def fake_lock():
        state["locked"] = True
        state["relocked"] += 1
        return "Mac locked."

    monkeypatch.setattr(rl, "is_locked", fake_is_locked)
    monkeypatch.setattr(rl, "unlock", fake_unlock)
    monkeypatch.setattr(rl, "lock", fake_lock)

    b = Butler(tmp_path, tmp_path, "amir", broadcast, records)
    b.vault = vault
    b.remotelock = rl
    b.hands = H.Hands(tmp_path, broadcast, FAKE, sys.executable)
    b.hands.on_relock = rl.lock
    tools = {t.name: t for t in b.tool_list}

    async def go():
        # Gate MUST ask with high risk even when access == "full"
        t = asyncio.create_task(b._can_use_tool(HANDS_START, {"goal": "Export Figma frame"}, None))
        await asyncio.sleep(0.05)
        assert b.pending, "Expected high-risk approval prompt for remote unlock"
        pid = next(iter(b.pending))
        b.answer(pid, True)
        res = await t
        assert isinstance(res, PermissionResultAllow)

        # Calling use_computer unlocks via Vault, sets relock=True, starts hands
        out = await tools["use_computer"].handler({"goal": "Export Figma frame"})
        assert "Unlocked remotely; will re-lock automatically" in out["content"][0]["text"]
        assert state["unlocked_with"] == ("amir", "MyMacPass!99")
        assert state["locked"] is False and b.hands.relock is True

        # Stopping hands automatically re-locks!
        await b.hands.stop()
        assert state["locked"] is True and state["relocked"] == 1 and b.hands.relock is False

    asyncio.run(go())
    assert approval_text(HANDS_START, {"goal": "Export", "_unlock": True})[0] == "Unlock this computer and use it"


def test_windows_hands_helper_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setenv("ALFREDO_HANDS_MOCK", "1")
    monkeypatch.setattr(H, "PATIENCE", 0.3)
    monkeypatch.setattr(H, "BUMP", 0.3)
    monkeypatch.setattr(H, "DONE", 0.1)
    monkeypatch.setattr(H, "TICK", 0.05)
    monkeypatch.setattr(H.Hands, "missing", lambda self: "")

    seen = []

    async def broadcast(ev):
        seen.append(ev)

    h = H.Hands(tmp_path, broadcast, WIN_HELPER, sys.executable)

    async def go():
        peeked = await h.peek()
        assert peeked["image"] and peeked["screens"] == 2 and not h.live

        got = await h.start("Edit video on Windows")
        assert got["guarded"] is True and got["screens"] == 2 and len(got["more"]) == 1 and h.live

        actions = [
            {"do": "move", "x": 100, "y": 150},
            {"do": "click", "x": 120, "y": 180},
            {"do": "double_click", "x": 120, "y": 180},
            {"do": "right_click", "x": 120, "y": 180},
            {"do": "drag", "x": 10, "y": 20, "to_x": 300, "to_y": 350},
            {"do": "scroll", "x": 200, "y": 200, "amount": -3},
            {"do": "scroll", "amount": 2, "sideways": True},
            {"do": "type", "text": "hello windows"},
            {"do": "type", "text": "سلام ویندوز"},
            {"do": "key", "text": "ctrl+l"},
            {"do": "key", "text": "ctrl++"},
            {"do": "key", "text": "win"},
            {"do": "wait", "seconds": 0.05},
        ]
        pic, text = await h.act(actions, screen=2)
        assert pic and f"Did {len(actions)} of {len(actions)}" in text

        _, err_oob = await h.act([{"do": "click", "x": 9999, "y": 5}])
        assert "outside the 1280x800 picture" in err_oob
        _, err_box = await h.act([{"do": "key", "text": "alt+f2"}])
        assert "shell tool" in err_box

        # Takeover & resume
        pic, text = await h.act([{"do": "click", "x": 10, "y": 10}, {"do": "type", "text": "person"}])
        assert pic and "after 1 of 2" in text and "go on from there" in text

        # Wait for person
        pic, text = await h.wait_for_person("Confirm export")
        assert pic and "go straight on" in text

        await h.stop()
        assert not h.live

    asyncio.run(go())
    assert "paused" in [e.get("state") for e in seen] and seen[-1]["state"] == "off"


def test_remotelock_api_blocks_desktop_edits_while_hands_live(tmp_path, monkeypatch):
    monkeypatch.setenv("ALFREDO_HOME", str(tmp_path))
    monkeypatch.setenv("ALFREDO_WORKDIR", str(tmp_path))
    monkeypatch.setenv("ALFREDO_WATCH_CLUSTER", "off")
    from fastapi.testclient import TestClient
    from alfredo import server

    monkeypatch.setattr(server, "_device", lambda r, **k: {"kind": r.headers.get("x-kind", "desktop"), "name": "x"})
    c = TestClient(server.app)

    r = c.get("/api/remotelock")
    assert r.status_code == 200 and "setup_hint" in r.json()

    monkeypatch.setattr(server.hands, "state", "on")
    assert c.put("/api/remotelock", json={"enabled": True}).status_code == 409
    assert c.put("/api/remotelock", json={"enabled": True}, headers={"x-kind": "phone"}).status_code == 200
    monkeypatch.setattr(server.hands, "state", "off")
