"""Watchlist agents API (In-class Activity 5). Read-only analysis: no orders, no position changes.

  GET  /api/watchlist/cutoffs                      recent whole-minute cutoffs with recorded data
  GET  /api/watchlist/evidence?cutoff_ms=          bars, status and candles per ticker at a cutoff (for rendering)
  POST /api/watchlist/captures                     save the frozen rows + dashboard-rendered images (insert once)
  GET  /api/watchlist/captures?cutoff_ms=          saved captures for a cutoff
  GET  /api/watchlist/captures/{id}/image          the saved chart image
  POST /api/monitor/sessions                       new monitor session (settings and limits)
  GET  /api/monitor/sessions/{id}                  state, calls used and the activity log
  POST /api/monitor/sessions/{id}/cycles           run one cycle at a cutoff (one at a time per session)
  POST /api/monitor/sessions/{id}/stop             start no new work; late results are labelled
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from ..decisions.service import InvalidCapture, decode_png, iso_ms
from ..storage.db import connect
from ..timeutil import MINUTE_MS, now_us
from ..watchlist.coordinator import MonitorSettings, parse_min_rise, run_cycle_sync
from ..watchlist.evidence import (capture_png, evidence, load_captures, save_captures, whole_minute)

router = APIRouter(prefix="/api")
RECENT_MINUTES = 90


def _reader(st):
    return connect(st.settings.db_path, readonly=True)


def _check_cutoff(cutoff_ms: int) -> None:
    if cutoff_ms % MINUTE_MS:
        raise HTTPException(400, "cutoff_ms must be a whole UTC minute")
    if cutoff_ms > now_us() // 1000:
        raise HTTPException(400, "cutoff_ms is in the future")


@router.get("/watchlist/cutoffs")
def cutoffs(request: Request):
    st = request.app.state
    sym = st.settings.default_symbol
    conn = _reader(st)
    try:
        last = conn.execute("SELECT MAX(receipt_time_us) FROM observations WHERE symbol = ?", (sym,)).fetchone()[0]
    finally:
        conn.close()
    if last is None:
        return {"symbol": sym, "cutoffs": []}
    top = whole_minute(last // 1000)
    return {"symbol": sym, "symbols": list(st.settings.symbols),
            "cutoffs": [{"cutoff_ms": top - i * MINUTE_MS, "utc": iso_ms(top - i * MINUTE_MS)}
                        for i in range(RECENT_MINUTES)]}


@router.get("/watchlist/evidence")
def watchlist_evidence(request: Request, cutoff_ms: int):
    _check_cutoff(cutoff_ms)
    st = request.app.state
    conn = _reader(st)
    try:
        rows = evidence(conn, st.hub.instruments, cutoff_ms)
        saved = {c["capture_id"]: c for c in load_captures(conn, cutoff_ms)}
    finally:
        conn.close()
    for r in rows:
        r["saved"] = saved.get(r["capture_id"])
    return {"cutoff_ms": cutoff_ms, "cutoff_utc": iso_ms(cutoff_ms), "rows": rows}


class CaptureRequest(BaseModel):
    cutoff_ms: int
    images: dict[str, str] = Field(default_factory=dict, description="ticker -> data:image/png;base64 chart")


@router.post("/watchlist/captures")
async def save_watchlist_captures(request: Request, req: CaptureRequest):
    """Freeze the rows at a cutoff. The backend recomputes the bars itself; existing captures never change."""
    _check_cutoff(req.cutoff_ms)
    st = request.app.state
    conn = _reader(st)
    try:
        rows = evidence(conn, st.hub.instruments, req.cutoff_ms)
    finally:
        conn.close()
    images = {}
    for sym, url in req.images.items():
        try:
            images[sym.upper()] = decode_png(url)
        except InvalidCapture as exc:
            raise HTTPException(422, f"{sym}: {exc}; render the chart again")
    missing_img = [r["symbol"] for r in rows if r["status"] != "missing" and r["symbol"] not in images]
    if missing_img:
        raise HTTPException(422, f"no chart image for {', '.join(missing_img)}")
    if st.collector is not None:
        inserted = await st.collector.write(save_captures, rows, images)
    else:
        def own():
            w = connect(st.settings.db_path)
            try:
                return save_captures(w, rows, images)
            finally:
                w.close()
        inserted = await run_in_threadpool(own)
    conn = _reader(st)
    try:
        saved = load_captures(conn, req.cutoff_ms)
    finally:
        conn.close()
    return {"cutoff_ms": req.cutoff_ms, "inserted": inserted,
            "unchanged": [c["capture_id"] for c in saved if c["capture_id"] not in inserted], "captures": saved}


@router.get("/watchlist/captures")
def list_watchlist_captures(request: Request, cutoff_ms: int):
    conn = _reader(request.app.state)
    try:
        return load_captures(conn, cutoff_ms)
    finally:
        conn.close()


@router.get("/watchlist/captures/{capture_id}/image")
def watchlist_capture_image(request: Request, capture_id: str):
    conn = _reader(request.app.state)
    try:
        png = capture_png(conn, capture_id)
    finally:
        conn.close()
    if png is None:
        raise HTTPException(404, f"capture {capture_id} has no stored image")
    return Response(content=png, media_type="image/png")


class SessionRequest(BaseModel):
    min_rise: str = "0"
    max_candidates: int = Field(2, ge=1, le=5)
    interval_s: float = Field(5.0, ge=0, le=600)
    max_cycles: int = Field(3, ge=1, le=20)
    call_limit: int = Field(30, ge=1, le=200)


def _session(st, sid: str):
    s = st.monitor_sessions.get(sid)
    if s is None:
        raise HTTPException(404, f"monitor session {sid} not found (sessions are kept in backend memory)")
    return s


@router.post("/monitor/sessions")
def new_session(request: Request, req: SessionRequest):
    try:
        min_rise = parse_min_rise(req.min_rise)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    s = request.app.state.monitor_sessions.create(MonitorSettings(
        min_rise=min_rise, max_candidates=req.max_candidates, interval_s=req.interval_s,
        max_cycles=req.max_cycles, call_limit=req.call_limit))
    return s.public()


@router.get("/monitor/sessions/{sid}")
def get_session(request: Request, sid: str):
    s = _session(request.app.state, sid)
    return {**s.public(), "cycles": list(s.cycles)}


class CycleRequest(BaseModel):
    cutoff_ms: int


@router.post("/monitor/sessions/{sid}/cycles")
async def run_cycle(request: Request, sid: str, req: CycleRequest):
    st = request.app.state
    s = _session(st, sid)
    _check_cutoff(req.cutoff_ms)
    if s.running_cycle is not None:
        raise HTTPException(409, f"cycle {s.running_cycle} is still running; one cycle at a time")
    if s.stop_requested or s.state in ("stopped", "limit_reached", "max_cycles"):
        raise HTTPException(409, {"message": f"monitoring has ended ({s.state})", "session": s.public()})
    if len(s.cycles) >= s.settings.max_cycles:
        s.state = "max_cycles"
        raise HTTPException(409, {"message": "maximum cycles reached", "session": s.public()})
    conn = _reader(st)
    try:
        captures = load_captures(conn, req.cutoff_ms)
    finally:
        conn.close()
    if not captures:
        raise HTTPException(409, "no saved captures for this cutoff; prepare the evidence first")
    client = st.chat_client_factory()
    if client is None:
        raise HTTPException(503, "ANTHROPIC_API_KEY is not set in the project .env file")
    n = len(s.cycles) + 1
    s.running_cycle, s.state = n, "running"
    try:
        result = await run_in_threadpool(run_cycle_sync, st, s, n, captures, client, asyncio.get_running_loop())
    finally:
        s.running_cycle = None
    s.cycles.append(result)
    if result["state"] == "limit_reached":
        s.state = "limit_reached"
    elif s.stop_requested or result["state"] == "stopped":
        s.state = "stopped"
    elif len(s.cycles) >= s.settings.max_cycles:
        s.state = "max_cycles"
    else:
        s.state = "idle"
    return {"cycle": result, "session": s.public(), "captures": captures}


@router.post("/monitor/sessions/{sid}/stop")
def stop_session(request: Request, sid: str):
    s = _session(request.app.state, sid)
    s.stop_requested = True
    if s.running_cycle is None:
        s.state = "stopped"
    s.event(s.running_cycle, "Coordinator", "Stop pressed: no new work will start; a request in flight may finish "
                                            "and is labelled late.", kind="stopped")
    return s.public()
