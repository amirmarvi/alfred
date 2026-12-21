"""Alfred's own ears and voice: Whisper and Piper on the PC, and the endpoints the screens use."""
import io
import os
import sys
import tempfile
import wave
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from alfredo import voice as V  # noqa: E402  (real model paths: the round trip below uses them)

os.environ["ALFREDO_HOME"] = tempfile.mkdtemp(prefix="alfredo-test-")  # the server's state goes here, not in ~/.config
from fastapi.testclient import TestClient  # noqa: E402
from alfredo import server  # noqa: E402

READY = V.Voice().available()
HAVE_ALL = READY["hear"] and all(READY["speak"].values())


def test_language_follows_the_script():
    assert V.lang_of("All nodes are ready.") == "en"
    assert V.lang_of("همه‌ی نودها سالم هستند.") == "fa"
    assert V.lang_of("pod های kube-system سالم‌اند") == "fa"


def _wav(seconds=1.0, rate=22050):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(rate * seconds))
    return buf.getvalue()


def test_decode_resamples_to_16k_mono():
    pytest.importorskip("av")
    audio = V.decode(_wav(1.0, 22050))
    assert audio.dtype.name == "float32" and abs(audio.size - 16000) < 200


@pytest.mark.skipif(not HAVE_ALL, reason="Whisper or Piper models not installed")
@pytest.mark.parametrize("text,lang,words", [
    ("All ten nodes are ready, and nothing has restarted.", "en", ["nodes", "ready"]),
    ("همه‌ی نودهای کلاستر سالم هستند.", "fa", ["سالم"]),
])
def test_round_trip_piper_to_whisper(text, lang, words):
    v = V.Voice()
    wav = v._speak(text, lang)
    assert wav[:4] == b"RIFF"
    heard = v._hear(wav)
    assert heard["lang"] == lang
    assert all(w in heard["text"] for w in words), heard


def test_small_picks_the_language_and_turbo_writes_persian(monkeypatch):
    pytest.importorskip("av")
    used = []

    class Fake:
        def __init__(self, name, lang):
            self.name, self.lang = name, lang

        def detect_language(self, audio, **kw):
            used.append(("detect", self.name))
            return self.lang, 0.9, [(self.lang, 0.9), ("ar", 0.05), ("fa" if self.lang == "en" else "en", 0.05)]

        def transcribe(self, audio, language, initial_prompt, **kw):
            used.append(("write", self.name, language, initial_prompt == V.HINT[language]))
            return iter([type("S", (), {"text": " ok "})()]), None

    monkeypatch.setattr(V, "_downloaded", lambda name: True)
    for spoken, writer in (("fa", V.WHISPER_FA), ("en", V.WHISPER_FAST)):
        used.clear()
        v = V.Voice()
        v._model = lambda name, s=spoken: Fake(name, s)
        assert v._hear(_wav(1.0)) == {"text": "ok", "lang": spoken}
        assert used == [("detect", V.WHISPER_FAST), ("write", writer, spoken, True)]


def test_silence_is_nothing_said():
    pytest.importorskip("av")
    v = V.Voice()
    v._model = lambda name: pytest.fail("loaded a model for silence")  # too short to transcribe
    assert v._hear(_wav(0.2)) == {"text": "", "lang": None}


# ---- endpoints ----
@pytest.fixture
def client(monkeypatch):
    class Fake:
        def available(self):
            return {"hear": True, "speak": {"en": True, "fa": False}, "whisper": {"en": "small", "fa": "small"}, "voices": {}}

        async def hear(self, data):
            return {"text": f"heard {len(data)} bytes", "lang": "en"}

        async def speak(self, text, lang=None):
            return b"RIFF" + lang.encode() + text.encode()

    monkeypatch.setattr(server, "voice", Fake())
    c = TestClient(server.app)  # no lifespan: Claude isn't started
    token = server.auth.redeem(server.auth.new_code(), "test phone")
    c.headers["Authorization"] = f"Bearer {token}"
    return c


def test_endpoints_need_a_paired_device(client):
    bare = TestClient(server.app)
    assert bare.get("/api/voice").status_code == 401
    assert bare.post("/api/hear", content=b"x").status_code == 401
    assert bare.post("/api/speak", json={"text": "hi"}).status_code == 401


def test_hear(client):
    r = client.post("/api/hear", content=b"abc", headers={"Content-Type": "audio/ogg"})
    assert r.status_code == 200 and r.json() == {"text": "heard 3 bytes", "lang": "en"}
    assert client.post("/api/hear", content=b"").status_code == 413
    assert client.post("/api/hear", content=b"x" * (V.MAX_AUDIO + 1)).status_code == 413


def test_speak_picks_the_voice_by_script(client):
    r = client.post("/api/speak", json={"text": "Good evening"})
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav" and r.content == b"RIFFenGood evening"
    # no Persian voice installed in this fake: say so instead of reading Persian with the English voice
    assert client.post("/api/speak", json={"text": "عصر بخیر"}).status_code == 503
    assert client.post("/api/speak", json={"text": "  "}).status_code == 400
    assert client.post("/api/speak", json={"text": "hi", "lang": "xx"}).content == b"RIFFenhi"
