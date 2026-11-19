"""One chart capture -> one Decision API request -> one saved decision row.

Shared by POST /api/decisions (the "Ask about this chart" button) and BabyBot's ``assess_chart`` tool, so
both produce the same row, label and chart marker from the same code.
"""

from __future__ import annotations

import logging
import sqlite3
from functools import partial
from typing import Literal

from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from ..aggregation.rollup import SUPPORTED_TIMEFRAMES
from ..storage.db import connect
from ..timeutil import now_us
from .question import limitations_text
from .service import InvalidCapture, build_context, decode_png, get_decision, run_decision, save_decision

log = logging.getLogger("lmw")


class DecisionRequest(BaseModel):
    """What the dashboard captured. The image is the only market evidence sent to the model."""

    image: str = Field(..., max_length=12_000_000, description="data:image/png;base64,... of the chart only")
    symbol: str = Field(..., max_length=16)
    timeframe: str
    policy: str | None = None
    view_mode: Literal["live", "replay", "sample"]
    capture_time_ms: int
    cutoff_start_ms: int | None = None  # last completed candle in the capture
    cutoff_end_ms: int | None = None
    forming_start_ms: int | None = None
    completed_visible: int | None = Field(None, ge=0)
    feed_state: str | None = Field(None, max_length=32)  # used in replay, where the replay clock decides


class DecisionFlowError(Exception):
    """A request the flow refuses; ``status`` is the HTTP status the route returns."""

    def __init__(self, status: int, detail):
        super().__init__(str(detail))
        self.status = status
        self.detail = detail


def check_request(st, req: DecisionRequest) -> None:
    """Validate symbol and timeframe before any work (raises DecisionFlowError 400/404)."""
    sym = req.symbol.upper()
    if req.timeframe not in SUPPORTED_TIMEFRAMES:
        raise DecisionFlowError(400, f"timeframe must be one of {', '.join(SUPPORTED_TIMEFRAMES)}")
    if st.hub.instruments.get(sym) is None and not (sym == "SAMPLE" and req.view_mode == "sample"):
        raise DecisionFlowError(404, f"symbol {sym} is not in the watchlist")


async def assess_capture(st, req: DecisionRequest) -> dict:
    """Run one decision for a capture and return the saved row.

    Raises DecisionFlowError: 400/404 bad request, 503 not saved, 422 capture unusable (row saved, in detail).
    """
    check_request(st, req)
    sym = req.symbol.upper()
    inst = st.hub.instruments.get(sym)
    if req.view_mode == "live":
        feed_state = st.feed.symbol_status(sym, now_us())["state"]
        state_source = "backend live feed status at request time"
    else:
        feed_state = req.feed_state or ("static" if req.view_mode == "sample" else "unknown")
        state_source = "dashboard " + ("replay clock" if req.view_mode == "replay" else "sample (synthetic CSV)")
    if req.view_mode == "sample":
        volume_status = "synthetic sample volume"
    elif inst.volume_semantics == "cumulative_session":
        volume_status = "derived from a running daily total; may be delayed, revised or unknown"
    else:
        volume_status = "unavailable"
    context = build_context(
        symbol=sym, timeframe=req.timeframe, policy=req.policy, view_mode=req.view_mode,
        capture_ms=req.capture_time_ms, cutoff_start_ms=req.cutoff_start_ms, cutoff_end_ms=req.cutoff_end_ms,
        forming_start_ms=req.forming_start_ms, completed_visible=req.completed_visible, feed_state=feed_state,
        feed_state_source=state_source, volume_status=volume_status)
    limitations = limitations_text(inst.volume_semantics if inst else None, req.view_mode)
    provider = st.decision_provider
    model = st.settings.decision_model

    capture, problem = None, None
    try:
        capture = decode_png(req.image)
    except InvalidCapture as exc:
        problem = f"{exc}; recapture the chart"
    if problem is None and req.cutoff_start_ms is None:
        problem = "no completed candle is visible in the capture; wait for one or scroll to completed candles"
    if problem is not None:
        outcome = {"status": "invalid_input", "choice": None, "choice_probability": None, "probabilities": None,
                   "confidence": None, "error": problem, "provider": provider.name, "model": model,
                   "latency_ms": None, "response": None}
    else:
        # The provider call blocks for seconds: run it off the event loop so live updates keep flowing.
        outcome = await run_in_threadpool(run_decision, provider, model, st.settings.decision_timeout_s, capture,
                                          context, limitations)
    save = partial(save_decision, symbol=sym, timeframe=req.timeframe, policy=req.policy,
                   view_mode=req.view_mode, cutoff_start_ms=req.cutoff_start_ms, outcome=outcome,
                   context=context, limitations=limitations, capture=capture)
    try:
        if st.collector is not None:
            # Same single writer thread as the recorder: no second writer waiting on the SQLite lock.
            decision_id = await st.collector.write(save)
        else:
            decision_id = await run_in_threadpool(_save_with_own_connection, st.settings.db_path, save)
    except sqlite3.Error as exc:
        log.error("decision could not be saved: %s", exc)
        raise DecisionFlowError(503, {
            "message": f"the answer could not be saved to SQLite ({exc}); nothing was stored",
            "outcome": {k: outcome.get(k) for k in ("status", "choice", "choice_probability", "error")}})
    conn = connect(st.settings.db_path, readonly=True)
    try:
        saved = get_decision(conn, decision_id)
    finally:
        conn.close()
    if problem is not None:
        raise DecisionFlowError(422, {"message": problem, "decision": saved})
    return saved


def _save_with_own_connection(db_path, save) -> int:
    """Replay-only backend (no collector, so no recorder writing): a short-lived write connection."""
    conn = connect(db_path)
    try:
        return save(conn)
    finally:
        conn.close()
