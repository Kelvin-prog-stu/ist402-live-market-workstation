"""POST /api/chat: one message to BabyBot (In-class Activity 4). Analysis only; no trading actions.

Request: conversation ID + message + the chart captured when the message was sent (same fields as
POST /api/decisions). The capture is bound to this request: assess_chart can only assess that capture, and a
rule question never triggers an assessment. History is kept in RAM by conversation ID (app/agent/store.py).
"""

from __future__ import annotations

import asyncio
import logging
import os
import re

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from ..agent.babybot import chart_context, make_tools, run_turn
from ..decisions.flow import DecisionFlowError, DecisionRequest, assess_capture, check_request
from ..decisions.provider import redact
from ..decisions.service import iso_ms

router = APIRouter(prefix="/api")
log = logging.getLogger("lmw")
KEY_ENV = "OPENAI_API_KEY"  # Part 4.3: chat runs on OpenAI Responses (was ANTHROPIC_API_KEY)
CONVERSATION_ID = re.compile(r"^[A-Za-z0-9_-]{8,64}$")


def chat_key_configured() -> bool:
    return bool(os.environ.get(KEY_ENV, "").strip())


class ChatRequest(BaseModel):
    conversation_id: str = Field(..., min_length=8, max_length=64)
    message: str = Field(..., min_length=1, max_length=4000)
    snapshot: DecisionRequest | None = None
    account_id: int | None = None  # paper account on the dashboard (grounding for read_workstation_activity)
    symbol: str | None = None


def snapshot_details(req: DecisionRequest) -> dict:
    """Chart details BabyBot receives (never the image)."""
    return {
        "ticker": req.symbol.upper(),
        "interval": req.timeframe,
        "session": req.policy,
        "data_mode": req.view_mode,
        "chart_time_utc": iso_ms(req.capture_time_ms),
        "last_completed_candle_utc": iso_ms(req.cutoff_start_ms),
        "forming_candle_utc": iso_ms(req.forming_start_ms),
    }


def assessment_summary(row: dict, details: dict) -> dict:
    """What assess_chart returns to BabyBot and what the conversation remembers."""
    return {
        "decision_id": row["decision_id"],
        "status": row["status"],
        "ticker": details["ticker"],
        "interval": details["interval"],
        "data_mode": details["data_mode"],
        "chart_time_utc": details["chart_time_utc"],
        "captured_candle_utc": iso_ms(row.get("cutoff_start_ms")),
        "choice": row.get("choice"),
        "probability": row.get("choice_probability"),
        "probabilities": row.get("probabilities"),
        "error": row.get("error"),
        "model": row.get("model"),
        "note": "Decision API interpretation of the chart image; analysis only, no order placed.",
    }


@router.post("/chat")
async def chat(request: Request, req: ChatRequest):
    st = request.app.state
    if not CONVERSATION_ID.match(req.conversation_id):
        raise HTTPException(400, "conversation_id must be 8-64 letters, digits, '-' or '_'")
    if req.snapshot is not None:
        try:
            check_request(st, req.snapshot)
        except DecisionFlowError as exc:
            raise HTTPException(exc.status, exc.detail)
    client = st.chat_client_factory()
    if client is None:
        raise HTTPException(503, f"{KEY_ENV} is not set in the project .env file")
    conv = st.conversations.acquire(req.conversation_id)
    if conv is None:
        raise HTTPException(409, "this conversation is still answering the previous message")

    loop = asyncio.get_running_loop()
    details = snapshot_details(req.snapshot) if req.snapshot is not None else None
    assessments = list(conv.assessments)
    turn_rows: list[dict] = []  # decision rows produced by this message (at most one; reused if asked twice)

    def assess() -> dict:
        """Runs in the agent's worker thread; the Decision API flow itself runs on the event loop."""
        if req.snapshot is None:
            raise RuntimeError("no chart was captured with this message; open a chart and ask again")
        if turn_rows:
            return dict(assessment_summary(turn_rows[0], details), note="already assessed for this message")
        fut = asyncio.run_coroutine_threadsafe(assess_capture(st, req.snapshot), loop)
        try:
            row = fut.result(timeout=st.settings.decision_timeout_s + 30)
        except DecisionFlowError as exc:
            detail = exc.detail if isinstance(exc.detail, dict) else {"message": str(exc.detail)}
            row = detail.get("decision")
            if row is None:
                raise RuntimeError(detail.get("message", "the assessment failed"))
        turn_rows.append(row)
        summary = assessment_summary(row, details)
        assessments.append(summary)
        return summary

    def activity() -> dict:
        """Read-only workstation facts (paper account, recent AI decisions) for read_workstation_activity."""
        from ..storage.db import connect
        from ..trading.service import activity_summary

        conn = connect(st.settings.db_path, readonly=True)
        try:
            sym = (req.symbol or (req.snapshot.symbol if req.snapshot else None) or "").upper() or None
            return activity_summary(conn, req.account_id, sym)
        finally:
            conn.close()

    user_text = chart_context(details, assessments) +"\n\n" + req.message
    try:
        result = await run_in_threadpool(
            run_turn, client, model=st.settings.agent_model, history=conv.messages, user_text=user_text,
            tools=make_tools(assess, activity), timeout_s=st.settings.agent_timeout_s)
    except Exception as exc:  # model provider failure: the exchange is not saved
        st.conversations.release(conv)
        reason = redact(f"{type(exc).__name__}: {exc}")[:400]
        log.warning("chat request failed: %s", reason)
        raise HTTPException(502, {"message": f"BabyBot could not answer: {reason}",
                                  "decision": turn_rows[0] if turn_rows else None})
    complete = result.stop_reason != "max_tool_rounds"
    st.conversations.release(conv, messages=result.messages if complete else None,
                             assessments=assessments if complete else None)
    return {
        "conversation_id": req.conversation_id,
        "reply": result.reply,
        "tool_calls": result.tool_calls,
        "decision": turn_rows[0] if turn_rows else None,  # same row the Decision API panel shows
        "chart": details,
        "earlier_assessments": len(assessments) - len(turn_rows),
        "model": result.model or st.settings.agent_model,
        "stop_reason": result.stop_reason,
        "usage": result.usage,
        "history_saved": complete,
    }
