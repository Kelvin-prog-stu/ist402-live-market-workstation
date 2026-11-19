"""Scanner Agent and Decision Agent (In-class Activity 5), using Claude for both chat models.

Course mapping (OpenAI Agents SDK -> this implementation)
  Agent(instructions=SCANNER_PROMPT, tools=[read_watchlist], output_type=Shortlist)
      -> SCANNER_PROMPT + scanner_tools(): read_watchlist and submit_shortlist(candidates: list[Candidate]);
         the run stops when submit_shortlist returns (its typed argument is the structured output)
  Agent(instructions=DECISION_PROMPT, tools=[read_decision_rules, assess_chart],
        tool_use_behavior={"stop_at_tool_names": ["assess_chart"]})
      -> DECISION_PROMPT + decision_tools(); run_turn(stop_at={"assess_chart"})
  Runner.run(agent, prompt, max_turns=...)  -> app.agent.babybot.run_turn(..., max_rounds=...)

The application (coordinator.py), not an agent, decides the order: scan, validate, then one Decision Agent run per
accepted candidate. The rules and the assessment come from the Activity 3/4 code (question.py, decisions.flow).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Callable

from anthropic import beta_tool
from pydantic import BaseModel

from ..agent.babybot import rules_text

SCANNER_PROMPT = """You are the Scanner Agent in a practice market workstation. You choose which saved charts the \
Decision Agent should review. You never assess charts, read decision rules or give trading advice.

1. Call read_watchlist exactly once. It returns this cycle's frozen rows: ticker, capture ID, status, the two \
completed one-minute closes before the replay cutoff and the signed change, plus the minimum rise for this run.
2. Select a ticker only when its status is "ready" and its second close exceeds its first close by MORE than the \
minimum rise (a minimum of 0 means any rise). Use only the closes in the rows. A fall, no change, or a rise equal \
to the minimum does not qualify.
3. Rank selected tickers by the size of the rise, largest first; break ties by ticker in alphabetical order. Keep \
at most the number of candidates the rows allow.
4. Rows with status "stale" or "missing" are never candidates; do not guess their values.
5. Finish by calling submit_shortlist once. Each candidate gives the ticker, the capture_id exactly as listed, and \
a one-line observation quoting both closes and the change, e.g. "close 354.65 -> 355.00 (+0.35)". If no row \
qualifies, call submit_shortlist with an empty list."""

DECISION_PROMPT = """You are the Decision Agent in a practice market workstation. The application has bound one \
saved chart to your tools: one ticker at one replay cutoff, chosen by the Scanner Agent. You cannot choose another \
chart, change the time or attach an image.

Use your tools in this order, each exactly once:
1. read_decision_rules: read the current LONG, SHORT and WAIT rules shared with the chart assistant.
2. assess_chart: send this saved chart image and the shared question to the Decision API.
Do nothing else. The assessment is analysis only; no trade is placed."""


class Candidate(BaseModel):
    ticker: str
    capture_id: str
    observation: str


class Shortlist(BaseModel):
    candidates: list[Candidate]


def scanner_tools(read: Callable[[], str], submit: Callable[[list[Candidate]], str]) -> list:
    @beta_tool
    def read_watchlist() -> str:
        """Read this cycle's frozen watchlist: for every ticker its capture ID, data status (ready, stale or
        missing), the two completed one-minute bars before the replay cutoff (times and closes), the signed
        change between the two closes, and the run's minimum rise and candidate limit. Call it once, first."""
        return read()

    @beta_tool
    def submit_shortlist(candidates: list[Candidate]) -> str:
        """Submit the final shortlist and end the scan. Call it once, after read_watchlist.

        Args:
            candidates: Selected charts, best first; an empty list when nothing qualifies. Each has the ticker,
                the capture_id exactly as read_watchlist listed it, and a one-line observation quoting both
                closes and the change.
        """
        return submit(candidates)

    return [read_watchlist, submit_shortlist]


def decision_tools(read_rules: Callable[[], str], assess: Callable[[], str]) -> list:
    @beta_tool
    def read_decision_rules() -> str:
        """Read the current LONG, SHORT and WAIT rules (the same definitions the chart button and the chart
        assistant use). Call it first."""
        return read_rules()

    @beta_tool
    def assess_chart() -> str:
        """Send this candidate's saved chart image and the shared question to the Decision API and return the
        result: capture ID, ticker, chart time, captured candle, status, choice and its probability, or the
        error. Call it once, after read_decision_rules. No trade is placed."""
        return assess()

    return [read_decision_rules, assess_chart]


def shared_rules() -> str:
    return rules_text()


def rise(bars: list[dict]) -> Decimal:
    """Second close minus first close, at the saved precision."""
    return Decimal(bars[1]["close"]) - Decimal(bars[0]["close"])
