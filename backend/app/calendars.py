"""Session calendars and the session window used to group candles.

XNYS (NYSE/Nasdaq-listed US equities and ETFs)
  * Regular (core) session 09:30-16:00 America/New_York, 13:00 on early-close days.
  * Holidays and early closes below were copied from the official NYSE page
    https://www.nyse.com/markets/hours-calendars (retrieved 2026-11-11), which
    lists 2026, 2027 and 2028. Dates outside those years are treated as
    weekday sessions but flagged ``verified=False``; we do not guess holidays.
  * Daylight-saving changes are handled by zoneinfo, so the UTC open moves
    between 13:30Z (EDT) and 14:30Z (EST).

UTC_24x7 (crypto): every UTC calendar day is one session.

Session policies decide which minutes form candles:
  regular  exchange regular session only (course default for stocks)
  all      every valid observation; one window per local calendar day
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from .timeutil import UTC

NY = ZoneInfo("America/New_York")

NYSE_SOURCE = "https://www.nyse.com/markets/hours-calendars (retrieved 2026-11-11)"
NYSE_VERIFIED_YEARS = frozenset({2026, 2027, 2028})

NYSE_HOLIDAYS: dict[date, str] = {
    # 2026
    date(2026, 1, 1): "New Year's Day",
    date(2026, 1, 19): "Martin Luther King, Jr. Day",
    date(2026, 2, 16): "Washington's Birthday",
    date(2026, 4, 3): "Good Friday",
    date(2026, 5, 25): "Memorial Day",
    date(2026, 6, 19): "Juneteenth National Independence Day",
    date(2026, 7, 3): "Independence Day (observed)",
    date(2026, 9, 7): "Labor Day",
    date(2026, 11, 26): "Thanksgiving Day",
    date(2026, 12, 25): "Christmas Day",
    # 2027
    date(2027, 1, 1): "New Year's Day",
    date(2027, 1, 18): "Martin Luther King, Jr. Day",
    date(2027, 2, 15): "Washington's Birthday",
    date(2027, 3, 26): "Good Friday",
    date(2027, 5, 31): "Memorial Day",
    date(2027, 6, 18): "Juneteenth National Independence Day (observed)",
    date(2027, 7, 5): "Independence Day (observed)",
    date(2027, 9, 6): "Labor Day",
    date(2027, 11, 25): "Thanksgiving Day",
    date(2027, 12, 24): "Christmas Day (observed)",
    # 2028 (no New Year's Day holiday is observed: Jan 1, 2028 is a Saturday)
    date(2028, 1, 17): "Martin Luther King, Jr. Day",
    date(2028, 2, 21): "Washington's Birthday",
    date(2028, 4, 14): "Good Friday",
    date(2028, 5, 29): "Memorial Day",
    date(2028, 6, 19): "Juneteenth National Independence Day",
    date(2028, 7, 4): "Independence Day",
    date(2028, 9, 4): "Labor Day",
    date(2028, 11, 23): "Thanksgiving Day",
    date(2028, 12, 25): "Christmas Day",
}

NYSE_EARLY_CLOSES: dict[date, time] = {
    date(2026, 11, 27): time(13, 0),
    date(2026, 12, 24): time(13, 0),
    date(2027, 11, 26): time(13, 0),
    date(2028, 7, 3): time(13, 0),
    date(2028, 11, 24): time(13, 0),
}

REGULAR_OPEN = time(9, 30)
REGULAR_CLOSE = time(16, 0)


@dataclass(frozen=True)
class SessionWindow:
    """A half-open window [open_ms, close_ms) that candles are grouped within."""

    calendar_id: str
    policy: str
    label: str  # trading date (or calendar date for the "all" policy)
    open_ms: int
    close_ms: int
    verified: bool
    note: str | None = None

    def contains(self, ms: int) -> bool:
        return self.open_ms <= ms < self.close_ms

    def to_dict(self) -> dict:
        return {
            "calendar_id": self.calendar_id,
            "policy": self.policy,
            "label": self.label,
            "open_ms": self.open_ms,
            "close_ms": self.close_ms,
            "verified": self.verified,
            "note": self.note,
        }


def _ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def xnys_regular_session(day: date) -> SessionWindow | None:
    """The regular session on ``day`` (New York date), or None if the market is closed."""
    if day.weekday() >= 5 or day in NYSE_HOLIDAYS:
        return None
    close_t = NYSE_EARLY_CLOSES.get(day, REGULAR_CLOSE)
    open_dt = datetime.combine(day, REGULAR_OPEN, NY)
    close_dt = datetime.combine(day, close_t, NY)
    verified = day.year in NYSE_VERIFIED_YEARS
    note = None
    if day in NYSE_EARLY_CLOSES:
        note = f"early close {close_t.strftime('%H:%M')} ET"
    if not verified:
        note = (note + "; " if note else "") + "holiday calendar not verified for this year"
    return SessionWindow("XNYS", "regular", day.isoformat(), _ms(open_dt), _ms(close_dt), verified, note)


def local_day_window(day: date, tz: ZoneInfo | type(UTC), calendar_id: str, verified: bool = True) -> SessionWindow:
    start = datetime.combine(day, time(0, 0), tz)
    end = datetime.combine(day + timedelta(days=1), time(0, 0), tz)
    return SessionWindow(calendar_id, "all", day.isoformat(), _ms(start), _ms(end), verified,
                         "calendar day (no exchange session filter)")


def local_date(ms: int, tz) -> date:
    return datetime.fromtimestamp(ms / 1000, tz).date()


def session_for(ms: int, calendar_id: str, policy: str) -> SessionWindow | None:
    """Window containing ``ms`` under ``policy``; None when ``ms`` is outside every window."""
    if calendar_id == "XNYS":
        day = local_date(ms, NY)
        if policy == "regular":
            window = xnys_regular_session(day)
            return window if window is not None and window.contains(ms) else None
        if policy == "all":
            return local_day_window(day, NY, "XNYS")
    elif calendar_id == "UTC_24x7":
        if policy in ("all", "regular"):
            return local_day_window(local_date(ms, UTC), UTC, "UTC_24x7")
    raise ValueError(f"unsupported calendar/policy: {calendar_id}/{policy}")


def counter_session_key(ms: int, calendar_id: str) -> str:
    """Key of the provider's cumulative-volume counter session (New York trading date for XNYS)."""
    if calendar_id == "XNYS":
        return local_date(ms, NY).isoformat()
    return local_date(ms, UTC).isoformat()


def next_regular_session(after_ms: int, max_days: int = 10) -> SessionWindow | None:
    day = local_date(after_ms, NY)
    for _ in range(max_days + 1):
        window = xnys_regular_session(day)
        if window is not None and window.close_ms > after_ms:
            return window
        day += timedelta(days=1)
    return None
