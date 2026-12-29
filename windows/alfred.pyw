"""Alfred for Windows: starts Alfred (the core, in the background) and opens its window.

    pythonw alfred.pyw               start Alfred if it isn't running, then open the window
    pythonw alfred.pyw --quick       open the compact Spotlight-style quick command pill
    pythonw alfred.pyw --background  start Alfred in the background and listen for Alt+Space hotkey

The window is Microsoft Edge in app mode (Edge comes with Windows 10 and 11) with its own profile, so it
has no tabs or address bar and doesn't mix with the person's browsing. The page gets this computer's
token in the address (#t=...), the same way the Linux and Mac windows do.
Laid out by packaging/release-windows.sh: python\\, lib\\, ui\\, VERSION, release.pub, update.url.
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

APP = Path(__file__).resolve().parent
PORT = int(os.environ.get("ALFREDO_PORT", "47900"))
BASE = f"http://127.0.0.1:{PORT}"
CONF = Path.home() / ".config" / "alfredo"
LOCAL = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "Alfred"
NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW
DETACHED = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP


def running() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", PORT), timeout=0.5):
            return True
    except OSError:
        return False


def start_core() -> None:
    env = dict(os.environ, PYTHONPATH=str(APP / "lib"), ALFREDO_UI=str(APP / "ui"), ALFREDO_INSTALL=str(APP),
               ALFREDO_WORKDIR=str(Path.home()), PYTHONUTF8="1")
    url = APP / "update.url"
    if url.is_file():
        env.setdefault("ALFREDO_UPDATE_URL", url.read_text().strip())
    LOCAL.mkdir(parents=True, exist_ok=True)
    log = open(LOCAL / "alfred.log", "ab")  # noqa: SIM115  stays open for the child
    pythonw = APP / "python" / "pythonw.exe"
    p = subprocess.Popen([str(pythonw), "-m", "alfredo"], cwd=str(Path.home()), env=env, stdin=subprocess.DEVNULL,
                         stdout=log, stderr=log, creationflags=NO_WINDOW | DETACHED, close_fds=True)
    (LOCAL / "alfred.pid").write_text(str(p.pid))  # the installer stops this one before replacing files


def wait_up(seconds: float) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        if running():
            return True
        time.sleep(0.3)
    return False


def edge() -> str | None:
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        if base:
            p = Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
            if p.is_file():
                return str(p)
    return shutil.which("msedge")


def open_window(quick: bool = False) -> None:
    token = ""
    for _ in range(50):  # Alfred writes it on its first start
        try:
            token = (CONF / "desktop.token").read_text().strip()
            break
        except OSError:
            time.sleep(0.2)
    page = "pill.html" if quick else ""
    url = f"{BASE}/{page}#t={token}" if token else f"{BASE}/{page}"
    size = "--window-size=680,460" if quick else "--window-size=480,860"
    profile = LOCAL / ("pill" if quick else "window")
    browser = edge()
    if browser:
        subprocess.Popen([browser, f"--app={url}", f"--user-data-dir={profile}", "--no-first-run",
                          size], creationflags=DETACHED, close_fds=True)
    else:
        webbrowser.open(url)


def _post_core(path: str, payload: dict, method: str = "POST") -> None:
    try:
        token = (CONF / "desktop.token").read_text().strip()
        req = urllib.request.Request(BASE + path, data=json.dumps(payload).encode(), method=method,
                                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"})
        urllib.request.urlopen(req, timeout=5).read()
    except Exception:
        pass


def listen_hotkey() -> None:
    """Run a native Win32 system tray icon + global Alt+Space hotkey to summon Alfred from anywhere."""
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes

    user32, shell32, kernel32 = ctypes.windll.user32, ctypes.windll.shell32, ctypes.windll.kernel32
    MOD_ALT, VK_SPACE, WM_HOTKEY = 0x0001, 0x20, 0x0312
    WM_APP, WM_LBUTTONUP, WM_RBUTTONUP, WM_COMMAND, WM_DESTROY = 0x8000, 0x0202, 0x0205, 0x0111, 0x0002
    NIM_ADD, NIM_DELETE, NIF_MESSAGE, NIF_ICON, NIF_TIP = 0x00, 0x02, 0x01, 0x02, 0x04
    MF_STRING, MF_SEPARATOR, TPM_BOTTOMALIGN, TPM_LEFTALIGN = 0x0000, 0x0800, 0x0020, 0x0000
    ID_QUICK, ID_OPEN, ID_FOCUS, ID_ASK, ID_RISKY, ID_FULL, ID_QUIT = 101, 102, 103, 104, 105, 106, 107

    WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_long, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                    ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                    ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                    ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT),
                    ("uFlags", wintypes.UINT), ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON),
                    ("szTip", wintypes.WCHAR * 128)]

    def show_menu(hwnd):
        menu = user32.CreatePopupMenu()
        user32.AppendMenuW(menu, MF_STRING, ID_QUICK, "Quick Command (Alt+Space)")
        user32.AppendMenuW(menu, MF_STRING, ID_OPEN, "Open Alfred")
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(menu, MF_STRING, ID_FOCUS, "Focus mode (1 hour)")
        user32.AppendMenuW(menu, MF_STRING, ID_ASK, "Access: Ask first")
        user32.AppendMenuW(menu, MF_STRING, ID_RISKY, "Access: Risky only")
        user32.AppendMenuW(menu, MF_STRING, ID_FULL, "Access: Full")
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(menu, MF_STRING, ID_QUIT, "Quit tray")
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(hwnd)
        user32.TrackPopupMenu(menu, TPM_LEFTALIGN | TPM_BOTTOMALIGN, pt.x, pt.y, 0, hwnd, None)
        user32.DestroyMenu(menu)

    def wnd_proc(hwnd, msg, wp, lp):
        if msg == WM_HOTKEY and wp == 1:
            open_window(quick=True)
            return 0
        if msg == WM_APP + 1:
            if lp == WM_LBUTTONUP:
                open_window(quick=True)
            elif lp == WM_RBUTTONUP:
                show_menu(hwnd)
            return 0
        if msg == WM_COMMAND:
            cid = wp & 0xFFFF
            if cid == ID_QUICK:
                open_window(quick=True)
            elif cid == ID_OPEN:
                open_window(quick=False)
            elif cid == ID_FOCUS:
                threading.Thread(target=_post_core, args=("/api/calendar/focus", {"minutes": 60, "reason": "Focus mode"}), daemon=True).start()
            elif cid in (ID_ASK, ID_RISKY, ID_FULL):
                mode = {ID_ASK: "ask", ID_RISKY: "risky", ID_FULL: "full"}[cid]
                threading.Thread(target=_post_core, args=("/api/access", {"access": mode}, "PUT"), daemon=True).start()
            elif cid == ID_QUIT:
                user32.DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wp, lp)

    hinst = kernel32.GetModuleHandleW(None)
    proc_cb = WNDPROC(wnd_proc)
    wc = WNDCLASSW(lpfnWndProc=proc_cb, hInstance=hinst, lpszClassName="AlfredTrayWin")
    user32.RegisterClassW(ctypes.byref(wc))
    hwnd = user32.CreateWindowExW(0, "AlfredTrayWin", "Alfred", 0, 0, 0, 0, 0, None, None, hinst, None)
    nid = NOTIFYICONDATAW(cbSize=ctypes.sizeof(NOTIFYICONDATAW), hWnd=hwnd, uID=1,
                          uFlags=NIF_MESSAGE | NIF_ICON | NIF_TIP, uCallbackMessage=WM_APP + 1,
                          hIcon=user32.LoadIconW(None, ctypes.c_void_p(32512)), szTip="Alfred (Alt+Space)")
    shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))
    user32.RegisterHotKey(hwnd, 1, MOD_ALT, VK_SPACE)
    msg = wintypes.MSG()
    try:
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
    finally:
        user32.UnregisterHotKey(hwnd, 1)
        shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))


def main() -> None:
    if not running():
        start_core()
    if "--background" in sys.argv:
        if "--no-hotkey" not in sys.argv:
            listen_hotkey()
        return
    if not wait_up(40):
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, f"Alfred didn't start. Details are in {LOCAL / 'alfred.log'}.", "Alfred", 0x10)
        return
    open_window(quick="--quick" in sys.argv)


if __name__ == "__main__":
    main()
