"""Volume from a running session total (synthetic, hand-calculated fixtures).

Worked example used below (UTC 2026-11-09, inside the regular session):

  obs  source    price   running total   received
   1   14:59:59  99.00   1000
   2   15:00:05  100.00  1004
   3   15:00:50  101.00  1011
   4   15:01:10  102.00  1015
   5   15:01:40  101.50  1020
   6   15:02:30  103.00  1030
   7   15:01:55  104.50  1026            15:02:40  <- arrives after obs 6 (late)

Before obs 7:  V(15:01) = 1020 - 1011 = 9,   V(15:02) = 1030 - 1020 = 10
After obs 7:   V(15:01) = 1026 - 1011 = 15,  V(15:02) = 1030 - 1026 = 4
The two-minute total stays 19; only the allocation moves. obs 7 also becomes
the 15:01 high and close (104.50), because it is the latest source time in that minute.
"""

from app.aggregation.book import SymbolBook, build_book
from app.aggregation.rollup import rollup
from app.instruments import get_instrument
from conftest import mk_obs, ms

AAPL = get_instrument("AAPL")
BTC = get_instrument("BTC-USD")


def worked_rows():
    return [
        mk_obs(1, "2026-11-09T14:59:59Z", "99.00", 1000),
        mk_obs(2, "2026-11-09T15:00:05Z", "100.00", 1004),
        mk_obs(3, "2026-11-09T15:00:50Z", "101.00", 1011),
        mk_obs(4, "2026-11-09T15:01:10Z", "102.00", 1015),
        mk_obs(5, "2026-11-09T15:01:40Z", "101.50", 1020),
        mk_obs(6, "2026-11-09T15:02:30Z", "103.00", 1030),
    ]


def vol(book, iso):
    c = book.minute_candle(ms(iso), "regular")
    return None if c is None else (c.volume, c.volume_status)


def test_late_arrival_moves_volume_and_price_between_minutes():
    book = build_book(AAPL, worked_rows())
    assert vol(book, "2026-11-09T15:01:00Z") == (9, "derived")
    assert vol(book, "2026-11-09T15:02:00Z") == (10, "derived")
    late = mk_obs(7, "2026-11-09T15:01:55Z", "104.50", 1026, recv="2026-11-09T15:02:40Z",
                  arrived_late=True, late_by_ms=35_000)
    changed = book.add(late)
    assert changed == {ms("2026-11-09T15:01:00Z"), ms("2026-11-09T15:02:00Z")}
    assert vol(book, "2026-11-09T15:01:00Z") == (15, "derived")
    assert vol(book, "2026-11-09T15:02:00Z") == (4, "derived")
    c = book.minute_candle(ms("2026-11-09T15:01:00Z"), "regular")
    assert (str(c.high), str(c.close), c.close_obs_id) == ("104.50", "104.50", 7)
    five = next(c for c in rollup(book.candles("regular"), "5m", "XNYS", "regular")
                if c.start_ms == ms("2026-11-09T15:00:00Z"))
    assert (five.volume, five.volume_status) == (30, "derived")  # 11 + 15 + 4: total unchanged by the late row


def test_provider_correction_replaces_original_and_keeps_it_in_the_log():
    rows = worked_rows() + [mk_obs(8, "2026-11-09T15:02:45Z", "102.00", 1034, provider_event_id="e8")]
    book = build_book(AAPL, rows)
    c = book.minute_candle(ms("2026-11-09T15:02:00Z"), "regular")
    assert (str(c.low), str(c.close)) == ("102.00", "102.00")
    correction = mk_obs(9, "2026-11-09T15:02:45Z", "102.50", 1034, classification="revision", supersedes=8,
                        revision=1, recv="2026-11-09T15:03:20Z")
    book.add(correction)
    c = book.minute_candle(ms("2026-11-09T15:02:00Z"), "regular")
    assert (str(c.low), str(c.close), c.close_obs_id) == ("102.50", "102.50", 9)
    assert book.excluded[8] == "superseded by obs 9"
    assert 8 in book.records  # the original is still part of the record
    assert "correction_applied" in c.flags and c.late_revision == 1


def test_missing_baseline_reports_unknown_with_lower_bound():
    book = build_book(AAPL, [mk_obs(1, "2026-11-09T15:00:05Z", "100", 1004),
                             mk_obs(2, "2026-11-09T15:00:50Z", "101", 1011)])
    c = book.minute_candle(ms("2026-11-09T15:00:00Z"), "regular")
    assert (c.volume, c.volume_status) == (None, "unknown")
    assert c.volume_detail["lower_bound"] == 7


def test_minute_without_running_total_is_unknown_and_next_minute_is_gap_allocated():
    book = build_book(AAPL, [
        mk_obs(1, "2026-11-09T14:59:50Z", "100", 1000),
        mk_obs(2, "2026-11-09T15:00:30Z", "100.5", None),  # no day_volume field
        mk_obs(3, "2026-11-09T15:01:20Z", "101", 1012),
    ])
    assert vol(book, "2026-11-09T15:00:00Z") == (None, "unknown")
    c = book.minute_candle(ms("2026-11-09T15:01:00Z"), "regular")
    assert (c.volume, c.volume_status) == (12, "derived")
    assert "gap_allocated" in c.flags


def test_running_total_drop_is_unknown_then_rebaselined():
    book = build_book(AAPL, [
        mk_obs(1, "2026-11-09T15:00:10Z", "100", 5000),
        mk_obs(2, "2026-11-09T15:00:40Z", "100", 5050),
        mk_obs(3, "2026-11-09T15:01:10Z", "100", 120),  # total fell: reset or provider correction
        mk_obs(4, "2026-11-09T15:02:10Z", "100", 150),
    ])
    c = book.minute_candle(ms("2026-11-09T15:01:00Z"), "regular")
    assert (c.volume, c.volume_status) == (None, "unknown")
    assert "counter_regression" in c.flags
    assert vol(book, "2026-11-09T15:02:00Z") == (30, "derived")


def test_same_second_inversion_is_not_a_regression():
    book = build_book(AAPL, [
        mk_obs(1, "2026-11-09T14:59:58Z", "100", 1000),
        mk_obs(2, "2026-11-09T15:00:10Z", "100", 1010),
        mk_obs(3, "2026-11-09T15:00:10Z", "100.1", 1008),  # same second, arrived later, smaller total
    ])
    assert vol(book, "2026-11-09T15:00:00Z") == (10, "derived")


def test_new_trading_day_starts_a_new_counter_without_baseline():
    book = build_book(AAPL, [
        mk_obs(1, "2026-11-09T20:59:30Z", "100", 90_000_000),  # 15:59:30 ET Monday
        mk_obs(2, "2026-11-10T14:30:10Z", "101", 1200),  # 09:30:10 ET Tuesday: new day, new running total
        mk_obs(3, "2026-11-10T14:31:10Z", "101", 1500),
    ])
    first = book.minute_candle(ms("2026-11-10T14:30:00Z"), "regular")
    assert (first.volume, first.volume_status) == (None, "unknown")
    assert "counter_regression" not in first.flags
    assert vol(book, "2026-11-10T14:31:00Z") == (300, "derived")


def test_rolling_crypto_volume_is_never_reported_as_candle_volume():
    book = build_book(BTC, [mk_obs(1, "2026-11-11T06:19:01Z", "73791.26", 29_453_152_256, symbol="BTC-USD"),
                            mk_obs(2, "2026-11-11T06:19:40Z", "73790.00", 29_453_152_256, symbol="BTC-USD")])
    c = book.minute_candle(ms("2026-11-11T06:19:00Z"), "all")
    assert (c.volume, c.volume_status) == (None, "unknown")
    assert "rolling" in c.volume_detail["reason"]


def test_unknown_minute_makes_the_five_minute_volume_partial():
    book = build_book(AAPL, [
        mk_obs(1, "2026-11-09T15:00:05Z", "100", 1004),  # no baseline: unknown
        mk_obs(2, "2026-11-09T15:01:05Z", "100", 1050),
        mk_obs(3, "2026-11-09T15:02:05Z", "100", 1060),
    ])
    five = rollup(book.candles("regular"), "5m", "XNYS", "regular")[0]
    assert (five.volume, five.volume_status) == (56, "partial")  # 46 + 10 known; first minute unknown
    assert five.volume_detail["minutes_with_unknown_volume"] == [ms("2026-11-09T15:00:00Z")]


def test_incremental_and_batch_books_agree_on_every_add():
    rows = worked_rows() + [mk_obs(7, "2026-11-09T15:01:55Z", "104.50", 1026, arrived_late=True)]
    inc = SymbolBook(AAPL)
    for i, o in enumerate(rows):
        inc.add(o)
        batch = build_book(AAPL, rows[: i + 1])
        assert [(c.start_ms, c.volume, str(c.close)) for c in inc.candles("regular")] == \
               [(c.start_ms, c.volume, str(c.close)) for c in batch.candles("regular")]
