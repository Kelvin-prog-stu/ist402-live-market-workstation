"""Decision API request flow: validate the capture, build the request, read the answer, save it.

    PNG capture + chart facts  ->  build_body()  ->  provider.create()  ->  read_answer()  ->  SQLite row

``read_answer`` is a pure function so the label rules (match by name, match the probability by
value, keep refusals and failures distinct from a returned "wait") are tested without a network.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import sqlite3
import struct
import time
from dataclasses import dataclass

from ..timeutil import now_us
from .provider import DecisionProvider, ProviderFailure, redact
from .question import ALLOWED_VALUES, QUESTION, QUESTION_NAME, TASK_TEXT

PNG_PREFIX = "data:image/png;base64,"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MAX_PNG_BYTES = 8 * 1024 * 1024
MIN_SIDE_PX = 64
LIVE_FRESH_STATES = ("receiving", "quiet")  # anything else means no current live updates


class InvalidCapture(ValueError):
    """The capture cannot be sent; the dashboard must recapture."""


@dataclass(frozen=True)
class Capture:
    png: bytes
    width: int
    height: int

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.png).hexdigest()

    def data_url(self) -> str:
        return PNG_PREFIX + base64.b64encode(self.png).decode("ascii")


def decode_png(data_url: str) -> Capture:
    if not isinstance(data_url, str) or not data_url.startswith(PNG_PREFIX):
        raise InvalidCapture("the capture is not a data:image/png;base64 URL")
    try:
        png = base64.b64decode(data_url[len(PNG_PREFIX):], validate=True)
    except (binascii.Error, ValueError):
        raise InvalidCapture("the capture's base64 data is corrupt")
    if len(png) > MAX_PNG_BYTES:
        raise InvalidCapture(f"the capture is larger than {MAX_PNG_BYTES // (1024 * 1024)} MB")
    # IHDR is the first chunk: signature(8) + length(4) + b"IHDR"(4) + width(4) + height(4)
    if len(png) < 24 or not png.startswith(PNG_SIGNATURE) or png[12:16] != b"IHDR":
        raise InvalidCapture("the capture is not a readable PNG")
    width, height = struct.unpack(">II", png[16:24])
    if width < MIN_SIDE_PX or height < MIN_SIDE_PX:
        raise InvalidCapture(f"the capture is too small ({width}x{height} px)")
    return Capture(png, width, height)


def iso_ms(ms: int | None) -> str | None:
    if ms is None:
        return None
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ms / 1000))


def build_context(*, symbol: str, timeframe: str, policy: str | None, view_mode: str, capture_ms: int,
                  cutoff_start_ms: int | None, cutoff_end_ms: int | None, forming_start_ms: int | None,
                  completed_visible: int | None, feed_state: str, feed_state_source: str,
                  volume_status: str) -> dict:
    """The input_json data: facts about the capture. No candle prices or volumes."""
    return {
        "ticker": symbol,
        "interval": timeframe,
        "session": policy,
        "view": view_mode,
        "capture_time_utc": iso_ms(capture_ms),
        "last_completed_candle": {"start_utc": iso_ms(cutoff_start_ms), "end_utc": iso_ms(cutoff_end_ms)},
        "forming_candle_start_utc": iso_ms(forming_start_ms),
        "completed_candles_visible": completed_visible,
        # A synthetic sample is static by design, so it is never "stale".
        "is_stale": view_mode != "sample" and feed_state not in LIVE_FRESH_STATES,
        "feed_state": feed_state,
        "feed_state_source": feed_state_source,
        "volume_status": volume_status,
    }


def build_body(model: str, capture: Capture, context: dict, limitations: str) -> dict:
    """The POST /v1/decisions body: image + context + limitations in one user message, one question."""
    return {
        "model": model,
        "input": [{
            "role": "user",
            "content": [
                {"type": "input_text", "text": TASK_TEXT},
                {"type": "input_image", "image_url": capture.data_url(), "detail": "high"},
                {"type": "input_json", "data": context},
                {"type": "input_text", "text": "Chart limitations: " + limitations},
            ],
        }],
        "questions": [QUESTION],
    }


def read_answer(response: dict, name: str = QUESTION_NAME, allowed: tuple = ALLOWED_VALUES) -> dict:
    """Find our answer by name and label it. Never substitutes a choice; never invents a probability."""
    answers = response.get("answers") if isinstance(response, dict) else None
    if not isinstance(answers, list):
        return _failed("invalid_answer", "the response has no answers array")
    answer = next((a for a in answers if isinstance(a, dict) and a.get("name") == name), None)
    if answer is None:
        return _failed("invalid_answer", f"no answer named {name!r}")
    if answer.get("type") == "refusal":
        return _failed("refusal", "the model declined to answer this question")
    if answer.get("type") != "choice":
        return _failed("invalid_answer", f"expected a choice answer, got type {answer.get('type')!r}")
    choice = answer.get("choice")
    probabilities = answer.get("probabilities") if isinstance(answer.get("probabilities"), list) else []
    confidence = answer.get("confidence") if isinstance(answer.get("confidence"), (int, float)) else None
    if choice not in allowed:
        out = _failed("invalid_answer", f"unsupported choice {choice!r} (allowed: {', '.join(allowed)})")
        out.update(probabilities=probabilities, confidence=confidence)
        return out
    match = next((p for p in probabilities if isinstance(p, dict) and p.get("value") == choice), None)
    prob = match.get("probability") if match else None
    return {
        "status": "answered",
        "choice": choice,
        "choice_probability": float(prob) if isinstance(prob, (int, float)) and not isinstance(prob, bool) else None,
        "probabilities": probabilities,
        "confidence": confidence,
        "error": None,
    }


def _failed(status: str, error: str) -> dict:
    return {"status": status, "choice": None, "choice_probability": None, "probabilities": None,
            "confidence": None, "error": error}


def run_decision(provider: DecisionProvider, model: str, timeout_s: float, capture: Capture, context: dict,
                 limitations: str) -> dict:
    """Call the provider once and return the fields to store (no database access here)."""
    body = build_body(model, capture, context, limitations)
    started = time.perf_counter()
    response = None
    try:
        response = provider.create(body, timeout_s)
        result = read_answer(response)
        model = response.get("model") or model
    except ProviderFailure as exc:
        result = _failed(exc.status, exc.reason)
    except Exception as exc:  # an unexpected provider bug must still produce a stored, labelled row
        result = _failed("provider_error", redact(f"{type(exc).__name__}: {exc}")[:300])
    latency = int((time.perf_counter() - started) * 1000)
    return dict(result, provider=provider.name, model=model, latency_ms=latency,
                response={k: response.get(k) for k in ("model", "answers", "usage")} if isinstance(response, dict) else None)


# ------------------------------------------------------------------ SQLite
COLUMNS = ("decision_id, created_at_us, symbol, timeframe, policy, view_mode, cutoff_start_ms, status, choice, "
           "choice_probability, probabilities_json, confidence, provider, model, question_json, context_json, "
           "limitations_text, response_json, error, latency_ms, image_sha256, image_width, image_height")


def save_decision(conn: sqlite3.Connection, *, symbol: str, timeframe: str, policy: str | None, view_mode: str,
                  cutoff_start_ms: int | None, outcome: dict, context: dict, limitations: str,
                  capture: Capture | None) -> int:
    conn.execute("BEGIN IMMEDIATE")
    try:
        cur = conn.execute(
            "INSERT INTO decisions (created_at_us, symbol, timeframe, policy, view_mode, cutoff_start_ms, status, "
            "choice, choice_probability, probabilities_json, confidence, provider, model, question_json, "
            "context_json, limitations_text, response_json, error, latency_ms, image_png, image_sha256, "
            "image_width, image_height) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (now_us(), symbol, timeframe, policy, view_mode, cutoff_start_ms, outcome["status"], outcome["choice"],
             outcome["choice_probability"], _dump(outcome["probabilities"]), outcome["confidence"],
             outcome["provider"], outcome["model"], json.dumps(QUESTION), json.dumps(context), limitations,
             _dump(outcome.get("response")), outcome["error"], outcome.get("latency_ms"),
             capture.png if capture else None, capture.sha256 if capture else None,
             capture.width if capture else None, capture.height if capture else None))
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return int(cur.lastrowid)


def _dump(value) -> str | None:
    return None if value is None else json.dumps(value)


def row_to_dict(row: sqlite3.Row) -> dict:
    d = dict(row)
    for key in ("probabilities_json", "question_json", "context_json", "response_json"):
        raw = d.pop(key)
        d[key.removesuffix("_json")] = json.loads(raw) if raw else None
    d["image_url"] = f"/api/decisions/{d['decision_id']}/image" if d.get("image_sha256") else None
    return d


def get_decision(conn: sqlite3.Connection, decision_id: int) -> dict | None:
    row = conn.execute(f"SELECT {COLUMNS} FROM decisions WHERE decision_id = ?", (decision_id,)).fetchone()
    return row_to_dict(row) if row else None


def list_decisions(conn: sqlite3.Connection, symbol: str, timeframe: str | None, limit: int) -> list[dict]:
    sql = f"SELECT {COLUMNS} FROM decisions WHERE symbol = ?"
    params: list = [symbol]
    if timeframe:
        sql += " AND timeframe = ?"
        params.append(timeframe)
    sql += " ORDER BY decision_id DESC LIMIT ?"
    params.append(limit)
    return [row_to_dict(r) for r in conn.execute(sql, params).fetchall()]


def decision_image(conn: sqlite3.Connection, decision_id: int) -> bytes | None:
    row = conn.execute("SELECT image_png FROM decisions WHERE decision_id = ?", (decision_id,)).fetchone()
    return row[0] if row and row[0] is not None else None
