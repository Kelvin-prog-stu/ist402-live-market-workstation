"""Read-side queries (parameterized SQL only)."""

from __future__ import annotations

import json
import sqlite3
from decimal import Decimal

from ..contracts import Obs
from ..timeutil import ms_to_iso, us_to_iso

OBS_COLUMNS = (
    "obs_id, recording_id, connection_id, provider, symbol, source_time_ms, receipt_time_us, price, "
    "cumulative_volume, market_hours, validity, invalid_reason, classification, duplicate_of, supersedes, "
    "revision, same_time_distinct, arrived_late, late_by_ms, provider_event_id"
)

# The reproducible query behind every candle: all rows for the symbol whose
# source time falls in the candle's half-open interval, in aggregation order.
CANDLE_SQL = (
    "SELECT * FROM observations WHERE symbol = :symbol AND source_time_ms >= :start_ms "
    "AND source_time_ms < :end_ms AND obs_id <= :cursor ORDER BY source_time_ms, obs_id"
)


def row_to_obs(row: sqlite3.Row) -> Obs:
    return Obs(
        obs_id=row["obs_id"],
        recording_id=row["recording_id"],
        connection_id=row["connection_id"],
        provider=row["provider"],
        symbol=row["symbol"],
        source_time_ms=row["source_time_ms"],
        receipt_time_us=row["receipt_time_us"],
        price=Decimal(row["price"]) if row["price"] is not None else None,
        cumulative_volume=row["cumulative_volume"],
        market_hours=row["market_hours"],
        validity=row["validity"],
        invalid_reason=row["invalid_reason"],
        classification=row["classification"],
        duplicate_of=row["duplicate_of"],
        supersedes=row["supersedes"],
        revision=row["revision"],
        same_time_distinct=bool(row["same_time_distinct"]),
        arrived_late=bool(row["arrived_late"]),
        late_by_ms=row["late_by_ms"],
        provider_event_id=row["provider_event_id"],
    )


def load_observations(conn: sqlite3.Connection, symbol: str, *, source_from_ms: int | None = None,
                      source_to_ms: int | None = None, upto_obs_id: int | None = None,
                      receipt_from_us: int | None = None, receipt_to_us: int | None = None) -> list[Obs]:
    """Observations for one symbol in ingestion (obs_id) order."""
    sql = [f"SELECT {OBS_COLUMNS} FROM observations WHERE symbol = ?"]
    params: list = [symbol]
    if source_from_ms is not None:
        sql.append("AND source_time_ms >= ?")
        params.append(source_from_ms)
    if source_to_ms is not None:
        sql.append("AND source_time_ms < ?")
        params.append(source_to_ms)
    if upto_obs_id is not None:
        sql.append("AND obs_id <= ?")
        params.append(upto_obs_id)
    if receipt_from_us is not None:
        sql.append("AND receipt_time_us >= ?")
        params.append(receipt_from_us)
    if receipt_to_us is not None:  # only what had arrived by this time (replay cutoff)
        sql.append("AND receipt_time_us <= ?")
        params.append(receipt_to_us)
    sql.append("ORDER BY obs_id")
    return [row_to_obs(r) for r in conn.execute(" ".join(sql), params)]


def load_arrivals_for_replay(conn: sqlite3.Connection, symbol: str, preroll_from_us: int,
                             to_us: int) -> list[Obs]:
    """Rows received in [preroll_from_us, to_us], in recorded ingestion order."""
    rows = conn.execute(
        f"""SELECT {OBS_COLUMNS} FROM observations
            WHERE symbol = ? AND receipt_time_us >= ? AND receipt_time_us <= ?
            ORDER BY obs_id""",
        (symbol, preroll_from_us, to_us),
    )
    return [row_to_obs(r) for r in rows]


def max_obs_id(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COALESCE(MAX(obs_id), 0) FROM observations").fetchone()[0]


def observation_row(conn: sqlite3.Connection, obs_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM observations WHERE obs_id = ?", (obs_id,)).fetchone()
    if row is None:
        return None
    data = dict(row)
    data["payload_json"] = json.loads(data["payload_json"]) if data.get("payload_json") else None
    data["readable"] = {
        "source_time_utc": ms_to_iso(data["source_time_ms"]),
        "receipt_time_utc": us_to_iso(data["receipt_time_us"]),
        "recorded_at_utc": us_to_iso(data["recorded_at_us"]),
        "receipt_lag_ms": (data["receipt_time_us"] // 1000 - data["source_time_ms"])
        if data["source_time_ms"] is not None else None,
    }
    return data


def list_recordings(conn: sqlite3.Connection) -> list[dict]:
    recs = [dict(r) for r in conn.execute("SELECT * FROM recordings ORDER BY recording_id DESC")]
    stats = conn.execute(
        """SELECT recording_id, symbol, COUNT(*) AS n,
                  SUM(classification = 'exact_repeat') AS repeats,
                  SUM(classification = 'revision') AS revisions,
                  SUM(validity = 'invalid') AS invalid,
                  SUM(arrived_late) AS late,
                  MIN(receipt_time_us) AS first_receipt_us, MAX(receipt_time_us) AS last_receipt_us,
                  MIN(source_time_ms) AS first_source_ms, MAX(source_time_ms) AS last_source_ms,
                  SUM(cumulative_volume IS NOT NULL) AS with_volume
           FROM observations GROUP BY recording_id, symbol"""
    ).fetchall()
    by_rec: dict[int, list] = {}
    for s in stats:
        by_rec.setdefault(s["recording_id"], []).append({k: s[k] for k in s.keys() if k != "recording_id"})
    for rec in recs:
        rec["symbols"] = json.loads(rec.pop("symbols_json"))
        rec["config"] = json.loads(rec.pop("config_json"))
        rec["per_symbol"] = sorted(by_rec.get(rec["recording_id"], []), key=lambda d: str(d["symbol"]))
        rec["started_at_utc"] = us_to_iso(rec["started_at_us"])
        rec["ended_at_utc"] = us_to_iso(rec["ended_at_us"])
    return recs


def feed_events(conn: sqlite3.Connection, *, limit: int = 200, upto_us: int | None = None,
                since_us: int | None = None) -> list[dict]:
    sql = ["SELECT * FROM feed_events WHERE 1=1"]
    params: list = []
    if upto_us is not None:
        sql.append("AND at_us <= ?")
        params.append(upto_us)
    if since_us is not None:
        sql.append("AND at_us >= ?")
        params.append(since_us)
    sql.append("ORDER BY event_id DESC LIMIT ?")
    params.append(int(limit))
    out = []
    for r in conn.execute(" ".join(sql), params):
        d = dict(r)
        d["detail"] = json.loads(d.pop("detail_json") or "{}")
        d["at_utc"] = us_to_iso(d["at_us"])
        out.append(d)
    return out


def connections_between(conn: sqlite3.Connection, from_us: int, to_us: int) -> list[dict]:
    """Connection attempts that could overlap [from_us, to_us]."""
    rows = conn.execute(
        """SELECT * FROM connections
           WHERE started_at_us <= ? AND (closed_at_us IS NULL OR closed_at_us >= ?)
           ORDER BY connection_id""",
        (to_us, from_us),
    )
    return [dict(r) for r in rows]


def recording_config(conn: sqlite3.Connection, recording_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM recordings WHERE recording_id = ?", (recording_id,)).fetchone()
    if row is None:
        return None
    d = dict(row)
    d["config"] = json.loads(d.pop("config_json"))
    d["symbols"] = json.loads(d.pop("symbols_json"))
    return d
