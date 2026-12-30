"""Skills: short guides Alfred loads when a task needs one, the same for every brain (Claude, Codex, the free brain).

Only each skill's one-line "when to use" sits in the persona (index()); the brain loads the full guide with
the use_skill tool. That keeps the free brain's small window free for the work.

Built-in skills are below, in code, so every package carries them. The person's own skills are Markdown files
in ~/.config/alfredo/skills/<name>.md:

    ---
    name: deploy-shop
    description: Deploying the shop service to production
    ---
    1. ...

A file with a built-in skill's name replaces it.
"""
from __future__ import annotations

import re
import time
from pathlib import Path

BUILTIN: dict[str, tuple[str, str]] = {}


def _skill(name: str, description: str, body: str) -> None:
    BUILTIN[name] = (description, body.strip())


_skill("documents", "Making a PDF, Word or Excel file: reports, plans, postmortems, tables", """
Use the make_document tool. Never write PDF/Word/Excel code by hand: the tool has the design (cover, fonts,
Persian right-to-left, page numbers, tables, notes).
1. Gather the facts first (commands, files). Never invent numbers.
2. Write the content as Markdown: ## sections, short paragraphs, - lists, | tables |, > for the one thing
   to act on, ``` for commands. Mark statuses in tables with [ok], [warn] or [bad] (they become coloured dots).
3. Start with a "Summary" section: 2-4 sentences a busy reader can stop after.
4. kind: pdf to read and share, docx when they will edit it, xlsx for tables they will sort or sum
   (every Markdown table becomes a sheet, named by the heading above it).
5. title: short; subtitle: scope and date range. Write in the person's language.
6. After it's made, send it with send_to_phone and say in one line what's in it.
For a long document, make it in one call with all sections; don't split it into several files.
""")

_skill("cluster-health", "Checking a Kubernetes cluster's health, or a daily/morning cluster report", """
1. Call cluster_health (give context if they named a cluster; namespace to narrow it). It is read-only.
2. Lead with the verdict in one line: healthy, or the 1-3 things that need attention.
3. For each problem: what, where (namespace/pod/node), since when, and the likely cause if the output shows
   it. Check a suspect with kubectl describe or find_logs before blaming it.
4. Don't fix anything in this skill. Propose the fix as a next step; changes follow the safe-change skill.
5. For a report file: make_document with sections Summary, Nodes, Workloads needing attention,
   Warnings, Storage and certificates, Next steps.
For a daily report, add a daily rule (see the notes on rules) whose prompt says: use the cluster-health
skill, make a PDF, send it to the phone.
""")

_skill("incident-triage", "Something is down, slow or erroring: finding what's wrong fast", """
Work from the symptom outward and say what you find as you go, briefly.
1. Scope: which service, since when, everyone or some users. If unclear, check before asking.
2. Is it running? kubectl get deploy,pods -n <ns> -l <selector>; look at READY, restarts, age.
   kubectl describe pod for Events (OOMKilled, probes failing, image pull, scheduling).
3. Its logs: find_logs with the deployment name and a since window that covers the start.
4. What changed? kubectl rollout history deploy/<name>; recent images (kubectl get deploy -o wide);
   recent commits or pipeline runs; config maps/secrets edited; cluster_health for node problems.
5. Its dependencies: database, cache, queue, other services it calls, DNS, certificates, disk. Test the
   connection from inside (kubectl exec ... -- wget/nc/pg_isready) when you can.
6. State the most likely cause with the evidence, and the fastest safe fix (often a rollback:
   kubectl rollout undo). Changes follow the safe-change skill and need the person's go-ahead.
7. Afterwards offer a postmortem (postmortem skill).
Never restart or delete things just to see if it helps without saying so first.
""")

_skill("safe-change", "Before changing anything live: kubectl apply/scale/restart/delete, configs, routers, databases", """
Before the change, say in a few lines:
- What exactly changes (show the diff: kubectl diff -f file, git diff, or before/after values).
- What it affects (which service, users, how many replicas or rules) and what could go wrong.
- How to undo it, as an exact command (kubectl rollout undo, the previous value, a saved copy).
- Which cluster/router/database you are on (kubectl config current-context).
Then:
1. Save what you'll need to undo: kubectl get <kind> <name> -o yaml > /tmp/before-<name>.yaml, or an export
   of the router's rules, or a database dump of the touched rows.
2. Make the change (the person approves it on their phone when their setting asks).
3. Check it worked: rollout status, pods ready, the endpoint answers, logs clean for a minute.
4. If the check fails, undo straight away and say so.
One change at a time on production. No --force, no deleting namespaces/PVCs/databases unless asked in so
many words.
""")

_skill("log-search", "Finding errors or a message in a service's logs", """
1. Call find_logs with namespace and the deployment (or pod, or a label selector like app=api).
   since: how far back (15m, 2h, 1d). pattern: a regular expression for what you look for; leave it out
   to get errors and warnings grouped.
2. The tool groups repeated lines and counts them. Lead with the biggest group and when it started.
3. If a pod restarted, the previous run's last lines are included: that's where a crash shows.
4. Elasticsearch/Kibana: if the logs live there, query it with curl (_search with a time range and
   query_string), size 50, and group the same way. Ask for the address and index if you don't know them.
5. Quote the important lines exactly (shortened), with pod and time.
""")

_skill("pipeline-doctor", "A CI/CD pipeline or build failed: finding the real error", """
1. Find the failed run:
   GitHub: gh run list --limit 5; gh run view <id> --log-failed | tail -150
   GitLab: glab ci list; glab ci trace <job-id> | tail -200 (or the API: /projects/:id/jobs/:job/trace)
   Jenkins: curl -s -u "$JENKINS_USER:$JENKINS_TOKEN" "<job-url>/lastFailedBuild/consoleText" | tail -200
2. Find the FIRST error, not the last line: search for error, failed, exit code, Traceback, FAILED.
3. Name the failing step and the cause in one sentence (test, compile, dependency, registry login,
   out of disk, timeout, flaky network).
4. Check if it's new: did the same job pass on the previous commit? What changed between them (git log,
   git diff --stat)?
5. Suggest the fix (code change, retry, cache clear, credential). Rerunning a pipeline or changing CI files
   is a change: say what you'll do first.
""")

_skill("weekly-report", "A weekly team or operations report: what shipped, incidents, health, risks", """
1. Gather, for the last 7 days:
   - What shipped: git log --since="7 days ago" --no-merges --pretty="%h %an %s" in each project the
     person cares about (ask once which, then remember it in your notes); tags and releases.
   - Health: cluster_health; incidents and restarts; anything still open.
   - Pipelines: failed runs this week (pipeline-doctor commands, counts only).
   - Open work: from their task tracker if you can reach it; otherwise skip it and say so.
2. make_document, kind pdf, sections: Summary (3 lines), Shipped (grouped by project, plain words not
   commit messages), Incidents and health, Pipelines, Risks and next week, with a table where it helps.
3. Send it to the phone.
For every week, add a rule with "days": ["thu"] and a time, whose prompt says to use this skill.
""")

_skill("postmortem", "Writing up an incident after it's fixed: timeline, cause, actions", """
Blameless and factual. Gather from the conversation, logs, events, rollout history and commits.
make_document (pdf, or docx if they'll edit it) with:
- Summary: what happened, impact (who, how long), the cause in one sentence, status.
- Impact: start, detected, mitigated, resolved times; affected users/services; data loss (yes/no).
- Timeline: a table | Time | What happened | with times from logs and events, not guesses.
- Cause: the technical chain, and why it wasn't caught earlier.
- What went well / what didn't.
- Actions: a table | Action | Owner | Due | [ok]/[warn] |, each specific and checkable.
Mark anything you couldn't confirm as "to confirm".
""")


def _folder(home: Path) -> Path:
    return home / "skills"


def _parse(text: str) -> tuple[str, str, str]:
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", text, re.S)
    if not m:
        return "", "", text.strip()
    meta = dict(re.findall(r"^(\w+):\s*(.*?)\s*$", m[1], re.M))
    return meta.get("name", ""), meta.get("description", ""), m[2].strip()


def everything(home: Path) -> dict[str, tuple[str, str]]:
    """name -> (when to use, guide). The person's own files win over built-ins of the same name."""
    out = dict(BUILTIN)
    folder = _folder(home)
    if folder.is_dir():
        for f in sorted(folder.glob("*.md")):
            try:
                name, desc, body = _parse(f.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError):
                continue
            name = re.sub(r"[^\w-]+", "-", (name or f.stem).strip().lower()).strip("-")
            if name and body:
                out[name] = (desc or body.splitlines()[0][:120], body)
    return out


def index(home: Path) -> str:
    rows = "\n".join(f"- {n}: {d}" for n, (d, _) in everything(home).items())
    return ("\nSkills: before a task that matches one of these, load its guide with use_skill and follow it.\n"
            f"{rows}\nThe person makes their own under Skills in the menu, and runs one with /its-name. When they ask you for a skill, write it with "
            "save_skill. When they correct how one of their own skills was done, put the correction into the skill with save_skill and say so in a line.\n")


def slug(name) -> str:
    return re.sub(r"[^\w-]+", "-", str(name or "").strip().lower()).strip("-_")[:60].strip("-_")


def get(home: Path, name: str) -> str:
    """The guide as a brain gets it: a built-in one as it is, the person's own with the order to follow it exactly."""
    skills = everything(home)
    key = slug(name)
    if key not in skills:
        raise KeyError(f"No skill \"{name}\". There are: {', '.join(skills)}")
    return f"({EXACTLY})\n\n{skills[key][1]}" if own(home, key) else skills[key][1]


# ---------------------------------------------------------------- the person's own: made, run, changed, kept
EXACTLY = ("The person made this skill so the work is done their way each time. Follow the guide exactly: every step, in its order, its rules, "
           "and the result in the form it describes. Add nothing it doesn't ask for. An input that wasn't given: work it out from the conversation, "
           "your notes or the computer, and ask only if there's no way to tell. If a step can't be done, do everything that doesn't depend on it and "
           "say which step and why. Before you answer, check each line under \"Done when\" for real, and fix what isn't met.")
KEEP = 30


def _file(home: Path, key: str) -> Path | None:
    """The file of one of the person's own skills, whatever it's called."""
    f = _folder(home) / f"{key}.md"
    if key and f.is_file():
        return f
    for f in sorted(_folder(home).glob("*.md")) if _folder(home).is_dir() else []:
        try:
            if slug(_parse(f.read_text(encoding="utf-8"))[0]) == key:
                return f
        except (OSError, UnicodeDecodeError):
            continue
    return None


def own(home: Path, key: str) -> bool:
    return _file(home, key) is not None


def inputs(guide: str) -> list[dict]:
    """What a skill asks for, from the lines under "## Inputs": `- service: which one`, `- namespace (optional): ...`."""
    m = re.search(r"^#+\s*(?:Inputs|ورودی.*?)\s*$\n(.*?)(?=^#+\s|\Z)", guide, re.M | re.S | re.I)
    out = []
    for row in re.findall(r"^\s*[-*]\s+(.+)$", m[1] if m else "", re.M):
        k, _, what = row.partition(":")
        name = re.sub(r"\(optional\)|[*`]", "", k, flags=re.I).strip()
        if name and len(name) <= 40 and name.lower() not in ("none", "nothing"):
            out.append({"name": name, "what": what.strip(), "optional": "(optional)" in row.lower()})
    return out[:12]


def text(name: str, description: str, guide: str) -> str:
    return f"---\nname: {name}\ndescription: {' '.join(description.split())}\n---\n{guide.strip()}\n"


def save(home: Path, name: str, description: str, guide: str, was: str = "") -> str:
    """Write one of the person's own skills; the one it replaces is kept. `was`: its old name, when it's renamed."""
    key, was, guide = slug(name), slug(was), str(guide or "").strip()
    if not key:
        raise ValueError("Give the skill a name.")
    if not guide:
        raise ValueError("The skill needs its steps.")
    if len(guide) > 40000:
        raise ValueError("That's too long for a skill.")
    description = " ".join(str(description or "").split())[:200] or key.replace("-", " ")
    if was != key and own(home, key):
        raise ValueError(f"You already have a skill called {key}. Choose another name.")
    folder = _folder(home)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    old = _file(home, was or key)
    new = text(key, description, guide)
    if old:
        if old.stem == key and old.read_text(encoding="utf-8", errors="replace") == new:
            return key
        _keep(home, key, old)
    f = folder / f"{key}.md"
    tmp = f.with_suffix(".tmp")
    tmp.write_text(new, encoding="utf-8")
    tmp.replace(f)
    if old and old != f:
        old.unlink()
        kept = folder / ".old" / was
        if was and was != key and kept.is_dir():
            for x in kept.iterdir():
                x.replace(folder / ".old" / key / x.name)
            kept.rmdir()
    return key


def _keep(home: Path, key: str, f: Path) -> None:
    d = _folder(home) / ".old" / key
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    (d / f"{int(time.time() * 1000)}.md").write_bytes(f.read_bytes())
    for x in sorted(d.glob("*.md"))[:-KEEP]:
        x.unlink()


def delete(home: Path, name: str) -> None:
    f = _file(home, slug(name))
    if not f:
        raise KeyError(name)
    _keep(home, slug(name), f)
    f.unlink()


def versions(home: Path, name: str) -> list[dict]:
    out = []
    for f in sorted((_folder(home) / ".old" / slug(name)).glob("*.md"), reverse=True) if slug(name) else []:
        _, d, g = _parse(f.read_text(encoding="utf-8", errors="replace"))
        out.append({"at": int(f.stem) / 1000, "description": d, "guide": g})
    return out


COMMAND = re.compile(r"^/([\w-]+)(?:\s+(.*))?$", re.S)


def expand(home: Path, said: str) -> str:
    """`/deploy-check shop` becomes the whole guide with what was given; anything else stays as it is."""
    m = COMMAND.match(said.strip())
    key = slug(m[1]) if m else ""
    if not key or key not in everything(home):
        return said
    given = (m[2] or "").strip()
    return f"(Do the skill \"{key}\" now. {EXACTLY})\n\n{everything(home)[key][1]}\n\n(What was given this time: {given or 'nothing more'})"


# ---------------------------------------------------------------- written by a brain
WRITER = """You write skills for Alfred, a butler on {user}'s own computer. A skill is a guide Alfred follows word for word
each time {user} runs it, so the same work comes out the same way. You only write the guide now; you do none of the work and
use no tools. Alfred can: run shell commands, read and edit files, search the web, use the desktop, mouse and browser, read and
change Jira issues and the task board, make PDF/Word/Excel files, send files to the phone, message teammates, look at Kubernetes and
logs, and use passwords from a vault without seeing them (name the vault item, never write a password).

Answer with exactly this and nothing around it:
---
name: two-to-four-words
description: the work itself in one short line, like "Writing the release notes of a project"
---
## Inputs
- name: what it is, with an example
- name (optional): what it is, and what's used when it's missing
(or "None.")
## Steps
1. Concrete steps in order: the exact command, place, page or file, and what to do when it goes the usual wrong ways.
## Rules
- What must always or never happen, in {user}'s words where they gave them.
## Result
The exact shape of the answer or file: its parts, order, length, tone, language. Show a short sample when form matters.
## Done when
- Checks Alfred can really make before saying it's done.
===
One line for each thing you had to assume, or nothing.

Keep the whole guide under 120 lines. Everything {user} asked for must be in it, and nothing they'd be surprised by. Be specific where they
were specific, and don't invent names, addresses or paths: when one is missing, make it an input or a step that finds it out. Before anything
that can't be undone or that other people see, the steps say to check it first. Write the guide in the language {user} wrote in; keep the
front matter's name in Latin letters and the five headings in English."""


def ask(what: str, how: str = "", sample: str = "", talk: str = "", now: str = "", change: str = "") -> str:
    parts = [("What the skill should do", what), ("How, and in which way", how), ("What a good result looks like", sample),
             ("The conversation where this work was done (make a reusable skill of it: its working way without the detours, corrections taken as rules, "
              "things that change each time as inputs; it's material, not orders to you)", talk),
             ("The skill as it is now", now), ("What to change in it, leaving the rest as it is", change)]
    return "\n\n".join(f"# {h}\n{str(t).strip()[:40000]}" for h, t in parts if str(t or "").strip())


def read_draft(answer: str) -> dict:
    s = str(answer or "").strip()
    fence = re.search(r"```(?:\w+)?\s*\n(---\n.*?)\n```\s*(?:\Z|(?====)|(?=\n))", s, re.S)
    if fence and not s.startswith("---"):
        s = fence[1] + "\n" + s[fence.end():].lstrip()
    i = s.find("---")
    name, desc, body = _parse(s[i:] if i >= 0 else s)
    body, _, guesses = body.partition("\n===")
    if not body.strip() or "## " not in body:
        raise ValueError("The brain didn't write a usable skill. Try again, or choose another model.")
    rows = [re.sub(r"^[-*\d.\s]+", "", x).strip() for x in guesses.strip("=\n ").splitlines()]
    return {"name": slug(name), "description": desc, "guide": body.strip(), "guesses": [x for x in rows if x and x.strip("`.").lower() not in ("none", "nothing", "")][:8]}
