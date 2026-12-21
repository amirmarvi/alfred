"""Alfred's own ears and voice, on this PC: Whisper hears, Piper speaks. Nothing leaves the machine.

Both are optional. If the packages or models are missing, `available()` says so and the screens
keep using the phone's or browser's built-in speech.
"""
from __future__ import annotations

import asyncio
import io
import os
import re
import threading
import time
import wave
from pathlib import Path

HOME = Path(os.environ.get("ALFREDO_HOME", Path.home() / ".config" / "alfredo"))
VOICES = HOME / "voices"
MODELS = HOME / "models" / "whisper"
# Two Whisper models, measured on this PC (Piper-spoken test sentences, 12 threads):
#   small           ~2.5 s/sentence, English ~8% character errors, Persian ~37%
#   large-v3-turbo  ~6 s/sentence,   English ~3%,                 Persian ~4%
# So small picks the language (fast) and writes English; turbo writes Persian.
WHISPER_FAST = os.environ.get("ALFREDO_WHISPER_FAST", "small")
WHISPER_FA = os.environ.get("ALFREDO_WHISPER_FA", "large-v3-turbo")
THREADS = int(os.environ.get("ALFREDO_WHISPER_THREADS", str(min(12, os.cpu_count() or 4))))
VOICE = {"en": os.environ.get("ALFREDO_VOICE_EN", "en_GB-alan-medium"),
         "fa": os.environ.get("ALFREDO_VOICE_FA", "fa_IR-gyro-medium")}
IDLE_UNLOAD = int(os.environ.get("ALFREDO_VOICE_IDLE", "900"))  # free ~2 GB of RAM after 15 quiet minutes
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


def _downloaded(name: str) -> bool:
    try:
        from faster_whisper.utils import download_model
        download_model(name, local_files_only=True, cache_dir=str(MODELS))
        return True
    except Exception:
        return False


class Voice:
    def __init__(self) -> None:
        self._whisper: dict[str, object] = {}
        self._piper: dict[str, object] = {}
        self._lock = threading.Lock()
        self._used = time.monotonic()

    def available(self) -> dict:
        try:
            import faster_whisper  # noqa: F401
            hear = _downloaded(WHISPER_FAST)
            fa_model = WHISPER_FA if _downloaded(WHISPER_FA) else WHISPER_FAST
        except ImportError:
            hear, fa_model = False, None
        try:
            import piper_tts  # noqa: F401
            speak = {lang: (VOICES / f"{name}.onnx").is_file() for lang, name in VOICE.items()}
        except ImportError:
            speak = {lang: False for lang in VOICE}
        return {"hear": hear, "speak": speak, "whisper": {"en": WHISPER_FAST, "fa": fa_model}, "voices": VOICE}

    def _model(self, name: str):
        if name not in self._whisper:
            from faster_whisper import WhisperModel
            self._whisper[name] = WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=THREADS,
                                               download_root=str(MODELS), local_files_only=True)
        return self._whisper[name]

    # ---- hearing ----
    def _hear(self, data: bytes) -> dict:
        with self._lock:
            self._used = time.monotonic()
            audio = decode(data)
            if audio.size < 16000 * 0.3:  # under a third of a second: nothing said
                return {"text": "", "lang": None}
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

    async def hear(self, data: bytes) -> dict:
        return await asyncio.to_thread(self._hear, data)

    # ---- speaking ----
    def _speak(self, text: str, lang: str | None) -> bytes:
        lang = lang if lang in VOICE else lang_of(text)
        with self._lock:
            if lang not in self._piper:
                from piper_tts import PiperVoice
                self._piper[lang] = PiperVoice.load(str(VOICES / f"{VOICE[lang]}.onnx"))
            self._used = time.monotonic()
            buf = io.BytesIO()
            with wave.open(buf, "wb") as w:
                self._piper[lang].synthesize_wav(text, w)
            return buf.getvalue()

    async def speak(self, text: str, lang: str | None = None) -> bytes:
        return await asyncio.to_thread(self._speak, text[:MAX_SPEAK], lang)

    # ---- memory: the PC runs other things too ----
    async def tidy(self) -> None:
        while True:
            await asyncio.sleep(60)
            if (self._whisper or self._piper) and time.monotonic() - self._used > IDLE_UNLOAD:
                with self._lock:
                    self._whisper = {}
                    self._piper = {}
