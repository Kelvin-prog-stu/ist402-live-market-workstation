"""Queries over a SymbolBook shared by live, replay and the REST API."""

from __future__ import annotations

from datetime import datetime, time, timedelta

from ..calendars import NY, local_date
from ..contracts import Obs
from ..instruments import Instrument
from ..storage.queries import CANDLE_SQL
from ..timeutil import MINUTE_MS, UTC, ms_to_iso, us_to_iso
from .book import Candle, SymbolBook
from .rollup import bucket_for, combine, rollup


def candles_for(book: SymbolBook, timeframe: str, policy: str, from_ms: int | None = None,
                to_ms: int | None = None, limit: int | None = None) -> list[Candle]:
    cal = book.instrument.calendar_id
    if timeframe != "1m" and from_ms is not None:
        b = bucket_for(from_ms, timeframe, cal, policy)
        if b is not None:
            from_ms = b[0]  # include the whole first bucket
    out = rollup(book.candles(policy, from_ms, to_ms), timeframe, cal, policy)
    if limit is not None and len(out) > limit:
        out = out[-limit:]
    return out


def candle_at(book: SymbolBook, timeframe: str, policy: str, start_ms: int) -> Candle | None:
    if timeframe == "1m":
        return book.minute_candle(start_ms, policy)
    b = bucket_for(start_ms, timeframe, book.instrument.calendar_id, policy)
    if b is None:
        return None
    bs, be, window = b
    cs = book.candles(policy, bs, be)
    return combine(cs, timeframe, bs, be, window) if cs else None


def bucket_starts(book: SymbolBook, minutes, timeframe: str, policy: str) -> list[tuple[int, int]]:
    """(start, end) of every candle at ``timeframe`` that contains one of ``minutes``."""
    if timeframe == "1m":
        return sorted((m, m + MINUTE_MS) for m in minutes)
    cal = book.instrument.calendar_id
    out = set()
    for m in minutes:
        b = bucket_for(m, timeframe, cal, policy)
        if b is not None:
            out.add((b[0], b[1]))
    return sorted(out)


def changed_candles(book: SymbolBook, minutes, timeframe: str, policy: str) -> tuple[list[Candle], list[int]]:
    """Current candles for the buckets touched by ``minutes``; starts that vanished are listed separately."""
    candles, removed = [], []
    for start, _end in bucket_starts(book, minutes, timeframe, policy):
        c = candle_at(book, timeframe, policy, start)
        if c is None:
            removed.append(start)  # outside the session, or every member was superseded
        else:
            candles.append(c)
    return candles, removed


class CoverageIndex:
    """Upstream connection intervals (receipt clock) used for candle coverage.

    Coverage compares source-time candle intervals with receipt-time connection
    intervals; with ~1-3 s observed receipt lag this is approximate at edges.
    """

    def __init__(self):
        self.intervals: list[list] = []  # [open_us, close_us | None]

    def load(self, rows) -> None:
        for r in rows:
            if r.get("opened_at_us"):
                self.intervals.append([r["opened_at_us"], r.get("closed_at_us")])
        self.intervals.sort(key=lambda iv: iv[0])

    def opened(self, at_us: int) -> None:
        self.intervals.append([at_us, None])

    def closed(self, at_us: int) -> None:
        for iv in reversed(self.intervals):
            if iv[1] is None:
                iv[1] = at_us
                return

    def ratio(self, start_ms: int, end_ms: int, clock_us: int) -> float | None:
        s = start_ms * 1000
        e = min(end_ms * 1000, clock_us)
        if e <= s or not self.intervals:
            return None if e <= s else 0.0
        covered = 0
        for open_us, close_us in self.intervals:
            if open_us > clock_us:
                continue
            c = clock_us if close_us is None or close_us > clock_us else close_us
            lo, hi = max(s, open_us), min(e, c)
            if hi > lo:
                covered += hi - lo
        return round(min(1.0, covered / (e - s)), 4)

    def gaps(self, start_ms: int, end_ms: int, clock_us: int) -> list[dict]:
        s, e = start_ms * 1000, min(end_ms * 1000, clock_us)
        if e <= s:
            return []
        spans = sorted(([max(s, o), min(e, clock_us if c is None or c > clock_us else c)]
                        for o, c in self.intervals if o <= clock_us), key=lambda x: x[0])
        out, cur = [], s
        for lo, hi in spans:
            if hi <= lo:
                continue
            if lo > cur:
                out.append({"from_utc": us_to_iso(cur), "to_utc": us_to_iso(lo), "seconds": round((lo - cur) / 1e6, 1)})
            cur = max(cur, hi)
        if cur < e:
            out.append({"from_utc": us_to_iso(cur), "to_utc": us_to_iso(e), "seconds": round((e - cur) / 1e6, 1)})
        return out


def counter_day_bounds(instrument: Instrument, ms: int) -> tuple[int, int]:
    """[start, end) in ms of the trading-day counter session that contains ``ms``."""
    tz = NY if instrument.calendar_id == "XNYS" else UTC
    day = local_date(ms, tz)
    start = datetime.combine(day, time(0, 0), tz)
    end = datetime.combine(day + timedelta(days=1), time(0, 0), tz)
    return int(start.timestamp() * 1000), int(end.timestamp() * 1000)


def candle_history(instrument: Instrument, records: list[Obs], timeframe: str, policy: str,
                   start_ms: int, end_ms: int, limit: int = 400) -> list[dict]:
    """Every change to the candle's values, in the order the causing rows arrived."""
    book = SymbolBook(instrument)
    versions: list[dict] = []
    last_sig = None
    for obs in sorted(records, key=lambda o: o.obs_id):
        changed = book.add(obs)
        if not changed:
            continue
        if not any(start_ms <= m < end_ms for m in changed):
            continue
        c = candle_at(book, timeframe, policy, start_ms)
        sig = None if c is None else (c.open, c.high, c.low, c.close, c.volume, c.volume_status)
        if sig == last_sig:
            continue
        last_sig = sig
        in_bucket = obs.source_time_ms is not None and start_ms <= obs.source_time_ms < end_ms
        if obs.classification == "revision":
            cause = "correction"
        elif in_bucket and obs.arrived_late:
            cause = "late arrival"
        elif in_bucket:
            cause = "update in interval"
        else:
            cause = "baseline change (running volume before the interval)"
        versions.append({
            "after_obs_id": obs.obs_id,
            "receipt_utc": us_to_iso(obs.receipt_time_us),
            "source_utc": ms_to_iso(obs.source_time_ms),
            "after_completion": obs.receipt_time_us // 1000 >= end_ms,
            "cause": cause,
            "values": None if c is None else {
                "open": float(c.open), "high": float(c.high), "low": float(c.low), "close": float(c.close),
                "volume": c.volume, "volume_status": c.volume_status, "observation_count": c.observation_count,
            },
        })
    if len(versions) > limit:
        # Keep every post-completion revision; trim the middle of the forming updates.
        keep = set(range(50)) | set(range(len(versions) - 50, len(versions)))
        keep |= {i for i, v in enumerate(versions) if v["after_completion"]}
        trimmed = [v for i, v in enumerate(versions) if i in keep]
        trimmed.insert(50, {"truncated": len(versions) - len(trimmed)})
        versions = trimmed
    return versions


def inspect_candle(instrument: Instrument, records: list[Obs], timeframe: str, policy: str, start_ms: int,
                   clock_us: int, coverage: CoverageIndex | None, cursor: int | None,
                   mode: str, member_limit: int = 600) -> dict | None:
    """Everything the inspector drawer shows for one candle, as known at ``cursor``."""
    book = SymbolBook(instrument)
    for obs in sorted(records, key=lambda o: o.obs_id):
        book.add(obs)
    candle = candle_at(book, timeframe, policy, start_ms)
    if candle is None:
        return None
    clock_ms = clock_us // 1000
    minutes = [m for m in book.minutes if candle.start_ms <= m < candle.end_ms]
    members, excluded = [], []
    for m in minutes:
        members.extend(book.minute_members(m))
        excluded.extend(book.excluded_in_minute(m))
    members.sort(key=lambda o: o.sort_key)
    one_minute = []
    if timeframe != "1m":
        for m in minutes:
            c1 = book.minute_candle(m, policy)
            if c1 is not None:
                one_minute.append(c1.to_json(clock_ms, coverage.ratio(c1.start_ms, c1.end_ms, clock_us)
                                             if coverage else None, detail=False))
    history = candle_history(instrument, records, timeframe, policy, candle.start_ms, candle.end_ms)
    role = {candle.open_obs_id: "open", candle.close_obs_id: "close"}
    for oid, label in ((candle.high_obs_id, "high"), (candle.low_obs_id, "low")):
        role[oid] = (role[oid] + "+" + label) if oid in role else label
    member_rows = []
    for o in members[:member_limit]:
        row = o.brief()
        row["role"] = role.get(o.obs_id)
        row["source_utc"] = ms_to_iso(o.source_time_ms)
        row["receipt_utc"] = us_to_iso(o.receipt_time_us)
        member_rows.append(row)
    excluded_rows = []
    for o, reason in excluded[:member_limit]:
        row = o.brief()
        row["reason"] = reason
        row["source_utc"] = ms_to_iso(o.source_time_ms)
        row["receipt_utc"] = us_to_iso(o.receipt_time_us)
        excluded_rows.append(row)
    return {
        "mode": mode,
        "cursor": cursor if cursor is not None else book.cursor,
        "clock_utc": us_to_iso(clock_us),
        "candle": candle.to_json(clock_ms, coverage.ratio(candle.start_ms, candle.end_ms, clock_us)
                                 if coverage else None),
        "interval": {"start_utc": ms_to_iso(candle.start_ms), "end_utc": ms_to_iso(candle.end_ms),
                     "rule": "[start, end) by provider source time"},
        "members": member_rows,
        "members_total": len(members),
        "excluded": excluded_rows,
        "one_minute": one_minute,
        "history": history,
        "coverage_gaps": coverage.gaps(candle.start_ms, candle.end_ms, clock_us) if coverage else [],
        "sql": {
            "query": CANDLE_SQL,
            "params": {"symbol": instrument.symbol, "start_ms": candle.start_ms, "end_ms": candle.end_ms,
                       "cursor": cursor if cursor is not None else book.cursor},
            "note": "Rows with classification exact_repeat, validity invalid, or superseded by a later revision "
                    "are excluded from the candle; the rest are ordered by (source_time_ms, obs_id).",
        },
    }
