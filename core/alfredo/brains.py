"""Which models and efforts each account's brain offers, for menu: Model and effort.

Every brain is asked itself, so no model name here goes stale:
  Claude       Claude Code's own list (the `models` of its server info), with each model's effort levels
  Codex        `model/list` of codex app-server, with each model's reasoning efforts
  GapCode      the same, without the GPT and Claude models its key keeps from Alfred (codex.gap_serves)
  Antigravity  `agy models` (antigravity.models), grouped into models with thinking levels
  API          the service's /models (accounts.check_key); effort is sent as reasoning_effort, and dropped
               again by api_engine if the service refuses it
  free brain   set by the hub: nothing to choose
Answers are kept for an hour per account (CACHE_S); "Refresh" asks again.

Shape: {"name", "engine", "can_choose", "why", "model", "effort",
        "models": [{"id", "label", "note", "efforts": [...], "default_effort"}]}
An id of "" is the brain's own default.
"""
from __future__ import annotations

import asyncio
import os
import time

CACHE_S = 3600
API_EFFORTS = ["low", "medium", "high"]
MISS_S = 120  # an account that didn't answer isn't asked again for this long (catalog)
_cache: dict[str, tuple[float, list[dict]]] = {}
_misses: dict[str, tuple[float, str]] = {}


async def _claude(butler, name: str) -> list[dict]:
    from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient
    info = None
    if butler.client and butler.accounts.active() == name:
        try:
            info = await asyncio.wait_for(butler.client.get_server_info(), 30)
        except Exception:
            info = None
    if not info:
        env = {"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1", **butler.accounts.env(name)}
        client = ClaudeSDKClient(options=ClaudeAgentOptions(cwd=str(butler.workdir), setting_sources=[], env=env))
        try:
            await asyncio.wait_for(client.connect(), 60)
            info = await asyncio.wait_for(client.get_server_info(), 30)
        finally:
            try:
                await client.disconnect()
            except Exception:
                pass
    out = []
    for m in (info or {}).get("models") or []:
        mid = str(m.get("value") or "")
        if not mid:
            continue
        efforts = [str(e) for e in m.get("supportedEffortLevels") or []] if m.get("supportsEffort") else []
        out.append({"id": "" if mid == "default" else mid, "label": m.get("displayName") or mid,
                    "note": m.get("description") or "", "efforts": efforts,
                    "default_effort": "high" if "high" in efforts else "", "more": bool(m.get("overflow"))})
    return out


async def _codex(butler, name: str) -> list[dict]:
    from .codex import GapServer, gap_serves, server_of
    server = server_of(butler.accounts.get(name)["kind"])
    gap = server is GapServer
    srv = server(butler.accounts.env(name))
    try:
        await srv.start()
        res = await srv.request("model/list", {}, timeout=60) or {}
    finally:
        await srv.close()
    out = [{"id": "", "label": "Default", "note": server.MODEL or "Codex's own choice", "efforts": [], "default_effort": ""}]
    for m in res.get("data") or []:
        if m.get("hidden") or (gap and not gap_serves(str(m.get("model") or m.get("id")))):
            continue
        efforts = [str(e.get("reasoningEffort")) for e in m.get("supportedReasoningEfforts") or [] if e.get("reasoningEffort")]
        out.append({"id": m.get("model") or m.get("id"), "label": m.get("displayName") or m.get("id"),
                    "note": m.get("description") or "", "efforts": efforts,
                    "default_effort": m.get("defaultReasoningEffort") or ""})
    return out


async def _agy(_butler, _name: str) -> list[dict]:
    from .antigravity import LEVELS, models
    got = await models()
    eff = [lv for lv in LEVELS if any(lv in (m.get("efforts") or []) for m in got)] or ["low", "medium", "high"]
    return [{"id": "", "label": "Default", "note": "Antigravity's own choice", "efforts": eff, "default_effort": ""},
            *({**m, "note": ""} for m in got)]


async def _api(butler, name: str) -> list[dict]:
    from .accounts import check_key
    a = butler.accounts.get(name)
    got = await asyncio.to_thread(check_key, a.get("provider", "custom"), a.get("key", ""), a.get("url", ""))
    ids = list(got.get("models") or [])
    if a.get("model") and a["model"] not in ids:
        ids.insert(0, a["model"])
    return [{"id": m, "label": m, "note": "", "efforts": API_EFFORTS, "default_effort": ""} for m in ids]


async def choices(butler, name: str, force: bool = False) -> dict:
    acc = butler.accounts
    if name not in acc.names():
        raise KeyError(name)
    kind, engine = acc.get(name)["kind"], acc.engine(name)
    out = {"name": name, "engine": engine, "can_choose": True, "why": "", **acc.brain(name), "models": []}
    if kind == "hub":
        return {**out, "can_choose": False, "why": "The free brain's model is set by the hub."}
    hit = _cache.get(name)
    if hit and not force and time.time() - hit[0] < CACHE_S:
        return {**out, "models": hit[1]}
    ask = {"claude": _claude, "codex": _codex, "antigravity": _agy, "api": _api}[engine]
    try:
        models = await asyncio.wait_for(ask(butler, name), 120)
    except Exception as e:
        return {**out, "why": f"Couldn't get the list of models ({str(e)[:160] or 'no answer'}). You can still type a model name."}
    _cache[name] = (time.time(), models)
    return {**out, "models": models}


async def catalog(butler, usage: dict[str, dict], force: bool = False) -> list[dict]:
    """Every account with the models it offers, for giving a team task's steps to them (team.py):
    [{account, label, engine, models, why, usage}]. No models = it can't be used now, and `why` says so."""
    acc = butler.accounts
    accounts = {a["name"]: a for a in acc.public()["accounts"]}

    async def one(name: str, a: dict) -> dict:
        out = {"account": name, "label": a["label"], "engine": a["engine"], "models": [], "why": "", "usage": ""}
        if a["kind"] == "hub":
            if acc.update_key():
                out["models"] = [{"id": "", "label": "Alfred's free model", "note": "small, for easy steps", "efforts": [], "default_effort": ""}]
            else:
                out["why"] = "It needs your key first (Accounts and usage)."
        else:
            hit = _misses.get(name)
            if hit and not force and time.time() - hit[0] < MISS_S:
                out["why"] = hit[1]
            else:
                got = await choices(butler, name, force)
                out["models"], out["why"] = got["models"], got["why"]
                if got["models"]:
                    _misses.pop(name, None)
                else:
                    out["why"] = out["why"] or "It didn't list any models."
                    _misses[name] = (time.time(), out["why"])
        meters = [m for m in (usage.get(name) or {}).get("meters") or [] if m.get("pct") is not None]
        if meters:
            worst = max(meters, key=lambda m: m["pct"])
            out["usage"] = f"{round(worst['pct'])}% of its {worst['label'].lower()} allowance used"
        return out
    return list(await asyncio.gather(*(one(n, a) for n, a in accounts.items())))


def forget(name: str | None = None) -> None:
    if name is None:
        _cache.clear()
        _misses.clear()
    else:
        _cache.pop(name, None)
        _misses.pop(name, None)


def env_default(engine: str) -> str:
    """A model set by environment for an engine, used when the account has none chosen."""
    return os.environ.get({"codex": "ALFREDO_CODEX_MODEL", "antigravity": "ALFREDO_AGY_MODEL",
                           "claude": "ALFREDO_CLAUDE_MODEL"}.get(engine, ""), "") if engine != "api" else ""
