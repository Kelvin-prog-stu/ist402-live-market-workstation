"""BabyBot chat agent (In-class Activity 4). The chat model and the Decision API are TEST DOUBLES here.

Model turns below are scripted responses in the Claude Messages format (constructed test data, not model
output). They test the application's handling: tool registration, which tool runs, CTX contents, history per
conversation, and failures. Live model behaviour is checked separately in the running app.
"""

import copy
import json

import pytest
from fastapi.testclient import TestClient

from app.agent.babybot import INSTRUCTIONS_TEXT, make_tools, rules_text
from app.decisions.provider import ProviderFailure
from app.main import create_app
from app.storage.db import connect
from conftest import FixtureRecorder, make_settings, ms
from test_decisions import FakeProvider, choice_answer, request_body
from test_replay import SCRIPT


def tool_use(name, uid="tu_1"):
    return {"stop_reason": "tool_use", "model": "fake-claude", "usage": {"input_tokens": 10, "output_tokens": 5},
            "content": [{"type": "tool_use", "id": uid, "name": name, "input": {}}]}


def text(t):
    return {"stop_reason": "end_turn", "model": "fake-claude", "usage": {"input_tokens": 10, "output_tokens": 5},
            "content": [{"type": "text", "text": t}]}


class FakeClaude:
    """Scripted chat model: each create() returns the next response and records what it was sent."""

    def __init__(self, *responses, error=None):
        self.responses = list(responses)
        self.calls = []
        self.error = error
        self.messages = self

    def create(self, **kw):
        self.calls.append(copy.deepcopy(kw))
        if self.error:
            raise self.error
        return self.responses.pop(0)


@pytest.fixture
def settings(tmp_path):
    s = make_settings(tmp_path, live=False)
    rec = FixtureRecorder(s.db_path)
    for t, p, v, r, kw in SCRIPT:
        rec.send(t, p, v, recv=r, **kw)
    rec.close()
    return s


def app_with(settings, claude, provider=None):
    provider = provider or FakeProvider(choice_answer("wait", [("long", 0.1), ("short", 0.05), ("wait", 0.85)]))
    return create_app(settings, decision_provider=provider, chat_client_factory=lambda: claude), provider


def send(client, message, conv="conv-aaaa1111", **snap):
    body = {"conversation_id": conv, "message": message, "snapshot": request_body(**snap)}
    return client.post("/api/chat", json=body)


def decision_rows(settings):
    conn = connect(settings.db_path, readonly=True)
    try:
        return conn.execute("SELECT COUNT(*) FROM decisions").fetchone()[0]
    finally:
        conn.close()


# ------------------------------------------------------------------ registration
def test_two_tools_are_registered_with_names_descriptions_and_empty_input_schemas():
    tools = {t.name: t.to_dict() for t in make_tools(lambda: {})}
    assert set(tools) == {"read_decision_rules", "assess_chart"}
    assert "never runs an assessment" in tools["read_decision_rules"]["description"]
    assert "only when the user clearly asks" in tools["assess_chart"]["description"]
    for spec in tools.values():
        assert spec["input_schema"]["properties"] == {}  # the chart is bound by the backend, not chosen by the model
    assert "LONG" in rules_text() and "Both completed candles close above their own open." in rules_text()
    assert "Should I wait?" in INSTRUCTIONS_TEXT and "Do not call any tool" in INSTRUCTIONS_TEXT


# ------------------------------------------------------------------ routing
def test_rule_question_reads_rules_and_never_assesses(settings):
    claude = FakeClaude(tool_use("read_decision_rules"), text("WAIT means no trade is proposed."))
    app, provider = app_with(settings, claude)
    with TestClient(app) as client:
        r = send(client, "What does WAIT mean in this app?").json()
    assert r["reply"] == "WAIT means no trade is proposed." and r["decision"] is None
    assert [c["name"] for c in r["tool_calls"]] == ["read_decision_rules"]
    assert "Both completed candles close below their own open." in r["tool_calls"][0]["result"]
    assert provider.bodies == [] and decision_rows(settings) == 0
    second = claude.calls[1]["messages"][-1]["content"][0]  # tool result sent back to the model
    assert second["type"] == "tool_result" and second["is_error"] is False


def test_assessment_returns_the_same_row_the_chart_uses(settings):
    claude = FakeClaude(tool_use("assess_chart"), text("WAIT (probability: 0.85)"))
    app, provider = app_with(settings, claude)
    with TestClient(app) as client:
        r = send(client, "Run the decision on the chart I'm looking at.").json()
        row = client.get(f"/api/decisions/{r['decision']['decision_id']}").json()
    result = json.loads(r["tool_calls"][0]["result"])
    assert (result["choice"], result["probability"], result["status"]) == ("wait", 0.85, "answered")
    assert result["decision_id"] == row["decision_id"] and row["choice"] == "wait" and row["choice_probability"] == 0.85
    assert result["chart_time_utc"] == "2026-11-09T15:05:00Z" and result["ticker"] == "AAPL"  # request_body()
    assert len(provider.bodies) == 1 and decision_rows(settings) == 1
    sent = claude.calls[0]
    assert "<chart_on_screen>" in sent["messages"][0]["content"][0]["text"]
    assert "image" not in json.dumps(sent["messages"])  # BabyBot gets chart details, never the PNG
    assert {t["name"] for t in sent["tools"]} == {"read_decision_rules", "assess_chart", "read_workstation_activity"}


def test_assess_twice_in_one_message_runs_one_decision(settings):
    claude = FakeClaude(tool_use("assess_chart", "a"), tool_use("assess_chart", "b"), text("done"))
    app, provider = app_with(settings, claude)
    with TestClient(app) as client:
        r = send(client, "Assess this chart.").json()
    assert len(r["tool_calls"]) == 2 and len(provider.bodies) == 1 and decision_rows(settings) == 1


def test_comparison_sees_the_earlier_assessment_and_new_chat_does_not(settings):
    claude = FakeClaude(tool_use("assess_chart"), text("WAIT (probability: 0.85)"),
                        tool_use("assess_chart"), text("Changed from WAIT to LONG."),
                        text("There is no earlier assessment in this conversation."))
    provider = FakeProvider(choice_answer("wait", [("wait", 0.85)]))
    app, _ = app_with(settings, claude, provider)
    with TestClient(app) as client:
        send(client, "Run the decision on this chart.", capture_time_ms=ms("2026-11-09T14:42:00Z"))
        provider.response = choice_answer("long", [("long", 0.47), ("wait", 0.53)])
        r2 = send(client, "Run a new decision and compare.", capture_time_ms=ms("2026-11-09T14:44:00Z")).json()
        r3 = send(client, "Compare with the earlier assessment.", conv="conv-bbbb2222").json()
    ctx2 = claude.calls[2]["messages"][-1]["content"][0]["text"]
    assert '"chart_time_utc": "2026-11-09T14:42:00Z"' in ctx2 and '"choice": "wait"' in ctx2  # CTX: earlier result
    assert len(claude.calls[2]["messages"]) == 5  # history: user, tool_use, tool_result, answer, new user
    assert r2["earlier_assessments"] == 1 and r2["decision"]["choice"] == "long"
    assert json.loads(r2["tool_calls"][0]["result"])["chart_time_utc"] == "2026-11-09T14:44:00Z"
    ctx3 = claude.calls[4]["messages"][-1]["content"][0]["text"]
    assert "none for this ticker and data mode" in ctx3 and len(claude.calls[4]["messages"]) == 1
    assert r3["earlier_assessments"] == 0 and r3["tool_calls"] == []


def test_earlier_assessments_of_another_ticker_or_data_mode_are_not_offered(settings):
    claude = FakeClaude(tool_use("assess_chart"), text("ok"), text("none"))
    app, _ = app_with(settings, claude)
    with TestClient(app) as client:
        send(client, "Assess.", view_mode="replay")
        send(client, "Compare.", view_mode="live")
    assert "none for this ticker and data mode" in claude.calls[2]["messages"][-1]["content"][0]["text"]


# ------------------------------------------------------------------ failures
def test_decision_failure_is_returned_to_the_agent_as_a_failure_not_wait(settings):
    claude = FakeClaude(tool_use("assess_chart"), text("No assessment was produced: timeout."))
    app, _ = app_with(settings, claude, FakeProvider(failure=ProviderFailure("timeout", "no response within 30 s")))
    with TestClient(app) as client:
        r = send(client, "Assess this chart.").json()
    result = json.loads(r["tool_calls"][0]["result"])
    assert result["status"] == "timeout" and result["choice"] is None and "30 s" in result["error"]
    assert r["decision"]["status"] == "timeout"


def test_missing_capture_is_a_tool_error(settings):
    claude = FakeClaude(tool_use("assess_chart"), text("I could not assess: no chart."))
    app, provider = app_with(settings, claude)
    with TestClient(app) as client:
        r = client.post("/api/chat", json={"conversation_id": "conv-cccc3333", "message": "Assess."}).json()
    assert r["tool_calls"][0]["is_error"] is True and "no chart was captured" in r["tool_calls"][0]["result"]
    assert provider.bodies == [] and r["decision"] is None


def test_model_failure_returns_502_and_keeps_the_history_unchanged(settings):
    claude = FakeClaude(text("first answer"))
    app, _ = app_with(settings, claude)
    with TestClient(app) as client:
        assert send(client, "hello").status_code == 200
        claude.error = RuntimeError("overloaded sk-ant-api03-SECRETSECRET")
        bad = client.post("/api/chat", json={"conversation_id": "conv-aaaa1111", "message": "again"})
        assert bad.status_code == 502 and "SECRETSECRET" not in bad.text
        claude.error = None
        claude.responses.append(text("ok"))
        send(client, "third")
    assert len(claude.calls[-1]["messages"]) == 3  # hello, first answer, third: the failed turn left no trace


def test_missing_key_busy_conversation_and_bad_ids(settings):
    app = create_app(settings, decision_provider=FakeProvider(), chat_client_factory=lambda: None)
    with TestClient(app) as client:
        assert send(client, "hi").status_code == 503
        assert client.get("/api/health").json()["chat"]["provider"].startswith("openai")
    claude = FakeClaude(text("x"))
    app, _ = app_with(settings, claude)
    with TestClient(app) as client:
        assert client.post("/api/chat", json={"conversation_id": "bad id!!", "message": "hi"}).status_code == 400
        conv = app.state.conversations.acquire("conv-busy0001")  # a request for it is still running
        assert send(client, "hi", conv="conv-busy0001").status_code == 409
        app.state.conversations.release(conv)
        assert send(client, "hi", conv="conv-busy0001").status_code == 200
        assert send(client, "hi", timeframe="2m").status_code == 400
