"""One-minute candles: the course prompt 7 example and ordering rules (synthetic test data)."""

from app.aggregation.book import SymbolBook, build_book
from app.instruments import get_instrument
from conftest import mk_obs, ms

AAPL = get_instrument("AAPL")
M1500 = ms("2026-11-09T15:00:00Z")


def course_obs():
    """Course prompt 7 (UTC, 2026-11-09). The volume column is the running session total."""
    return [
        mk_obs(1, "2026-11-09T14:59:59Z", "99", 1000),
        mk_obs(2, "2026-11-09T15:00:05Z", "100", 1004),
        mk_obs(3, "2026-11-09T15:00:20Z", "103", 1009),
        mk_obs(4, "2026-11-09T15:00:50Z", "101", 1011),
    ]


def six(c):
    return (str(c.open), str(c.high), str(c.low), str(c.close), c.volume)


def test_course_candle_values_and_volume():
    c = build_book(AAPL, course_obs()).minute_candle(M1500, "regular")
    assert six(c) == ("100", "103", "100", "101", 11)
    assert c.volume_status == "derived"
    assert (c.volume_detail["baseline_cum"], c.volume_detail["end_cum"]) == (1000, 1011)
    # The 15:00:05 update reports 4 shares traded since 14:59:59: their minute is uncertain.
    assert c.volume_detail["straddle_shares"] == 4
    assert (c.open_obs_id, c.high_obs_id, c.low_obs_id, c.close_obs_id) == (2, 3, 2, 4)


def test_course_candle_before_and_after_the_minute_ends():
    book = SymbolBook(AAPL)
    for o in course_obs()[:3]:
        book.add(o)
    forming = book.minute_candle(M1500, "regular")
    assert six(forming) == ("100", "103", "100", "103", 9)
    assert not forming.is_complete(ms("2026-11-09T15:00:30Z"))
    book.add(course_obs()[3])
    c = book.minute_candle(M1500, "regular")
    assert six(c) == ("100", "103", "100", "101", 11)
    assert not c.is_complete(ms("2026-11-09T15:00:59.999Z"))
    assert c.is_complete(ms("2026-11-09T15:01:00Z"))  # completion needs no new message, only the clock


def test_course_candle_with_middle_observation_delivered_late():
    obs = course_obs()
    book = SymbolBook(AAPL)
    for o in (obs[0], obs[1], mk_obs(3, "2026-11-09T15:00:50Z", "101", 1011)):
        book.add(o)
    before = book.minute_candle(M1500, "regular")
    assert six(before) == ("100", "101", "100", "101", 11)
    late = mk_obs(4, "2026-11-09T15:00:20Z", "103", 1009, recv="2026-11-09T15:01:05Z",
                  arrived_late=True, late_by_ms=30_000)
    changed = book.add(late)
    after = book.minute_candle(M1500, "regular")
    assert M1500 in changed
    assert six(after) == ("100", "103", "100", "101", 11)  # same final values as in-order delivery
    assert (after.revision, after.late_revision) == (1, 1)
    assert "late_arrival_included" in after.flags


def test_equal_source_times_keep_arrival_order():
    book = build_book(AAPL, [
        mk_obs(1, "2026-11-09T15:00:10Z", "100.10"),
        mk_obs(2, "2026-11-09T15:00:10Z", "100.20", same_time_distinct=True),
        mk_obs(3, "2026-11-09T15:00:30Z", "100.00"),
    ])
    c = book.minute_candle(M1500, "regular")
    assert (c.open_obs_id, str(c.open)) == (1, "100.10")  # tie broken by obs_id (receipt order)
    assert c.observation_count == 3
    assert "same_time_distinct" in c.flags


def test_exact_repeat_is_excluded_and_not_double_counted():
    rows = [
        mk_obs(1, "2026-11-09T14:59:58Z", "100", 5000),
        mk_obs(2, "2026-11-09T15:00:10Z", "101", 5040),
        mk_obs(3, "2026-11-09T15:00:10Z", "101", 5040, classification="exact_repeat", duplicate_of=2),
        mk_obs(4, "2026-11-09T15:00:40Z", "102", 5100),
    ]
    book = build_book(AAPL, rows)
    c = book.minute_candle(M1500, "regular")
    assert (c.observation_count, c.volume) == (2, 100)
    assert book.excluded[3] == "exact repeat of obs 2"


def test_invalid_and_out_of_session_rows_do_not_form_candles():
    rows = [
        mk_obs(1, "2026-11-09T14:29:00Z", "99"),  # 09:29 ET, before the regular session
        mk_obs(2, "2026-11-09T14:30:10Z", "100"),
        mk_obs(3, "2026-11-09T14:30:20Z", "100", validity="invalid", invalid_reason="non_positive_price",
               classification="quarantined"),
    ]
    book = build_book(AAPL, rows)
    assert book.minute_candle(ms("2026-11-09T14:29:00Z"), "regular") is None
    assert book.minute_candle(ms("2026-11-09T14:29:00Z"), "all") is not None
    assert book.minute_candle(ms("2026-11-09T14:30:00Z"), "regular").observation_count == 1
    assert book.excluded[3].startswith("invalid")


def test_insertion_order_does_not_change_final_candles():
    rows = course_obs() + [mk_obs(5, "2026-11-09T15:01:10Z", "102", 1015),
                           mk_obs(6, "2026-11-09T15:01:40Z", "100.5", 1020)]
    a = build_book(AAPL, rows)
    b = SymbolBook(AAPL)
    for i in (5, 2, 0, 4, 1, 3):
        b.add(rows[i])

    def key(bk):
        return [(c.start_ms, six(c), c.volume_status) for c in bk.candles("regular")]

    assert key(a) == key(b)
