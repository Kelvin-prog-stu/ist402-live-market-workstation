"""Indicator values for a chart: completed candles in, one value or a warm-up gap per candle out.

Live: candles from the live ``SymbolBook`` and the wall clock. Replay: a book built only from observations up to the
replay cursor (obs_id) and the replay clock, so values and crossovers use exactly what had arrived at that step.
"""

from __future__ import annotations

import json
import sqlite3

from ..aggregation.book import build_book
from ..aggregation.views import candles_for
from ..storage.queries import load_observations
from ..timeutil import MINUTE_MS, now_us
from .core import TYPES, SettingsError, compute, crossovers, fmt, sma_values, validate_pair, validate_settings

DEFAULT_PAIR = {"short": 5, "long": 20}
TF_MS = {"1m": MINUTE_MS, "5m": 5 * MINUTE_MS, "15m": 15 * MINUTE_MS, "1h": 60 * MINUTE_MS, "1d": 1440 * MINUTE_MS}
MAX_CANDLES = 3000


def get_pair(conn: sqlite3.Connection) -> dict:
    r = conn.execute("SELECT value_json FROM chart_settings WHERE key = 'sma_cross'").fetchone()
    return json.loads(r[0]) if r else dict(DEFAULT_PAIR)


def set_pair(conn: sqlite3.Connection, short, long) -> dict:
    s, l_ = validate_pair(short, long)
    value = {"short": s, "long": l_}
    conn.execute("BEGIN IMMEDIATE")
    conn.execute("INSERT INTO chart_settings (key, value_json, updated_at_us) VALUES ('sma_cross', ?, ?) "
                 "ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at_us = excluded.updated_at_us",
                 (json.dumps(value), now_us()))
    conn.execute("COMMIT")
    return value


def list_configs(conn: sqlite3.Connection) -> list[dict]:
    return [{"config_id": r[0], "name": r[1], "type": r[2], "settings": json.loads(r[3]),
             "overlay": TYPES[r[2]].overlay if r[2] in TYPES else False}
            for r in conn.execute("SELECT config_id, name, kind, settings_json FROM indicator_configs ORDER BY config_id")]


def add_config(conn: sqlite3.Connection, name: str, kind: str, settings: dict) -> dict:
    name = (name or "").strip()
    if not name or len(name) > 40:
        raise SettingsError("name must be 1-40 characters")
    clean = validate_settings(kind, settings)
    conn.execute("BEGIN IMMEDIATE")
    try:
        if conn.execute("SELECT 1 FROM indicator_configs WHERE name = ?", (name,)).fetchone():
            raise SettingsError(f"an indicator named {name!r} already exists")
        cur = conn.execute("INSERT INTO indicator_configs (name, kind, settings_json, created_at_us) VALUES (?,?,?,?)",
                           (name, kind, json.dumps(clean), now_us()))
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return {"config_id": cur.lastrowid, "name": name, "type": kind, "settings": clean, "overlay": TYPES[kind].overlay}


def delete_config(conn: sqlite3.Connection, config_id: int) -> bool:
    conn.execute("BEGIN IMMEDIATE")
    n = conn.execute("DELETE FROM indicator_configs WHERE config_id = ?", (config_id,)).rowcount
    conn.execute("COMMIT")
    return n == 1


def completed(candles: list, clock_ms: int) -> list:
    """Only candles whose interval has ended by the clock; a forming candle is never an indicator input."""
    return [c for c in candles if c.end_ms <= clock_ms]


def replay_candles(conn: sqlite3.Connection, inst, timeframe: str, policy: str, cursor: int, clock_ms: int,
                   lookback: int) -> list:
    """Candles from observations with obs_id <= cursor (what the replay had released)."""
    span = (lookback + 5) * TF_MS[timeframe] + 2 * 1440 * MINUTE_MS
    records = load_observations(conn, inst.symbol, source_from_ms=clock_ms - span, source_to_ms=clock_ms,
                                upto_obs_id=cursor)
    return candles_for(build_book(inst, records), timeframe, policy)


def chart_values(candles: list, clock_ms: int, pair: dict, configs: list[dict]) -> dict:
    """SMA pair, crossovers and configured indicators over the completed candles."""
    done = completed(candles, clock_ms)[-MAX_CANDLES:]
    closes = [c.close for c in done]
    short = sma_values(closes, pair["short"])
    long = sma_values(closes, pair["long"])
    sig = crossovers(short, long)
    times = [c.start_ms for c in done]
    forming = [c.start_ms for c in candles if c.end_ms > clock_ms]
    out = {
        "pair": pair, "clock_ms": clock_ms, "completed": len(done),
        "forming_excluded": forming[-1] if forming else None,
        "sma_short": [{"start_ms": t, "value": fmt(v)} for t, v in zip(times, short)],
        "sma_long": [{"start_ms": t, "value": fmt(v)} for t, v in zip(times, long)],
        "crossovers": [{"start_ms": t, "side": x, "short": fmt(a), "long": fmt(b)}
                       for t, x, a, b in zip(times, sig, short, long) if x],
        "indicators": [],
    }
    for cfg in configs:
        try:
            vals = compute(cfg["type"], done, cfg["settings"])
        except SettingsError as exc:
            out["indicators"].append({**cfg, "error": str(exc), "values": []})
            continue
        out["indicators"].append({**cfg, "unit": TYPES[cfg["type"]].unit,
                                  "values": [{"start_ms": t, "value": fmt(v)} for t, v in zip(times, vals)]})
    return out
