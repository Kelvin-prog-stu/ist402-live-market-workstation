"""Feed-status state machine (pure logic, explicit clock)."""

from app.config import Thresholds
from app.live.feed_state import FeedState, backoff_delay

TH = Thresholds(quiet_after_s=15, stale_after_s=60, unavailable_after_s=30, backoff_initial_s=1, backoff_max_s=30)
S = 1_000_000


def opened(symbols=("AAPL",)):
    f = FeedState(symbols, TH)
    f.on_attempt(1, 1, 0)
    f.on_open(1, 0)
    return f


def test_receiving_quiet_stale_follow_time_since_last_update():
    f = opened(("AAPL", "MSFT"))
    f.on_frame("AAPL", 999, 2 * S)
    assert f.symbol_status("AAPL", 3 * S)["state"] == "receiving"
    assert f.symbol_status("AAPL", 17 * S)["state"] == "quiet"
    assert f.symbol_status("AAPL", 62 * S)["state"] == "stale"
    # A symbol that never updated is judged from when the connection opened, never as "closed market".
    assert f.symbol_status("MSFT", 16 * S)["state"] == "quiet"


def test_connection_loss_reconnecting_then_unavailable_then_recovery_reports_gap():
    f = opened()
    f.on_frame("AAPL", 1, 1 * S)
    f.on_closed("ConnectionClosedError", 10 * S)
    assert f.symbol_status("AAPL", 11 * S)["state"] == "reconnecting"
    assert f.symbol_status("AAPL", 40 * S)["state"] == "unavailable"
    assert f.snapshot(40 * S)["upstream"]["state"] == "unavailable"
    f.on_attempt(2, 2, 41 * S)
    assert f.on_open(2, 45 * S) == (10 * S, 45 * S)
    assert f.symbol_status("AAPL", 46 * S)["state"] == "receiving"


def test_failing_first_connection_also_becomes_unavailable():
    f = FeedState(("AAPL",), TH)
    f.on_attempt(1, 1, 0)
    f.on_closed("ConnectionRefusedError", 1 * S)
    assert f.symbol_status("AAPL", 5 * S)["state"] == "reconnecting"
    assert f.symbol_status("AAPL", 31 * S)["state"] == "unavailable"


def test_recording_failure_is_independent_of_upstream():
    f = opened()
    f.on_frame("AAPL", 1, 1 * S)
    f.on_record_failed("OperationalError: attempt to write a readonly database", 1 * S, backlog=3, dropped=0)
    snap = f.snapshot(2 * S)
    assert snap["symbols"]["AAPL"]["state"] == "receiving"
    assert (snap["recording"]["state"], snap["recording"]["backlog"]) == ("failed", 3)
    f.on_recorded(2_000, 3 * S, 0)
    assert f.snapshot(3 * S)["recording"]["state"] == "ok"


def test_live_collection_off_is_reported_as_off():
    f = FeedState(("AAPL",), TH, live_enabled=False)
    assert f.symbol_status("AAPL", 0)["state"] == "off"
    assert f.snapshot(0)["recording"]["state"] == "off"


def test_backoff_doubles_and_never_exceeds_the_cap():
    assert [backoff_delay(a, TH) for a in range(1, 9)] == [1, 2, 4, 8, 16, 30, 30, 30]
    assert backoff_delay(10, TH, jitter=0.2) == 30
    assert backoff_delay(1, TH, jitter=-0.2) == 0.8
