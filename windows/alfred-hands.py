#!/usr/bin/env python3
"""Alfred's hands on Windows: sees every screen and works the mouse and keyboard.

Started by core/alfredo/hands.py for as long as Alfred is using the computer, and spoken to in
JSON lines (one request, one answer, plus async events: taken, closed, missing).

Uses only Python's standard library + Win32 ctypes (user32, gdi32, kernel32, gdiplus), with
Pillow used for JPEG encoding when available and Win32 GDI+ as a zero-dependency fallback.
Any real mouse move, click, scroll, or keypress by the person takes the computer back at once
via GetLastInputInfo(). Set ALFREDO_HANDS_MOCK=1 for deterministic headless tests.
"""
from __future__ import annotations

import base64
import ctypes
import io
import json
import os
import queue
import re
import struct
import sys
import threading
import time

MAX_WIDTH = 1280
OURS = 0.25  # seconds after our own action in which input still counts as ours
TERMINAL = re.compile(
    r"cmd\.exe|powershell|pwsh|windowsterminal|wt\.exe|conhost|mintty|alacritty|wezterm|kitty|hyper|tabby|rio|putty|tmux",
    re.I,
)
ALFRED = re.compile(r"alfred", re.I)

# Windows Virtual Key codes
VK_MODS = {
    "ctrl": 0x11, "control": 0x11,
    "alt": 0x12, "option": 0x12, "opt": 0x12,
    "shift": 0x10,
    "win": 0x5B, "super": 0x5B, "cmd": 0x5B, "meta": 0x5B,
}
VK_NAMED = {
    "enter": 0x0D, "return": 0x0D,
    "tab": 0x09,
    "space": 0x20,
    "backspace": 0x08,
    "esc": 0x1B, "escape": 0x1B,
    "delete": 0x2E, "del": 0x2E, "forwarddelete": 0x2E,
    "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "insert": 0x2D,
    "menu": 0x5D,
    "plus": 0xBB, "minus": 0xBD,
    **{f"f{n}": 0x6F + n for n in range(1, 13)},
}
VK_OEM = {
    "-": 0xBD, "=": 0xBB, "[": 0xDB, "]": 0xDD, "\\": 0xDC,
    ";": 0xBA, "'": 0xDE, ",": 0xBC, ".": 0xBE, "/": 0xBF, "`": 0xC0,
}

out_lock = threading.Lock()


def put(obj: dict) -> None:
    with out_lock:
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()


class Taken(Exception):
    """The person moved the mouse or pressed a key."""


def resolve_vk(part: str) -> tuple[int, bool]:
    """Return (vk_code, is_modifier) or raise ValueError."""
    low = part.strip().lower()
    if low in VK_MODS:
        return VK_MODS[low], True
    if low in VK_NAMED:
        return VK_NAMED[low], False
    if len(low) == 1:
        ch = low
        if "a" <= ch <= "z":
            return ord(ch.upper()), False
        if "0" <= ch <= "9":
            return ord(ch), False
        if ch in VK_OEM:
            return VK_OEM[ch], False
    raise ValueError(f"I don't know the key {part!r}.")


def parse_combo(text: str) -> list[tuple[int, bool]]:
    compact = text.replace(" ", "").lower()
    if compact in ("alt+f2", "f2+alt"):
        raise ValueError("Not the desktop's command box; use your own shell tool.")
    if len(text) == 1:
        parts = [text]
    elif text.endswith("++"):
        parts = [p for p in text[:-2].split("+") if p] + ["plus"]
    else:
        parts = [p for p in text.split("+") if p]
    if not parts:
        raise ValueError("Empty key name.")
    return [resolve_vk(p) for p in parts]


def _encode_jpeg_rgb(width: int, height: int, rgb: bytes) -> tuple[int, int, bytes]:
    """Downscale to MAX_WIDTH and encode RGB bytes as JPEG (Pillow if available, else BMP/GDI+ fallback)."""
    try:
        from PIL import Image  # type: ignore

        img = Image.frombytes("RGB", (width, height), rgb)
        if img.width > MAX_WIDTH:
            nh = max(1, round(img.height * MAX_WIDTH / img.width))
            img = img.resize((MAX_WIDTH, nh), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=82)
        return img.width, img.height, buf.getvalue()
    except ImportError:
        pass

    # Pure-stdlib fallback using Windows System.Drawing via PowerShell? Better: GDI+ or raw JPEG via PIL
    # On Windows, if Pillow isn't installed, fall back to Win32 GDI+ in-memory JPEG encoding.
    if sys.platform.startswith("win"):
        return _gdiplus_jpeg(width, height, rgb)
    raise RuntimeError("Pillow is not installed for JPEG encoding.")


def _luma64x36(width: int, height: int, rgb: bytes) -> bytes:
    """Fast box-sampled 64x36 8-bit grayscale thumbnail for change detection (no external deps)."""
    tw, th = 64, 36
    out = bytearray(tw * th)
    for y in range(th):
        sy = min(height - 1, int((y + 0.5) * height / th))
        row_off = sy * width * 3
        for x in range(tw):
            sx = min(width - 1, int((x + 0.5) * width / tw))
            i = row_off + sx * 3
            r, g, b = rgb[i], rgb[i + 1], rgb[i + 2]
            out[y * tw + x] = (r * 77 + g * 150 + b * 29) >> 8
    return bytes(out)


def _gdiplus_jpeg(width: int, height: int, rgb: bytes) -> tuple[int, int, bytes]:
    """Encode RGB buffer as JPEG using Windows built-in System.Drawing (when Pillow is absent)."""
    import subprocess
    import tempfile

    # Write minimal 24-bit BMP and let .NET System.Drawing resize + JPEG encode.
    stride = (width * 3 + 3) & ~3
    pad = stride - width * 3
    rows = bytearray()
    for y in range(height - 1, -1, -1):
        row = rgb[y * width * 3:(y + 1) * width * 3]
        # RGB -> BGR
        bgr = bytearray(len(row))
        bgr[0::3] = row[2::3]
        bgr[1::3] = row[1::3]
        bgr[2::3] = row[0::3]
        rows.extend(bgr)
        if pad:
            rows.extend(b"\x00" * pad)
    img_size = len(rows)
    file_size = 54 + img_size
    bmp_hdr = struct.pack("<2sIHHI", b"BM", file_size, 0, 0, 54)
    dib_hdr = struct.pack("<IiiHHIIiiII", 40, width, height, 1, 24, 0, img_size, 2835, 2835, 0, 0)

    tw = min(width, MAX_WIDTH)
    th = max(1, round(height * tw / width)) if width > MAX_WIDTH else height

    with tempfile.TemporaryDirectory() as td:
        src = os.path.join(td, "in.bmp")
        dst = os.path.join(td, "out.jpg")
        with open(src, "wb") as f:
            f.write(bmp_hdr + dib_hdr + bytes(rows))
        ps = (
            "Add-Type -AssemblyName System.Drawing; "
            "$src=[System.Drawing.Image]::FromFile($env:A_SRC); "
            f"$bmp=New-Object System.Drawing.Bitmap {tw},{th}; "
            "$g=[System.Drawing.Graphics]::FromImage($bmp); "
            "$g.InterpolationMode=[System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic; "
            f"$g.DrawImage($src,0,0,{tw},{th}); "
            "$bmp.Save($env:A_DST,[System.Drawing.Imaging.ImageFormat]::Jpeg); "
            "$g.Dispose(); $bmp.Dispose(); $src.Dispose()"
        )
        env = {**os.environ, "A_SRC": src, "A_DST": dst}
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
            env=env, capture_output=True, timeout=10,
        )
        if r.returncode != 0 or not os.path.isfile(dst):
            raise RuntimeError("Windows JPEG encoding failed.")
        with open(dst, "rb") as f:
            return tw, th, f.read()


# ---- Win32 backend (imported/initialized only on Windows and not in mock mode) ----

class Win32Backend:
    def __init__(self) -> None:
        from ctypes import wintypes

        self.user32 = ctypes.windll.user32
        self.gdi32 = ctypes.windll.gdi32
        self.kernel32 = ctypes.windll.kernel32
        self.wintypes = wintypes

        # Per-monitor DPI awareness so BitBlt & SendInput coordinates match physical pixels.
        try:
            self.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        except Exception:
            try:
                self.user32.SetProcessDPIAware()
            except Exception:
                pass

        # Structures for SendInput & GetLastInputInfo
        ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32

        class MOUSEINPUT(ctypes.Structure):
            _fields_ = [
                ("dx", wintypes.LONG),
                ("dy", wintypes.LONG),
                ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ULONG_PTR),
            ]

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [
                ("wVk", wintypes.WORD),
                ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ULONG_PTR),
            ]

        class _INPUTUNION(ctypes.Union):
            _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]

        class INPUT(ctypes.Structure):
            _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]

        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

        class MONITORINFO(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD),
            ]

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [
                ("biSize", wintypes.DWORD),
                ("biWidth", wintypes.LONG),
                ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD),
            ]

        self.MOUSEINPUT = MOUSEINPUT
        self.KEYBDINPUT = KEYBDINPUT
        self.INPUT = INPUT
        self.LASTINPUTINFO = LASTINPUTINFO
        self.MONITORINFO = MONITORINFO
        self.BITMAPINFOHEADER = BITMAPINFOHEADER

    def displays(self) -> list[dict]:
        found: list[dict] = []
        wintypes = self.wintypes
        MONITORENUMPROC = ctypes.WINFUNCTYPE(
            wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM
        )

        def cb(hmon, _hdc, _lprect, _lparam):
            mi = self.MONITORINFO()
            mi.cbSize = ctypes.sizeof(self.MONITORINFO)
            if self.user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                r = mi.rcMonitor
                found.append({
                    "x": r.left, "y": r.top,
                    "w": max(1, r.right - r.left), "h": max(1, r.bottom - r.top),
                    "primary": bool(mi.dwFlags & 1),
                })
            return True

        self.user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(cb), 0)
        if not found:
            w = self.user32.GetSystemMetrics(0) or 1280
            h = self.user32.GetSystemMetrics(1) or 800
            found.append({"x": 0, "y": 0, "w": w, "h": h, "primary": True})
        found.sort(key=lambda m: (0 if m["primary"] else 1, m["x"], m["y"]))
        return found

    def capture_rgb(self, mon: dict) -> tuple[int, int, bytes]:
        x, y, w, h = mon["x"], mon["y"], mon["w"], mon["h"]
        hdc_screen = self.user32.GetDC(0)
        hdc_mem = self.gdi32.CreateCompatibleDC(hdc_screen)
        hbmp = self.gdi32.CreateCompatibleBitmap(hdc_screen, w, h)
        old = self.gdi32.SelectObject(hdc_mem, hbmp)
        try:
            SRCCOPY = 0x00CC0020
            CAPTUREBLT = 0x40000000
            self.gdi32.BitBlt(hdc_mem, 0, 0, w, h, hdc_screen, x, y, SRCCOPY | CAPTUREBLT)
            bmi = self.BITMAPINFOHEADER()
            bmi.biSize = ctypes.sizeof(self.BITMAPINFOHEADER)
            bmi.biWidth = w
            bmi.biHeight = -h  # top-down
            bmi.biPlanes = 1
            bmi.biBitCount = 32
            bmi.biCompression = 0  # BI_RGB
            buf = ctypes.create_string_buffer(w * h * 4)
            self.gdi32.GetDIBits(hdc_mem, hbmp, 0, h, buf, ctypes.byref(bmi), 0)
            raw = buf.raw
            # BGRA -> RGB
            rgb = bytearray(w * h * 3)
            rgb[0::3] = raw[2::4]
            rgb[1::3] = raw[1::4]
            rgb[2::3] = raw[0::4]
            return w, h, bytes(rgb)
        finally:
            self.gdi32.SelectObject(hdc_mem, old)
            self.gdi32.DeleteObject(hbmp)
            self.gdi32.DeleteDC(hdc_mem)
            self.user32.ReleaseDC(0, hdc_screen)

    def _send(self, inp) -> None:
        self.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(self.INPUT))

    def move(self, gx: int, gy: int) -> None:
        vx = self.user32.GetSystemMetrics(76)  # SM_XVIRTUALSCREEN
        vy = self.user32.GetSystemMetrics(77)  # SM_YVIRTUALSCREEN
        vw = max(1, self.user32.GetSystemMetrics(78))  # SM_CXVIRTUALSCREEN
        vh = max(1, self.user32.GetSystemMetrics(79))  # SM_CYVIRTUALSCREEN
        nx = int((gx - vx) * 65535 / max(1, vw - 1))
        ny = int((gy - vy) * 65535 / max(1, vh - 1))
        inp = self.INPUT(type=0)
        # MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
        inp.u.mi = self.MOUSEINPUT(dx=nx, dy=ny, mouseData=0, dwFlags=0x0001 | 0x8000 | 0x4000, time=0, dwExtraInfo=0)
        self._send(inp)

    def button(self, which: str, down: bool) -> None:
        flags = {
            ("left", True): 0x0002, ("left", False): 0x0004,
            ("right", True): 0x0008, ("right", False): 0x0010,
            ("middle", True): 0x0020, ("middle", False): 0x0040,
        }[(which, down)]
        inp = self.INPUT(type=0)
        inp.u.mi = self.MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=flags, time=0, dwExtraInfo=0)
        self._send(inp)

    def scroll(self, sideways: bool, notches: int) -> None:
        # Alfred: negative = up/left, positive = down/right.
        # Win32: WHEEL_DELTA (+120) scrolls up/right, -120 scrolls down/left.
        flag = 0x1000 if sideways else 0x0800
        delta = (120 * notches) if sideways else (-120 * notches)
        inp = self.INPUT(type=0)
        inp.u.mi = self.MOUSEINPUT(dx=0, dy=0, mouseData=ctypes.c_uint32(delta).value, dwFlags=flag, time=0, dwExtraInfo=0)
        self._send(inp)

    def key(self, vk: int, down: bool) -> None:
        inp = self.INPUT(type=1)
        inp.u.ki = self.KEYBDINPUT(wVk=vk, wScan=0, dwFlags=0 if down else 0x0002, time=0, dwExtraInfo=0)
        self._send(inp)

    def type_char(self, ch: str) -> None:
        for code in ch.encode("utf-16-le")[::2]:
            pass
        u16 = ch.encode("utf-16-le")
        for i in range(0, len(u16), 2):
            unit = struct.unpack("<H", u16[i:i + 2])[0]
            for flag in (0x0004, 0x0004 | 0x0002):  # KEYEVENTF_UNICODE, KEYEVENTF_KEYUP
                inp = self.INPUT(type=1)
                inp.u.ki = self.KEYBDINPUT(wVk=0, wScan=unit, dwFlags=flag, time=0, dwExtraInfo=0)
                self._send(inp)

    def idle_seconds(self) -> float:
        lii = self.LASTINPUTINFO(cbSize=ctypes.sizeof(self.LASTINPUTINFO), dwTime=0)
        if not self.user32.GetLastInputInfo(ctypes.byref(lii)):
            return 0.0
        now = self.kernel32.GetTickCount() & 0xFFFFFFFF
        diff = (now - (lii.dwTime & 0xFFFFFFFF)) & 0xFFFFFFFF
        return diff / 1000.0

    def front_app(self) -> str | None:
        hwnd = self.user32.GetForegroundWindow()
        if not hwnd:
            return None
        parts = []
        title = ctypes.create_unicode_buffer(512)
        if self.user32.GetWindowTextW(hwnd, title, 512) > 0:
            parts.append(title.value)
        pid = self.wintypes.DWORD(0)
        self.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value:
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            h = self.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
            if h:
                try:
                    buf = ctypes.create_unicode_buffer(512)
                    sz = self.wintypes.DWORD(512)
                    if self.kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(sz)):
                        parts.append(os.path.basename(buf.value))
                finally:
                    self.kernel32.CloseHandle(h)
        return " ".join(parts) if parts else None


# ---- Main Controller ----

class WinHands:
    def __init__(self, mock: bool = False) -> None:
        self.mock = mock
        self.back = None if mock else Win32Backend()
        self.screens: list[dict] = []
        self.live = False
        self.taken = False
        self.ours = 0.0
        self.held: list[int] = []
        self._mock_looks = 0
        self._mock_took = 0.0

    def _idle(self) -> float:
        if self.mock:
            if self._mock_took:
                return max(0.0, time.monotonic() - self._mock_took)
            return [99.0, 0.0, 0.0, 99.0][min(self._mock_looks, 3)]
        return self.back.idle_seconds()

    def check(self) -> bool:
        if self.taken:
            return True
        if not self.live or self.mock:
            return False
        before = self.ours
        last = time.monotonic() - self._idle()
        if before == self.ours and last > before + OURS:
            self.taken = True
            put({"event": "taken"})
        return self.taken

    def watch(self) -> None:
        while True:
            time.sleep(0.05)
            if self.live:
                self.check()

    def mine(self, fn, *args) -> None:
        if self.check():
            raise Taken
        self.ours = time.monotonic()
        if not self.mock:
            fn(*args)
        self.ours = time.monotonic()

    def _screen(self, req: dict) -> dict:
        n = int(req.get("screen") or 1)
        if not 1 <= n <= len(self.screens):
            raise ValueError(f"There are {len(self.screens)} screens.")
        return self.screens[n - 1]

    def _frame(self, s: dict) -> tuple[int, int, bytes, bytes | None]:
        if self.mock:
            s["shown"] = (1280, 800)
            s["at"] = time.monotonic()
            return 1280, 800, b"hi", None
        w, h, rgb = self.back.capture_rgb(s)
        sw, sh, jpg = _encode_jpeg_rgb(w, h, rgb)
        s["shown"] = (sw, sh)
        s["at"] = time.monotonic()
        return sw, sh, jpg, _luma64x36(w, h, rgb)

    def start(self, req: dict) -> dict:
        if self.mock:
            self.screens = [
                {"x": 0, "y": 0, "w": 1920, "h": 1080, "primary": True},
                {"x": 1920, "y": 0, "w": 1920, "h": 1080, "primary": False},
            ]
        else:
            self.screens = self.back.displays()
        first = self.look({"screen": 1})
        if req.get("view"):
            return {"token": "", "screens": len(self.screens), **first}
        self.ours, self.taken, self.live = time.monotonic() + 0.35, False, True
        more = [self.look({"screen": n}) for n in range(2, min(len(self.screens), 4) + 1)]
        return {"token": "", "guarded": True, "screens": len(self.screens), **first, "more": more}

    def look(self, req: dict) -> dict:
        s = self._screen(req)
        w, h, jpg, _ = self._frame(s)
        return {"width": w, "height": h, "image": base64.b64encode(jpg).decode()}

    def quiet(self, req: dict) -> dict:
        s = self._screen(req)
        if self.mock:
            self._mock_looks = 0 if req.get("mark") else self._mock_looks + 1
            return {"idle": self._idle(), "still": 9.0, "changed": 0.5 if self._mock_looks >= 3 else 0.0}
        _, _, _, luma = self._frame(s)
        changed = 0.0
        if luma is not None:
            if req.get("mark") or s.get("mark") is None:
                s["mark"] = luma
            base = s["mark"]
            changed = sum(abs(a - b) > 20 for a, b in zip(luma, base)) / len(luma)
        return {"idle": self._idle(), "still": max(0.0, time.monotonic() - s.get("at", 0.0)), "changed": changed}

    def _point(self, s: dict, x: float, y: float) -> tuple[int, int]:
        w, h = s.get("shown") or self._frame(s)[:2]
        x, y = float(x), float(y)
        if not (0 <= x < w and 0 <= y < h):
            raise ValueError(f"({x:g}, {y:g}) is outside the {w}x{h} picture.")
        gx = int(round(s["x"] + x * s["w"] / w))
        gy = int(round(s["y"] + y * s["h"] / h))
        return gx, gy

    def _may_type(self) -> None:
        if self.mock:
            return
        app = self.back.front_app()
        if app and TERMINAL.search(app):
            raise ValueError("A terminal has the keyboard. Commands go through your own shell tool, where they're checked; don't type them here.")
        if app and ALFRED.search(app):
            raise ValueError("Alfred's own window has the keyboard. You don't work your own controls.")

    def _press(self, vk: int, down: bool) -> None:
        self.mine(self.back.key if self.back else (lambda *_: None), vk, down)
        if down:
            self.held.append(vk)
        elif vk in self.held:
            self.held.remove(vk)

    def _combo(self, text: str) -> None:
        items = parse_combo(text)
        mods = [vk for vk, is_m in items if is_m]
        keys = [vk for vk, is_m in items if not is_m]
        for vk in mods:
            self._press(vk, True)
            if not self.mock:
                time.sleep(0.008)
        for vk in keys:
            self._press(vk, True)
            if not self.mock:
                time.sleep(0.012)
            self._press(vk, False)
        if not keys and mods and not self.mock:
            time.sleep(0.025)
        for vk in reversed(mods):
            self._press(vk, False)

    def _one(self, s: dict, a: dict) -> None:
        do = a.get("do")
        if self.mock and a.get("text") == "person":
            self.taken = True
            self._mock_took = time.monotonic()
            put({"event": "taken"})
            raise Taken

        if do in ("click", "double_click", "right_click", "middle_click", "move"):
            if a.get("x") is not None:
                gx, gy = self._point(s, a["x"], a["y"])
                self.mine(self.back.move if self.back else (lambda *_: None), gx, gy)
                time.sleep(0.001 if self.mock else 0.06)
            if do != "move":
                btn = {"right_click": "right", "middle_click": "middle"}.get(do, "left")
                for i in range(2 if do == "double_click" else 1):
                    self.mine(self.back.button if self.back else (lambda *_: None), btn, True)
                    try:
                        time.sleep(0.001 if self.mock else 0.04)
                    finally:
                        if not self.mock:
                            self.back.button(btn, False)
                        self.ours = time.monotonic()
                    if do == "double_click" and i == 0:
                        time.sleep(0.001 if self.mock else 0.04)
        elif do == "drag":
            sx, sy = self._point(s, a["x"], a["y"])
            ex, ey = self._point(s, a["to_x"], a["to_y"])
            self.mine(self.back.move if self.back else (lambda *_: None), sx, sy)
            self.mine(self.back.button if self.back else (lambda *_: None), "left", True)
            try:
                for i in range(1, 13):
                    gx = int(round(sx + (ex - sx) * i / 12))
                    gy = int(round(sy + (ey - sy) * i / 12))
                    self.mine(self.back.move if self.back else (lambda *_: None), gx, gy)
                    time.sleep(0.001 if self.mock else 0.015)
            finally:
                if not self.mock:
                    self.back.button("left", False)
                self.ours = time.monotonic()
        elif do == "scroll":
            if a.get("x") is not None:
                gx, gy = self._point(s, a["x"], a["y"])
                self.mine(self.back.move if self.back else (lambda *_: None), gx, gy)
            n = max(-30, min(30, int(a.get("amount") or 3)))
            sideways = bool(a.get("sideways"))
            step = 1 if n > 0 else -1
            for _ in range(abs(n)):
                self.mine(self.back.scroll if self.back else (lambda *_: None), sideways, step)
                time.sleep(0.001 if self.mock else 0.012)
        elif do == "type":
            self._may_type()
            for ch in str(a.get("text") or ""):
                if ch == "\n":
                    self._press(0x0D, True)
                    self._press(0x0D, False)
                elif ch == "\t":
                    self._press(0x09, True)
                    self._press(0x09, False)
                else:
                    self.mine(self.back.type_char if self.back else (lambda *_: None), ch)
                if not self.mock:
                    time.sleep(0.004)
        elif do == "key":
            self._may_type()
            for _ in range(max(1, min(50, int(a.get("times") or 1)))):
                self._combo(str(a.get("text") or ""))
                if not self.mock:
                    time.sleep(0.01)
        elif do == "wait":
            sec = max(0.05, min(10.0, float(a.get("seconds") or 1)))
            end = time.monotonic() + (min(sec, 0.05) if self.mock else sec)
            while time.monotonic() < end and not self.check():
                time.sleep(0.05)
        else:
            raise ValueError(f"I don't know how to {do!r}.")

    def act(self, req: dict) -> dict:
        s, done, err = self._screen(req), 0, ""
        t0 = time.monotonic()
        try:
            for a in req.get("actions") or []:
                if not self.live or self.check():
                    raise Taken
                self._one(s, a)
                done += 1
        except Taken:
            err = "taken"
        except (ValueError, KeyError, TypeError) as e:
            err = str(e) or type(e).__name__
        finally:
            for vk in reversed(self.held):
                if not self.mock:
                    self.back.key(vk, False)
            self.held.clear()
            self.ours = time.monotonic()
        if req.get("actions") and not err and not self.mock:
            end = time.monotonic() + 0.30
            while time.monotonic() < end and not self.check():
                time.sleep(0.05)
        if self.taken and not err:
            err = "taken"
        return {"done": done, "error": err, "ms": round((time.monotonic() - t0) * 1000), **self.look(req)}

    def resume(self, _req: dict) -> dict:
        self.ours, self.taken, self._mock_took = time.monotonic(), False, 0.0
        return {}

    def stop(self, _req: dict | None = None) -> dict:
        self.live = False
        return {}


def main() -> None:
    mock = os.environ.get("ALFREDO_HANDS_MOCK") == "1"
    if not mock and not sys.platform.startswith("win"):
        put({"event": "missing", "what": "windows/alfred-hands.py requires Windows"})
        sys.exit(3)
    hands = WinHands(mock=mock)
    todo: queue.Queue[str | None] = queue.Queue()

    def read() -> None:
        for ln in sys.stdin:
            todo.put(ln)
        todo.put(None)

    threading.Thread(target=read, daemon=True).start()
    threading.Thread(target=hands.watch, daemon=True).start()

    while True:
        ln = todo.get()
        if ln is None:
            break
        if not ln.strip():
            continue
        req: dict = {}
        try:
            req = json.loads(ln)
            fn = {
                "start": hands.start,
                "look": hands.look,
                "act": hands.act,
                "resume": hands.resume,
                "quiet": hands.quiet,
                "stop": hands.stop,
            }[req["cmd"]]
            put({"id": req.get("id"), "ok": True, **fn(req)})
        except Exception as e:
            put({"id": req.get("id"), "ok": False, "error": str(e) or type(e).__name__})
    hands.stop()


if __name__ == "__main__":
    main()
