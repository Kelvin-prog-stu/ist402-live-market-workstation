"""Trade decision flow (course prompts 10, 10A, 11): frozen snapshot -> analyst -> reviewer -> Python checks -> row.

    snapshot (+ optional chart PNG)
      -> analyst:  POST /v1/decisions  input = task text, image, snapshot JSON;   questions action (+crossover, evidence)
      -> reviewer: POST /v1/decisions  input = task text, image, snapshot JSON + analyst answers + backend facts;
                   question verdict
      -> checks.evaluate (Python rules, run even when the reviewer accepts) -> explanation -> one trade_decisions row

At most one call per role, each with the decision timeout. This module never touches the paper account; the bot
(app/trading/bot.py) decides separately whether a saved decision may become an order.
"""

from __future__ import annotations

import json
import sqlite3
import time

from ..decisions.provider import DecisionProvider, ProviderFailure, redact
from ..decisions.service import Capture, read_answer
from ..timeutil import now_us
from . import checks
from .questions import (ACTIONS, ANALYST_TASK, CROSSOVER_ANSWERS, EVIDENCE_ANSWERS, REVIEWER_TASK, VERDICT_QUESTION,
                        VERDICTS, analyst_questions)


def _content(task: str, capture: Capture | None, data: dict) -> list[dict]:
    parts = [{"type": "input_text", "text": task}]
    if capture is not None:
        parts.append({"type": "input_image", "image_url": capture.data_url(), "detail": "high"})
    parts.append({"type": "input_json", "data": data})
    return parts


def analyst_body(model: str, snap: dict, capture: Capture | None) -> dict:
    return {"model": model, "input": [{"role": "user", "content": _content(ANALYST_TASK, capture, {"snapshot": snap})}],
            "questions": analyst_questions(capture is not None)}


def reviewer_body(model: str, snap: dict, capture: Capture | None, analyst: dict) -> dict:
    data = {"snapshot": snap, "analyst_answers": analyst, "backend_facts": checks.backend_facts(snap)}
    return {"model": model, "input": [{"role": "user", "content": _content(REVIEWER_TASK, capture, data)}],
            "questions": [VERDICT_QUESTION]}


def _redacted(body: dict) -> dict:
    """The request as stored: the image data URL replaced by a short marker (the PNG is stored separately)."""
    out = json.loads(json.dumps(body))
    for msg in out.get("input", []):
        for part in msg.get("content", []):
            if part.get("type") == "input_image":
                part["image_url"] = f"data:image/png;base64,<{len(part['image_url'])} chars, see image_sha256>"
    return out


def _call(provider: DecisionProvider, body: dict, timeout_s: float) -> tuple[dict | None, str | None, str | None]:
    """(response, failure_status, error). Never raises."""
    try:
        return provider.create(body, timeout_s), None, None
    except ProviderFailure as exc:
        return None, exc.status, exc.reason
    except Exception as exc:  # an unexpected provider bug is still a labelled failure
        return None, "provider_error", redact(f"{type(exc).__name__}: {exc}")[:300]


def decide(provider: DecisionProvider, model: str, timeout_s: float, snap_row: dict,
           capture: Capture | None) -> dict:
    """Run both roles for one saved snapshot and return the fields to store (no database access)."""
    snap = snap_row["snapshot"]
    started = time.perf_counter()
    out = {"status": None, "proposal": None, "proposal_probability": None, "verdict": None, "analyst": None,
           "reviewer": None, "chart": None, "error": None, "provider": provider.name, "analyst_model": None,
           "reviewer_model": None, "requests": []}
    if not snap_row["complete"]:
        out["status"] = "missing_input"
        out["error"] = f"snapshot incomplete: {snap_row['missing']}"
    else:
        body = analyst_body(model, snap, capture)
        out["requests"].append({"role": "analyst", "body": _redacted(body)})
        resp, fail, err = _call(provider, body, timeout_s)
        if fail:
            out.update(status=fail, error=err, analyst={"status": fail, "error": err}, analyst_model=model)
        else:
            out["analyst_model"] = resp.get("model") or model
            action = read_answer(resp, "action", ACTIONS)
            out["analyst"] = {"action": action, "usage": resp.get("usage")}
            if capture is not None:
                cross = read_answer(resp, "crossover", CROSSOVER_ANSWERS)
                evid = read_answer(resp, "evidence", EVIDENCE_ANSWERS)
                out["analyst"].update(crossover=cross, evidence=evid)
                out["chart"] = {"crossover": cross["choice"], "evidence": evid["choice"],
                                "crossover_status": cross["status"], "evidence_status": evid["status"],
                                "python_crossover": (snap.get("indicators") or {}).get("crossover_at_candle")}
            out["status"] = action["status"]
            out["error"] = action["error"]
            if action["status"] == "answered":
                out["proposal"] = action["choice"]
                out["proposal_probability"] = action["choice_probability"]
                visible = {"action": action["choice"], "probability": action["choice_probability"]}
                if out["chart"]:
                    visible.update(crossover=out["chart"]["crossover"], evidence=out["chart"]["evidence"])
                rbody = reviewer_body(model, snap, capture, visible)
                out["requests"].append({"role": "reviewer", "body": _redacted(rbody)})
                rresp, rfail, rerr = _call(provider, rbody, timeout_s)
                if rfail:
                    out["reviewer"] = {"status": rfail, "error": rerr}
                    out["reviewer_model"] = model
                else:
                    v = read_answer(rresp, "verdict", VERDICTS)
                    out["reviewer"] = {"verdict": v, "status": v["status"], "error": v["error"],
                                       "usage": rresp.get("usage")}
                    out["reviewer_model"] = rresp.get("model") or model
                    out["verdict"] = v["choice"] if v["status"] == "answered" else None
    reviewer_status = None if out["reviewer"] is None else out["reviewer"]["status"]
    if out["status"] == "answered" and reviewer_status not in (None, "answered"):
        out["status"] = f"review_{reviewer_status}"  # e.g. review_timeout: the proposal cannot be executed
    evaluation = checks.evaluate(snap, complete=snap_row["complete"], missing=snap_row["missing"],
                                 proposal=out["proposal"], analyst_status=out["status"] if out["proposal"] is None
                                 else "answered", verdict=out["verdict"], reviewer_status=reviewer_status,
                                 chart=out["chart"])
    out["eligible"] = evaluation["eligible"]
    out["checks"] = evaluation["checks"]
    out["explanation"] = checks.explain(snap, proposal=out["proposal"], probability=out["proposal_probability"],
                                        verdict=out["verdict"], status=out["status"], evaluation=evaluation,
                                        chart=out["chart"])
    out["latency_ms"] = int((time.perf_counter() - started) * 1000)
    return out


# ------------------------------------------------------------------ SQLite
def save(conn: sqlite3.Connection, snap_row: dict, outcome: dict, purpose: str, capture: Capture | None) -> int:
    conn.execute("BEGIN IMMEDIATE")
    try:
        cur = conn.execute(
            "INSERT INTO trade_decisions (created_at_us, snapshot_id, account_id, symbol, timeframe, candle_start_ms, "
            "purpose, status, proposal, proposal_probability, verdict, eligible, checks_json, explanation, analyst_json, "
            "reviewer_json, chart_json, provider, analyst_model, reviewer_model, request_json, error, latency_ms, "
            "image_png, image_sha256, image_width, image_height) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (now_us(), snap_row["snapshot_id"], snap_row["account_id"], snap_row["symbol"], snap_row["timeframe"],
             snap_row["candle_start_ms"], purpose, outcome["status"], outcome["proposal"],
             outcome["proposal_probability"], outcome["verdict"], int(outcome["eligible"]),
             json.dumps(outcome["checks"]), outcome["explanation"], _j(outcome["analyst"]), _j(outcome["reviewer"]),
             _j(outcome["chart"]), outcome["provider"], outcome["analyst_model"], outcome["reviewer_model"],
             _j(outcome["requests"]), outcome["error"], outcome["latency_ms"],
             capture.png if capture else None, capture.sha256 if capture else None,
             capture.width if capture else None, capture.height if capture else None))
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return int(cur.lastrowid)


def save_invalid_image(conn: sqlite3.Connection, snap_row: dict, purpose: str, reason: str, provider: str) -> int:
    """An unreadable or missing chart image: recorded as a failed analysis (no model call, never eligible)."""
    outcome = {"status": "invalid_image", "proposal": None, "proposal_probability": None, "verdict": None,
               "eligible": False, "checks": [{"name": "chart_image", "ok": False, "detail": reason}],
               "explanation": f"No analysis: the chart image could not be used ({reason}). Recapture the chart.",
               "analyst": None, "reviewer": None, "chart": None, "provider": provider, "analyst_model": None,
               "reviewer_model": None, "requests": [], "error": reason, "latency_ms": 0}
    return save(conn, snap_row, outcome, purpose, None)


def _j(v) -> str | None:
    return None if v is None else json.dumps(v)


COLUMNS = ("d.decision_id, d.created_at_us, d.snapshot_id, d.account_id, d.symbol, d.timeframe, d.candle_start_ms, "
           "d.purpose, d.status, d.proposal, d.proposal_probability, d.verdict, d.eligible, d.checks_json, d.explanation, "
           "d.analyst_json, d.reviewer_json, d.chart_json, d.provider, d.analyst_model, d.reviewer_model, d.request_json, "
           "d.error, d.latency_ms, d.image_sha256, d.image_width, d.image_height")


def _row(conn: sqlite3.Connection, r: sqlite3.Row) -> dict:
    d = dict(r)
    for key in ("checks_json", "analyst_json", "reviewer_json", "chart_json", "request_json"):
        raw = d.pop(key)
        d[key.removesuffix("_json")] = json.loads(raw) if raw else None
    d["eligible"] = bool(d["eligible"])
    d["image_url"] = f"/api/trade-decisions/{d['decision_id']}/image" if d.get("image_sha256") else None
    snap = conn.execute("SELECT snapshot_json, data_label FROM trade_snapshots WHERE snapshot_id = ?",
                        (d["snapshot_id"],)).fetchone()
    d["snapshot"] = json.loads(snap[0]) if snap else None
    d["data_label"] = snap[1] if snap else None
    ex = conn.execute("SELECT execution_id, at_us, outcome, reason, order_id, fill_id, account_json FROM trade_executions "
                      "WHERE decision_id = ?", (d["decision_id"],)).fetchone()
    d["execution"] = None
    if ex:
        d["execution"] = {"execution_id": ex[0], "at_us": ex[1], "outcome": ex[2], "reason": ex[3], "order_id": ex[4],
                          "fill_id": ex[5], "account_after": json.loads(ex[6]) if ex[6] else None}
        if ex[4]:
            o = conn.execute("SELECT status, side, quantity, close_all, reject_reason FROM paper_orders WHERE order_id = ?",
                             (ex[4],)).fetchone()
            if o:
                d["execution"]["order"] = {"status": o[0], "side": o[1], "quantity": o[2], "close_all": bool(o[3]),
                                           "reject_reason": o[4]}
        if ex[5]:
            f = conn.execute("SELECT price, quantity, obs_id, cash_after, shares_after, executed_at_us FROM paper_fills "
                             "WHERE fill_id = ?", (ex[5],)).fetchone()
            if f:
                d["execution"]["fill"] = {"price": f[0], "quantity": f[1], "obs_id": f[2], "cash_after": f[3],
                                          "shares_after": f[4], "executed_at_us": f[5]}
    return d


def get(conn: sqlite3.Connection, decision_id: int) -> dict | None:
    conn.row_factory = sqlite3.Row
    r = conn.execute(f"SELECT {COLUMNS} FROM trade_decisions d WHERE d.decision_id = ?", (decision_id,)).fetchone()
    return _row(conn, r) if r else None


def list_for(conn: sqlite3.Connection, *, symbol: str | None, account_id: int | None, limit: int) -> list[dict]:
    conn.row_factory = sqlite3.Row
    sql = f"SELECT {COLUMNS} FROM trade_decisions d WHERE 1=1"
    params: list = []
    if symbol:
        sql += " AND d.symbol = ?"
        params.append(symbol.upper())
    if account_id is not None:
        sql += " AND d.account_id = ?"
        params.append(account_id)
    sql += " ORDER BY d.decision_id DESC LIMIT ?"
    params.append(limit)
    return [_row(conn, r) for r in conn.execute(sql, params).fetchall()]


def image(conn: sqlite3.Connection, decision_id: int) -> bytes | None:
    r = conn.execute("SELECT image_png FROM trade_decisions WHERE decision_id = ?", (decision_id,)).fetchone()
    return r[0] if r and r[0] is not None else None


def activity_summary(conn: sqlite3.Connection, account_id: int | None, symbol: str | None, limit: int = 5) -> dict:
    """Read-only workstation facts for the chat agent: account state, recent fills, recent AI decisions and outcomes."""
    if account_id is None:
        r = conn.execute("SELECT account_id FROM paper_accounts WHERE kind IN ('live','test') ORDER BY account_id LIMIT 1"
                         ).fetchone()
        account_id = r[0] if r else None
    if account_id is None:
        return {"error": "no paper account exists yet"}
    a = conn.execute("SELECT name, kind, starting_cash, cash FROM paper_accounts WHERE account_id = ?",
                     (account_id,)).fetchone()
    if a is None:
        return {"error": f"paper account {account_id} not found"}
    positions = [{"symbol": p[0], "shares": p[1], "avg_cost": p[2], "realized_pnl": p[3]} for p in conn.execute(
        "SELECT symbol, shares, avg_cost, realized FROM paper_positions WHERE account_id = ? ORDER BY symbol",
        (account_id,))]
    fills = [{"fill_id": f[0], "symbol": f[1], "side": f[2], "quantity": f[3], "price": f[4], "cash_after": f[5],
              "executed_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(f[6] / 1e6))} for f in conn.execute(
        "SELECT fill_id, symbol, side, quantity, price, cash_after, executed_at_us FROM paper_fills WHERE account_id = ? "
        "ORDER BY fill_id DESC LIMIT ?", (account_id, limit))]
    decisions = []
    for d in list_for(conn, symbol=symbol, account_id=account_id, limit=limit):
        ex = d.get("execution") or {}
        decisions.append({
            "decision_id": d["decision_id"], "symbol": d["symbol"], "purpose": d["purpose"], "status": d["status"],
            "candle_start_utc": (d.get("snapshot") or {}).get("candle", {}).get("start_utc") if d.get("snapshot") else None,
            "data": d.get("data_label"), "proposal": d["proposal"], "probability": d["proposal_probability"],
            "verdict": d["verdict"], "eligible": d["eligible"], "explanation": d["explanation"],
            "bot_outcome": ex.get("outcome"), "bot_reason": ex.get("reason"), "fill": ex.get("fill")})
    return {"account": {"account_id": account_id, "name": a[0], "kind": a[1], "starting_cash": a[2], "cash": a[3],
                        "positions": positions},
            "recent_fills": fills, "recent_ai_decisions": decisions,
            "note": "Simulated paper trading only; values read from SQLite at the time of this message."}
