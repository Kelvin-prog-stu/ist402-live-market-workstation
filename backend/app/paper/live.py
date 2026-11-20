"""Live paper trading: fills on committed observations; valuations and SMA crossover orders at candle completion.

- After every committed observation (recorder -> hub), pending orders for that symbol fill at its price
  (``engine.fill_pending``), on the single SQLite writer thread.
- Once a second the app tick checks for newly completed 1-minute candles. For each account with an open position
  in that symbol it records a valuation row at the candle's close. For an account whose SMA crossover strategy is
  on, a confirmed crossover on the newest completed candle submits an order: on "up" buy the configured quantity
  when flat, on "down" close the position. The decision is made at the candle's end with the candles completed by
  then; the order fills at the next observed price (never at the close that produced the signal).
"""

from __future__ import annotations

import json
import logging
import time

from ..aggregation.views import candles_for
from ..indicators.core import crossovers, sma_values
from ..storage.writer import write
from ..timeutil import now_us
from . import engine

log = logging.getLogger("lmw.paper")
DEFAULT_ACCOUNT = "Paper account"
DEFAULT_CASH = "10000"


def ensure_default_account(conn) -> int:
    return engine.create_account(conn, DEFAULT_ACCOUNT, DEFAULT_CASH, "live", now_us())


def on_observation(conn, obs) -> list[dict]:
    """Writer-thread hook: fill pending paper orders at this observation's price."""
    try:
        return engine.fill_pending(conn, obs)
    except Exception:  # paper trading must never break recording
        log.exception("paper fill failed for obs %s", obs.obs_id)
        return []


def strategy_decision(candles: list, short: int, long: int) -> str | None:
    """Signal on the newest completed candle ("up", "down" or None), full-precision crossover rule."""
    closes = [c.close for c in candles]
    sig = crossovers(sma_values(closes, short), sma_values(closes, long))
    return sig[-1] if sig else None


class LiveTrader:
    def __init__(self):
        self.done: dict[tuple, int] = {}  # (account_id, symbol) -> last candle start processed

    async def tick(self, st) -> None:
        from ..storage.db import connect

        conn = connect(st.settings.db_path, readonly=True)
        try:
            accounts = conn.execute("SELECT account_id, strategy_json FROM paper_accounts WHERE kind IN ('live','test')"
                                    ).fetchall()
            open_pos = {(r[0], r[1]) for r in conn.execute(
                "SELECT account_id, symbol FROM paper_positions WHERE shares > 0")}
        finally:
            conn.close()
        clock = int(time.time() * 1000)
        for account_id, strategy_json in accounts:
            strat = json.loads(strategy_json) if strategy_json else None
            symbols = {sym for (a, sym) in open_pos if a == account_id}
            if strat and strat.get("enabled"):
                symbols.add(strat["symbol"])
            for sym in symbols:
                await self._symbol(st, account_id, sym, strat, (account_id, sym) in open_pos, clock)

    async def _symbol(self, st, account_id: int, sym: str, strat: dict | None, has_position: bool, clock: int):
        book = st.hub.books.get(sym)
        if book is None:
            return
        inst = st.hub.instruments[sym]
        candles = [c for c in candles_for(book, "1m", inst.default_policy) if c.end_ms <= clock]
        if not candles:
            return
        last = candles[-1]
        key = (account_id, sym)
        prev = self.done.get(key)
        self.done[key] = last.start_ms
        if prev is None or last.start_ms <= prev:
            return  # first look after start-up, or nothing new: act only on candles completed from now on
        if has_position:
            await write(st, engine.record_valuation, account_id, sym, price=last.close, price_time_ms=last.end_ms,
                        price_source=f"1m close {time.strftime('%H:%M', time.gmtime(last.start_ms / 1000))} UTC",
                        event_key=f"value:{sym}:{last.start_ms}", at_us=now_us())
        if strat and strat.get("enabled") and strat["symbol"] == sym and last.end_ms > strat.get("enabled_at_ms", 0):
            signal = strategy_decision(candles, strat["short"], strat["long"])
            if signal == "up" and not has_position:
                await self._order(st, account_id, sym, "buy", strat["quantity"], False, last, signal, strat)
            elif signal == "down" and has_position:
                await self._order(st, account_id, sym, "sell", None, True, last, signal, strat)

    async def _order(self, st, account_id, sym, side, qty, close_all, candle, signal, strat):
        note = (f"SMA {strat['short']}/{strat['long']} cross {signal} on the 1m candle "
                f"{time.strftime('%H:%M', time.gmtime(candle.start_ms / 1000))} UTC")
        try:
            await write(st, engine.submit_order, account_id, symbol=sym, side=side, quantity=qty, close_all=close_all,
                        request_id=f"strategy:{sym}:1m:{candle.start_ms}:{signal}", now_us=now_us(),
                        cursor=st.hub.cursor, source="strategy", note=note)
        except Exception:
            log.exception("strategy order failed")
