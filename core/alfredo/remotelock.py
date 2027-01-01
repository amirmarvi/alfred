"""Cross-platform remote lock-state detection, sanctioned unlock, and automatic re-lock.

Works on macOS, Linux, and Windows using documented OS mechanisms and credentials kept strictly
inside Alfred's encrypted Vault (never stored in plaintext, never exposed to any AI brain):

- macOS:
    - Lock state: CGSessionCopyCurrentDictionary (via `alfred-hands --lock-state`, fallback `ioreg`).
    - Unlock: Apple's built-in Screen Sharing (RFB on 127.0.0.1:5900 — Apple Diffie-Hellman type 30
      using macOS username + password, or VNC type 2 password auth).
    - Lock: `alfred-hands --lock` (`SACLockScreenImmediate`), fallback `pmset displaysleepnow`.
- Linux:
    - Lock state: `loginctl show-session <id> -p LockedHint`, fallback GNOME/freedesktop ScreenSaver D-Bus.
    - Unlock: Local RFB/VNC on 127.0.0.1:5900 if active, else PAM-authenticated `sudo -S -k loginctl unlock-session <id>`
      (password passed exclusively on stdin, never in argv/env).
    - Lock: `loginctl lock-session`, fallback ScreenSaver D-Bus `Lock`.
- Windows:
    - Lock state: Win32 `OpenInputDesktop` / `LogonUI.exe` check.
    - Unlock: Local RFB/VNC on 127.0.0.1:5900 if active, else official `tscon <session_id> /dest:console /password:<pw>`
      (when elevated) or a user-configured `AlfredUnlock` scheduled task.
    - Lock: Win32 `LockWorkStation` / `rundll32.exe user32.dll,LockWorkStation`.

Security rules:
- Off by default (`enabled: false`); opt-in via `HOME/remotelock.json` (0600).
- Strictly loopback (`127.0.0.1` / `::1`) for RFB unlock connections.
- Never logs or includes passwords in errors or audit records.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import secrets
import shutil
import socket
import struct
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
try:
    from cryptography.hazmat.decrepit.ciphers.algorithms import TripleDES as _TripleDES
except ImportError:
    _TripleDES = algorithms.TripleDES

LOOPBACK = {"127.0.0.1", "localhost", "::1"}
METHODS = ("auto", "rfb", "loginctl", "tscon")
DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "vault_item": "Desktop Unlock",
    "auto_relock": True,
    "host": "127.0.0.1",
    "port": 5900,
    "method": "auto",
}


class RemoteLockError(RuntimeError):
    """Safe user-facing error; never contains secrets."""


def _platform() -> str:
    if sys.platform == "darwin":
        return "darwin"
    if sys.platform.startswith("linux"):
        return "linux"
    if sys.platform.startswith("win"):
        return "windows"
    return sys.platform


def _mac_helper() -> Path | None:
    root = Path(__file__).resolve().parents[2]
    for p in (
        Path.home() / "Applications" / "Alfred.app" / "Contents" / "MacOS" / "alfred-hands",
        Path("/Applications/Alfred.app/Contents/MacOS/alfred-hands"),
        root / "macos" / "alfred-hands",
    ):
        if p.is_file() and os.access(p, os.X_OK):
            return p
    return None


async def _run(*args: str, stdin_bytes: bytes | None = None, timeout: float = 10.0) -> tuple[int, str, str]:
    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.PIPE if stdin_bytes is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except OSError as e:
        return 127, "", str(e)
    try:
        out, err = await asyncio.wait_for(proc.communicate(stdin_bytes), timeout)
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        return 124, "", "Timed out."
    return (
        int(proc.returncode or 0),
        (out or b"").decode("utf-8", "replace"),
        (err or b"").decode("utf-8", "replace"),
    )


# ---- RFB / VNC / Apple Diffie-Hellman (Type 30) + Standard VNC (Type 2) ----

def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise RemoteLockError("Local screen sharing closed the connection during authentication.")
        buf.extend(chunk)
    return bytes(buf)


def _vnc_bit_reverse_key(password: str) -> bytes:
    """Standard RFB Type 2 DES key: 8 bytes padded with NUL, each byte bit-reversed."""
    raw = password.encode("latin-1", "ignore")[:8].ljust(8, b"\x00")
    out = bytearray(8)
    for i, b in enumerate(raw):
        r = 0
        for bit in range(8):
            if b & (1 << bit):
                r |= 1 << (7 - bit)
        out[i] = r
    return bytes(out)


def _vnc_des_response(password: str, challenge: bytes) -> bytes:
    """Encrypt 16-byte VNC challenge with single DES-ECB (TripleDES with K||K||K)."""
    if len(challenge) != 16:
        raise RemoteLockError("Invalid VNC challenge length.")
    k = _vnc_bit_reverse_key(password)
    enc = Cipher(_TripleDES(k + k + k), modes.ECB()).encryptor()
    return enc.update(challenge) + enc.finalize()


def _ard_dh_payload(generator: int, prime: bytes, server_pub: bytes, username: str, password: str) -> tuple[bytes, bytes]:
    """Build Apple Remote Desktop / Screen Sharing (RFB Type 30) encrypted credentials + client pubkey."""
    key_len = len(prime)
    if key_len < 16 or key_len > 1024 or len(server_pub) != key_len:
        raise RemoteLockError("Unexpected Diffie-Hellman parameters from Screen Sharing.")
    p_int = int.from_bytes(prime, "big")
    spub_int = int.from_bytes(server_pub, "big")
    if p_int <= 2 or spub_int <= 1 or spub_int >= p_int:
        raise RemoteLockError("Invalid Diffie-Hellman group from Screen Sharing.")

    priv_int = int.from_bytes(secrets.token_bytes(key_len), "big") % (p_int - 2) + 1
    client_pub = pow(generator, priv_int, p_int).to_bytes(key_len, "big")
    shared = pow(spub_int, priv_int, p_int).to_bytes(key_len, "big")
    aes_key = hashlib.md5(shared).digest()  # RFB Type 30 spec uses MD5(shared) -> AES-128-ECB

    u = username.encode("utf-8")[:63] + b"\x00"
    u_block = u + secrets.token_bytes(64 - len(u))
    pw = password.encode("utf-8")[:63] + b"\x00"
    pw_block = pw + secrets.token_bytes(64 - len(pw))

    enc = Cipher(algorithms.AES(aes_key), modes.ECB()).encryptor()
    creds = enc.update(u_block + pw_block) + enc.finalize()
    return creds, client_pub


def _rfb_port_open(host: str, port: int, timeout: float = 0.6) -> bool:
    if host not in LOOPBACK:
        return False
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def _rfb_key(sock: socket.socket, keysym: int) -> None:
    sock.sendall(struct.pack(">BBHI", 4, 1, 0, keysym))
    time.sleep(0.012)
    sock.sendall(struct.pack(">BBHI", 4, 0, 0, keysym))
    time.sleep(0.012)


def _rfb_type_password(sock: socket.socket, password: str, still_locked: Callable[[], bool]) -> bool:
    """Type the password into the lock screen's own box, once, the way a person at a viewer would.

    `still_locked` is asked right before the first character: on an unlocked desktop these keys would land
    in whatever app is in front, so then nothing is typed.
    """
    if not still_locked():
        return False
    _rfb_key(sock, 0xFFE1)  # Shift: wakes the password box, types nothing
    time.sleep(1.0)
    for _ in range(24):  # clear anything half-typed
        _rfb_key(sock, 0xFF08)
    if not still_locked():
        return False
    for ch in password:
        cp = ord(ch)
        _rfb_key(sock, cp if cp < 0x100 else 0x01000000 | cp)
    _rfb_key(sock, 0xFF0D)  # Return
    return True


def _rfb_stay(sock: socket.socket, release: threading.Event) -> None:
    """Keep the viewer attached until `release` is set or the server hangs up."""
    sock.settimeout(0.5)
    while not release.is_set():
        try:
            if not sock.recv(65536):
                return
        except socket.timeout:
            continue
        except OSError:
            return


def rfb_unlock_sync(host: str, port: int, username: str, password: str, timeout: float = 10.0,
                    release: threading.Event | None = None,
                    still_locked: Callable[[], bool] | None = None,
                    typed: Callable[[str], None] | None = None) -> str:
    """Authenticate to a local RFB/Screen Sharing server (127.0.0.1) to unlock the desktop session.

    Supports RFB 3.8 security types:
      - 30: Apple Diffie-Hellman (macOS Screen Sharing username + password)
      - 2:  VNC Authentication (DES challenge-response)
      - 1:  None (loopback only)

    With `still_locked` and `release` (macOS), the login only attaches a viewer to the lock screen, so the password
    is then typed into it, and this call blocks, staying attached, until `release` is set: macOS locks again
    the moment the viewer that unlocked it leaves. `typed` is told once the password has gone in.
    """
    if host not in LOOPBACK:
        raise RemoteLockError("Remote unlock RFB connections are restricted to localhost (127.0.0.1) only.")
    try:
        sock = socket.create_connection((host, int(port)), timeout=timeout)
    except OSError:
        raise RemoteLockError(
            f"Local Screen Sharing / VNC is not listening on {host}:{port}."
        ) from None

    with sock:
        sock.settimeout(timeout)
        banner = _recv_exact(sock, 12)
        if not banner.startswith(b"RFB "):
            raise RemoteLockError("Unexpected banner from local Screen Sharing port.")
        # Always negotiate RFB 3.8 (supported by macOS Screen Sharing, TigerVNC, TightVNC, GNOME).
        sock.sendall(b"RFB 003.008\n")

        n_types = _recv_exact(sock, 1)[0]
        if n_types == 0:
            reason_len = struct.unpack(">I", _recv_exact(sock, 4))[0]
            reason = _recv_exact(sock, min(reason_len, 512)).decode("utf-8", "replace").strip()
            raise RemoteLockError(reason or "Local Screen Sharing refused the connection.")
        sec_types = list(_recv_exact(sock, n_types))

        chosen = 0
        if 30 in sec_types and username and password:
            chosen = 30
        elif 2 in sec_types and password:
            chosen = 2
        elif 30 in sec_types:
            raise RemoteLockError("Screen Sharing requires both username and password in the Vault item.")
        elif 1 in sec_types:
            chosen = 1
        else:
            raise RemoteLockError(
                f"Local Screen Sharing offered unsupported security types ({sec_types}). "
                "Enable standard Screen Sharing or VNC password authentication."
            )

        sock.sendall(bytes([chosen]))

        if chosen == 30:
            gen, key_len = struct.unpack(">HH", _recv_exact(sock, 4))
            prime = _recv_exact(sock, key_len)
            server_pub = _recv_exact(sock, key_len)
            creds, client_pub = _ard_dh_payload(gen, prime, server_pub, username, password)
            sock.sendall(creds + client_pub)
        elif chosen == 2:
            challenge = _recv_exact(sock, 16)
            sock.sendall(_vnc_des_response(password, challenge))

        result = struct.unpack(">I", _recv_exact(sock, 4))[0]
        if result != 0:
            reason = ""
            try:
                rlen = struct.unpack(">I", _recv_exact(sock, 4))[0]
                if 0 < rlen <= 512:
                    reason = _recv_exact(sock, rlen).decode("utf-8", "replace").strip()
            except Exception:
                pass
            raise RemoteLockError(
                reason or "Desktop unlock authentication failed. Check the username and password in your Vault item."
            )

        # ClientInit (shared = 1) -> read ServerInit header so the session fully attaches and unlocks.
        sock.sendall(b"\x01")
        try:
            srv_init = _recv_exact(sock, 24)
            name_len = struct.unpack(">I", srv_init[20:24])[0]
            if 0 < name_len <= 1024:
                _recv_exact(sock, name_len)
        except Exception:
            return f"rfb:{chosen}"
        if still_locked is not None and release is not None:
            try:
                _rfb_type_password(sock, password, still_locked)
            except OSError:
                raise RemoteLockError("Local Screen Sharing closed the connection before the Mac was unlocked.") from None
            if typed:
                typed(f"rfb:{chosen}")
            _rfb_stay(sock, release)
        return f"rfb:{chosen}"


# ---- Platform-specific lock-state, unlock, and lock ----

async def _linux_session_id() -> str:
    sid = os.environ.get("XDG_SESSION_ID", "").strip()
    if sid:
        return sid
    user = os.environ.get("USER", "").strip()
    code, out, _ = await _run("loginctl", "list-sessions", "--no-legend")
    if code == 0:
        best = ""
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 3 and (not user or parts[2] == user):
                cand = parts[0]
                c2, info, _ = await _run("loginctl", "show-session", cand, "-p", "Type", "-p", "State", "--value")
                if c2 == 0 and any(t in info for t in ("wayland", "x11")):
                    if "active" in info:
                        return cand
                    best = best or cand
        if best:
            return best
    return ""


async def is_locked(plat: str | None = None) -> bool:
    """True when the local desktop session is currently locked."""
    p = plat or _platform()
    if p == "darwin":
        helper = _mac_helper()
        if helper:
            code, out, _ = await _run(str(helper), "--lock-state", timeout=5.0)
            if code == 0:
                try:
                    return bool(json.loads(out).get("locked"))
                except ValueError:
                    pass
        code, out, _ = await _run("ioreg", "-n", "Root", "-d1", "-a", timeout=5.0)
        if code == 0:
            return "CGSSessionScreenIsLocked" in out and "<true/>" in out.split("CGSSessionScreenIsLocked", 1)[1][:80]
        return False

    if p == "linux":
        sid = await _linux_session_id()
        if sid:
            code, out, _ = await _run("loginctl", "show-session", sid, "-p", "LockedHint", "--value", timeout=5.0)
            if code == 0 and out.strip():
                return out.strip().lower() == "yes"
        for dest, path in (
            ("org.gnome.ScreenSaver", "/org/gnome/ScreenSaver"),
            ("org.freedesktop.ScreenSaver", "/org/freedesktop/ScreenSaver"),
        ):
            code, out, _ = await _run(
                "gdbus", "call", "--session", "--dest", dest,
                "--object-path", path, "--method", f"{dest}.GetActive",
                timeout=4.0,
            )
            if code == 0 and "true" in out.lower():
                return True
        return False

    if p == "windows":
        if sys.platform.startswith("win"):
            return await asyncio.to_thread(_win_is_locked_sync)
        return False

    return False


def _win_is_locked_sync() -> bool:
    import ctypes
    user32 = ctypes.windll.user32
    DESKTOP_SWITCHDESKTOP = 0x0100
    hdesk = user32.OpenInputDesktop(0, False, DESKTOP_SWITCHDESKTOP)
    if not hdesk:
        return True
    try:
        UOI_NAME = 2
        buf = ctypes.create_unicode_buffer(256)
        needed = ctypes.c_uint(0)
        ok = user32.GetUserObjectInformationW(hdesk, UOI_NAME, buf, ctypes.sizeof(buf), ctypes.byref(needed))
        if ok and buf.value.lower() != "default":
            return True
    finally:
        user32.CloseDesktop(hdesk)
    return False


async def lock_screen(plat: str | None = None) -> str:
    """Lock the computer immediately using the OS's native lock command."""
    p = plat or _platform()
    if p == "darwin":
        helper = _mac_helper()
        if helper:
            code, _, _ = await _run(str(helper), "--lock", timeout=5.0)
            if code == 0:
                return "Mac locked."
        code, _, err = await _run("pmset", "displaysleepnow", timeout=5.0)
        if code != 0:
            raise RemoteLockError(err.strip() or "Could not lock Mac.")
        return "Mac locked."

    if p == "linux":
        sid = await _linux_session_id()
        args = ["loginctl", "lock-session", sid] if sid else ["loginctl", "lock-session"]
        code, _, err = await _run(*args, timeout=5.0)
        if code != 0:
            code2, _, err2 = await _run(
                "gdbus", "call", "--session", "--dest", "org.gnome.ScreenSaver",
                "--object-path", "/org/gnome/ScreenSaver", "--method", "org.gnome.ScreenSaver.Lock",
                timeout=5.0,
            )
            if code2 != 0:
                raise RemoteLockError((err or err2).strip() or "Could not lock Linux session.")
        return "Linux session locked."

    if p == "windows":
        if sys.platform.startswith("win"):
            import ctypes
            if ctypes.windll.user32.LockWorkStation():
                return "Windows locked."
        code, _, err = await _run("rundll32.exe", "user32.dll,LockWorkStation", timeout=5.0)
        if code != 0:
            raise RemoteLockError(err.strip() or "Could not lock Windows.")
        return "Windows locked."

    raise RemoteLockError(f"Locking isn't supported on {p}.")


def setup_hint(plat: str | None = None) -> str:
    p = plat or _platform()
    if p == "darwin":
        return (
            "1) Enable Screen Sharing in System Settings -> General -> Sharing -> Screen Sharing. "
            "2) Save your Mac login (username & password) in Alfred's Vault as 'Desktop Unlock'. "
            "3) Enable Remote Unlock in Alfred settings."
        )
    if p == "linux":
        return (
            "1) Save your Linux login (username & password) in Alfred's Vault as 'Desktop Unlock' "
            "(used with PAM-authenticated `sudo loginctl unlock-session`, or local VNC on 127.0.0.1:5900). "
            "2) Enable Remote Unlock in Alfred settings."
        )
    if p == "windows":
        return (
            "1) Enable a local loopback VNC service (127.0.0.1:5900) OR run Alfred elevated / configure "
            "an elevated 'AlfredUnlock' scheduled task for `tscon`. "
            "2) Save your Windows login (username & password) in Alfred's Vault as 'Desktop Unlock'. "
            "3) Enable Remote Unlock in Alfred settings."
        )
    return "Remote unlock is supported on macOS, Linux, and Windows."


class RemoteLock:
    """Manages remote unlock settings, lock-state checks, sanctioned unlock, and automatic re-lock."""

    def __init__(self, home: Path, audit: Any = None):
        self.file = home / "remotelock.json"
        self.audit = audit or (lambda *a, **k: None)
        self._cfg = self._load()
        self._viewer: threading.Event | None = None  # set it to hang up the session holding the Mac unlocked

    def _load(self) -> dict[str, Any]:
        cfg = dict(DEFAULTS)
        try:
            raw = json.loads(self.file.read_text())
            if isinstance(raw, dict):
                cfg.update({k: raw[k] for k in DEFAULTS if k in raw})
        except (OSError, ValueError):
            pass
        return cfg

    def _save(self) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = self.file.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(self._cfg, f, indent=2)
        tmp.replace(self.file)

    @property
    def enabled(self) -> bool:
        return bool(self._cfg.get("enabled"))

    @property
    def vault_item(self) -> str:
        return str(self._cfg.get("vault_item") or "Desktop Unlock").strip() or "Desktop Unlock"

    @property
    def auto_relock(self) -> bool:
        return bool(self._cfg.get("auto_relock", True))

    @property
    def host(self) -> str:
        h = str(self._cfg.get("host") or "127.0.0.1").strip()
        return h if h in LOOPBACK else "127.0.0.1"

    @property
    def port(self) -> int:
        try:
            p = int(self._cfg.get("port") or 5900)
            return p if 1 <= p <= 65535 else 5900
        except (TypeError, ValueError):
            return 5900

    @property
    def method(self) -> str:
        m = str(self._cfg.get("method") or "auto").strip().lower()
        return m if m in METHODS else "auto"

    def update(self, body: dict[str, Any]) -> dict[str, Any]:
        if "enabled" in body:
            self._cfg["enabled"] = bool(body["enabled"])
        if "auto_relock" in body:
            self._cfg["auto_relock"] = bool(body["auto_relock"])
        if "vault_item" in body:
            name = " ".join(str(body["vault_item"] or "").split())[:120]
            if not name:
                raise RemoteLockError("Give the Vault item name (e.g. Desktop Unlock).")
            self._cfg["vault_item"] = name
        if "port" in body:
            try:
                p = int(body["port"])
            except (TypeError, ValueError):
                raise RemoteLockError("Port must be a number between 1 and 65535.") from None
            if not 1 <= p <= 65535:
                raise RemoteLockError("Port must be between 1 and 65535.")
            self._cfg["port"] = p
        if "method" in body:
            m = str(body["method"] or "auto").strip().lower()
            if m not in METHODS:
                raise RemoteLockError(f"Method must be one of: {', '.join(METHODS)}.")
            self._cfg["method"] = m
        self._cfg["host"] = "127.0.0.1"  # strictly loopback
        self._save()
        return self.public()

    def public(self) -> dict[str, Any]:
        plat = _platform()
        return {
            "enabled": self.enabled,
            "vault_item": self.vault_item,
            "auto_relock": self.auto_relock,
            "host": self.host,
            "port": self.port,
            "method": self.method,
            "platform": plat,
            "setup_hint": setup_hint(plat),
        }

    async def status(self) -> dict[str, Any]:
        plat = _platform()
        locked = await is_locked(plat)
        rfb_ready = await asyncio.to_thread(_rfb_port_open, self.host, self.port)
        if plat == "darwin":
            ready = rfb_ready
        elif plat == "linux":
            ready = rfb_ready or bool(shutil.which("loginctl") and shutil.which("sudo"))
        elif plat == "windows":
            ready = rfb_ready or bool(shutil.which("tscon"))
        else:
            ready = False
        return {**self.public(), "locked": locked, "rfb_open": rfb_ready, "ready": ready}

    async def is_locked(self) -> bool:
        return await is_locked()

    async def lock(self) -> str:
        try:
            msg = await lock_screen()
        finally:
            self._hang_up()  # on macOS this locks by itself too
        self.audit("remote_relock", msg, "normal", "ok")
        return msg

    async def _wait_unlocked(self, timeout: float = 8.0) -> bool:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if not await self.is_locked():
                return True
            await asyncio.sleep(0.35)
        return not await self.is_locked()

    def _hang_up(self) -> None:
        if self._viewer:
            self._viewer.set()
            self._viewer = None

    async def _mac_unlock(self, user: str, password: str, wait: float = 20.0) -> tuple[str, bool]:
        """Unlock through local Screen Sharing and leave that session open; `lock()` closes it.

        It has a thread of its own (daemon), since it lasts as long as the Mac is held unlocked.
        """
        self._hang_up()
        release = self._viewer = threading.Event()
        loop = asyncio.get_running_loop()
        got: dict[str, Any] = {}

        def still_locked() -> bool:
            return not release.is_set() and asyncio.run_coroutine_threadsafe(self.is_locked(), loop).result(6.0)

        def view() -> None:
            try:
                rfb_unlock_sync(self.host, self.port, user, password, release=release, still_locked=still_locked,
                                typed=lambda via: got.__setitem__("via", via))
            except Exception as e:
                got["error"] = e if isinstance(e, RemoteLockError) else RemoteLockError("Screen Sharing stopped answering during the unlock.")

        threading.Thread(target=view, name="remote-unlock", daemon=True).start()
        ok = False
        try:
            end = time.monotonic() + wait
            while time.monotonic() < end:
                if "error" in got:
                    raise got["error"]
                if "via" in got and not await self.is_locked():
                    ok = True
                    break
                await asyncio.sleep(0.25)
            return got.get("via", "rfb"), ok
        finally:
            if not ok:
                self._hang_up()

    async def unlock(self, username: str, password: str) -> str:
        """Unlock the local computer using the OS's sanctioned mechanism and the supplied credentials."""
        plat = _platform()
        if not password:
            raise RemoteLockError(f"Vault item '{self.vault_item}' has no password field set.")
        user = (username or os.environ.get("USER") or os.environ.get("USERNAME") or "").strip()

        if plat == "darwin":
            # Wake display first so Screen Sharing / Aqua responds immediately.
            await _run("caffeinate", "-u", "-t", "5", timeout=3.0)
            try:
                via, unlocked = await self._mac_unlock(user, password)
            except RemoteLockError as e:
                if "not listening" in str(e):
                    raise RemoteLockError(
                        "Screen Sharing isn't turned on on this Mac. Open System Settings -> General -> Sharing -> "
                        "Screen Sharing, enable it, then try again."
                    ) from None
                raise
            if not unlocked:
                raise RemoteLockError(
                    "Signed in to Screen Sharing and typed the password, but the Mac still reports locked. "
                    "Check the password in the Vault item and that Screen Sharing allows this user to control the screen."
                )
            self.audit("remote_unlock", f"darwin via {via}", "high", "ok")
            return f"Unlocked Mac via {via}."

        if plat == "linux":
            use_rfb = self.method == "rfb" or (self.method == "auto" and await asyncio.to_thread(_rfb_port_open, self.host, self.port))
            if use_rfb:
                via = await asyncio.to_thread(rfb_unlock_sync, self.host, self.port, user, password)
                if await self._wait_unlocked(6.0):
                    self.audit("remote_unlock", f"linux via {via}", "high", "ok")
                    return f"Unlocked Linux via {via}."
                if self.method == "rfb":
                    raise RemoteLockError("Authenticated with local VNC, but the Linux session still reports locked.")

            sid = await _linux_session_id()
            if not sid:
                raise RemoteLockError("Could not find an active graphical Linux session to unlock.")
            if not shutil.which("sudo") or not shutil.which("loginctl"):
                raise RemoteLockError("Unlocking Linux requires `sudo` and `loginctl`, or a local VNC server on 127.0.0.1:5900.")
            code, _, err = await _run(
                "sudo", "-S", "-k", "-p", "", "loginctl", "unlock-session", sid,
                stdin_bytes=(password + "\n").encode("utf-8"),
                timeout=10.0,
            )
            if code != 0:
                msg = "PAM authentication failed for sudo loginctl unlock-session." if "incorrect password" in err.lower() or "sorry" in err.lower() else (err.strip()[:200] or "sudo loginctl unlock-session failed.")
                raise RemoteLockError(msg)
            # Gently dismiss blanked screensaver / wake display.
            await _run(
                "gdbus", "call", "--session", "--dest", "org.gnome.ScreenSaver",
                "--object-path", "/org/gnome/ScreenSaver", "--method", "org.gnome.ScreenSaver.SetActive", "false",
                timeout=4.0,
            )
            if not await self._wait_unlocked(6.0):
                raise RemoteLockError("loginctl unlock-session ran, but the session still reports locked.")
            self.audit("remote_unlock", f"linux loginctl session {sid}", "high", "ok")
            return f"Unlocked Linux session {sid}."

        if plat == "windows":
            use_rfb = self.method == "rfb" or (self.method == "auto" and await asyncio.to_thread(_rfb_port_open, self.host, self.port))
            if use_rfb:
                via = await asyncio.to_thread(rfb_unlock_sync, self.host, self.port, user, password)
                if await self._wait_unlocked(6.0):
                    self.audit("remote_unlock", f"windows via {via}", "high", "ok")
                    return f"Unlocked Windows via {via}."
                if self.method == "rfb":
                    raise RemoteLockError("Authenticated with local VNC, but Windows still reports locked.")

            # Official Windows Terminal Services reconnect to console (requires elevation or AlfredUnlock task).
            sid = await self._windows_session_id()
            if sid is not None and shutil.which("tscon"):
                code, _, _ = await _run("tscon", str(sid), "/dest:console", f"/password:{password}", timeout=10.0)
                if code == 0 and await self._wait_unlocked(6.0):
                    self.audit("remote_unlock", f"windows tscon session {sid}", "high", "ok")
                    return f"Unlocked Windows session {sid}."
            # Try user-configured elevated scheduled task `AlfredUnlock` if present.
            if shutil.which("schtasks"):
                code, _, _ = await _run("schtasks", "/Run", "/TN", "AlfredUnlock", timeout=8.0)
                if code == 0 and await self._wait_unlocked(6.0):
                    self.audit("remote_unlock", "windows schtasks AlfredUnlock", "high", "ok")
                    return "Unlocked Windows via AlfredUnlock task."
            raise RemoteLockError(
                "Could not unlock Windows. Enable a local loopback VNC server (127.0.0.1:5900), "
                "or run Alfred elevated / configure the elevated 'AlfredUnlock' scheduled task for tscon."
            )

        raise RemoteLockError(f"Remote unlock isn't supported on {plat}.")

    @staticmethod
    async def _windows_session_id() -> int | None:
        if sys.platform.startswith("win"):
            try:
                import ctypes
                sid = ctypes.c_uint(0)
                pid = os.getpid()
                if ctypes.windll.kernel32.ProcessIdToSessionId(pid, ctypes.byref(sid)):
                    return int(sid.value)
            except Exception:
                pass
        return None
