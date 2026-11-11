"""Synthetic fixture provider (TEST DATA ONLY).

Yahoo sends no event identifiers, so a Yahoo message can never be identified as
a correction. This adapter lets tests exercise the provider-neutral revision
path with an explicit ``event_id`` and an optional ``corrects`` reference, the
way a feed with trade identifiers would. Every frame must carry
``"fixture": "synthetic"`` and is stored with provider ``fixture``.
"""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation

from ..contracts import Normalized
from .yahoo import canonical_key

PROVIDER = "fixture"


def fixture_frame(symbol: str, time_ms: int, price: str, day_volume: int | None = None, *,
                  event_id: str | None = None, corrects: str | None = None,
                  market_hours: str = "regular", seq: int | None = None) -> str:
    body = {"fixture": "synthetic", "symbol": symbol, "time_ms": time_ms, "price": price,
            "day_volume": day_volume, "event_id": event_id, "corrects": corrects,
            "market_hours": market_hours, "seq": seq}
    return json.dumps(body, sort_keys=True)


def normalize_fixture_frame(raw_frame: str, receipt_time_us: int, subscribed=None) -> Normalized:
    try:
        body = json.loads(raw_frame)
    except ValueError:
        return Normalized(PROVIDER, None, None, None, None, None, None, invalid_reason="frame_not_json")
    if body.get("fixture") != "synthetic":
        return Normalized(PROVIDER, None, None, None, None, None, None, invalid_reason="not_a_synthetic_fixture")
    payload = {k: v for k, v in body.items() if v is not None}
    common = dict(
        provider=PROVIDER,
        symbol=body.get("symbol"),
        source_time_ms=body.get("time_ms"),
        price=None,
        price_raw=None,
        cumulative_volume=body.get("day_volume"),
        market_hours=body.get("market_hours"),
        provider_event_id=body.get("event_id"),
        provider_seq=body.get("seq"),
        corrects_event_id=body.get("corrects"),
        payload=payload,
        payload_key=canonical_key(payload),
    )
    reason = None
    try:
        price = Decimal(str(body.get("price")))
        if not price.is_finite() or price <= 0:
            reason = "non_positive_price"
    except (InvalidOperation, TypeError):
        reason = "missing_or_non_finite_price"
    if not body.get("symbol"):
        reason = "missing_symbol"
    elif subscribed is not None and body.get("symbol") not in set(subscribed):
        reason = "unsubscribed_symbol"
    elif not isinstance(body.get("time_ms"), int) or body["time_ms"] <= 0:
        reason = "missing_source_time"
    elif body.get("day_volume") is not None and body["day_volume"] < 0:
        reason = "negative_volume"
    if reason:
        return Normalized(invalid_reason=reason, **common)
    common["price"] = str(price)
    common["price_raw"] = float(price)
    return Normalized(**common)
