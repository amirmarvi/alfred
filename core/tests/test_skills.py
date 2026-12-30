"""Skills, documents and the read-only cluster tools."""
import asyncio
import json

import pytest

from alfredo import devops, documents, skills
from alfredo.brain import Butler
from alfredo.records import Records


# ---- skills ----
def test_index_lists_builtins_and_own(tmp_path):
    (tmp_path / "skills").mkdir()
    (tmp_path / "skills" / "deploy-shop.md").write_text(
        "---\nname: deploy-shop\ndescription: Deploying the shop\n---\n1. build\n2. ship\n")
    idx = skills.index(tmp_path)
    assert "- cluster-health:" in idx and "- deploy-shop: Deploying the shop" in idx
    assert skills.get(tmp_path, "Deploy Shop").endswith("1. build\n2. ship")


def test_own_skill_replaces_builtin(tmp_path):
    (tmp_path / "skills").mkdir()
    (tmp_path / "skills" / "postmortem.md").write_text("---\ndescription: Ours\n---\nOur template")
    got = skills.get(tmp_path, "postmortem")
    assert got.endswith("Our template") and "exactly" in got


def test_unknown_skill_names_the_others(tmp_path):
    with pytest.raises(KeyError) as e:
        skills.get(tmp_path, "nope")
    assert "incident-triage" in str(e.value)


GUIDE = """## Inputs
- service: which one, like shop
- **namespace** (optional): default is staging
## Steps
1. look
## Done when
- it answers"""


def test_make_change_rename_and_go_back(tmp_path):
    assert skills.save(tmp_path, "Deploy Check!", "After a\ndeploy", GUIDE) == "deploy-check"
    assert skills.everything(tmp_path)["deploy-check"] == ("After a deploy", GUIDE)
    assert skills.inputs(GUIDE) == [{"name": "service", "what": "which one, like shop", "optional": False}, {"name": "namespace", "what": "default is staging", "optional": True}]
    with pytest.raises(ValueError, match="already"):
        skills.save(tmp_path, "deploy-check", "x", "other")                    # a new one never lands on an old one
    skills.save(tmp_path, "deploy-check", "After a deploy", GUIDE + " fast", was="deploy-check")
    skills.save(tmp_path, "deploy-check", "After a deploy", GUIDE + " fast", was="deploy-check")   # the same again: no version
    assert [v["guide"] for v in skills.versions(tmp_path, "deploy-check")] == [GUIDE]
    skills.save(tmp_path, "ship-check", "After a deploy", GUIDE, was="deploy-check")
    assert not skills.own(tmp_path, "deploy-check") and len(skills.versions(tmp_path, "ship-check")) == 2
    skills.delete(tmp_path, "ship-check")
    assert not skills.own(tmp_path, "ship-check") and len(skills.versions(tmp_path, "ship-check")) == 3
    for bad in ("", "../..", "///"):
        with pytest.raises(ValueError):
            skills.save(tmp_path, bad, "x", "y")
    assert {p.name for p in tmp_path.iterdir()} == {"skills"}


def test_a_command_becomes_the_guide(tmp_path):
    skills.save(tmp_path, "deploy-check", "x", GUIDE)
    got = skills.expand(tmp_path, "/deploy-check service: shop\nnow")
    assert GUIDE in got and "service: shop\nnow" in got and "exactly" in got
    for same in ("/nope x", "deploy-check", "see /deploy-check", "/etc/hosts", "/"):
        assert skills.expand(tmp_path, same) == same


def test_reading_what_a_brain_wrote():
    good = "---\nname: Release Notes\ndescription: Notes for a release\n---\n## Inputs\nNone.\n## Steps\n1. go\n===\n- Git tags mark releases\nnone"
    for s in (good, "Here it is:\n```markdown\n" + good.replace("\n===", "\n```\n==="), "Sure.\n" + good):
        d = skills.read_draft(s)
        assert d["name"] == "release-notes" and d["guide"].endswith("1. go") and d["guesses"] == ["Git tags mark releases"], s
        assert skills.inputs(d["guide"]) == []
    for bad in ("", "I can't do that.", "---\nname: x\n---\n"):
        with pytest.raises(ValueError):
            skills.read_draft(bad)


def test_alfred_saves_a_skill_and_the_turn_gets_it(tmp_path):
    from claude_agent_sdk import PermissionResultAllow as Yes

    async def quiet(_):
        pass
    b = Butler(tmp_path, tmp_path, "sam", quiet, Records(tmp_path))
    t = {x.name: x.handler for x in b.tool_list}
    asked = []

    async def ask(name, *a):
        from claude_agent_sdk import PermissionResultDeny
        asked.append(name)
        return PermissionResultDeny(message="asked")
    b._ask_person = ask

    async def go():
        d = {"name": "Tidy up", "description": "x", "guide": GUIDE}
        assert "/tidy-up" in (await t["save_skill"](d))["content"][0]["text"]
        await t["save_skill"](d | {"guide": GUIDE + " really"})
        assert len(skills.versions(tmp_path, "tidy-up")) == 1
        assert isinstance(await b._can_use_tool("mcp__alfred__save_skill", d, None), Yes)
        b.heard_others = True
        await b._can_use_tool("mcp__alfred__save_skill", d, None)
        assert asked == ["mcp__alfred__save_skill"]
        b.heard_others, b.rule = False, {"name": "x"}
        assert not isinstance(await b._can_use_tool("mcp__alfred__save_skill", d, None), Yes)
    asyncio.run(go())


# ---- documents ----
MD = """## Summary
Healthy.
- one
- two

| Node | CPU | Status |
|---|---|---|
| a | 34% | [ok] Ready |
| b | 1,200 | [bad] Down |
"""


@pytest.mark.parametrize("kind", ["pdf", "docx", "xlsx"])
def test_documents_are_made_and_never_overwrite(tmp_path, kind):
    a = documents.make(kind, "Cluster report", MD, tmp_path)
    b = documents.make(kind, "Cluster report", MD, tmp_path)
    assert a.name == f"Cluster report.{kind}" and b.name == f"Cluster report (2).{kind}"
    assert a.stat().st_size > 1000


def test_excel_keeps_numbers(tmp_path):
    from openpyxl import load_workbook
    ws = load_workbook(documents.make("xlsx", "R", MD, tmp_path))["Summary"]
    assert ws["B2"].value == pytest.approx(0.34) and ws["B3"].value == 1200 and ws["A1"].value == "Node"


def test_tidy_separates_a_list_from_its_paragraph():
    assert documents.tidy("Text.\n- a\n- b\n| x |") == "Text.\n\n- a\n- b\n\n| x |"


def test_persian_pdf_is_right_to_left_with_the_apps_font(tmp_path):
    html = documents.md_html("سلام [ok]")
    assert 'class="ok"' in html and documents.persian("گزارش سلامت report")
    p = documents.make("pdf", "گزارش", "## خلاصه\nسالم است.", tmp_path)
    import re
    import zlib
    raw = p.read_bytes()
    text = raw + b"".join(zlib.decompressobj().decompress(m) for m in re.findall(rb"stream\r?\n(.*?)\r?\nendstream", raw, re.S)
                          if m[:1] == b"x")
    assert b"VazirArabic" in text


def test_bad_kind_and_empty_content(tmp_path):
    with pytest.raises(ValueError):
        documents.make("pptx", "x", "y", tmp_path)
    with pytest.raises(ValueError):
        documents.make("pdf", "x", "  ", tmp_path)


# ---- cluster tools (kubectl faked) ----
def fake_kubectl(monkeypatch, answers):
    def run(args, context="", timeout=40, check=True):
        key = " ".join(args)
        for k, v in answers.items():
            if key.startswith(k):
                return v if isinstance(v, str) else json.dumps(v)
        if check:
            raise devops.KubeError(f"not faked: {key}")
        return ""
    monkeypatch.setattr(devops, "kubectl", run)


def test_logs_are_grouped_by_shape(monkeypatch):
    lines = [f'2026-12-22T09:0{i}:00Z {{"level":"warning","name":"svc","message":"Failed to send: \'question {i}\' id {i}"}}'
             for i in range(5)] + ["2026-12-22T09:09:00Z INFO all good", "2026-12-22T09:10:00Z ERROR db timeout after 30s"]
    fake_kubectl(monkeypatch, {
        "get deployment api": {"spec": {"selector": {"matchLabels": {"app": "api"}}}},
        "get pods -n prod -l app=api": {"items": [{"metadata": {"name": "api-1"}, "status": {"containerStatuses": [{"restartCount": 0}]}}]},
        "logs api-1": "\n".join(lines),
    })
    monkeypatch.setattr(devops, "kjson", lambda args, context="", timeout=40: json.loads(devops.kubectl([*args, "-o", "json"], context)))
    out = devops.find_logs("prod", "api", "2h")
    assert "6 errors and warnings, in 2 kinds" in out
    assert "×5" in out and "WARNING [svc] Failed to send" in out and "×1" in out


def test_health_flags_only_what_matters_now(monkeypatch):
    import time
    now = time.time()
    iso = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))  # noqa: E731
    pod = lambda name, restarts, last, waiting=None: {  # noqa: E731
        "metadata": {"name": name, "namespace": "app"}, "spec": {"containers": [{}]},
        "status": {"phase": "Running", "containerStatuses": [{
            "ready": not waiting, "restartCount": restarts,
            "state": {"waiting": {"reason": waiting}} if waiting else {"running": {}},
            "lastState": {"terminated": {"finishedAt": iso(last), "reason": "Error"}}}]}}
    fake_kubectl(monkeypatch, {
        "get nodes": {"items": [{"metadata": {"name": "n1", "labels": {}}, "status": {"conditions": [{"type": "Ready", "status": "True"}]}, "spec": {}}]},
        "get pods": {"items": [pod("old", 30, now - 7 * 86400), pod("new", 8, now - 600), pod("crash", 3, now - 60, "CrashLoopBackOff")]},
        "top nodes": "n1 100m 5% 1Gi 40%",
        "get deploy": {"items": []}, "get events": {"items": []}, "get pvc": {"items": []},
        "get certificates": {"items": []},
    })
    monkeypatch.setattr(devops, "kjson", lambda args, context="", timeout=40: json.loads(devops.kubectl([*args, "-o", "json"], context)))
    out = devops.cluster_health("ctx")
    assert "2 thing(s) need attention" in out and "crash" in out and "| app | new |" in out
    assert "| app | old |" not in out and "1 other pods restarted" in out


# ---- the gate lets them through ----
def test_skill_tools_need_no_approval(tmp_path):
    home, work = tmp_path / "h", tmp_path / "w"
    home.mkdir(), work.mkdir()

    async def bc(ev):
        raise AssertionError(f"asked: {ev}")
    b = Butler(home, work, "amir", bc, Records(home))
    for name in ("use_skill", "cluster_health", "find_logs", "make_document"):
        r = asyncio.run(b._can_use_tool(f"mcp__alfred__{name}", {}, None))
        assert r.behavior == "allow"
    assert "Skills:" in b._persona() and "- weekly-report:" in b._persona()


def test_pairing_qr_is_an_svg_of_the_iphone_page():
    from alfredo import server
    svg = server._qr("http://192.168.1.5:47900/iphone.html")
    assert svg.startswith("<svg") and "</svg>" in svg
