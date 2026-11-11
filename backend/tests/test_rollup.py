"""Larger timeframes and session calendars (course prompt 7A; synthetic CSV sample)."""

from decimal import Decimal

from app.aggregation.book import Candle
from app.aggregation.rollup import bucket_for, rollup
from app.calendars import session_for, xnys_regular_session
from app.csv_history import load_csv_candles
from conftest import BACKEND, ms

CSV = BACKEND / "data" / "sample-candles.csv"


def minute(iso, o, h, l, c, v):
    start = ms(iso)
    return Candle(symbol="SAMPLE", timeframe="1m", start_ms=start, end_ms=start + 60_000, open=Decimal(o),
                  high=Decimal(h), low=Decimal(l), close=Decimal(c), volume=v, volume_status="reported",
                  observation_count=0, provenance="csv_sample_synthetic", session={})


def values(c):
    return (str(c.open), str(c.high), str(c.low), str(c.close), c.volume)


def test_course_csv_row_1431_is_served_unchanged():
    rows = {c.start_ms: c for c in load_csv_candles(CSV)}
    c = rows[ms("2026-11-09T14:31:00Z")]
    assert values(c) == ("102", "104", "100", "101", 850)


def test_course_five_minute_candle_has_partial_coverage():
    five = rollup(load_csv_candles(CSV), "5m", "XNYS", "regular")
    assert len(five) == 1
    c = five[0]
    assert c.start_ms == ms("2026-11-09T14:30:00Z")
    assert values(c) == ("100", "105", "99", "104", 3550)
    assert (c.minutes_with_data, c.minutes_expected) == (3, 5)
    day = rollup(load_csv_candles(CSV), "1d", "XNYS", "regular")[0]
    assert (day.minutes_with_data, day.minutes_expected) == (3, 390)


def test_course_activity_1_five_minute_exercise():
    """In-class Activity 1 (synthetic teaching data): 9:30-9:34 combine; 9:35 starts the next interval."""
    rows = [("14:30", "100", "103", "99", "102", 120), ("14:31", "102", "104", "101", "103", 180),
            ("14:32", "103", "105", "100", "101", 150), ("14:33", "101", "104", "100", "104", 200),
            ("14:34", "104", "106", "103", "105", 250), ("14:35", "105", "107", "104", "106", 160),
            ("14:36", "106", "107", "103", "104", 190)]
    candles = [minute(f"2026-11-09T{t}:00Z", o, h, l, c, v) for t, o, h, l, c, v in rows]
    first, second = rollup(candles, "5m", "XNYS", "regular")
    assert values(first) == ("100", "106", "99", "105", 900)
    assert (first.minutes_with_data, first.minutes_expected) == (5, 5)
    assert first.is_complete(ms("2026-11-09T14:35:00Z"))
    assert (second.minutes_with_data, second.is_complete(ms("2026-11-09T14:37:00Z"))) == (2, False)


def test_minute_1435_starts_second_five_minute_candle_in_same_day():
    candles = load_csv_candles(CSV) + [minute("2026-11-09T14:35:00Z", "104", "106", "103", "105", 900)]
    five = rollup(candles, "5m", "XNYS", "regular")
    assert [c.start_ms for c in five] == [ms("2026-11-09T14:30:00Z"), ms("2026-11-09T14:35:00Z")]
    days = rollup(candles, "1d", "XNYS", "regular")
    assert len(days) == 1 and days[0].volume == 4450


def test_next_trading_session_starts_a_new_daily_candle():
    candles = load_csv_candles(CSV) + [minute("2026-11-10T14:30:00Z", "104", "104", "103", "103", 10)]
    days = rollup(candles, "1d", "XNYS", "regular")
    assert [d.start_ms for d in days] == [ms("2026-11-09T14:30:00Z"), ms("2026-11-10T14:30:00Z")]
    assert days[0].end_ms == ms("2026-11-09T21:00:00Z")  # 16:00 ET in EST


def test_hourly_buckets_align_to_the_0930_open_and_clip_at_close():
    b1 = bucket_for(ms("2026-11-09T15:29:00Z"), "1h", "XNYS", "regular")
    b2 = bucket_for(ms("2026-11-09T15:31:00Z"), "1h", "XNYS", "regular")
    last = bucket_for(ms("2026-11-09T20:45:00Z"), "1h", "XNYS", "regular")
    assert (b1[0], b1[1]) == (ms("2026-11-09T14:30:00Z"), ms("2026-11-09T15:30:00Z"))
    assert (b2[0], b2[1]) == (ms("2026-11-09T15:30:00Z"), ms("2026-11-09T16:30:00Z"))
    assert (last[0], last[1]) == (ms("2026-11-09T20:30:00Z"), ms("2026-11-09T21:00:00Z"))  # 15:30-16:00 ET


def test_early_close_day_after_thanksgiving_2026():
    s = xnys_regular_session(ms_date("2026-11-27"))
    assert (s.open_ms, s.close_ms) == (ms("2026-11-27T14:30:00Z"), ms("2026-11-27T18:00:00Z"))
    assert session_for(ms("2026-11-27T17:59:00Z"), "XNYS", "regular") is not None
    assert session_for(ms("2026-11-27T18:00:00Z"), "XNYS", "regular") is None
    last = bucket_for(ms("2026-11-27T17:45:00Z"), "1h", "XNYS", "regular")
    assert (last[0], last[1]) == (ms("2026-11-27T17:30:00Z"), ms("2026-11-27T18:00:00Z"))


def test_holiday_and_weekend_have_no_regular_session():
    assert xnys_regular_session(ms_date("2026-11-26")) is None  # Thanksgiving
    assert xnys_regular_session(ms_date("2026-11-14")) is None  # Saturday
    assert session_for(ms("2026-11-26T15:00:00Z"), "XNYS", "regular") is None


def test_daylight_saving_moves_the_utc_open():
    assert xnys_regular_session(ms_date("2026-10-30")).open_ms == ms("2026-10-30T13:30:00Z")  # EDT
    assert xnys_regular_session(ms_date("2026-11-02")).open_ms == ms("2026-11-02T14:30:00Z")  # EST


def test_years_without_an_official_calendar_are_flagged():
    s = xnys_regular_session(ms_date("2030-03-04"))
    assert s is not None and s.verified is False and "not verified" in s.note


def ms_date(text):
    from datetime import date

    return date.fromisoformat(text)
