"""Creative Video & Audio Pipelines (ffmpeg + local TinyASR/Whisper).

Headless media tools that work across macOS, Linux, and Windows (even while the computer is locked!):
- `probe`: inspect duration, resolution, fps, codecs, audio presence, size.
- `trim`: clean start..end cut.
- `cut_silences`: auto-detect silent gaps (`silencedetect`) and splice active speech cleanly.
- `subtitles`: extract 16 kHz audio, transcribe locally via `voice.py` (English & Persian, zero cloud),
  write a clean `.srt` file, and optionally burn subtitles into the video.
- `compress`: presets for `phone` (720p H.264), `social` (1080x1920 9:16 reel), `tiny` (480p), `audio_mp3`.
- `thumbnail`: extract a crisp JPEG preview frame.

Safety: never reads or writes inside Alfred's config dir (`home`), never overwrites existing output files,
and passes every argument as strict argv (never `shell=True`).
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

PRESETS = ("phone", "social", "tiny", "audio_mp3")


class MediaError(RuntimeError):
    """Safe user-facing message."""


def find_bin(name: str) -> str:
    if p := shutil.which(name):
        return p
    for extra in ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"):
        cand = Path(extra) / name
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return ""


def ffmpeg_status() -> dict[str, Any]:
    ff = find_bin("ffmpeg")
    fp = find_bin("ffprobe")
    return {
        "available": bool(ff),
        "ffmpeg": ff,
        "ffprobe": fp,
        "install_hint": "" if ff else "Install ffmpeg: `brew install ffmpeg` (Mac), `sudo apt install ffmpeg` (Linux), or `winget install Gyan.FFmpeg` (Windows).",
    }


def _need_bin(name: str) -> str:
    p = find_bin(name)
    if not p:
        raise MediaError(f"`{name}` isn't installed on this computer. {ffmpeg_status()['install_hint']}")
    return p


async def _exec(*args: str, timeout: float = 300.0) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *args, stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        raise MediaError(f"Media command timed out after {int(timeout)}s.") from None
    return int(proc.returncode or 0), (out or b"").decode("utf-8", "replace"), (err or b"").decode("utf-8", "replace")


def _safe_in(path: str, workdir: Path, home: Path) -> Path:
    raw = str(path or "").strip()
    if not raw:
        raise MediaError("Give a video or audio file path.")
    p = Path(os.path.expanduser(raw))
    if not p.is_absolute():
        p = workdir / p
    p = p.resolve()
    if p.is_relative_to(home.resolve()):
        raise MediaError("Alfred's own settings directory cannot be used as media input.")
    if not p.is_file():
        raise MediaError(f"File not found: {p}")
    return p


def _unique_out(src: Path, suffix_tag: str, ext: str, out_dir: Path | None, home: Path) -> Path:
    folder = (out_dir or src.parent).resolve()
    if folder.is_relative_to(home.resolve()):
        raise MediaError("Cannot write media outputs into Alfred's config directory.")
    folder.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r"[^\w.\- ]+", "_", src.stem)[:80] or "media"
    ext = ext if ext.startswith(".") else f".{ext}"
    cand = folder / f"{stem}-{suffix_tag}{ext}"
    n = 2
    while cand.exists():
        cand = folder / f"{stem}-{suffix_tag}-{n}{ext}"
        n += 1
    return cand


def parse_silences(stderr_text: str, total_duration: float, pad: float = 0.15) -> list[tuple[float, float]]:
    """Parse ffmpeg `silencedetect` output into non-silent speech intervals [(start, end), ...]."""
    silences: list[tuple[float, float]] = []
    cur_start: float | None = None
    for ln in stderr_text.splitlines():
        m1 = re.search(r"silence_start:\s*([0-9.]+)", ln)
        if m1:
            cur_start = float(m1.group(1))
        m2 = re.search(r"silence_end:\s*([0-9.]+)", ln)
        if m2 and cur_start is not None:
            silences.append((cur_start, float(m2.group(1))))
            cur_start = None
    if cur_start is not None and total_duration > cur_start:
        silences.append((cur_start, total_duration))

    keep: list[tuple[float, float]] = []
    cursor = 0.0
    for s0, s1 in sorted(silences):
        a = max(0.0, cursor - (pad if cursor > 0 else 0.0))
        b = min(total_duration, s0 + pad)
        if b - a >= 0.12:
            if keep and a <= keep[-1][1]:
                keep[-1] = (keep[-1][0], max(keep[-1][1], b))
            else:
                keep.append((a, b))
        cursor = max(cursor, s1)
    if total_duration - cursor >= 0.12:
        a = max(0.0, cursor - (pad if cursor > 0 else 0.0))
        if keep and a <= keep[-1][1]:
            keep[-1] = (keep[-1][0], total_duration)
        else:
            keep.append((a, total_duration))
    return [(round(a, 3), round(b, 3)) for a, b in keep]


def _fmt_srt_time(sec: float) -> str:
    ms = max(0, int(round(sec * 1000)))
    h, ms = divmod(ms, 3600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def build_srt(transcript: str, duration: float, words_per_cue: int = 8) -> str:
    """Turn a plain English/Persian transcript + total duration into timed SRT subtitle cues."""
    words = [w for w in str(transcript or "").split() if w]
    if not words:
        return ""
    total = max(1.0, float(duration or len(words) * 0.45))
    chunks = [" ".join(words[i:i + words_per_cue]) for i in range(0, len(words), words_per_cue)]
    total_chars = max(1, sum(len(c) for c in chunks))
    out, cur = [], 0.0
    for idx, ch in enumerate(chunks, 1):
        span = max(0.8, total * (len(ch) / total_chars))
        end = min(total, cur + span) if idx < len(chunks) else max(cur + 0.6, total)
        out.append(f"{idx}\n{_fmt_srt_time(cur)} --> {_fmt_srt_time(end)}\n{ch}\n")
        cur = end
    return "\n".join(out)


class MediaStudio:
    """Cross-platform headless video & audio pipelines."""

    def __init__(self, home: Path, workdir: Path, out_dir: Path, voice=None, audit=None):
        self.home, self.workdir, self.out_dir = home, workdir, out_dir
        self.voice = voice
        self.audit = audit or (lambda *a, **k: None)

    def status(self) -> dict[str, Any]:
        return {**ffmpeg_status(), "voice_ready": bool(self.voice and self.voice.available().get("stt")), "out_dir": str(self.out_dir)}

    async def probe(self, path: str) -> dict[str, Any]:
        src = _safe_in(path, self.workdir, self.home)
        fp = _need_bin("ffprobe")
        code, out, err = await _exec(fp, "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", str(src), timeout=20.0)
        if code != 0:
            raise MediaError(err.strip()[:200] or "ffprobe failed.")
        raw = json.loads(out or "{}")
        fmt = raw.get("format") or {}
        streams = raw.get("streams") or []
        v = next((s for s in streams if s.get("codec_type") == "video"), {})
        a = next((s for s in streams if s.get("codec_type") == "audio"), {})
        return {
            "path": str(src), "name": src.name, "size": src.stat().st_size,
            "duration": round(float(fmt.get("duration") or 0.0), 2),
            "width": int(v.get("width") or 0), "height": int(v.get("height") or 0),
            "video_codec": str(v.get("codec_name") or ""), "audio_codec": str(a.get("codec_name") or ""),
            "has_video": bool(v), "has_audio": bool(a),
        }

    async def trim(self, path: str, start: float, end: float) -> dict[str, Any]:
        src = _safe_in(path, self.workdir, self.home)
        ff = _need_bin("ffmpeg")
        s0, s1 = max(0.0, float(start)), float(end)
        if s1 <= s0:
            raise MediaError("End time must be greater than start time.")
        dst = _unique_out(src, f"trim-{int(s0)}-{int(s1)}", src.suffix or ".mp4", self.out_dir, self.home)
        code, _, err = await _exec(ff, "-y", "-ss", f"{s0:.3f}", "-to", f"{s1:.3f}", "-i", str(src), "-c", "copy", str(dst))
        if code != 0 or not dst.is_file():
            raise MediaError(err.strip()[-240:] or "ffmpeg trim failed.")
        self.audit("media_trim", f"{src.name} -> {dst.name}", "auto", "ok")
        return {"path": str(dst), "name": dst.name, "size": dst.stat().st_size, "start": s0, "end": s1}

    async def cut_silences(self, path: str, threshold_db: float = -32.0, min_silence: float = 0.6, pad: float = 0.15) -> dict[str, Any]:
        src = _safe_in(path, self.workdir, self.home)
        ff = _need_bin("ffmpeg")
        info = await self.probe(str(src))
        dur = float(info["duration"])
        if dur <= 0:
            raise MediaError("Couldn't read media duration.")
        code, _, err = await _exec(
            ff, "-i", str(src), "-af", f"silencedetect=noise={float(threshold_db):.1f}dB:d={max(0.2, float(min_silence)):.2f}",
            "-f", "null", "-", timeout=180.0,
        )
        if code != 0:
            raise MediaError(err.strip()[-240:] or "Silence detection failed.")
        keep = parse_silences(err, dur, pad=max(0.0, min(0.5, float(pad))))
        if not keep:
            raise MediaError("Entire clip appeared silent at that threshold; try a quieter threshold like -42 dB.")
        if len(keep) == 1 and keep[0][0] <= 0.1 and keep[0][1] >= dur - 0.1:
            return {"path": str(src), "name": src.name, "size": src.stat().st_size, "segments": 1, "saved_sec": 0.0, "note": "No significant silences found."}

        dst = _unique_out(src, "nosilence", src.suffix or ".mp4", self.out_dir, self.home)
        filters = []
        v_in, a_in = [], []
        for idx, (a, b) in enumerate(keep[:60]):
            if info["has_video"]:
                filters.append(f"[0:v]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS[v{idx}]")
                v_in.append(f"[v{idx}]")
            if info["has_audio"]:
                filters.append(f"[0:a]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS[a{idx}]")
                a_in.append(f"[a{idx}]")
        n = min(len(keep), 60)
        if info["has_video"] and info["has_audio"]:
            concat_in = "".join(f"[v{i}][a{i}]" for i in range(n))
            filters.append(f"{concat_in}concat=n={n}:v=1:a=1[vout][aout]")
            maps = ["-map", "[vout]", "-map", "[aout]"]
        elif info["has_audio"]:
            filters.append(f"{''.join(a_in)}concat=n={n}:v=0:a=1[aout]")
            maps = ["-map", "[aout]"]
        else:
            filters.append(f"{''.join(v_in)}concat=n={n}:v=1:a=0[vout]")
            maps = ["-map", "[vout]"]
        code2, _, err2 = await _exec(ff, "-y", "-i", str(src), "-filter_complex", ";".join(filters), *maps, str(dst), timeout=300.0)
        if code2 != 0 or not dst.is_file():
            raise MediaError(err2.strip()[-240:] or "Couldn't splice non-silent segments.")
        kept_sec = sum(b - a for a, b in keep[:60])
        self.audit("media_cut_silences", f"{src.name} -> {dst.name} (saved {dur - kept_sec:.1f}s)", "auto", "ok")
        return {"path": str(dst), "name": dst.name, "size": dst.stat().st_size, "segments": n, "saved_sec": round(max(0.0, dur - kept_sec), 1)}

    async def subtitles(self, path: str, burn: bool = False) -> dict[str, Any]:
        src = _safe_in(path, self.workdir, self.home)
        if not self.voice:
            raise MediaError("Local voice transcription (voice.py) isn't available.")
        ff = _need_bin("ffmpeg")
        info = await self.probe(str(src))
        with tempfile.TemporaryDirectory() as td:
            wav = Path(td) / "audio.wav"
            code, _, err = await _exec(ff, "-y", "-i", str(src), "-vn", "-ac", "1", "-ar", "16000", str(wav), timeout=120.0)
            if code != 0 or not wav.is_file():
                raise MediaError(err.strip()[-220:] or "Couldn't extract audio for subtitles.")
            heard = await self.voice.hear(wav.read_bytes())
        transcript = str(heard.get("text") or "").strip()
        if not transcript:
            raise MediaError("No speech detected in this clip.")
        srt_text = build_srt(transcript, float(info["duration"] or 10.0))
        srt_path = _unique_out(src, "subs", ".srt", self.out_dir, self.home)
        srt_path.write_text(srt_text, encoding="utf-8")
        res: dict[str, Any] = {"srt_path": str(srt_path), "lang": heard.get("lang") or "en", "transcript": transcript[:1000], "burned_path": ""}
        if burn and info["has_video"]:
            burned = _unique_out(src, "subtitled", ".mp4", self.out_dir, self.home)
            esc_srt = str(srt_path).replace("\\", "/").replace(":", "\\:")
            code2, _, err2 = await _exec(ff, "-y", "-i", str(src), "-vf", f"subtitles='{esc_srt}'", "-c:a", "copy", str(burned), timeout=300.0)
            if code2 != 0 or not burned.is_file():
                raise MediaError(err2.strip()[-220:] or "Couldn't burn subtitles into video.")
            res["burned_path"] = str(burned)
        self.audit("media_subtitles", f"{src.name} -> {srt_path.name}", "auto", "ok")
        return res

    async def compress(self, path: str, preset: str = "phone") -> dict[str, Any]:
        src = _safe_in(path, self.workdir, self.home)
        p = str(preset or "phone").lower()
        if p not in PRESETS:
            raise MediaError(f"Preset must be one of: {', '.join(PRESETS)}.")
        ff = _need_bin("ffmpeg")
        if p == "audio_mp3":
            dst = _unique_out(src, "audio", ".mp3", self.out_dir, self.home)
            args = [ff, "-y", "-i", str(src), "-vn", "-c:a", "libmp3lame", "-b:a", "192k", str(dst)]
        elif p == "social":
            dst = _unique_out(src, "reel", ".mp4", self.out_dir, self.home)
            args = [ff, "-y", "-i", str(src), "-vf", "scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2",
                    "-c:v", "libx264", "-crf", "23", "-preset", "veryfast", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(dst)]
        elif p == "tiny":
            dst = _unique_out(src, "tiny", ".mp4", self.out_dir, self.home)
            args = [ff, "-y", "-i", str(src), "-vf", "scale=-2:480", "-c:v", "libx264", "-crf", "30", "-preset", "veryfast",
                    "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", str(dst)]
        else:  # phone
            dst = _unique_out(src, "phone", ".mp4", self.out_dir, self.home)
            args = [ff, "-y", "-i", str(src), "-vf", "scale=-2:720", "-c:v", "libx264", "-crf", "25", "-preset", "veryfast",
                    "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(dst)]
        code, _, err = await _exec(*args, timeout=300.0)
        if code != 0 or not dst.is_file():
            raise MediaError(err.strip()[-240:] or "ffmpeg compress failed.")
        self.audit("media_compress", f"{src.name} ({p}) -> {dst.name}", "auto", "ok")
        return {"path": str(dst), "name": dst.name, "size": dst.stat().st_size, "preset": p}

    async def thumbnail(self, path: str, at_sec: float | None = None) -> dict[str, Any]:
        src = _safe_in(path, self.workdir, self.home)
        ff = _need_bin("ffmpeg")
        sec = float(at_sec) if at_sec is not None else max(0.5, float((await self.probe(str(src))).get("duration") or 5.0) * 0.2)
        dst = _unique_out(src, "thumb", ".jpg", self.out_dir, self.home)
        code, _, err = await _exec(ff, "-y", "-ss", f"{sec:.2f}", "-i", str(src), "-vframes", "1", "-q:v", "3", str(dst), timeout=30.0)
        if code != 0 or not dst.is_file():
            raise MediaError(err.strip()[-200:] or "Couldn't extract thumbnail.")
        return {"path": str(dst), "name": dst.name, "size": dst.stat().st_size, "at_sec": round(sec, 2)}
