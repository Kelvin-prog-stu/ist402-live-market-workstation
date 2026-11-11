"""Yahoo payload normalization.

Real frames: tests/fixtures/yahoo_frames_captured_2026-11-11.json (captured from the
live stream; see its provenance field). Synthetic frames: built here with the same
protobuf class yfinance ships (PricingData) and labelled synthetic.
"""

import base64
import json

from yfinance.pricing_pb2 import PricingData

from app.provider.yahoo import normalize_frame, quantize_price
from conftest import BACKEND, ms

CAPTURED = json.loads((BACKEND / "tests" / "fixtures" / "yahoo_frames_captured_2026-11-11.json").read_text())


def synthetic_frame(**fields) -> str:
    msg = PricingData(**fields)
    return json.dumps({"type": "pricing", "message": base64.b64encode(msg.SerializeToString()).decode()})


def test_captured_equity_frame_decodes_time_in_milliseconds_and_overnight_label():
    f = next(x for x in CAPTURED["frames"] if x["symbol"] == "AAPL")
    n = normalize_frame(f["raw_frame"], f["receipt_time_us"], ["AAPL"])
    assert n.invalid_reason is None
    assert n.source_time_ms == 1794378088000  # 2026-11-11T06:21:28Z, i.e. milliseconds
    assert 0 < f["receipt_time_us"] // 1000 - n.source_time_ms < 5_000  # receipt lag of a few seconds
    assert n.price == "347.33" and n.market_hours == "overnight"
    assert n.cumulative_volume is None  # no running volume overnight
    assert n.provider_event_id is None and n.provider_seq is None  # Yahoo has no event identity


def test_captured_crypto_frame_carries_rolling_volume_fields():
    f = next(x for x in CAPTURED["frames"] if x["symbol"] == "BTC-USD")
    n = normalize_frame(f["raw_frame"], f["receipt_time_us"], ["BTC-USD"])
    p = n.payload
    assert p["day_volume"] == p["vol_24hr"] == p["last_size"]  # one rolling 24h figure, not a trade size
    assert n.market_hours == "regular"


def test_price_is_rounded_to_price_hint_from_float32():
    # 228.53 is not exact in float32 (228.52999877929688); price_hint 2 restores the quote.
    frame = synthetic_frame(id="AAPL", price=228.53, time=ms("2026-11-09T15:00:05Z"), price_hint=2,
                            day_volume=41_529_117, market_hours=1)
    n = normalize_frame(frame, ms("2026-11-09T15:00:06Z") * 1000, ["AAPL"])
    assert n.price == "228.53" and n.cumulative_volume == 41_529_117 and n.market_hours == "regular"
    assert quantize_price(73791.2578125, 2) == "73791.26"


def test_absent_market_hours_is_pre_market_because_proto3_omits_zero():
    # Synthetic pre-market frame: market_hours=0 and day_volume=0 are not serialized at all.
    frame = synthetic_frame(id="AAPL", price=347.1, time=ms("2026-11-11T11:20:00Z"), price_hint=2,
                            market_hours=0, day_volume=0)
    n = normalize_frame(frame, ms("2026-11-11T11:20:02Z") * 1000, ["AAPL"])
    assert "market_hours" not in n.payload and "day_volume" not in n.payload
    assert n.market_hours == "pre"
    assert n.cumulative_volume is None  # absent cannot be told apart from zero: stays unknown


def test_identical_frames_have_identical_payload_keys():
    a = synthetic_frame(id="AAPL", price=100.0, time=ms("2026-11-09T15:00:05Z"), price_hint=2)
    b = synthetic_frame(id="AAPL", price=100.0, time=ms("2026-11-09T15:00:05Z"), price_hint=2)
    c = synthetic_frame(id="AAPL", price=100.01, time=ms("2026-11-09T15:00:05Z"), price_hint=2)
    rec = ms("2026-11-09T15:00:06Z") * 1000
    ka, kb, kc = (normalize_frame(x, rec, ["AAPL"]).payload_key for x in (a, b, c))
    assert ka == kb != kc


def test_rejected_frames_say_why():
    rec = ms("2026-11-09T15:00:06Z") * 1000
    assert normalize_frame("{oops", rec).invalid_reason == "frame_not_json"
    assert normalize_frame(json.dumps({"type": "pricing"}), rec).invalid_reason == "missing_message_field"
    assert normalize_frame(json.dumps({"message": "%%%"}), rec).invalid_reason.startswith("protobuf_decode_failed")
    future = synthetic_frame(id="AAPL", price=1.0, time=ms("2026-11-09T16:00:00Z"), price_hint=2)
    assert normalize_frame(future, rec, ["AAPL"]).invalid_reason == "source_time_in_future"
    negative = synthetic_frame(id="AAPL", price=-1.0, time=ms("2026-11-09T15:00:05Z"))
    assert normalize_frame(negative, rec, ["AAPL"]).invalid_reason == "non_positive_price"
    # proto3 does not serialize default values: a 0.0 price arrives as a missing field.
    zero = synthetic_frame(id="AAPL", price=0.0, time=ms("2026-11-09T15:00:05Z"))
    assert normalize_frame(zero, rec, ["AAPL"]).invalid_reason == "missing_or_non_finite_price"
    other = synthetic_frame(id="MSFT", price=1.0, time=ms("2026-11-09T15:00:05Z"))
    assert normalize_frame(other, rec, ["AAPL"]).invalid_reason == "unsubscribed_symbol"
