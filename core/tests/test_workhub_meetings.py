"""Tests for WorkHub (GitHub/GitLab PR & CI + IMAP Email Drafts) and Meeting Co-Pilot."""
from __future__ import annotations

import asyncio
import email.message
import json
import stat
from pathlib import Path

import pytest
from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny

from alfredo.atlas import Atlas
from alfredo.board import Board
from alfredo.brain import GIT_TRIAGE, MAIL_INBOX, MEETING_COPILOT, Butler
from alfredo.coach import Coach
from alfredo.meetings import Meetings
from alfredo.radar import Radar
from alfredo.recall import Recall
from alfredo.records import Records
from alfredo.reminders import Reminders
from alfredo.workhub import WorkHub, WorkHubError


class _FakeIMAP:
    def __init__(self):
        self.appended = []

    def select(self, folder, readonly=True):
        return "OK", [b"2"]

    def uid(self, cmd, *args):
        if cmd == "search":
            return "OK", [b"101" if args[-1] == "UNSEEN" else b"101 102"]
        if cmd == "fetch":
            uid = args[0]
            msg = email.message.EmailMessage()
            if uid == "101":
                msg["From"] = "Sara <sara@company.com>"
                msg["Subject"] = "Urgent: Q1 release review"
                msg["Message-ID"] = "<m101@company.com>"
                msg.set_content("Hi Amir, can you review the release plan today?")
            else:
                msg["From"] = "Digest <newsletter@news.org>"
                msg["Subject"] = "Weekly digest"
                msg["List-Unsubscribe"] = "<mailto:unsub@news.org>"
                msg.set_content("Top links this week.")
            return "OK", [(b"101 (RFC822)", msg.as_bytes())]
        return "NO", []

    def append(self, folder, flags, dt, raw):
        self.appended.append((folder, flags, raw))
        return "OK", [b"APPENDED"]

    def logout(self):
        return "BYE", []


class _FakeVoice:
    async def hear(self, data: bytes) -> dict:
        return {"text": "We decided to launch v2 on Friday. Amir will finalize the Mac installer and Sara will update the docs. Also idea: auto-generate changelogs.", "lang": "en"}


def test_workhub_github_gitlab_and_imap_drafts(tmp_path, monkeypatch):
    events = []

    async def cast(ev):
        events.append(ev)

    wh = WorkHub(tmp_path, cast)

    # GitHub triage + token secrecy
    wh.configure_git({"enabled": True, "provider": "github", "token": "ghp_super_secret", "repos": ["acme/alfred"]})
    assert stat.S_IMODE(wh.file.stat().st_mode) == 0o600
    pub = wh.public_config()
    assert pub["git"]["has_token"] is True and "ghp_super_secret" not in json.dumps(pub)

    def fake_gh(url, headers, timeout=12.0):
        if url.endswith("/user"):
            return {"login": "amir"}
        if "review-requested" in url:
            return {"items": [{"number": 42, "title": "Add macOS hands", "repository_url": "https://api.github.com/repos/acme/alfred", "user": {"login": "sara"}, "html_url": "https://github.com/acme/alfred/pull/42"}]}
        if "author" in url:
            return {"items": [{"number": 43, "title": "Spatial Canvas", "repository_url": "https://api.github.com/repos/acme/alfred", "user": {"login": "amir"}, "html_url": "https://github.com/acme/alfred/pull/43"}]}
        if "actions/runs" in url:
            return {"workflow_runs": [{"id": 9001, "name": "CI Tests", "head_branch": "master", "html_url": "https://github.com/acme/alfred/actions/runs/9001"}]}
        return {}

    monkeypatch.setattr("alfredo.workhub._http_json", fake_gh)
    g = asyncio.run(wh.refresh_git(force=True))
    assert len(g["review_prs"]) == 1 and len(g["my_prs"]) == 1 and len(g["failing_ci"]) == 1
    assert "1 PR waiting on your review" in wh.brief() and "1 failing CI" in wh.brief()

    # GitLab triage
    wh.configure_git({"provider": "gitlab", "url": "https://gitlab.example.com/api/v4", "repos": ["team/core"]})

    def fake_gl(url, headers, timeout=12.0):
        if url.endswith("/user"):
            return {"username": "amir"}
        if "reviewer_username" in url:
            return [{"iid": 7, "title": "Fix helm chart", "references": {"full": "team/core!7"}, "author": {"username": "ali"}, "web_url": "https://gitlab.example.com/team/core/-/merge_requests/7"}]
        if "created_by_me" in url:
            return []
        if "/pipelines" in url:
            return [{"id": 55, "ref": "main", "web_url": "https://gitlab.example.com/team/core/-/pipelines/55"}]
        return []

    monkeypatch.setattr("alfredo.workhub._http_json", fake_gl)
    gl = asyncio.run(wh.refresh_git(force=True))
    assert gl["review_prs"][0]["id"] == "team/core!7" and gl["failing_ci"][0]["id"] == "55"

    # IMAP mail triage & Drafts-only saving
    fake_box = _FakeIMAP()
    wh.configure_mail({"enabled": True, "preset": "gmail", "username": "amir@gmail.com", "password": "app-password-secret"})
    assert wh.public_config()["mail"]["has_password"] is True and "app-password-secret" not in json.dumps(wh.public_config())
    monkeypatch.setattr(wh, "_imap_connect", lambda: fake_box)

    m = asyncio.run(wh.refresh_mail(force=True))
    assert m["unread"] == 1 and len(m["messages"]) == 2
    by_uid = {x["uid"]: x for x in m["messages"]}
    assert by_uid["101"]["needs_reply"] is True and by_uid["102"]["bulk"] is True
    assert "Mail: 1 unread (1 direct)." in wh.brief()

    draft_res = asyncio.run(wh.save_draft("sara@company.com", "Re: Q1 release review", "Looks great, reviewing now.", "<m101@company.com>"))
    assert draft_res["ok"] is True and len(fake_box.appended) == 1
    assert r"\Draft" in fake_box.appended[0][1] and b"In-Reply-To: <m101@company.com>" in fake_box.appended[0][2]


def test_meeting_copilot_transcribe_extract_promote_and_recall(tmp_path):
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()

    async def cast(_ev):
        pass

    async def focus(m, r, c):
        return {}

    async def alert(lvl, msg, kind="watch"):
        pass

    async def turn(persona, prompt, folder, gate, label, limit=1200):
        assert gate("Bash", {"command": "rm -rf /"}) == "no"
        return json.dumps({
            "title": "V2 Release Sync",
            "attendees": ["Amir", "Sara"],
            "summary": "- Agreed to ship v2 on Friday.\n- Installer and docs are the last items.",
            "decisions": ["Launch v2 on Friday"],
            "actions": [
                {"text": "Finalize the Mac installer", "owner": "Amir", "due": "2027-01-02", "priority": "high"},
                {"text": "Update release docs", "owner": "Sara", "due": "", "priority": "medium"},
            ],
            "sparks": [{"title": "Auto-generate release changelogs", "why": "Saves manual release prep", "effort": "small"}],
        })

    records = Records(home)
    board = Board(home, cast, records.audit)
    atlas = Atlas(home, work, "Amir", cast, records.audit, turn, board)
    coach = Coach(home, board, atlas, focus, alert, cast)
    radar = Radar(home, "Amir", atlas, board, coach, cast, records.audit, turn)
    reminders = Reminders(home, lambda *a: asyncio.sleep(0), lambda: asyncio.sleep(0))
    wh = WorkHub(home, cast, records.audit)
    wh.git_cache = {"at": 100.0, "review_prs": [{"id": "acme/alfred#42", "repo": "acme/alfred", "title": "Mac hands PR", "author": "sara", "url": "https://github.com/acme/alfred/pull/42", "provider": "github"}], "my_prs": [], "failing_ci": []}
    wh.mail_cache = {"at": 100.0, "unread": 1, "messages": [{"uid": "101", "from": "sara@company.com", "subject": "Q1 release review", "snippet": "Check budget", "body": "Check budget spreadsheet", "at": 100.0, "unread": True}]}

    recall = Recall(home, "Amir", cast, records.audit, atlas=atlas, board=board, coach=coach, radar=radar, records=records, workhub=wh)
    meetings = Meetings(home, "Amir", cast, records.audit, voice=_FakeVoice(), turn=turn, board=board, coach=coach, reminders=reminders, radar=radar, recall=recall)
    recall.meetings = meetings

    async def go():
        m = await meetings.create_from_audio(b"fake-m4a-bytes", title="Sync", analyze=True)
        await meetings.jobs[m["id"]]["task"]
        done_m = meetings.public_item(meetings.one(m["id"]), full=True)
        assert done_m["title"] == "V2 Release Sync" and len(done_m["decisions"]) == 1 and len(done_m["actions"]) == 2

        # Promote actions to Board task, Today, and Reminder
        a0, a1 = done_m["actions"][0]["id"], done_m["actions"][1]["id"]
        await meetings.promote_action(m["id"], a0, "task")
        assert any("Finalize the Mac installer" in c["title"] for c in board.cards())
        await meetings.promote_action(m["id"], a1, "today")
        assert any("Update release docs" in i["title"] for i in coach.view()["day"]["items"])
        await meetings.promote_action(m["id"], a0, "reminder", when="2027-01-02 10:00")
        assert any("Finalize the Mac installer" in r["text"] for r in reminders.listing())

        # Save meeting spark to Radar
        await meetings.save_spark(m["id"], done_m["sparks"][0]["id"])
        assert any("changelogs" in s["title"] for s in radar.d["sparks"])

        # All 3 channels are indexed and searchable in Unified Local Recall!
        recall.sync(force=True)
        assert any(h["kind"] == "meeting" for h in recall.search("Finalize the Mac installer"))
        assert any(h["kind"] == "git" for h in recall.search("Mac hands PR"))
        assert any(h["kind"] == "mail" for h in recall.search("budget spreadsheet"))

    asyncio.run(go())


def test_workhub_and_meeting_tools_and_security_gates(tmp_path):
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    records = Records(home)
    wh = WorkHub(home, lambda _: asyncio.sleep(0), records.audit)
    wh.d["git"]["enabled"] = True
    wh.git_cache = {"at": 1e12, "review_prs": [{"id": "r#1", "title": "Fix auth", "author": "bob", "url": "https://github.com/a/b/pull/1"}], "my_prs": [], "failing_ci": []}
    meetings = Meetings(home, "Amir", lambda _: asyncio.sleep(0), records.audit)

    b = Butler(home, work, "amir", lambda _: asyncio.sleep(0), records)
    b.workhub, b.meetings = wh, meetings
    tools = {t.name: t for t in b.tool_list}

    async def go():
        # Unattended rules can read, never draft emails or modify meetings
        b.rule = {"name": "Morning"}
        assert isinstance(await b._can_use_tool(GIT_TRIAGE, {}, None), PermissionResultAllow)
        assert isinstance(await b._can_use_tool(MAIL_INBOX, {"do": "list"}, None), PermissionResultAllow)
        assert isinstance(await b._can_use_tool(MAIL_INBOX, {"do": "draft"}, None), PermissionResultDeny)
        assert isinstance(await b._can_use_tool(MEETING_COPILOT, {"do": "save_notes"}, None), PermissionResultDeny)
        b.rule = None

        # Reading git_triage flags heard_others = True
        assert b.heard_others is False
        out = await tools["git_triage"].handler({})
        assert "Fix auth" in out["content"][0]["text"] and b.heard_others is True

    asyncio.run(go())
