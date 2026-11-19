"""Frozen watchlist evidence at one replay cutoff (In-class Activity 5).

For each watchlist ticker and a whole-minute cutoff, the candles are built by the same ``SymbolBook`` as live,
replay and history, from observations *received* by the cutoff, and only candles that had ended by the cutoff
are used. The two one-minute bars immediately before the cutoff are the scanner's evidence:

  ready    bars for [cutoff-2m, cutoff-1m) and [cutoff-1m, cutoff) both exist
  stale    data exists but the last completed bar ended before the cutoff, or the two bars are not adjacent
  missing  fewer than two completed bars in the lookback window

A capture (one row per ticker per cutoff, ID ``<TICKER>-<YYYYMMDD>T<HHMM>Z``) stores the status, the bars and the
chart image rendered by the dashboard. It is written once: re-preparing the same cutoff or advancing the replay
returns the stored row unchanged.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time

from ..aggregation.book import build_book
from ..aggregation.views import candles_for, counter_day_bounds
from ..decisions.service import Capture
from ..storage.queries import load_observations
from ..timeutil import MINUTE_MS, now_us

LOOKBACK_MINUTES = 45  # candles drawn in each chart image


def capture_id(symbol: str, cutoff_ms: int) -> str:
    return f"{symbol.upper()}-{time.strftime('%Y%m%dT%H%MZ', time.gmtime(cutoff_ms / 1000))}"


def whole_minute(ms: int) -> int:
    return ms - ms % MINUTE_MS


def candles_at(conn: sqlite3.Connection, inst, cutoff_ms: int, policy: str) -> tuple[list, str]:
    """Completed 1-minute candles as known at the cutoff, plus the data label of their observations."""
    day_start, _ = counter_day_bounds(inst, cutoff_ms - 1)
    records = load_observations(conn, inst.symbol, source_from_ms=day_start, source_to_ms=cutoff_ms,
                                receipt_to_us=cutoff_ms * 1000)
    book = build_book(inst, records)
    candles = [c for c in candles_for(book, "1m", policy, from_ms=cutoff_ms - LOOKBACK_MINUTES * MINUTE_MS,
                                      to_ms=cutoff_ms) if c.end_ms <= cutoff_ms]
    rec_ids = {r.recording_id for r in records}
    label = "recorded"
    if rec_ids:
        q = ",".join("?" * len(rec_ids))
        provs = {r[0] for r in conn.execute(f"SELECT provenance FROM recordings WHERE recording_id IN ({q})",
                                            tuple(rec_ids))}
        if provs and provs != {"live_stream"}:
            label = "synthetic test" if provs == {"synthetic_test"} else "mixed: " + ", ".join(sorted(provs))
    return candles, label


def bar(c) -> dict:
    return {"start_ms": c.start_ms, "end_ms": c.end_ms, "open": str(c.open), "high": str(c.high),
            "low": str(c.low), "close": str(c.close)}


def classify(candles: list, cutoff_ms: int) -> tuple[str, str, list[dict]]:
    """Status, note and the two bars used (empty for missing)."""
    if len(candles) < 2:
        return "missing", "fewer than two completed one-minute bars before the cutoff", [bar(c) for c in candles]
    first, second = candles[-2], candles[-1]
    bars = [bar(first), bar(second)]
    if second.end_ms != cutoff_ms:
        hhmm = time.strftime("%H:%M", time.gmtime(second.end_ms / 1000))
        return "stale", f"the last available bar ended at {hhmm} UTC", bars
    if first.end_ms != second.start_ms:
        return "stale", "the two latest bars are not consecutive minutes", bars
    return "ready", "two completed one-minute bars immediately before the cutoff", bars


def evidence(conn: sqlite3.Connection, instruments: dict, cutoff_ms: int) -> list[dict]:
    """Rows for every watchlist ticker at the cutoff, with the candles the dashboard draws."""
    rows = []
    for sym, inst in instruments.items():
        policy = inst.default_policy
        candles, label = candles_at(conn, inst, cutoff_ms, policy)
        status, note, bars = classify(candles, cutoff_ms)
        rows.append({
            "capture_id": capture_id(sym, cutoff_ms), "symbol": sym, "cutoff_ms": cutoff_ms, "policy": policy,
            "status": status, "status_note": note, "bars": bars,
            "last_bar_end_ms": candles[-1].end_ms if candles else None, "data_label": label,
            "candles": [c.to_json(cutoff_ms, None, detail=False) for c in candles],
        })
    return rows


CAPTURE_COLUMNS = ("capture_id, symbol, cutoff_ms, policy, status, status_note, bars_json, last_bar_end_ms, "
                   "data_label, created_at_us, image_sha256, image_width, image_height")


def save_captures(conn: sqlite3.Connection, rows: list[dict], images: dict[str, Capture]) -> list[str]:
    """Insert rows that are not stored yet; existing captures are never changed. Returns the IDs inserted."""
    inserted = []
    conn.execute("BEGIN IMMEDIATE")
    try:
        for r in rows:
            img = images.get(r["symbol"]) if r["status"] != "missing" else None
            cur = conn.execute(
                "INSERT OR IGNORE INTO watchlist_captures (capture_id, symbol, cutoff_ms, policy, status, status_note, "
                "bars_json, last_bar_end_ms, data_label, created_at_us, image_png, image_sha256, image_width, "
                "image_height) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (r["capture_id"], r["symbol"], r["cutoff_ms"], r["policy"], r["status"], r["status_note"],
                 json.dumps(r["bars"]), r["last_bar_end_ms"], r["data_label"], now_us(),
                 img.png if img else None, img.sha256 if img else None,
                 img.width if img else None, img.height if img else None))
            if cur.rowcount:
                inserted.append(r["capture_id"])
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return inserted


def _row(r: sqlite3.Row) -> dict:
    d = dict(r)
    d["bars"] = json.loads(d.pop("bars_json"))
    d["image_url"] = f"/api/watchlist/captures/{d['capture_id']}/image" if d.get("image_sha256") else None
    return d


def load_captures(conn: sqlite3.Connection, cutoff_ms: int) -> list[dict]:
    return [_row(r) for r in conn.execute(
        f"SELECT {CAPTURE_COLUMNS} FROM watchlist_captures WHERE cutoff_ms = ? ORDER BY symbol", (cutoff_ms,))]


def load_capture(conn: sqlite3.Connection, cid: str) -> dict | None:
    r = conn.execute(f"SELECT {CAPTURE_COLUMNS} FROM watchlist_captures WHERE capture_id = ?", (cid,)).fetchone()
    return _row(r) if r else None


def capture_png(conn: sqlite3.Connection, cid: str) -> bytes | None:
    r = conn.execute("SELECT image_png FROM watchlist_captures WHERE capture_id = ?", (cid,)).fetchone()
    return r[0] if r and r[0] is not None else None


def image_sha(png: bytes) -> str:
    return hashlib.sha256(png).hexdigest()
