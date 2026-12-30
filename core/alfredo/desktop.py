"""Screen vision, desktop control, and lightweight browser inspection for Alfred.

Provides clean, cross-platform (macOS, Linux X11/Wayland, Windows) OS primitives without
requiring shell hacks or heavy extra dependencies:
- screen_capture: capture the screen or active window (saved 0600 under HOME/captures/)
- desktop_context: fast snapshot of frontmost app, open apps, audio/power, clipboard metadata
- clipboard: read text/image or write text to the OS clipboard
- app_control: list, open, focus, quit apps, or open an http(s) URL in the default browser
- system_control: status, volume, mute, brightness, native notification, lock, sleep
- browser_inspect: inspect a web page (text, links, or rendered screenshot via headless Chrome/Chromium/Edge)

All subprocess calls use explicit argv lists (and AppleScript `on run argv` / Windows env vars)
so untrusted strings can never perform shell or script injection.
"""
from __future__ import annotations

import asyncio
import base64
import html
import os
import re
import secrets
import shutil
import sys
import time
import urllib.error
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

from .release import _tls

MAX_CAPTURES = 20
PEEK: Any = None  # hands.Hands.peek, set by the server: a picture of the screen on Wayland
MAX_CLIPBOARD = 32000
MAX_IMAGE_BYTES = 1_500_000  # keep inline tool image payloads snappy for vision models
MAX_BROWSER_TEXT = 16000
CHROME_CANDIDATES = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "google-chrome",
    "google-chrome-stable",
    "chromium",
    "chromium-browser",
    "microsoft-edge",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
)


def _platform() -> str:
    if sys.platform == "darwin":
        return "darwin"
    if sys.platform == "win32":
        return "win32"
    return "linux"


async def _exec(*args: str, stdin_data: bytes | None = None, env_extra: dict[str, str] | None = None,
                timeout: float = 20.0) -> tuple[int, bytes, bytes]:
    env = None
    if env_extra:
        env = dict(os.environ)
        env.update(env_extra)
    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.PIPE if stdin_data is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
    except FileNotFoundError as exc:
        return 127, b"", str(exc).encode()
    try:
        out, err = await asyncio.wait_for(proc.communicate(stdin_data), timeout)
        return proc.returncode or 0, out, err
    except asyncio.TimeoutError:
        try:
            proc.kill()
            await proc.wait()
        except ProcessLookupError:
            pass
        return 124, b"", b"Timed out"


async def _osascript(script: str, *argv: str, timeout: float = 15.0) -> tuple[int, str, str]:
    code, out, err = await _exec("osascript", "-e", script, "--", *argv, timeout=timeout)
    return code, out.decode("utf-8", "replace").strip(), err.decode("utf-8", "replace").strip()


async def _powershell(script: str, env_extra: dict[str, str] | None = None, timeout: float = 20.0) -> tuple[int, str, str]:
    code, out, err = await _exec("powershell", "-NoProfile", "-NonInteractive", "-Command", script,
                                 env_extra=env_extra, timeout=timeout)
    return code, out.decode("utf-8", "replace").strip(), err.decode("utf-8", "replace").strip()


def captures_dir(home: Path) -> Path:
    d = home / "captures"
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    return d


def _prune_captures(folder: Path, keep: int = MAX_CAPTURES) -> None:
    try:
        files = sorted((f for f in folder.iterdir() if f.is_file()), key=lambda f: f.stat().st_mtime, reverse=True)
        for f in files[keep:]:
            f.unlink(missing_ok=True)
    except OSError:
        pass


def _valid_http_url(url: str) -> str:
    u = str(url or "").strip()
    p = urlparse(u)
    if p.scheme not in ("http", "https") or not p.netloc:
        raise ValueError("URL must start with http:// or https://")
    return u


def find_browser() -> str | None:
    override = os.environ.get("ALFREDO_BROWSER", "").strip()
    if override:
        return override if os.path.isfile(override) else shutil.which(override)
    for cand in CHROME_CANDIDATES:
        if os.path.isabs(cand):
            if os.path.isfile(cand) and os.access(cand, os.X_OK):
                return cand
        else:
            found = shutil.which(cand)
            if found:
                return found
    return None


# ------------------------------------------------------------------ active window & apps
async def active_window() -> dict[str, str]:
    """Return {'app': ..., 'title': ...} for the currently focused window, best effort."""
    plat = _platform()
    if plat == "darwin":
        script = (
            'tell application "System Events"\n'
            '  set p to first application process whose frontmost is true\n'
            '  set appName to name of p\n'
            '  set winTitle to ""\n'
            '  try\n'
            '    set winTitle to name of front window of p\n'
            '  end try\n'
            '  return appName & "\t" & winTitle\n'
            'end tell'
        )
        code, out, _ = await _osascript(script, timeout=8.0)
        if code == 0 and out:
            app, _, title = out.partition("\t")
            return {"app": app.strip(), "title": title.strip()}
        return {"app": "", "title": ""}
    if plat == "linux":
        if shutil.which("hyprctl"):
            code, out, _ = await _exec("hyprctl", "activewindow", timeout=5.0)
            if code == 0 and out:
                txt = out.decode("utf-8", "replace")
                cls = re.search(r"class:\s*(.+)", txt)
                tit = re.search(r"title:\s*(.+)", txt)
                return {"app": cls.group(1).strip() if cls else "", "title": tit.group(1).strip() if tit else ""}
        if shutil.which("xdotool"):
            code, wid, _ = await _exec("xdotool", "getactivewindow", timeout=5.0)
            if code == 0 and wid.strip():
                w = wid.decode().strip()
                _, title_b, _ = await _exec("xdotool", "getwindowname", w, timeout=5.0)
                _, cls_b, _ = await _exec("xdotool", "getwindowclassname", w, timeout=5.0)
                return {"app": cls_b.decode("utf-8", "replace").strip(), "title": title_b.decode("utf-8", "replace").strip()}
        return {"app": "", "title": ""}
    # Windows
    ps = (
        'Add-Type @" \n'
        'using System; using System.Text; using System.Runtime.InteropServices;\n'
        'public class Win32 { [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();\n'
        '[DllImport("user32.dll")] public static extern int GetWindowText(IntPtr hWnd, StringBuilder text, int count);\n'
        '[DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint pid); }\n'
        '"@\n'
        '$h=[Win32]::GetForegroundWindow(); $sb=New-Object System.Text.StringBuilder 512;\n'
        '[void][Win32]::GetWindowText($h,$sb,512); $p=0; [void][Win32]::GetWindowThreadProcessId($h,[ref]$p);\n'
        '$n=(Get-Process -Id $p -ErrorAction SilentlyContinue).ProcessName;\n'
        'Write-Output "$n`t$($sb.ToString())"'
    )
    code, out, _ = await _powershell(ps, timeout=10.0)
    if code == 0 and out:
        app, _, title = out.partition("\t")
        return {"app": app.strip(), "title": title.strip()}
    return {"app": "", "title": ""}


async def list_apps() -> list[str]:
    plat = _platform()
    if plat == "darwin":
        script = 'tell application "System Events" to get name of (every process whose background only is false)'
        code, out, _ = await _osascript(script, timeout=8.0)
        if code == 0 and out:
            return sorted({p.strip() for p in out.split(",") if p.strip()})
        return []
    if plat == "linux":
        if shutil.which("wmctrl"):
            code, out, _ = await _exec("wmctrl", "-l", timeout=5.0)
            if code == 0:
                titles = []
                for ln in out.decode("utf-8", "replace").splitlines():
                    parts = ln.split(None, 3)
                    if len(parts) == 4 and parts[3].strip():
                        titles.append(parts[3].strip())
                return titles[:40]
        code, out, _ = await _exec("ps", "-eo", "comm=", timeout=5.0)
        if code == 0:
            return sorted({ln.strip() for ln in out.decode("utf-8", "replace").splitlines() if ln.strip()})[:50]
        return []
    code, out, _ = await _powershell("(Get-Process | Where-Object {$_.MainWindowTitle -ne ''} | Select-Object -ExpandProperty ProcessName -Unique) -join \"`n\"")
    return sorted({ln.strip() for ln in out.splitlines() if ln.strip()}) if code == 0 else []


async def app_action(action: str, target: str = "") -> str:
    act = str(action or "").strip().lower()
    tgt = str(target or "").strip()
    if act == "list":
        apps = await list_apps()
        return ("Running apps: " + ", ".join(apps)) if apps else "No visible apps reported."
    if act == "open_url":
        url = _valid_http_url(tgt)
        plat = _platform()
        if plat == "darwin":
            code, _, err = await _exec("open", url)
        elif plat == "linux":
            code, _, err = await _exec("xdg-open", url)
        else:
            code, _, err = await _powershell("Start-Process $env:ALFRED_ARG1", env_extra={"ALFRED_ARG1": url})
            err = err.encode()
        if code != 0:
            raise RuntimeError(f"Could not open URL: {err.decode('utf-8', 'replace') if isinstance(err, bytes) else err}")
        return f"Opened {url} in the default browser."
    if not tgt:
        raise ValueError(f"app_control action '{act}' requires a target app name.")
    plat = _platform()
    if act == "open":
        if plat == "darwin":
            code, _, err = await _exec("open", "-a", tgt)
        elif plat == "linux":
            exe = shutil.which(tgt)
            if exe:
                proc = await asyncio.create_subprocess_exec(exe, stdin=asyncio.subprocess.DEVNULL,
                                                            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                                                            start_new_session=True)
                code, err = (0 if proc.pid else 1), b""
            elif shutil.which("gtk-launch"):
                code, _, err = await _exec("gtk-launch", tgt)
            else:
                code, _, err = await _exec("xdg-open", tgt)
        else:
            code, _, err = await _powershell("Start-Process $env:ALFRED_ARG1", env_extra={"ALFRED_ARG1": tgt})
            err = err.encode()
        if code != 0:
            raise RuntimeError(f"Could not open '{tgt}': {err.decode('utf-8', 'replace') if isinstance(err, bytes) else err}")
        return f"Opened {tgt}."
    if act == "focus":
        if plat == "darwin":
            script = 'on run argv\n  tell application (item 1 of argv) to activate\nend run'
            code, _, err = await _osascript(script, tgt)
            if code != 0:
                raise RuntimeError(f"Could not focus '{tgt}': {err}")
            return f"Focused {tgt}."
        if plat == "linux":
            if shutil.which("wmctrl"):
                code, _, err = await _exec("wmctrl", "-a", tgt)
                if code == 0:
                    return f"Focused {tgt}."
            if shutil.which("xdotool"):
                code, wid, _ = await _exec("xdotool", "search", "--name", tgt)
                first = wid.decode("utf-8", "replace").splitlines()[0].strip() if code == 0 and wid else ""
                if first:
                    await _exec("xdotool", "windowactivate", first)
                    return f"Focused {tgt}."
            raise RuntimeError("No supported window focus tool (wmctrl/xdotool) found or no matching window.")
        ps = "$ws = New-Object -ComObject WScript.Shell; if (-not $ws.AppActivate($env:ALFRED_ARG1)) { exit 1 }"
        code, _, err = await _powershell(ps, env_extra={"ALFRED_ARG1": tgt})
        if code != 0:
            raise RuntimeError(f"Could not focus '{tgt}': {err}")
        return f"Focused {tgt}."
    if act == "quit":
        if plat == "darwin":
            script = 'on run argv\n  tell application (item 1 of argv) to quit\nend run'
            code, _, err = await _osascript(script, tgt)
            if code != 0:
                raise RuntimeError(f"Could not quit '{tgt}': {err}")
            return f"Asked {tgt} to quit."
        if plat == "linux":
            if shutil.which("wmctrl"):
                code, _, _ = await _exec("wmctrl", "-c", tgt)
                if code == 0:
                    return f"Asked {tgt} to close."
            code, _, err = await _exec("pkill", "-TERM", "-x", tgt)
            if code != 0:
                raise RuntimeError(f"Could not quit '{tgt}': {err.decode('utf-8', 'replace')}")
            return f"Sent close signal to {tgt}."
        code, _, err = await _powershell("Stop-Process -Name $env:ALFRED_ARG1 -ErrorAction Stop", env_extra={"ALFRED_ARG1": tgt})
        if code != 0:
            raise RuntimeError(f"Could not quit '{tgt}': {err}")
        return f"Stopped {tgt}."
    raise ValueError(f"Unknown app_control action: {act}")


# ------------------------------------------------------------------ clipboard
async def clipboard_read() -> str:
    plat = _platform()
    if plat == "darwin":
        code, out, err = await _exec("pbpaste", timeout=8.0)
    elif plat == "linux":
        if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-paste"):
            code, out, err = await _exec("wl-paste", "--no-newline", timeout=8.0)
        elif shutil.which("xclip"):
            code, out, err = await _exec("xclip", "-o", "-selection", "clipboard", timeout=8.0)
        elif shutil.which("xsel"):
            code, out, err = await _exec("xsel", "-ob", timeout=8.0)
        else:
            raise RuntimeError("No clipboard tool found (install wl-clipboard, xclip, or xsel).")
    else:
        code, txt, err_s = await _powershell("Get-Clipboard -Raw", timeout=8.0)
        if code != 0:
            raise RuntimeError(err_s or "Could not read clipboard.")
        return txt[:MAX_CLIPBOARD]
    if code != 0:
        raise RuntimeError(err.decode("utf-8", "replace").strip() or "Clipboard is empty or unreadable.")
    text = out.decode("utf-8", "replace")
    if len(text) > MAX_CLIPBOARD:
        return text[:MAX_CLIPBOARD] + f"\n… (truncated, {len(text)} chars total)"
    return text


async def clipboard_write(text: str) -> str:
    data = str(text or "").encode("utf-8")
    plat = _platform()
    if plat == "darwin":
        code, _, err = await _exec("pbcopy", stdin_data=data, timeout=8.0)
    elif plat == "linux":
        if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-copy"):
            code, _, err = await _exec("wl-copy", stdin_data=data, timeout=8.0)
        elif shutil.which("xclip"):
            code, _, err = await _exec("xclip", "-selection", "clipboard", stdin_data=data, timeout=8.0)
        elif shutil.which("xsel"):
            code, _, err = await _exec("xsel", "-ib", stdin_data=data, timeout=8.0)
        else:
            raise RuntimeError("No clipboard tool found (install wl-clipboard, xclip, or xsel).")
    else:
        code, _, err_s = await _powershell("Set-Clipboard -Value $env:ALFRED_CLIP", env_extra={"ALFRED_CLIP": str(text or "")}, timeout=8.0)
        if code != 0:
            raise RuntimeError(err_s or "Could not write clipboard.")
        return f"Copied {len(text or '')} characters to the clipboard."
    if code != 0:
        raise RuntimeError(err.decode("utf-8", "replace").strip() or "Could not write clipboard.")
    return f"Copied {len(text or '')} characters to the clipboard."


# ------------------------------------------------------------------ screen capture
async def capture_screen(home: Path, target: str = "screen", display: int = 1) -> dict[str, Any]:
    """Capture the screen (or active window) to HOME/captures/ and return metadata + image bytes."""
    folder = captures_dir(home)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    rid = secrets.token_hex(3)
    win = await active_window()
    plat = _platform()

    if plat == "darwin":
        dest = folder / f"screen-{stamp}-{rid}.jpg"
        args = ["screencapture", "-x", "-t", "jpg"]
        if display > 1:
            args += ["-D", str(display)]
        args.append(str(dest))
        code, _, err = await _exec(*args, timeout=15.0)
        if code != 0 or not dest.is_file():
            raise RuntimeError(err.decode("utf-8", "replace").strip() or "screencapture failed (check Screen Recording permission for Alfred).")
        # Resize very large Retina captures so vision payloads stay crisp and fast (~1440px wide max).
        if dest.stat().st_size > 400_000 and shutil.which("sips"):
            await _exec("sips", "-Z", "1440", str(dest), timeout=10.0)
        mime = "image/jpeg"
    elif plat == "linux":
        dest = folder / f"screen-{stamp}-{rid}.png"
        if os.environ.get("WAYLAND_DISPLAY") and PEEK:  # the desktop's own way, nothing to install (hands.py)
            code, err = 0, b""
            try:
                got = await PEEK()
                dest = dest.with_suffix(".jpg")
                dest.write_bytes(base64.b64decode(got["image"]))
            except Exception as e:
                raise RuntimeError(str(e) or "The desktop didn't share the screen.")
        elif os.environ.get("WAYLAND_DISPLAY") and shutil.which("grim"):
            code, _, err = await _exec("grim", str(dest), timeout=15.0)
        elif shutil.which("gnome-screenshot"):
            flags = ["-w", "-f", str(dest)] if target == "window" else ["-f", str(dest)]
            code, _, err = await _exec("gnome-screenshot", *flags, timeout=15.0)
        elif shutil.which("scrot"):
            flags = ["-u", str(dest)] if target == "window" else [str(dest)]
            code, _, err = await _exec("scrot", *flags, timeout=15.0)
        elif shutil.which("import"):
            code, _, err = await _exec("import", "-window", "root", str(dest), timeout=15.0)
        else:
            raise RuntimeError("No screenshot tool found (install grim, gnome-screenshot, scrot, or imagemagick).")
        if code != 0 or not dest.is_file():
            raise RuntimeError(err.decode("utf-8", "replace").strip() or "Screenshot failed.")
        mime = "image/jpeg" if dest.suffix == ".jpg" else "image/png"
    else:
        dest = folder / f"screen-{stamp}-{rid}.png"
        ps = (
            "Add-Type -AssemblyName System.Windows.Forms,System.Drawing; "
            "$b=[System.Windows.Forms.SystemInformation]::VirtualScreen; "
            "$bmp=New-Object System.Drawing.Bitmap $b.Width,$b.Height; "
            "$g=[System.Drawing.Graphics]::FromImage($bmp); "
            "$g.CopyFromScreen($b.Left,$b.Top,0,0,$bmp.Size); "
            "$bmp.Save($env:ALFRED_OUT,[System.Drawing.Imaging.ImageFormat]::Png); "
            "$g.Dispose(); $bmp.Dispose()"
        )
        code, _, err_s = await _powershell(ps, env_extra={"ALFRED_OUT": str(dest)}, timeout=15.0)
        if code != 0 or not dest.is_file():
            raise RuntimeError(err_s or "Screenshot failed.")
        mime = "image/png"

    os.chmod(dest, 0o600)
    _prune_captures(folder)
    raw = dest.read_bytes()
    return {
        "path": str(dest),
        "name": dest.name,
        "mime": mime,
        "size": len(raw),
        "b64": base64.b64encode(raw).decode("ascii") if len(raw) <= MAX_IMAGE_BYTES else "",
        "app": win.get("app", ""),
        "title": win.get("title", ""),
    }


_WIN_AUDIO_CS = """
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
[Guid("5CDF2C82-841E-4546-9722-0CF74078229A"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IAudioEndpointVolume {
    int RegisterControlChangeNotify(IntPtr pNotify);
    int UnregisterControlChangeNotify(IntPtr pNotify);
    int GetChannelCount(out int pnChannelCount);
    int SetMasterVolumeLevel(float fLevelDB, Guid pguidEventContext);
    int SetMasterVolumeLevelScalar(float fLevel, Guid pguidEventContext);
    int GetMasterVolumeLevel(out float pfLevelDB);
    int GetMasterVolumeLevelScalar(out float pfLevel);
    int SetChannelVolumeLevel(uint nChannel, float fLevelDB, Guid pguidEventContext);
    int SetChannelVolumeLevelScalar(uint nChannel, float fLevel, Guid pguidEventContext);
    int GetChannelVolumeLevel(uint nChannel, out float pfLevelDB);
    int GetChannelVolumeLevelScalar(uint nChannel, out float pfLevel);
    int SetMute([MarshalAs(UnmanagedType.Bool)] bool bMute, Guid pguidEventContext);
    int GetMute(out bool pbMute);
}
[Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDevice { int Activate(ref Guid iid, int dwClsCtx, IntPtr pActivationParams, [MarshalAs(UnmanagedType.IUnknown)] out object ppInterface); }
[Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDeviceEnumerator { int NotImpl1(); int GetDefaultAudioEndpoint(int dataFlow, int role, out IMMDevice ppDevice); }
[ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")] class MMDeviceEnumerator {}
public class AlfredAudio {
    static IAudioEndpointVolume Ep() {
        var en = (IMMDeviceEnumerator)(new MMDeviceEnumerator());
        IMMDevice dev; en.GetDefaultAudioEndpoint(0, 1, out dev);
        var iid = typeof(IAudioEndpointVolume).GUID; object o; dev.Activate(ref iid, 23, IntPtr.Zero, out o);
        return (IAudioEndpointVolume)o;
    }
    public static void SetVol(float v) { Ep().SetMasterVolumeLevelScalar(v, Guid.Empty); }
    public static void SetMute(bool m) { Ep().SetMute(m, Guid.Empty); }
    public static string GetStatus() { float v; bool m; var e = Ep(); e.GetMasterVolumeLevelScalar(out v); e.GetMute(out m); return ((int)Math.Round(v * 100)) + "," + m; }
}
"@
"""


# ------------------------------------------------------------------ system status & control
async def system_status() -> dict[str, Any]:
    plat = _platform()
    out: dict[str, Any] = {"platform": plat}
    if plat == "darwin":
        code, vol, _ = await _osascript("set v to get volume settings\nreturn (output volume of v as string) & \",\" & (output muted of v as string)")
        if code == 0 and "," in vol:
            v, _, m = vol.partition(",")
            out["volume"] = int(v) if v.strip().isdigit() else None
            out["muted"] = m.strip().lower() == "true"
        code, batt, _ = await _exec("pmset", "-g", "batt", timeout=5.0)
        if code == 0 and batt:
            m = re.search(r"(\d+)%;\s*([^;]+)", batt.decode("utf-8", "replace"))
            if m:
                out["battery"] = f"{m.group(1)}% ({m.group(2).strip()})"
    elif plat == "linux":
        if shutil.which("wpctl"):
            code, raw, _ = await _exec("wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@", timeout=5.0)
            if code == 0:
                txt = raw.decode("utf-8", "replace")
                m = re.search(r"Volume:\s*([\d.]+)", txt)
                if m:
                    out["volume"] = round(float(m.group(1)) * 100)
                out["muted"] = "[MUTED]" in txt
        elif shutil.which("pactl"):
            code, raw, _ = await _exec("pactl", "get-sink-volume", "@DEFAULT_SINK@", timeout=5.0)
            if code == 0:
                m = re.search(r"(\d+)%", raw.decode("utf-8", "replace"))
                if m:
                    out["volume"] = int(m.group(1))
            code2, raw2, _ = await _exec("pactl", "get-sink-mute", "@DEFAULT_SINK@", timeout=5.0)
            if code2 == 0:
                out["muted"] = "yes" in raw2.decode("utf-8", "replace").lower()
    else:
        code, vol, _ = await _powershell(_WIN_AUDIO_CS + "\n[AlfredAudio]::GetStatus()", timeout=10.0)
        if code == 0 and "," in vol:
            v, _, m = vol.partition(",")
            out["volume"] = int(v) if v.strip().isdigit() else None
            out["muted"] = m.strip().lower() == "true"
        code2, batt, _ = await _powershell("$b=Get-CimInstance Win32_Battery -ErrorAction SilentlyContinue | Select-Object -First 1; if($b){Write-Output \"$($b.EstimatedChargeRemaining)%\"}", timeout=8.0)
        if code2 == 0 and batt:
            out["battery"] = batt
    return out


async def system_action(action: str, level: int | None = None, on: bool | None = None,
                        title: str = "", message: str = "") -> str:
    act = str(action or "").strip().lower()
    plat = _platform()
    if act == "status":
        st = await system_status()
        parts = [f"Platform: {st['platform']}"]
        if st.get("volume") is not None:
            parts.append(f"Volume: {st['volume']}%" + (" (muted)" if st.get("muted") else ""))
        if st.get("battery"):
            parts.append(f"Battery: {st['battery']}")
        return " | ".join(parts)

    if act == "volume":
        if level is None or not 0 <= int(level) <= 100:
            raise ValueError("Volume level must be between 0 and 100.")
        lvl = int(level)
        if plat == "darwin":
            code, _, err = await _osascript("on run argv\n  set volume output volume (item 1 of argv as integer)\nend run", str(lvl))
            if code != 0:
                raise RuntimeError(err or "Could not set volume.")
        elif plat == "linux":
            if shutil.which("wpctl"):
                code, _, err = await _exec("wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{lvl}%")
            elif shutil.which("pactl"):
                code, _, err = await _exec("pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{lvl}%")
            elif shutil.which("amixer"):
                code, _, err = await _exec("amixer", "sset", "Master", f"{lvl}%")
            else:
                raise RuntimeError("No audio mixer found (wpctl, pactl, or amixer).")
            if code != 0:
                raise RuntimeError(err.decode("utf-8", "replace") or "Could not set volume.")
        else:
            code, _, err = await _powershell(_WIN_AUDIO_CS + "\n[AlfredAudio]::SetVol([single]$env:ALFRED_VOL)",
                                             env_extra={"ALFRED_VOL": f"{lvl / 100:.2f}"}, timeout=10.0)
            if code != 0:
                raise RuntimeError(err or "Could not set volume.")
        return f"Volume set to {lvl}%."

    if act == "mute":
        flag = True if on is None else bool(on)
        if plat == "darwin":
            script = "set volume with output muted" if flag else "set volume without output muted"
            code, _, err = await _osascript(script)
            if code != 0:
                raise RuntimeError(err or "Could not change mute.")
        elif plat == "linux":
            if shutil.which("wpctl"):
                code, _, err = await _exec("wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "1" if flag else "0")
            elif shutil.which("pactl"):
                code, _, err = await _exec("pactl", "set-sink-mute", "@DEFAULT_SINK@", "1" if flag else "0")
            elif shutil.which("amixer"):
                code, _, err = await _exec("amixer", "sset", "Master", "mute" if flag else "unmute")
            else:
                raise RuntimeError("No audio mixer found.")
            if code != 0:
                raise RuntimeError(err.decode("utf-8", "replace") or "Could not change mute.")
        else:
            code, _, err = await _powershell(_WIN_AUDIO_CS + f"\n[AlfredAudio]::SetMute(${'true' if flag else 'false'})", timeout=10.0)
            if code != 0:
                raise RuntimeError(err or "Could not change mute.")
        return "Audio muted." if flag else "Audio unmuted."

    if act == "brightness":
        if level is None or not 0 <= int(level) <= 100:
            raise ValueError("Brightness level must be between 0 and 100.")
        lvl = int(level)
        if plat == "linux" and shutil.which("brightnessctl"):
            code, _, err = await _exec("brightnessctl", "set", f"{lvl}%")
            if code != 0:
                raise RuntimeError(err.decode("utf-8", "replace") or "Could not set brightness.")
            return f"Brightness set to {lvl}%."
        if plat == "darwin" and shutil.which("brightness"):
            code, _, err = await _exec("brightness", f"{lvl / 100:.2f}")
            if code != 0:
                raise RuntimeError(err.decode("utf-8", "replace") or "Could not set brightness.")
            return f"Brightness set to {lvl}%."
        if plat == "win32":
            code, _, err = await _powershell("(Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightnessMethods).WmiSetBrightness(1, [int]$env:ALFRED_LVL)",
                                             env_extra={"ALFRED_LVL": str(lvl)})
            if code != 0:
                raise RuntimeError(err or "Could not set brightness.")
            return f"Brightness set to {lvl}%."
        raise RuntimeError("Brightness control requires `brightness` (macOS) or `brightnessctl` (Linux).")

    if act == "notify":
        msg = str(message or "").strip()[:500]
        tit = str(title or "Alfred").strip()[:120]
        if not msg:
            raise ValueError("Notification requires a message.")
        if plat == "darwin":
            script = 'on run argv\n  display notification (item 1 of argv) with title (item 2 of argv)\nend run'
            code, _, err = await _osascript(script, msg, tit)
            if code != 0:
                raise RuntimeError(err or "Could not show notification.")
        elif plat == "linux":
            code, _, err = await _exec("notify-send", tit, msg)
            if code != 0:
                raise RuntimeError(err.decode("utf-8", "replace") or "notify-send failed.")
        else:
            ps = (
                "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null; "
                "$t=[Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02); "
                "$t.GetElementsByTagName('text')[0].AppendChild($t.CreateTextNode($env:ALFRED_T)) > $null; "
                "$t.GetElementsByTagName('text')[1].AppendChild($t.CreateTextNode($env:ALFRED_M)) > $null; "
                "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('Alfred').Show($t)"
            )
            code, _, err = await _powershell(ps, env_extra={"ALFRED_T": tit, "ALFRED_M": msg})
            if code != 0:
                raise RuntimeError(err or "Could not show notification.")
        return f"Notification shown: {tit} — {msg}"

    if act == "lock":
        if plat == "darwin":
            code, _, err = await _exec("pmset", "displaysleepnow")
            if code != 0:
                raise RuntimeError(err.decode("utf-8", "replace") or "Could not lock Mac.")
        elif plat == "linux":
            code, _, err = await _exec("loginctl", "lock-session")
            if code != 0:
                raise RuntimeError(err.decode("utf-8", "replace") or "Could not lock session.")
        else:
            code, _, err = await _exec("rundll32.exe", "user32.dll,LockWorkStation")
            if code != 0:
                raise RuntimeError(err.decode("utf-8", "replace") or "Could not lock workstation.")
        return "Screen locked."

    if act == "sleep":
        if plat == "darwin":
            code, _, err = await _exec("pmset", "sleepnow")
        elif plat == "linux":
            code, _, err = await _exec("systemctl", "suspend")
        else:
            code, _, err = await _exec("rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0")
        if code != 0:
            raise RuntimeError(err.decode("utf-8", "replace") or "Could not put computer to sleep.")
        return "Putting computer to sleep."

    raise ValueError(f"Unknown system_control action: {act}")


# ------------------------------------------------------------------ desktop context snapshot
async def context_snapshot() -> str:
    win, apps, sys_st = await asyncio.gather(active_window(), list_apps(), system_status())
    clip_info = "unknown"
    try:
        clip = await clipboard_read()
        clip_info = f"text ({len(clip)} chars)" if clip else "empty"
    except Exception:
        clip_info = "empty or non-text"
    lines = [
        f"Frontmost app: {win['app'] or '(unknown)'}" + (f" — {win['title']}" if win.get("title") else ""),
        f"Open apps ({len(apps)}): {', '.join(apps[:25])}" + (", …" if len(apps) > 25 else "") if apps else "Open apps: (unavailable)",
        f"Clipboard: {clip_info}",
    ]
    if sys_st.get("volume") is not None:
        lines.append(f"Audio: {sys_st['volume']}%" + (" (muted)" if sys_st.get("muted") else ""))
    if sys_st.get("battery"):
        lines.append(f"Battery: {sys_st['battery']}")
    return "\n".join(lines)


# ------------------------------------------------------------------ lightweight browser inspect
class _HtmlText(HTMLParser):
    def __init__(self, base_url: str):
        super().__init__()
        self.base_url = base_url
        self._skip = 0
        self.title = ""
        self._in_title = False
        self.chunks: list[str] = []
        self.links: list[tuple[str, str]] = []
        self._href = ""
        self._link_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in ("script", "style", "noscript", "svg"):
            self._skip += 1
        elif t == "title":
            self._in_title = True
        elif t == "a" and not self._skip:
            href = dict(attrs).get("href") or ""
            if href and not href.startswith(("javascript:", "#")):
                self._href = urljoin(self.base_url, href)
                self._link_text = []
        elif t in ("p", "div", "br", "li", "h1", "h2", "h3", "h4", "tr") and not self._skip:
            self.chunks.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("script", "style", "noscript", "svg") and self._skip:
            self._skip -= 1
        elif t == "title":
            self._in_title = False
        elif t == "a" and self._href:
            label = " ".join("".join(self._link_text).split())[:100]
            if label or self._href:
                self.links.append((label or self._href, self._href))
            self._href = ""
            self._link_text = []

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        if self._in_title:
            self.title += data
        if self._href:
            self._link_text.append(data)
        self.chunks.append(data)


def _extract_html(raw_html: str, base_url: str, mode: str) -> str:
    parser = _HtmlText(base_url)
    parser.feed(raw_html)
    title = " ".join(parser.title.split())[:200]
    if mode == "links":
        seen = set()
        rows = []
        for label, href in parser.links:
            if href in seen:
                continue
            seen.add(href)
            rows.append(f"- {label}: {href}")
            if len(rows) >= 80:
                break
        head = f"Title: {title}\nURL: {base_url}\n\n" if title else f"URL: {base_url}\n\n"
        return head + ("\n".join(rows) or "(no links found)")
    text = html.unescape("".join(parser.chunks))
    lines = [" ".join(ln.split()) for ln in text.splitlines()]
    body = "\n".join(ln for ln in lines if ln)
    if len(body) > MAX_BROWSER_TEXT:
        body = body[:MAX_BROWSER_TEXT] + "\n… (truncated)"
    head = f"Title: {title}\nURL: {base_url}\n\n" if title else f"URL: {base_url}\n\n"
    return head + (body or "(no readable text)")


async def browser_inspect(home: Path, url: str, mode: str = "text", wait_ms: int = 1500) -> dict[str, Any]:
    """Render a web page via headless Chrome/Chromium/Edge (or plain HTTP fallback for text/links)."""
    u = _valid_http_url(url)
    m = str(mode or "text").strip().lower()
    if m not in ("text", "links", "screenshot"):
        raise ValueError("mode must be 'text', 'links', or 'screenshot'.")
    budget = max(200, min(int(wait_ms or 1500), 15000))
    chrome = find_browser()

    if m == "screenshot":
        if not chrome:
            raise RuntimeError("No headless Chrome/Chromium/Edge browser found on this computer.")
        folder = captures_dir(home)
        dest = folder / f"page-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}.png"
        code, _, err = await _exec(
            chrome, "--headless=new", "--disable-gpu", "--no-sandbox",
            "--window-size=1440,900", f"--virtual-time-budget={budget}",
            f"--screenshot={dest}", u, timeout=30.0,
        )
        if code != 0 or not dest.is_file():
            raise RuntimeError(err.decode("utf-8", "replace").strip()[:300] or "Browser screenshot failed.")
        os.chmod(dest, 0o600)
        _prune_captures(folder)
        raw = dest.read_bytes()
        return {
            "kind": "screenshot",
            "path": str(dest),
            "name": dest.name,
            "mime": "image/png",
            "size": len(raw),
            "b64": base64.b64encode(raw).decode("ascii") if len(raw) <= MAX_IMAGE_BYTES else "",
            "url": u,
        }

    # text or links: try headless browser DOM dump first so SPAs render; fall back to urllib
    raw_html = ""
    if chrome:
        code, out, _ = await _exec(
            chrome, "--headless=new", "--disable-gpu", "--no-sandbox",
            f"--virtual-time-budget={budget}", "--dump-dom", u, timeout=30.0,
        )
        if code == 0 and out:
            raw_html = out.decode("utf-8", "replace")
    if not raw_html:
        def _fetch() -> str:
            req = urllib.request.Request(u, headers={"User-Agent": "Alfred/1.0"})
            with urllib.request.urlopen(req, timeout=15, context=_tls()) as r:  # noqa: S310
                return r.read(2_000_000).decode("utf-8", "replace")
        try:
            raw_html = await asyncio.to_thread(_fetch)
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise RuntimeError(f"Could not load {u}: {exc}") from None
    return {"kind": m, "url": u, "text": _extract_html(raw_html, u, m)}
