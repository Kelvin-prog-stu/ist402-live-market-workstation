"""Yahoo Finance stream adapter.

Connection: yfinance's ``AsyncWebSocket`` (wss://streamer.finance.yahoo.com/?version=2)
opens the socket, sends the subscribe message and runs yfinance's 15-second
re-subscribe heartbeat. We read frames from that socket ourselves instead of
calling ``AsyncWebSocket.listen()`` because, in yfinance 1.8.0, ``listen()``
(a) passes only the decoded dict to the handler, so the original frame could
not be stored, and (b) after a dropped connection sleeps 3 s and calls
``_connect()``, which does nothing while the old socket object is still set, so
it never re-establishes the stream. Reconnects are owned by
``app.live.collector`` with bounded backoff.

Payload facts verified from captured frames on 2026-11-11 (docs/verification.md):
  * frame = JSON ``{"type": "pricing", "message": <base64 protobuf PricingData>}``
  * ``time``: epoch **milliseconds** (UTC), sent as a string (protobuf int64 JSON
    mapping); captured values had whole-second resolution
  * ``price``: protobuf float32 last price; rounded here to ``price_hint`` decimals
  * ``day_volume``: running session total (absent overnight for equities; a
    rolling 24h dollar figure for crypto)
  * ``market_hours``: 0 pre, 1 regular, 2 post, 3 extended (yfinance proto
    comments); 4 is not documented, was observed for US equities at 01:21 ET and
    is labelled ``overnight`` (inferred). proto3 omits zero values, so pre-market
    frames arrive without the field (observed from 05:20 ET).
  * ``day_volume`` is likewise omitted when it is 0 (pre-market/overnight equities):
    an absent field cannot be told apart from zero, so volume stays unknown until a
    running total is actually sent.
  * no provider event id, sequence number or correction flag exists
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from typing import AsyncIterator, Iterable

from google.protobuf.json_format import MessageToDict
from yfinance.pricing_pb2 import PricingData

from ..contracts import Normalized

PROVIDER = "yahoo"

MARKET_HOURS = {0: "pre", 1: "regular", 2: "post", 3: "extended", 4: "overnight"}

FUTURE_TOLERANCE_MS = 5 * 60 * 1000  # source time this far ahead of receipt is rejected
MAX_AGE_MS = 7 * 24 * 3600 * 1000  # source time older than a week is rejected


def decode_pricing(b64: str) -> dict:
    """Decode one base64 PricingData message exactly as yfinance does."""
    raw = base64.b64decode(b64, validate=True)
    msg = PricingData()
    msg.ParseFromString(raw)
    return MessageToDict(msg, preserving_proto_field_name=True)


def canonical_key(payload: dict) -> str:
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def quantize_price(value: float, hint: int) -> str:
    """Round a float32-decoded price to the provider's decimal precision."""
    decimals = max(0, min(int(hint), 8))
    quantum = Decimal(1).scaleb(-decimals)
    return str(Decimal(repr(float(value))).quantize(quantum, rounding=ROUND_HALF_EVEN))


def _int_or_none(value) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def normalize_frame(raw_frame: str, receipt_time_us: int, subscribed: Iterable[str] | None = None) -> Normalized:
    """Map one Yahoo frame to a ``Normalized`` observation (never raises)."""

    def bad(reason: str, **kw) -> Normalized:
        base = dict(provider=PROVIDER, symbol=None, source_time_ms=None, price=None, price_raw=None,
                    cumulative_volume=None, market_hours=None)
        base.update(kw)
        return Normalized(invalid_reason=reason, **base)

    try:
        envelope = json.loads(raw_frame)
    except (TypeError, ValueError):
        return bad("frame_not_json")
    if not isinstance(envelope, dict):
        return bad("frame_not_object")
    b64 = envelope.get("message")
    if not isinstance(b64, str) or not b64:
        return bad("missing_message_field")
    try:
        payload = decode_pricing(b64)
    except Exception as exc:  # malformed base64 or protobuf
        return bad(f"protobuf_decode_failed: {type(exc).__name__}", payload_b64=b64)

    key = canonical_key(payload)
    symbol = payload.get("id") or None
    source_ms = _int_or_none(payload.get("time"))
    hint = _int_or_none(payload.get("price_hint"))
    price_raw = payload.get("price")
    cum = _int_or_none(payload.get("day_volume"))
    # proto3 does not serialize zero values, so an absent market_hours is code 0 (PRE_MARKET). Observed on
    # 2026-11-11: equities resumed at 05:20 ET with the field absent until the regular session.
    mh_code = payload.get("market_hours", 0)
    market_hours = MARKET_HOURS.get(mh_code, f"code_{mh_code}")

    common = dict(
        provider=PROVIDER,
        symbol=symbol,
        source_time_ms=source_ms,
        price=None,
        price_raw=float(price_raw) if isinstance(price_raw, (int, float)) else None,
        cumulative_volume=cum,
        market_hours=market_hours,
        payload_b64=b64,
        payload=payload,
        payload_key=key,
        extras={
            "currency": payload.get("currency"),
            "exchange": payload.get("exchange"),
            "quote_type": payload.get("quote_type"),
            "price_hint": hint,
        },
    )

    reason = None
    receipt_ms = receipt_time_us // 1000
    if not symbol:
        reason = "missing_symbol"
    elif subscribed is not None and symbol not in set(subscribed):
        reason = "unsubscribed_symbol"
    elif source_ms is None or source_ms <= 0:
        reason = "missing_source_time"
    elif source_ms > receipt_ms + FUTURE_TOLERANCE_MS:
        reason = "source_time_in_future"
    elif source_ms < receipt_ms - MAX_AGE_MS:
        reason = "source_time_too_old"
    elif not isinstance(price_raw, (int, float)) or not math.isfinite(float(price_raw)):
        reason = "missing_or_non_finite_price"
    elif float(price_raw) <= 0:
        reason = "non_positive_price"
    elif cum is not None and cum < 0:
        reason = "negative_volume"

    if reason is not None:
        return Normalized(invalid_reason=reason, **common)

    try:
        common["price"] = quantize_price(float(price_raw), hint if hint is not None else 2)
    except (InvalidOperation, ValueError):
        return Normalized(invalid_reason="price_not_decimal", **common)
    return Normalized(**common)


class YahooStream:
    """One upstream connection attempt (create a new instance per attempt)."""

    def __init__(self, url: str, symbols: Iterable[str]):
        import yfinance as yf  # imported lazily so tests can run without network

        self.url = url
        self.symbols = list(symbols)
        self.client = yf.AsyncWebSocket(url=url, verbose=False)

    async def open(self) -> None:
        # subscribe() connects (websockets defaults: 10 s open timeout, 20 s ping
        # interval/timeout), sends {"subscribe": [...]} and starts the heartbeat.
        await self.client.subscribe(self.symbols)

    async def frames(self) -> AsyncIterator[str]:
        ws = self.client._ws  # the websockets ClientConnection opened by yfinance
        if ws is None:
            raise ConnectionError("stream not open")
        async for raw in ws:
            yield raw if isinstance(raw, str) else raw.decode("utf-8", "replace")

    async def close(self) -> None:
        try:
            await self.client.close()
        except Exception:
            pass


def library_versions() -> str:
    import websockets
    import yfinance

    return f"yfinance {yfinance.__version__}; websockets {websockets.__version__}"
