"""Alfred for Windows: starts Alfred (the core, in the background) and opens its window.

    pythonw alfred.pyw               start Alfred if it isn't running, then open the window
    pythonw alfred.pyw --background  only start Alfred (the Startup shortcut, at sign-in)

The window is Microsoft Edge in app mode (Edge comes with Windows 10 and 11) with its own profile, so it
has no tabs or address bar and doesn't mix with the person's browsing. The page gets this computer's
token in the address (#t=...), the same way the Linux and Mac windows do.
Laid out by packaging/release-windows.sh: python\\, lib\\, ui\\, VERSION, release.pub, update.url.
"""
import os
import shutil
import socket
import subprocess
import sys
import time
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


def open_window() -> None:
    token = ""
    for _ in range(50):  # Alfred writes it on its first start
        try:
            token = (CONF / "desktop.token").read_text().strip()
            break
        except OSError:
            time.sleep(0.2)
    url = f"{BASE}/#t={token}" if token else BASE
    browser = edge()
    if browser:
        subprocess.Popen([browser, f"--app={url}", f"--user-data-dir={LOCAL / 'window'}", "--no-first-run",
                          "--window-size=480,860"], creationflags=DETACHED, close_fds=True)
    else:
        webbrowser.open(url)


def main() -> None:
    if not running():
        start_core()
    if "--background" in sys.argv:
        return
    if not wait_up(40):
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, f"Alfred didn't start. Details are in {LOCAL / 'alfred.log'}.", "Alfred", 0x10)
        return
    open_window()


if __name__ == "__main__":
    main()
