"""Part 4.2 REST routes: indicators, paper account, backtests (and a test-only synthetic price feed).

  GET  /api/indicators/types                 available types and their settings
  GET  /api/indicators/configs               saved named indicators;  POST to add;  DELETE /{id} to remove
  GET  /api/chart/sma                        saved SMA pair;  PUT {short, long} to change
  GET  /api/indicators/values                SMA pair, crossovers, configured indicators (live or replay cursor)
  GET  /api/paper/accounts                   accounts;  POST {name, starting_cash} to create
  GET  /api/paper/accounts/{id}              cash, positions (valued), orders, fills, P&L history
  POST /api/paper/accounts/{id}/orders       {request_id, symbol, action: buy|sell|close|hold|wait, quantity}
  PUT  /api/paper/accounts/{id}/strategy     SMA crossover auto-trading on/off
  POST /api/backtests                        run a backtest;  GET /api/backtests, /api/backtests/{id}
  POST /api/admin/test-observation           SYNTHETIC price for a disposable test database (LMW_TEST_FEED=1,
                                             replay-only backend, this computer only)
"""

from __future__ import annotations

import json
import sqlite3
import time
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from ..indicators.core import TYPES, SettingsError, validate_pair
from ..indicators.service import (add_config, chart_values, delete_config, get_pair, list_configs, replay_candles,
                                  set_pair)
from ..aggregation.rollup import SUPPORTED_TIMEFRAMES
from ..aggregation.views import candles_for
from ..paper import engine
from ..paper.backtest import BacktestError, run_backtest
from ..paper.live import on_observation
from ..storage.db import connect
from ..storage.writer import write
from ..timeutil import now_us

router = APIRouter(prefix="/api")
LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}


def _ro(st):
    return connect(st.settings.db_path, readonly=True)


def _inst(st, symbol: str):
    inst = st.hub.instruments.get(symbol.upper())
    if inst is None:
        raise HTTPException(404, f"symbol {symbol.upper()} is not in the watchlist")
    return inst


# ---------------------------------------------------------------------------------------------- indicators
@router.get("/indicators/types")
def indicator_types():
    return [t.public() for t in TYPES.values()]


@router.get("/indicators/configs")
def indicator_configs(request: Request):
    conn = _ro(request.app.state)
    try:
        return list_configs(conn)
    finally:
        conn.close()


class ConfigRequest(BaseModel):
    name: str
    type: str
    window: object = None


@router.post("/indicators/configs")
async def new_indicator(request: Request, req: ConfigRequest):
    try:
        return await write(request.app.state, add_config, req.name, req.type, {"window": req.window})
    except SettingsError as exc:
        raise HTTPException(400, str(exc))


@router.delete("/indicators/configs/{config_id}")
async def remove_indicator(request: Request, config_id: int):
    if not await write(request.app.state, delete_config, config_id):
        raise HTTPException(404, f"indicator {config_id} not found")
    return {"deleted": config_id}


@router.get("/chart/sma")
def sma_pair(request: Request):
    conn = _ro(request.app.state)
    try:
        return get_pair(conn)
    finally:
        conn.close()


class PairRequest(BaseModel):
    short: object
    long: object


@router.put("/chart/sma")
async def save_sma_pair(request: Request, req: PairRequest):
    try:
        return await write(request.app.state, set_pair, req.short, req.long)
    except SettingsError as exc:
        raise HTTPException(400, str(exc))


@router.get("/indicators/values")
def indicator_values(request: Request, symbol: str, timeframe: str = "1m", policy: str | None = None,
                     mode: str = "live", cursor: int | None = None, clock_us: int | None = None,
                     short: int | None = None, long: int | None = None):
    st = request.app.state
    if timeframe not in SUPPORTED_TIMEFRAMES:
        raise HTTPException(400, f"timeframe must be one of {', '.join(SUPPORTED_TIMEFRAMES)}")
    inst = _inst(st, symbol)
    pol = policy or inst.default_policy
    conn = _ro(st)
    try:
        pair = get_pair(conn)
        if short is not None or long is not None:
            try:
                s_, l_ = validate_pair(short if short is not None else pair["short"],
                                       long if long is not None else pair["long"])
            except SettingsError as exc:
                raise HTTPException(400, str(exc))
            pair = {"short": s_, "long": l_}
        configs = list_configs(conn)
        lookback = max([pair["long"]] + [c["settings"]["window"] for c in configs])
        if mode == "replay":
            if cursor is None or clock_us is None:
                raise HTTPException(400, "replay values need cursor and clock_us")
            clock_ms = clock_us // 1000
            candles = replay_candles(conn, inst, timeframe, pol, cursor, clock_ms, lookback)
        else:
            clock_ms = now_us() // 1000
            candles = candles_for(st.hub.books[inst.symbol], timeframe, pol)
    finally:
        conn.close()
    out = chart_values(candles, clock_ms, pair, configs)
    out.update(symbol=inst.symbol, timeframe=timeframe, policy=pol, mode=mode, cursor=cursor)
    return out


# ---------------------------------------------------------------------------------------------- paper account
def _prices(st, symbols) -> dict:
    """Latest committed observed price per symbol (the dashboard's valuation of open positions)."""
    out = {}
    for sym in symbols:
        book = st.hub.books.get(sym)
        last = book.last_obs if book is not None else None
        if last is not None and last.price is not None:
            out[sym] = {"price": str(last.price), "obs_id": last.obs_id, "source_time_ms": last.source_time_ms,
                        "source": f"last observed price, observation #{last.obs_id}"}
    return out


@router.get("/paper/accounts")
def paper_accounts(request: Request):
    conn = _ro(request.app.state)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM paper_accounts WHERE kind IN ('live','test') "
                                              "ORDER BY account_id")]
    finally:
        conn.close()


class AccountRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=40)
    starting_cash: str = "10000"


@router.post("/paper/accounts")
async def new_account(request: Request, req: AccountRequest):
    try:
        cash = Decimal(req.starting_cash)
    except InvalidOperation:
        raise HTTPException(400, "starting_cash must be a number")
    if cash <= 0 or cash > Decimal("100000000"):
        raise HTTPException(400, "starting_cash must be between 0 and 100,000,000")
    kind = "test" if request.app.state.settings.test_feed else "live"
    aid = await write(request.app.state, engine.create_account, req.name.strip(), cash, kind, now_us())
    return {"account_id": aid}


@router.get("/paper/accounts/{account_id}")
def paper_account(request: Request, account_id: int):
    st = request.app.state
    conn = _ro(st)
    try:
        syms = [r[0] for r in conn.execute("SELECT symbol FROM paper_positions WHERE account_id = ?", (account_id,))]
        try:
            return engine.account_view(conn, account_id, _prices(st, syms))
        except engine.OrderError as exc:
            raise HTTPException(404, str(exc))
    finally:
        conn.close()


class OrderRequest(BaseModel):
    request_id: str = Field(..., min_length=1, max_length=120)
    symbol: str
    action: str
    quantity: object = None


@router.post("/paper/accounts/{account_id}/orders")
async def paper_order(request: Request, account_id: int, req: OrderRequest):
    st = request.app.state
    inst = _inst(st, req.symbol)
    if req.action in ("hold", "wait"):
        note = ("hold keeps the existing position" if req.action == "hold" else "wait stays in cash")
        return {"order": None, "created": False, "note": f"{req.action}: {note}; no order is created"}
    if req.action not in ("buy", "sell", "close"):
        raise HTTPException(400, "action must be buy, sell, close, hold or wait")
    try:
        order, created = await write(
            st, engine.submit_order, account_id, symbol=inst.symbol, side="buy" if req.action == "buy" else "sell",
            quantity=req.quantity, close_all=req.action == "close", request_id=req.request_id, now_us=now_us(),
            cursor=st.hub.cursor, source="manual")
    except engine.OrderConflict as exc:
        raise HTTPException(409, str(exc))
    except engine.OrderError as exc:
        raise HTTPException(400, str(exc))
    return {"order": order, "created": created,
            "note": None if created else "same request_id: the existing order is returned, nothing new was created"}


class StrategyRequest(BaseModel):
    enabled: bool
    symbol: str = "AAPL"
    short: object = 5
    long: object = 20
    quantity: int = Field(10, ge=1, le=engine.MAX_QUANTITY)


@router.put("/paper/accounts/{account_id}/strategy")
async def paper_strategy(request: Request, account_id: int, req: StrategyRequest):
    st = request.app.state
    inst = _inst(st, req.symbol)
    try:
        s_, l_ = validate_pair(req.short, req.long)
    except SettingsError as exc:
        raise HTTPException(400, str(exc))
    value = {"enabled": req.enabled, "symbol": inst.symbol, "timeframe": "1m", "short": s_, "long": l_,
             "quantity": req.quantity, "enabled_at_ms": int(time.time() * 1000)}

    def save(conn):
        conn.execute("BEGIN IMMEDIATE")
        n = conn.execute("UPDATE paper_accounts SET strategy_json = ? WHERE account_id = ?",
                         (json.dumps(value) if req.enabled else None, account_id)).rowcount
        conn.execute("COMMIT")
        return n

    if not await write(st, save):
        raise HTTPException(404, f"paper account {account_id} not found")
    return value if req.enabled else {"enabled": False}


# ---------------------------------------------------------------------------------------------- backtests
class BacktestRequest(BaseModel):
    symbol: str = "AAPL"
    from_us: int
    to_us: int
    short: object = 5
    long: object = 20
    quantity: int = 10
    starting_cash: str = "10000"


@router.post("/backtests")
async def new_backtest(request: Request, req: BacktestRequest):
    st = request.app.state
    inst = _inst(st, req.symbol)
    try:
        result = await run_in_threadpool(run_backtest, st.settings.db_path, inst, from_us=req.from_us,
                                         to_us=req.to_us, short=req.short, long=req.long, quantity=req.quantity,
                                         starting_cash=req.starting_cash)
    except (BacktestError, SettingsError, InvalidOperation) as exc:
        raise HTTPException(400, str(exc))

    def save(conn):
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute(
            "INSERT INTO backtest_runs (created_at_us, symbol, params_json, summary_json, trades_json, pnl_json, "
            "signals_json, versions_json) VALUES (?,?,?,?,?,?,?,?)",
            (now_us(), inst.symbol, json.dumps(result["params"]), json.dumps(result["summary"]),
             json.dumps({"trades": result["trades"], "fills": result["fills"], "orders": result["orders"]}),
             json.dumps({"pnl": result["pnl"], "equity": result["equity"]}), json.dumps(result["signals"]),
             json.dumps(result["versions"])))
        conn.execute("COMMIT")
        return cur.lastrowid

    result["run_id"] = await write(st, save)
    return result


@router.get("/backtests")
def backtests(request: Request, limit: int = Query(20, ge=1, le=200)):
    conn = _ro(request.app.state)
    try:
        return [{"run_id": r[0], "created_at_us": r[1], "symbol": r[2], "params": json.loads(r[3]),
                 "summary": json.loads(r[4])}
                for r in conn.execute("SELECT run_id, created_at_us, symbol, params_json, summary_json "
                                      "FROM backtest_runs ORDER BY run_id DESC LIMIT ?", (limit,))]
    finally:
        conn.close()


@router.get("/backtests/{run_id}")
def backtest(request: Request, run_id: int):
    conn = _ro(request.app.state)
    try:
        r = conn.execute("SELECT run_id, created_at_us, symbol, params_json, summary_json, trades_json, pnl_json, "
                         "signals_json, versions_json FROM backtest_runs WHERE run_id = ?", (run_id,)).fetchone()
    finally:
        conn.close()
    if r is None:
        raise HTTPException(404, f"backtest {run_id} not found")
    trades, pnl = json.loads(r[5]), json.loads(r[6])
    return {"run_id": r[0], "created_at_us": r[1], "symbol": r[2], "params": json.loads(r[3]),
            "summary": json.loads(r[4]), **trades, **pnl, "signals": json.loads(r[7]), "versions": json.loads(r[8])}


# ---------------------------------------------------------------------------------------------- test feed
class TestObservation(BaseModel):
    symbol: str = "AAPL"
    price: str
    source_time_ms: int | None = None


@router.post("/admin/test-observation")
async def test_observation(request: Request, req: TestObservation):
    """Record one SYNTHETIC observation (provider "fixture") in a disposable test database and process it like a
    live arrival: recorder -> hub -> paper fills. Refused unless LMW_TEST_FEED=1, the live feed is off, and the
    request comes from this computer."""
    st = request.app.state
    host = request.client.host if request.client else ""
    if not st.settings.test_feed or st.collector is not None or host not in LOCAL_HOSTS:
        raise HTTPException(403, "the synthetic test feed is only for disposable test databases "
                                 "(LMW_TEST_FEED=1, LMW_LIVE=0, this computer)")
    inst = _inst(st, req.symbol)
    try:
        Decimal(req.price)
    except InvalidOperation:
        raise HTTPException(400, "price must be a number")
    from ..contracts import Arrival
    from ..provider.fixture import fixture_frame, normalize_fixture_frame
    from ..storage.recorder import Recorder, Store

    def record(conn):
        store = Store(conn)
        rid = getattr(st, "test_recording_id", None)
        if rid is None:
            rid = store.start_recording("fixture", "synthetic_test", [inst.symbol], "test feed", {"test_feed": True})
            st.test_recording_id = rid
        rec = Recorder(conn, rid, normalize_fixture_frame, tuple(st.hub.instruments))
        t = req.source_time_ms or now_us() // 1000
        obs = rec.record(Arrival("fixture", now_us(), None, fixture_frame(inst.symbol, t, req.price, None)))
        return obs

    obs = await write(st, record)
    st.hub.ingest(obs)
    fills = await write(st, on_observation, obs)
    return {"obs_id": obs.obs_id, "price": req.price, "fills": fills, "label": "synthetic test data"}
