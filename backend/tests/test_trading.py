"""Part 4.3: frozen snapshots, analyst + reviewer decisions, Python checks, the paper bot, voice and chat grounding.

Every model reply here is MOCKED (app/trading/fake.py ScriptedDecisions or a local double); every price is
SYNTHETIC TEST DATA delivered through the localhost test feed. Live-provider observations are recorded separately
in docs/verification.md.
"""

from __future__ import annotations

import json
import struct
import zlib

import pytest
from fastapi.testclient import TestClient

from app.agent.openai_chat import from_response, to_input, to_tools
from app.decisions.provider import ProviderFailure
from app.main import create_app
from app.storage.db import connect
from app.trading.fake import ScriptedDecisions
from conftest import make_settings, ms

DAY = "2026-11-18T"  # a past regular session (15:00 UTC = 10:00 New York): every candle is already complete


def png(w: int = 120, h: int = 90) -> str:
    """A small, valid PNG (SYNTHETIC test image) as a data URL."""
    import base64

    raw = b"".join(b"\x00" + bytes([40, 120, 200]) * w for _ in range(h))

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    data = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
    return "data:image/png;base64," + base64.b64encode(data).decode()


class FakeLive:
    name = "fake-live"

    def __init__(self, fail: str | None = None, configured: bool = True):
        self.fail, self._configured, self.calls = fail, configured, []

    def configured(self):
        return self._configured

    def create(self, session, sdp, timeout_s):
        self.calls.append({"session": session, "sdp": sdp})
        if not self._configured:
            raise ProviderFailure("not_configured", "OPENAI_API_KEY is not set in the project .env file")
        if self.fail:
            raise ProviderFailure(self.fail, "scripted live failure (HTTP 503)")
        return {"session_id": "live_test_1", "sdp": "v=0 answer"}


@pytest.fixture
def app_env(tmp_path):
    s = make_settings(tmp_path, live=False)
    s = s.__class__(**{**s.__dict__, "test_feed": True})
    fake, live = ScriptedDecisions(), FakeLive()
    return s, fake, live


def client_for(env):
    s, fake, live = env
    return TestClient(create_app(s, decision_provider=fake, voice_provider=live, chat_client_factory=lambda: None))


def setup(client, cash="1000", buy=4, sell=1, enabled=False):
    aid = client.post("/api/paper/accounts", json={"name": f"Bot test {cash}", "starting_cash": cash}).json()["account_id"]
    assert client.put("/api/chart/sma", json={"short": 2, "long": 3}).status_code == 200
    assert client.put(f"/api/trade-bots/{aid}", json={"enabled": enabled, "symbol": "AAPL", "buy_quantity": buy,
                                                      "sell_quantity": sell}).status_code == 200
    return aid


def price(client, minute: int, p: str, sec: int = 30):
    t = ms(f"{DAY}15:{minute:02d}:{sec:02d}Z")
    return client.post("/api/admin/test-observation", json={"symbol": "AAPL", "price": p, "source_time_ms": t}).json()


def snapshot(client, aid, minute: int | None = None):
    body = {"account_id": aid, "symbol": "AAPL"}
    if minute is not None:
        body["candle_start_ms"] = ms(f"{DAY}15:{minute:02d}:00Z")
    r = client.post("/api/trade-snapshots", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def decide(client, snap_id, purpose="question", image=None):
    body = {"snapshot_id": snap_id, "purpose": purpose}
    if image is not None:
        body["image"] = image
    return client.post("/api/trade-decisions", json=body)


def orders(env) -> int:
    conn = connect(env[0].db_path, readonly=True)
    try:
        return conn.execute("SELECT COUNT(*) FROM paper_orders").fetchone()[0]
    finally:
        conn.close()


# ------------------------------------------------------------------------------------------------ snapshots
def test_snapshot_freezes_candle_smas_crossover_and_account(app_env):
    with client_for(app_env) as client:
        aid = setup(client)
        for i, p in enumerate(["13", "10", "7", "13", "19"]):  # course 9A closes: up-cross on the 5th candle
            price(client, i, p)
        snap = snapshot(client, aid, 4)
        s = snap["snapshot"]
        assert snap["complete"] and snap["data_label"] == "test" and "SYNTHETIC" in s["label"]
        assert s["candle"]["close"] == "19" and s["candle"]["start_utc"] == f"{DAY}15:04:00Z"
        assert (s["indicators"]["sma_short"]["value"], s["indicators"]["sma_long"]["value"]) == ("16", "13")
        assert s["indicators"]["crossover_at_candle"] == "up" and s["indicators"]["short_vs_long"] == "above"
        assert s["account"]["cash"] == "1000" and s["account"]["position"]["shares"] == 0
        assert s["account"]["buy_quantity"] == 4 and s["account"]["buy_cost_at_close"] == "76"
        early = snapshot(client, aid, 1)  # SMA 3 needs three completed candles
        assert not early["complete"] and "SMA 3 needs 3" in early["missing"]
        assert client.get(f"/api/trade-snapshots/{snap['snapshot_id']}").json()["snapshot"] == s


# ------------------------------------------------------------------------------------------------ decisions
def test_three_review_cases_agreed_rejected_and_unaffordable(app_env):
    s, fake, _ = app_env
    with client_for(app_env) as client:
        aid = setup(client)
        for i, p in enumerate(["13", "10", "7", "13", "19"]):
            price(client, i, p)
        snap = snapshot(client, aid, 4)["snapshot_id"]
        fake.push([{"action": "buy"}, {"verdict": "accept"},
                   {"action": "buy"}, {"verdict": "reject_unsupported_signal"}])
        ok = decide(client, snap).json()
        assert ok["status"] == "answered" and ok["proposal"] == "buy" and ok["verdict"] == "accept" and ok["eligible"]
        assert "Backend facts" in ok["explanation"] and "Model proposal: BUY (probability 0.80)" in ok["explanation"]
        rejected = decide(client, snap).json()
        assert rejected["verdict"] == "reject_unsupported_signal" and not rejected["eligible"]
        # the reviewer received the analyst's actual choice and the backend facts
        review = fake.requests[3]["json"][0]
        assert review["analyst_answers"]["action"] == "buy" and review["backend_facts"]["cash_covers_buy"] is True
        # unaffordable: 100 x 19 = 1900 > 1000, accepted by both roles, refused by Python
        client.put(f"/api/trade-bots/{aid}", json={"enabled": False, "symbol": "AAPL", "buy_quantity": 100,
                                                   "sell_quantity": 1})
        big = snapshot(client, aid, 4)["snapshot_id"]
        fake.push([{"action": "buy"}, {"verdict": "accept"}])
        r = decide(client, big).json()
        assert r["verdict"] == "accept" and not r["eligible"]
        failed = {c["name"]: c["detail"] for c in r["checks"] if not c["ok"]}
        assert failed == {"cash_covers_buy": "100 x 19 = 1900 vs cash 1000"}
        assert len(fake.requests) == 6 and orders(app_env) == 0  # a decision never touches the account


def test_invalid_answers_timeouts_and_missing_input_get_their_own_status(app_env):
    _, fake, _ = app_env
    with client_for(app_env) as client:
        aid = setup(client)
        for i, p in enumerate(["13", "10", "7", "13", "19"]):
            price(client, i, p)
        snap = snapshot(client, aid, 4)["snapshot_id"]
        fake.push([{"raw": {"model": "x"}},                               # malformed: no answers array
                   {"action": "short"},                                    # not an allowed choice
                   {"raw": {"answers": [{"type": "refusal", "name": "action"}]}},
                   {"fail": "timeout"}, {"fail": "provider_error"},
                   {"action": "buy"}, {"fail": "timeout"},                 # reviewer times out
                   {"action": "buy"}, {"raw": {"answers": []}}])           # reviewer missing answer
        statuses = [decide(client, snap).json() for _ in range(7)]
        assert [d["status"] for d in statuses] == ["invalid_answer", "invalid_answer", "refusal", "timeout",
                                                    "provider_error", "review_timeout", "review_invalid_answer"]
        assert not any(d["eligible"] for d in statuses)
        assert statuses[5]["proposal"] == "buy" and statuses[5]["verdict"] is None  # a WAIT is never substituted
        calls = len(fake.requests)
        incomplete = snapshot(client, aid, 1)["snapshot_id"]
        r = decide(client, incomplete).json()
        assert r["status"] == "missing_input" and not r["eligible"] and len(fake.requests) == calls  # no model call
        fake.push([{"action": "wait"}, {"verdict": "accept"}])
        flat = decide(client, snapshot(client, aid, 4)["snapshot_id"]).json()  # a valid wait is a decision
        assert flat["status"] == "answered" and flat["proposal"] == "wait" and flat["eligible"]
        assert orders(app_env) == 0


def test_chart_question_sends_the_png_and_compares_the_visual_claim(app_env):
    _, fake, _ = app_env
    with client_for(app_env) as client:
        aid = setup(client)
        for i, p in enumerate(["13", "10", "7", "13", "19"]):
            price(client, i, p)
        snap = snapshot(client, aid, 4)["snapshot_id"]
        image = png()
        fake.push([{"action": "buy", "crossover": "up", "evidence": "sufficient"}, {"verdict": "accept"},
                   {"action": "buy", "crossover": "none", "evidence": "sufficient"}, {"verdict": "accept"},
                   {"action": "wait", "crossover": "unreadable", "evidence": "insufficient"}, {"verdict": "accept"},
                   {"action": "buy", "evidence": "sufficient"}, {"verdict": "accept"}])
        agree = decide(client, snap, image=image).json()
        sent = fake.requests[0]
        assert sent["questions"] == ["action", "crossover", "evidence"] and sent["images"][0]["decodable"]
        assert sent["images"][0]["sha256"] == agree["image_sha256"] and sent["json"][0]["snapshot"]["candle"]["close"] == "19"
        assert fake.requests[1]["images"][0]["sha256"] == agree["image_sha256"]  # reviewer sees the same frozen image
        assert agree["eligible"] and agree["chart"]["python_crossover"] == "up"
        assert client.get(agree["image_url"]).content.startswith(b"\x89PNG")
        conflict = decide(client, snap, image=image).json()
        assert not conflict["eligible"] and any(c["name"] == "chart_matches_python" and not c["ok"] for c in conflict["checks"])
        unreadable = decide(client, snap, image=image).json()
        assert {c["name"] for c in unreadable["checks"] if not c["ok"]} >= {"chart_readable", "chart_evidence_sufficient"}
        missing = decide(client, snap, image=image).json()  # no crossover answer returned
        assert missing["chart"]["crossover_status"] == "invalid_answer" and not missing["eligible"]
        bad = decide(client, snap, image="data:image/png;base64,AAAA")
        assert bad.status_code == 422 and "Recapture" in bad.json()["detail"]["message"]
        assert bad.json()["detail"]["decision"]["status"] == "invalid_image"
        assert orders(app_env) == 0  # the button requests analysis only


# ------------------------------------------------------------------------------------------------ bot
def test_automation_course_sequence_veto_duplicate_stop_and_restart(app_env):
    s, fake, _ = app_env
    image = png()
    with client_for(app_env) as client:
        aid = setup(client, cash="1000", buy=4, sell=1, enabled=True)
        for i, p in enumerate(["90", "95", "98"]):
            price(client, i, p)

        def step(minute, *replies):
            fake.push(list(replies))
            r = decide(client, snapshot(client, aid, minute)["snapshot_id"], "automation", image)
            assert r.status_code == 200, r.text
            return r.json()

        ok = {"crossover": "none", "evidence": "sufficient"}
        buy = step(2, {"action": "buy", **ok}, {"verdict": "accept"})
        assert buy["execution_result"]["outcome"] == "order_submitted"
        assert buy["execution_result"]["order"]["quantity"] == 4
        dup_candle = step(2, {"action": "buy", **ok}, {"verdict": "accept"})  # duplicate event for the same candle
        assert dup_candle["execution_result"]["reason"].startswith("this candle was already handled by decision")
        assert price(client, 3, "100", 10)["fills"][0]["cash_after"] == "600"
        again = client.post(f"/api/trade-bots/{aid}/apply", json={"decision_id": buy["decision_id"]}).json()
        assert again["execution_result"]["duplicate"] is True  # same approved decision twice: one fill
        sell = step(3, {"action": "sell", **ok}, {"verdict": "accept"})
        assert sell["execution_result"]["order"]["quantity"] == 1
        assert price(client, 4, "110", 10)["fills"][0]["cash_after"] == "710"
        veto = step(4, {"action": "close", **ok}, {"verdict": "reject_unsupported_signal"})
        assert veto["execution_result"]["outcome"] == "skipped" and "reviewer_accepted" in veto["execution_result"]["reason"]
        close = step(4, {"action": "close", **ok}, {"verdict": "accept"})
        assert close["execution_result"]["order"]["close_all"] == 1
        fill = price(client, 5, "105", 10)["fills"][0]
        assert (fill["cash_after"], fill["shares_after"], fill["quantity"]) == ("1025", 0, 3)
        view = client.get(f"/api/paper/accounts/{aid}").json()
        pos = view["positions"][0]
        assert view["account"]["cash"] == "1025" and pos["shares"] == 0 and pos["realized"] == "25"
        assert pos["unrealized"] == "0" and len(view["fills"]) == 3
        assert "(AI decision #" in view["pnl"][0]["description"]
        trail = client.get(f"/api/trade-decisions/{close['decision_id']}").json()["execution"]
        assert trail["fill"]["price"] == "105" and trail["account_after"]["shares"] == 3  # before the fill
        hold = step(5, {"action": "wait", **ok}, {"verdict": "accept"})
        assert hold["execution_result"]["outcome"] == "no_order"
        client.put(f"/api/trade-bots/{aid}", json={"enabled": False, "symbol": "AAPL", "buy_quantity": 4,
                                                   "sell_quantity": 1})
        price(client, 6, "130")  # SMA 2 117.5 > SMA 3 115.67: a buy is permitted
        stopped = step(6, {"action": "buy", **ok}, {"verdict": "accept"})
        assert stopped["eligible"] and stopped["execution_result"]["reason"] == \
            "automation is stopped for this account and symbol"
        n_orders = orders(app_env)
        assert n_orders == 3
    with client_for(app_env) as client:  # backend restart: still handled exactly once
        r = client.post(f"/api/trade-bots/{aid}/apply", json={"decision_id": buy["decision_id"]}).json()
        assert r["execution_result"]["duplicate"] and orders(app_env) == n_orders


def test_bot_rechecks_age_account_kind_and_missing_image(app_env):
    s, fake, _ = app_env
    with client_for(app_env) as client:
        aid = setup(client, enabled=True)
        for i, p in enumerate(["90", "95", "98"]):
            price(client, i, p)
        snap = snapshot(client, aid, 2)["snapshot_id"]
        no_image = decide(client, snap, "automation").json()  # automation without a chart: failed analysis, skipped
        assert no_image["status"] == "invalid_image" and no_image["execution_result"]["outcome"] == "skipped"
        fake.push([{"action": "buy", "crossover": "none", "evidence": "sufficient"}, {"verdict": "accept"}])
        d = decide(client, snapshot(client, aid, 2)["snapshot_id"], "question", png()).json()
        assert d["eligible"] and orders(app_env) == 0
        conn = connect(s.db_path)
        conn.execute("UPDATE trade_decisions SET created_at_us = created_at_us - 600000000 WHERE decision_id = ?",
                     (d["decision_id"],))
        conn.close()
        old = client.post(f"/api/trade-bots/{aid}/apply", json={"decision_id": d["decision_id"]}).json()
        assert old["execution_result"]["reason"].startswith("decision is 600 s old")
        assert orders(app_env) == 0


# ------------------------------------------------------------------------------------------------ voice
def test_voice_session_uses_the_stored_record_and_reports_failures(app_env):
    s, fake, live = app_env
    with client_for(app_env) as client:
        aid = setup(client)
        for i, p in enumerate(["13", "10", "7", "13", "19"]):
            price(client, i, p)
        fake.push([{"action": "buy"}, {"verdict": "accept"}])
        d = decide(client, snapshot(client, aid, 4)["snapshot_id"]).json()
        r = client.post("/api/voice/sessions", json={"decision_id": d["decision_id"], "sdp": "v=0 offer"})
        assert r.status_code == 201 and r.json()["sdp"] == "v=0 answer" and r.json()["session_id"] == "live_test_1"
        cfg = live.calls[0]["session"]
        record = cfg["input"][0]["content"][0]["text"]
        assert cfg["model"] == s.voice_model and "missing" in cfg["instructions"]
        assert f"Decision #{d['decision_id']}" in record and "proposed buy" in record
        assert "never executed by the bot (no order, no fill)" in record
        assert client.post("/api/voice/sessions", json={"decision_id": 999, "sdp": "x"}).status_code == 404
        assert client.post("/api/voice/sessions", json={"decision_id": d["decision_id"], "sdp": ""}).status_code == 422
        live.fail = "provider_error"
        failed = client.post("/api/voice/sessions", json={"decision_id": d["decision_id"], "sdp": "v=0 offer"})
        assert failed.status_code == 502 and "Voice session failed" in failed.json()["detail"]["message"]
        live.fail, live._configured = None, False
        assert client.post("/api/voice/sessions", json={"decision_id": d["decision_id"], "sdp": "v"}).status_code == 503
        assert orders(app_env) == 0  # voice is read-only


# ------------------------------------------------------------------------------------------------ chat
def test_openai_adapter_maps_messages_tools_and_function_calls():
    msgs = [{"role": "user", "content": [{"type": "text", "text": "hi"}]},
            {"role": "assistant", "content": [{"type": "tool_use", "id": "c1", "name": "read_workstation_activity",
                                               "input": {}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c1", "content": "{\"cash\": 1}"}]}]
    assert to_input(msgs) == [{"role": "user", "content": "hi"},
                              {"type": "function_call", "call_id": "c1", "name": "read_workstation_activity",
                               "arguments": "{}"},
                              {"type": "function_call_output", "call_id": "c1", "output": "{\"cash\": 1}"}]
    assert to_tools([{"name": "t", "description": "d", "input_schema": {"type": "object", "properties": {}}}]) == [
        {"type": "function", "name": "t", "description": "d", "parameters": {"type": "object", "properties": {}}}]
    call = from_response({"model": "m", "output": [{"type": "function_call", "call_id": "c2", "name": "t",
                                                    "arguments": "{\"a\": 1}"}], "usage": {"input_tokens": 3}})
    assert call["stop_reason"] == "tool_use" and call["content"][0] == {"type": "tool_use", "id": "c2", "name": "t",
                                                                         "input": {"a": 1}}
    text = from_response({"output": [{"type": "message", "content": [{"type": "output_text", "text": "Done"}]}]})
    assert text["stop_reason"] == "end_turn" and text["content"] == [{"type": "text", "text": "Done"}]


def test_chat_is_grounded_in_the_paper_account_and_bot_decisions(app_env):
    s, fake, live = app_env

    class Chat:  # a MOCKED chat model: asks for the activity tool once, then answers
        def __init__(self):
            self.calls = []
            self.messages = self

        def create(self, **kw):
            self.calls.append(kw)
            if len(self.calls) == 1:
                return {"content": [{"type": "tool_use", "id": "t1", "name": "read_workstation_activity", "input": {}}],
                        "stop_reason": "tool_use", "model": "mock"}
            return {"content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn", "model": "mock"}

    chat = Chat()
    with TestClient(create_app(s, decision_provider=fake, voice_provider=live, chat_client_factory=lambda: chat)) as client:
        aid = setup(client)
        for i, p in enumerate(["13", "10", "7", "13", "19"]):
            price(client, i, p)
        fake.push([{"action": "buy"}, {"verdict": "accept"}])
        d = decide(client, snapshot(client, aid, 4)["snapshot_id"]).json()
        r = client.post("/api/chat", json={"conversation_id": "conv-grounded-1", "message": "What did the bot decide?",
                                           "account_id": aid, "symbol": "AAPL"}).json()
        assert r["reply"] == "ok" and r["tool_calls"][0]["name"] == "read_workstation_activity"
        facts = json.loads(r["tool_calls"][0]["result"])
        assert facts["account"]["cash"] == "1000" and facts["recent_ai_decisions"][0]["decision_id"] == d["decision_id"]
        assert facts["recent_ai_decisions"][0]["proposal"] == "buy" and facts["recent_ai_decisions"][0]["bot_outcome"] is None
