"""Paper automation (course prompt 12): act on a checked decision, or record why not. Simulated orders only.

``execute`` runs on the single SQLite writer thread. Immediately before an order it rechecks:
  - automation is on for this account and symbol (Stop disables new executions, including a model reply that
    arrives after Stop) - skipped for an explicit "apply" of a saved decision
  - the decision is eligible (analyst answer, reviewer accept, Python checks)
  - a synthetic test snapshot only reaches a test account, recorded data only a live account
  - the decision is not older than max_age_s
  - this decision, and this account + strategy + symbol + interval + candle, were not already handled
    (also after a restart: the execution row and the order's request_id are unique in SQLite)
  - cash still covers a buy at the snapshot close; shares still cover a sell or close
Buy and sell use the configured sizes, close exits the whole position, hold and wait record no order. The order
and its execution row (with the decision ID) are written in one transaction; the fill transaction later links the
fill to the same row (engine._fill_one).
"""

from __future__ import annotations

import json
import sqlite3

from ..paper import engine
from ..paper.engine import D, s
from . import checks
from .snapshot import account_facts

STRATEGY = "sma-crossover+ai-review"
DEFAULTS = {"enabled": False, "symbol": None, "timeframe": "1m", "buy_quantity": 1, "sell_quantity": 1,
            "max_age_s": 120}
MAX_SIZE = 100_000


class BotError(ValueError):
    pass


def get_bot(conn: sqlite3.Connection, account_id: int) -> dict:
    r = conn.execute("SELECT enabled, symbol, timeframe, buy_quantity, sell_quantity, max_age_s, started_at_us, "
                     "updated_at_us FROM trade_bots WHERE account_id = ?", (account_id,)).fetchone()
    if r is None:
        return dict(DEFAULTS, account_id=account_id, started_at_us=None, updated_at_us=None)
    return {"account_id": account_id, "enabled": bool(r[0]), "symbol": r[1], "timeframe": r[2], "buy_quantity": r[3],
            "sell_quantity": r[4], "max_age_s": r[5], "started_at_us": r[6], "updated_at_us": r[7]}


def set_bot(conn: sqlite3.Connection, account_id: int, *, enabled: bool, symbol: str, timeframe: str,
            buy_quantity: int, sell_quantity: int, max_age_s: int, now_us: int) -> dict:
    if timeframe != "1m":
        raise BotError("paper automation runs on 1-minute candles")
    for name, v in (("buy quantity", buy_quantity), ("sell quantity", sell_quantity)):
        if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= MAX_SIZE:
            raise BotError(f"{name} must be a whole number from 1 to {MAX_SIZE}")
    if not 5 <= max_age_s <= 3600:
        raise BotError("max decision age must be 5-3600 seconds")
    conn.execute("BEGIN IMMEDIATE")
    try:
        if conn.execute("SELECT 1 FROM paper_accounts WHERE account_id = ?", (account_id,)).fetchone() is None:
            raise BotError(f"paper account {account_id} not found")
        old = get_bot(conn, account_id)
        started = now_us if enabled and not old["enabled"] else (old["started_at_us"] if enabled else None)
        conn.execute(
            "INSERT INTO trade_bots (account_id, enabled, symbol, timeframe, buy_quantity, sell_quantity, max_age_s, "
            "started_at_us, updated_at_us) VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(account_id) DO UPDATE SET "
            "enabled = excluded.enabled, symbol = excluded.symbol, timeframe = excluded.timeframe, "
            "buy_quantity = excluded.buy_quantity, sell_quantity = excluded.sell_quantity, max_age_s = excluded.max_age_s, "
            "started_at_us = excluded.started_at_us, updated_at_us = excluded.updated_at_us",
            (account_id, int(enabled), symbol.upper(), timeframe, buy_quantity, sell_quantity, max_age_s, started, now_us))
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return get_bot(conn, account_id)


def _state(conn, account_id: int, symbol: str) -> dict:
    a = account_facts(conn, account_id, symbol)
    return {"cash": a["cash"], "shares": a["position"]["shares"], "avg_cost": a["position"]["avg_cost"],
            "realized_pnl": a["position"]["realized_pnl"]} if a else {}


def _decision(conn, decision_id: int):
    return conn.execute(
        "SELECT d.decision_id, d.created_at_us, d.account_id, d.symbol, d.timeframe, d.candle_start_ms, d.proposal, "
        "d.eligible, d.checks_json, s.snapshot_json, s.data_label FROM trade_decisions d "
        "JOIN trade_snapshots s ON s.snapshot_id = d.snapshot_id WHERE d.decision_id = ?", (decision_id,)).fetchone()


def _record(conn, row, outcome: str, reason: str, now_us: int, order_id: int | None = None) -> None:
    conn.execute(
        "INSERT INTO trade_executions (decision_id, account_id, strategy, symbol, timeframe, candle_start_ms, at_us, "
        "outcome, reason, order_id, account_json) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (row[0], row[2], STRATEGY, row[3], row[4], row[5] if row[5] is not None else -1, now_us, outcome, reason,
         order_id, json.dumps(_state(conn, row[2], row[3]))))


def _skip(conn, row, reason: str, now_us: int, outcome: str = "skipped") -> dict:
    conn.execute("BEGIN IMMEDIATE")
    try:
        _record(conn, row, outcome, reason, now_us)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return {"outcome": outcome, "reason": reason, "order": None, "duplicate": False}


def execute(conn: sqlite3.Connection, decision_id: int, *, now_us: int, cursor: int, require_enabled: bool) -> dict:
    row = _decision(conn, decision_id)
    if row is None:
        raise BotError(f"decision {decision_id} not found")
    _, created_us, account_id, symbol, tf, candle, proposal, eligible, checks_json, snap_json, label = row
    old = conn.execute("SELECT execution_id, outcome, reason, order_id FROM trade_executions WHERE decision_id = ?",
                       (decision_id,)).fetchone()
    if old is not None:
        return {"outcome": old[1], "reason": f"already handled (execution #{old[0]}): {old[2]}",
                "order": engine.order_row(conn, old[3]) if old[3] else None, "duplicate": True}
    snap = json.loads(snap_json)
    bot = get_bot(conn, account_id)
    kind = conn.execute("SELECT kind FROM paper_accounts WHERE account_id = ?", (account_id,)).fetchone()
    if require_enabled and not (bot["enabled"] and bot["symbol"] == symbol):
        return _skip(conn, row, "automation is stopped for this account and symbol", now_us)
    if not eligible:
        failed = [c["name"] for c in json.loads(checks_json) if not c["ok"]]
        return _skip(conn, row, "decision not eligible: " + ", ".join(failed), now_us)
    if kind is None or (label == "test") != (kind[0] == "test"):
        return _skip(conn, row, "test snapshots go only to a test account and recorded data only to a live account",
                     now_us)
    age_s = (now_us - created_us) / 1e6
    if age_s > bot["max_age_s"]:
        return _skip(conn, row, f"decision is {age_s:.0f} s old (limit {bot['max_age_s']} s)", now_us)
    done = conn.execute("SELECT decision_id FROM trade_executions WHERE account_id = ? AND strategy = ? AND symbol = ? "
                        "AND timeframe = ? AND candle_start_ms = ? AND outcome != 'skipped'",
                        (account_id, STRATEGY, symbol, tf, candle)).fetchone()
    if done is not None:
        return _skip(conn, row, f"this candle was already handled by decision #{done[0]}", now_us)
    order = checks.order_for(proposal, snap)
    if order is None:
        return _skip(conn, row, f"{proposal} places no order", now_us, outcome="no_order")
    state = _state(conn, account_id, symbol)
    pending = conn.execute("SELECT COUNT(*) FROM paper_orders WHERE account_id = ? AND symbol = ? AND status = 'pending'",
                           (account_id, symbol)).fetchone()[0]
    if pending:
        return _skip(conn, row, f"{pending} order(s) for {symbol} still pending; wait for the fill", now_us)
    close = D(snap["candle"]["close"])
    if order["side"] == "buy" and order["quantity"] * close > D(state["cash"]):
        return _skip(conn, row, f"cash {state['cash']} no longer covers {order['quantity']} x {s(close)}", now_us)
    if order["side"] == "sell" and not order["close_all"] and order["quantity"] > state["shares"]:
        return _skip(conn, row, f"only {state['shares']} shares held; cannot sell {order['quantity']}", now_us)
    if order["close_all"] and state["shares"] <= 0:
        return _skip(conn, row, "no position to close", now_us)

    def link(c, order_id, status):
        _record(c, row, "order_submitted", f"{proposal} -> {order['side']} order #{order_id} ({status})", now_us, order_id)

    t = snap["candle"]["start_utc"][11:16]
    o, created = engine.submit_order(
        conn, account_id, symbol=symbol, side=order["side"], quantity=order["quantity"], close_all=order["close_all"],
        request_id=f"ai:{symbol}:{tf}:{candle}", now_us=now_us, cursor=cursor, source="ai_bot",
        note=f"AI decision #{decision_id}: {proposal} on the {tf} candle {t} UTC (reviewed, checked)", on_created=link)
    if not created:  # the request_id already exists (handled before a restart)
        return _skip(conn, row, f"order {o['order_id']} already exists for this candle", now_us)
    return {"outcome": "order_submitted", "reason": f"{proposal} -> order #{o['order_id']} {o['status']}",
            "order": o, "duplicate": False}
