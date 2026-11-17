"""Recorder classification and persistence (course prompt 6). SYNTHETIC TEST DATA in a disposable database."""

import hashlib
import json

from app import SCHEMA_VERSION
from app.aggregation.book import build_book
from app.instruments import get_instrument
from app.provider.fixture import fixture_frame
from app.storage.db import connect
from app.storage.queries import load_observations
from conftest import FixtureRecorder, ms


def rows(conn):
    return [dict(r) for r in conn.execute("SELECT * FROM observations ORDER BY obs_id")]


def test_same_observation_twice_is_an_exact_repeat(fixture_recorder):
    a = fixture_recorder.send("2026-11-09T15:00:05Z", "100.00", 1004, recv="2026-11-09T15:00:06Z")
    b = fixture_recorder.send("2026-11-09T15:00:05Z", "100.00", 1004, recv="2026-11-09T15:00:07Z")
    assert (a.classification, b.classification, b.duplicate_of) == ("original", "exact_repeat", a.obs_id)
    stored = rows(fixture_recorder.conn)
    assert len(stored) == 2  # the repeat is kept with its own receipt time
    assert stored[1]["receipt_time_us"] - stored[0]["receipt_time_us"] == 1_000_000
    # How a reader avoids counting the repeat twice:
    n = fixture_recorder.conn.execute(
        "SELECT COUNT(*) FROM observations WHERE classification != 'exact_repeat'").fetchone()[0]
    assert n == 1


def test_changed_value_with_same_source_time_is_kept_as_distinct(fixture_recorder):
    a = fixture_recorder.send("2026-11-09T15:00:05Z", "100.00", 1004, recv="2026-11-09T15:00:06Z")
    b = fixture_recorder.send("2026-11-09T15:00:05Z", "100.05", 1006, recv="2026-11-09T15:00:06.500Z")
    assert b.classification == "original" and b.supersedes is None
    assert b.same_time_distinct is True
    note = fixture_recorder.conn.execute(
        "SELECT classification_note FROM observations WHERE obs_id = ?", (b.obs_id,)).fetchone()[0]
    assert f"obs {a.obs_id}" in note


def test_identified_correction_supersedes_and_keeps_the_original(fixture_recorder):
    orig = fixture_recorder.send("2026-11-09T15:00:20Z", "103.00", 1009, recv="2026-11-09T15:00:21Z",
                                 event_id="T-7")
    fix = fixture_recorder.send("2026-11-09T15:00:20Z", "102.80", 1009, recv="2026-11-09T15:01:30Z",
                                event_id="T-7-C1", corrects="T-7")
    again = fixture_recorder.send("2026-11-09T15:00:20Z", "102.90", 1009, recv="2026-11-09T15:02:00Z",
                                  event_id="T-7-C2", corrects="T-7")
    assert (fix.classification, fix.supersedes, fix.revision) == ("revision", orig.obs_id, 1)
    assert (again.supersedes, again.revision) == (fix.obs_id, 2)
    stored = rows(fixture_recorder.conn)
    assert [r["price"] for r in stored] == ["103.00", "102.80", "102.90"]  # originals retained
    book = build_book(get_instrument("AAPL"), load_observations(fixture_recorder.conn, "AAPL"))
    c = book.minute_candle(ms("2026-11-09T15:00:00Z"), "regular")
    assert str(c.close) == "102.90" and c.close_obs_id == again.obs_id


def test_late_arrival_is_flagged_with_how_late(fixture_recorder):
    fixture_recorder.send("2026-11-09T15:00:50Z", "101", 1011, recv="2026-11-09T15:00:51Z")
    late = fixture_recorder.send("2026-11-09T15:00:20Z", "103", 1009, recv="2026-11-09T15:00:52Z")
    assert late.arrived_late is True and late.late_by_ms == 30_000


def test_invalid_values_are_quarantined_with_a_reason(fixture_recorder):
    bad_price = fixture_recorder.send("2026-11-09T15:00:20Z", "-1", 1000, recv="2026-11-09T15:00:21Z")
    other = fixture_recorder.send("2026-11-09T15:00:20Z", "10", 1000, recv="2026-11-09T15:00:21Z", symbol="ZZZZ")
    junk = fixture_recorder.send_raw("not json at all", recv="2026-11-09T15:00:22Z")
    no_time = fixture_recorder.send_raw(json.dumps({"fixture": "synthetic", "symbol": "AAPL", "price": "5"}),
                                        recv="2026-11-09T15:00:23Z")
    reasons = [(o.validity, o.classification, o.invalid_reason) for o in (bad_price, other, junk, no_time)]
    assert reasons == [
        ("invalid", "quarantined", "non_positive_price"),
        ("invalid", "quarantined", "unsubscribed_symbol"),
        ("invalid", "quarantined", "frame_not_json"),
        ("invalid", "quarantined", "missing_source_time"),
    ]
    raw = fixture_recorder.conn.execute("SELECT raw_frame FROM observations WHERE obs_id = ?", (junk.obs_id,)).fetchone()[0]
    assert raw == "not json at all"


def test_rows_are_append_only_and_survive_a_restart(db_path):
    rec = FixtureRecorder(db_path)
    rec.send("2026-11-09T15:00:05Z", "100", 1004, recv="2026-11-09T15:00:06Z")
    rec.send("2026-11-09T15:00:05Z", "100", 1004, recv="2026-11-09T15:00:07Z")
    first = hashlib.sha256(json.dumps(rows(rec.conn), sort_keys=True).encode()).hexdigest()
    rec.send("2026-11-09T15:00:50Z", "101", 1011, recv="2026-11-09T15:00:51Z")
    after = rows(rec.conn)
    assert hashlib.sha256(json.dumps(after[:2], sort_keys=True).encode()).hexdigest() == first
    rec.close()
    conn = connect(db_path, readonly=True)  # "restart": a new process would open the same file
    try:
        assert rows(conn) == after
        assert conn.execute("SELECT value FROM schema_info WHERE key='schema_version'").fetchone()[0] == str(SCHEMA_VERSION)
    finally:
        conn.close()


def test_rows_left_open_by_a_killed_process_are_closed_at_the_last_receipt(db_path):
    rec = FixtureRecorder(db_path)
    conn_id = rec.store.connection_attempt(rec.recording_id, 1, "fixture", False, at_us=ms("2026-11-09T15:00:00Z") * 1000)
    rec.store.connection_opened(conn_id, ms("2026-11-09T15:00:00Z") * 1000)
    from app.contracts import Arrival

    rec.recorder.record(Arrival("fixture", ms("2026-11-09T15:00:06Z") * 1000, conn_id,
                                fixture_frame("AAPL", ms("2026-11-09T15:00:05Z"), "100", 1004)))
    # The process is killed here: no connection_closed / end_recording ever runs.
    from app.storage.recorder import Store

    assert Store(rec.conn).close_dangling(ms("2026-11-09T16:00:00Z") * 1000) == {"connections_closed": 1,
                                                                                "recordings_ended": 1}
    closed, reason = rec.conn.execute("SELECT closed_at_us, close_reason FROM connections").fetchone()
    assert closed == ms("2026-11-09T15:00:06Z") * 1000 and "estimated" in reason
    assert rec.conn.execute("SELECT kind FROM feed_events").fetchall()[-1][0] == "previous_run_reconciled"
    assert Store(rec.conn).close_dangling(0) == {"connections_closed": 0, "recordings_ended": 0}  # idempotent
    rec.close()


def test_fixture_frames_are_labelled_synthetic():
    body = json.loads(fixture_frame("AAPL", 1, "1"))
    assert body["fixture"] == "synthetic"
