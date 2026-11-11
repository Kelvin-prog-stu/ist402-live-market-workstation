"""UTC time helpers.

Storage rule: every stored time is an integer in UTC.
  *_ms  milliseconds since 1970-01-01T00:00:00Z (provider source times, candle bounds)
  *_us  microseconds since 1970-01-01T00:00:00Z (backend receipt/record times)
Display conversion to America/New_York happens only at the edges (API text and UI).
"""

from __future__ import annotations

import sys
import time
from datetime import datetime, timezone

UTC = timezone.utc
MINUTE_MS = 60_000

if sys.platform == "win32" and sys.version_info < (3, 13):
    # Python < 3.13 on Windows reads GetSystemTimeAsFileTime, which advanced in
    # ~0.5-15.6 ms steps on the test machine, so two receipts milliseconds apart
    # could share a timestamp. Python 3.13 switched to the precise API used here.
    import ctypes

    _PRECISE = ctypes.windll.kernel32.GetSystemTimePreciseAsFileTime
    _EPOCH_DELTA_100NS = 116_444_736_000_000_000  # 1601-01-01 -> 1970-01-01

    def now_us() -> int:
        """Backend wall clock in UTC microseconds (1 us resolution, thread-safe)."""
        filetime = ctypes.c_ulonglong()  # per call: the writer thread and event loop both stamp times
        _PRECISE(ctypes.byref(filetime))
        return (filetime.value - _EPOCH_DELTA_100NS) // 10

else:

    def now_us() -> int:
        """Backend wall clock in UTC microseconds."""
        return time.time_ns() // 1000


def ms_to_iso(ms: int | None) -> str | None:
    if ms is None:
        return None
    return datetime.fromtimestamp(ms / 1000, UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def us_to_iso(us: int | None) -> str | None:
    if us is None:
        return None
    return datetime.fromtimestamp(us / 1_000_000, UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def iso_minute(ms: int) -> str:
    """Candle timestamp text: the minute start, e.g. 2026-11-09T14:31:00Z."""
    return datetime.fromtimestamp(ms / 1000, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso_to_ms(text: str) -> int:
    value = text.strip()
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        raise ValueError(f"timestamp has no timezone: {text!r}")
    return int(round(dt.timestamp() * 1000))


def floor_minute(ms: int) -> int:
    return ms - (ms % MINUTE_MS)
