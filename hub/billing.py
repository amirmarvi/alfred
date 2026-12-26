"""Plans and crypto payments for the hub.

Plans set how many brain requests a person gets a day and which model serves them:
  free    HUB_FREE_DAILY (50) a day, the paid model
  pro     HUB_PRO_DAILY (1000), HUB_PRO_USD (9) USDT a month, the paid model
  team    HUB_TEAM_DAILY (2000), HUB_TEAM_USD (19) USDT a month, the paid model
  office  HUB_LLM_DAILY (300), the office cluster's model (colleagues; set by an admin, never sold)
Pro and Team run until users.plan_until, then fall back to free. An admin can set any plan by hand.

Payments: USDT on TRON (TRC20), straight to HUB_USDT_TRC20 (your own wallet). No payment company, nothing to
open an account with. Each invoice asks for a unique amount (the price plus a few ten-thousandths, like
9.0371), so the payment that arrives identifies the invoice. watch() asks TronGrid for confirmed USDT
transfers to the wallet every 30 seconds while invoices wait, marks the matching one paid and extends the plan.
A payment with the wrong amount or after the invoice expired is shown to the admin, who can mark it paid by hand.
"""
from __future__ import annotations

import asyncio
import io
import os
import secrets
import sys
import time
from contextlib import closing
from typing import Callable

import httpx

USDT_TRC20 = "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t"  # Tether's USDT contract on TRON
ADDRESS = os.environ.get("HUB_USDT_TRC20", "").strip()
TRONGRID = os.environ.get("HUB_TRONGRID_URL", "https://api.trongrid.io").rstrip("/")
TRONGRID_KEY = os.environ.get("HUB_TRONGRID_KEY", "")
INVOICE_MINUTES = 60
LATE_MINUTES = 120        # a payment for an expired invoice still counts this long after it expired
MONTH = 30 * 86400
TERMS = {1: 1, 3: 3, 12: 10}  # months -> months paid (a year costs ten)


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


PLANS = {
    # relay: the phone reaches the computer from anywhere through the hub (relay.py), a Pro feature.
    "free": {"label": "Free", "daily": _int("HUB_FREE_DAILY", 50), "usd": 0, "brain": "paid", "relay": _int("HUB_FREE_RELAY", 0) == 1},
    "pro": {"label": "Pro", "daily": _int("HUB_PRO_DAILY", 1000), "usd": _int("HUB_PRO_USD", 9), "brain": "paid", "relay": True},
    "team": {"label": "Team", "daily": _int("HUB_TEAM_DAILY", 2000), "usd": _int("HUB_TEAM_USD", 19), "brain": "paid", "relay": True},
    "office": {"label": "Office", "daily": _int("HUB_LLM_DAILY", 300), "usd": 0, "brain": "office", "relay": True},
}
SOLD = ("pro", "team")

SCHEMA = """
CREATE TABLE IF NOT EXISTS invoices(id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, plan TEXT NOT NULL, months INTEGER NOT NULL,
    micro INTEGER NOT NULL, address TEXT NOT NULL, created INTEGER NOT NULL, expires INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending', txid TEXT, paid_at INTEGER, note TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS payments(txid TEXT PRIMARY KEY, sender TEXT, micro INTEGER NOT NULL, at INTEGER NOT NULL,
    invoice TEXT);
"""


def migrate(c) -> None:
    """Plans on users. People who were here before plans are colleagues: office."""
    c.executescript(SCHEMA)
    cols = {r["name"] for r in c.execute("PRAGMA table_info(users)")}
    if "plan" not in cols:
        c.execute("ALTER TABLE users ADD COLUMN plan TEXT")
        c.execute("ALTER TABLE users ADD COLUMN plan_until INTEGER")
        c.execute("UPDATE users SET plan='office'")


def plan_of(u, now: float | None = None) -> str:
    p = u["plan"] or "free"
    if p in SOLD and (u["plan_until"] or 0) < (now or time.time()):
        return "free"
    return p if p in PLANS else "free"


def usdt(micro: int) -> str:
    return f"{micro / 1_000_000:.4f}"


def price(plan: str, months: int) -> int:
    """Whole USDT for a plan and term."""
    return PLANS[plan]["usd"] * TERMS[months]


def create(c, user_id: int, plan: str, months: int, now: float | None = None) -> dict:
    if not ADDRESS:
        raise ValueError("Payments aren't set up on this server yet.")
    if plan not in SOLD or months not in TERMS:
        raise ValueError("Pick a plan and a term.")
    now = int(now or time.time())
    c.execute("UPDATE invoices SET status='expired' WHERE status='pending' AND expires<?", (now,))
    live = c.execute("SELECT * FROM invoices WHERE user_id=? AND status='pending' AND plan=? AND months=?",
                     (user_id, plan, months)).fetchone()
    if live:
        return dict(live)
    taken = {r["micro"] for r in c.execute("SELECT micro FROM invoices WHERE status='pending' OR expires>?", (now - LATE_MINUTES * 60,))}
    base = price(plan, months) * 1_000_000
    for _ in range(200):
        micro = base + secrets.randbelow(9998) * 100 + 100  # base + 0.0001 .. 0.9999
        if micro not in taken:
            break
    else:
        raise ValueError("Too many open payments right now. Try again in a few minutes.")
    inv = {"id": secrets.token_urlsafe(9), "user_id": user_id, "plan": plan, "months": months, "micro": micro,
           "address": ADDRESS, "created": now, "expires": now + INVOICE_MINUTES * 60}
    c.execute("INSERT INTO invoices(id,user_id,plan,months,micro,address,created,expires) VALUES(:id,:user_id,:plan,:months,"
              ":micro,:address,:created,:expires)", inv)
    return {**inv, "status": "pending", "txid": None, "paid_at": None}


def grant(c, user_id: int, plan: str, months: int, now: float | None = None) -> int:
    """Add months of a plan; time left on the same plan carries on. Returns the new end."""
    now = int(now or time.time())
    u = c.execute("SELECT plan, plan_until FROM users WHERE id=?", (user_id,)).fetchone()
    start = u["plan_until"] if u and u["plan"] == plan and (u["plan_until"] or 0) > now else now
    until = int(start + months * MONTH)
    c.execute("UPDATE users SET plan=?, plan_until=? WHERE id=?", (plan, until, user_id))
    return until


def settle(c, inv_id: str, txid: str = "", note: str = "", now: float | None = None) -> int:
    inv = c.execute("SELECT * FROM invoices WHERE id=?", (inv_id,)).fetchone()
    if not inv or inv["status"] == "paid":
        raise ValueError("No such unpaid invoice.")
    now = int(now or time.time())
    # only the first settle wins, even if two arrive at once (a return and a retry, or an admin and the watcher)
    if c.execute("UPDATE invoices SET status='paid', txid=?, paid_at=?, note=? WHERE id=? AND status!='paid'",
                 (txid or None, now, note, inv_id)).rowcount != 1:
        raise ValueError("No such unpaid invoice.")
    return grant(c, inv["user_id"], inv["plan"], inv["months"], now)


def match(c, transfers: list[dict], now: float | None = None) -> list[str]:
    """Record new transfers and settle the invoices they pay. Returns the invoice ids paid."""
    now = int(now or time.time())
    paid = []
    for t in transfers:
        if c.execute("SELECT 1 FROM payments WHERE txid=?", (t["txid"],)).fetchone():
            continue
        at = int(t["at"])
        inv = c.execute("SELECT * FROM invoices WHERE micro=? AND status IN ('pending','expired') AND created-120<=? "
                        "AND expires+?>=? ORDER BY created DESC", (t["micro"], at, LATE_MINUTES * 60, at)).fetchone()
        c.execute("INSERT INTO payments(txid,sender,micro,at,invoice) VALUES(?,?,?,?,?)",
                  (t["txid"], t.get("from", ""), t["micro"], at, inv["id"] if inv else None))
        if inv:
            settle(c, inv["id"], t["txid"], now=now)
            paid.append(inv["id"])
    c.execute("UPDATE invoices SET status='expired' WHERE status='pending' AND expires<?", (now,))
    return paid


async def transfers_since(since: int, client: httpx.AsyncClient) -> list[dict]:
    """Confirmed USDT transfers to the wallet since a time (TronGrid)."""
    headers = {"TRON-PRO-API-KEY": TRONGRID_KEY} if TRONGRID_KEY else {}
    r = await client.get(f"{TRONGRID}/v1/accounts/{ADDRESS}/transactions/trc20", headers=headers, params={
        "only_to": "true", "only_confirmed": "true", "limit": 200, "contract_address": USDT_TRC20,
        "min_timestamp": max(0, since - 300) * 1000})
    r.raise_for_status()
    out = []
    for t in r.json().get("data", []):
        if t.get("to") != ADDRESS or (t.get("token_info") or {}).get("address") != USDT_TRC20:
            continue
        try:
            out.append({"txid": t["transaction_id"], "from": t.get("from", ""), "micro": int(t["value"]),
                        "at": int(t["block_timestamp"]) // 1000})
        except (KeyError, ValueError, TypeError):
            continue
    return out


async def watch(db: Callable, every: int = 30) -> None:
    """While invoices wait, look for their payments."""
    if not ADDRESS:
        return
    async with httpx.AsyncClient(timeout=20) as client:
        while True:
            try:
                with closing(db()) as c:
                    oldest = c.execute("SELECT MIN(created) FROM invoices WHERE status='pending' OR "
                                       "(status='expired' AND expires>?)", (int(time.time()) - LATE_MINUTES * 60,)).fetchone()[0]
                if oldest:
                    got = await transfers_since(int(oldest), client)
                    with closing(db()) as c, c:
                        for inv in match(c, got):
                            print(f"[hub billing] invoice {inv} paid", file=sys.stderr, flush=True)
            except Exception as e:  # noqa: BLE001  keep watching; the next round tries again
                print(f"[hub billing] check failed: {e}", file=sys.stderr, flush=True)
            await asyncio.sleep(every)


def qr_svg(text: str) -> str:
    try:
        import segno
    except ImportError:
        return ""
    buf = io.BytesIO()
    segno.make(text, error="m").save(buf, kind="svg", scale=5, border=2, dark="#0f1a2e", light="#ffffff", xmldecl=False,
                                     svgns=True)
    return buf.getvalue().decode()
