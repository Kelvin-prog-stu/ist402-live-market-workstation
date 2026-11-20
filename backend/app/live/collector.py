"""The single live collector: one upstream connection for the whole watchlist.

Pipeline per frame
  receive -> stamp receipt time -> normalize -> SQLite commit (writer thread)
          -> LiveHub.ingest (aggregation + fan-out to every browser client)

Only committed rows reach the hub, so the chart never shows an observation
the database does not hold. If a commit fails, the arrival waits in a bounded
in-memory backlog (original receipt order and receipt time preserved) and the
recording status turns FAILED; the backlog is flushed first when writes work
again. If the backlog overflows, the oldest arrivals are dropped and counted
in a ``recording_gap`` feed event.

A connection that stays open but delivers no frame for any symbol for
LMW_SILENT_RECONNECT_S while a watched market should be updating (a crypto
symbol, or NYSE in its regular session) is treated as dead: it is closed with a
``silent_connection`` feed event and reconnected like any other drop. (Observed
2026-11-17: the socket answered pings for two hours during the regular session
while Yahoo sent nothing.) The silent interval stays a gap: no rows are invented.

Reconnects use bounded exponential backoff (LMW_BACKOFF_INITIAL_S doubling up
to LMW_BACKOFF_MAX_S, with jitter). The induced-outage test control closes the
real Yahoo socket and points further attempts at ws://127.0.0.1:9/, where
nothing listens, so the reconnect path is exercised with genuine
connection-refused errors until the control is turned off.
"""

from __future__ import annotations

import asyncio
import logging
import random
import sqlite3
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from functools import partial

from ..config import Settings
from ..contracts import Arrival
from ..storage.recorder import Recorder, Store
from ..timeutil import now_us, us_to_iso
from .feed_state import FeedState, backoff_delay
from .hub import LiveHub, session_status

log = logging.getLogger("lmw.collector")

UNREACHABLE_URL = "ws://127.0.0.1:9/"
OPEN_TIMEOUT_S = 15.0
BACKLOG_MAX = 20_000
DB_ERRORS = (sqlite3.Error, OSError)
WATCHDOG_TICK_MAX_S = 5.0


class SilentStream(Exception):
    """The connection is open but no frame arrived for longer than the silence threshold."""

    def __init__(self, last_frame_us: int, silent_s: float):
        super().__init__(f"no frames for {silent_s:.0f} s while a watched market was open (silent connection)")
        self.last_frame_us = last_frame_us
        self.silent_s = silent_s


class Collector:
    def __init__(self, settings: Settings, writer_conn: sqlite3.Connection, hub: LiveHub, feed: FeedState,
                 stream_factory, normalizer, provider: str, client_library: str,
                 provenance: str = "live_stream"):
        self.settings = settings
        self.conn = writer_conn
        self.hub = hub
        self.feed = feed
        self.stream_factory = stream_factory
        self.normalizer = normalizer
        self.provider = provider
        self.client_library = client_library
        self.provenance = provenance
        self.symbols = settings.symbols
        self.writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sqlite-writer")
        self.store = Store(writer_conn)
        self.recorder: Recorder | None = None
        self.recording_id: int | None = None
        self.backlog: deque = deque()
        self.pending_events: deque = deque()
        self.dropped = 0
        self.stopping = False
        self.current_stream = None
        self._wake = asyncio.Event()
        self._events_lock = asyncio.Lock()
        self._task: asyncio.Task | None = None
        self._flushing = False
        self.after_commit = None  # fn(writer_conn, obs) run on the writer thread after each committed row (paper fills)

    # ------------------------------------------------------------------ db
    async def _db(self, fn, *args, **kwargs):
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self.writer, partial(fn, *args, **kwargs))

    async def write(self, fn, *args, **kwargs):
        """Run fn(writer_conn, ...) on the single SQLite writer thread, after any queued observation writes.

        Other tables (decision rows) use this so they never compete with the recorder for the write lock.
        """
        return await self._db(fn, self.conn, *args, **kwargs)

    async def _db_safe(self, fn, *args, **kwargs):
        try:
            return await self._db(fn, *args, **kwargs)
        except DB_ERRORS as exc:
            self._record_failed(exc)
            return None

    def _record_failed(self, exc: Exception) -> None:
        was_failed = self.feed.recording.state == "failed"
        self.feed.on_record_failed(f"{type(exc).__name__}: {exc}", now_us(), len(self.backlog), self.dropped)
        if not was_failed:
            log.error("recording failed: %s", exc)
            self._remember_event("recording_failed", detail={"error": f"{type(exc).__name__}: {exc}"},
                                 induced=self.feed.recording.induced)

    def _remember_event(self, kind: str, *, connection_id=None, symbol=None, detail=None, induced=False) -> dict:
        ev = {"kind": kind, "at_us": now_us(), "connection_id": connection_id, "symbol": symbol,
              "detail": detail or {}, "induced": bool(induced)}
        ev["at_utc"] = us_to_iso(ev["at_us"])
        self.pending_events.append(ev)
        self.hub.broadcast_event(ev)
        return ev

    async def event(self, kind: str, **kw) -> None:
        self._remember_event(kind, **kw)
        await self._flush_events()

    async def _flush_events(self) -> bool:
        # The run loop and the periodic tick both flush; the lock keeps each event written once, in order.
        async with self._events_lock:
            while self.pending_events:
                ev = self.pending_events[0]
                try:
                    await self._db(self.store.feed_event, self.recording_id, ev["kind"], at_us=ev["at_us"],
                                   connection_id=ev["connection_id"], symbol=ev["symbol"], detail=ev["detail"],
                                   induced=ev["induced"])
                except DB_ERRORS as exc:
                    self._record_failed(exc)
                    return False
                self.pending_events.popleft()
            return True

    # ----------------------------------------------------------- lifecycle
    async def start(self) -> None:
        config = {"thresholds": self.settings.public_dict()["thresholds"], "symbols": list(self.symbols),
                  "yahoo_url": self.settings.yahoo_url}
        self.recording_id = await self._db(self.store.start_recording, self.provider, self.provenance,
                                           self.symbols, self.client_library, config)
        self.recorder = Recorder(self.conn, self.recording_id, self.normalizer, self.symbols)
        await self.event("collector_started", detail={"symbols": list(self.symbols),
                                                      "recording_id": self.recording_id})
        self._task = asyncio.create_task(self.run(), name="collector")

    async def stop(self) -> None:
        self.stopping = True
        self._wake.set()
        if self.current_stream is not None:
            await self.current_stream.close()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
        self.feed.on_stopped()
        await self._flush_backlog()
        await self.event("collector_stopped", detail={"recording_id": self.recording_id})
        if self.recording_id is not None:
            await self._db_safe(self.store.end_recording, self.recording_id)
        self.writer.shutdown(wait=True)

    # ------------------------------------------------------------ main loop
    async def run(self) -> None:
        attempt = 0
        while not self.stopping:
            induced = self.feed.induced_outage
            url = UNREACHABLE_URL if induced else self.settings.yahoo_url
            attempt += 1
            started = now_us()
            conn_id = await self._db_safe(self.store.connection_attempt, self.recording_id, attempt, url,
                                          induced, started)
            self.feed.on_attempt(attempt, conn_id, started)
            await self.event("connecting", connection_id=conn_id, induced=induced,
                             detail={"attempt": attempt, "target": "unreachable test endpoint" if induced else "Yahoo"})
            stream = self.stream_factory(url, self.symbols)
            self.current_stream = stream
            opened = False
            reason = "stream ended"
            try:
                await asyncio.wait_for(stream.open(), timeout=OPEN_TIMEOUT_S)
                opened = True
                t_open = now_us()
                if conn_id is not None:
                    await self._db_safe(self.store.connection_opened, conn_id, t_open)
                gap = self.feed.on_open(conn_id, t_open)
                self.hub.coverage.opened(t_open)
                attempt = 0
                await self.event("connected", connection_id=conn_id, detail={"subscribed": list(self.symbols)})
                if gap is not None:
                    await self.event("gap_detected", connection_id=conn_id, detail={
                        "from_utc": us_to_iso(gap[0]), "to_utc": us_to_iso(gap[1]),
                        "seconds": round((gap[1] - gap[0]) / 1e6, 1),
                        "note": "no upstream data was received in this interval"})
                    await self.event("recovered", connection_id=conn_id)
                await self._consume(stream, conn_id, t_open)
                if self.feed.induced_outage:
                    reason = "induced outage (test control)"
                elif self.stopping:
                    reason = "collector stopped"
                else:
                    reason = "server closed the stream"
            except asyncio.CancelledError:
                reason = "collector stopped"
                raise
            except SilentStream as exc:
                reason = str(exc)
                await self.event("silent_connection", connection_id=conn_id, detail={
                    "last_frame_utc": us_to_iso(exc.last_frame_us), "detected_utc": us_to_iso(now_us()),
                    "silent_s": round(exc.silent_s, 1), "threshold_s": self.settings.thresholds.silent_reconnect_s,
                    "note": "socket open but no data for any symbol; closing and reconnecting"})
            except Exception as exc:  # network errors, timeouts, protocol errors
                reason = f"{type(exc).__name__}: {exc}"[:300]
                if self.feed.induced_outage and not opened:
                    reason = f"induced outage (test): {reason}"
            finally:
                await stream.close()
                self.current_stream = None
                t_close = now_us()
                if conn_id is not None:
                    await self._db_safe(self.store.connection_closed, conn_id, t_close,
                                        reason if opened else f"attempt failed: {reason}")
                if opened:
                    self.hub.coverage.closed(t_close)
                self.feed.on_closed(reason, t_close)
                if not self.stopping:
                    caused_by_test = induced or self.feed.induced_outage
                    await self.event("disconnected" if opened else "connect_failed", connection_id=conn_id,
                                     induced=caused_by_test, detail={"reason": reason})
            if self.stopping:
                break
            if induced and not self.feed.induced_outage:
                attempt = 0  # the test ended while this attempt was failing: retry Yahoo at once
                self._wake.clear()
                continue
            delay = backoff_delay(max(attempt, 1), self.settings.thresholds, jitter=random.uniform(-0.2, 0.2))
            self.feed.on_retry(delay, now_us())
            await self.event("reconnect_scheduled", detail={"delay_s": round(delay, 2), "attempt": attempt},
                             induced=self.feed.induced_outage)
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=delay)
            except asyncio.TimeoutError:
                pass
            self._wake.clear()

    async def _consume(self, stream, conn_id: int | None, opened_us: int) -> None:
        """Read frames until the stream ends, a test control/stop interrupts, or the silence watchdog fires."""
        limit = self.settings.thresholds.silent_reconnect_s
        tick = min(WATCHDOG_TICK_MAX_S, limit / 3) if limit > 0 else None
        frames = stream.frames().__aiter__()
        last_frame_us = opened_us
        while True:
            pending = asyncio.ensure_future(frames.__anext__())
            try:
                while True:
                    done, _ = await asyncio.wait({pending}, timeout=tick)
                    if done:
                        break
                    now = now_us()
                    silent_s = (now - last_frame_us) / 1e6
                    if silent_s >= limit and self._expects_updates(now // 1000):
                        raise SilentStream(last_frame_us, silent_s)
            except BaseException:
                pending.cancel()
                raise
            try:
                raw = pending.result()
            except StopAsyncIteration:
                return
            last_frame_us = now_us()
            await self._handle_frame(raw, last_frame_us, conn_id)
            if self.feed.induced_outage or self.stopping:
                return

    def _expects_updates(self, now_ms: int) -> bool:
        """True when at least one watched market should be producing updates now."""
        return any(session_status(inst, now_ms)["in_regular_session"] for inst in self.hub.instruments.values())

    async def _handle_frame(self, raw: str, receipt_us: int, conn_id: int | None) -> None:
        arrival = Arrival(self.provider, receipt_us, conn_id, raw)
        norm = self.normalizer(raw, receipt_us, self.symbols)
        valid = norm.invalid_reason is None
        self.feed.on_frame(norm.symbol, norm.source_time_ms if valid else None, receipt_us,
                           norm.price if valid else None)
        if self.backlog and not await self._flush_backlog():
            self._buffer(arrival, norm)
            return
        try:
            obs = await self._db(self.recorder.record, arrival, norm)
        except DB_ERRORS as exc:
            self._buffer(arrival, norm)
            self._record_failed(exc)
            return
        done = now_us()
        self.feed.on_recorded(done - receipt_us, done, 0)
        self.hub.ingest(obs)
        await self._after(obs)

    async def _after(self, obs) -> None:
        if self.after_commit is None:
            return
        try:
            await self._db(self.after_commit, self.conn, obs)
        except Exception:  # paper trading must never break recording
            log.exception("after-commit hook failed for obs %s", obs.obs_id)

    def _buffer(self, arrival: Arrival, norm) -> None:
        self.backlog.append((arrival, norm))
        while len(self.backlog) > BACKLOG_MAX:
            self.backlog.popleft()
            self.dropped += 1
        self.feed.recording.backlog = len(self.backlog)
        self.feed.recording.dropped = self.dropped

    async def _flush_backlog(self) -> bool:
        if self._flushing:
            return False
        self._flushing = True
        try:
            if not self.backlog and not self.pending_events:
                return True
            was_failed = self.feed.recording.state == "failed"
            flushed = 0
            last_receipt = None
            while self.backlog:
                arrival, norm = self.backlog[0]
                try:
                    obs = await self._db(self.recorder.record, arrival, norm)
                except DB_ERRORS as exc:
                    self._record_failed(exc)
                    return False
                self.backlog.popleft()
                flushed += 1
                last_receipt = arrival.receipt_time_us
                self.feed.recording.committed += 1
                self.hub.ingest(obs)
                await self._after(obs)
            if not await self._flush_events():
                return False
            done = now_us()
            if last_receipt is not None:
                self.feed.recording.committed -= 1  # on_recorded counts the last one
                self.feed.on_recorded(done - last_receipt, done, 0)
            if was_failed:
                detail = {"flushed_from_backlog": flushed, "dropped": self.dropped}
                if self.dropped:
                    await self.event("recording_gap", detail={"dropped_arrivals": self.dropped})
                    self.dropped = 0
                await self.event("recording_recovered", detail=detail, induced=self.feed.recording.induced)
            return True
        finally:
            self._flushing = False

    async def periodic(self) -> None:
        """Called by the app tick: retry failed writes and report UNAVAILABLE once."""
        if (self.backlog or self.pending_events) and not self.feed.recording.induced:
            await self._flush_backlog()
        now = now_us()
        if self.feed.is_unavailable(now) and not self.feed.unavailable_reported:
            self.feed.unavailable_reported = True
            await self.event("unavailable", induced=self.feed.induced_outage, detail={
                "down_since_utc": us_to_iso(self.feed.down_since_us),
                "threshold_s": self.settings.thresholds.unavailable_after_s,
                "last_error": self.feed.last_error})

    # -------------------------------------------------------- test controls
    async def set_outage(self, enabled: bool) -> None:
        if enabled == self.feed.induced_outage:
            return
        if enabled:
            await self.event("induced_outage_started", induced=True, detail={
                "note": "INDUCED FAILURE TEST: the Yahoo socket is closed and reconnects target an unreachable "
                        "local endpoint until the control is turned off"})
            self.feed.induced_outage = True
            if self.current_stream is not None:
                await self.current_stream.close()
        else:
            self.feed.induced_outage = False
            await self.event("induced_outage_ended", induced=True, detail={"note": "reconnecting to Yahoo now"})
            self._wake.set()

    async def set_record_failure(self, enabled: bool) -> None:
        """Induced test: make the writer connection read-only so real INSERTs fail."""
        if enabled == self.feed.recording.induced:
            return
        if enabled:
            await self.event("induced_recording_failure_started", induced=True,
                             detail={"note": "INDUCED FAILURE TEST: PRAGMA query_only=ON on the writer"})
            self.feed.recording.induced = True
            await self._db(self.conn.execute, "PRAGMA query_only = ON")
        else:
            await self._db(self.conn.execute, "PRAGMA query_only = OFF")
            await self._flush_backlog()  # recovery events are still labelled induced
            self.feed.recording.induced = False
            await self.event("induced_recording_failure_ended", induced=True)
