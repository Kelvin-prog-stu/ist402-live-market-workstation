"""Replay a recorded session through the live aggregation code.

Rules
  * Rows are released in recorded ingestion order (obs_id) when the replay
    clock reaches their original receipt time. A late arrival or correction is
    therefore applied at the moment it originally arrived, while source time
    still decides which candle it belongs to.
  * One replay clock (receipt-time coordinates, UTC microseconds) drives candle
    completion, freshness ages and the replayed feed status.
  * Before the selected start the session "pre-rolls": every row of the same
    trading day received earlier is applied instantly, so the running-volume
    baseline and earlier candles are what the application knew at that time.
  * Seeking backwards rebuilds from the pre-roll; seeking forwards applies rows
    up to the target. The recording is opened with PRAGMA query_only=ON and
    replayed rows are never written anywhere.
"""

from __future__ import annotations

from datetime import datetime, time
from pathlib import Path

from ..aggregation.book import SymbolBook
from ..aggregation.views import CoverageIndex
from ..calendars import NY, local_date
from ..config import Thresholds
from ..contracts import Obs
from ..instruments import Instrument
from ..storage.db import connect
from ..storage.queries import connections_between, feed_events, load_arrivals_for_replay, recording_config
from ..timeutil import UTC, ms_to_iso, us_to_iso


class EmptyReplay(ValueError):
    pass


def day_start_us(instrument: Instrument, at_us: int) -> int:
    tz = NY if instrument.calendar_id == "XNYS" else UTC
    day = local_date(at_us // 1000, tz)
    return int(datetime.combine(day, time(0, 0), tz).timestamp() * 1_000_000)


class ReplaySession:
    SPEEDS = (0.5, 1, 2, 5, 10, 30, 60)

    def __init__(self, db_path: Path, instrument: Instrument, from_us: int, to_us: int, speed: float = 1.0,
                 default_thresholds: Thresholds | None = None):
        if to_us <= from_us:
            raise ValueError("replay range must end after it starts")
        self.instrument = instrument
        self.symbol = instrument.symbol
        self.from_us = from_us
        self.to_us = to_us
        self.speed = speed if speed in self.SPEEDS else 1.0
        self.preroll_from_us = day_start_us(instrument, from_us)
        conn = connect(db_path, readonly=True)
        try:
            self.arrivals: list[Obs] = load_arrivals_for_replay(conn, self.symbol, self.preroll_from_us, to_us)
            self.connections = connections_between(conn, self.preroll_from_us, to_us)
            self.events = list(reversed(feed_events(conn, limit=500, since_us=self.preroll_from_us, upto_us=to_us)))
            rec_ids = sorted({a.recording_id for a in self.arrivals})
            self.recordings = [recording_config(conn, r) for r in rec_ids]
        finally:
            conn.close()
        in_range = [a for a in self.arrivals if a.receipt_time_us >= from_us]
        if not in_range:
            raise EmptyReplay(f"no recorded observations for {self.symbol} received between "
                              f"{us_to_iso(from_us)} and {us_to_iso(to_us)}")
        self.thresholds = self._thresholds(default_thresholds or Thresholds())
        self.coverage = CoverageIndex()
        self.coverage.load(self.connections)
        self.playing = False
        self.done = False
        self._rebuild(from_us)

    def _thresholds(self, fallback: Thresholds) -> Thresholds:
        for rec in self.recordings:
            th = (rec or {}).get("config", {}).get("thresholds")
            if th:
                return Thresholds(**{k: th[k] for k in Thresholds.__dataclass_fields__ if k in th})
        return fallback

    # --------------------------------------------------------------- clock
    def _rebuild(self, target_us: int) -> None:
        self.book = SymbolBook(self.instrument)
        self.idx = 0
        self.clock_us = self.preroll_from_us
        self.advance_to(target_us)

    def advance_to(self, target_us: int) -> set[int]:
        target_us = min(max(target_us, self.preroll_from_us), self.to_us)
        changed: set[int] = set()
        while self.idx < len(self.arrivals) and self.arrivals[self.idx].receipt_time_us <= target_us:
            changed |= self.book.add(self.arrivals[self.idx])
            self.idx += 1
        self.clock_us = target_us
        if self.clock_us >= self.to_us:
            self.done = True
            self.playing = False
        return changed

    def step(self) -> set[int]:
        if self.idx >= len(self.arrivals):
            self.done = True
            self.playing = False
            return set()
        return self.advance_to(self.arrivals[self.idx].receipt_time_us)

    def seek(self, target_us: int) -> bool:
        """Returns True when the book was rebuilt (the client needs a fresh snapshot)."""
        target_us = min(max(target_us, self.from_us), self.to_us)
        self.done = False
        if target_us < self.clock_us:
            self._rebuild(target_us)
            return True
        self.advance_to(target_us)
        return True

    @property
    def cursor(self) -> int:
        return self.arrivals[self.idx - 1].obs_id if self.idx else 0

    @property
    def last_arrival(self) -> Obs | None:
        for a in reversed(self.arrivals[: self.idx]):
            if a.validity == "valid" and a.classification != "exact_repeat":
                return a
        return None

    # -------------------------------------------------------------- status
    def feed_status(self) -> dict:
        """The upstream state the live app showed at the replay clock, rebuilt from recorded rows."""
        clock = self.clock_us
        th = self.thresholds
        active = None
        last_close = None
        any_open_before = False
        for c in self.connections:
            o = c.get("opened_at_us")
            cl = c.get("closed_at_us")
            if o is not None and o <= clock:
                any_open_before = True
                if cl is None or cl > clock:
                    active = c
                elif last_close is None or cl > last_close:
                    last_close = cl
        last = self.last_arrival
        receipt_age_ms = (clock - last.receipt_time_us) // 1000 if last else None
        source_age_ms = (clock // 1000 - last.source_time_ms) if last and last.source_time_ms else None
        if active is not None:
            ref = last.receipt_time_us if last and last.receipt_time_us >= active["opened_at_us"] else active["opened_at_us"]
            age_s = (clock - ref) / 1e6
            state = "receiving" if age_s < th.quiet_after_s else ("quiet" if age_s < th.stale_after_s else "stale")
        elif last_close is not None:
            down_s = (clock - last_close) / 1e6
            state = "unavailable" if down_s >= th.unavailable_after_s else "reconnecting"
        else:
            state = "connecting" if not any_open_before else "unknown"
        return {
            "state": state,
            "connection_id": active["connection_id"] if active else None,
            "receipt_age_ms": receipt_age_ms,
            "source_age_ms": source_age_ms,
            "last_receipt_us": last.receipt_time_us if last else None,
            "last_source_ms": last.source_time_ms if last else None,
            "induced": self._induced_outage_active(clock),
        }

    def _induced_outage_active(self, clock: int) -> bool:
        active = False
        for e in self.events:  # oldest first
            if e["at_us"] > clock:
                break
            if e["kind"] == "induced_outage_started":
                active = True
            elif e["kind"] == "induced_outage_ended":
                active = False
        return active

    def events_until_clock(self, limit: int = 50) -> list[dict]:
        return [e for e in self.events if e["at_us"] <= self.clock_us][-limit:]

    def state(self) -> dict:
        released = self.idx
        total = len(self.arrivals)
        next_us = self.arrivals[self.idx].receipt_time_us if self.idx < total else None
        recording = self.recordings[0] if self.recordings else None
        return {
            "symbol": self.symbol,
            "clock_us": self.clock_us,
            "clock_utc": us_to_iso(self.clock_us),
            "from_us": self.from_us,
            "to_us": self.to_us,
            "preroll_from_utc": us_to_iso(self.preroll_from_us),
            "playing": self.playing,
            "done": self.done,
            "speed": self.speed,
            "cursor": self.cursor,
            "released": released,
            "total": total,
            "next_arrival_us": next_us,
            "last_arrival": self.last_arrival.brief() if self.last_arrival else None,
            "feed": self.feed_status(),
            "recording": None if recording is None else {
                "recording_id": recording["recording_id"],
                "provider": recording["provider"],
                "provenance": recording["provenance"],
                "started_at_utc": us_to_iso(recording["started_at_us"]),
                "aggregation_version": recording["aggregation_version"],
                "normalizer_version": recording["normalizer_version"],
                "client_library": recording["client_library"],
            },
            "recording_date_ny": local_date(self.from_us // 1000, NY).isoformat(),
            "first_source_utc": ms_to_iso(next((a.source_time_ms for a in self.arrivals if a.source_time_ms), None)),
        }


def suggest_ranges(db_path: Path, symbol: str, limit: int = 5) -> list[dict]:
    """Recorded receipt-time ranges for ``symbol`` (for the empty-replay message)."""
    conn = connect(db_path, readonly=True)
    try:
        rows = conn.execute(
            """SELECT recording_id, MIN(receipt_time_us) AS a, MAX(receipt_time_us) AS b, COUNT(*) AS n
               FROM observations WHERE symbol = ? GROUP BY recording_id ORDER BY recording_id DESC LIMIT ?""",
            (symbol, limit)).fetchall()
    finally:
        conn.close()
    return [{"recording_id": r["recording_id"], "from_us": r["a"], "to_us": r["b"], "count": r["n"],
             "from_utc": us_to_iso(r["a"]), "to_utc": us_to_iso(r["b"])} for r in rows]
