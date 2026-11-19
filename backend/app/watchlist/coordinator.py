"""Application coordinator for the watchlist agents (In-class Activity 5).

One cycle at one replay cutoff:
  1. Load the frozen captures for the cutoff (prepared by the dashboard; never changed afterwards).
  2. Scanner Agent run -> structured shortlist -> validated by the backend (ticker, capture ID, ready status,
     scan condition at full precision, duplicates, candidate limit). Rejections are logged.
  3. For each accepted candidate: the coordinator retrieves the capture by ID, checks ticker and cutoff, binds a
     fresh set of tool handlers to that capture and runs the Decision Agent (rules, then assess_chart).
  4. The completed tool result is checked (ticker, chart time, candle time, choice) and recorded once.

Monitor sessions live in backend RAM. Every model request and every Decision API call counts toward the session's
call limit. Stop lets a request already in flight finish, starts no new work, and labels its result "late" (the
Decision API row it produced stays in SQLite as an audit record but is not a completed assessment of the run).
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from decimal import Decimal, InvalidOperation

from ..agent.babybot import AbortRun, run_turn
from ..decisions.flow import DecisionFlowError, DecisionRequest, assess_capture
from ..decisions.provider import redact
from ..decisions.question import ALLOWED_VALUES
from ..decisions.service import PNG_PREFIX, iso_ms
from .agents import (DECISION_PROMPT, SCANNER_PROMPT, Candidate, decision_tools, rise, scanner_tools,
                     shared_rules)

SCANNER_MAX_ROUNDS = 4
DECISION_MAX_ROUNDS = 4
MAX_SESSIONS = 20


class StopRun(AbortRun):
    """The user pressed Stop: start no new work."""


class LimitReached(AbortRun):
    """The session's model-call limit (agents + Decision API) is used up."""


@dataclass
class MonitorSettings:
    min_rise: str = "0"         # dollars; candidates need a rise strictly greater than this
    max_candidates: int = 2
    interval_s: float = 5.0     # delay between Start cycles (the dashboard waits this long)
    max_cycles: int = 3
    call_limit: int = 30        # model requests + Decision API calls for the whole session

    def threshold(self) -> Decimal:
        return Decimal(self.min_rise)


@dataclass
class MonitorSession:
    settings: MonitorSettings
    session_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    state: str = "idle"          # idle | running | stopped | limit_reached | max_cycles
    calls: int = 0
    stop_requested: bool = False
    running_cycle: int | None = None
    cycles: list = field(default_factory=list)
    log: list = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def event(self, cycle: int | None, actor: str, text: str, *, ticker=None, capture_id=None, kind="info") -> None:
        with self._lock:
            self.log.append({"seq": len(self.log) + 1, "cycle": cycle, "at_utc": iso_ms(int(time.time() * 1000)),
                             "actor": actor, "ticker": ticker, "capture_id": capture_id, "kind": kind, "text": text})

    def check_stop(self) -> None:
        if self.stop_requested:
            raise StopRun()

    def count_call(self, what: str) -> None:
        """Called before every model request and every Decision API call."""
        with self._lock:
            if self.stop_requested:
                raise StopRun()
            if self.calls >= self.settings.call_limit:
                raise LimitReached(f"session call limit {self.settings.call_limit} reached before {what}")
            self.calls += 1

    def public(self) -> dict:
        with self._lock:
            return {"session_id": self.session_id, "settings": asdict(self.settings), "state": self.state,
                    "calls": self.calls, "call_limit": self.settings.call_limit, "cycles_done": len(self.cycles),
                    "max_cycles": self.settings.max_cycles, "stop_requested": self.stop_requested,
                    "running_cycle": self.running_cycle, "log": list(self.log)}


class SessionStore:
    def __init__(self):
        self._items: dict[str, MonitorSession] = {}
        self._lock = threading.Lock()

    def create(self, settings: MonitorSettings) -> MonitorSession:
        s = MonitorSession(settings)
        with self._lock:
            self._items[s.session_id] = s
            while len(self._items) > MAX_SESSIONS:
                self._items.pop(next(iter(self._items)))
        return s

    def get(self, sid: str) -> MonitorSession | None:
        with self._lock:
            return self._items.get(sid)


# ---------------------------------------------------------------------------------------------- scanner
def scanner_rows(captures: list[dict], settings: MonitorSettings) -> dict:
    """What read_watchlist returns: the frozen rows, with changes at the saved precision."""
    rows = []
    for c in captures:
        row = {"ticker": c["symbol"], "capture_id": c["capture_id"], "status": c["status"], "note": c["status_note"],
               "data": c["data_label"]}
        if c["status"] == "ready":
            b1, b2 = c["bars"]
            change = rise(c["bars"])
            row.update(bar1={"start_utc": iso_ms(b1["start_ms"]), "close": b1["close"]},
                       bar2={"start_utc": iso_ms(b2["start_ms"]), "close": b2["close"]},
                       change_usd=f"{change:+}", display_closes_usd=f"{b1['close']} -> {b2['close']}")
        rows.append(row)
    return {"cutoff_utc": iso_ms(captures[0]["cutoff_ms"]) if captures else None,
            "minimum_rise_usd": settings.min_rise, "max_candidates": settings.max_candidates,
            "rule": "select when status is ready and close2 - close1 > minimum_rise_usd; rank by rise, largest first",
            "rows": rows}


def check_candidates(cands: list[Candidate], captures: list[dict], settings: MonitorSettings):
    """Backend validation of the scanner's shortlist. Returns (accepted, rejected[(candidate, reason)])."""
    by_id = {c["capture_id"]: c for c in captures}
    accepted, rejected, seen = [], [], set()
    for cand in cands:
        cap = by_id.get(cand.capture_id)
        if cand.capture_id in seen:
            reason = "duplicate capture ID in the shortlist"  # already accepted above
        elif cap is None:
            reason = "capture ID is not in this cycle's watchlist"
        elif cap["symbol"] != cand.ticker.upper():
            reason = f"ticker {cand.ticker} does not match capture {cand.capture_id} ({cap['symbol']})"
        elif cap["status"] != "ready":
            reason = f"evidence is {cap['status']}"
        elif not rise(cap["bars"]) > settings.threshold():
            reason = f"close change {rise(cap['bars']):+} is not more than {settings.min_rise}"
        elif len(accepted) >= settings.max_candidates:
            reason = f"over the candidate limit ({settings.max_candidates})"
        else:
            accepted.append((cand, cap))
            seen.add(cand.capture_id)  # duplicates are counted against accepted candidates only
            continue
        rejected.append((cand, reason))
    return accepted, rejected


# ---------------------------------------------------------------------------------------------- cycle
def run_cycle_sync(st, session: MonitorSession, cycle_no: int, captures: list[dict], client, loop) -> dict:
    """The whole cycle; runs in a worker thread. Decision API calls are sent to the event loop."""
    s = session.settings
    cutoff_ms = captures[0]["cutoff_ms"]
    result = {"cycle": cycle_no, "cutoff_ms": cutoff_ms, "cutoff_utc": iso_ms(cutoff_ms), "state": "running",
              "settings": asdict(s), "scanner": {}, "candidates": [], "rejected": [], "assessments": {},
              "duplicates": [], "late": [], "failures": []}
    ev = session.event
    ev(cycle_no, "Coordinator", f"Froze {len(captures)} watchlist observations at the replay cutoff "
                                f"{iso_ms(cutoff_ms)} (minimum rise {s.min_rise}, limit {s.max_candidates}).")
    for c in captures:
        if c["status"] != "ready":
            ev(cycle_no, "Evidence", c["status_note"] if c["status"] == "stale"
               else "No chart capture is available (" + c["status_note"] + ").",
               ticker=c["symbol"], capture_id=c["capture_id"], kind=c["status"])
    try:
        # ---- Scanner Agent
        shortlist: list[Candidate] | None = None
        read_flag = {"read": False}

        def read() -> str:
            session.check_stop()
            read_flag["read"] = True
            ev(cycle_no, "Scanner", "read_watchlist returned the frozen watchlist observations.")
            return json.dumps(scanner_rows(captures, s))

        def submit(cands: list[Candidate]) -> str:
            nonlocal shortlist
            shortlist = list(cands)
            return json.dumps({"received": len(cands)})

        turn = run_turn(client, model=st.settings.agent_model, history=[], tools=scanner_tools(read, submit),
                        user_text="Scan this cycle's watchlist and submit the shortlist.", system=SCANNER_PROMPT,
                        timeout_s=st.settings.agent_timeout_s, max_rounds=SCANNER_MAX_ROUNDS,
                        stop_at=frozenset({"submit_shortlist"}), before_call=lambda: session.count_call("scanner"))
        result["scanner"] = {"tools": [r["name"] for r in turn.tool_calls], "read_watchlist_called": read_flag["read"],
                             "shortlist": [c.model_dump() for c in shortlist] if shortlist is not None else None}
        if shortlist is None:
            ev(cycle_no, "Scanner", "No structured shortlist was returned; the cycle ends without assessments.",
               kind="error")
            result["failures"].append({"stage": "scanner", "error": "no submit_shortlist call",
                                       "reply": turn.reply[:300]})
            result["state"] = "failed"
            return result
        if not read_flag["read"]:
            ev(cycle_no, "Scanner", "The shortlist was submitted without reading the watchlist; it is ignored.",
               kind="error")
            result["failures"].append({"stage": "scanner", "error": "read_watchlist was not called"})
            result["state"] = "failed"
            return result
        accepted, rejected = check_candidates(shortlist, captures, s)
        for cand, reason in rejected:
            ev(cycle_no, "Coordinator", f"Rejected scanner result: {reason}.", ticker=cand.ticker,
               capture_id=cand.capture_id, kind="rejected")
            result["rejected"].append({**cand.model_dump(), "reason": reason})
        for cand, cap in accepted:
            b1, b2 = cap["bars"]
            ev(cycle_no, "Scanner", f"display_closes_usd: {b1['close']} -> {b2['close']} ({rise(cap['bars']):+}). "
                                    f"{cand.observation}", ticker=cap["symbol"], capture_id=cap["capture_id"])
            result["candidates"].append({**cand.model_dump(), "ticker": cap["symbol"]})
        if not accepted:
            ev(cycle_no, "Scanner", "No candidates met the scan condition. No Decision API call.")
            result["state"] = "completed"
            return result

        # ---- Decision Agent, one run per accepted candidate
        for cand, cap in accepted:
            session.check_stop()
            assess_candidate(st, session, cycle_no, cap, client, loop, result)
        result["state"] = "completed"
    except StopRun:
        ev(cycle_no, "Coordinator", "Stopped: no new work was started.", kind="stopped")
        result["state"] = "stopped"
    except LimitReached as exc:
        ev(cycle_no, "Coordinator", f"Session limit reached: {exc}. Monitoring stops.", kind="limit")
        result["state"] = "limit_reached"
    except Exception as exc:  # model provider failure or a bug: record it, never hide it
        reason = redact(f"{type(exc).__name__}: {exc}")[:300]
        ev(cycle_no, "Coordinator", f"Cycle failed: {reason}", kind="error")
        result["failures"].append({"stage": "cycle", "error": reason})
        result["state"] = "failed"
    return result


def decision_request(cap: dict, png: bytes) -> DecisionRequest:
    import base64
    last = cap["bars"][-1]
    return DecisionRequest(
        image=PNG_PREFIX + base64.b64encode(png).decode("ascii"), symbol=cap["symbol"], timeframe="1m",
        policy=cap["policy"], view_mode="replay", capture_time_ms=cap["cutoff_ms"], cutoff_start_ms=last["start_ms"],
        cutoff_end_ms=last["end_ms"], forming_start_ms=None, completed_visible=None, feed_state="receiving")


def assess_candidate(st, session: MonitorSession, cycle_no: int, cap: dict, client, loop, result: dict) -> None:
    """Retrieve the capture by ID, bind the Decision Agent's tools to it, run the agent and record the result once."""
    from ..storage.db import connect
    from .evidence import capture_png, load_capture

    ev = session.event
    cid, sym = cap["capture_id"], cap["symbol"]
    conn = connect(st.settings.db_path, readonly=True)
    try:
        stored = load_capture(conn, cid)
        png = capture_png(conn, cid)
    finally:
        conn.close()
    if stored is None or png is None or stored["symbol"] != sym or stored["cutoff_ms"] != cap["cutoff_ms"]:
        ev(cycle_no, "Coordinator", "The saved chart for this capture ID is missing or does not match; not assessed.",
           ticker=sym, capture_id=cid, kind="error")
        result["failures"].append({"stage": "retrieve", "capture_id": cid, "error": "capture missing or mismatched"})
        return
    ev(cycle_no, "Coordinator", "Retrieved the selected chart by its capture ID.", ticker=sym, capture_id=cid)
    order: list[str] = []
    done: dict = {}

    def read_rules() -> str:
        session.check_stop()
        order.append("read_decision_rules")
        ev(cycle_no, "Decision", "read_decision_rules returned the shared two-candle question.", ticker=sym,
           capture_id=cid)
        return shared_rules()

    def assess() -> str:
        order.append("assess_chart")
        if done:  # repeated delivery: keep one completed assessment per candidate per cycle
            ev(cycle_no, "Decision", "Duplicate assess_chart call; the first result is kept.", ticker=sym,
               capture_id=cid, kind="duplicate")
            result["duplicates"].append({"capture_id": cid, "decision_id": done.get("decision_id")})
            return json.dumps(done)
        session.count_call("Decision API")
        ev(cycle_no, "Decision", "assess_chart sent the saved image to the Decision API.", ticker=sym, capture_id=cid)
        fut = asyncio.run_coroutine_threadsafe(assess_capture(st, decision_request(stored, png)), loop)
        try:
            row = fut.result(timeout=st.settings.decision_timeout_s + 30)
        except DecisionFlowError as exc:
            detail = exc.detail if isinstance(exc.detail, dict) else {"message": str(exc.detail)}
            row = detail.get("decision")
            if row is None:
                raise RuntimeError(detail.get("message", "the assessment failed"))
        summary = summarize(row, stored)
        done.update(summary)
        return json.dumps(summary)

    try:
        run_turn(client, model=st.settings.agent_model, history=[], tools=decision_tools(read_rules, assess),
                 user_text=f"Read the shared rules and assess the saved chart {cid}.", system=DECISION_PROMPT,
                 timeout_s=st.settings.agent_timeout_s, max_rounds=DECISION_MAX_ROUNDS,
                 stop_at=frozenset({"assess_chart"}), before_call=lambda: session.count_call("decision agent"))
    except (StopRun, LimitReached):
        if done:  # the Decision API answered, but Stop or the limit came first: label it, do not apply it
            label_late(session, cycle_no, cid, sym, done, result)
        raise
    if not done:
        ev(cycle_no, "Decision", "No chart assessment was completed (assess_chart was not called or failed).",
           ticker=sym, capture_id=cid, kind="error")
        result["failures"].append({"stage": "decision", "capture_id": cid, "error": "no completed assess_chart"})
        return
    if session.stop_requested:
        label_late(session, cycle_no, cid, sym, done, result)
        return
    problems = validate(done, stored)
    if order[:2] != ["read_decision_rules", "assess_chart"]:
        problems.append(f"tool order was {order}")
    if problems:
        ev(cycle_no, "Coordinator", "Assessment result rejected: " + "; ".join(problems), ticker=sym,
           capture_id=cid, kind="rejected")
        result["failures"].append({"stage": "validate", "capture_id": cid, "error": "; ".join(problems),
                                   "result": done})
        return
    if done["status"] != "answered":
        ev(cycle_no, "Decision", f"assess_chart returned {done['status']}: {done.get('error')}", ticker=sym,
           capture_id=cid, kind="error")
        result["failures"].append({"stage": "decision", "capture_id": cid, "error": done.get("error"), "result": done})
        return
    result["assessments"][cid] = done
    ev(cycle_no, "Coordinator", f"Recorded the completed tool result for this capture: {done['label']}.",
       ticker=sym, capture_id=cid)


def summarize(row: dict, cap: dict) -> dict:
    probs = {p["value"]: p["probability"] for p in (row.get("probabilities") or []) if isinstance(p, dict)}
    choice = row.get("choice")
    prob = probs.get(choice) if choice is not None else None
    label = (f"{choice.upper()} (probability: {'unavailable' if prob is None else f'{prob:.2f}'})"
             if row["status"] == "answered" and choice else f"no answer ({row['status']})")
    return {"capture_id": cap["capture_id"], "decision_id": row["decision_id"], "ticker": row["symbol"],
            "status": row["status"], "choice": choice, "probability": prob, "confidence": row.get("confidence"),
            "label": label, "chart_time_utc": (row.get("context") or {}).get("capture_time_utc"),
            "candle_utc": iso_ms(row.get("cutoff_start_ms")), "error": row.get("error"), "model": row.get("model")}


def validate(done: dict, cap: dict) -> list[str]:
    problems = []
    if done["ticker"] != cap["symbol"]:
        problems.append(f"ticker {done['ticker']} != {cap['symbol']}")
    if done["chart_time_utc"] != iso_ms(cap["cutoff_ms"]):
        problems.append(f"chart time {done['chart_time_utc']} != cutoff {iso_ms(cap['cutoff_ms'])}")
    if done["candle_utc"] != iso_ms(cap["bars"][-1]["start_ms"]):
        problems.append(f"candle {done['candle_utc']} is not the last bar before the cutoff")
    if done["status"] == "answered" and done["choice"] not in ALLOWED_VALUES:
        problems.append(f"unsupported choice {done['choice']!r}")
    return problems


def label_late(session: MonitorSession, cycle_no: int, cid: str, sym: str, done: dict, result: dict) -> None:
    session.event(cycle_no, "Coordinator", f"Late result for the stopped run ({done['label']}); not recorded as an "
                                           "assessment of this run.", ticker=sym, capture_id=cid, kind="late")
    result["late"].append(dict(done))


def parse_min_rise(raw) -> str:
    try:
        v = Decimal(str(raw))
    except (InvalidOperation, ValueError):
        raise ValueError("min_rise must be a number of dollars")
    if v < 0 or v > 1000:
        raise ValueError("min_rise must be between 0 and 1000")
    return str(v)
