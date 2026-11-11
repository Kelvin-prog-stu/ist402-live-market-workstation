"""Replay parity and isolation (SYNTHETIC recording in a disposable database)."""

import hashlib
import sqlite3

import pytest

from app.aggregation.book import build_book
from app.instruments import get_instrument
from app.replay.engine import EmptyReplay, ReplaySession
from app.storage.db import connect
from app.storage.queries import load_observations
from conftest import FixtureRecorder, ms

AAPL = get_instrument("AAPL")

# The worked example from test_volume.py, recorded with explicit receipt times,
# plus a provider-identified correction of the 15:02:45 print.
SCRIPT = [
    ("2026-11-09T14:59:59Z", "99.00", 1000, "2026-11-09T15:00:00.500Z", {}),
    ("2026-11-09T15:00:05Z", "100.00", 1004, "2026-11-09T15:00:06Z", {}),
    ("2026-11-09T15:00:50Z", "101.00", 1011, "2026-11-09T15:00:51Z", {}),
    ("2026-11-09T15:01:10Z", "102.00", 1015, "2026-11-09T15:01:11Z", {}),
    ("2026-11-09T15:01:40Z", "101.50", 1020, "2026-11-09T15:01:41Z", {}),
    ("2026-11-09T15:02:30Z", "103.00", 1030, "2026-11-09T15:02:31Z", {}),
    ("2026-11-09T15:01:55Z", "104.50", 1026, "2026-11-09T15:02:40Z", {}),  # late
    ("2026-11-09T15:02:45Z", "102.00", 1034, "2026-11-09T15:02:46Z", {"event_id": "E9"}),
    ("2026-11-09T15:02:45Z", "102.50", 1034, "2026-11-09T15:03:20Z", {"event_id": "E9-C", "corrects": "E9"}),
]


@pytest.fixture
def recorded(db_path):
    rec = FixtureRecorder(db_path)
    obs = [rec.send(t, p, v, recv=r, **kw) for t, p, v, r, kw in SCRIPT]
    rec.close()
    return obs


def candle_key(candles):
    return [(c.start_ms, str(c.open), str(c.high), str(c.low), str(c.close), c.volume, c.volume_status)
            for c in candles]


def session(db_path, start="2026-11-09T15:00:00Z", end="2026-11-09T15:05:00Z"):
    return ReplaySession(db_path, AAPL, ms(start) * 1000, ms(end) * 1000)


def test_replay_matches_live_aggregation_at_every_cursor(db_path, recorded):
    conn = connect(db_path, readonly=True)
    try:
        for obs in recorded:
            live = build_book(AAPL, load_observations(conn, "AAPL", upto_obs_id=obs.obs_id))
            rs = session(db_path)
            rs.advance_to(obs.receipt_time_us)
            assert rs.cursor == obs.obs_id
            assert candle_key(rs.book.candles("regular")) == candle_key(live.candles("regular"))
    finally:
        conn.close()


def test_late_arrival_appears_only_when_replay_reaches_its_original_arrival(db_path, recorded):
    rs = session(db_path)
    rs.advance_to(ms("2026-11-09T15:02:39Z") * 1000)
    c = rs.book.minute_candle(ms("2026-11-09T15:01:00Z"), "regular")
    assert (str(c.high), c.volume) == ("102.00", 9)
    rs.advance_to(ms("2026-11-09T15:02:40Z") * 1000)
    c = rs.book.minute_candle(ms("2026-11-09T15:01:00Z"), "regular")
    assert (str(c.high), c.volume) == ("104.50", 15)


def test_correction_is_applied_at_its_arrival_and_original_is_kept(db_path, recorded):
    rs = session(db_path)
    rs.advance_to(ms("2026-11-09T15:03:00Z") * 1000)
    assert str(rs.book.minute_candle(ms("2026-11-09T15:02:00Z"), "regular").close) == "102.00"
    rs.advance_to(ms("2026-11-09T15:03:20Z") * 1000)
    c = rs.book.minute_candle(ms("2026-11-09T15:02:00Z"), "regular")
    assert str(c.close) == "102.50" and c.late_revision == 1


def test_step_releases_one_arrival_and_seek_back_rebuilds_the_same_state(db_path, recorded):
    rs = session(db_path)
    before = rs.released if hasattr(rs, "released") else rs.idx
    rs.step()
    assert rs.idx == before + 1
    rs.advance_to(ms("2026-11-09T15:05:00Z") * 1000)
    final = candle_key(rs.book.candles("regular"))
    rs.seek(ms("2026-11-09T15:01:30Z") * 1000)
    fresh = session(db_path)
    fresh.advance_to(ms("2026-11-09T15:01:30Z") * 1000)
    assert candle_key(rs.book.candles("regular")) == candle_key(fresh.book.candles("regular"))
    rs.seek(ms("2026-11-09T15:05:00Z") * 1000)
    assert candle_key(rs.book.candles("regular")) == final


def test_preroll_supplies_the_volume_baseline_before_the_selected_start(db_path, recorded):
    rs = session(db_path, start="2026-11-09T15:00:30Z")  # 14:59:59 row was received before the start
    rs.advance_to(ms("2026-11-09T15:01:00Z") * 1000)
    c = rs.book.minute_candle(ms("2026-11-09T15:00:00Z"), "regular")
    assert (c.volume, c.volume_status) == (11, "derived")


def test_replay_never_writes_to_the_recording(db_path, recorded):
    digest = hashlib.sha256(db_path.read_bytes()).hexdigest()
    rs = session(db_path)
    rs.advance_to(ms("2026-11-09T15:05:00Z") * 1000)
    rs.seek(ms("2026-11-09T15:00:30Z") * 1000)
    assert hashlib.sha256(db_path.read_bytes()).hexdigest() == digest
    ro = connect(db_path, readonly=True)
    with pytest.raises(sqlite3.OperationalError):
        ro.execute("DELETE FROM observations")
    ro.close()


def test_empty_selection_is_reported(db_path, recorded):
    with pytest.raises(EmptyReplay, match="no recorded observations for AAPL"):
        session(db_path, start="2026-11-10T15:00:00Z", end="2026-11-10T15:05:00Z")


def test_replayed_status_uses_recorded_connections_and_the_replay_clock(db_path, recorded):
    conn = connect(db_path)
    t0 = ms("2026-11-09T14:59:00Z") * 1000
    conn.execute("INSERT INTO connections (recording_id, attempt, url, started_at_us, opened_at_us, closed_at_us, "
                 "close_reason) VALUES (1, 1, 'fixture', ?, ?, ?, 'scripted drop')",
                 (t0, t0, ms("2026-11-09T15:03:30Z") * 1000))
    conn.close()
    rs = session(db_path, end="2026-11-09T15:05:00Z")
    rs.advance_to(ms("2026-11-09T15:01:45Z") * 1000)  # 4 s after the 15:01:41 arrival
    assert rs.feed_status()["state"] == "receiving"
    rs.advance_to(ms("2026-11-09T15:02:00Z") * 1000)  # 19 s without an arrival: quiet, not closed
    assert rs.feed_status()["state"] == "quiet"
    rs.advance_to(ms("2026-11-09T15:03:40Z") * 1000)
    assert rs.feed_status()["state"] == "reconnecting"
    rs.advance_to(ms("2026-11-09T15:04:10Z") * 1000)  # 40 s after the drop, threshold 30 s
    assert rs.feed_status()["state"] == "unavailable"
