"""Application checks applied to a model proposal before it can cause a simulated action (pure functions).

A proposal is ELIGIBLE only if every check passes:
  snapshot_complete      the frozen snapshot has the candle, both SMA values and the account
  analyst_answer         the analyst returned one of buy | sell | hold | wait | close
  reviewer_accepted      the reviewer's verdict is "accept" (a rejection, timeout or invalid reply fails)
  strategy / account     buy: short SMA above long SMA (the SMA crossover regime) and cash >= buy size x close
                         sell: shares >= sell size;  close and hold: shares > 0;  wait: no open position
  chart (image only)     the model read the image (not "unreadable"), says the evidence is sufficient, and its
                         visual crossover answer equals the crossover Python calculated at the cutoff candle

The SMA crossover decides WHEN a new position may be opened (only while the short SMA is above the long SMA); the
model decides WHETHER to act on the current candle and proposes exits; the reviewer and these checks can only
block an action, never create one. Hold and wait are valid decisions that place no order.
"""

from __future__ import annotations

from decimal import Decimal

from ..paper.engine import D, s
from .questions import ACTIONS


def _check(name: str, ok: bool, detail: str) -> dict:
    return {"name": name, "ok": bool(ok), "detail": detail}


def backend_facts(snap: dict) -> dict:
    """Facts computed from the snapshot that the reviewer and the explanation use."""
    acct = snap.get("account") or {}
    candle = snap.get("candle") or {}
    ind = snap.get("indicators") or {}
    shares = (acct.get("position") or {}).get("shares", 0)
    return {
        "close": candle.get("close"),
        "cash": acct.get("cash"),
        "shares_held": shares,
        "buy_quantity": acct.get("buy_quantity"),
        "sell_quantity": acct.get("sell_quantity"),
        "buy_cost_at_close": acct.get("buy_cost_at_close"),
        "cash_covers_buy": (None if acct.get("buy_cost_at_close") is None or acct.get("cash") is None
                            else D(acct["cash"]) >= D(acct["buy_cost_at_close"])),
        "short_vs_long": ind.get("short_vs_long"),
        "crossover_at_candle": ind.get("crossover_at_candle"),
    }


def rule_checks(snap: dict, proposal: str | None) -> list[dict]:
    f = backend_facts(snap)
    shares = int(f["shares_held"] or 0)
    if proposal == "buy":
        cost, cash = f["buy_cost_at_close"], f["cash"]
        return [
            _check("sma_permits_buy", f["short_vs_long"] == "above",
                   f"short SMA is {f['short_vs_long']} the long SMA (new buys need 'above')"),
            _check("cash_covers_buy", bool(f["cash_covers_buy"]),
                   f"{f['buy_quantity']} x {f['close']} = {cost} vs cash {cash}"),
        ]
    if proposal == "sell":
        q = int(f["sell_quantity"] or 0)
        return [_check("position_covers_sell", shares >= q > 0, f"sell {q} of {shares} shares held")]
    if proposal == "close":
        return [_check("position_to_close", shares > 0, f"{shares} shares held")]
    if proposal == "hold":
        return [_check("position_to_hold", shares > 0, f"{shares} shares held (hold needs an open position)")]
    if proposal == "wait":
        return [_check("flat_to_wait", shares == 0, f"{shares} shares held (wait means staying flat)")]
    return []


def chart_checks(snap: dict, chart: dict | None) -> list[dict]:
    if chart is None:
        return []
    py = (snap.get("indicators") or {}).get("crossover_at_candle") or "none"
    seen, evidence = chart.get("crossover"), chart.get("evidence")
    return [
        _check("chart_readable", seen is not None and seen != "unreadable",
               "no crossover answer" if seen is None else f"model read the chart: crossover {seen!r}"),
        _check("chart_evidence_sufficient", evidence == "sufficient", f"model says the evidence is {evidence or 'missing'}"),
        _check("chart_matches_python", seen == py, f"visual claim {seen or 'missing'} vs Python crossover {py}"),
    ]


def evaluate(snap: dict, *, complete: bool, missing: str | None, proposal: str | None, analyst_status: str,
             verdict: str | None, reviewer_status: str | None, chart: dict | None) -> dict:
    checks = [_check("snapshot_complete", complete, "complete" if complete else f"incomplete: {missing}")]
    checks.append(_check("analyst_answer", analyst_status == "answered" and proposal in ACTIONS,
                         f"proposal {proposal}" if proposal else f"no proposal ({analyst_status})"))
    if reviewer_status is None:
        checks.append(_check("reviewer_accepted", False, "reviewer not asked (no valid proposal)"))
    else:
        checks.append(_check("reviewer_accepted", reviewer_status == "answered" and verdict == "accept",
                             f"verdict {verdict}" if verdict else f"no verdict ({reviewer_status})"))
    checks += rule_checks(snap, proposal)
    checks += chart_checks(snap, chart)
    return {"eligible": all(c["ok"] for c in checks), "checks": checks}


def _num(v) -> str:
    """Display rounding (4 dp) for the explanation only; the snapshot and checks keep full precision."""
    if v is None:
        return "n/a"
    return format(D(v).quantize(Decimal("0.0001")).normalize(), "f")


def _money(v) -> str:
    if v is None:
        return "unknown"
    q = D(v).quantize(Decimal("0.01"))
    return f"${q:,}"


def explain(snap: dict, *, proposal: str | None, probability: float | None, verdict: str | None, status: str,
            evaluation: dict, chart: dict | None) -> str:
    """Short factual explanation: backend facts first, then the model's proposal and review, then the checks."""
    c = snap.get("candle") or {}
    ind = snap.get("indicators") or {}
    acct = snap.get("account") or {}
    pos = acct.get("position") or {}
    t = (c.get("start_utc") or "?")[11:16]
    facts = (f"Backend facts ({snap.get('label', '')}): {snap.get('symbol')} {snap.get('interval')} candle {t} UTC "
             f"closed at {c.get('close', 'n/a')}. SMA {ind.get('sma_short', {}).get('window')} = "
             f"{_num(ind.get('sma_short', {}).get('value'))}, SMA {ind.get('sma_long', {}).get('window')} = "
             f"{_num(ind.get('sma_long', {}).get('value'))} (short {ind.get('short_vs_long', 'n/a')} long; crossover "
             f"at this candle: {ind.get('crossover_at_candle', 'none')}). Account: cash {_money(acct.get('cash'))}, "
             f"{pos.get('shares', 0)} shares.")
    if proposal:
        p = "unavailable" if probability is None else f"{probability:.2f}"
        model = f" Model proposal: {proposal.upper()} (probability {p})."
        if chart:
            model += f" Chart reading: crossover {chart.get('crossover') or 'missing'}, evidence {chart.get('evidence') or 'missing'}."
        model += f" Reviewer: {verdict or 'no verdict'}."
    else:
        model = f" No model proposal ({status})."
    failed = [x for x in evaluation["checks"] if not x["ok"]]
    if evaluation["eligible"]:
        tail = " All checks passed: eligible" + (" (no order: hold/wait)." if proposal in ("hold", "wait") else " for a paper order.")
    else:
        tail = " Not eligible: " + "; ".join(f"{x['name']} ({x['detail']})" for x in failed) + "."
    return facts + model + tail


def order_for(proposal: str, snap: dict) -> dict | None:
    """The paper order a proposal maps to (None for hold/wait)."""
    acct = snap.get("account") or {}
    if proposal == "buy":
        return {"side": "buy", "quantity": int(acct.get("buy_quantity") or 0), "close_all": False}
    if proposal == "sell":
        return {"side": "sell", "quantity": int(acct.get("sell_quantity") or 0), "close_all": False}
    if proposal == "close":
        return {"side": "sell", "quantity": None, "close_all": True}
    return None


def money_str(v) -> str | None:
    return None if v is None else s(D(v))
