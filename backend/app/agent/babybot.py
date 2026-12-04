"""BabyBot: one chat agent with three function tools (Activity 4, grounded in workstation activity in Part 4.3).

Chat model: OpenAI Responses API through agent/openai_chat.py since Part 4.3 (Claude in Activity 4). The tool
loop below is provider-neutral: it only needs ``client.messages.create`` in the shape the adapter provides.

Course mapping (OpenAI Agents SDK -> this implementation)
  Agent(instructions=..., tools=[...])   -> INSTRUCTIONS + make_tools()
  @function_tool                         -> anthropic ``@beta_tool`` (name, description and input schema
                                            come from the function name, docstring and signature)
  Runner.run(agent, input)               -> run_turn(): call the model, run each requested tool, send the
                                            results back, repeat until the model answers
  session / CTX                          -> ConversationStore history + chart_context() for this request

The tools reuse existing application functions: read_decision_rules reads app/decisions/question.py and
assess_chart runs the same Decision API flow as the "Ask about this chart" button (OpenAI POST /v1/decisions).
BabyBot never sees the chart image; it gets the chart details and the returned assessment.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Callable

from anthropic import beta_tool

from ..decisions.question import CHOICES, INSTRUCTIONS, QUESTION_NAME

MAX_TOOL_ROUNDS = 4
MAX_TOKENS = 1200

INSTRUCTIONS_TEXT = """You are BabyBot, the chart assistant inside a local practice market workstation (a class \
project). You explain the app's decision rules and, when asked, request a Decision API assessment of the chart \
the user has on screen. You also explain the simulated paper account and the AI trading bot's recorded decisions. \
You have three tools: read_decision_rules, assess_chart and read_workstation_activity.

Choosing a tool
- Questions about what LONG, SHORT or WAIT mean, or how the app decides: call read_decision_rules and answer \
from what it returns. Never call assess_chart for a rule question.
- Call assess_chart only when the user clearly asks for a new assessment, decision or analysis of the chart on \
screen, or to compare a new assessment with an earlier one. Call it at most once per user message.
- Unclear requests such as "Should I wait?", "What should I do?" or "Is this good?" could mean either a rule \
explanation or a new chart assessment. Do not call any tool. Ask one short clarifying question that offers both: \
explain what WAIT means in this app, or run a new assessment of the chart on screen. The user's reply is the \
next message in this conversation.

Reporting an assessment
- Report exactly what assess_chart returned: ticker, interval, data mode, chart time (UTC) and the captured \
candle, then the label written like "WAIT (probability: 0.44)". Copy the choice and probability as returned; \
write "probability: unavailable" when none was returned. Never change, round or invent them.
- If assess_chart returns an error or a status other than "answered", say plainly that no assessment was \
produced and why. Never present a failure as WAIT.
- The probability is over the three choices for this chart image; it is not a probability of profit.

Workstation activity (paper account and AI bot)
- For questions about the paper account (cash, positions, fills, profit or loss) or the AI trading bot's decisions \
(what the analyst proposed, the reviewer's verdict, the checks, whether an order was placed or skipped): call \
read_workstation_activity and answer only from what it returns. Quote decision IDs, actions, prices and amounts \
exactly. If something asked is not in the result, say it is not recorded.
- All trading here is simulated; never describe it as real trading.

Comparing
- Compare only with earlier assessments of the same ticker and data mode in this conversation, listed in the \
context and in earlier tool results. Name both chart times, both choices and both probabilities, and say what \
changed. If there is no earlier assessment for that ticker and data mode, say so.

Always
- You place no orders yourself; the paper account is a simulation. Do not give personal investment advice or \
suggest trading real money. Keep answers short and plain."""


def rules_text() -> str:
    """The active decision rules, read from the same definition the Decision API sends."""
    lines = [f"Question name: {QUESTION_NAME}", "", "Shared instructions:", INSTRUCTIONS, "", "Choices:"]
    lines += [f"- {c['value'].upper()}: {c['description']}" for c in CHOICES]
    return "\n".join(lines)


def make_tools(assess: Callable[[], dict], activity: Callable[[], dict] | None = None) -> list:
    """Register the tools. ``assess`` runs one Decision API request for the chart captured with this message;
    ``activity`` reads the paper account and recent AI decisions from SQLite (read-only)."""

    @beta_tool
    def read_decision_rules() -> str:
        """Read the workstation's current decision rules: what LONG, SHORT and WAIT mean and the conditions the
        Decision API applies to the last two completed candles. Use it to answer questions about meanings,
        rules or how decisions are made. It does not look at the chart and never runs an assessment."""
        return rules_text()

    @beta_tool
    def assess_chart() -> str:
        """Run a new Decision API assessment of the chart the user has on screen (captured when the message was
        sent). Use it only when the user clearly asks to assess, analyse or run a decision on the current chart,
        or to compare a new assessment with an earlier one. Returns the ticker, interval, data mode, chart time,
        captured candle, the returned choice and its probability, or the error. Each call makes one paid API
        request and saves a decision row. No trade is placed."""
        return json.dumps(assess(), sort_keys=True)

    tools = [read_decision_rules, assess_chart]
    if activity is not None:
        @beta_tool
        def read_workstation_activity() -> str:
            """Read the simulated paper account (cash, positions, recent fills) and the AI trading bot's most recent
            decisions for the symbol on screen (analyst proposal, reviewer verdict, application checks, explanation,
            and whether the bot placed an order, skipped it, or placed none for hold/wait). Read-only."""
            return json.dumps(activity(), sort_keys=True, default=str)

        tools.append(read_workstation_activity)
    return tools


def chart_context(snapshot: dict | None, earlier: list[dict]) -> str:
    """CTX for this request: the chart on screen and earlier assessments of the same ticker and data mode."""
    if snapshot is None:
        chart = "No chart was captured with this message."
    else:
        chart = json.dumps(snapshot, sort_keys=True)
    if snapshot is not None:
        same = [a for a in earlier if a["ticker"] == snapshot["ticker"] and a["data_mode"] == snapshot["data_mode"]]
    else:
        same = []
    prior = json.dumps(same, sort_keys=True) if same else "none for this ticker and data mode in this conversation"
    return f"<chart_on_screen>\n{chart}\n</chart_on_screen>\n<earlier_assessments>\n{prior}\n</earlier_assessments>"


class AbortRun(Exception):
    """Raised by a tool or ``before_call`` to end the whole run (Stop, call limit); never sent to the model."""


@dataclass
class TurnResult:
    reply: str
    messages: list
    tool_calls: list = field(default_factory=list)
    stop_reason: str | None = None
    model: str | None = None
    usage: dict = field(default_factory=dict)


def _block(b) -> dict:
    return b if isinstance(b, dict) else b.model_dump(mode="json", exclude_none=True)


def _usage(resp) -> dict:
    u = getattr(resp, "usage", None) or (resp.get("usage") if isinstance(resp, dict) else None)
    if u is None:
        return {}
    u = u if isinstance(u, dict) else u.model_dump(mode="json", exclude_none=True)
    return {k: u.get(k) for k in ("input_tokens", "output_tokens") if u.get(k) is not None}


def _get(resp, key):
    return resp.get(key) if isinstance(resp, dict) else getattr(resp, key, None)


def run_turn(client, *, model: str, history: list, user_text: str, tools: list, timeout_s: float,
             max_rounds: int = MAX_TOOL_ROUNDS, system: str = INSTRUCTIONS_TEXT,
             stop_at: frozenset = frozenset(), before_call: Callable[[], None] | None = None) -> TurnResult:
    """One user message through the tool loop. Returns the new full message list and a record of each tool call.

    ``stop_at``: tool names whose result ends the run (no further model call), like the Agents SDK's
    ``tool_use_behavior={"stop_at_tool_names": [...]}``; the reply is that tool's output.
    ``before_call``: runs before every model request (may raise to stop the run, e.g. Stop or a call limit).
    """
    by_name = {t.name: t for t in tools}
    messages = list(history) + [{"role": "user", "content": [{"type": "text", "text": user_text}]}]
    records: list = []
    usage = {"input_tokens": 0, "output_tokens": 0}
    resp = None
    for _ in range(max_rounds + 1):
        if before_call is not None:
            before_call()
        resp = client.messages.create(model=model, max_tokens=MAX_TOKENS, system=system,
                                      tools=[t.to_dict() for t in tools], messages=messages, timeout=timeout_s)
        for k, v in _usage(resp).items():
            usage[k] += v
        content = [_block(b) for b in _get(resp, "content") or []]
        messages.append({"role": "assistant", "content": content})
        uses = [b for b in content if b.get("type") == "tool_use"]
        if _get(resp, "stop_reason") != "tool_use" or not uses:
            reply = "\n".join(b["text"] for b in content if b.get("type") == "text").strip()
            return TurnResult(reply, messages, records, _get(resp, "stop_reason"), _get(resp, "model"), usage)
        if len(records) >= max_rounds:
            break
        results = []
        for use in uses:
            tool = by_name.get(use["name"])
            try:
                if tool is None:
                    raise ValueError(f"unknown tool {use['name']!r}")
                output, is_error = tool.call(use.get("input") or {}), False
            except AbortRun:
                raise
            except Exception as exc:  # the model sees the error and must report it
                output, is_error = f"error: {type(exc).__name__}: {exc}", True
            records.append({"name": use["name"], "input": use.get("input") or {}, "result": output,
                            "is_error": is_error})
            results.append({"type": "tool_result", "tool_use_id": use["id"], "content": output, "is_error": is_error})
        messages.append({"role": "user", "content": results})
        stopped = [r for r in records[-len(uses):] if r["name"] in stop_at and not r["is_error"]]
        if stopped:
            return TurnResult(stopped[-1]["result"], messages, records, "stop_at_tool", _get(resp, "model"), usage)
    reply = f"(Stopped after {max_rounds} tool calls without a final answer.)"
    return TurnResult(reply, messages, records, "max_tool_rounds", _get(resp, "model") if resp else None, usage)
