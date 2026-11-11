"""One-minute candles from stored observations.

The same ``SymbolBook`` class serves live updates, replay and history, so the
three cannot disagree (AGGREGATION_VERSION in app/__init__.py names the rules).

Membership and order
  * Intervals are half-open [start, start + 60 s) in UTC, keyed by source time.
  * Eligible = valid, not an exact repeat, not superseded by a revision.
  * Order within a minute: (source_time_ms, obs_id). obs_id is receipt order,
    so equal source times keep the order the messages arrived in.
  * open = first, high = max, low = min, close = last eligible price.

Volume (instrument.volume_semantics == "cumulative_session")
  The provider sends a running session total (Yahoo ``day_volume``). For a
  minute m in one counter session (New York trading date):
      P(m)   = highest running total among eligible updates before m
      V(m)   = highest running total among updates in m  -  P(m)
  so V(m) is "shares the provider reported between the last update before the
  minute and the last update in it". Consequences, all surfaced in the API:
  * ``straddle``: the first update in m reports shares traded since the last
    update before m; that gap crosses the boundary, so those shares may belong
    partly to the previous minute.
  * ``gap_allocated``: if no update arrived in the previous minute(s), their
    shares land in the next minute that has one.
  * no update before m in the counter session -> baseline unknown -> volume
    unknown (``lower_bound`` keeps the part we can see).
  * running total drops -> ``counter_regression`` -> volume unknown, re-baseline.
  * minute without any running-total field -> volume unknown (never zero).
  Repeats cannot double count: they are excluded, and a repeated running total
  would add nothing to a difference of totals anyway.

Completion is clock-relative and computed at read time: complete iff
clock >= end. A complete candle can still change when a late or corrected
observation arrives; ``revision`` counts such post-completion value changes,
judged by the receipt time of the arrival that caused them.
"""

from __future__ import annotations

from bisect import bisect_left, insort
from dataclasses import dataclass, field
from decimal import Decimal

from .. import AGGREGATION_VERSION
from ..calendars import counter_session_key, session_for
from ..contracts import Obs
from ..instruments import Instrument
from ..timeutil import MINUTE_MS, floor_minute, iso_minute, ms_to_iso, us_to_iso

PROVENANCE_STREAM = "yahoo_stream_aggregated"


@dataclass(frozen=True)
class VolumeResult:
    volume: int | None
    status: str  # derived | unknown | reported
    reason: str | None = None
    baseline_cum: int | None = None
    baseline_obs_id: int | None = None
    baseline_time_ms: int | None = None
    end_cum: int | None = None
    end_obs_id: int | None = None
    first_cum: int | None = None
    straddle: int | None = None
    lower_bound: int | None = None
    gap_allocated: bool = False
    counter_regression: bool = False

    def to_dict(self) -> dict:
        return {
            "volume": self.volume,
            "status": self.status,
            "reason": self.reason,
            "baseline_cum": self.baseline_cum,
            "baseline_obs_id": self.baseline_obs_id,
            "baseline_time_utc": ms_to_iso(self.baseline_time_ms),
            "end_cum": self.end_cum,
            "end_obs_id": self.end_obs_id,
            "first_cum_in_minute": self.first_cum,
            "straddle_shares": self.straddle,
            "lower_bound": self.lower_bound,
            "gap_allocated": self.gap_allocated,
            "counter_regression": self.counter_regression,
        }


@dataclass
class Candle:
    symbol: str
    timeframe: str
    start_ms: int
    end_ms: int
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int | None
    volume_status: str
    observation_count: int
    provenance: str
    session: dict
    open_obs_id: int | None = None
    high_obs_id: int | None = None
    low_obs_id: int | None = None
    close_obs_id: int | None = None
    first_source_ms: int | None = None
    last_source_ms: int | None = None
    last_receipt_us: int | None = None
    volume_detail: dict | None = None
    flags: list[str] = field(default_factory=list)
    revision: int = 0  # value changes after the interval ended (any cause)
    late_revision: int = 0  # of those, caused by out-of-order arrivals or provider corrections
    minutes_with_data: int = 1
    minutes_expected: int = 1
    constituents: list[int] = field(default_factory=list)

    def is_complete(self, clock_ms: int) -> bool:
        return clock_ms >= self.end_ms

    def to_json(self, clock_ms: int, coverage: float | None = None, detail: bool = True) -> dict:
        """Course six-field candle plus a ``meta`` object for everything else."""
        complete = self.is_complete(clock_ms)
        if not detail:
            return {
                "timestamp": iso_minute(self.start_ms),
                "open": float(self.open),
                "high": float(self.high),
                "low": float(self.low),
                "close": float(self.close),
                "volume": self.volume,
                "meta": {
                    "time": self.start_ms // 1000,
                    "start_ms": self.start_ms,
                    "end_ms": self.end_ms,
                    "complete": complete,
                    "volume_status": self.volume_status,
                    "observation_count": self.observation_count,
                    "revision": self.revision,
                    "late_revision": self.late_revision,
                    "flags": list(self.flags),
                    "minutes_with_data": self.minutes_with_data,
                    "minutes_expected": self.minutes_expected,
                    "connected_ratio": coverage,
                    "provenance": self.provenance,
                },
            }
        return {
            "timestamp": iso_minute(self.start_ms),
            "open": float(self.open),
            "high": float(self.high),
            "low": float(self.low),
            "close": float(self.close),
            "volume": self.volume,
            "meta": {
                "time": self.start_ms // 1000,
                "start_ms": self.start_ms,
                "end_ms": self.end_ms,
                "timeframe": self.timeframe,
                "complete": complete,
                "state": "complete" if complete else "forming",
                "volume_status": self.volume_status,
                "observation_count": self.observation_count,
                "provenance": self.provenance,
                "aggregation_version": AGGREGATION_VERSION,
                "revision": self.revision,
                "late_revision": self.late_revision,
                "flags": list(self.flags),
                "minutes_with_data": self.minutes_with_data,
                "minutes_expected": self.minutes_expected,
                "connected_ratio": coverage,
                "session": self.session,
                "open_obs_id": self.open_obs_id,
                "high_obs_id": self.high_obs_id,
                "low_obs_id": self.low_obs_id,
                "close_obs_id": self.close_obs_id,
                "first_source_utc": ms_to_iso(self.first_source_ms),
                "last_source_utc": ms_to_iso(self.last_source_ms),
                "last_receipt_utc": us_to_iso(self.last_receipt_us),
                "volume_detail": self.volume_detail,
            },
        }


class _Bucket:
    """Eligible observations of one minute, sorted by (source_time_ms, obs_id).

    The summary is updated in O(1) when an item is appended in order (the live
    case) and recomputed in full after an out-of-order insert or a removal.
    """

    __slots__ = ("minute", "items", "price", "vol")

    def __init__(self, minute: int):
        self.minute = minute
        self.items: list[tuple] = []  # (t, obs_id, price, cum, receipt_us)
        self.price: dict | None = None
        self.vol: dict | None = None

    def add(self, item: tuple) -> None:
        if self.items and item[:2] < self.items[-1][:2]:
            insort(self.items, item)
            self.summarize()
            return
        self.items.append(item)
        self._append_summary(item)

    def remove(self, obs_id: int) -> None:
        self.items = [it for it in self.items if it[1] != obs_id]
        self.summarize()

    def _append_summary(self, item: tuple) -> None:
        t, oid, price, cum, receipt = item
        p = self.price
        if p is None:
            self.price = {"open": price, "open_id": oid, "close": price, "close_id": oid,
                          "high": price, "high_id": oid, "low": price, "low_id": oid, "count": 1,
                          "first_t": t, "last_t": t, "last_receipt_us": receipt}
        else:
            p["close"], p["close_id"], p["last_t"] = price, oid, t
            if price > p["high"]:
                p["high"], p["high_id"] = price, oid
            if price < p["low"]:
                p["low"], p["low_id"] = price, oid
            p["count"] += 1
            p["last_receipt_us"] = max(p["last_receipt_us"], receipt)
        if cum is None:
            return
        v = self.vol
        if v is None:
            self.vol = {"count": 1, "first_cum": cum, "first_t": t, "first_id": oid,
                        "last_cum": cum, "last_t": t, "last_id": oid,
                        "max_cum": cum, "max_t": t, "max_id": oid, "min_cum": cum,
                        "regression": False, "group_t": t, "group_max": cum, "max_earlier": None}
            return
        v["count"] += 1
        if t != v["group_t"]:
            prev = v["group_max"]
            v["max_earlier"] = prev if v["max_earlier"] is None else max(v["max_earlier"], prev)
            v["group_t"], v["group_max"] = t, cum
            v["last_cum"], v["last_t"], v["last_id"] = cum, t, oid
        else:
            v["group_max"] = max(v["group_max"], cum)
            if (cum, oid) > (v["last_cum"], v["last_id"]):
                v["last_cum"], v["last_t"], v["last_id"] = cum, t, oid
        if v["max_earlier"] is not None and cum < v["max_earlier"]:
            v["regression"] = True
        if cum >= v["max_cum"]:
            v["max_cum"], v["max_t"], v["max_id"] = cum, t, oid
        v["min_cum"] = min(v["min_cum"], cum)

    def summarize(self) -> None:
        """Full recomputation; equal to applying _append_summary to every item in order."""
        self.price = None
        self.vol = None
        for it in self.items:
            self._append_summary(it)


_INITIAL = (None, None, None)  # (P, P_time_ms, P_obs_id) before the first minute of a counter session


class SymbolBook:
    """Incremental one-minute aggregation for a single symbol."""

    def __init__(self, instrument: Instrument):
        self.instrument = instrument
        self.symbol = instrument.symbol
        self.records: dict[int, Obs] = {}
        self.excluded: dict[int, str] = {}
        self.superseded_by: dict[int, int] = {}
        self.buckets: dict[int, _Bucket] = {}
        self.session_minutes: dict[str, list[int]] = {}
        self.minutes: list[int] = []  # every bucket start, sorted
        self.state_before: dict[int, tuple] = {}
        self.vol_results: dict[int, VolumeResult] = {}
        self.revisions: dict[int, int] = {}
        self.late_revisions: dict[int, int] = {}
        self.cursor = 0
        self.last_obs: Obs | None = None  # latest eligible arrival (by receipt order)
        self.last_source_ms: int | None = None

    # ----------------------------------------------------------- membership
    def _exclusion(self, obs: Obs) -> str | None:
        if obs.validity != "valid":
            return f"invalid: {obs.invalid_reason}"
        if obs.classification == "exact_repeat":
            return f"exact repeat of obs {obs.duplicate_of}"
        if obs.obs_id in self.superseded_by:
            return f"superseded by obs {self.superseded_by[obs.obs_id]}"
        if obs.source_time_ms is None or obs.price is None:
            return "no source time or price"
        return None

    def _key(self, minute: int) -> str:
        return counter_session_key(minute, self.instrument.calendar_id)

    def _insert(self, obs: Obs) -> int:
        minute = floor_minute(obs.source_time_ms)
        bucket = self.buckets.get(minute)
        if bucket is None:
            bucket = self.buckets[minute] = _Bucket(minute)
            insort(self.session_minutes.setdefault(self._key(minute), []), minute)
            insort(self.minutes, minute)
        bucket.add((obs.source_time_ms, obs.obs_id, obs.price, obs.cumulative_volume, obs.receipt_time_us))
        return minute

    def _remove(self, obs: Obs) -> int | None:
        minute = floor_minute(obs.source_time_ms)
        bucket = self.buckets.get(minute)
        if bucket is None:
            return None
        bucket.remove(obs.obs_id)
        if not bucket.items:
            del self.buckets[minute]
            mins = self.session_minutes[self._key(minute)]
            mins.pop(bisect_left(mins, minute))
            self.minutes.pop(bisect_left(self.minutes, minute))
            self.state_before.pop(minute, None)
            self.vol_results.pop(minute, None)
        return minute

    # ------------------------------------------------------------------ add
    def add(self, obs: Obs) -> set[int]:
        """Apply one committed observation. Returns minutes whose candle values changed."""
        if obs.symbol != self.symbol or obs.obs_id in self.records:
            return set()
        self.records[obs.obs_id] = obs
        self.cursor = max(self.cursor, obs.obs_id)

        ops: list[tuple[str, Obs]] = []
        if obs.classification == "revision" and obs.supersedes is not None and obs.validity == "valid":
            self.superseded_by[obs.supersedes] = obs.obs_id
            original = self.records.get(obs.supersedes)
            if original is not None and original.obs_id not in self.excluded:
                self.excluded[original.obs_id] = f"superseded by obs {obs.obs_id}"
                ops.append(("remove", original))
        reason = self._exclusion(obs)
        if reason is not None:
            self.excluded[obs.obs_id] = reason
        else:
            ops.append(("insert", obs))
            if self.last_obs is None or obs.obs_id > self.last_obs.obs_id:
                self.last_obs = obs
            if self.last_source_ms is None or obs.source_time_ms > self.last_source_ms:
                self.last_source_ms = obs.source_time_ms
        if not ops:
            return set()

        touched = {floor_minute(o.source_time_ms) for _, o in ops}
        before = {m: self._signature(m) for m in touched}
        for kind, o in ops:
            if kind == "remove":
                self._remove(o)
            else:
                self._insert(o)
        changed: set[int] = set()
        for key in {self._key(m) for m in touched}:
            changed |= self._walk(key, {m for m in touched if self._key(m) == key}, before)
        for m in touched:
            if self._signature(m) != before.get(m):
                changed.add(m)

        # Post-completion changes, judged by when the causing row arrived. A row can
        # arrive after the minute ended simply because of transport lag (in order);
        # changes caused by out-of-order rows or provider corrections are counted
        # separately because they rewrite data a later observation had superseded.
        arrival_ms = obs.receipt_time_us // 1000
        reordering = obs.arrived_late or obs.classification == "revision"
        for m in changed:
            if m in self.buckets and arrival_ms >= m + MINUTE_MS:
                self.revisions[m] = self.revisions.get(m, 0) + 1
                if reordering:
                    self.late_revisions[m] = self.late_revisions.get(m, 0) + 1
        return changed

    def _signature(self, minute: int):
        bucket = self.buckets.get(minute)
        if bucket is None or bucket.price is None:
            return None
        p = bucket.price
        v = self.vol_results.get(minute)
        return (p["open"], p["high"], p["low"], p["close"], v.volume if v else None, v.status if v else None)

    def _walk(self, key: str, touched: set[int], before: dict) -> set[int]:
        """Recompute volume from the earliest touched minute; stop once the state matches."""
        minutes = self.session_minutes.get(key, [])
        if not minutes:
            return set()
        start_minute = min(touched)
        last_touched = max(touched)
        idx = bisect_left(minutes, start_minute)
        if idx >= len(minutes):
            return set()
        state = _INITIAL if idx == 0 else self._state_after(minutes[idx - 1])
        changed: set[int] = set()
        for m in minutes[idx:]:
            if m > last_touched and self.state_before.get(m) == state:
                break  # incoming state unchanged and nothing touched ahead: later minutes are unchanged
            old_sig = before.get(m, self._signature(m))
            self.state_before[m] = state
            result, state = self._volume_step(m, state)
            self.vol_results[m] = result
            if self._signature(m) != old_sig:
                changed.add(m)
        return changed

    def _state_after(self, minute: int) -> tuple:
        state = self.state_before.get(minute, _INITIAL)
        _, after = self._volume_step(minute, state)
        return after

    def _volume_step(self, minute: int, state: tuple) -> tuple[VolumeResult, tuple]:
        inst = self.instrument
        bucket = self.buckets[minute]
        if inst.volume_semantics != "cumulative_session":
            return VolumeResult(None, "unknown", reason=inst.volume_note), state
        vs = bucket.vol
        P, P_t, P_id = state
        if vs is None:
            return VolumeResult(None, "unknown", reason="no running-volume field in this minute's updates"), state
        if P is None:
            lower = vs["max_cum"] - vs["first_cum"] if vs["count"] >= 2 and not vs["regression"] else None
            result = VolumeResult(
                None, "unknown",
                reason="no earlier running total in this trading day, so the baseline is unknown",
                end_cum=vs["max_cum"], end_obs_id=vs["max_id"], first_cum=vs["first_cum"], lower_bound=lower,
                counter_regression=vs["regression"],
            )
            if vs["regression"]:
                return result, (vs["last_cum"], vs["last_t"], vs["last_id"])
            return result, (vs["max_cum"], vs["max_t"], vs["max_id"])
        if vs["regression"] or vs["min_cum"] < P:
            result = VolumeResult(
                None, "unknown",
                reason=f"running total fell below {P} (reset or provider correction); re-baselined",
                baseline_cum=P, baseline_obs_id=P_id, baseline_time_ms=P_t, end_cum=vs["last_cum"],
                end_obs_id=vs["last_id"], first_cum=vs["first_cum"], counter_regression=True,
            )
            return result, (vs["last_cum"], vs["last_t"], vs["last_id"])
        result = VolumeResult(
            vs["max_cum"] - P, "derived",
            baseline_cum=P, baseline_obs_id=P_id, baseline_time_ms=P_t,
            end_cum=vs["max_cum"], end_obs_id=vs["max_id"], first_cum=vs["first_cum"],
            straddle=vs["first_cum"] - P, gap_allocated=P_t < minute - MINUTE_MS,
        )
        # No regression means min_cum >= P, so max_cum >= P: the new baseline is max_cum.
        return result, (vs["max_cum"], vs["max_t"], vs["max_id"])

    # --------------------------------------------------------------- output
    def minute_candle(self, minute: int, policy: str) -> Candle | None:
        bucket = self.buckets.get(minute)
        if bucket is None or bucket.price is None:
            return None
        window = session_for(minute, self.instrument.calendar_id, policy)
        if window is None:
            return None
        p = bucket.price
        v = self.vol_results.get(minute) or VolumeResult(None, "unknown", reason="not computed")
        flags = []
        if v.gap_allocated:
            flags.append("gap_allocated")
        if v.counter_regression:
            flags.append("counter_regression")
        if not window.verified:
            flags.append("calendar_unverified")
        ids = [it[1] for it in bucket.items]
        if any(self.records[i].arrived_late for i in ids):
            flags.append("late_arrival_included")
        if any(self.records[i].same_time_distinct for i in ids):
            flags.append("same_time_distinct")
        if any(self.records[i].classification == "revision" for i in ids):
            flags.append("correction_applied")
        return Candle(
            symbol=self.symbol, timeframe="1m", start_ms=minute, end_ms=minute + MINUTE_MS,
            open=p["open"], high=p["high"], low=p["low"], close=p["close"],
            volume=v.volume, volume_status=v.status, observation_count=p["count"],
            provenance=PROVENANCE_STREAM,
            session={"label": window.label, "policy": policy, "verified": window.verified, "note": window.note},
            open_obs_id=p["open_id"], high_obs_id=p["high_id"], low_obs_id=p["low_id"],
            close_obs_id=p["close_id"], first_source_ms=p["first_t"], last_source_ms=p["last_t"],
            last_receipt_us=p["last_receipt_us"], volume_detail=v.to_dict(), flags=flags,
            revision=self.revisions.get(minute, 0),
            late_revision=self.late_revisions.get(minute, 0),
        )

    def candles(self, policy: str, from_ms: int | None = None, to_ms: int | None = None) -> list[Candle]:
        """One-minute candles whose minute starts in [from_ms, to_ms)."""
        lo = bisect_left(self.minutes, from_ms) if from_ms is not None else 0
        hi = bisect_left(self.minutes, to_ms) if to_ms is not None else len(self.minutes)
        out = []
        for minute in self.minutes[lo:hi]:
            c = self.minute_candle(minute, policy)
            if c is not None:
                out.append(c)
        return out

    def minute_members(self, minute: int) -> list[Obs]:
        bucket = self.buckets.get(minute)
        return [self.records[it[1]] for it in bucket.items] if bucket else []

    def excluded_in_minute(self, minute: int) -> list[tuple[Obs, str]]:
        out = []
        for oid, reason in self.excluded.items():
            o = self.records[oid]
            if o.source_time_ms is not None and floor_minute(o.source_time_ms) == minute:
                out.append((o, reason))
        out.sort(key=lambda pair: pair[0].obs_id)
        return out


def build_book(instrument: Instrument, records) -> SymbolBook:
    """Batch helper: a book built by adding records in ingestion order."""
    book = SymbolBook(instrument)
    for obs in sorted(records, key=lambda o: o.obs_id):
        book.add(obs)
    return book
