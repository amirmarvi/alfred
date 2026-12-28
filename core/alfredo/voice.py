"""Alfred's own ears and voice, on this computer: TinyASR (or Whisper) hears, Piper speaks. Nothing leaves the machine.

Both are optional. If the packages or models are missing, `available()` says so and the screens
keep using the phone's or browser's built-in speech.

Models live under `~/.config/alfredo/models/`:
- `tinyasr/<model>.tzf.gz` + `silero_vad.onnx.gz` (~32 MB for bilingual `en-fa`, ~46 MB RAM)
- `whisper/` (fallback when TinyASR or its model isn't installed, e.g. on Windows)
- `voices/` (Piper TTS ONNX voices)
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import wave
from pathlib import Path

HOME = Path(os.environ.get("ALFREDO_HOME", Path.home() / ".config" / "alfredo"))
VOICES = HOME / "voices"
MODELS = HOME / "models" / "whisper"
TINYASR_MODELS = HOME / "models" / "tinyasr"
VOICE_CONFIG = HOME / "voice.json"
# Hearing engine: "auto" prefers TinyASR when installed + model present, else Whisper.
ASR_ENGINE = os.environ.get("ALFREDO_ASR_ENGINE", "auto").strip().lower()
TINYASR_MODEL = os.environ.get("ALFREDO_TINYASR_MODEL", "en-fa")
TINYASR_THREADS = int(os.environ.get("ALFREDO_TINYASR_THREADS", str(min(4, os.cpu_count() or 4))))
# Speaking engine: "auto" prefers Gemini TTS when a key is configured (voice.json or env), else Piper.
TTS_ENGINE = os.environ.get("ALFREDO_TTS_ENGINE", "auto").strip().lower()
GEMINI_TTS_MODEL = os.environ.get("ALFREDO_GEMINI_TTS_MODEL", "gemini-3.8-flash-lite-tts")
GEMINI_VOICE = os.environ.get("ALFREDO_GEMINI_VOICE", "Charon")
GEMINI_VOICE_FA = os.environ.get("ALFREDO_GEMINI_VOICE_FA", "Sulafat")
GEMINI_TTS_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
# Two Whisper models, measured on this PC (Piper-spoken test sentences, 12 threads):
#   small           ~2.5 s/sentence, English ~8% character errors, Persian ~37%
#   large-v3-turbo  ~6 s/sentence,   English ~3%,                 Persian ~4%
# So small picks the language (fast) and writes English; turbo writes Persian.
WHISPER_FAST = os.environ.get("ALFREDO_WHISPER_FAST", "small")
WHISPER_FA = os.environ.get("ALFREDO_WHISPER_FA", "large-v3-turbo")
THREADS = int(os.environ.get("ALFREDO_WHISPER_THREADS", str(min(12, os.cpu_count() or 4))))
VOICE = {"en": os.environ.get("ALFREDO_VOICE_EN", "en_GB-alan-medium"),
         "fa": os.environ.get("ALFREDO_VOICE_FA", "fa_IR-gyro-medium")}
IDLE_UNLOAD = int(os.environ.get("ALFREDO_VOICE_IDLE", "900"))  # free RAM after 15 quiet minutes
# Words Whisper hears often here; the hint makes it spell them right instead of guessing. One per
# language: a mixed hint made turbo write an English sentence in Persian letters.
HINT = {"en": "Alfred, Kubernetes, kubectl, cluster, node, pod, namespace, deploy, restart, logs, workers.",
        "fa": "آلفرد، کلاستر، نود، پاد، سرور، سرویس، لاگ، ری‌استارت، دیپلوی، حافظه."}
PERSIAN = re.compile(r"[\u0600-\u06FF]")
MAX_AUDIO = 10 * 1024 * 1024
MAX_SPEAK = 1200


def lang_of(text: str) -> str:
    return "fa" if PERSIAN.search(text) else "en"


def decode(data: bytes, rate: int = 16000):
    """Any audio the screens record (webm/opus, ogg, wav, m4a) -> 16 kHz mono float32.
    Done here rather than by faster-whisper, whose loader passes an argument PyAV 15+ dropped."""
    import av
    import numpy as np
    chunks = []
    with av.open(io.BytesIO(data), mode="r") as c:
        rs = av.AudioResampler(format="s16", layout="mono", rate=rate)
        for frame in c.decode(audio=0):
            chunks += [f.to_ndarray().reshape(-1) for f in rs.resample(frame)]
        chunks += [f.to_ndarray().reshape(-1) for f in rs.resample(None)]
    if not chunks:
        return np.zeros(0, np.float32)
    return np.concatenate(chunks).astype(np.float32) / 32768.0


def _wav16_bytes(audio, rate: int = 16000) -> bytes:
    """16 kHz mono float32 [-1, 1] -> clean 16-bit PCM WAV bytes."""
    import numpy as np
    pcm = (np.clip(audio, -1.0, 1.0) * 32767.0).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


def _downloaded(name: str) -> bool:
    try:
        from faster_whisper.utils import download_model
        download_model(name, local_files_only=True, cache_dir=str(MODELS))
        return True
    except Exception:
        return False


def _tinyasr_files(model: str = TINYASR_MODEL) -> tuple[Path | str, Path | None] | None:
    """Locate local TinyASR model + Silero VAD without network access, or None if unavailable."""
    try:
        import tinyasr  # noqa: F401
    except ImportError:
        return None
    explicit = Path(model)
    rec = explicit if explicit.is_file() else next(
        (p for p in (TINYASR_MODELS / f"{model}.tzf.gz", TINYASR_MODELS / f"{model}.tzf") if p.is_file()),
        None,
    )
    vad = next(
        (p for p in (TINYASR_MODELS / "silero_vad.onnx.gz", TINYASR_MODELS / "silero_vad.onnx") if p.is_file()),
        None,
    )
    if rec is not None and vad is not None:
        return rec, vad
    # Fall back to tinyasr's own verified cache if the user pre-populated it with `tinyasr`.
    try:
        from tinyasr import _models
        if model in _models.MODEL_IDS:
            _models._cached(model, offline=True)
            _models._cached(_models.VAD, offline=True)
            return model, None
    except Exception:
        pass
    return None


def _tinyasr_lang(result, text: str) -> str | None:
    if not text:
        return None
    if PERSIAN.search(text):
        return "fa"
    counts: dict[str, int] = {}
    for piece in getattr(result, "pieces", ()) or ():
        code = (getattr(piece, "language", "") or "").lower()[:2]
        if code in ("en", "fa"):
            counts[code] = counts.get(code, 0) + max(1, len(getattr(piece, "words", ()) or ()))
    if counts:
        return max(counts, key=counts.get)
    return lang_of(text)


def download_tinyasr(model: str = TINYASR_MODEL, dest: Path = TINYASR_MODELS) -> tuple[Path, Path]:
    """Download and SHA-256-verify a TinyASR model pack and Silero VAD into `~/.config/alfredo/models/tinyasr/`."""
    from tinyasr import _models
    if model not in _models.MODEL_IDS:
        raise ValueError(f"Unknown TinyASR model {model!r}; choices: {', '.join(_models.MODEL_IDS)}")
    dest.mkdir(parents=True, exist_ok=True)
    targets = [(model, dest / f"{model}.tzf.gz"), (_models.VAD, dest / "silero_vad.onnx.gz")]
    saved: list[Path] = []
    for asset_id, target in targets:
        meta = _models.ASSETS[asset_id]
        url, size, digest = meta["url"], int(meta["size"]), meta["sha256"]
        if target.is_file() and target.stat().st_size == size:
            h = hashlib.sha256()
            with target.open("rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
            if h.hexdigest() == digest:
                saved.append(target)
                continue
        if not url.startswith("https://"):
            raise ValueError(f"{asset_id}: refusing non-HTTPS URL")
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(dir=dest, prefix=f".{target.name}.", delete=False) as f:
                tmp = Path(f.name)
                h = hashlib.sha256()
                total = 0
                with urllib.request.urlopen(url, timeout=60) as resp:
                    while chunk := resp.read(1 << 20):
                        total += len(chunk)
                        if total > size:
                            break
                        h.update(chunk)
                        f.write(chunk)
            if total != size or h.hexdigest() != digest:
                raise OSError(f"{asset_id}: size or SHA-256 mismatch")
            os.replace(tmp, target)
            tmp = None
            saved.append(target)
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)
    return saved[0], saved[1]


def _voice_cfg() -> dict:
    """Read optional `~/.config/alfredo/voice.json` (0600) merged with env overrides."""
    cfg: dict = {}
    try:
        if VOICE_CONFIG.is_file():
            data = json.loads(VOICE_CONFIG.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                cfg = data
    except Exception:
        cfg = {}
    engine = (os.environ.get("ALFREDO_TTS_ENGINE") or cfg.get("tts_engine") or TTS_ENGINE or "auto").strip().lower()
    key = (os.environ.get("ALFREDO_GEMINI_TTS_KEY") or cfg.get("gemini_api_key") or "").strip()
    model = (os.environ.get("ALFREDO_GEMINI_TTS_MODEL") or cfg.get("gemini_model") or GEMINI_TTS_MODEL).strip()
    default_voice = (os.environ.get("ALFREDO_GEMINI_VOICE") or cfg.get("gemini_voice") or "").strip()
    voice_en = (os.environ.get("ALFREDO_GEMINI_VOICE_EN") or cfg.get("gemini_voice_en") or default_voice or GEMINI_VOICE).strip()
    voice_fa = (os.environ.get("ALFREDO_GEMINI_VOICE_FA") or cfg.get("gemini_voice_fa") or default_voice or GEMINI_VOICE_FA).strip()
    return {
        "tts_engine": engine,
        "gemini_api_key": key,
        "gemini_model": model,
        "gemini_voice": {"en": voice_en, "fa": voice_fa},
    }


def save_gemini_config(api_key: str, model: str | None = None, voice: str | None = None, path: Path | None = None) -> Path:
    """Persist Gemini TTS settings into `~/.config/alfredo/voice.json` with 0600 permissions."""
    target = path or VOICE_CONFIG
    target.parent.mkdir(parents=True, exist_ok=True)
    cfg: dict = {}
    if target.is_file():
        try:
            loaded = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cfg = loaded
        except Exception:
            cfg = {}
    cfg["gemini_api_key"] = api_key.strip()
    if model:
        cfg["gemini_model"] = model.strip()
    elif "gemini_model" not in cfg:
        cfg["gemini_model"] = GEMINI_TTS_MODEL
    if voice:
        cfg["gemini_voice"] = voice.strip()
    else:
        cfg.setdefault("gemini_voice_en", GEMINI_VOICE)
        cfg.setdefault("gemini_voice_fa", GEMINI_VOICE_FA)
    cfg.setdefault("tts_engine", "auto")
    tmp = target.with_name(f".{target.name}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
            f.write("\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, target)
        os.chmod(target, 0o600)
    finally:
        tmp.unlink(missing_ok=True)
    return target


def _pcm_to_wav(raw: bytes, mime: str) -> bytes:
    """Ensure Gemini TTS audio bytes are a playable WAV (passthrough if already RIFF, else wrap PCM)."""
    if raw[:4] == b"RIFF":
        return raw
    m = re.search(r"rate=(\d+)", mime or "")
    rate = int(m.group(1)) if m else 24000
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(raw)
    return buf.getvalue()


GEMINI_TTS_FALLBACK = {
    "gemini-3.8-flash-lite-tts": "gemini-3.8-flash-tts",
    "gemini-3.8-flash-tts": "gemini-3.8-flash-lite-tts",
}


def _call_gemini_tts(text: str, lang: str, key: str, model: str, voice_name: str) -> bytes:
    payload = json.dumps({
        "contents": [{"parts": [{"text": text}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice_name}}},
        },
    }).encode("utf-8")
    req = urllib.request.Request(
        GEMINI_TTS_URL.format(model=model),
        data=payload,
        headers={"Content-Type": "application/json", "x-goog-api-key": key},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    for cand in data.get("candidates") or ():
        for part in (cand.get("content") or {}).get("parts") or ():
            inline = part.get("inlineData") or {}
            b64 = inline.get("data")
            if b64:
                return _pcm_to_wav(base64.b64decode(b64), inline.get("mimeType", ""))
    raise RuntimeError("Gemini TTS returned no audio")


def _speak_gemini(text: str, lang: str, cfg: dict) -> bytes:
    """Synthesize speech via Gemini TTS API; returns WAV bytes (falls back to sibling model on 429)."""
    key = cfg["gemini_api_key"]
    model = cfg["gemini_model"]
    voice_name = cfg["gemini_voice"].get(lang) or GEMINI_VOICE
    try:
        return _call_gemini_tts(text, lang, key, model, voice_name)
    except urllib.error.HTTPError as e:
        alt = GEMINI_TTS_FALLBACK.get(model)
        if e.code == 429 and alt:
            return _call_gemini_tts(text, lang, key, alt, voice_name)
        raise


class Voice:
    def __init__(self) -> None:
        self._tinyasr: object | None = None
        self._whisper: dict[str, object] = {}
        self._piper: dict[str, object] = {}
        self._lock = threading.Lock()
        self._used = time.monotonic()

    @staticmethod
    def _pick_engine(tiny_ok: bool, whisper_ok: bool) -> str | None:
        if ASR_ENGINE == "tinyasr":
            return "tinyasr" if tiny_ok else None
        if ASR_ENGINE == "whisper":
            return "whisper" if whisper_ok else None
        if tiny_ok:
            return "tinyasr"
        if whisper_ok:
            return "whisper"
        return None

    @staticmethod
    def _pick_tts(gemini_ok: bool, piper_ok: bool, pref: str) -> str | None:
        if pref == "gemini":
            return "gemini" if gemini_ok else None
        if pref == "piper":
            return "piper" if piper_ok else None
        if gemini_ok:
            return "gemini"
        if piper_ok:
            return "piper"
        return None

    @staticmethod
    def _piper_available() -> dict[str, bool]:
        try:
            import piper_tts  # noqa: F401
            return {lang: (VOICES / f"{name}.onnx").is_file() for lang, name in VOICE.items()}
        except ImportError:
            return {lang: False for lang in VOICE}

    def available(self) -> dict:
        tiny_ok = _tinyasr_files(TINYASR_MODEL) is not None
        try:
            import faster_whisper  # noqa: F401
            whisper_ok = _downloaded(WHISPER_FAST)
            fa_model = WHISPER_FA if _downloaded(WHISPER_FA) else WHISPER_FAST
        except ImportError:
            whisper_ok, fa_model = False, None
        engine = self._pick_engine(tiny_ok, whisper_ok)
        cfg = _voice_cfg()
        gemini_ok = bool(cfg["gemini_api_key"])
        piper_speak = self._piper_available()
        tts_engine = self._pick_tts(gemini_ok, any(piper_speak.values()), cfg["tts_engine"])
        if tts_engine == "gemini":
            speak = {lang: True for lang in VOICE}
        elif tts_engine == "piper":
            speak = piper_speak
        else:
            speak = {lang: False for lang in VOICE}
        return {
            "hear": engine is not None,
            "engine": engine,
            "tinyasr": TINYASR_MODEL if tiny_ok else None,
            "speak": speak,
            "tts_engine": tts_engine,
            "gemini_tts": {"model": cfg["gemini_model"], "voice": cfg["gemini_voice"]} if gemini_ok else None,
            "whisper": {"en": WHISPER_FAST, "fa": fa_model},
            "voices": VOICE,
        }

    def _tinyasr_model(self):
        if self._tinyasr is None:
            found = _tinyasr_files(TINYASR_MODEL)
            if found is None:
                raise FileNotFoundError(f"TinyASR model {TINYASR_MODEL!r} not found in {TINYASR_MODELS}")
            from tinyasr import Model
            rec, vad = found
            self._tinyasr = Model(rec, vad=vad, offline=True, threads=TINYASR_THREADS)
        return self._tinyasr

    def _model(self, name: str):
        if name not in self._whisper:
            from faster_whisper import WhisperModel
            self._whisper[name] = WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=THREADS,
                                               download_root=str(MODELS), local_files_only=True)
        return self._whisper[name]

    def _active_engine(self) -> str:
        tiny_ok = _tinyasr_files(TINYASR_MODEL) is not None
        try:
            import faster_whisper  # noqa: F401
            whisper_ok = _downloaded(WHISPER_FAST)
        except ImportError:
            whisper_ok = False
        engine = self._pick_engine(tiny_ok, whisper_ok)
        if engine is None:
            raise RuntimeError("No local speech engine is installed")
        return engine

    # ---- hearing ----
    def _hear_tinyasr(self, audio) -> dict:
        model = self._tinyasr_model()
        langs = tuple(getattr(model, "languages", ()) or ())
        restrict = [c for c in ("en", "fa") if c in langs] if len(langs) > 2 and {"en", "fa"}.issubset(langs) else None
        wav_bytes = _wav16_bytes(audio)
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
                tmp = Path(f.name)
                f.write(wav_bytes)
            result = model.transcribe(tmp, language=restrict)
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)
        text = (result.text or "").strip()
        return {"text": text, "lang": _tinyasr_lang(result, text)}

    def _hear_whisper(self, audio) -> dict:
        # Only Persian or English are spoken here. Letting Whisper pick from all its languages
        # sometimes turns Persian into Arabic or Urdu, or (on short clips) English.
        fast = self._model(WHISPER_FAST)
        _, _, probs = fast.detect_language(audio, vad_filter=True)
        p = dict(probs)
        lang = "fa" if p.get("fa", 0) >= p.get("en", 0) else "en"
        writer = self._model(WHISPER_FA) if lang == "fa" and _downloaded(WHISPER_FA) else fast
        segs, _ = writer.transcribe(audio, language=lang, beam_size=1, vad_filter=True, without_timestamps=True,
                                    initial_prompt=HINT[lang], condition_on_previous_text=False)
        return {"text": "".join(s.text for s in segs).strip(), "lang": lang}

    def _hear(self, data: bytes) -> dict:
        with self._lock:
            self._used = time.monotonic()
            audio = decode(data)
            if audio.size < 16000 * 0.3:  # under a third of a second: nothing said
                return {"text": "", "lang": None}
            engine = self._active_engine()
            if engine == "tinyasr":
                return self._hear_tinyasr(audio)
            return self._hear_whisper(audio)

    async def hear(self, data: bytes) -> dict:
        return await asyncio.to_thread(self._hear, data)

    # ---- speaking ----
    def _speak_piper(self, text: str, lang: str) -> bytes:
        with self._lock:
            if lang not in self._piper:
                from piper_tts import PiperVoice
                self._piper[lang] = PiperVoice.load(str(VOICES / f"{VOICE[lang]}.onnx"))
            self._used = time.monotonic()
            buf = io.BytesIO()
            with wave.open(buf, "wb") as w:
                self._piper[lang].synthesize_wav(text, w)
            return buf.getvalue()

    def _speak(self, text: str, lang: str | None) -> bytes:
        lang = lang if lang in VOICE else lang_of(text)
        cfg = _voice_cfg()
        gemini_ok = bool(cfg["gemini_api_key"])
        piper_ok = self._piper_available().get(lang, False)
        tts_engine = self._pick_tts(gemini_ok, piper_ok, cfg["tts_engine"])
        if tts_engine == "gemini":
            try:
                return _speak_gemini(text, lang, cfg)
            except Exception:
                if cfg["tts_engine"] == "auto" and piper_ok:
                    return self._speak_piper(text, lang)
                raise
        if tts_engine == "piper":
            return self._speak_piper(text, lang)
        raise RuntimeError(f"No speech voice available for {lang}")

    async def speak(self, text: str, lang: str | None = None) -> bytes:
        return await asyncio.to_thread(self._speak, text[:MAX_SPEAK], lang)

    # ---- memory: the PC runs other things too ----
    async def tidy(self) -> None:
        while True:
            await asyncio.sleep(60)
            if (self._tinyasr is not None or self._whisper or self._piper) and time.monotonic() - self._used > IDLE_UNLOAD:
                with self._lock:
                    self._tinyasr = None
                    self._whisper = {}
                    self._piper = {}


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "download":
        model_id = sys.argv[2] if len(sys.argv) > 2 else TINYASR_MODEL
        rec, vad = download_tinyasr(model_id)
        print(f"Downloaded TinyASR {model_id}: {rec} ({rec.stat().st_size // 1024} KiB), VAD: {vad}")
    elif cmd == "set-gemini":
        if len(sys.argv) < 3 or not sys.argv[2].strip():
            sys.exit("Usage: python -m alfredo.voice set-gemini <api_key> [model] [voice]")
        model = sys.argv[3] if len(sys.argv) > 3 else None
        voice_name = sys.argv[4] if len(sys.argv) > 4 else None
        saved = save_gemini_config(sys.argv[2], model=model, voice=voice_name)
        print(f"Saved Gemini TTS config (0600): {saved}")
    elif cmd == "status":
        print(json.dumps({**Voice().available(), "tinyasr_dir": str(TINYASR_MODELS), "config": str(VOICE_CONFIG)}, indent=2))
    else:
        sys.exit("Usage: python -m alfredo.voice [status | download [model_id] | set-gemini <api_key> [model] [voice]]")
