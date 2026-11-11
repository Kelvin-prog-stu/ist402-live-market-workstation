"""Larger candles derived from one-minute candles on request.

Grouping (course prompt 7A): intraday buckets are aligned to the session open
(09:30 ET for the regular session, local midnight for the "all" policy) and
clipped at the session close, so the last regular-session hour is 15:30-16:00
and an early-close day ends at 13:00. A daily candle is one whole session,
timestamped at its open in UTC. Minutes of one session always stay together.

Values: first open, highest high, lowest low, last close, sum of minute volumes.
Volume quality: "reported" when every minute came with a provider volume
(CSV), "derived" when every minute's volume is known, "partial" when some are
unknown (the sum is then a lower bound), "unknown" when none are known.
Coverage (minutes with data / minutes in the bucket) and completion are kept
in ``meta``, outside the six course fields.
"""

from __future__ import annotations

from .. import AGGREGATION_VERSION  # noqa: F401  (documented version of these rules)
from ..calendars import session_for
from ..timeutil import MINUTE_MS
from .book import Candle

TIMEFRAMES_MS = {"1m": 60_000, "5m": 300_000, "15m": 900_000, "1h": 3_600_000}
SUPPORTED_TIMEFRAMES = ("1m", "5m", "15m", "1h", "1d")


def bucket_for(start_ms: int, timeframe: str, calendar_id: str, policy: str):
    window = session_for(start_ms, calendar_id, policy)
    if window is None:
        return None
    if timeframe == "1d":
        return window.open_ms, window.close_ms, window
    tf = TIMEFRAMES_MS[timeframe]
    bucket_start = window.open_ms + ((start_ms - window.open_ms) // tf) * tf
    return bucket_start, min(bucket_start + tf, window.close_ms), window


def rollup(candles_1m: list[Candle], timeframe: str, calendar_id: str, policy: str) -> list[Candle]:
    if timeframe not in SUPPORTED_TIMEFRAMES:
        raise ValueError(f"unsupported timeframe {timeframe!r}; use one of {SUPPORTED_TIMEFRAMES}")
    if timeframe == "1m":
        return list(candles_1m)
    groups: dict[tuple[int, int], tuple] = {}
    for c in sorted(candles_1m, key=lambda c: c.start_ms):
        b = bucket_for(c.start_ms, timeframe, calendar_id, policy)
        if b is None:
            continue
        key = (b[0], b[1])
        if key not in groups:
            groups[key] = (b[2], [])
        groups[key][1].append(c)
    return [combine(cs, timeframe, start, end, window) for (start, end), (window, cs) in groups.items()]


def combine(cs: list[Candle], timeframe: str, start: int, end: int, window) -> Candle:
    high_c = max(cs, key=lambda c: c.high)
    low_c = min(cs, key=lambda c: c.low)
    statuses = {c.volume_status for c in cs}
    known = [c.volume for c in cs if c.volume is not None]
    if len(known) == len(cs):
        status = "reported" if statuses == {"reported"} else "derived"
        volume = sum(known)
    elif known:
        status = "partial"
        volume = sum(known)
    else:
        status = "unknown"
        volume = None
    flags: list[str] = []
    for c in cs:
        for f in c.flags:
            if f not in flags:
                flags.append(f)
    provenances = {c.provenance for c in cs}
    unknown_minutes = [c.start_ms for c in cs if c.volume is None]
    return Candle(
        symbol=cs[0].symbol,
        timeframe=timeframe,
        start_ms=start,
        end_ms=end,
        open=cs[0].open,
        high=high_c.high,
        low=low_c.low,
        close=cs[-1].close,
        volume=volume,
        volume_status=status,
        observation_count=sum(c.observation_count for c in cs),
        provenance=provenances.pop() if len(provenances) == 1 else "mixed",
        session={"label": window.label, "policy": window.policy, "verified": window.verified, "note": window.note},
        open_obs_id=cs[0].open_obs_id,
        high_obs_id=high_c.high_obs_id,
        low_obs_id=low_c.low_obs_id,
        close_obs_id=cs[-1].close_obs_id,
        first_source_ms=cs[0].first_source_ms,
        last_source_ms=cs[-1].last_source_ms,
        last_receipt_us=max((c.last_receipt_us or 0) for c in cs) or None,
        volume_detail={"status": status, "minutes_with_unknown_volume": unknown_minutes,
                       "note": "sum of one-minute volumes" + (" (lower bound)" if status == "partial" else "")},
        flags=flags,
        revision=sum(c.revision for c in cs),
        late_revision=sum(c.late_revision for c in cs),
        minutes_with_data=len(cs),
        minutes_expected=(end - start) // MINUTE_MS,
        constituents=[c.start_ms for c in cs],
    )
