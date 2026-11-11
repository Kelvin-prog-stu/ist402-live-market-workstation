"""Fan-out of committed observations to browser clients.

Snapshot + incremental contract
  * ``subscribe`` builds the snapshot from the in-memory books and queues it in
    the same synchronous step that registers the subscription. Asyncio runs one
    task at a time, so no committed observation can fall between the snapshot
    (cursor N) and the first incremental message (cursor > N).
  * Every message carries the subscription id ``sub``; the browser drops
    messages for any other sub, which discards stale responses after a symbol,
    timeframe or mode change.
  * Each client has a bounded queue. On overflow the queued updates are
    discarded and a ``resync`` message tells the client to resubscribe, so a
    slow client gets a fresh consistent snapshot instead of a silent gap.
  * ``tick`` re-sends candles whose interval has ended by the live clock,
    marking them complete even when no new price arrived.
"""

from __future__ import annotations

import asyncio
import itertools
from collections import deque
from dataclasses import dataclass, field

from ..aggregation.book import SymbolBook
from ..aggregation.rollup import SUPPORTED_TIMEFRAMES
from ..aggregation.views import CoverageIndex, candle_at, candles_for, changed_candles
from ..calendars import next_regular_session, session_for
from ..contracts import Obs
from ..instruments import Instrument
from ..timeutil import ms_to_iso, now_us
from .feed_state import FeedState

QUEUE_MAX = 2000
SNAPSHOT_LIMIT = 3000


class Client:
    _ids = itertools.count(1)

    def __init__(self):
        self.id = next(Client._ids)
        self.queue: asyncio.Queue = asyncio.Queue(maxsize=QUEUE_MAX)
        self.sub: Subscription | None = None
        self.replay = None  # ReplayRunner while in replay mode
        self.resync_pending = False
        self.dropped = 0

    def send(self, msg: dict) -> None:
        if self.resync_pending and msg.get("type") not in ("status", "pong", "hello", "feed_event", "replay.state"):
            return
        try:
            self.queue.put_nowait(msg)
        except asyncio.QueueFull:
            while not self.queue.empty():
                self.queue.get_nowait()
                self.dropped += 1
            self.resync_pending = True
            self.queue.put_nowait({"type": "resync", "sub": self.sub.sub_id if self.sub else None,
                                   "reason": "client queue overflow; resubscribe for a consistent snapshot"})


@dataclass
class Subscription:
    sub_id: int
    symbol: str
    timeframe: str
    policy: str
    forming: dict[int, int] = field(default_factory=dict)  # start_ms -> end_ms sent as forming


def session_status(inst: Instrument, now_ms: int) -> dict:
    if inst.calendar_id == "XNYS":
        current = session_for(now_ms, "XNYS", "regular")
        nxt = next_regular_session(now_ms)
        return {
            "calendar": "XNYS regular session 09:30-16:00 ET",
            "in_regular_session": current is not None,
            "session_close_utc": ms_to_iso(current.close_ms) if current else None,
            "next_open_utc": ms_to_iso(nxt.open_ms) if nxt and not current else None,
            "note": current.note if current else None,
        }
    return {"calendar": "24x7 (UTC days)", "in_regular_session": True, "session_close_utc": None,
            "next_open_utc": None, "note": None}


def validate_request(instruments: dict, symbol: str, timeframe: str, policy: str) -> Instrument:
    if symbol not in instruments:
        raise ValueError(f"symbol {symbol!r} is not in the watchlist ({', '.join(instruments)})")
    if timeframe not in SUPPORTED_TIMEFRAMES:
        raise ValueError(f"timeframe must be one of {', '.join(SUPPORTED_TIMEFRAMES)}")
    inst = instruments[symbol]
    if policy not in inst.session_policies:
        raise ValueError(f"session policy for {symbol} must be one of {', '.join(inst.session_policies)}")
    return inst


class LiveHub:
    def __init__(self, instruments: dict[str, Instrument], feed: FeedState, clock=now_us):
        self.instruments = instruments
        self.books = {s: SymbolBook(i) for s, i in instruments.items()}
        self.feed = feed
        self.clock = clock
        self.cursor = 0
        self.clients: dict[int, Client] = {}
        self.coverage = CoverageIndex()
        self.recent: deque[Obs] = deque(maxlen=300)
        self.events: deque[dict] = deque(maxlen=300)

    # ------------------------------------------------------------- loading
    def load(self, records) -> int:
        n = 0
        for obs in sorted(records, key=lambda o: o.obs_id):
            book = self.books.get(obs.symbol)
            if book is not None:
                book.add(obs)
            self.cursor = max(self.cursor, obs.obs_id)
            self.recent.append(obs)
            n += 1
        return n

    # ------------------------------------------------------------- clients
    def add_client(self) -> Client:
        client = Client()
        self.clients[client.id] = client
        return client

    def remove_client(self, client: Client) -> None:
        self.clients.pop(client.id, None)

    def subscribe(self, client: Client, sub_id: int, symbol: str, timeframe: str, policy: str) -> None:
        inst = validate_request(self.instruments, symbol, timeframe, policy)
        book = self.books[symbol]
        sub = Subscription(sub_id, symbol, timeframe, policy)
        now = self.clock()
        clock_ms = now // 1000
        rows = []
        for c in candles_for(book, timeframe, policy, limit=SNAPSHOT_LIMIT):
            rows.append(c.to_json(clock_ms, self.coverage.ratio(c.start_ms, c.end_ms, now), detail=False))
            if not c.is_complete(clock_ms):
                sub.forming[c.start_ms] = c.end_ms
        # Register and queue the snapshot in one synchronous step (no await in between).
        client.sub = sub
        client.resync_pending = False
        client.send({
            "type": "snapshot", "sub": sub_id, "mode": "live", "symbol": symbol, "timeframe": timeframe,
            "policy": policy, "cursor": self.cursor, "server_time_us": now, "candles": rows,
            "instrument": inst.to_dict(), "last_obs": book.last_obs.brief() if book.last_obs else None,
            "feed": self.feed.snapshot(now), "session": session_status(inst, clock_ms),
        })

    # ------------------------------------------------------------- updates
    def ingest(self, obs: Obs) -> set[int]:
        self.cursor = max(self.cursor, obs.obs_id)
        self.recent.append(obs)
        book = self.books.get(obs.symbol)
        changed = book.add(obs) if book is not None else set()
        now = self.clock()
        for client in list(self.clients.values()):
            sub = client.sub
            if sub is None or client.replay is not None or sub.symbol != obs.symbol:
                continue
            client.send({"type": "observation", "sub": sub.sub_id, "cursor": self.cursor, "obs": obs.brief()})
            if changed:
                self._send_changed(client, sub, book, changed, now, "observation", obs.obs_id)
        return changed

    def _send_changed(self, client: Client, sub: Subscription, book: SymbolBook, minutes, now: int,
                      reason: str, obs_id: int | None = None) -> None:
        candles, removed = changed_candles(book, minutes, sub.timeframe, sub.policy)
        if not candles and not removed:
            return
        clock_ms = now // 1000
        payload = []
        for c in candles:
            payload.append(c.to_json(clock_ms, self.coverage.ratio(c.start_ms, c.end_ms, now), detail=False))
            if c.is_complete(clock_ms):
                sub.forming.pop(c.start_ms, None)
            else:
                sub.forming[c.start_ms] = c.end_ms
        for start in removed:
            sub.forming.pop(start, None)
        client.send({"type": "candles", "sub": sub.sub_id, "mode": "live", "cursor": self.cursor,
                     "reason": reason, "obs_id": obs_id, "candles": payload, "removed": removed})

    def broadcast_event(self, event: dict) -> None:
        self.events.appendleft(event)
        for client in list(self.clients.values()):
            client.send({"type": "feed_event", "event": event})

    def tick(self) -> None:
        now = self.clock()
        clock_ms = now // 1000
        for client in list(self.clients.values()):
            sub = client.sub
            if sub is None or client.replay is not None or not sub.forming:
                continue
            due = sorted(s for s, e in sub.forming.items() if e <= clock_ms)
            if not due:
                continue
            book = self.books[sub.symbol]
            payload = []
            for start in due:
                sub.forming.pop(start, None)
                c = candle_at(book, sub.timeframe, sub.policy, start)
                if c is not None:
                    payload.append(c.to_json(clock_ms, self.coverage.ratio(c.start_ms, c.end_ms, now), detail=False))
            if payload:
                client.send({"type": "candles", "sub": sub.sub_id, "mode": "live", "cursor": self.cursor,
                             "reason": "interval_closed", "candles": payload, "removed": []})
        status = self.feed.snapshot(now)
        sessions = {s: session_status(i, clock_ms) for s, i in self.instruments.items()}
        for client in list(self.clients.values()):
            client.send({"type": "status", "server_time_us": now, "cursor": self.cursor, "feed": status,
                         "sessions": sessions})
