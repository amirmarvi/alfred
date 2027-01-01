"""Tests for Media Studio (ffmpeg/Whisper video pipelines) & Smart Model Autopilot / Offline Local LLM."""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny

from alfredo.accounts import Accounts
from alfredo.autopilot import Autopilot, classify_prompt
from alfredo.brain import MEDIA_STUDIO, Butler
from alfredo.media import MediaError, MediaStudio, build_srt, parse_silences
from alfredo.records import Records


class _FakeVoice:
    def available(self):
        return {"stt": True}

    async def hear(self, data: bytes) -> dict:
        return {"text": "سلام این یک تست زیرنویس خودکار با آلفرد است", "lang": "fa"}


def test_media_silence_parser_srt_and_safety(tmp_path, monkeypatch):
    # Silence interval parser
    stderr = """
    [silencedetect @ 0x1] silence_start: 1.50
    [silencedetect @ 0x1] silence_end: 4.00 | silence_duration: 2.50
    [silencedetect @ 0x1] silence_start: 8.20
    [silencedetect @ 0x1] silence_end: 10.00 | silence_duration: 1.80
    """
    keep = parse_silences(stderr, total_duration=12.0, pad=0.1)
    assert len(keep) == 3
    assert keep[0] == (0.0, 1.6) and keep[1] == (3.9, 8.3) and keep[2] == (9.9, 12.0)

    # Bilingual Persian/English SRT builder
    srt = build_srt("سلام این یک تست زیرنویس خودکار با آلفرد است و خیلی عالی کار میکند", duration=6.0, words_per_cue=5)
    assert "00:00:00,000 -->" in srt and "زیرنویس" in srt and "\n2\n" in srt

    # MediaStudio safety: refuses reading inside HOME
    home, work, out = tmp_path / "home", tmp_path / "work", tmp_path / "out"
    home.mkdir()
    work.mkdir()
    secret = home / "secret.mp4"
    secret.write_bytes(b"xx")
    ms = MediaStudio(home, work, out, voice=_FakeVoice())
    with pytest.raises(MediaError, match="settings directory"):
        asyncio.run(ms.probe(str(secret)))

    # End-to-end subtitles + compress with mocked ffmpeg/ffprobe
    clip = work / "demo.mp4"
    clip.write_bytes(b"fake-mp4")
    monkeypatch.setattr("alfredo.media.find_bin", lambda n: f"/usr/bin/{n}")

    async def fake_exec(*args, timeout=300.0):
        if "ffprobe" in args[0]:
            return 0, '{"format":{"duration":"8.0"},"streams":[{"codec_type":"video","width":1920,"height":1080,"codec_name":"h264"},{"codec_type":"audio","codec_name":"aac"}]}', ""
        # Write output file (last arg)
        Path(args[-1]).write_bytes(b"processed-bytes")
        return 0, "", ""

    monkeypatch.setattr("alfredo.media._exec", fake_exec)

    async def go():
        p = await ms.probe(str(clip))
        assert p["duration"] == 8.0 and p["width"] == 1920 and p["has_audio"] is True

        sub = await ms.subtitles(str(clip), burn=True)
        assert Path(sub["srt_path"]).is_file() and "آلفرد" in Path(sub["srt_path"]).read_text(encoding="utf-8")
        assert sub["lang"] == "fa" and Path(sub["burned_path"]).is_file()

        comp = await ms.compress(str(clip), preset="social")
        assert comp["preset"] == "social" and Path(comp["path"]).is_file()

        thumb = await ms.thumbnail(str(clip), at_sec=2.0)
        assert thumb["at_sec"] == 2.0 and Path(thumb["path"]).is_file()

    asyncio.run(go())


def test_autopilot_classifier_local_llm_attach_and_gates(tmp_path):
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()

    assert classify_prompt("Remind me at 5pm to call mom")[0] == "quick"
    assert classify_prompt("سلام خلاصه این متن رو بگو")[0] == "quick"
    assert classify_prompt("Fix the Python traceback in pytest")[0] == "code"
    assert classify_prompt("Design a distributed system architecture and security audit for auth")[0] == "deep"

    accounts = Accounts(home)
    records = Records(home)
    ap = Autopilot(home, accounts, lambda _: asyncio.sleep(0), records.audit)

    async def go():
        # Attach local Ollama model -> persisted in accounts.json + set as offline_fallback
        att = await ap.attach_local("ollama", "qwen2.5-coder:7b", make_offline_fallback=True)
        assert att["account"] in accounts.names()
        assert accounts.get(att["account"])["url"] == "http://127.0.0.1:11434/v1"
        assert ap.d["offline_account"] == att["account"]

        await ap.update({"mode": "auto", "fast_account": "free", "code_account": att["account"], "deep_account": "default"})
        r_quick = ap.recommend("hi, summarize this")
        assert r_quick["tier"] == "quick" and r_quick["account"] == "free"
        r_code = ap.recommend("fix python bug in script")
        assert r_code["tier"] == "code" and r_code["account"] == att["account"]
        r_deep = ap.recommend("review the full security audit and system architecture")
        assert r_deep["tier"] == "deep" and r_deep["account"] == "default"
        r_off = ap.recommend("anything", offline=True)
        assert r_off["tier"] == "offline" and r_off["account"] == att["account"]

        # Media Studio tool gate: unattended rules can probe, never run mutating renders
        b = Butler(home, work, "amir", lambda _: asyncio.sleep(0), records)
        b.rule = {"name": "Morning"}
        assert isinstance(await b._can_use_tool(MEDIA_STUDIO, {"do": "probe"}, None), PermissionResultAllow)
        assert isinstance(await b._can_use_tool(MEDIA_STUDIO, {"do": "compress"}, None), PermissionResultDeny)

    asyncio.run(go())
