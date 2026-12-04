"""Two-way voice about one recorded decision (course prompt 13): OpenAI GPT-Live over WebRTC.

Browser: microphone track + "oai-events" data channel -> SDP offer -> POST /api/voice/sessions {decision_id, sdp}.
FastAPI reads the decision, both agents' answers, the checks and any paper outcome from SQLite, builds a read-only
text summary, and exchanges the offer at POST /v1/live/sessions (client.live.create) with the backend key. The
summary is the session's only knowledge of the workstation: it is given as initial developer history, and the
instructions say to name missing evidence when a question goes beyond it. The browser applies the SDP answer and
plays the returned audio track. No tools are configured, so the voice session cannot change anything.
"""

from __future__ import annotations

import os
from typing import Protocol

from ..decisions.provider import KEY_ENV, ProviderFailure, _message, redact
from .checks import _num

VOICE_INSTRUCTIONS = (
    "You are the voice guide of a local practice market workstation (a class project with SIMULATED paper trading, "
    "no real money). You discuss exactly one recorded trading decision, described in the developer message. Answer "
    "only from that record: what the analyst proposed, what the reviewer decided, which application checks passed or "
    "failed, and what happened to the paper account. Quote numbers exactly as recorded. If a question goes beyond the "
    "record (other symbols, the future, advice), say plainly which evidence is missing from the record. Never give "
    "personal investment advice. Keep spoken answers short: two or three sentences."
)
MAX_SDP = 20_000


class LiveVoice(Protocol):
    name: str

    def configured(self) -> bool: ...

    def create(self, session: dict, sdp: str, timeout_s: float) -> dict: ...


class OpenAILive:
    name = "openai-live"

    def configured(self) -> bool:
        return bool(os.environ.get(KEY_ENV, "").strip())

    def create(self, session: dict, sdp: str, timeout_s: float) -> dict:
        if not self.configured():
            raise ProviderFailure("not_configured", f"{KEY_ENV} is not set in the project .env file")
        import openai

        client = openai.OpenAI(max_retries=0)
        try:
            r = client.live.create(session=session, transport={"type": "webrtc", "sdp": sdp}, timeout=timeout_s)
        except openai.APITimeoutError:
            raise ProviderFailure("timeout", f"no answer from GPT-Live within {timeout_s:g} s")
        except openai.APIStatusError as exc:
            raise ProviderFailure("provider_error", f"HTTP {exc.status_code}: {_message(exc)}")
        except openai.APIConnectionError as exc:
            raise ProviderFailure("provider_error", f"connection failed: {type(exc).__name__}")
        except openai.OpenAIError as exc:
            raise ProviderFailure("provider_error", redact(f"{type(exc).__name__}: {exc}"))
        finally:
            client.close()
        return {"session_id": r.session.id, "sdp": r.transport.sdp}


def decision_summary(d: dict) -> str:
    """Read-only text record of one decision for the voice session (and shown on screen)."""
    snap = d.get("snapshot") or {}
    c = snap.get("candle") or {}
    ind = snap.get("indicators") or {}
    acct = snap.get("account") or {}
    lines = [
        f"Decision #{d['decision_id']} ({d['purpose']}), data: {snap.get('label', d.get('data_label'))}.",
        f"Symbol {d['symbol']}, {d['timeframe']} candle starting {c.get('start_utc')} closed at {c.get('close')}.",
        f"SMA {ind.get('sma_short', {}).get('window')} = {_num(ind.get('sma_short', {}).get('value'))}, SMA "
        f"{ind.get('sma_long', {}).get('window')} = {_num(ind.get('sma_long', {}).get('value'))}; short is "
        f"{ind.get('short_vs_long')} long; crossover at this candle: {ind.get('crossover_at_candle')}.",
        f"Account before the decision: cash {acct.get('cash')}, {(acct.get('position') or {}).get('shares', 0)} shares; "
        f"configured buy size {acct.get('buy_quantity')}, sell size {acct.get('sell_quantity')}.",
        f"Status {d['status']}. Analyst ({d.get('analyst_model')}) proposed {d.get('proposal') or 'nothing'}"
        f" with probability {d.get('proposal_probability')}. Reviewer ({d.get('reviewer_model')}) verdict: "
        f"{d.get('verdict') or 'none'}.",
    ]
    if d.get("chart"):
        lines.append(f"Chart reading: crossover {d['chart'].get('crossover')}, evidence {d['chart'].get('evidence')}; "
                     f"Python crossover {d['chart'].get('python_crossover')}.")
    lines.append("Checks: " + "; ".join(f"{x['name']} {'passed' if x['ok'] else 'FAILED'} ({x['detail']})"
                                        for x in d.get("checks") or []) + ".")
    lines.append(f"Eligible for a paper order: {'yes' if d.get('eligible') else 'no'}.")
    ex = d.get("execution")
    if ex is None:
        lines.append("Paper account outcome: this decision was never executed by the bot (no order, no fill).")
    else:
        lines.append(f"Paper account outcome: {ex['outcome']} - {ex['reason']}.")
        if ex.get("order"):
            o = ex["order"]
            lines.append(f"Order: {o['side']} {'all shares' if o['close_all'] else o['quantity']}, status {o['status']}"
                         + (f" ({o['reject_reason']})" if o.get("reject_reason") else "") + ".")
        if ex.get("fill"):
            f = ex["fill"]
            lines.append(f"Fill: {f['quantity']} at {f['price']} (observation #{f['obs_id']}); cash after {f['cash_after']}, "
                         f"shares after {f['shares_after']}.")
        elif ex.get("order"):
            lines.append("No fill recorded yet.")
        if ex.get("account_after"):
            a = ex["account_after"]
            lines.append(f"Account right after the bot step: cash {a.get('cash')}, {a.get('shares')} shares.")
    lines.append(f"Explanation recorded by the application: {d.get('explanation')}")
    return "\n".join(lines)


def session_config(model: str, summary: str) -> dict:
    return {
        "model": model,
        "instructions": VOICE_INSTRUCTIONS,
        "input": [{"type": "message", "role": "developer",
                   "content": [{"type": "input_text", "text": "Recorded decision (read-only):\n" + summary}]}],
        "audio": {"output": {"voice": "marin"}},
    }
