"""Decision API (In-class Activity 3). The model is a TEST DOUBLE here; no network call is made.

Answers below are constructed responses in the documented POST /v1/decisions format, labelled as
test data. The chart PNG is generated in the test (a blank synthetic image).
"""

import base64
import json
import struct
import zlib

import pytest
from fastapi.testclient import TestClient

from app.decisions.provider import ProviderFailure, redact
from app.decisions.question import ALLOWED_VALUES, QUESTION
from app.decisions.service import InvalidCapture, build_body, decode_png, read_answer
from app.main import create_app
from app.storage.db import connect
from conftest import FixtureRecorder, make_settings
from test_replay import SCRIPT


def png_bytes(width=320, height=200) -> bytes:
    raw = b"".join(b"\x00" + b"\xff\xff\xff" * width for _ in range(height))
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def data_url(png: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(png).decode()


def choice_answer(choice, probs, confidence=0.9, name="chart_signal"):
    return {"model": "gpt-6-luna", "usage": {"input_tokens": 1}, "answers": [
        {"type": "choice", "name": name, "choice": choice, "confidence": confidence,
         "probabilities": [{"value": v, "probability": p} for v, p in probs]}]}


class FakeProvider:
    name = "test-double"

    def __init__(self, response=None, failure=None, configured=True):
        self.response, self.failure, self._configured = response, failure, configured
        self.bodies = []

    def configured(self):
        return self._configured

    def create(self, body, timeout_s):
        self.bodies.append(body)
        if self.failure:
            raise self.failure
        return self.response


# ------------------------------------------------------------ answer reading (pure)
def test_choice_probability_is_matched_by_value_not_position():
    out = read_answer(choice_answer("wait", [("long", 0.10), ("wait", 0.85), ("short", 0.05)]))
    assert (out["status"], out["choice"], out["choice_probability"]) == ("answered", "wait", 0.85)
    assert out["confidence"] == 0.9  # kept separately, never used as the choice probability


def test_zero_probability_is_a_value_and_a_missing_one_is_unavailable():
    assert read_answer(choice_answer("long", [("long", 0.0), ("wait", 1.0)]))["choice_probability"] == 0.0
    assert read_answer(choice_answer("long", [("wait", 1.0)]))["choice_probability"] is None


def test_refusal_unsupported_choice_and_missing_answer_are_not_a_wait():
    refusal = read_answer({"answers": [{"type": "refusal", "name": "chart_signal"}]})
    assert refusal["status"] == "refusal" and refusal["choice"] is None
    bad = read_answer(choice_answer("hold", [("hold", 1.0)]))
    assert bad["status"] == "invalid_answer" and bad["choice"] is None and "hold" in bad["error"]
    other = read_answer(choice_answer("long", [("long", 1.0)], name="something_else"))
    assert other["status"] == "invalid_answer"
    assert read_answer({"no": "answers"})["status"] == "invalid_answer"


def test_capture_validation_rejects_unreadable_images():
    cap = decode_png(data_url(png_bytes()))
    assert (cap.width, cap.height) == (320, 200)
    for bad in ("not a url", "data:image/jpeg;base64,AAAA", "data:image/png;base64,@@@",
                data_url(b"GIF89a" + b"\x00" * 40), data_url(png_bytes(10, 10))):
        with pytest.raises(InvalidCapture):
            decode_png(bad)


def test_request_body_sends_image_context_and_one_named_choice_question():
    cap = decode_png(data_url(png_bytes()))
    body = build_body("gpt-6-luna", cap, {"ticker": "AAPL"}, "limits")
    parts = body["input"][0]["content"]
    assert [p["type"] for p in parts] == ["input_text", "input_image", "input_json", "input_text"]
    assert parts[1]["image_url"] == data_url(png_bytes()) and parts[2]["data"] == {"ticker": "AAPL"}
    assert body["questions"] == [QUESTION] and QUESTION["name"] == "chart_signal"
    assert tuple(c["value"] for c in QUESTION["choices"]) == ALLOWED_VALUES == ("long", "short", "wait")


def test_key_shaped_text_is_redacted_from_errors():
    assert "abcd1234" not in redact("Incorrect API key provided: sk-proj-****abcd1234")


# ------------------------------------------------------------ route + SQLite
@pytest.fixture
def settings(tmp_path):
    s = make_settings(tmp_path, live=False)
    rec = FixtureRecorder(s.db_path)
    for t, p, v, r, kw in SCRIPT:
        rec.send(t, p, v, recv=r, **kw)
    rec.close()
    return s


def request_body(**kw):
    body = {"image": data_url(png_bytes()), "symbol": "AAPL", "timeframe": "1m", "policy": "regular",
            "view_mode": "replay", "capture_time_ms": 1794236700000, "cutoff_start_ms": 1794236460000,
            "cutoff_end_ms": 1794236520000, "forming_start_ms": None, "completed_visible": 4,
            "feed_state": "receiving"}
    body.update(kw)
    return body


def counts(settings):
    conn = connect(settings.db_path, readonly=True)
    try:
        return [conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("observations", "decisions")]
    finally:
        conn.close()


def test_answered_decision_is_saved_with_the_exact_png_and_question(settings):
    provider = FakeProvider(choice_answer("long", [("long", 0.72), ("short", 0.03), ("wait", 0.25)]))
    with TestClient(create_app(settings, decision_provider=provider)) as client:
        assert client.get("/api/health").json()["decisions"] == {"provider": "test-double", "model": "gpt-6-luna",
                                                                 "configured": "yes"}
        res = client.post("/api/decisions", json=request_body())
        assert res.status_code == 200
        d = res.json()
        assert (d["status"], d["choice"], d["choice_probability"], d["confidence"]) == ("answered", "long", 0.72, 0.9)
        assert d["question"] == QUESTION and d["context"]["ticker"] == "AAPL"
        assert d["context"]["is_stale"] is False and "prices" not in json.dumps(d["context"])
        sent = provider.bodies[0]["input"][0]["content"][1]["image_url"]
        img = client.get(d["image_url"])
        assert img.headers["content-type"] == "image/png" and data_url(img.content) == sent  # decodable, same PNG
        listed = client.get("/api/decisions?symbol=aapl&timeframe=1m").json()
        assert [x["decision_id"] for x in listed] == [d["decision_id"]]
    assert counts(settings) == [9, 1]  # observations untouched; one decision row


@pytest.mark.parametrize("failure,status", [
    (ProviderFailure("timeout", "no response within 30 s"), "timeout"),
    (ProviderFailure("provider_error", "HTTP 500: server error"), "provider_error"),
    (ProviderFailure("not_configured", "OPENAI_API_KEY is not set"), "not_configured"),
    (RuntimeError("unexpected bug sk-proj-secretvalue123"), "provider_error"),
])
def test_provider_failures_get_their_own_status(settings, failure, status):
    with TestClient(create_app(settings, decision_provider=FakeProvider(failure=failure))) as client:
        d = client.post("/api/decisions", json=request_body()).json()
    assert d["status"] == status and d["choice"] is None and d["error"]
    assert "secretvalue" not in d["error"]


def test_unreadable_capture_and_missing_completed_candle_are_rejected_and_recorded(settings):
    provider = FakeProvider(choice_answer("wait", [("wait", 1.0)]))
    with TestClient(create_app(settings, decision_provider=provider)) as client:
        bad = client.post("/api/decisions", json=request_body(image="data:image/png;base64,AAAA"))
        assert bad.status_code == 422 and "recapture" in bad.json()["detail"]["message"]
        none = client.post("/api/decisions", json=request_body(cutoff_start_ms=None))
        assert none.status_code == 422 and none.json()["detail"]["decision"]["status"] == "invalid_input"
        assert client.post("/api/decisions", json=request_body(timeframe="2m")).status_code == 400
    assert provider.bodies == [] and counts(settings) == [9, 2]


def test_with_live_collection_the_row_is_written_by_the_recorders_writer_thread(tmp_path):
    # Regression (2026-11-17, laptop): with the live recorder running, a second write connection waited over
    # 5 s for the SQLite lock and the answered request failed with "database is locked" (HTTP 500, no row).
    from app.provider.fixture import normalize_fixture_frame
    from test_collector import ScriptedStream
    s = make_settings(tmp_path, live=True)
    ScriptedStream.script = []  # every connection attempt is refused; the collector and its writer still run
    provider = FakeProvider(choice_answer("short", [("short", 0.6), ("wait", 0.4)]))
    app = create_app(s, stream_factory=ScriptedStream, normalizer=normalize_fixture_frame, provider="fixture",
                     decision_provider=provider)
    with TestClient(app) as client:
        threads = []
        original = app.state.collector.write

        async def spy(fn, *a, **kw):
            import threading
            result = await original(lambda conn: (threads.append(threading.current_thread().name), fn(conn))[1])
            return result

        app.state.collector.write = spy
        d = client.post("/api/decisions", json=request_body(view_mode="live")).json()
    assert (d["status"], d["choice"], d["choice_probability"]) == ("answered", "short", 0.6)
    assert threads and threads[0].startswith("sqlite-writer")


def test_a_v1_database_is_upgraded_in_place_without_touching_its_rows(settings):
    from app import SCHEMA_VERSION
    from app.storage.db import init_db
    conn = connect(settings.db_path)
    conn.execute("DROP TABLE decisions")  # make it look like a database created by the v1 code
    conn.execute("DROP TABLE watchlist_captures")
    conn.execute("UPDATE schema_info SET value = '1' WHERE key = 'schema_version'")
    before = conn.execute("SELECT * FROM observations ORDER BY obs_id").fetchall()
    conn.close()
    info = init_db(settings.db_path)
    conn = connect(settings.db_path, readonly=True)
    try:
        assert info["created"] is False
        assert conn.execute("SELECT value FROM schema_info WHERE key='schema_version'").fetchone()[0] == str(SCHEMA_VERSION)
        assert conn.execute("SELECT COUNT(*) FROM decisions").fetchone()[0] == 0
        assert [tuple(r) for r in conn.execute("SELECT * FROM observations ORDER BY obs_id")] == \
               [tuple(r) for r in before]
    finally:
        conn.close()


def test_live_view_uses_the_backend_feed_state_for_staleness(settings):
    provider = FakeProvider(choice_answer("wait", [("wait", 0.9)]))
    with TestClient(create_app(settings, decision_provider=provider)) as client:
        d = client.post("/api/decisions", json=request_body(view_mode="live", feed_state="receiving")).json()
    # The live feed is off in this test (LMW_LIVE=0), so the backend reports it, not the browser's claim.
    assert d["context"]["feed_state"] == "off" and d["context"]["is_stale"] is True
