import json
import pytest

from alfredo import gate as gate_mod
from alfredo.brain import is_read_only_command
from alfredo.gate import Gate, GateError, STALE_AFTER, vpn_state


def write(tmp_path, **s):
    p = tmp_path / "vpn.json"
    p.write_text(json.dumps(s))
    return p


# ---- Legacy vpn_state compatibility ----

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


def test_explicit_disabled_in_vpn_json_is_open(tmp_path):
    p = write(tmp_path, enabled=False, up=False, host="live.example", checked=0)
    st = vpn_state(p, now=9999)
    assert not st["required"] and st["ok"]


# ---- Configurable cross-platform Gate ----

def test_gate_is_off_by_default_and_writes_open_status(tmp_path):
    from alfredo.records import Records
    status_file = tmp_path / "vpn.json"
    rec = Records(tmp_path)
    g = Gate(tmp_path, audit=rec.audit, is_readonly_cmd=is_read_only_command, status_path=status_file)
    st = g.state()
    assert not st["required"] and st["ok"]
    assert g.config()["enabled"] is False
    saved_status = json.loads(status_file.read_text())
    assert saved_status["enabled"] is False and saved_status["up"] is True
    # Saving with real Records.audit must succeed and record an audit entry
    res = g.configure({"enabled": False, "kind": "none"})
    assert res["status"]["ok"] is True
    assert rec.recent_audit(5)[0]["tool"] == "gate_settings"


def test_gate_any_vpn_check(tmp_path, monkeypatch):
    status_file = tmp_path / "vpn.json"
    g = Gate(tmp_path, is_readonly_cmd=is_read_only_command, status_path=status_file)

    monkeypatch.setattr(gate_mod, "_detect_active_vpns", lambda: [])
    res = g.configure({"enabled": True, "kind": "any_vpn"})
    assert res["status"]["required"] is True
    assert res["status"]["ok"] is False
    assert "VPN" in res["status"]["why"]

    monkeypatch.setattr(gate_mod, "_detect_active_vpns", lambda: ["utun4 (10.8.0.2)"])
    st = g.refresh_sync()
    assert st["ok"] is True
    assert "utun4" in st["detail"]
    assert json.loads(status_file.read_text())["up"] is True

    # Turning off keeps previous kind remembered, immediately unblocks
    res_off = g.configure({"enabled": False, "kind": "any_vpn"})
    assert res_off["status"]["required"] is False
    assert res_off["status"]["ok"] is True


def test_gate_app_check(tmp_path, monkeypatch):
    g = Gate(tmp_path, is_readonly_cmd=is_read_only_command)
    monkeypatch.setattr(gate_mod, "_list_running_processes", lambda: ["/Applications/WireGuard.app/Contents/MacOS/WireGuard"])
    res = g.configure({"enabled": True, "kind": "app", "app": "WireGuard"})
    assert res["status"]["ok"] is True

    monkeypatch.setattr(gate_mod, "_list_running_processes", lambda: ["/usr/sbin/sshd"])
    st = g.refresh_sync()
    assert st["ok"] is False and "WireGuard" in st["why"]


def test_gate_host_port_check(tmp_path, monkeypatch):
    g = Gate(tmp_path, is_readonly_cmd=is_read_only_command)
    monkeypatch.setattr(gate_mod, "_check_tcp", lambda h, p, timeout=2.5: (True, "") if (h, p) == ("127.0.0.1", 7890) else (False, f"Cannot reach {h}:{p}."))
    res = g.configure({"enabled": True, "kind": "host_port", "host": "127.0.0.1", "port": 7890})
    assert res["status"]["ok"] is True

    cand = g.test_candidate({"enabled": True, "kind": "host_port", "host": "10.0.0.9", "port": 1209})
    assert cand["ok"] is False and "10.0.0.9:1209" in cand["why"]
    # test_candidate must not mutate saved config
    assert g.config()["host"] == "127.0.0.1"


def test_gate_command_requires_readonly(tmp_path):
    g = Gate(tmp_path, is_readonly_cmd=is_read_only_command)
    with pytest.raises(GateError):
        g.configure({"enabled": True, "kind": "command", "command": "rm -rf /tmp/foo"})
    res = g.configure({"enabled": True, "kind": "command", "command": "uname -s"})
    assert res["status"]["ok"] is True


def test_gate_wifi_and_discover(tmp_path, monkeypatch):
    g = Gate(tmp_path, is_readonly_cmd=is_read_only_command)
    monkeypatch.setattr(gate_mod, "_current_wifi_ssid", lambda: "Office-5G")
    res = g.configure({"enabled": True, "kind": "wifi", "wifi": "office-5g"})
    assert res["status"]["ok"] is True

    monkeypatch.setattr(gate_mod, "_current_wifi_ssid", lambda: "Cafe-WiFi")
    assert g.refresh_sync()["ok"] is False

    disc = g.discover()
    assert disc["platform"] in ("macos", "linux", "windows")
    assert isinstance(disc["presets"], list) and len(disc["presets"]) >= 2
