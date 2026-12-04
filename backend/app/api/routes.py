"""REST routes. Handlers stay thin: validation here, logic in the modules below."""

from __future__ import annotations

import logging
import sqlite3
from contextlib import contextmanager

from fastapi import APIRouter, Body, HTTPException, Query, Request, Response

from .. import AGGREGATION_VERSION, APP_VERSION, NORMALIZER_VERSION, SCHEMA_VERSION
from .chat import chat_key_configured
from ..decisions.flow import DecisionFlowError, DecisionRequest, assess_capture
from ..decisions.service import decision_image, get_decision, list_decisions
from ..aggregation.rollup import SUPPORTED_TIMEFRAMES, bucket_for, rollup
from ..aggregation.views import CoverageIndex, candles_for, counter_day_bounds, inspect_candle
from ..csv_history import CSV_CALENDAR, CsvFormatError, load_csv_candles
from ..live.hub import session_status, validate_request
from ..storage.db import connect
from ..storage.queries import (connections_between, feed_events, list_recordings, load_observations,
                               observation_row, row_to_obs, OBS_COLUMNS)
from ..timeutil import MINUTE_MS, now_us

router = APIRouter(prefix="/api")
log = logging.getLogger("lmw")
SIX = ("timestamp", "open", "high", "low", "close", "volume")
LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}


def _resolve(st, symbol: str, timeframe: str, policy: str | None):
    sym = symbol.upper()
    inst = st.hub.instruments.get(sym)
    if inst is None:
        raise HTTPException(404, f"symbol {sym} is not in the watchlist ({', '.join(st.hub.instruments)})")
    pol = policy or inst.default_policy
    try:
        validate_request(st.hub.instruments, sym, timeframe, pol)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return inst, pol


@contextmanager
def reader(request: Request):
    conn = connect(request.app.state.settings.db_path, readonly=True)
    try:
        yield conn
    finally:
        conn.close()


@router.get("/health")
def health(request: Request):
    st = request.app.state
    now = now_us()
    db = {"path": str(st.settings.db_path), "reachable": False}
    try:
        with reader(request) as conn:
            db["observations"] = conn.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
            db["schema_version"] = int(conn.execute(
                "SELECT value FROM schema_info WHERE key='schema_version'").fetchone()[0])
            db["reachable"] = True
    except (sqlite3.Error, OSError, TypeError) as exc:
        db["error"] = f"{type(exc).__name__}: {exc}"
    feed = st.feed.snapshot(now)
    return {
        "status": "ok" if db["reachable"] else "degraded",
        "app_version": APP_VERSION,
        "schema_version": SCHEMA_VERSION,
        "aggregation_version": AGGREGATION_VERSION,
        "normalizer_version": NORMALIZER_VERSION,
        "mode": "live" if st.settings.live_enabled else "replay-only (LMW_LIVE=0)",
        "symbols": list(st.settings.symbols),
        "db": db,
        "upstream": feed["upstream"]["state"],
        "recording": feed["recording"]["state"],
        "credentials": {"required": False,
                        "note": "The Yahoo stream is used without a login. Only the optional Decision API uses a key."},
        "decisions": {"provider": st.decision_provider.name, "model": st.settings.decision_model,
                      "configured": "yes" if st.decision_provider.configured() else "no"},
        "chat": {"agent": "BabyBot", "provider": "openai (Responses API)", "model": st.settings.agent_model,
                 "configured": "yes" if chat_key_configured() else "no",
                 "history": "backend RAM by conversation ID (cleared on restart)"},
        "voice": {"provider": st.voice_provider.name, "model": st.settings.voice_model,
                  "configured": "yes" if st.voice_provider.configured() else "no"},
        "scripted_model": bool(getattr(st, "fake_model", False)),
        "server_time_us": now,
    }


@router.get("/instruments")
def instruments(request: Request):
    st = request.app.state
    now_ms = now_us() // 1000
    return [dict(st.hub.instruments[s].to_dict(), session=session_status(st.hub.instruments[s], now_ms),
                 default=(s == st.settings.default_symbol)) for s in st.settings.symbols]


@router.get("/status")
def status(request: Request):
    st = request.app.state
    now = now_us()
    snap = st.feed.snapshot(now)
    snap["cursor"] = st.hub.cursor
    snap["sessions"] = {s: session_status(i, now // 1000) for s, i in st.hub.instruments.items()}
    return snap


@router.get("/history")
def history(request: Request, symbol: str = "SAMPLE", timeframe: str = "1m", source: str = "csv",
            policy: str | None = None, include_meta: bool = False, limit: int = Query(2000, ge=1, le=10000)):
    """Course format: a JSON array ordered by timestamp with the six CSV fields.

    ``source=csv`` serves the synthetic sample file; ``source=recorded`` serves
    candles aggregated from the recorded Yahoo observations. ``include_meta=true``
    adds completion, coverage and provenance in a separate ``meta`` object.
    """
    st = request.app.state
    if timeframe not in SUPPORTED_TIMEFRAMES:
        raise HTTPException(400, f"timeframe must be one of {', '.join(SUPPORTED_TIMEFRAMES)}")
    clock_us = now_us()
    if source == "csv":
        try:
            base = load_csv_candles(st.settings.csv_path)
        except (CsvFormatError, OSError) as exc:
            raise HTTPException(500, f"CSV could not be read: {exc}")
        pol = policy or "regular"
        if pol not in ("regular", "all"):
            raise HTTPException(400, "policy must be regular or all")
        candles = rollup(base, timeframe, CSV_CALENDAR, pol)
        coverage = None
    elif source == "recorded":
        inst, pol = _resolve(st, symbol, timeframe, policy)
        candles = candles_for(st.hub.books[inst.symbol], timeframe, pol, limit=limit)
        coverage = st.hub.coverage
    else:
        raise HTTPException(400, "source must be csv or recorded")
    rows = [c.to_json(clock_us // 1000, coverage.ratio(c.start_ms, c.end_ms, clock_us) if coverage else None,
                      detail=False) for c in candles[-limit:]]
    if not include_meta:
        rows = [{k: r[k] for k in SIX} for r in rows]
    return rows


@router.get("/candles/inspect")
def inspect(request: Request, symbol: str, start_ms: int, timeframe: str = "1m", policy: str | None = None,
            cursor: int | None = None, clock_us: int | None = None, mode: str = "live"):
    st = request.app.state
    inst, pol = _resolve(st, symbol, timeframe, policy)
    sym = inst.symbol
    if timeframe == "1m":
        bucket_end = start_ms - (start_ms % MINUTE_MS) + MINUTE_MS
    else:
        b = bucket_for(start_ms, timeframe, inst.calendar_id, pol)
        if b is None:
            raise HTTPException(404, "no session bucket contains that time")
        bucket_end = b[1]
    day_start, day_end = counter_day_bounds(inst, start_ms)
    clock = clock_us if (mode == "replay" and clock_us) else now_us()
    if cursor is None:
        cursor = st.hub.cursor  # live: exactly what the live hub had applied when the request arrived
    with reader(request) as conn:
        records = load_observations(conn, sym, source_from_ms=day_start, source_to_ms=min(day_end, bucket_end),
                                    upto_obs_id=cursor)
        ids = {r.obs_id for r in records}
        rev_rows = conn.execute(
            f"SELECT {OBS_COLUMNS} FROM observations WHERE symbol = ? AND classification = 'revision'"
            + (" AND obs_id <= ?" if cursor is not None else ""),
            (sym, cursor) if cursor is not None else (sym,)).fetchall()
        records += [row_to_obs(r) for r in rev_rows if r["supersedes"] in ids and r["obs_id"] not in ids]
        if mode == "replay":
            coverage = CoverageIndex()
            coverage.load(connections_between(conn, day_start * 1000, clock))
        else:
            coverage = st.hub.coverage
    result = inspect_candle(inst, records, timeframe, pol, start_ms, clock, coverage, cursor, mode)
    if result is None:
        raise HTTPException(404, "no candle at that time with the data known at this cursor")
    result["instrument"] = {"symbol": inst.symbol, "volume_semantics": inst.volume_semantics,
                            "volume_note": inst.volume_note, "delay_note": inst.delay_note}
    return result


@router.get("/observations/{obs_id}")
def observation(request: Request, obs_id: int):
    with reader(request) as conn:
        row = observation_row(conn, obs_id)
    if row is None:
        raise HTTPException(404, f"observation {obs_id} not found")
    return {
        "row": row,
        "sql": "SELECT * FROM observations WHERE obs_id = ?",
        "readable_sql": "SELECT * FROM observations_readable WHERE obs_id = ?",
        "params": [obs_id],
        "cli": f"python -m app.cli show-obs {obs_id}",
        "db_path": str(request.app.state.settings.db_path),
    }


@router.get("/observations")
def observations(request: Request, symbol: str, limit: int = Query(50, ge=1, le=500)):
    with reader(request) as conn:
        rows = conn.execute(f"SELECT {OBS_COLUMNS} FROM observations WHERE symbol = ? ORDER BY obs_id DESC LIMIT ?",
                            (symbol.upper(), limit)).fetchall()
    return [row_to_obs(r).brief() for r in rows]


@router.get("/feed/events")
def events(request: Request, limit: int = Query(100, ge=1, le=1000)):
    try:
        with reader(request) as conn:
            return {"source": "sqlite", "events": feed_events(conn, limit=limit)}
    except (sqlite3.Error, OSError):
        return {"source": "memory (database unreadable)", "events": list(request.app.state.hub.events)[:limit]}


@router.get("/recordings")
def recordings(request: Request):
    with reader(request) as conn:
        return list_recordings(conn)


@router.post("/decisions")
async def create_decision(request: Request, req: DecisionRequest):
    """Ask the model to read the captured chart (POST /v1/decisions). Saves one row; places no trade."""
    try:
        return await assess_capture(request.app.state, req)
    except DecisionFlowError as exc:
        raise HTTPException(exc.status, exc.detail)


@router.get("/decisions")
def decisions(request: Request, symbol: str, timeframe: str | None = None, limit: int = Query(50, ge=1, le=500)):
    with reader(request) as conn:
        return list_decisions(conn, symbol.upper(), timeframe, limit)


@router.get("/decisions/{decision_id}")
def decision(request: Request, decision_id: int):
    with reader(request) as conn:
        row = get_decision(conn, decision_id)
    if row is None:
        raise HTTPException(404, f"decision {decision_id} not found")
    return row


@router.get("/decisions/{decision_id}/image")
def decision_png(request: Request, decision_id: int):
    with reader(request) as conn:
        png = decision_image(conn, decision_id)
    if png is None:
        raise HTTPException(404, f"decision {decision_id} has no stored image")
    return Response(content=png, media_type="image/png")


def _require_admin(request: Request):
    st = request.app.state
    if not st.settings.admin_controls:
        raise HTTPException(403, "test controls are disabled (LMW_ADMIN_CONTROLS=0)")
    host = request.client.host if request.client else ""
    if host not in LOCAL_HOSTS:
        raise HTTPException(403, "test controls accept requests from this computer only")
    if st.collector is None:
        raise HTTPException(409, "live collection is off (LMW_LIVE=0)")
    return st.collector


@router.post("/admin/outage")
async def admin_outage(request: Request, enabled: bool = Body(..., embed=True)):
    collector = _require_admin(request)
    await collector.set_outage(enabled)
    return {"induced_outage": enabled, "note": "INDUCED FAILURE TEST control"}


@router.post("/admin/recording-failure")
async def admin_recording_failure(request: Request, enabled: bool = Body(..., embed=True)):
    collector = _require_admin(request)
    await collector.set_record_failure(enabled)
    return {"induced_recording_failure": enabled, "note": "INDUCED FAILURE TEST control"}
