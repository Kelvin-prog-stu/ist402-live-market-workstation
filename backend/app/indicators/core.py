"""Chart indicators (Part 4.2, course prompts 9A and 9B).

Interface: an indicator type takes a list of COMPLETED candles (oldest first) and validated settings and returns one
value per candle, or ``None`` (a warm-up gap) where it is not yet defined. Values are ``Decimal`` at full precision;
rounding happens only for display. A forming (unfinished) candle is never an input: callers pass candles whose
interval has ended by the clock in use (live wall clock, replay clock or backtest decision time).

Types
  sma    simple moving average of closes over N completed candles (unit: price, drawn over the candles)
  range  highest high minus lowest low over N completed candles (unit: price difference, drawn in its own pane)

Crossover (prompt 9A): compare the short and long SMA at full precision. The first comparable pair (both defined
and unequal) establishes a side; while they are equal the last known side is kept; only a change of side is a
signal ("up" = short moves above long, "down" = short moves below long).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from decimal import Decimal
from typing import Callable, Sequence

MAX_WINDOW = 500


class SettingsError(ValueError):
    """Invalid indicator settings; the message is shown to the user."""


@dataclass(frozen=True)
class IndicatorType:
    key: str
    label: str
    unit: str
    overlay: bool  # True: drawn over the candles (price scale); False: own pane
    description: str
    compute: Callable[[Sequence, dict], list]

    def public(self) -> dict:
        return {"type": self.key, "label": self.label, "unit": self.unit, "overlay": self.overlay,
                "description": self.description,
                "settings": [{"name": "window", "kind": "integer", "min": 1, "max": MAX_WINDOW,
                              "help": "number of completed candles"}]}


def validate_window(raw) -> int:
    if isinstance(raw, bool):
        raise SettingsError("window must be a whole number of candles")
    try:
        f = float(raw)
    except (TypeError, ValueError):
        raise SettingsError("window must be a whole number of candles")
    if not f.is_integer():
        raise SettingsError("window must be a whole number of candles")
    n = int(f)
    if n < 1:
        raise SettingsError(f"window must be at least 1 (got {n})")
    if n > MAX_WINDOW:
        raise SettingsError(f"window must be at most {MAX_WINDOW} (got {n})")
    return n


def validate_pair(short, long) -> tuple[int, int]:
    s, l_ = validate_window(short), validate_window(long)
    if not s < l_:
        raise SettingsError(f"the short window ({s}) must be smaller than the long window ({l_})")
    return s, l_


def sma_values(closes: Sequence[Decimal], window: int) -> list[Decimal | None]:
    """Batch SMA: mean of the last ``window`` closes, None until ``window`` closes exist."""
    out: list[Decimal | None] = []
    total = Decimal(0)
    for i, c in enumerate(closes):
        total += c
        if i >= window:
            total -= closes[i - window]
        out.append(total / window if i >= window - 1 else None)
    return out


def range_values(highs: Sequence[Decimal], lows: Sequence[Decimal], window: int) -> list[Decimal | None]:
    out: list[Decimal | None] = []
    for i in range(len(highs)):
        if i < window - 1:
            out.append(None)
            continue
        out.append(max(highs[i - window + 1:i + 1]) - min(lows[i - window + 1:i + 1]))
    return out


def _sma(candles, settings) -> list:
    return sma_values([Decimal(str(c.close)) for c in candles], settings["window"])


def _range(candles, settings) -> list:
    return range_values([Decimal(str(c.high)) for c in candles], [Decimal(str(c.low)) for c in candles],
                        settings["window"])


TYPES: dict[str, IndicatorType] = {
    "sma": IndicatorType("sma", "Simple moving average", "price", True,
                         "Mean close of the last N completed candles, including the candle at that time.", _sma),
    "range": IndicatorType("range", "Rolling price range", "price difference", False,
                           "Highest high minus lowest low over the last N completed candles.", _range),
}


def validate_settings(kind: str, settings: dict) -> dict:
    if kind not in TYPES:
        raise SettingsError(f"unknown indicator type {kind!r} (available: {', '.join(TYPES)})")
    if not isinstance(settings, dict):
        raise SettingsError("settings must be an object")
    return {"window": validate_window(settings.get("window"))}


def compute(kind: str, candles: Sequence, settings: dict) -> list:
    return TYPES[kind].compute(candles, validate_settings(kind, settings))


def crossovers(short: Sequence[Decimal | None], long: Sequence[Decimal | None]) -> list[str | None]:
    """Signal per candle: "up", "down" or None, using the side-retention rule."""
    side = None
    out: list[str | None] = []
    for s, l_ in zip(short, long):
        signal = None
        if s is not None and l_ is not None and s != l_:
            new = "above" if s > l_ else "below"
            if side is not None and new != side:
                signal = "up" if new == "above" else "down"
            side = new
        out.append(signal)
    return out


class IncrementalSMA:
    """Streaming SMA: one completed close at a time (used to check against the batch calculation)."""

    def __init__(self, window: int):
        self.window = window
        self.buf: deque = deque()
        self.total = Decimal(0)

    def push(self, close: Decimal) -> Decimal | None:
        self.buf.append(close)
        self.total += close
        if len(self.buf) > self.window:
            self.total -= self.buf.popleft()
        return self.total / self.window if len(self.buf) == self.window else None


class IncrementalCross:
    def __init__(self):
        self.side = None

    def push(self, s: Decimal | None, l_: Decimal | None) -> str | None:
        if s is None or l_ is None or s == l_:
            return None
        new = "above" if s > l_ else "below"
        signal = None if self.side is None or new == self.side else ("up" if new == "above" else "down")
        self.side = new
        return signal


def fmt(v: Decimal | None) -> str | None:
    """Exact decimal string for JSON (the browser rounds only for display)."""
    if v is None:
        return None
    s = format(v.normalize(), "f")
    return s
