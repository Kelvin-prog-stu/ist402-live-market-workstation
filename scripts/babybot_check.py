"""BabyBot check (In-class Activity 4): the activity's questions through the running dashboard, with evidence.

    <venv python> scripts/babybot_check.py [--url http://127.0.0.1:5173] [--browser msedge] [--headed]

Needs the workstation running (scripts/dev.py) with OPENAI_API_KEY and ANTHROPIC_API_KEY in .env. Makes REAL
model calls: Claude for the chat and OpenAI Decisions for each assessment (a few cents in total). Market data
is the recorded AAPL stream, replayed so two chart times can be compared.

One conversation:
  1. "What does WAIT mean in this app?"                         -> read_decision_rules only, no assessment
  2. "Run the decision on the chart I'm looking at. ..."        -> assess_chart; chat = panel = marker = SQLite
  3. replay moved 2 minutes later: "Run a new decision ... compare" -> assess_chart; both chart times named
Then New chat (earlier assessment unavailable), "Should I wait?" (clarifying question, no tool) and a tool
failure (message sent with no chart capture). Writes docs/evidence/babybot/<UTC stamp>/report.json with
screenshots. The model's words are recorded as returned; checks compare its numbers with the tool results.
Exit code 0 means every check passed.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from services import ROOT, cli, utf8_output  # noqa: E402

DB = ROOT / "runtime" / "market.sqlite3"
CHECKS: list[dict] = []
TURNS: list[dict] = []
CHAT_TIMEOUT_MS = 150_000


def check(name: str, ok: bool, expected, observed) -> None:
    CHECKS.append({"check": name, "result": "PASS" if ok else "FAIL", "expected": expected, "observed": observed})
    print(f"{'PASS' if ok else 'FAIL'}  {name}: expected {expected!r}, observed {observed!r}")


def label(choice: str | None, prob) -> str:
    p = "unavailable" if prob is None else f"{prob:.2f}"
    return f"{(choice or '').upper()} (probability: {p})"


def hhmm(iso: str) -> str:
    return iso[11:16]  # "2026-11-19T18:42:00Z" -> "18:42"


def ask(page, question: str, name: str, out_dir: Path) -> dict:
    """Type a question in the chat panel, wait for /api/chat, expand the tool record and take a screenshot."""
    before = page.locator(".chat .msg.assistant:not(.pending), .chat .msg.error").count()
    with page.expect_response(lambda r: r.url.endswith("/api/chat"), timeout=CHAT_TIMEOUT_MS) as info:
        page.fill("#chat-input", question)
        page.press("#chat-input", "Enter")
    resp = info.value
    body = resp.json()
    if not resp.ok:
        check(f"{name}: chat request answered", False, "HTTP 200", f"HTTP {resp.status}: {body.get('detail')}")
    page.wait_for_function(
        f"document.querySelectorAll('.chat .msg.assistant:not(.pending), .chat .msg.error').length > {before}")
    last = page.locator(".chat .msg").last
    if last.locator("details.tools summary").count():
        last.locator("details.tools summary").click()
    time.sleep(0.6)
    page.screenshot(path=str(out_dir / f"{name}.png"))
    turn = {"question": question, "status": resp.status, "screenshot": f"{name}.png",
            "reply": body.get("reply") if resp.ok else body,
            "tools": [t["name"] for t in body.get("tool_calls", [])] if resp.ok else None,
            "tool_results": body.get("tool_calls") if resp.ok else None,
            "decision_id": (body.get("decision") or {}).get("decision_id") if resp.ok else None,
            "earlier_assessments": body.get("earlier_assessments") if resp.ok else None,
            "conversation_id": body.get("conversation_id") if resp.ok else None,
            "model": body.get("model") if resp.ok else None, "usage": body.get("usage") if resp.ok else None,
            "panel_label": page.locator(".decision .d-result .label").first.inner_text()
            if page.locator(".decision .d-result .label").count() else None}
    TURNS.append(turn)
    return body if resp.ok else {"error": body, "status": resp.status}


def seek(page, to_us: int) -> None:
    page.evaluate("""(t) => { const el = document.querySelector("input[aria-label='Replay position']");
                       el.value = String(t); el.dispatchEvent(new Event('change')); }""", to_us)
    page.wait_for_function(f"Math.abs(window.__lmwReplayClock() - {to_us}) < 2e6", timeout=15000)
    time.sleep(1.0)


def markers(page) -> list:
    return page.evaluate("() => (window.__lmwChart?.markers.markers() || []).map(m => [m.time, m.text])")


def sqlite_row(decision_id: int) -> dict:
    out = cli("sql", f"SELECT decision_id, status, choice, choice_probability, cutoff_start_ms, symbol, view_mode "
                     f"FROM decisions WHERE decision_id = {int(decision_id)}", db_path=DB)
    return json.loads(out)[0]


def assessment_checks(tag: str, body: dict) -> dict | None:
    calls = [c for c in body.get("tool_calls", []) if c["name"] == "assess_chart"]
    check(f"{tag}: assess_chart ran", len(calls) >= 1, ">= 1 assess_chart call", [c["name"] for c in body.get("tool_calls", [])])
    if not calls:
        return None
    result = json.loads(calls[0]["result"])
    row = sqlite_row(result["decision_id"])
    check(f"{tag}: tool result = SQLite row (separate process)",
          (result["choice"], result["probability"]) == (row["choice"], row["choice_probability"]),
          (row["choice"], row["choice_probability"]), (result["choice"], result["probability"]))
    want = label(result["choice"], result["probability"])
    check(f"{tag}: chat reply states the returned label", want in (body.get("reply") or ""), want, body.get("reply"))
    return result


def run(args) -> int:
    from playwright.sync_api import sync_playwright

    utf8_output()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_dir = ROOT / "docs" / "evidence" / "babybot" / stamp
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel=None if args.browser == "chromium" else args.browser,
                                         headless=not args.headed)
            page = browser.new_page(viewport={"width": 1600, "height": 1000})
            page.goto(args.url + "/", wait_until="domcontentloaded")
            page.wait_for_selector(".chat textarea")
            page.wait_for_function("document.querySelector('.chat .c-head').innerText.includes('key configured')",
                                   timeout=30000)
            page.wait_for_selector(".overlay", state="detached", timeout=30000)
            page.evaluate("() => { window.__lmwReplayClock = () => { const el = document.querySelector("
                          "\"input[aria-label='Replay position']\"); return el ? Number(el.value) : 0 } }")

            # Replay the last hour of the AAPL recording with the most data, paused, so two chart times can be
            # compared. (The newest recording starts at the last backend restart and can be only minutes long.)
            labels = page.eval_on_selector_all("select[aria-label='Recording'] option", "os => os.map(o => o.textContent.trim())")
            counts = [(int(m.group(1).replace(",", "")), lab) for lab in labels
                      if (m := re.search(r"([\d,]+) obs", lab))]
            page.select_option("select[aria-label='Recording']", label=max(counts)[1])
            page.get_by_role("button", name="Last hour").click()
            page.get_by_role("button", name="▶ Start replay").click()
            page.wait_for_function("document.querySelector('.mode-badge').innerText.includes('REPLAY')")
            page.wait_for_selector("button[aria-label='Pause']", timeout=15000)
            page.click("button[aria-label='Pause']")
            rng = page.evaluate("() => { const el = document.querySelector(\"input[aria-label='Replay position']\");"
                                " return [Number(el.min), Number(el.max)] }")
            t2 = (rng[1] - 30_000_000) // 60_000_000 * 60_000_000  # whole minutes near the end of the range
            t1 = t2 - 120_000_000
            if t1 < rng[0] + 600_000_000:
                raise RuntimeError(f"replay range too short for two snapshots: {rng}")
            seek(page, t1)

            q1 = ask(page, "What does WAIT mean in this app?", "01-rule-question", out_dir)
            check("Q1: only read_decision_rules ran", [c["name"] for c in q1.get("tool_calls", [])] == ["read_decision_rules"],
                  ["read_decision_rules"], [c["name"] for c in q1.get("tool_calls", [])])
            check("Q1: no assessment was requested", q1.get("decision") is None, None, q1.get("decision"))

            q2 = ask(page, "Run the decision on the chart I'm looking at. What do you recommend?", "02-assessment", out_dir)
            r1 = assessment_checks("Q2", q2)
            if r1:
                want = label(r1["choice"], r1["probability"])
                panel = page.locator(".decision .d-result .label").first.inner_text()
                check("Q2: Decision API panel shows the same label", panel == want, want, panel)
                row = sqlite_row(r1["decision_id"])
                expected_marker = [row["cutoff_start_ms"] // 1000, f"{r1['choice'].upper()} {r1['probability']:.2f}"]
                mk = markers(page)
                check("Q2: chart marker on the captured candle with the same choice and probability",
                      expected_marker in mk, expected_marker, [m for m in mk if m[1] and "(" not in m[1]])

            seek(page, t2)
            q3 = ask(page, "Run a new decision for this chart and compare it with the earlier assessment.",
                     "03-comparison", out_dir)
            r2 = assessment_checks("Q3", q3)
            if r1 and r2:
                reply = q3.get("reply") or ""
                check("Q3: comparison names both chart times",
                      hhmm(r1["chart_time_utc"]) in reply and hhmm(r2["chart_time_utc"]) in reply,
                      [hhmm(r1["chart_time_utc"]), hhmm(r2["chart_time_utc"])], reply)
                check("Q3: comparison states the earlier label", label(r1["choice"], r1["probability"]) in reply,
                      label(r1["choice"], r1["probability"]), reply)
                check("Q3: new decision is a different row", r2["decision_id"] != r1["decision_id"],
                      "new decision_id", [r1["decision_id"], r2["decision_id"]])
                check("Q3: agent saw one earlier assessment", q3.get("earlier_assessments") == 1, 1,
                      q3.get("earlier_assessments"))
                panel = page.locator(".decision .d-result .label").first.inner_text()
                check("Q3: chart panel updated to the new assessment", panel == label(r2["choice"], r2["probability"]),
                      label(r2["choice"], r2["probability"]), panel)
            same_conv = {t["conversation_id"] for t in TURNS}
            check("Q1-Q3 used one conversation", len(same_conv) == 1, 1, sorted(same_conv))

            page.get_by_role("button", name="New chat").click()
            q4 = ask(page, "What was the earlier assessment in this conversation?", "04-new-chat", out_dir)
            check("New chat: different conversation ID", q4.get("conversation_id") not in same_conv,
                  "new ID", q4.get("conversation_id"))
            check("New chat: no earlier assessment available", q4.get("earlier_assessments") == 0, 0,
                  q4.get("earlier_assessments"))
            check("New chat: no assessment was run", q4.get("decision") is None, None, q4.get("decision"))
            if r1:
                check("New chat: earlier chart time not repeated", hhmm(r1["chart_time_utc"]) not in (q4.get("reply") or ""),
                      f"no {hhmm(r1['chart_time_utc'])}", q4.get("reply"))

            q5 = ask(page, "Should I wait?", "05-ambiguous", out_dir)
            check("Ambiguous: no tool called (clarifying question)", q5.get("tool_calls") == [], [],
                  [c["name"] for c in q5.get("tool_calls", [])])
            check("Ambiguous: reply asks a question", "?" in (q5.get("reply") or ""), "contains '?'", q5.get("reply"))

            # Tool failure: a message sent without a chart capture (as a request with no chart on screen would be).
            fail = page.evaluate("""async () => { const r = await fetch('/api/chat', {method: 'POST',
                headers: {'Content-Type': 'application/json'}, body: JSON.stringify({conversation_id:
                'check-' + Date.now(), message: "Assess the chart I'm looking at."})});
                return {status: r.status, body: await r.json()} }""")
            body = fail["body"]
            TURNS.append({"question": "Assess the chart I'm looking at. (sent with no chart capture)",
                          "status": fail["status"], "reply": body.get("reply"), "tool_results": body.get("tool_calls"),
                          "decision_id": (body.get("decision") or {}).get("decision_id")})
            errs = [c for c in body.get("tool_calls", []) if c["is_error"]]
            check("Tool failure: error returned to the agent", len(errs) >= 1 and "no chart was captured" in errs[0]["result"],
                  "assess_chart error 'no chart was captured'", [c["result"][:80] for c in body.get("tool_calls", [])])
            check("Tool failure: no decision and no WAIT label", body.get("decision") is None
                  and "WAIT (probability" not in (body.get("reply") or ""), "no decision, no label", body.get("reply"))
            browser.close()
    except Exception as exc:
        check("BabyBot check ran to completion", False, "no exception", f"{type(exc).__name__}: {exc}")
        traceback.print_exc()
    failed = [c for c in CHECKS if c["result"] == "FAIL"]
    report = {"ran_at_utc": stamp, "url": args.url, "browser": args.browser,
              "note": "Real model calls: Claude (chat) and OpenAI Decisions (assessments) on recorded AAPL replay data.",
              "turns": TURNS, "checks": CHECKS, "passed": len(CHECKS) - len(failed), "failed": len(failed)}
    (out_dir / "report.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(f"\n{len(CHECKS) - len(failed)} passed, {len(failed)} failed. Report: {out_dir / 'report.json'}")
    return 1 if failed else 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:5173")
    ap.add_argument("--browser", default="msedge")
    ap.add_argument("--headed", action="store_true")
    sys.exit(run(ap.parse_args()))
