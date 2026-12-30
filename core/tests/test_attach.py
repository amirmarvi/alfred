"""Images and files attached to a prompt: only uploads are accepted, the screens see them in the message,
and each brain gets the images as images (with the paths named in the prompt as a fallback)."""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from alfredo import attach  # noqa: E402
from test_api_engine import butler, model, one_turn  # noqa: E402,F401  (fixtures)

PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")


def _uploads(tmp_path):
    up = tmp_path / "uploads"
    up.mkdir()
    (up / "20261230-101500-shot.png").write_bytes(PNG)
    (up / "20261230-101501-notes.txt").write_text("hello")
    return up


def test_only_files_in_the_uploads_folder_are_attached(tmp_path):
    up = _uploads(tmp_path)
    (tmp_path / "secret.png").write_bytes(PNG)
    (up / "link.png").symlink_to(tmp_path / "secret.png")
    got = attach.resolve([str(up / "20261230-101500-shot.png"), "20261230-101501-notes.txt",  # full path or bare name
                          str(tmp_path / "secret.png"), "../secret.png", "link.png", "missing.png", 7, "",
                          str(up / "20261230-101500-shot.png")], up)  # a repeat counts once
    assert [a.path.name for a in got] == ["20261230-101500-shot.png", "20261230-101501-notes.txt"]
    shot, notes = got
    assert shot.image and shot.name == "shot.png" and shot.mime == "image/png"
    assert not notes.image and notes.public() == {"file": "20261230-101501-notes.txt", "name": "notes.txt",
                                                    "mime": "text/plain", "size": 5}
    many = [f"{i}.png" for i in range(10)]
    for n in many:
        (up / n).write_bytes(PNG)
    assert len(attach.resolve(many, up)) == attach.MAX_FILES
    text = attach.note(got)
    assert str(shot.path) in text and str(notes.path) in text and "shown with this message" in text


def test_claude_gets_image_blocks(butler):
    up = butler.uploads
    (up / "20261230-101500-shot.png").write_bytes(PNG)
    files = attach.resolve(["20261230-101500-shot.png"], up)
    assert butler._claude_prompt("plain", []) == "plain"

    async def first():
        return [m async for m in butler._claude_prompt("what is this?", files)]
    msg, = asyncio.run(first())
    content = msg["message"]["content"]
    assert content[0]["type"] == "image" and content[0]["source"]["media_type"] == "image/png"
    assert content[-1] == {"type": "text", "text": "what is this?"}
    assert butler.media_bytes > 0


def _turn(b, text, files):
    async def go():
        await b.start()
        n = len([e for e in b.sent if e["type"] == "turn_end"])
        await b.say(text, "c1", files)
        for _ in range(500):
            if len([e for e in b.sent if e["type"] == "turn_end"]) > n:
                break
            await asyncio.sleep(0.02)
        await b.stop()
    asyncio.run(go())


def test_the_api_brain_sees_the_image_and_the_screens_show_it(butler, model, tmp_path):
    butler.records.set_access("full")
    (butler.uploads / "20261230-101500-shot.png").write_bytes(PNG)
    _turn(butler, "what's on my screen?", ["20261230-101500-shot.png", "/etc/passwd"])
    user = next(e for e in butler.sent if e["type"] == "user")
    assert user["text"] == "what's on my screen?"
    assert user["files"] == [{"file": "20261230-101500-shot.png", "name": "shot.png", "mime": "image/png", "size": len(PNG)}]
    last = model.seen[0]["body"]["messages"][-1]
    assert last["role"] == "user" and isinstance(last["content"], list)
    assert last["content"][0]["type"] == "text" and "20261230-101500-shot.png" in last["content"][0]["text"]
    assert last["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")
    assert all("images" not in m for m in model.seen[0]["body"]["messages"])  # Alfred's own key never goes out
    kept = (tmp_path / "home" / "api-threads" / "free.json").read_text()
    assert "base64" not in kept and json.loads(kept)[0]["images"]  # the thread keeps the path, not the picture


def test_a_model_that_cannot_see_gets_the_paths(butler, model):
    butler.records.set_access("full")
    model.no_vision = True
    (butler.uploads / "20261230-101500-shot.png").write_bytes(PNG)
    _turn(butler, "look", ["20261230-101500-shot.png"])
    assert isinstance(model.seen[0]["body"]["messages"][-1]["content"], list)
    retry = model.seen[1]["body"]["messages"][-1]
    assert isinstance(retry["content"], str) and "20261230-101500-shot.png" in retry["content"]
    assert any(e["type"] == "alert" and "images" in e["text"] for e in butler.sent)
    assert not any(e["type"] == "error" for e in butler.sent)
