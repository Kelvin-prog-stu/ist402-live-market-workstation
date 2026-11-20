"""SMA crossover backtest over recorded observations (Part 4.2).

Point-in-time rule: recorded arrivals are applied one at a time in ingestion (obs_id) order, as in replay. Before
each arrival is applied, the clock moves to its receipt time and every candle whose interval ended by then is
decided at its end time, using only the arrivals already applied (received before that candle ended). Arrivals that
come later (including late or corrected rows) cannot change a decision already made. An order fills at the next
arrival after the decision (``engine.fill_pending``), never at the close that produced the signal.

Strategy: long-only. "up" crossover while flat -> buy ``quantity`` shares; "down" crossover while holding -> close
the whole position. Execution and accounting use the same engine as the paper account (zero fees, whole shares,
weighted average cost), on an in-memory SQLite copy of the paper tables, so nothing is written to the recording.
Arrivals before ``from_us`` are warm-up only (they build candles and SMAs; no orders).
"""

from __future__ import annotations

import sqlite3
from decimal import Decimal
from pathlib import Path

from .. import AGGREGATION_VERSION, NORMALIZER_VERSION, SCHEMA_VERSION
from ..aggregation.book import SymbolBook
from ..aggregation.views import candles_for
from ..indicators.core import crossovers, fmt, sma_values, validate_pair
from ..storage.db import SCHEMA_PATH, connect
from ..storage.queries import load_observations
from ..timeutil import MINUTE_MS
from . import engine
from .engine import D, s

MAX_SPAN_US = 7 * 86_400 * 1_000_000


class BacktestError(ValueError):
    pass


def _memory_db() -> sqlite3.Connection:
    mem = sqlite3.connect(":memory:", isolation_level=None)
    mem.row_factory = sqlite3.Row
    mem.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    return mem


def run_backtest(db_path: Path, instrument, *, from_us: int, to_us: int, short: int, long: int, quantity: int,
                 starting_cash, policy: str | None = None, warmup_minutes: int | None = None) -> dict:
    short, long = validate_pair(short, long)
    if not isinstance(quantity, int) or isinstance(quantity, bool) or not 1 <= quantity <= engine.MAX_QUANTITY:
        raise BacktestError("quantity must be a whole number of shares, at least 1")
    if to_us <= from_us or to_us - from_us > MAX_SPAN_US:
        raise BacktestError("the period must be positive and at most 7 days")
    cash0 = D(starting_cash)
    if cash0 <= 0:
        raise BacktestError("starting cash must be positive")
    policy = policy or instrument.default_policy
    sym = instrument.symbol
    warm = warmup_minutes if warmup_minutes is not None else (long + 30)
    preroll_ms = from_us // 1000 - warm * MINUTE_MS
    ro = connect(db_path, readonly=True)
    try:
        arrivals = [o for o in load_observations(ro, sym, source_from_ms=preroll_ms - 5 * MINUTE_MS,
                                                 receipt_from_us=preroll_ms * 1000)
                    if o.receipt_time_us <= to_us]
    finally:
        ro.close()
    if not any(o.receipt_time_us >= from_us for o in arrivals):
        raise BacktestError(f"no recorded {sym} observations in the chosen period")

    mem = _memory_db()
    acct = engine.create_account(mem, f"backtest {sym}", cash0, "backtest", from_us)
    book = SymbolBook(instrument)
    decided_until = None  # end_ms of the last candle decided
    signals, equity, gaps = [], [], 0
    first_price = last_price = None
    last_price_ms = None

    def decide(done: list, clock_us: int, trading: bool):
        """Decide on the newest of ``done`` (candles completed by its end, as known now), batch SMAs."""
        nonlocal gaps
        c = done[-1]
        closes = [x.close for x in done]
        ss, ll = sma_values(closes, short), sma_values(closes, long)
        a, b, sig = ss[-1], ll[-1], crossovers(ss, ll)[-1]
        if a is None or b is None:
            gaps += 1
        rec = {"start_ms": c.start_ms, "end_ms": c.end_ms, "close": fmt(c.close), "sma_short": fmt(a),
               "sma_long": fmt(b), "signal": sig, "decided_at_us": clock_us, "trading": trading, "action": None}
        if trading:
            pos = engine._position(mem, acct, sym)
            if pos["shares"] > 0:
                engine.record_valuation(mem, acct, sym, price=c.close, price_time_ms=c.end_ms,
                                        price_source=f"1m close (candle {c.start_ms})",
                                        event_key=f"value:{sym}:{c.start_ms}", at_us=c.end_ms * 1000)
            cash = engine._cash(mem, acct)
            equity.append({"at_ms": c.end_ms, "equity": s(cash + pos["shares"] * D(c.close)),
                           "shares": pos["shares"]})
            pending = mem.execute("SELECT 1 FROM paper_orders WHERE account_id = ? AND status = 'pending'",
                                  (acct,)).fetchone()
            note = f"SMA {short}/{long} cross {sig} decided at candle end {c.end_ms}"
            if sig == "up" and pos["shares"] == 0 and not pending:
                o, _ = engine.submit_order(mem, acct, symbol=sym, side="buy", quantity=quantity, close_all=False,
                                           request_id=f"bt:{c.start_ms}:up", now_us=c.end_ms * 1000,
                                           cursor=book.cursor, source="backtest", note=note)
                rec["action"] = f"buy {quantity} (order {o['order_id']}, {o['status']})"
            elif sig == "down" and pos["shares"] > 0 and not pending:
                o, _ = engine.submit_order(mem, acct, symbol=sym, side="sell", quantity=None, close_all=True,
                                           request_id=f"bt:{c.start_ms}:down", now_us=c.end_ms * 1000,
                                           cursor=book.cursor, source="backtest", note=note)
                rec["action"] = f"close (order {o['order_id']}, {o['status']})"
        signals.append(rec)

    checked_minute = None
    for obs in arrivals:
        clock_ms = obs.receipt_time_us // 1000
        if clock_ms // MINUTE_MS != checked_minute:  # a candle can only complete when the clock crosses a minute
            checked_minute = clock_ms // MINUTE_MS
            done = [c for c in candles_for(book, "1m", policy) if c.end_ms <= clock_ms]
            for i, c in enumerate(done):
                if decided_until is not None and c.end_ms <= decided_until:
                    continue
                decide(done[:i + 1], c.end_ms * 1000, trading=c.end_ms * 1000 >= from_us)
                decided_until = c.end_ms
        book.add(obs)
        if obs.receipt_time_us >= from_us and engine.eligible(obs):
            engine.fill_pending(mem, obs, [acct])
            if first_price is None:
                first_price = D(obs.price)
            last_price, last_price_ms = D(obs.price), obs.source_time_ms

    # Candles that ended by the end of the period but had no later arrival are decided at the period end too
    # (any order they produce stays pending: no later price exists in the period).
    end_ms = to_us // 1000
    done = [c for c in candles_for(book, "1m", policy) if c.end_ms <= end_ms]
    for i, c in enumerate(done):
        if decided_until is not None and c.end_ms <= decided_until:
            continue
        decide(done[:i + 1], c.end_ms * 1000, trading=c.end_ms * 1000 >= from_us)
        decided_until = c.end_ms

    return _summary(mem, acct, sym, cash0, first_price, last_price, last_price_ms, signals, equity, gaps,
                    dict(symbol=sym, from_us=from_us, to_us=to_us, short=short, long=long, quantity=quantity,
                         starting_cash=s(cash0), policy=policy, timeframe="1m", warmup_minutes=warm,
                         arrivals=len(arrivals)))


def _summary(mem, acct, sym, cash0, first_price, last_price, last_price_ms, signals, equity, gaps, params) -> dict:
    view = engine.account_view(mem, acct)
    pos = engine._position(mem, acct, sym)
    cash = engine._cash(mem, acct)
    mark = last_price if last_price is not None else Decimal(0)
    unreal = pos["shares"] * (mark - pos["avg_cost"]) if pos["shares"] else Decimal(0)
    end_equity = cash + pos["shares"] * mark
    fills = list(reversed(view["fills"]))
    trips, open_buy = [], None
    for f in fills:
        if f["side"] == "buy":
            open_buy = f
        elif open_buy is not None:
            pnl = f["quantity"] * (D(f["price"]) - D(open_buy["price"]))
            trips.append({"buy_fill": open_buy["fill_id"], "sell_fill": f["fill_id"], "quantity": f["quantity"],
                          "entry": open_buy["price"], "exit": f["price"], "pnl": s(pnl),
                          "entry_us": open_buy["executed_at_us"], "exit_us": f["executed_at_us"]})
            open_buy = None
    peak, max_dd = None, Decimal(0)
    for e in equity:
        v = D(e["equity"])
        peak = v if peak is None or v > peak else peak
        if peak > 0:
            max_dd = max(max_dd, (peak - v) / peak)
    traded = [x for x in signals if x["trading"]]
    exposure = (sum(1 for e in equity if e["shares"] > 0) / len(equity)) if equity else 0
    summary = {
        "starting_cash": s(cash0), "ending_cash": s(cash), "shares_held": pos["shares"],
        "mark_price": s(last_price), "mark_source_time_ms": last_price_ms,
        "ending_equity": s(end_equity), "return_pct": s(round((end_equity / cash0 - 1) * 100, 4)),
        "realized": s(pos["realized"]), "unrealized": s(unreal),
        "fills": len(fills), "round_trips": len(trips), "wins": sum(1 for t in trips if D(t["pnl"]) > 0),
        "losses": sum(1 for t in trips if D(t["pnl"]) < 0), "max_drawdown_pct": s(round(max_dd * 100, 4)),
        "exposure_pct": round(exposure * 100, 2),
        "buy_and_hold_return_pct": (s(round((last_price / first_price - 1) * 100, 4))
                                    if first_price and last_price else None),
        "candles_decided": len(traded), "crossovers": sum(1 for x in traded if x["signal"]),
        "warmup_gaps": sum(1 for x in traded if x["sma_long"] is None),
        "pending_at_end": sum(1 for o in view["orders"] if o["status"] == "pending"),
        "rejected": sum(1 for o in view["orders"] if o["status"] == "rejected"),
    }
    return {"params": params, "summary": summary, "trades": trips, "fills": fills,
            "orders": list(reversed(view["orders"])), "pnl": list(reversed(view["pnl"])), "signals": signals,
            "equity": equity,
            "versions": {"schema": SCHEMA_VERSION, "aggregation": AGGREGATION_VERSION,
                         "normalizer": NORMALIZER_VERSION}}
