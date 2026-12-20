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
