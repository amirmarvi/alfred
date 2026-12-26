"""The computer's half of the relay: requests from the hub run inside this Alfred's own app."""
import asyncio
import base64
import json

from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import StreamingResponse

from alfredo.relay import CHUNK, RELAY_HOST, Relay

app = FastAPI()


@app.post("/api/echo")
async def echo(request: Request):
    return {"body": (await request.body()).decode(), "client": request.client.host,
            "auth": request.headers.get("authorization"), "via": request.headers.get("x-alfred-relay")}


@app.get("/big")
async def big():
    async def gen():
        yield b"a" * (CHUNK + 10)
        yield b"end"
    return StreamingResponse(gen(), media_type="text/plain")


@app.get("/boom")
async def boom():
    raise RuntimeError("oops")


@app.websocket("/ws")
async def ws(sock: WebSocket):
    await sock.accept()
    if sock.query_params.get("token") != "good":
        await sock.close(code=4401)
        return
    await sock.send_text("hello")
    msg = await sock.receive_text()
    await sock.send_text("echo:" + msg)


class Wire:
    """Stands in for the hub: collects what the computer sends back."""
    def __init__(self):
        self.out = []

    async def send(self, raw):
        self.out.append(json.loads(raw))

    def of(self, i):
        return [m for m in self.out if m.get("id") == i]


def make(tmp_path):
    r = Relay(tmp_path, lambda: "ak_x", lambda: "https://hub.example", lambda: {"id": "pc", "name": "PC"})
    r.app, r._ws = app, Wire()
    return r


async def _settle(r):
    for _ in range(200):
        await asyncio.sleep(0.01)
        if not r._tasks:
            return


def test_a_request_runs_inside_the_app_marked_as_relayed(tmp_path):
    async def go():
        r = make(tmp_path)
        r._dispatch({"t": "req", "id": 1, "m": "POST", "p": "/api/echo", "q": "", "b": base64.b64encode(b"hi").decode(),
                     "h": [["authorization", "Bearer alf_dev"], ["x-alfred-relay", "forged"], ["content-type", "text/plain"]]})
        await _settle(r)
        frames = r._ws.of(1)
        assert frames[0]["t"] == "res" and frames[0]["s"] == 200
        body = json.loads(b"".join(base64.b64decode(f["d"]) for f in frames[1:]))
        assert body == {"body": "hi", "client": RELAY_HOST, "auth": "Bearer alf_dev", "via": "1"}
        assert frames[-1]["end"] is True
    asyncio.run(go())


def test_big_answers_stream_in_frames_and_errors_give_500(tmp_path):
    async def go():
        r = make(tmp_path)
        r._dispatch({"t": "req", "id": 2, "m": "GET", "p": "/big", "q": "", "b": "", "h": []})
        r._dispatch({"t": "req", "id": 3, "m": "GET", "p": "/boom", "q": "", "b": "", "h": []})
        await _settle(r)
        frames = r._ws.of(2)
        data = b"".join(base64.b64decode(f["d"]) for f in frames[1:])
        assert data == b"a" * (CHUNK + 10) + b"end" and len(frames) >= 4 and [f["end"] for f in frames[1:]].count(True) == 1
        boom = r._ws.of(3)
        assert boom[0]["s"] == 500 and boom[-1]["end"] is True
    asyncio.run(go())


def test_sockets_pass_messages_and_close_codes(tmp_path):
    async def go():
        r = make(tmp_path)
        r._dispatch({"t": "ws_open", "id": 4, "p": "/ws", "q": "token=good", "h": []})
        await asyncio.sleep(0.05)
        r._dispatch({"t": "ws", "id": 4, "x": "ping"})
        r._dispatch({"t": "ws_open", "id": 5, "p": "/ws", "q": "token=bad", "h": []})
        await _settle(r)
        assert [(f["t"], f.get("x")) for f in r._ws.of(4)][:3] == [("ws_ok", None), ("ws", "hello"), ("ws", "echo:ping")]
        assert r._ws.of(4)[-1]["t"] == "ws_close"
        assert [(f["t"], f.get("code")) for f in r._ws.of(5)] == [("ws_ok", None), ("ws_close", 4401)]
    asyncio.run(go())


def test_on_off_is_remembered_and_needs_a_key(tmp_path):
    r = Relay(tmp_path, lambda: "", lambda: "https://hub.example", lambda: {"id": "pc", "name": "PC"})
    assert r.info()["enabled"] is False and r.info()["has_key"] is False
    r.set_enabled(True)
    assert json.loads((tmp_path / "relay.json").read_text())["enabled"] is True
    assert (tmp_path / "relay.json").stat().st_mode & 0o777 == 0o600
    again = Relay(tmp_path, lambda: "ak_x", lambda: "https://hub.example", lambda: {"id": "pc", "name": "PC"})
    assert again.info()["enabled"] is True and again.online_url() == ""   # not connected yet: no address to hand out
