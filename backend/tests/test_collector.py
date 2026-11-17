"""Collector failure behaviour with a scripted fake upstream (SYNTHETIC frames, real SQLite, real asyncio)."""

import asyncio

from app.config import Thresholds
from app.instruments import get_instrument
from app.live.collector import UNREACHABLE_URL, Collector
from app.live.feed_state import FeedState
from app.live.hub import LiveHub
from app.provider.fixture import fixture_frame, normalize_fixture_frame
from app.storage.db import connect, init_db
from app.timeutil import now_us
from conftest import make_settings, ms


class ScriptedStream:
    """Each connection attempt takes the next scripted behaviour: ("refuse",) or ("queue", asyncio.Queue).

    A queue stream yields frames put by the test; putting "DROP" makes the
    connection fail, as a real network drop would.
    """

    script: list = []

    def __init__(self, url, symbols):
        if url == UNREACHABLE_URL:
            self.behaviour = ("refuse",)  # induced outage target: nothing listens there
        else:
            self.behaviour = ScriptedStream.script.pop(0) if ScriptedStream.script else ("refuse",)
        self.closed = asyncio.Event()

    async def open(self):
        if self.behaviour[0] == "refuse":
            raise ConnectionRefusedError("scripted: connection refused")

    async def frames(self):
        q = self.behaviour[1]
        while True:
            getter = asyncio.ensure_future(q.get())
            closer = asyncio.ensure_future(self.closed.wait())
            done, pending = await asyncio.wait({getter, closer}, return_when=asyncio.FIRST_COMPLETED)
            for p in pending:
                p.cancel()
            if closer in done:
                return
            item = getter.result()
            if item == "DROP":
                raise ConnectionError("scripted: connection dropped")
            yield item

    async def close(self):
        self.closed.set()


def frame(t, price, cum):
    return fixture_frame("AAPL", ms(t), price, cum)


def in_order(seen, expected):
    """True when ``expected`` appears in ``seen`` as an ordered subsequence."""
    it = iter(seen)
    return all(any(s == e for s in it) for e in expected)


async def wait_for(pred, timeout=6.0, tick=None):
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while not pred():
        if loop.time() > end:
            raise AssertionError("condition not reached in time")
        if tick:
            await tick()
        await asyncio.sleep(0.02)


def build(tmp_path, **thresholds):
    settings = make_settings(tmp_path, live=True, **thresholds)
    init_db(settings.db_path)
    writer = connect(settings.db_path)
    feed = FeedState(settings.symbols, settings.thresholds)
    hub = LiveHub({"AAPL": get_instrument("AAPL")}, feed)
    col = Collector(settings, writer, hub, feed, ScriptedStream, normalize_fixture_frame, "fixture", "pytest",
                    provenance="synthetic_test")
    return settings, writer, feed, hub, col


def count(settings, sql="SELECT COUNT(*) FROM observations", params=()):
    conn = connect(settings.db_path, readonly=True)
    try:
        return conn.execute(sql, params).fetchone()[0]
    finally:
        conn.close()


def induced_attempts(settings):
    return count(settings, "SELECT COUNT(*) FROM connections WHERE induced = 1 AND url = ?", (UNREACHABLE_URL,))


def kinds(settings):
    conn = connect(settings.db_path, readonly=True)
    try:
        return [r[0] for r in conn.execute("SELECT kind FROM feed_events ORDER BY event_id")]
    finally:
        conn.close()


def test_frames_are_committed_before_the_chart_sees_them(tmp_path):
    async def run():
        q = asyncio.Queue()
        ScriptedStream.script = [("queue", q)]
        settings, writer, feed, hub, col = build(tmp_path)
        await col.start()
        await q.put(frame("2026-11-09T15:00:05Z", "100", 1004))
        await q.put(frame("2026-11-09T15:00:20Z", "103", 1009))
        await wait_for(lambda: hub.cursor >= 2)
        assert count(settings) == 2  # everything the hub applied is already in SQLite
        assert feed.snapshot(now_us())["symbols"]["AAPL"]["state"] == "receiving"
        await col.stop()
        writer.close()

    asyncio.run(run())


def test_upstream_failure_while_browser_stays_connected(tmp_path):
    async def run():
        q1, q2 = asyncio.Queue(), asyncio.Queue()
        ScriptedStream.script = [("queue", q1)]  # after the drop every attempt is refused until q2 is added
        # The test samples states between ticks, so each state must last long enough to be seen even when slow
        # commits delay the sampling: "reconnecting" lasts unavailable_after_s, and with no frame after the
        # reconnect "receiving" lasts quiet_after_s from the open (defaults here are 0.4 s and 0.3 s).
        settings, writer, feed, hub, col = build(tmp_path, unavailable_after_s=1.0, quiet_after_s=2.0,
                                                 stale_after_s=4.0)
        browser = hub.add_client()
        hub.subscribe(browser, 1, "AAPL", "1m", "regular")
        seen = []

        async def tick():
            hub.tick()
            await col.periodic()
            state = feed.snapshot(now_us())["symbols"]["AAPL"]["state"]
            if not seen or seen[-1] != state:
                seen.append(state)

        await col.start()
        await q1.put(frame("2026-11-09T15:00:05Z", "100", 1004))
        await wait_for(lambda: hub.cursor >= 1, tick=tick)
        await q1.put("DROP")
        # Refuse reconnects until UNAVAILABLE was reported and an attempt has failed, then let the next one in.
        # (A fixed count of 12 refusals stood in for "long enough"; with slow commits they outlasted the timeout.)
        await wait_for(lambda: "unavailable" in seen and "connect_failed" in kinds(settings), tick=tick)
        ScriptedStream.script.append(("queue", q2))
        await wait_for(lambda: seen[-1] == "receiving", timeout=8, tick=tick)
        assert in_order(seen, ["receiving", "reconnecting", "unavailable", "receiving"]), seen
        statuses = [m for m in list(browser.queue._queue) if m["type"] == "status"]
        assert any(m["feed"]["upstream"]["state"] == "unavailable" for m in statuses)  # browser kept receiving
        await col.stop()
        ev = kinds(settings)
        for k in ("disconnected", "connect_failed", "reconnect_scheduled", "unavailable", "gap_detected", "recovered"):
            assert k in ev, k
        writer.close()

    asyncio.run(run())


def test_induced_outage_uses_failing_attempts_and_recovers(tmp_path):
    async def run():
        q1, q2 = asyncio.Queue(), asyncio.Queue()
        ScriptedStream.script = [("queue", q1), ("queue", q2)]
        settings, writer, feed, hub, col = build(tmp_path)
        await col.start()
        await q1.put(frame("2026-11-09T15:00:05Z", "100", 1004))
        await wait_for(lambda: hub.cursor >= 1)
        await col.set_outage(True)

        async def tick():
            await col.periodic()

        await wait_for(lambda: feed.is_unavailable(now_us()), tick=tick)
        await col.periodic()  # the app's 1 s tick reports UNAVAILABLE as a feed event
        # Keep the outage on until a reconnect has failed against the unreachable endpoint. "Unavailable" is
        # time-based (0.4 s here), and on a slow disk the collector's own commits can take that long, so ending
        # the outage at "unavailable" alone could skip every induced attempt (seen once on CI).
        await wait_for(lambda: induced_attempts(settings) >= 1, tick=tick)
        await col.set_outage(False)
        await wait_for(lambda: feed.upstream == "open")
        await q2.put(frame("2026-11-09T15:00:20Z", "103", 1009))
        await wait_for(lambda: hub.cursor >= 2)
        await col.stop()
        conn = connect(settings.db_path, readonly=True)
        rows = conn.execute("SELECT kind, induced FROM feed_events ORDER BY event_id").fetchall()
        conn.close()
        assert ("induced_outage_started", 1) in [tuple(r) for r in rows]
        assert ("unavailable", 1) in [tuple(r) for r in rows]
        assert induced_attempts(settings) >= 1
        writer.close()

    asyncio.run(run())


def test_database_write_failure_is_honest_and_backlog_flushes_in_order(tmp_path):
    async def run():
        q = asyncio.Queue()
        ScriptedStream.script = [("queue", q)]
        settings, writer, feed, hub, col = build(tmp_path)
        await col.start()
        await q.put(frame("2026-11-09T15:00:05Z", "100", 1004))
        await wait_for(lambda: hub.cursor >= 1)
        await col.set_record_failure(True)
        for t, p, v in (("15:00:20", "103", 1009), ("15:00:35", "102", 1010), ("15:00:50", "101", 1011)):
            await q.put(frame(f"2026-11-09T{t}Z", p, v))
        await wait_for(lambda: feed.recording.backlog == 3)
        snap = feed.snapshot(now_us())
        assert snap["recording"]["state"] == "failed" and "readonly" in snap["recording"]["error"]
        assert snap["symbols"]["AAPL"]["state"] == "receiving"  # upstream is fine
        assert count(settings) == 1 and hub.cursor == 1  # the chart did not advance on unsaved data
        await col.set_record_failure(False)
        await wait_for(lambda: hub.cursor >= 4)
        conn = connect(settings.db_path, readonly=True)
        got = conn.execute("SELECT price, receipt_time_us FROM observations ORDER BY obs_id").fetchall()
        conn.close()
        assert [r[0] for r in got] == ["100", "103", "102", "101"]
        assert all(a[1] <= b[1] for a, b in zip(got, got[1:]))  # original receipt order and times kept
        assert feed.recording.state == "ok"
        await col.stop()
        ev = kinds(settings)
        assert ev.index("recording_failed") < ev.index("recording_recovered")
        writer.close()

    asyncio.run(run())


# ---------------------------------------------------------------- silent connection watchdog
# Regression for 2026-11-17: the real socket stayed open (pings answered) from 19:50 to 21:52 UTC during the
# regular session while Yahoo sent no data, and the collector waited for the drop before reconnecting.

def test_open_but_silent_connection_is_closed_and_reconnected(tmp_path):
    async def run():
        q1, q2 = asyncio.Queue(), asyncio.Queue()
        ScriptedStream.script = [("queue", q1), ("queue", q2)]
        settings, writer, feed, hub, col = build(tmp_path, silent_reconnect_s=0.4)
        col._expects_updates = lambda now_ms: True  # a watched market is open (independent of today's clock)
        await col.start()
        await q1.put(frame("2026-11-09T15:00:05Z", "100", 1004))
        await wait_for(lambda: hub.cursor >= 1)
        # q1 now stays silent without closing: the watchdog must notice and move to the next connection.
        await wait_for(lambda: "silent_connection" in kinds(settings))
        await wait_for(lambda: feed.upstream == "open" and ScriptedStream.script == [])
        await q2.put(frame("2026-11-09T15:00:20Z", "103", 1009))
        await wait_for(lambda: hub.cursor >= 2)  # data flows again on the new connection
        await col.stop()
        ev = kinds(settings)
        assert in_order(ev, ["connected", "silent_connection", "disconnected", "reconnect_scheduled", "connected"]), ev
        conn = connect(settings.db_path, readonly=True)
        try:
            reason = conn.execute("SELECT close_reason FROM connections ORDER BY connection_id LIMIT 1").fetchone()[0]
            detail = conn.execute("SELECT detail_json FROM feed_events WHERE kind = 'silent_connection'").fetchone()[0]
        finally:
            conn.close()
        assert "silent connection" in reason and '"threshold_s": 0.4' in detail
        assert count(settings) == 2  # nothing invented for the silent interval
        writer.close()

    asyncio.run(run())


def test_quiet_connection_is_kept_when_no_watched_market_is_open(tmp_path):
    async def run():
        q = asyncio.Queue()
        ScriptedStream.script = [("queue", q)]
        settings, writer, feed, hub, col = build(tmp_path, silent_reconnect_s=0.3)
        col._expects_updates = lambda now_ms: False  # e.g. an equity-only watchlist overnight
        await col.start()
        await wait_for(lambda: feed.upstream == "open")
        await asyncio.sleep(1.2)  # four thresholds of silence
        assert feed.upstream == "open" and "silent_connection" not in kinds(settings)
        await col.stop()
        writer.close()

    asyncio.run(run())


def test_steady_frames_keep_the_connection(tmp_path):
    async def run():
        q = asyncio.Queue()
        ScriptedStream.script = [("queue", q)]
        settings, writer, feed, hub, col = build(tmp_path, silent_reconnect_s=0.5)
        col._expects_updates = lambda now_ms: True
        await col.start()
        await wait_for(lambda: feed.upstream == "open")
        for i in range(8):  # one frame every 0.15 s for 1.2 s: never 0.5 s of silence
            await q.put(frame(f"2026-11-09T15:00:{10 + i:02d}Z", "100", 1000 + i))
            await asyncio.sleep(0.15)
        await wait_for(lambda: hub.cursor >= 8)
        assert "silent_connection" not in kinds(settings) and count(settings, "SELECT COUNT(*) FROM connections") == 1
        await col.stop()
        writer.close()

    asyncio.run(run())


def test_session_check_uses_crypto_and_the_nyse_regular_session():
    feed = FeedState(("AAPL",), Thresholds())
    equity = Collector.__new__(Collector)
    equity.hub = LiveHub({"AAPL": get_instrument("AAPL")}, feed)
    both = Collector.__new__(Collector)
    both.hub = LiveHub({"AAPL": get_instrument("AAPL"), "BTC-USD": get_instrument("BTC-USD")}, feed)
    sunday = ms("2026-11-15T15:00:00Z")      # weekend: NYSE closed
    tuesday = ms("2026-11-17T19:50:00Z")     # 14:50 ET, regular session (the observed silence)
    assert equity._expects_updates(tuesday) is True
    assert equity._expects_updates(sunday) is False
    assert both._expects_updates(sunday) is True  # crypto trades every day
