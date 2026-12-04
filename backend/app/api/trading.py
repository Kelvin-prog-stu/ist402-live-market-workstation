"""Part 4.3 REST routes: AI-assisted paper trading, chart questions and voice (thin; logic in app/trading/).

  POST /api/trade-snapshots                 freeze one completed candle + SMAs + crossover + account (no model call)
  GET  /api/trade-snapshots/{id}
  POST /api/trade-decisions                 {snapshot_id, image?, purpose}: analyst + reviewer + checks, saved
                                            (course prompt 10's "POST /api/decisions"; /api/decisions is Activity 3).
                                            purpose "automation" then lets the bot act on it (or record the skip).
  GET  /api/trade-decisions[?symbol&account_id&limit],  /{id},  /{id}/image
  GET  /api/trade-bots/{account_id};  PUT to start/stop and set order sizes
  POST /api/trade-bots/{account_id}/apply   {decision_id}: apply one saved decision (same checks; idempotent)
  GET  /api/voice/summary/{decision_id}     the read-only record the voice session receives
  POST /api/voice/sessions                  {decision_id, sdp}: GPT-Live WebRTC offer -> answer
  POST /api/admin/fake-model, GET /api/admin/fake-model/requests   scripted provider (test databases only)
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ..aggregation.rollup import SUPPORTED_TIMEFRAMES
from ..aggregation.views import candles_for
from ..decisions.provider import ProviderFailure
from ..decisions.service import InvalidCapture, decode_png
from ..indicators.service import get_pair, replay_candles
from ..storage.db import connect
from ..storage.writer import write
from ..timeutil import now_us
from ..trading import bot, service, voice
from ..trading.snapshot import account_facts, build_snapshot, load_snapshot, save_snapshot

router = APIRouter(prefix="/api")
log = logging.getLogger("lmw.trading")
LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}


def _ro(st):
    return connect(st.settings.db_path, readonly=True)


def _local(request: Request) -> bool:
    return (request.client.host if request.client else "") in LOCAL_HOSTS


# ---------------------------------------------------------------------------------------------- snapshots
class SnapshotRequest(BaseModel):
    account_id: int
    symbol: str
    timeframe: str = "1m"
    mode: str = Field("live", pattern="^(live|replay)$")
    cursor: int | None = None
    clock_us: int | None = None
    candle_start_ms: int | None = None


@router.post("/trade-snapshots")
async def new_snapshot(request: Request, req: SnapshotRequest):
    st = request.app.state
    if req.timeframe not in SUPPORTED_TIMEFRAMES:
        raise HTTPException(400, f"timeframe must be one of {', '.join(SUPPORTED_TIMEFRAMES)}")
    inst = st.hub.instruments.get(req.symbol.upper())
    if inst is None:
        raise HTTPException(404, f"symbol {req.symbol.upper()} is not in the watchlist")
    pol = inst.default_policy
    conn = _ro(st)
    try:
        pair = get_pair(conn)
        settings = bot.get_bot(conn, req.account_id)
        account = account_facts(conn, req.account_id, inst.symbol)
        if req.mode == "replay":
            if req.cursor is None or req.clock_us is None:
                raise HTTPException(400, "a replay snapshot needs cursor and clock_us")
            clock_ms = req.clock_us // 1000
            candles = replay_candles(conn, inst, req.timeframe, pol, req.cursor, clock_ms, pair["long"] + 10)
        else:
            clock_ms = now_us() // 1000
            candles = candles_for(st.hub.books[inst.symbol], req.timeframe, pol)
    finally:
        conn.close()
    if account is None:
        raise HTTPException(404, f"paper account {req.account_id} not found")
    label = "test" if st.settings.test_feed else ("replay" if req.mode == "replay" else "recorded")
    built = build_snapshot(candles=candles, clock_ms=clock_ms, symbol=inst.symbol, timeframe=req.timeframe, policy=pol,
                           pair=pair, account=account, bot=settings, data_label=label,
                           candle_start_ms=req.candle_start_ms)
    return await write(st, save_snapshot, account_id=req.account_id, symbol=inst.symbol, timeframe=req.timeframe,
                       clock_ms=clock_ms, built=built)


@router.get("/trade-snapshots/{snapshot_id}")
def get_snapshot(request: Request, snapshot_id: int):
    conn = _ro(request.app.state)
    try:
        row = load_snapshot(conn, snapshot_id)
    finally:
        conn.close()
    if row is None:
        raise HTTPException(404, f"snapshot {snapshot_id} not found")
    return row


# ---------------------------------------------------------------------------------------------- decisions
class TradeDecisionRequest(BaseModel):
    snapshot_id: int
    image: str | None = Field(None, max_length=12_000_000)
    purpose: str = Field("question", pattern="^(question|automation)$")


@router.post("/trade-decisions")
async def new_trade_decision(request: Request, req: TradeDecisionRequest):
    st = request.app.state
    conn = _ro(st)
    try:
        snap_row = load_snapshot(conn, req.snapshot_id)
    finally:
        conn.close()
    if snap_row is None:
        raise HTTPException(404, f"snapshot {req.snapshot_id} not found")
    provider = st.decision_provider
    capture = None
    if req.image is not None or req.purpose == "automation":
        try:
            if req.image is None:
                raise InvalidCapture("no chart image was captured for this candle")
            capture = decode_png(req.image)
        except InvalidCapture as exc:
            decision_id = await write(st, service.save_invalid_image, snap_row, req.purpose, str(exc), provider.name)
            execution = await _maybe_execute(st, req.purpose, decision_id)
            row = _get(st, decision_id)
            if req.purpose == "question":
                raise HTTPException(422, {"message": f"Recapture the chart: {exc}", "decision": row})
            return {**row, "execution_result": execution}
    outcome = await run_in_threadpool(service.decide, provider, st.settings.decision_model,
                                      st.settings.decision_timeout_s, snap_row, capture)
    decision_id = await write(st, service.save, snap_row, outcome, req.purpose, capture)
    execution = await _maybe_execute(st, req.purpose, decision_id)
    return {**_get(st, decision_id), "execution_result": execution}


async def _maybe_execute(st, purpose: str, decision_id: int):
    if purpose != "automation":
        return None  # a manual chart question never creates an order
    return await write(st, bot.execute, decision_id, now_us=now_us(), cursor=st.hub.cursor, require_enabled=True)


def _get(st, decision_id: int) -> dict:
    conn = _ro(st)
    try:
        return service.get(conn, decision_id)
    finally:
        conn.close()


@router.get("/trade-decisions")
def trade_decisions(request: Request, symbol: str | None = None, account_id: int | None = None,
                    limit: int = Query(30, ge=1, le=200)):
    conn = _ro(request.app.state)
    try:
        return service.list_for(conn, symbol=symbol, account_id=account_id, limit=limit)
    finally:
        conn.close()


@router.get("/trade-decisions/{decision_id}")
def trade_decision(request: Request, decision_id: int):
    conn = _ro(request.app.state)
    try:
        row = service.get(conn, decision_id)
    finally:
        conn.close()
    if row is None:
        raise HTTPException(404, f"decision {decision_id} not found")
    return row


@router.get("/trade-decisions/{decision_id}/image")
def trade_decision_image(request: Request, decision_id: int):
    conn = _ro(request.app.state)
    try:
        png = service.image(conn, decision_id)
    finally:
        conn.close()
    if png is None:
        raise HTTPException(404, "no image stored for this decision")
    return Response(png, media_type="image/png")


# ---------------------------------------------------------------------------------------------- bot
class BotRequest(BaseModel):
    enabled: bool
    symbol: str
    timeframe: str = "1m"
    buy_quantity: int = 1
    sell_quantity: int = 1
    max_age_s: int = 120


@router.get("/trade-bots/{account_id}")
def get_trade_bot(request: Request, account_id: int):
    conn = _ro(request.app.state)
    try:
        return bot.get_bot(conn, account_id)
    finally:
        conn.close()


@router.put("/trade-bots/{account_id}")
async def put_trade_bot(request: Request, account_id: int, req: BotRequest):
    st = request.app.state
    if req.symbol.upper() not in st.hub.instruments:
        raise HTTPException(404, f"symbol {req.symbol.upper()} is not in the watchlist")
    try:
        return await write(st, bot.set_bot, account_id, enabled=req.enabled, symbol=req.symbol, timeframe=req.timeframe,
                           buy_quantity=req.buy_quantity, sell_quantity=req.sell_quantity, max_age_s=req.max_age_s,
                           now_us=now_us())
    except bot.BotError as exc:
        raise HTTPException(400, str(exc))


class ApplyRequest(BaseModel):
    decision_id: int


@router.post("/trade-bots/{account_id}/apply")
async def apply_decision(request: Request, account_id: int, req: ApplyRequest):
    st = request.app.state
    row = _get(st, req.decision_id)
    if row is None or row["account_id"] != account_id:
        raise HTTPException(404, f"decision {req.decision_id} not found for account {account_id}")
    try:
        result = await write(st, bot.execute, req.decision_id, now_us=now_us(), cursor=st.hub.cursor,
                             require_enabled=False)
    except bot.BotError as exc:
        raise HTTPException(400, str(exc))
    return {**_get(st, req.decision_id), "execution_result": result}


# ---------------------------------------------------------------------------------------------- voice
@router.get("/voice/summary/{decision_id}")
def voice_summary(request: Request, decision_id: int):
    row = _get(request.app.state, decision_id)
    if row is None:
        raise HTTPException(404, f"decision {decision_id} not found")
    return {"decision_id": decision_id, "summary": voice.decision_summary(row)}


class VoiceRequest(BaseModel):
    decision_id: int
    sdp: str = Field(..., min_length=1, max_length=voice.MAX_SDP)


@router.post("/voice/sessions", status_code=201)
async def voice_session(request: Request, req: VoiceRequest):
    st = request.app.state
    if not _local(request):
        raise HTTPException(403, "voice sessions are only available on this computer")
    row = _get(st, req.decision_id)
    if row is None:
        raise HTTPException(404, f"decision {req.decision_id} not found")
    summary = voice.decision_summary(row)
    cfg = voice.session_config(st.settings.voice_model, summary)
    try:
        answer = await run_in_threadpool(st.voice_provider.create, cfg, req.sdp, st.settings.voice_timeout_s)
    except ProviderFailure as exc:
        log.warning("voice session failed: %s", exc.reason)
        raise HTTPException(503 if exc.status == "not_configured" else 502,
                            {"status": exc.status, "message": f"Voice session failed: {exc.reason}"})
    return {"session_id": answer["session_id"], "sdp": answer["sdp"], "model": st.settings.voice_model,
            "decision_id": req.decision_id, "summary": summary}


# ---------------------------------------------------------------------------------------------- scripted provider
class FakeScript(BaseModel):
    replies: list[dict] = []
    reset: bool = False


def _fake(request: Request):
    st = request.app.state
    if not getattr(st, "fake_model", False) or not _local(request):
        raise HTTPException(403, "the scripted provider exists only in disposable test backends (LMW_FAKE_MODEL=1)")
    return st.decision_provider


@router.post("/admin/fake-model")
def fake_script(request: Request, req: FakeScript):
    fake = _fake(request)
    if req.reset:
        fake.reset()
    fake.push(req.replies)
    return {"queued": len(fake.script), "label": "MOCKED provider replies"}


@router.get("/admin/fake-model/requests")
def fake_requests(request: Request):
    return _fake(request).requests
