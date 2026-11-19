"""Watchlist agents (In-class Activity 5). SYNTHETIC TEST DATA; the agents and the Decision API are TEST DOUBLES.

Recording (provider "fixture", provenance synthetic_test), cutoff 2026-11-09 15:05 UTC (10:05 ET):
  AAPL  15:03 O355.00 C354.65 (red), 15:04 O354.70 C355.00 (green): rise +0.35, ready
  MSFT  15:03 C210.00, 15:04 C209.00: fall, ready
  NVDA  15:03 C76.00, 15:04 C76.00: flat, ready
  SPY   last bar 15:01: stale
  TSLA  no data: missing
Model turns are scripted (constructed, not model output); they test the coordinator, validation, limits and log.
"""

import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from app.decisions.provider import ProviderFailure
from app.main import create_app
from app.storage.db import connect
from conftest import FixtureRecorder, make_settings, ms
from test_agent import FakeClaude, text
from test_decisions import FakeProvider, choice_answer, data_url, png_bytes

SYMS = ("AAPL", "MSFT", "NVDA", "SPY", "TSLA")
CUT = ms("2026-11-09T15:05:00Z")
FRAMES = [  # (symbol, source time, price)
    ("AAPL", "15:02:10", "355.10"), ("AAPL", "15:02:50", "355.00"),
    ("AAPL", "15:03:05", "355.00"), ("AAPL", "15:03:50", "354.65"),
    ("AAPL", "15:04:05", "354.70"), ("AAPL", "15:04:50", "355.00"),
    ("MSFT", "15:03:10", "210.20"), ("MSFT", "15:03:40", "210.00"),
    ("MSFT", "15:04:10", "209.80"), ("MSFT", "15:04:40", "209.00"),
    ("NVDA", "15:03:10", "76.10"), ("NVDA", "15:03:40", "76.00"),
    ("NVDA", "15:04:10", "75.90"), ("NVDA", "15:04:40", "76.00"),
    ("SPY", "15:00:10", "731.00"), ("SPY", "15:01:30", "731.20"),
]


def tool(name, uid, **inp):
    return {"stop_reason": "tool_use", "model": "fake-claude", "usage": {"input_tokens": 5, "output_tokens": 5},
            "content": [{"type": "tool_use", "id": uid, "name": name, "input": inp}]}


def scan(*cands):
    return [tool("read_watchlist", "s1"),
            tool("submit_shortlist", "s2", candidates=[{"ticker": t, "capture_id": c, "observation": f"{t} rose"}
                                                       for t, c in cands])]


def decide():
    return [tool("read_decision_rules", "d1"), tool("assess_chart", "d2")]


AAPL_ID = "AAPL-20261109T1505Z"


@pytest.fixture
def settings(tmp_path):
    s = make_settings(tmp_path, live=False, symbols=SYMS)
    rec = FixtureRecorder(s.db_path, symbols=SYMS)
    for sym, t, price in FRAMES:
        src = f"2026-11-09T{t}Z"
        rec.send(src, price, None, recv=f"2026-11-09T{t[:6]}{int(t[6:]) + 1:02d}Z", symbol=sym)
    rec.close()
    return s


def make(settings, claude, provider=None):
    provider = provider or FakeProvider(choice_answer("wait", [("long", 0.3), ("short", 0.24), ("wait", 0.46)]))
    app = create_app(settings, decision_provider=provider, chat_client_factory=lambda: claude)
    return app, provider


def prepare(client, cutoff=CUT, img=None):
    ev = client.get(f"/api/watchlist/evidence?cutoff_ms={cutoff}").json()
    images = {r["symbol"]: img or data_url(png_bytes()) for r in ev["rows"] if r["status"] != "missing"}
    return client.post("/api/watchlist/captures", json={"cutoff_ms": cutoff, "images": images}).json()


def session(client, **kw):
    return client.post("/api/monitor/sessions", json={"min_rise": "0", **kw}).json()["session_id"]


def cycle(client, sid, cutoff=CUT):
    return client.post(f"/api/monitor/sessions/{sid}/cycles", json={"cutoff_ms": cutoff})


# ------------------------------------------------------------------ evidence
def test_evidence_statuses_bar_times_and_labels(settings):
    app, _ = make(settings, FakeClaude())
    with TestClient(app) as client:
        rows = {r["symbol"]: r for r in client.get(f"/api/watchlist/evidence?cutoff_ms={CUT}").json()["rows"]}
    a = rows["AAPL"]
    assert a["capture_id"] == AAPL_ID and a["status"] == "ready" and a["data_label"] == "synthetic test"
    assert [(b["start_ms"], b["open"], b["close"]) for b in a["bars"]] == [
        (ms("2026-11-09T15:03:00Z"), "355.00", "354.65"), (ms("2026-11-09T15:04:00Z"), "354.70", "355.00")]
    assert (rows["MSFT"]["status"], rows["NVDA"]["status"]) == ("ready", "ready")
    assert rows["SPY"]["status"] == "stale" and "15:02 UTC" in rows["SPY"]["status_note"]
    assert rows["TSLA"]["status"] == "missing" and rows["TSLA"]["bars"] == []
    assert all(c["meta"]["complete"] for r in rows.values() for c in r["candles"])  # nothing forming at the cutoff


def test_capture_is_frozen_against_reprepare_and_later_data(settings):
    app, _ = make(settings, FakeClaude())
    with TestClient(app) as client:
        first = prepare(client)
        assert sorted(first["inserted"]) == sorted(f"{s}-20261109T1505Z" for s in SYMS)
        saved = {c["capture_id"]: c for c in first["captures"]}
        assert saved["TSLA-20261109T1505Z"]["image_url"] is None and saved[AAPL_ID]["image_url"]
        # Preparing the same cutoff again with a different render changes nothing.
        again = prepare(client, img=data_url(png_bytes(400, 300)))
        assert again["inserted"] == [] and len(again["unchanged"]) == 5
        assert {c["capture_id"]: c["image_sha256"] for c in again["captures"]} == \
               {c["capture_id"]: c["image_sha256"] for c in first["captures"]}
        rec = FixtureRecorder(settings.db_path, symbols=SYMS)  # new data arrives later (the replay advances)
        rec.send("2026-11-09T15:06:10Z", "356.00", None, recv="2026-11-09T15:06:11Z", symbol="AAPL")
        rec.close()
        later = client.get(f"/api/watchlist/captures?cutoff_ms={CUT}").json()
        assert [c["bars"] for c in later] == [c["bars"] for c in first["captures"]]


def test_observation_received_after_the_cutoff_is_not_evidence(settings):
    rec = FixtureRecorder(settings.db_path, symbols=SYMS)
    # Source time inside the 15:04 bar, but it arrived at 15:05:20, after the cutoff.
    rec.send("2026-11-09T15:04:58Z", "390.00", None, recv="2026-11-09T15:05:20Z", symbol="AAPL")
    rec.close()
    app, _ = make(settings, FakeClaude())
    with TestClient(app) as client:
        rows = {r["symbol"]: r for r in client.get(f"/api/watchlist/evidence?cutoff_ms={CUT}").json()["rows"]}
        later = {r["symbol"]: r for r in
                 client.get(f"/api/watchlist/evidence?cutoff_ms={CUT + 60_000}").json()["rows"]}
    assert rows["AAPL"]["bars"][1]["close"] == "355.00" and rows["AAPL"]["bars"][1]["high"] == "355.00"
    assert later["AAPL"]["bars"][1]["high"] == "390.00"  # visible once the cutoff is after its arrival


# ------------------------------------------------------------------ coordinated runs
def test_scanner_selects_aapl_and_the_decision_api_returns_wait(settings):
    claude = FakeClaude(*scan(("AAPL", AAPL_ID)), *decide())
    app, provider = make(settings, claude)
    with TestClient(app) as client:
        prepare(client)
        sid = session(client)
        r = cycle(client, sid).json()
    c = r["cycle"]
    a = c["assessments"][AAPL_ID]
    assert c["state"] == "completed" and [x["ticker"] for x in c["candidates"]] == ["AAPL"]
    assert (a["label"], a["probability"], a["chart_time_utc"], a["candle_utc"]) == (
        "WAIT (probability: 0.46)", 0.46, "2026-11-09T15:05:00Z", "2026-11-09T15:04:00Z")
    assert r["session"]["calls"] == 5  # 2 scanner + 2 decision-agent model calls + 1 Decision API call
    sent = provider.bodies[0]["input"][0]["content"]
    assert sent[1]["image_url"] == data_url(png_bytes())  # the saved image, retrieved by capture ID
    assert sent[2]["data"]["capture_time_utc"] == "2026-11-09T15:05:00Z"
    log = r["session"]["log"]
    assert any(e["actor"] == "Evidence" and e["ticker"] == "SPY" for e in log)
    assert any(e["actor"] == "Evidence" and e["ticker"] == "TSLA" and "No chart capture" in e["text"] for e in log)
    ids = [e["capture_id"] for e in log if e["actor"] in ("Decision", "Coordinator") and e["capture_id"]]
    assert ids and set(ids) == {AAPL_ID}  # the same capture ID from retrieval to the recorded result
    scanner_tools_sent = {t["name"] for t in claude.calls[0]["tools"]}
    decision_tools_sent = {t["name"] for t in claude.calls[2]["tools"]}
    assert scanner_tools_sent == {"read_watchlist", "submit_shortlist"}
    assert decision_tools_sent == {"read_decision_rules", "assess_chart"}
    rows = json.loads(claude.calls[1]["messages"][2]["content"][0]["content"])["rows"]
    aapl = next(x for x in rows if x["ticker"] == "AAPL")
    assert aapl["change_usd"] == "+0.35" and aapl["display_closes_usd"] == "354.65 -> 355.00"


def test_no_candidate_ends_the_cycle_without_a_decision_call(settings):
    claude = FakeClaude(*scan())
    app, provider = make(settings, claude)
    with TestClient(app) as client:
        prepare(client)
        sid = session(client, min_rise="0.50")
        r = cycle(client, sid).json()
    assert r["cycle"]["state"] == "completed" and r["cycle"]["assessments"] == {} and provider.bodies == []
    assert r["session"]["log"][-1]["text"] == "No candidates met the scan condition. No Decision API call."
    assert json.loads(claude.calls[1]["messages"][2]["content"][0]["content"])["minimum_rise_usd"] == "0.50"


def test_wrong_ticker_unknown_snapshot_condition_and_duplicates_are_rejected(settings):
    claude = FakeClaude(*scan(("MSFT", AAPL_ID), ("AAPL", "AAPL-20261109T1500Z"), ("NVDA", "NVDA-20261109T1505Z"),
                              ("SPY", "SPY-20261109T1505Z"), ("AAPL", AAPL_ID), ("AAPL", AAPL_ID)), *decide())
    app, provider = make(settings, claude)
    with TestClient(app) as client:
        prepare(client)
        r = cycle(client, session(client)).json()["cycle"]
    reasons = [x["reason"] for x in r["rejected"]]
    assert "does not match capture" in reasons[0] and "not in this cycle" in reasons[1]
    assert "is not more than 0" in reasons[2] and "evidence is stale" in reasons[3]
    assert reasons[4] == "duplicate capture ID in the shortlist"
    assert [c["capture_id"] for c in r["candidates"]] == [AAPL_ID] and len(provider.bodies) == 1


def test_tool_failure_is_logged_without_an_assessment(settings):
    claude = FakeClaude(*scan(("AAPL", AAPL_ID)), *decide(), text("The assessment failed."))
    app, _ = make(settings, claude, FakeProvider(failure=ProviderFailure("provider_error", "HTTP 500: down")))
    with TestClient(app) as client:
        prepare(client)
        r = cycle(client, session(client)).json()
    c = r["cycle"]
    assert c["assessments"] == {} and c["failures"][0]["error"] == "HTTP 500: down"
    assert any(e["kind"] == "error" and "provider_error" in e["text"] for e in r["session"]["log"])


def test_missing_captures_and_scanner_without_evidence(settings):
    claude = FakeClaude(tool("submit_shortlist", "x", candidates=[]))
    app, provider = make(settings, claude)
    with TestClient(app) as client:
        assert cycle(client, session(client)).status_code == 409  # nothing prepared for this cutoff
        prepare(client)
        r = cycle(client, session(client)).json()["cycle"]
    assert r["state"] == "failed" and r["failures"][0]["error"] == "read_watchlist was not called"


def test_each_cutoff_is_assessed_with_its_own_capture(settings):
    rec = FixtureRecorder(settings.db_path, symbols=SYMS)
    rec.send("2026-11-09T15:05:10Z", "355.10", None, recv="2026-11-09T15:05:11Z", symbol="AAPL")
    rec.send("2026-11-09T15:05:50Z", "355.60", None, recv="2026-11-09T15:05:51Z", symbol="AAPL")
    rec.close()
    next_id = "AAPL-20261109T1506Z"
    claude = FakeClaude(*scan(("AAPL", AAPL_ID)), *decide(), *scan(("AAPL", next_id)), *decide())
    app, _ = make(settings, claude)
    with TestClient(app) as client:
        prepare(client)
        prepare(client, cutoff=CUT + 60_000)
        sid = session(client)
        r1 = cycle(client, sid).json()["cycle"]["assessments"][AAPL_ID]
        r2 = cycle(client, sid, CUT + 60_000).json()["cycle"]["assessments"][next_id]
    assert (r1["chart_time_utc"], r1["candle_utc"]) == ("2026-11-09T15:05:00Z", "2026-11-09T15:04:00Z")
    assert (r2["chart_time_utc"], r2["candle_utc"]) == ("2026-11-09T15:06:00Z", "2026-11-09T15:05:00Z")


def test_repeated_delivery_keeps_one_assessment(settings):
    twice = {"stop_reason": "tool_use", "model": "fake", "usage": {},
             "content": [{"type": "tool_use", "id": "a", "name": "assess_chart", "input": {}},
                         {"type": "tool_use", "id": "b", "name": "assess_chart", "input": {}}]}
    claude = FakeClaude(*scan(("AAPL", AAPL_ID)), tool("read_decision_rules", "d1"), twice)
    app, provider = make(settings, claude)
    with TestClient(app) as client:
        prepare(client)
        c = cycle(client, session(client)).json()["cycle"]
    assert len(provider.bodies) == 1 and len(c["duplicates"]) == 1 and list(c["assessments"]) == [AAPL_ID]


class SlowProvider(FakeProvider):
    def __init__(self, *a, delay=1.0, **kw):
        super().__init__(*a, **kw)
        self.delay = delay
        self.started = threading.Event()

    def create(self, body, timeout_s):
        self.started.set()
        time.sleep(self.delay)
        return super().create(body, timeout_s)


def test_stop_during_a_slow_assessment_labels_the_result_late(settings):
    claude = FakeClaude(*scan(("AAPL", AAPL_ID)), *decide())
    provider = SlowProvider(choice_answer("wait", [("wait", 0.46)]), delay=1.0)
    app, _ = make(settings, claude, provider)
    with TestClient(app) as client:
        prepare(client)
        sid = session(client)
        out = {}
        t = threading.Thread(target=lambda: out.update(r=cycle(client, sid).json()))
        t.start()
        assert provider.started.wait(10)
        client.post(f"/api/monitor/sessions/{sid}/stop")
        t.join(20)
        r = out["r"]
        after = cycle(client, sid)
    assert r["cycle"]["assessments"] == {} and r["cycle"]["late"][0]["label"] == "WAIT (probability: 0.46)"
    assert r["session"]["state"] == "stopped" and after.status_code == 409
    assert any(e["kind"] == "late" for e in r["session"]["log"])


def test_session_limit_stops_monitoring_with_candidates_left(settings):
    claude = FakeClaude(*scan(("AAPL", AAPL_ID)), *decide())
    app, provider = make(settings, claude)
    with TestClient(app) as client:
        prepare(client)
        sid = session(client, call_limit=3)
        r = cycle(client, sid).json()
        after = cycle(client, sid)
    assert r["cycle"]["state"] == "limit_reached" and r["session"]["state"] == "limit_reached"
    assert provider.bodies == [] and r["session"]["calls"] == 3 and after.status_code == 409


def test_max_cycles_and_settings_validation(settings):
    claude = FakeClaude(*scan(), *scan())
    app, _ = make(settings, claude)
    with TestClient(app) as client:
        prepare(client)
        sid = session(client, max_cycles=1)
        assert cycle(client, sid).json()["session"]["state"] == "max_cycles"
        assert cycle(client, sid).status_code == 409
        assert client.post("/api/monitor/sessions", json={"min_rise": "-1"}).status_code == 400
        assert client.post("/api/watchlist/captures", json={"cutoff_ms": CUT + 1, "images": {}}).status_code == 400
