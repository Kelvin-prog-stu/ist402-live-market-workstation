"""Snapshot/increment consistency, interval closing and stale-subscription handling (synthetic data)."""

from app.config import Thresholds
from app.instruments import get_instrument
from app.live.feed_state import FeedState
from app.live.hub import LiveHub
from conftest import mk_obs, ms


class Clock:
    def __init__(self, iso):
        self.us = ms(iso) * 1000

    def __call__(self):
        return self.us

    def set(self, iso):
        self.us = ms(iso) * 1000


def drain(client):
    out = []
    while not client.queue.empty():
        out.append(client.queue.get_nowait())
    return out


def make_hub(clock):
    return LiveHub({"AAPL": get_instrument("AAPL")}, FeedState(("AAPL",), Thresholds()), clock=clock)


BASE = [mk_obs(1, "2026-11-09T14:59:59Z", "99", 1000), mk_obs(2, "2026-11-09T15:00:05Z", "100", 1004)]


def test_snapshot_then_increments_leave_no_gap():
    hub = make_hub(Clock("2026-11-09T15:00:30Z"))
    hub.load(BASE)
    client = hub.add_client()
    hub.subscribe(client, 1, "AAPL", "1m", "regular")
    hub.ingest(mk_obs(3, "2026-11-09T15:00:20Z", "103", 1009))
    msgs = [m for m in drain(client) if m.get("sub") == 1]
    snap = msgs[0]
    assert snap["type"] == "snapshot" and snap["cursor"] == 2
    increments = [m for m in msgs[1:] if m["type"] in ("candles", "observation")]
    assert increments and all(m["cursor"] > snap["cursor"] for m in increments)
    latest = [m for m in msgs if m["type"] == "candles"][-1]["candles"][-1]
    assert (latest["close"], latest["volume"], latest["meta"]["complete"]) == (103.0, 9, False)


def test_interval_closes_without_a_new_message():
    clock = Clock("2026-11-09T15:00:30Z")
    hub = make_hub(clock)
    hub.load(BASE)
    client = hub.add_client()
    hub.subscribe(client, 1, "AAPL", "1m", "regular")
    drain(client)
    hub.tick()
    assert not [m for m in drain(client) if m["type"] == "candles"]
    clock.set("2026-11-09T15:01:00.100Z")
    hub.tick()
    closed = [m for m in drain(client) if m["type"] == "candles"]
    assert closed and closed[0]["reason"] == "interval_closed"
    assert closed[0]["candles"][0]["meta"]["complete"] is True


def test_resubscribing_to_another_timeframe_changes_the_subscription_id():
    hub = make_hub(Clock("2026-11-09T15:00:30Z"))
    hub.load(BASE)
    client = hub.add_client()
    hub.subscribe(client, 1, "AAPL", "1m", "regular")
    hub.subscribe(client, 2, "AAPL", "5m", "regular")
    drain(client)
    hub.ingest(mk_obs(3, "2026-11-09T15:00:20Z", "103", 1009))
    subs = {m.get("sub") for m in drain(client) if m["type"] in ("candles", "observation")}
    assert subs == {2}  # nothing is sent for the old view; the browser drops any stragglers by sub id


def test_five_minute_snapshot_has_coverage_outside_the_six_fields():
    hub = make_hub(Clock("2026-11-09T15:00:30Z"))
    hub.load(BASE)
    client = hub.add_client()
    hub.subscribe(client, 7, "AAPL", "5m", "regular")
    snap = drain(client)[0]
    c = snap["candles"][-1]
    assert c["timestamp"] == "2026-11-09T15:00:00Z"
    assert (c["meta"]["minutes_with_data"], c["meta"]["minutes_expected"]) == (1, 5)


def test_slow_client_gets_resync_instead_of_a_silent_gap(monkeypatch):
    monkeypatch.setattr("app.live.hub.QUEUE_MAX", 4)
    hub = make_hub(Clock("2026-11-09T15:00:30Z"))
    hub.load(BASE)
    client = hub.add_client()
    hub.subscribe(client, 1, "AAPL", "1m", "regular")
    for i in range(3, 12):
        hub.ingest(mk_obs(i, f"2026-11-09T15:00:{10 + i}Z", "100", 1004 + i))
    msgs = drain(client)
    assert msgs[0]["type"] == "resync" and client.resync_pending
    hub.subscribe(client, 2, "AAPL", "1m", "regular")
    snap = drain(client)[0]
    assert snap["type"] == "snapshot" and snap["cursor"] == 11


def test_two_clients_keep_independent_views():
    hub = make_hub(Clock("2026-11-09T15:00:30Z"))
    hub.load(BASE)
    a, b = hub.add_client(), hub.add_client()
    hub.subscribe(a, 1, "AAPL", "1m", "regular")
    hub.subscribe(b, 1, "AAPL", "5m", "all")
    drain(a), drain(b)
    hub.ingest(mk_obs(3, "2026-11-09T15:00:20Z", "103", 1009))
    ca = [m for m in drain(a) if m["type"] == "candles"][-1]["candles"][-1]
    cb = [m for m in drain(b) if m["type"] == "candles"][-1]["candles"][-1]
    assert ca["timestamp"] == "2026-11-09T15:00:00Z" and ca["volume"] == 9
    assert cb["meta"]["minutes_expected"] == 5
