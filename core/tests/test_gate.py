import json

from alfredo.gate import STALE_AFTER, vpn_state


def write(tmp_path, **s):
    p = tmp_path / "vpn.json"
    p.write_text(json.dumps(s))
    return p


def test_off_when_not_configured(monkeypatch):
    monkeypatch.delenv("ALFREDO_VPN_STATUS", raising=False)
    assert vpn_state() == {"required": False, "ok": True, "host": "", "why": ""}


def test_up_and_fresh_is_ok(tmp_path):
    p = write(tmp_path, up=True, host="live.example", checked=1000)
    assert vpn_state(p, now=1005)["ok"]


def test_down_is_closed(tmp_path):
    p = write(tmp_path, up=False, host="live.example", checked=1000)
    st = vpn_state(p, now=1001)
    assert not st["ok"] and "live.example" in st["why"]


def test_stale_is_closed(tmp_path):
    p = write(tmp_path, up=True, host="live.example", checked=1000)
    assert not vpn_state(p, now=1000 + STALE_AFTER + 1)["ok"]


def test_missing_or_garbage_is_closed(tmp_path):
    assert not vpn_state(tmp_path / "nope.json", now=0)["ok"]
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    assert not vpn_state(bad, now=0)["ok"]
    assert not vpn_state(write(tmp_path, up="yes", checked=0), now=0)["ok"]
    assert not vpn_state(write(tmp_path, up=True), now=0)["ok"]


def test_env_configures_it(tmp_path, monkeypatch):
    p = write(tmp_path, up=False, host="h", checked=0)
    monkeypatch.setenv("ALFREDO_VPN_STATUS", str(p))
    assert vpn_state()["required"] and not vpn_state()["ok"]
