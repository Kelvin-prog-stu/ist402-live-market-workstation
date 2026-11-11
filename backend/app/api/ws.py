"""Browser WebSocket at /ws.

Client -> server (JSON)
  {"op": "subscribe", "sub": 7, "symbol": "AAPL", "timeframe": "1m", "policy": "regular"}
  {"op": "replay.start", "sub": 8, "symbol": "AAPL", "timeframe": "1m", "policy": "regular",
   "from_us": ..., "to_us": ..., "speed": 1, "autoplay": true}
  {"op": "replay.control", "sub": 8, "action": "play|pause|step|seek|speed", "to_us": ..., "speed": 5}
  {"op": "replay.stop", "sub": 8}
  {"op": "ping", "t": <browser ms>}

Server -> client
  hello, snapshot, candles, observation, status, feed_event, replay.state,
  replay.empty, resync, pong, error. Every subscription message carries "sub".
"""

from __future__ import annotations

import asyncio
import json
import logging
import time

from fastapi import WebSocket, WebSocketDisconnect

from .. import AGGREGATION_VERSION, APP_VERSION
from ..aggregation.views import candle_at, candles_for, changed_candles
from ..live.hub import SNAPSHOT_LIMIT, Client, Subscription, session_status, validate_request
from ..replay.engine import EmptyReplay, ReplaySession, suggest_ranges
from ..timeutil import now_us

log = logging.getLogger("lmw.ws")
TICK_S = 0.1
STATE_EVERY_S = 0.25


class ReplayRunner:
    def __init__(self, client: Client, session: ReplaySession, sub: Subscription):
        self.client = client
        self.session = session
        self.sub = sub
        self.task: asyncio.Task | None = None

    def _rows(self, candles) -> list[dict]:
        s = self.session
        clock_ms = s.clock_us // 1000
        rows = []
        for c in candles:
            rows.append(c.to_json(clock_ms, s.coverage.ratio(c.start_ms, c.end_ms, s.clock_us), detail=False))
            if c.is_complete(clock_ms):
                self.sub.forming.pop(c.start_ms, None)
            else:
                self.sub.forming[c.start_ms] = c.end_ms
        return rows

    def snapshot(self) -> None:
        s, sub = self.session, self.sub
        sub.forming.clear()
        rows = self._rows(candles_for(s.book, sub.timeframe, sub.policy, limit=SNAPSHOT_LIMIT))
        self.client.send({
            "type": "snapshot", "sub": sub.sub_id, "mode": "replay", "symbol": sub.symbol,
            "timeframe": sub.timeframe, "policy": sub.policy, "cursor": s.cursor, "server_time_us": now_us(),
            "clock_us": s.clock_us, "candles": rows, "instrument": s.instrument.to_dict(),
            "last_obs": s.last_arrival.brief() if s.last_arrival else None, "replay": s.state(),
            "session": session_status(s.instrument, s.clock_us // 1000),
        })

    def push(self, changed: set[int]) -> None:
        s, sub = self.session, self.sub
        rows, removed = [], []
        if changed:
            candles, removed = changed_candles(s.book, changed, sub.timeframe, sub.policy)
            rows = self._rows(candles)
        clock_ms = s.clock_us // 1000
        due = sorted(st for st, end in sub.forming.items() if end <= clock_ms)
        if due:
            closing = [c for c in (candle_at(s.book, sub.timeframe, sub.policy, st) for st in due) if c is not None]
            rows += self._rows(closing)
            for st in due:
                sub.forming.pop(st, None)
        if rows or removed:
            self.client.send({"type": "candles", "sub": sub.sub_id, "mode": "replay", "cursor": s.cursor,
                              "reason": "replay", "candles": rows, "removed": removed})

    def send_state(self) -> None:
        self.client.send({"type": "replay.state", "sub": self.sub.sub_id, "replay": self.session.state(),
                          "events": self.session.events_until_clock(20)})

    async def run(self) -> None:
        last_state = 0.0
        while True:
            await asyncio.sleep(TICK_S)
            s = self.session
            if s.playing:
                was_done = s.done
                changed = s.advance_to(s.clock_us + int(TICK_S * 1_000_000 * s.speed))
                self.push(changed)
                if s.done and not was_done:
                    self.send_state()
            if time.monotonic() - last_state >= STATE_EVERY_S:
                self.send_state()
                last_state = time.monotonic()

    def control(self, msg: dict) -> None:
        s = self.session
        action = msg.get("action")
        if action == "play":
            if s.done:
                s.seek(s.from_us)
                self.snapshot()
            s.playing = True
        elif action == "pause":
            s.playing = False
        elif action == "step":
            s.playing = False
            self.push(s.step())
        elif action == "seek":
            s.playing = False
            s.seek(int(msg["to_us"]))
            self.snapshot()
        elif action == "speed":
            speed = float(msg.get("speed", 1))
            if speed not in ReplaySession.SPEEDS:
                raise ValueError(f"speed must be one of {ReplaySession.SPEEDS}")
            s.speed = speed
        else:
            raise ValueError(f"unknown replay action {action!r}")
        self.send_state()

    def stop(self) -> None:
        if self.task is not None:
            self.task.cancel()


def _origin_allowed(ws: WebSocket) -> bool:
    origin = ws.headers.get("origin")
    if origin is None:  # non-browser clients (tests, scripts) send no Origin
        return True
    return origin in ws.app.state.settings.allowed_origins


async def ws_endpoint(ws: WebSocket) -> None:
    if not _origin_allowed(ws):
        await ws.close(code=1008)
        return
    await ws.accept()
    st = ws.app.state
    hub = st.hub
    client = hub.add_client()

    async def sender():
        try:
            while True:
                msg = await client.queue.get()
                await ws.send_text(json.dumps(msg, separators=(",", ":")))
        except (WebSocketDisconnect, RuntimeError, asyncio.CancelledError):
            pass

    send_task = asyncio.create_task(sender())
    client.send({"type": "hello", "client_id": client.id, "server_time_us": now_us(), "app_version": APP_VERSION,
                 "aggregation_version": AGGREGATION_VERSION, "default_symbol": st.settings.default_symbol,
                 "symbols": list(st.settings.symbols), "live_enabled": st.settings.live_enabled})

    def stop_replay():
        if client.replay is not None:
            client.replay.stop()
            client.replay = None

    try:
        while True:
            text = await ws.receive_text()
            msg: dict = {}
            try:
                msg = json.loads(text)
                if not isinstance(msg, dict):
                    raise ValueError("message must be a JSON object")
                op = msg.get("op")
                sub_id = int(msg.get("sub", 0))
                if op == "ping":
                    client.send({"type": "pong", "t": msg.get("t"), "server_time_us": now_us()})
                elif op == "subscribe":
                    stop_replay()
                    hub.subscribe(client, sub_id, str(msg["symbol"]).upper(), str(msg.get("timeframe", "1m")),
                                  str(msg.get("policy") or hub.instruments[str(msg["symbol"]).upper()].default_policy))
                elif op == "replay.start":
                    stop_replay()
                    symbol = str(msg["symbol"]).upper()
                    tf = str(msg.get("timeframe", "1m"))
                    inst = hub.instruments.get(symbol)
                    if inst is None:
                        raise ValueError(f"symbol {symbol} is not in the watchlist")
                    policy = str(msg.get("policy") or inst.default_policy)
                    validate_request(hub.instruments, symbol, tf, policy)
                    sub = Subscription(sub_id, symbol, tf, policy)
                    client.sub = sub
                    try:
                        session = await asyncio.to_thread(
                            ReplaySession, st.settings.db_path, inst, int(msg["from_us"]), int(msg["to_us"]),
                            float(msg.get("speed", 1)), st.settings.thresholds)
                    except EmptyReplay as exc:
                        client.sub = None
                        client.send({"type": "replay.empty", "sub": sub_id, "message": str(exc),
                                     "suggestions": await asyncio.to_thread(suggest_ranges, st.settings.db_path, symbol)})
                        continue
                    runner = ReplayRunner(client, session, sub)
                    client.replay = runner
                    client.resync_pending = False
                    runner.snapshot()
                    session.playing = bool(msg.get("autoplay", True))
                    runner.send_state()
                    runner.task = asyncio.create_task(runner.run())
                elif op == "replay.control":
                    if client.replay is None or client.replay.sub.sub_id != sub_id:
                        raise ValueError("no active replay for this subscription")
                    client.replay.control(msg)
                elif op == "replay.stop":
                    stop_replay()
                    client.sub = None
                    client.send({"type": "replay.stopped", "sub": sub_id})
                else:
                    raise ValueError(f"unknown op {op!r}")
            except (ValueError, KeyError, TypeError) as exc:
                client.send({"type": "error", "sub": msg.get("sub") if isinstance(msg, dict) else None,
                             "message": str(exc)})
    except WebSocketDisconnect:
        pass
    finally:
        stop_replay()
        hub.remove_client(client)
        send_task.cancel()
