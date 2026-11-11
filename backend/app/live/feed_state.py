"""Upstream feed and recording status (pure logic; the clock is passed in).

Per-symbol upstream states
  off           live collection disabled (LMW_LIVE=0, replay-only backend)
  connecting    first connection attempt in progress
  receiving     connection open and this symbol updated within quiet_after_s
  quiet         connection open, no update for quiet_after_s .. stale_after_s
  stale         connection open, no update for >= stale_after_s
  reconnecting  connection lost; retrying with bounded backoff
  unavailable   still disconnected after unavailable_after_s

Silence alone never means "market closed": QUIET/STALE describe the feed, and
the session calendar is shown separately. Recording status is independent of
upstream status: a healthy socket with failed writes is "receiving" upstream
and "failed" for recording, and the chart stops advancing because only
committed rows reach the aggregation.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..config import Thresholds


@dataclass
class SymbolFeed:
    last_receipt_us: int | None = None
    last_source_ms: int | None = None
    last_price: str | None = None
    frames: int = 0


@dataclass
class RecordingState:
    state: str = "ok"  # ok | lagging | failed | off
    error: str | None = None
    failed_since_us: int | None = None
    backlog: int = 0
    dropped: int = 0
    last_commit_us: int | None = None
    last_lag_us: int | None = None
    max_lag_us: int = 0
    committed: int = 0
    induced: bool = False


@dataclass
class FeedState:
    symbols: tuple[str, ...]
    thresholds: Thresholds
    live_enabled: bool = True
    upstream: str = "connecting"  # connecting | open | reconnecting | off | stopped
    connection_id: int | None = None
    attempt: int = 0
    open_since_us: int | None = None
    down_since_us: int | None = None
    next_retry_us: int | None = None
    last_error: str | None = None
    induced_outage: bool = False
    unavailable_reported: bool = False
    had_outage: bool = False  # a connection was lost (or an attempt failed) since the last open
    frames_total: int = 0
    per_symbol: dict[str, SymbolFeed] = field(default_factory=dict)
    recording: RecordingState = field(default_factory=RecordingState)

    def __post_init__(self):
        for s in self.symbols:
            self.per_symbol.setdefault(s, SymbolFeed())
        if not self.live_enabled:
            self.upstream = "off"
            self.recording.state = "off"

    # ------------------------------------------------------------ transitions
    def on_attempt(self, attempt: int, connection_id: int | None, now_us: int) -> None:
        self.attempt = attempt
        self.connection_id = connection_id
        self.next_retry_us = None
        if self.upstream != "reconnecting":
            self.upstream = "connecting"
        if self.down_since_us is None:
            self.down_since_us = now_us

    def on_open(self, connection_id: int, now_us: int) -> tuple[int, int] | None:
        """Returns (down_from_us, down_to_us) when this open ends an outage."""
        gap = (self.down_since_us, now_us) if (self.had_outage and self.down_since_us is not None) else None
        self.upstream = "open"
        self.connection_id = connection_id
        self.open_since_us = now_us
        self.down_since_us = None
        self.next_retry_us = None
        self.last_error = None
        self.unavailable_reported = False
        self.had_outage = False
        return gap

    def on_closed(self, reason: str, now_us: int) -> None:
        if self.upstream == "open" or self.down_since_us is None:
            self.down_since_us = now_us
        self.upstream = "reconnecting"
        self.open_since_us = None
        self.last_error = reason
        self.had_outage = True

    def on_retry(self, delay_s: float, now_us: int) -> None:
        self.next_retry_us = now_us + int(delay_s * 1_000_000)

    def on_stopped(self) -> None:
        self.upstream = "stopped"

    def on_frame(self, symbol: str | None, source_ms: int | None, now_us: int, price: str | None = None) -> None:
        self.frames_total += 1
        if symbol in self.per_symbol:
            sf = self.per_symbol[symbol]
            sf.last_receipt_us = now_us
            sf.frames += 1
            if source_ms is not None and (sf.last_source_ms is None or source_ms > sf.last_source_ms):
                sf.last_source_ms = source_ms
                if price is not None:
                    sf.last_price = price  # price of the newest source time (watchlist display only)

    def on_recorded(self, lag_us: int, now_us: int, backlog: int) -> None:
        r = self.recording
        r.committed += 1
        r.last_commit_us = now_us
        r.last_lag_us = lag_us
        r.max_lag_us = max(r.max_lag_us, lag_us)
        r.backlog = backlog
        if backlog == 0:
            r.error = None
            r.failed_since_us = None
            slow = lag_us > self.thresholds.recording_lag_warn_ms * 1000
            r.state = "lagging" if slow else "ok"

    def on_record_failed(self, error: str, now_us: int, backlog: int, dropped: int) -> None:
        r = self.recording
        if r.state != "failed":
            r.failed_since_us = now_us
        r.state = "failed"
        r.error = error
        r.backlog = backlog
        r.dropped = dropped

    # ---------------------------------------------------------------- queries
    def is_unavailable(self, now_us: int) -> bool:
        return (self.upstream == "reconnecting" and self.down_since_us is not None
                and now_us - self.down_since_us >= self.thresholds.unavailable_after_s * 1_000_000)

    def symbol_status(self, symbol: str, now_us: int) -> dict:
        sf = self.per_symbol.get(symbol, SymbolFeed())
        th = self.thresholds
        receipt_age_ms = (now_us - sf.last_receipt_us) // 1000 if sf.last_receipt_us else None
        source_age_ms = (now_us // 1000 - sf.last_source_ms) if sf.last_source_ms else None
        if self.upstream == "off":
            state = "off"
        elif self.upstream == "stopped":
            state = "stopped"
        elif self.upstream == "connecting":
            state = "connecting"
        elif self.upstream == "reconnecting":
            state = "unavailable" if self.is_unavailable(now_us) else "reconnecting"
        else:
            # Quiet/stale age counts from the later of this symbol's last update and the
            # current connection's open time (a fresh connection is not "stale" yet).
            refs = [t for t in (sf.last_receipt_us, self.open_since_us) if t is not None]
            ref = max(refs) if refs else now_us
            age_s = (now_us - ref) / 1_000_000
            state = "receiving" if age_s < th.quiet_after_s else ("quiet" if age_s < th.stale_after_s else "stale")
        return {
            "symbol": symbol,
            "state": state,
            "last_receipt_us": sf.last_receipt_us,
            "last_source_ms": sf.last_source_ms,
            "receipt_age_ms": receipt_age_ms,
            "source_age_ms": source_age_ms,
            "last_price": sf.last_price,
            "frames": sf.frames,
        }

    def snapshot(self, now_us: int) -> dict:
        r = self.recording
        return {
            "server_time_us": now_us,
            "upstream": {
                "state": ("unavailable" if self.is_unavailable(now_us) else self.upstream),
                "connection_id": self.connection_id,
                "attempt": self.attempt,
                "open_since_us": self.open_since_us,
                "down_since_us": self.down_since_us,
                "next_retry_us": self.next_retry_us,
                "last_error": self.last_error,
                "induced_outage": self.induced_outage,
                "frames_total": self.frames_total,
                "provider": "Yahoo Finance stream (yfinance AsyncWebSocket)",
                "provider_delay": "unknown (not reported by the stream)",
            },
            "symbols": {s: self.symbol_status(s, now_us) for s in self.symbols},
            "recording": {
                "state": r.state,
                "error": r.error,
                "failed_since_us": r.failed_since_us,
                "backlog": r.backlog,
                "dropped": r.dropped,
                "committed": r.committed,
                "last_commit_us": r.last_commit_us,
                "last_lag_ms": (r.last_lag_us / 1000) if r.last_lag_us is not None else None,
                "max_lag_ms": r.max_lag_us / 1000,
                "induced_failure": r.induced,
            },
            "thresholds": {
                "quiet_after_s": self.thresholds.quiet_after_s,
                "stale_after_s": self.thresholds.stale_after_s,
                "unavailable_after_s": self.thresholds.unavailable_after_s,
                "backoff_initial_s": self.thresholds.backoff_initial_s,
                "backoff_max_s": self.thresholds.backoff_max_s,
            },
        }


def backoff_delay(attempt: int, thresholds: Thresholds, jitter: float = 0.0) -> float:
    """Bounded exponential backoff: initial * 2**(attempt-1), capped, +/- jitter fraction."""
    base = thresholds.backoff_initial_s * (2 ** max(0, attempt - 1))
    return max(0.1, min(base * (1.0 + jitter), thresholds.backoff_max_s))
