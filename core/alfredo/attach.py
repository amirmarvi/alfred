"""Files attached to a prompt (the composer's paperclip, paste, drag and drop).

The screen uploads each file first (`POST /api/upload`, into `~/.config/alfredo/uploads`), then sends the prompt
with their paths. Only paths inside the uploads folder are accepted. Images go to the brain as images (Claude
image blocks, Codex `localImage`, ACP image blocks, OpenAI-style `image_url`); every attachment is also named
in the prompt by its path, so a brain that can't see images (or any other file) can still open it with its tools.
"""
from __future__ import annotations

import base64
import mimetypes
from pathlib import Path

MAX_FILES = 6
MAX_IMAGE_BYTES = 5 * 1024 * 1024  # Anthropic's per-image limit; larger images are named by path only
IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}


class Attachment:
    __slots__ = ("path", "name", "mime", "size")

    def __init__(self, path: Path):
        self.path = path
        self.name = path.name.split("-", 2)[-1] if path.name[:8].isdigit() else path.name  # drop the upload's time stamp
        self.mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        self.size = path.stat().st_size

    @property
    def image(self) -> bool:
        return self.mime in IMAGE_TYPES and self.size <= MAX_IMAGE_BYTES

    def b64(self) -> str:
        return base64.b64encode(self.path.read_bytes()).decode()

    def public(self) -> dict:
        """What the screens get: the stored file's name (to fetch a thumbnail), the shown name, the type."""
        return {"file": self.path.name, "name": self.name, "mime": self.mime, "size": self.size}


def resolve(paths, uploads: Path) -> list[Attachment]:
    """The given paths (or bare upload names) that are real files inside the uploads folder, at most MAX_FILES."""
    root = uploads.resolve()
    out: list[Attachment] = []
    for p in (paths or [])[:MAX_FILES]:
        if not isinstance(p, str) or not p.strip():
            continue
        cand = Path(p)
        if not cand.is_absolute():
            cand = root / cand
        try:
            cand = cand.resolve(strict=True)
        except (OSError, RuntimeError):
            continue
        if cand.parent != root or not cand.is_file():
            continue
        if all(a.path != cand for a in out):
            out.append(Attachment(cand))
    return out


def note(files: list[Attachment]) -> str:
    """The lines added to the prompt that name the attachments by path."""
    if not files:
        return ""
    names = "\n".join(f"- {a.path}" + (" (image, shown with this message)" if a.image else "") for a in files)
    return f"\n\n(Attached to this message, saved on this computer; open any of them by path if you need to:\n{names})"
