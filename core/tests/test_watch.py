import asyncio

import alfredo.watch as w


def test_off_skips_kubectl_and_raises_nothing(monkeypatch, tmp_path):
    monkeypatch.setattr(w, "WATCH_CLUSTER", "off")
    called = []

    async def boom():
        called.append(1)
        return {"cluster:unreachable": "I can't reach the Kubernetes cluster."}, {}

    monkeypatch.setattr(w, "cluster_issues", boom)
    monkeypatch.setattr(w, "disk_issues", lambda: {})
    alerts = []

    async def alert(level, text, kind):
        alerts.append(text)

    dog = w.Watchdog(tmp_path, alert)
    asyncio.run(dog.check())
    asyncio.run(dog.check())
    assert not called and not alerts and dog.health == "ok" and dog.summary == {"enabled": False}


def test_auto_without_kubectl_is_off(monkeypatch):
    monkeypatch.setattr(w, "WATCH_CLUSTER", "auto")
    monkeypatch.setattr(w.shutil, "which", lambda _: None)
    assert asyncio.run(w.cluster_enabled()) is False


# ---- the desktop's motion deck (machine.py) ----
import json as _json

from alfredo import machine as m


def test_read_cluster_boils_kubectl_down_to_the_deck(monkeypatch):
    nodes = {"items": [
        {"metadata": {"name": "masters-01", "labels": {"node-role.kubernetes.io/control-plane": ""}},
         "status": {"conditions": [{"type": "Ready", "status": "True"}], "nodeInfo": {"kubeletVersion": "v1.33.3"}}},
        {"metadata": {"name": "workers-01", "labels": {}}, "status": {"conditions": [{"type": "Ready", "status": "False"}]}}]}
    pods = {"items": [
        {"metadata": {"namespace": "kube-system", "name": "a"}, "status": {"phase": "Running", "containerStatuses": [{"restartCount": 3}]}},
        {"metadata": {"namespace": "kube-system", "name": "b"}, "status": {"phase": "Running"}},
        {"metadata": {"namespace": "app", "name": "c"}, "status": {"phase": "Pending"}}]}
    deps = {"items": [{"spec": {"replicas": 2}, "status": {"availableReplicas": 2}}, {"spec": {"replicas": 1}, "status": {}}]}
    answers = {"current-context": "prod", "top": "masters-01 285m 3% 6716Mi 42%\n", "nodes": _json.dumps(nodes),
               "pods": _json.dumps(pods), "deployments": _json.dumps(deps)}

    async def fake_run(*args, timeout=25):
        key = next((k for k in answers if k in args), None)
        return (0, answers[key]) if key else (1, "")

    monkeypatch.setattr(m, "_run", fake_run)
    c = asyncio.run(m.read_cluster())
    assert c["context"] == "prod" and c["reachable"]
    n0 = c["nodes"][0]
    assert (n0["name"], n0["ready"], n0["roles"], n0["cpu"], n0["mem"], n0["version"], n0["pods"]) == ("masters-01", True, ["control-plane"], 3, 42, "v1.33.3", 0)
    assert c["nodes"][1]["ready"] is False and c["nodes"][1]["cpu"] is None
    assert c["pods"] == 3 and c["phases"] == {"Running": 2, "Pending": 1}
    assert c["namespaces"][0] == {"name": "kube-system", "pods": 2}
    assert c["restarts"] == [{"name": "kube-system/a", "restarts": 3}]
    assert c["deployments"] == {"total": 2, "ready": 1}


def test_unreachable_cluster_says_so(monkeypatch):
    async def fake_run(*args, timeout=25):
        return 1, ""
    monkeypatch.setattr(m, "_run", fake_run)
    c = asyncio.run(m.read_cluster())
    assert c["reachable"] is False and c["nodes"] == []


def test_this_computer_reads_without_extra_modules():
    mc = m.Machine()
    first = mc.computer(["http://10.0.0.2:47900"])
    second = mc.computer([])
    assert first["cores"] >= 1 and first["host"] and first["os"]
    assert first["disks"] and first["disks"][0]["total"] > 0
    if first["cpu"] is not None:  # two screens asking within a second get the same measurement
        assert 0 <= first["cpu"] <= 100 and second["cpu"] == first["cpu"] and len(second["cpu_history"]) == 1
