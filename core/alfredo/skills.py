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
            f"{rows}\nThe person can add their own skills as Markdown files in {_folder(home)}.\n")


def get(home: Path, name: str) -> str:
    skills = everything(home)
    key = re.sub(r"[^\w-]+", "-", (name or "").strip().lower()).strip("-")
    if key not in skills:
        raise KeyError(f"No skill \"{name}\". There are: {', '.join(skills)}")
    return skills[key][1]
