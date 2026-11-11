"""The single writer: classify each arrival and insert it in one transaction.

Classification rules (applied in this order, inside BEGIN IMMEDIATE ... COMMIT):

1. quarantined  The normalizer rejected the frame (``invalid_reason``). It is
                stored with validity='invalid' so the rejection is inspectable.
2. exact_repeat Same provider + symbol + identical decoded payload (every field,
                including source time, price, change and running volume) as an
                earlier kept row. ``duplicate_of`` names that row. Matching price
                and time alone is NOT enough: same-second updates that differ in
                any field stay distinct. Limit: without a volume field two real
                same-second trades at the same price would also look identical;
                excluding one cannot change any OHLC value, only the update count.
3. revision     The provider identifies the event (``provider_event_id`` reused
                with a changed payload, or ``corrects_event_id`` naming an earlier
                event). ``supersedes`` names the replaced row; the original row
                stays in the table. Yahoo sends no event ids, so Yahoo rows are
                never revisions.
4. original     Everything else. Flags record whether another distinct payload
                shares the symbol + source time and whether the row arrived late
                (its source time is earlier than one already recorded).

Rows are never updated after insert (append-only).
"""

from __future__ import annotations

import json
import sqlite3
from decimal import Decimal
from typing import Callable, Iterable

from .. import AGGREGATION_VERSION, NORMALIZER_VERSION, SCHEMA_VERSION
from ..contracts import Arrival, Normalized, Obs
from ..timeutil import now_us

Normalizer = Callable[[str, int, Iterable[str] | None], Normalized]

KEPT = "('original', 'revision')"


class Recorder:
    def __init__(self, conn: sqlite3.Connection, recording_id: int, normalizer: Normalizer,
                 subscribed: Iterable[str] | None):
        self.conn = conn
        self.recording_id = recording_id
        self.normalizer = normalizer
        self.subscribed = set(subscribed) if subscribed is not None else None

    # ------------------------------------------------------------------ write
    def normalize(self, arrival: Arrival) -> Normalized:
        return self.normalizer(arrival.raw_frame, arrival.receipt_time_us, self.subscribed)

    def record(self, arrival: Arrival, norm: Normalized | None = None) -> Obs:
        if norm is None:
            norm = self.normalize(arrival)
        conn = self.conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            cls = self._classify(norm)
            recorded_at = now_us()
            cur = conn.execute(
                """INSERT INTO observations (
                       recording_id, connection_id, provider, symbol, provider_event_id, provider_seq,
                       corrects_event_id, source_time_ms, receipt_time_us, recorded_at_us, price, price_raw,
                       cumulative_volume, market_hours, validity, invalid_reason, classification,
                       duplicate_of, supersedes, revision, classification_note, same_time_distinct,
                       arrived_late, late_by_ms, payload_key, payload_b64, payload_json, raw_frame)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    self.recording_id, arrival.connection_id, norm.provider, norm.symbol,
                    norm.provider_event_id, norm.provider_seq, norm.corrects_event_id,
                    norm.source_time_ms, arrival.receipt_time_us, recorded_at, norm.price, norm.price_raw,
                    norm.cumulative_volume, norm.market_hours, cls["validity"], norm.invalid_reason,
                    cls["classification"], cls.get("duplicate_of"), cls.get("supersedes"),
                    cls.get("revision", 0), cls.get("note"), int(cls.get("same_time_distinct", False)),
                    int(cls.get("arrived_late", False)), cls.get("late_by_ms"), norm.payload_key,
                    norm.payload_b64,
                    json.dumps(norm.payload, sort_keys=True) if norm.payload is not None else None,
                    arrival.raw_frame if norm.payload is None else None,
                ),
            )
            obs_id = cur.lastrowid
            conn.execute("COMMIT")
        except BaseException:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        return Obs(
            obs_id=obs_id,
            recording_id=self.recording_id,
            connection_id=arrival.connection_id,
            provider=norm.provider,
            symbol=norm.symbol,
            source_time_ms=norm.source_time_ms,
            receipt_time_us=arrival.receipt_time_us,
            price=Decimal(norm.price) if norm.price is not None else None,
            cumulative_volume=norm.cumulative_volume,
            market_hours=norm.market_hours,
            validity=cls["validity"],
            invalid_reason=norm.invalid_reason,
            classification=cls["classification"],
            duplicate_of=cls.get("duplicate_of"),
            supersedes=cls.get("supersedes"),
            revision=cls.get("revision", 0),
            same_time_distinct=bool(cls.get("same_time_distinct", False)),
            arrived_late=bool(cls.get("arrived_late", False)),
            late_by_ms=cls.get("late_by_ms"),
            provider_event_id=norm.provider_event_id,
        )

    # --------------------------------------------------------------- classify
    def _classify(self, norm: Normalized) -> dict:
        conn = self.conn
        if norm.invalid_reason is not None:
            return {"validity": "invalid", "classification": "quarantined", "note": norm.invalid_reason}

        row = conn.execute(
            f"""SELECT obs_id, receipt_time_us FROM observations
                WHERE provider = ? AND symbol = ? AND payload_key = ? AND classification IN {KEPT}
                ORDER BY obs_id LIMIT 1""",
            (norm.provider, norm.symbol, norm.payload_key),
        ).fetchone()
        if row is not None:
            return {
                "validity": "valid",
                "classification": "exact_repeat",
                "duplicate_of": row["obs_id"],
                "note": f"decoded payload identical in every field to obs {row['obs_id']}",
            }

        result: dict = {"validity": "valid", "classification": "original"}
        prior = None
        if norm.provider_event_id is not None:
            prior = conn.execute(
                f"""SELECT obs_id, revision FROM observations
                    WHERE provider = ? AND symbol = ? AND classification IN {KEPT}
                      AND (provider_event_id = ? OR corrects_event_id = ?)
                    ORDER BY obs_id DESC LIMIT 1""",
                (norm.provider, norm.symbol, norm.provider_event_id, norm.provider_event_id),
            ).fetchone()
            if prior is not None:
                result.update(classification="revision", supersedes=prior["obs_id"],
                              revision=prior["revision"] + 1,
                              note="provider event id reused with a changed payload")
        if prior is None and norm.corrects_event_id is not None:
            prior = conn.execute(
                f"""SELECT obs_id, revision FROM observations
                    WHERE provider = ? AND symbol = ? AND classification IN {KEPT}
                      AND (provider_event_id = ? OR corrects_event_id = ?)
                    ORDER BY obs_id DESC LIMIT 1""",
                (norm.provider, norm.symbol, norm.corrects_event_id, norm.corrects_event_id),
            ).fetchone()
            if prior is not None:
                result.update(classification="revision", supersedes=prior["obs_id"],
                              revision=prior["revision"] + 1,
                              note=f"provider correction of event {norm.corrects_event_id}")
            else:
                result["note"] = f"correction references unknown event {norm.corrects_event_id}; kept as original"

        same = conn.execute(
            f"""SELECT obs_id FROM observations
                WHERE provider = ? AND symbol = ? AND source_time_ms = ? AND classification IN {KEPT}
                LIMIT 1""",
            (norm.provider, norm.symbol, norm.source_time_ms),
        ).fetchone()
        if same is not None:
            result["same_time_distinct"] = True
            if "note" not in result:
                result["note"] = (f"shares source time with obs {same['obs_id']} but differs in at least one "
                                  "field; kept as a distinct observation")

        max_row = conn.execute(
            f"""SELECT MAX(source_time_ms) FROM observations
                WHERE provider = ? AND symbol = ? AND classification IN {KEPT}""",
            (norm.provider, norm.symbol),
        ).fetchone()
        max_t = max_row[0] if max_row is not None else None
        if max_t is not None and norm.source_time_ms < max_t:
            result["arrived_late"] = True
            result["late_by_ms"] = max_t - norm.source_time_ms
        return result


class Store:
    """Writer-side helpers for recordings, connections and feed events."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def close_dangling(self, at_us: int) -> dict:
        """Close rows a previous process left open (killed or crashed before its shutdown ran).

        The close time is the last receipt seen on that connection/recording (or its open time), which is an
        estimate; the reason text says so. Without this, replay would treat a dead connection as still open.
        """
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            conns = self.conn.execute(
                """UPDATE connections SET
                       closed_at_us = COALESCE((SELECT MAX(o.receipt_time_us) FROM observations o
                                                WHERE o.connection_id = connections.connection_id),
                                               opened_at_us, started_at_us),
                       close_reason = 'not closed by its process (stopped abruptly); close time estimated as last receipt'
                   WHERE closed_at_us IS NULL""").rowcount
            recs = self.conn.execute(
                """UPDATE recordings SET
                       ended_at_us = COALESCE((SELECT MAX(o.receipt_time_us) FROM observations o
                                               WHERE o.recording_id = recordings.recording_id), started_at_us),
                       note = TRIM(COALESCE(note, '') || ' ended abruptly; end time estimated as last receipt')
                   WHERE ended_at_us IS NULL""").rowcount
            if conns or recs:
                self.conn.execute(
                    "INSERT INTO feed_events (recording_id, at_us, kind, detail_json, induced) VALUES (NULL, ?, ?, ?, 0)",
                    (at_us, "previous_run_reconciled",
                     json.dumps({"connections_closed": conns, "recordings_ended": recs}, sort_keys=True)))
            self.conn.execute("COMMIT")
        except BaseException:
            try:
                self.conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        return {"connections_closed": conns, "recordings_ended": recs}

    def _tx(self, sql: str, params: tuple) -> int:
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            cur = self.conn.execute(sql, params)
            self.conn.execute("COMMIT")
            return cur.lastrowid
        except BaseException:
            try:
                self.conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise

    def start_recording(self, provider: str, provenance: str, symbols: Iterable[str], client_library: str,
                        config: dict, note: str | None = None, started_at_us: int | None = None) -> int:
        return self._tx(
            """INSERT INTO recordings (provider, provenance, symbols_json, started_at_us, schema_version,
                   normalizer_version, aggregation_version, client_library, config_json, note)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (provider, provenance, json.dumps(list(symbols)), started_at_us or now_us(), SCHEMA_VERSION,
             NORMALIZER_VERSION, AGGREGATION_VERSION, client_library, json.dumps(config, sort_keys=True), note),
        )

    def end_recording(self, recording_id: int, at_us: int | None = None) -> None:
        self._tx("UPDATE recordings SET ended_at_us = ? WHERE recording_id = ?", (at_us or now_us(), recording_id))

    def connection_attempt(self, recording_id: int, attempt: int, url: str, induced: bool,
                           at_us: int | None = None) -> int:
        return self._tx(
            "INSERT INTO connections (recording_id, attempt, url, induced, started_at_us) VALUES (?,?,?,?,?)",
            (recording_id, attempt, url, int(induced), at_us or now_us()),
        )

    def connection_opened(self, connection_id: int, at_us: int) -> None:
        self._tx("UPDATE connections SET opened_at_us = ? WHERE connection_id = ?", (at_us, connection_id))

    def connection_closed(self, connection_id: int, at_us: int, reason: str) -> None:
        self._tx("UPDATE connections SET closed_at_us = ?, close_reason = ? WHERE connection_id = ?",
                 (at_us, reason[:500], connection_id))

    def feed_event(self, recording_id: int | None, kind: str, *, at_us: int | None = None,
                   connection_id: int | None = None, symbol: str | None = None,
                   detail: dict | None = None, induced: bool = False) -> int:
        return self._tx(
            """INSERT INTO feed_events (recording_id, connection_id, at_us, kind, symbol, detail_json, induced)
               VALUES (?,?,?,?,?,?,?)""",
            (recording_id, connection_id, at_us or now_us(), kind, symbol,
             json.dumps(detail or {}, sort_keys=True), int(induced)),
        )
