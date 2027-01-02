"""Open in GapCode: the real `gapcode` in a terminal window, in one of the person's projects, for them to use.

This is the person's own GapCode session. Alfred picks the folder and the model and opens the window; he sends it no
prompt and reads nothing back. GapGPT gives GPT and Claude on a GapCode key to its coding tools, not to Alfred
(codex.gap_serves), so don't turn this into a way for Alfred to get answers from them.
"""
from __future__ import annotations

import asyncio
import json
import os
import shlex
import shutil
import sys
import tempfile
from pathlib import Path

from .codex import find_gapcode, gapcode_home


def models() -> list[dict]:
    """The models GapCode itself offers, from the list it keeps: [{"id", "label"}], [] if it has none yet."""
    try:
        got = json.loads((gapcode_home() / "models_cache.json").read_text())["models"]
        return [{"id": str(m["slug"]), "label": str(m.get("display_name") or m["slug"])}
                for m in got if m.get("visibility") == "list"]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []


def script(exe: str, folder: Path, model: str = "") -> str:
    """What the window runs. It removes itself, and leaves a shell in the project when GapCode is closed."""
    cmd = [exe, *(["--model", model] if model else [])]
    return ("#!/bin/bash\n"
            'rm -f -- "$0"\n'
            f"cd -- {shlex.quote(str(folder))} || exit 1\n"
            f"{shlex.join(cmd)}\n"
            'exec "${SHELL:-/bin/bash}" -l\n')


def script_win(exe: str, folder: Path, model: str = "") -> str:
    """The Windows terminal's script: GapCode in the project, then a shell left open."""
    cmd = f'"{exe}"' + (f' --model "{model}"' if model else "")
    return ("@echo off\r\n"
            f'cd /d "{folder}"\r\n'
            f"{cmd}\r\n"
            "cmd /k\r\n")


async def open_window(folder: Path, model: str = "") -> None:
    exe = find_gapcode()
    if not exe:
        raise RuntimeError("GapCode isn't installed on this computer.")
    if not folder.is_dir():
        raise ValueError("That project isn't on this computer.")
    if model and model not in {m["id"] for m in models()}:
        raise ValueError("GapCode doesn't offer that model.")
    if sys.platform == "win32":
        fd, path = tempfile.mkstemp(prefix="gapcode-", suffix=".cmd")
        with os.fdopen(fd, "w", newline="") as f:
            f.write(script_win(exe, folder, model))
        os.chmod(path, 0o700)
        start = ["cmd.exe", "/c", "start", "", path]
    else:
        if sys.platform == "darwin":
            start = ["open", "-a", "Terminal"]  # a .command file needs no Automation permission, unlike AppleScript
        else:
            term = shutil.which("x-terminal-emulator") or shutil.which("gnome-terminal") or shutil.which("konsole")
            if not term:
                raise RuntimeError("Couldn't find a terminal program on this computer.")
            start = [term, "--"] if term.endswith("gnome-terminal") else [term, "-e"]
        fd, path = tempfile.mkstemp(prefix="gapcode-", suffix=".command")
        with os.fdopen(fd, "w") as f:
            f.write(script(exe, folder, model))
        os.chmod(path, 0o700)
    proc = await asyncio.create_subprocess_exec(*start, path, stdin=asyncio.subprocess.DEVNULL,
                                                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    try:
        code = await asyncio.wait_for(proc.wait(), 10)
    except asyncio.TimeoutError:
        return  # a Linux terminal that stays in front: it's open
    if code:
        Path(path).unlink(missing_ok=True)
        raise RuntimeError("The terminal window didn't open.")
