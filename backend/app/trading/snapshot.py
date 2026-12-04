"""Frozen decision snapshot (course prompt 10): what was known when one completed candle closed.

The snapshot is created and saved BEFORE any model call, so the dashboard can render the chart from exactly these
records and the analyst and reviewer both receive the same facts. It holds the interval, the candle, the two SMAs
and their crossover at that candle (from completed candles only, the same functions as the chart), recent completed
candles, simulated cash, the position and the configured order sizes.

Live: the live book at the wall clock. Replay: only observations released by the replay cursor, at the replay clock.
A test database with the synthetic feed is labelled "test". An incomplete snapshot is saved but is ineligible for a
paper order.
"""

from __future__ import annotations

import json
import sqlite3
import time
from decimal import Decimal

from ..indicators.core import crossovers, fmt, sma_values
from ..indicators.service import completed
from ..paper.engine import D, s
from ..timeutil import now_us

RECENT_CANDLES = 6
LABELS = {
    "recorded": "recorded Yahoo Finance market data (live view)",
    "replay": "replay of recorded Yahoo Finance market data",
    "test": "SYNTHETIC test data from the localhost test feed (not market data)",
}


class SnapshotError(ValueError):
    pass


def iso(ms: int | None) -> str | None:
    return None if ms is None else time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ms / 1000))


def sma_side(short: list, long: list) -> str | None:
    """Side after the last comparable unequal pair ("above"/"below"), using the crossover side-retention rule."""
    side = None
    for a, b in zip(short, long):
        if a is not None and b is not None and a != b:
            side = "above" if a > b else "below"
    return side


def account_facts(conn: sqlite3.Connection, account_id: int, symbol: str) -> dict | None:
    a = conn.execute("SELECT account_id, name, kind, cash FROM paper_accounts WHERE account_id = ?",
                     (account_id,)).fetchone()
    if a is None:
        return None
    p = conn.execute("SELECT shares, avg_cost, realized FROM paper_positions WHERE account_id = ? AND symbol = ?",
                     (account_id, symbol)).fetchone()
    pending = conn.execute("SELECT COUNT(*) FROM paper_orders WHERE account_id = ? AND symbol = ? AND status = 'pending'",
                           (account_id, symbol)).fetchone()[0]
    return {"account_id": a[0], "name": a[1], "kind": a[2], "cash": a[3],
            "position": {"symbol": symbol, "shares": p[0] if p else 0, "avg_cost": p[1] if p else "0",
                         "realized_pnl": p[2] if p else "0"},
            "pending_orders": pending}


def build_snapshot(*, candles: list, clock_ms: int, symbol: str, timeframe: str, policy: str, pair: dict,
                   account: dict | None, bot: dict, data_label: str, candle_start_ms: int | None = None) -> dict:
    """Pure: the snapshot dict and what is missing (empty list = complete)."""
    done = completed(candles, clock_ms)
    missing: list[str] = []
    idx = None
    if candle_start_ms is None:
        idx = len(done) - 1 if done else None
    else:
        idx = next((i for i, c in enumerate(done) if c.start_ms == candle_start_ms), None)
    if idx is None:
        missing.append("no completed candle at the requested time" if candle_start_ms else "no completed candle yet")
    upto = done[: idx + 1] if idx is not None else []
    closes = [c.close for c in upto]
    short = sma_values(closes, pair["short"])
    long = sma_values(closes, pair["long"])
    sig = crossovers(short, long)
    candle = upto[-1] if upto else None
    s_val = short[-1] if short else None
    l_val = long[-1] if long else None
    if candle is not None and (s_val is None or l_val is None):
        missing.append(f"SMA {pair['long']} needs {pair['long']} completed candles (have {len(upto)})")
    last_cross = next(((upto[i].start_ms, sig[i]) for i in range(len(sig) - 1, -1, -1) if sig[i]), None)
    if account is None:
        missing.append("paper account not found")
    buy_cost = None
    if candle is not None and account is not None:
        buy_cost = s(D(candle.close) * bot["buy_quantity"])
    snap = {
        "label": LABELS[data_label],
        "data_label": data_label,
        "symbol": symbol,
        "interval": timeframe,
        "session_policy": policy,
        "decision_time_utc": iso(clock_ms),
        "candle": None if candle is None else {
            "start_utc": iso(candle.start_ms), "end_utc": iso(candle.end_ms), "start_ms": candle.start_ms,
            "end_ms": candle.end_ms, "open": fmt(candle.open), "high": fmt(candle.high), "low": fmt(candle.low),
            "close": fmt(candle.close), "observations": candle.observation_count},
        "completed_candles_used": len(upto),
        "recent_completed_candles": [
            {"start_utc": iso(c.start_ms), "open": fmt(c.open), "high": fmt(c.high), "low": fmt(c.low),
             "close": fmt(c.close)} for c in upto[-RECENT_CANDLES:]],
        "indicators": {
            "sma_short": {"window": pair["short"], "value": fmt(s_val)},
            "sma_long": {"window": pair["long"], "value": fmt(l_val)},
            "short_vs_long": sma_side(short, long) or "not comparable yet",
            "crossover_at_candle": (sig[-1] if sig and sig[-1] else "none"),
            "last_crossover": None if last_cross is None else {"side": last_cross[1], "candle_start_utc": iso(last_cross[0])},
            "rule": "SMA of closes of completed candles; first unequal pair sets the side, ties keep it, a change of "
                    "side is a crossover",
        },
        "account": None if account is None else {
            **account, "buy_quantity": bot["buy_quantity"], "sell_quantity": bot["sell_quantity"],
            "buy_cost_at_close": buy_cost},
        "simulation_rules": "long-only, whole shares, market orders fill at the next observed price, zero fees, "
                            "no spread or slippage; buy adds the buy quantity, sell removes the sell quantity, close "
                            "exits all shares, hold and wait place no order",
    }
    return {"snapshot": snap, "missing": missing, "candle_start_ms": candle.start_ms if candle else None}


def save_snapshot(conn: sqlite3.Connection, *, account_id: int, symbol: str, timeframe: str, clock_ms: int,
                  built: dict) -> dict:
    snap = built["snapshot"]
    conn.execute("BEGIN IMMEDIATE")
    try:
        cur = conn.execute(
            "INSERT INTO trade_snapshots (created_at_us, account_id, symbol, timeframe, candle_start_ms, decision_time_ms, "
            "data_label, complete, missing, snapshot_json) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (now_us(), account_id, symbol, timeframe, built["candle_start_ms"], clock_ms, snap["data_label"],
             int(not built["missing"]), "; ".join(built["missing"]) or None, json.dumps(snap)))
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return load_snapshot(conn, cur.lastrowid)


def load_snapshot(conn: sqlite3.Connection, snapshot_id: int) -> dict | None:
    r = conn.execute("SELECT snapshot_id, created_at_us, account_id, symbol, timeframe, candle_start_ms, decision_time_ms, "
                     "data_label, complete, missing, snapshot_json FROM trade_snapshots WHERE snapshot_id = ?",
                     (snapshot_id,)).fetchone()
    if r is None:
        return None
    snap = json.loads(r[10])
    snap["snapshot_id"] = r[0]
    return {"snapshot_id": r[0], "created_at_us": r[1], "account_id": r[2], "symbol": r[3], "timeframe": r[4],
            "candle_start_ms": r[5], "decision_time_ms": r[6], "data_label": r[7], "complete": bool(r[8]),
            "missing": r[9], "snapshot": snap}


def decimal_or_none(v) -> Decimal | None:
    return None if v is None else D(v)
