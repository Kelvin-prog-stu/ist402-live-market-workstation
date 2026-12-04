"""SmokeTest (see AGENTS.md): one command, no source edits.

  <project venv python> scripts/smoke_test.py [--headed] [--browser msedge|chrome|chromium]

1. Builds the frontend if frontend/dist is missing.
2. Seeds a DISPOSABLE database with the SYNTHETIC fixture recording used by the
   backend tests (worked example with a late arrival and a provider correction).
3. Starts FastAPI with the live feed off (LMW_LIVE=0) on a free port.
4. Opens a real browser, performs the user operations below and compares what
   the page shows with the expected values and with SQLite queried separately.
5. Stops only the backend it started; writes a JSON report and screenshots to
   docs/evidence/smoke/<UTC timestamp>/. Exit code 0 means every check passed.

Part 4.2 checks use more SYNTHETIC fixtures in the same disposable database: NVDA closes 13, 10, 7, 13, 19, 7, 1 (the
course's SMA hand example), MSFT (high, low) candles (12, 9), (15, 10), (13, 11) (prompt 9B), and SPY prices supplied
through the localhost-only synthetic test feed (LMW_TEST_FEED=1) for the prompt 9C/9D paper account.

Part 4.3 checks (course prompt 14) continue NVDA with SYNTHETIC test-feed prices and use the scripted model provider
(LMW_FAKE_MODEL=1): every model reply in this test is MOCKED. "Ask about chart" is checked at the model boundary
(decodable PNG, symbol, candle time), then paper automation runs the course sequence with a veto, a duplicate event
and Stop. Live Yahoo, image-model, chat and voice checks are separate observations in docs/verification.md.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from services import BACKEND, ROOT, Backend, cli, ensure_frontend_built, free_port, utf8_output  # noqa: E402

sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / "tests"))
from conftest import FixtureRecorder  # noqa: E402
from test_replay import SCRIPT  # noqa: E402

CHECKS: list[dict] = []


def check(name: str, ok: bool, expected, observed) -> None:
    CHECKS.append({"check": name, "result": "PASS" if ok else "FAIL", "expected": expected, "observed": observed})
    print(f"{'PASS' if ok else 'FAIL'}  {name}: expected {expected!r}, observed {observed!r}")


def text(page, selector: str) -> str:
    return page.locator(selector).first.inner_text().strip()


SYMBOLS = "AAPL,MSFT,NVDA,SPY"
HAND = ("13", "10", "7", "13", "19", "7", "1")
RANGES = (("12", "9"), ("15", "10"), ("13", "11"))


def seed_part42(db: Path) -> None:
    """SYNTHETIC fixture rows for the Part 4.2 browser checks (2026-11-09, 10:00 ET onwards)."""
    rec = FixtureRecorder(db, symbols=("MSFT", "NVDA"))
    for i, close in enumerate(HAND):  # one price per minute at :30 -> that minute's close
        rec.send(f"2026-11-09T15:{i:02d}:30Z", close, None, recv=f"2026-11-09T15:{i:02d}:31Z", symbol="NVDA")
    for i, (hi, lo) in enumerate(RANGES):
        rec.send(f"2026-11-09T15:{i:02d}:10Z", hi, None, recv=f"2026-11-09T15:{i:02d}:11Z", symbol="MSFT")
        rec.send(f"2026-11-09T15:{i:02d}:40Z", lo, None, recv=f"2026-11-09T15:{i:02d}:41Z", symbol="MSFT")
    rec.close()


def sql(db: Path, query: str) -> list:
    return json.loads(cli("sql", query, db_path=db))


API_JS = """async ([m, p, b]) => { const r = await fetch(p, {method: m, headers: {'Content-Type': 'application/json'},
    body: b ? JSON.stringify(b) : undefined}); return {status: r.status, body: await r.json()} }"""


def api(page, method: str, path: str, body=None):
    return page.evaluate(API_JS, [method, path, body])


def wait_text(page, selector: str, value: str, timeout: int = 15000) -> None:
    page.wait_for_function("([s, v]) => document.querySelector(s)?.innerText === v", arg=[selector, value],
                           timeout=timeout)


def wait_contains(page, selector: str, value: str, timeout: int = 15000) -> None:
    page.wait_for_function("([s, v]) => (document.querySelector(s)?.innerText || '').includes(v)",
                           arg=[selector, value], timeout=timeout)


def select_account(page, aid: int) -> None:
    page.wait_for_function("(a) => [...document.querySelectorAll(\"select[aria-label='Paper account'] option\")]"
                           ".some(o => o.value == String(a))", arg=aid)
    page.select_option("select[aria-label='Paper account']", str(aid))


def part42_checks(page, backend, db: Path, port: int, backend_args: dict, out_dir: Path):
    """Part 4.2 in the browser: SMA crossover (9A), named indicators (9B), paper account (9C/9D), backtest."""
    # ---- 9A: SMA 2/3 on the hand example; values computed by Python on completed candles
    page.select_option("select[aria-label='Instrument']", "NVDA")
    page.wait_for_selector(".overlay", state="detached", timeout=15000)
    page.fill("input[aria-label='Short SMA window']", "2")
    page.fill("input[aria-label='Long SMA window']", "3")
    page.locator("form.pair button").click()
    wait_text(page, "[data-ind='SMA 3'] b", "9.000")
    legend = {k: text(page, f"[data-ind='{k}'] b") for k in ("SMA 2", "SMA 3")}
    want_legend = {"SMA 2": "4.000", "SMA 3": "9.000"}
    check("9A: latest completed NVDA candle shows SMA 2 = 4 and SMA 3 = 9", legend == want_legend, want_legend, legend)
    vals = api(page, "GET", "/api/indicators/values?symbol=NVDA&timeframe=1m")["body"]
    got = [(c["start_ms"], c["side"], c["short"], c["long"]) for c in vals["crossovers"]]
    want = [(1794236640000, "up", "16", "13"), (1794236760000, "down", "4", "9")]
    check("9A: two crossovers drawn: up at 10:04 ET (16 > 13), down at 10:06 ET (4 < 9)", got == want, want, got)
    warm = [v["value"] for v in vals["sma_long"][:3]]
    check("9A: warm-up gaps until 3 completed candles exist", warm == [None, None, "10"], [None, None, "10"], warm)
    page.screenshot(path=str(out_dir / "05-sma-crossover-nvda.png"))

    # ---- 9B: "Range 2" and "Range 3" on MSFT (high, low) = (12, 9), (15, 10), (13, 11)
    page.select_option("select[aria-label='Instrument']", "MSFT")
    page.wait_for_selector(".overlay", state="detached", timeout=15000)
    for name, window in (("Range 2", "2"), ("Range 3", "3")):
        page.select_option("select[aria-label='Indicator type']", "range")
        page.fill("input[aria-label='Indicator name']", name)
        page.fill("input[aria-label='Indicator window']", window)
        page.locator("form.add button[type=submit]").click()
        page.wait_for_selector(f".chip-ind:has-text('{name}')")
    wait_text(page, "[data-ind='Range 3'] b", "6.000")
    ranges = {k: text(page, f"[data-ind='{k}'] b") for k in ("Range 2", "Range 3")}
    want_r = {"Range 2": "5.000", "Range 3": "6.000"}
    check("9B: at the third candle Range 2 = 5 and Range 3 = 6", ranges == want_r, want_r, ranges)
    page.fill("input[aria-label='Indicator name']", "Range 0")
    page.fill("input[aria-label='Indicator window']", "0")
    page.locator("form.add button[type=submit]").click()
    page.wait_for_selector(".ind .err")
    err = text(page, ".ind .err")
    chips = page.locator(".chip-ind").count()
    check("9B: window 0 is explained and the valid indicators stay", "at least 1" in err and chips == 2,
          "error + 2 indicators", f"{err} | {chips} indicators")
    page.screenshot(path=str(out_dir / "06-range-indicators-msft.png"))
    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector(".chip-ind")
    page.select_option("select[aria-label='Instrument']", "MSFT")
    wait_text(page, "[data-ind='Range 2'] b", "5.000")
    stored = [r["name"] for r in sql(db, "SELECT name FROM indicator_configs ORDER BY config_id")]
    check("9B: both configurations return after a refresh (and are in SQLite)",
          stored == ["Range 2", "Range 3"] and page.locator(".chip-ind").count() == 2, ["Range 2", "Range 3"], stored)

    # ---- 9C/9D: disposable $1,000 account; known SPY prices supplied in sequence by the synthetic test feed
    aid = api(page, "POST", "/api/paper/accounts", {"name": "Course 9C", "starting_cash": "1000"})["body"]["account_id"]
    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector("select[aria-label='Paper account']")
    page.select_option("select[aria-label='Instrument']", "SPY")
    select_account(page, aid)
    wait_text(page, "[data-field='cash']", "$1,000.00")

    def trade(action, qty, price, cash):
        if qty is not None:
            page.fill("input[aria-label='Order quantity']", str(qty))
        page.locator(".paper .order button", has_text=action).first.click()
        wait_contains(page, "[data-field='order-message']", "pending")
        api(page, "POST", "/api/admin/test-observation", {"symbol": "SPY", "price": price})
        wait_text(page, "[data-field='cash']", cash)

    trade("Buy", 4, "100", "$600.00")
    shares = text(page, "[data-field='shares-SPY']")
    check("9C: buy 4 at $100 -> cash $600, 4 shares", shares == "4 sh", "4 sh", shares)
    trade("Sell", 1, "110", "$710.00")
    shares = text(page, "[data-field='shares-SPY']")
    check("9C: sell 1 at $110 -> cash $710, 3 shares", shares == "3 sh", "3 sh", shares)
    trade("Close position", None, "105", "$1,025.00")
    n = page.locator("[data-field='shares-SPY']").count()
    check("9C: close at $105 -> cash $1,025, 0 shares", n == 0, "no SPY position shown", n)
    page.fill("input[aria-label='Order quantity']", "1")
    page.locator(".paper .order button", has_text="Sell").first.click()
    wait_contains(page, "[data-field='order-message']", "rejected")
    msg = text(page, "[data-field='order-message']")
    check("9C: selling from the empty account is rejected with a reason", "exceeds the 0 shares" in msg,
          "rejected: exceeds the 0 shares", msg)
    body = {"request_id": "smoke-retry", "symbol": "SPY", "action": "sell", "quantity": 1}
    first = api(page, "POST", f"/api/paper/accounts/{aid}/orders", body)["body"]
    again = api(page, "POST", f"/api/paper/accounts/{aid}/orders", body)["body"]
    check("9C: retrying the same request returns the same order",
          first["created"] and not again["created"] and first["order"]["order_id"] == again["order"]["order_id"],
          "same order_id, created once", [first["order"]["order_id"], again["order"]["order_id"], again["created"]])
    fills = [(f["price"], f["cash_after"], f["shares_after"]) for f in
             sql(db, f"SELECT price, cash_after, shares_after FROM paper_fills WHERE account_id = {aid} ORDER BY fill_id")]
    want_f = [("100", "600", 4), ("110", "710", 3), ("105", "1025", 0)]
    check("9C: SQLite (separate process) has exactly these three fills", fills == want_f, want_f, fills)
    pnl = [(r["cash"], r["shares"], r["realized"], r["unrealized"], r["total"]) for r in
           sql(db, f"SELECT cash, shares, realized, unrealized, total FROM paper_pnl WHERE account_id = {aid} "
                   "AND event = 'fill' ORDER BY row_id")]
    want_p = [("600", 4, "0", "0", "0"), ("710", 3, "10", "30", "40"), ("1025", 0, "25", "0", "25")]
    check("9D: P&L rows after each fill (cash, shares, realized, unrealized, total)", pnl == want_p, want_p, pnl)
    ui_rows = page.locator(".paper .pnl tbody tr[data-row]").count()
    db_rows = sql(db, f"SELECT COUNT(*) AS n FROM paper_pnl WHERE account_id = {aid}")[0]["n"]
    check("9D: the P&L history table shows every SQLite row", ui_rows == db_rows, db_rows, ui_rows)
    page.locator(".paper").scroll_into_view_if_needed()
    page.screenshot(path=str(out_dir / "07-paper-account-9c-9d.png"))

    backend.stop()  # restart: the account must come back from SQLite
    backend = Backend(db, port, **backend_args).start()
    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector("select[aria-label='Paper account']")
    select_account(page, aid)
    wait_text(page, "[data-field='cash']", "$1,025.00")
    after = sql(db, f"SELECT COUNT(*) AS n FROM paper_fills WHERE account_id = {aid}")[0]["n"]
    check("9C: after a backend restart: cash $1,025 on screen and exactly three fills in SQLite", after == 3, 3, after)

    # ---- Backtest on the NVDA hand-example recording (SMA 2/3, decided at candle ends, filled at the next price)
    page.locator("button", has_text="Backtest →").click()
    page.select_option("select[aria-label='Backtest symbol']", "NVDA")
    page.wait_for_function("(document.querySelector(\"select[aria-label='Recorded period']\")?.value || '')"
                           ".startsWith('2026-11-09')")
    page.fill("input[aria-label='Backtest short SMA']", "2")
    page.fill("input[aria-label='Backtest long SMA']", "3")
    page.fill("input[aria-label='From (UTC)']", "2026-11-09T15:00")
    page.fill("input[aria-label='To (UTC)']", "2026-11-09T15:10")
    page.locator("button", has_text="Run backtest").click()
    page.wait_for_selector(".bt .cards", timeout=20000)
    saved = api(page, "GET", "/api/backtests?limit=1")["body"][0]
    sm = saved["summary"]
    shown = " ".join(text(page, ".bt .cards").split())
    equity = f"${float(sm['ending_equity']):,.2f}"
    check("backtest: the page shows the saved run (round trips, ending equity)",
          f"Round trips {sm['round_trips']}" in shown and equity in shown, {k: sm[k] for k in ("round_trips", "ending_equity")},
          shown[:240])
    run_rows = api(page, "GET", f"/api/backtests/{saved['run_id']}")["body"]
    fills = [(f["side"], f["price"]) for f in run_rows["fills"]]
    # up-cross on the 10:04 candle, decided at 10:05:00, filled at the next recorded price (10:05:30, 7); the
    # down-cross decided at 10:07:00 has no later price in the recording, so that close stays pending.
    check("backtest: buy fills at the next recorded price after the decision; the close stays pending",
          fills == [("buy", "7")] and sm["pending_at_end"] == 1, [("buy", "7"), "1 pending"], [fills, sm["pending_at_end"]])
    page.screenshot(path=str(out_dir / "08-backtest-nvda.png"))
    page.evaluate("document.querySelector('.bt .back').click()")
    return backend


# ------------------------------------------------------------------------------------------------ Part 4.3
BOT_DAY = "2026-11-09T15:"  # NVDA continues after the hand example (15:00-15:06) with SYNTHETIC test-feed prices


def nvda(page, minute: int, price: str, sec: int):
    from conftest import ms

    t = ms(f"{BOT_DAY}{minute:02d}:{sec:02d}Z")
    return api(page, "POST", "/api/admin/test-observation", {"symbol": "NVDA", "price": price, "source_time_ms": t})["body"]


def script(page, replies, reset=False):
    api(page, "POST", "/api/admin/fake-model", {"replies": replies, "reset": reset})


def decisions(page, aid):
    return api(page, "GET", f"/api/trade-decisions?symbol=NVDA&account_id={aid}&limit=50")["body"]


def wait_decisions(page, aid, n, executed=True, timeout=20.0):
    end = time.time() + timeout
    while time.time() < end:
        rows = decisions(page, aid)
        if len(rows) >= n and (not executed or rows[0].get("execution")):
            return rows
        time.sleep(0.25)
    raise TimeoutError(f"expected {n} decisions for account {aid}")


def part43_checks(page, db: Path, out_dir: Path) -> None:
    """Course prompt 14 steps 2-3 with MOCKED model replies (scripted provider) and SYNTHETIC test-feed prices."""
    api(page, "PUT", "/api/chart/sma", {"short": 2, "long": 3})
    aid = api(page, "POST", "/api/paper/accounts", {"name": "Bot $1,000", "starting_cash": "1000"})["body"]["account_id"]
    for m, p in ((7, "90"), (8, "95"), (9, "98")):
        nvda(page, m, p, 10)
    page.reload(wait_until="domcontentloaded")
    page.select_option("select[aria-label='Instrument']", "NVDA")
    page.wait_for_function("document.querySelector('.mode-badge').innerText.includes('LIVE')")
    page.wait_for_function("(a) => [...document.querySelectorAll(\"select[aria-label='Bot account'] option\")]"
                           ".some(o => o.value == String(a))", arg=aid)
    page.select_option("select[aria-label='Bot account']", str(aid))
    page.wait_for_selector("[data-action='ask-trade']:not([disabled])", timeout=15000)

    # ---- Step 2: Ask about chart -> known answers; payload at the model boundary; no order
    script(page, [{"action": "buy", "crossover": "none", "evidence": "sufficient"}, {"verdict": "accept"}], reset=True)
    fills_before = sql(db, "SELECT COUNT(*) AS n FROM paper_fills")[0]["n"]
    page.locator("[data-action='ask-trade']").click()
    wait_contains(page, "[data-field='analyst']", "BUY")
    reqs = api(page, "GET", "/api/admin/fake-model/requests")["body"]
    d = decisions(page, aid)[0]
    img = reqs[0]["images"][0] if reqs and reqs[0]["images"] else {}
    snap = reqs[0]["json"][0]["snapshot"] if reqs else {}
    check("10A: the model received a decodable chart PNG identical to the saved capture",
          img.get("decodable") is True and img.get("sha256") == d["image_sha256"], d["image_sha256"], img)
    check("10A: the request carries the matching symbol and candle time",
          (snap.get("symbol"), snap.get("candle", {}).get("start_utc")) == ("NVDA", f"{BOT_DAY}09:00Z"),
          ("NVDA", f"{BOT_DAY}09:00Z"), (snap.get("symbol"), snap.get("candle", {}).get("start_utc")))
    shown = {k: text(page, f"[data-field='{k}']") for k in ("analyst", "verdict", "eligible", "chart-answers")}
    check("10A/11: answers on screen match SQLite (BUY, accept, eligible, crossover none vs Python none)",
          "BUY" in shown["analyst"] and shown["verdict"] == "accept" and shown["eligible"] == "eligible"
          and "none vs Python none" in shown["chart-answers"], "BUY / accept / eligible", shown)
    stored = sql(db, f"SELECT proposal, verdict, eligible FROM trade_decisions WHERE decision_id = {d['decision_id']}")[0]
    fills_after = sql(db, "SELECT COUNT(*) AS n FROM paper_fills")[0]["n"]
    check("10A: SQLite row = screen, and a chart question places no order",
          stored == {"proposal": "buy", "verdict": "accept", "eligible": 1} and fills_after == fills_before,
          {"row": "buy/accept/1", "fills": fills_before}, {"row": stored, "fills": fills_after})
    page.screenshot(path=str(out_dir / "09-ask-about-chart.png"))
    script(page, [{"fail": "provider_error"}])
    page.locator("[data-action='ask-trade']").click()
    wait_contains(page, "[data-field='analyst']", "provider_error")
    check("10: a provider failure shows its own status and is not eligible",
          text(page, "[data-field='eligible']") == "not eligible", "provider_error, not eligible",
          text(page, "[data-field='analyst']")[:120])

    # ---- Step 3: paper automation: $1,000, buy 4 @ 100, sell 1 @ 110, veto, close 3 @ 105, duplicate, Stop
    page.fill("input[aria-label='Bot buy quantity']", "4")
    page.fill("input[aria-label='Bot sell quantity']", "1")
    page.locator("[data-action='bot-start']").click()
    wait_contains(page, "[data-field='bot-state']", "Automation ON for NVDA")
    n = len(decisions(page, aid))
    ok = {"crossover": "none", "evidence": "sufficient"}

    def candle(minute, close, replies):
        nonlocal n
        script(page, replies)
        nvda(page, minute, close, 10)
        n += 1
        return wait_decisions(page, aid, n)[0]

    buy = candle(10, "99", [{"action": "buy", **ok}, {"verdict": "accept"}])
    f1 = nvda(page, 10, "100", 50)["fills"]
    dup_obs = nvda(page, 10, "100", 50)["fills"]  # the same market event delivered twice
    again = api(page, "POST", f"/api/trade-bots/{aid}/apply", {"decision_id": buy["decision_id"]})["body"]
    check("12: approved buy fills 4 @ 100; a duplicate event and re-applying the decision add no fill",
          [(f["quantity"], f["price"]) for f in f1] == [(4, "100")] and dup_obs == []
          and again["execution_result"]["duplicate"] is True, "one fill",
          [f1, dup_obs, again["execution_result"]["reason"]])
    candle(11, "110", [{"action": "sell", **ok}, {"verdict": "accept"}])
    f2 = nvda(page, 11, "110", 50)["fills"]
    veto = candle(12, "106", [{"action": "close", **ok}, {"verdict": "reject_unsupported_signal"}])
    f_veto = nvda(page, 12, "107", 50)["fills"]
    check("11/12: the vetoed close is skipped and adds no fill",
          veto["execution"]["outcome"] == "skipped" and f_veto == [], "skipped, no fill",
          [veto["execution"]["reason"], f_veto])
    # closes 110, 107, 104: SMA 2 drops below SMA 3 at 10:13, so the scripted chart reading is a down-cross
    candle(13, "104", [{"action": "close", "crossover": "down", "evidence": "sufficient"}, {"verdict": "accept"}])
    f3 = nvda(page, 13, "105", 50)["fills"]
    check("12: sell 1 @ 110 then close 3 @ 105",
          [(f["quantity"], f["price"]) for f in f2 + f3] == [(1, "110"), (3, "105")], [(1, "110"), (3, "105")],
          [(f["quantity"], f["price"]) for f in f2 + f3])
    wait_text(page, "[data-field='cash']", "$1,025.00")
    pos = sql(db, f"SELECT shares, realized FROM paper_positions WHERE account_id = {aid} AND symbol = 'NVDA'")[0]
    acct = sql(db, f"SELECT cash FROM paper_accounts WHERE account_id = {aid}")[0]
    nf = sql(db, f"SELECT COUNT(*) AS n FROM paper_fills WHERE account_id = {aid}")[0]["n"]
    view = api(page, "GET", f"/api/paper/accounts/{aid}")["body"]["positions"][0]
    check("14: $1,025 cash, 0 shares, $25 realized, $0 unrealized on screen and in SQLite; 3 fills",
          acct["cash"] == "1025" and pos == {"shares": 0, "realized": "25"} and view["unrealized"] == "0" and nf == 3,
          "1025 / 0 / 25 / 0 / 3", [acct["cash"], pos, view["unrealized"], nf])
    links = sql(db, f"SELECT COUNT(*) AS n FROM trade_executions WHERE account_id = {aid} AND fill_id IS NOT NULL")[0]["n"]
    check("12: every fill is linked to its decision ID in SQLite", links == 3, 3, links)
    page.locator(f"tr[data-decision='{buy['decision_id']}']").click()
    wait_contains(page, "[data-field='execution']", "filled 4 @ 100")
    page.screenshot(path=str(out_dir / "10-bot-trail.png"))
    page.locator("[data-action='bot-stop']").click()
    wait_contains(page, "[data-field='bot-state']", "Automation off")
    orders_before = sql(db, f"SELECT COUNT(*) AS n FROM paper_orders WHERE account_id = {aid}")[0]["n"]
    script(page, [{"action": "buy", **ok}, {"verdict": "accept"}])
    nvda(page, 14, "120", 10)
    time.sleep(4)
    orders_after = sql(db, f"SELECT COUNT(*) AS n FROM paper_orders WHERE account_id = {aid}")[0]["n"]
    check("12: after Stop a new completed candle places no order", orders_after == orders_before, orders_before,
          orders_after)
    page.screenshot(path=str(out_dir / "11-bot-stopped.png"))


def run(args) -> int:
    from playwright.sync_api import sync_playwright

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_dir = ROOT / "docs" / "evidence" / "smoke" / stamp
    out_dir.mkdir(parents=True, exist_ok=True)
    ensure_frontend_built()
    tmp = Path(tempfile.mkdtemp(prefix="lmw-smoke-"))
    db = tmp / "smoke.sqlite3"
    rec = FixtureRecorder(db)
    for t, p, v, r, kw in SCRIPT:
        rec.send(t, p, v, recv=r, **kw)
    rec.close()
    seed_part42(db)
    port = free_port()
    backend_args = dict(live=False, symbols=SYMBOLS, log_path=out_dir / "backend.log", extra_env={"LMW_TEST_FEED": "1", "LMW_FAKE_MODEL": "1"})
    backend = Backend(db, port, **backend_args).start()
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel=None if args.browser == "chromium" else args.browser,
                                         headless=not args.headed)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.goto(backend.base + "/", wait_until="domcontentloaded")
            page.wait_for_selector(".mode-badge")
            page.wait_for_function("document.querySelector('.chip-state') !== null")
            upstream = page.locator(".chip").first.inner_text()
            check("header shows upstream state for a replay-only backend", "Live off" in upstream, "Live off", upstream)

            # Course prompt 4: synthetic CSV, inspect 14:31 UTC (09:31 ET): close 101, volume 850.
            page.select_option("select[aria-label='Instrument']", "SAMPLE")
            page.wait_for_function("document.querySelector('.mode-badge').innerText.includes('SYNTHETIC')")
            page.wait_for_selector(".selected-table td[data-field='close']")
            page.focus(".chart-host")
            page.keyboard.press("End")
            page.keyboard.press("ArrowLeft")
            page.wait_for_function("document.querySelector('.selected-table caption').innerText.startsWith('Pinned')")
            close = text(page, ".selected-table td[data-field='close']")
            vol = text(page, ".selected-table td[data-field='volume']")
            check("CSV 09:31 ET candle close (prompt 4)", close == "101.00", "101.00", close)
            check("CSV 09:31 ET candle volume (prompt 4)", vol == "850", "850", vol)
            page.screenshot(path=str(out_dir / "01-csv-sample-0931.png"))

            # Recorded (synthetic) AAPL session: inspect the 10:01 ET candle that received a late row.
            page.select_option("select[aria-label='Instrument']", "AAPL")
            page.wait_for_function("document.querySelector('.mode-badge').innerText.includes('LIVE')")
            page.wait_for_selector(".overlay", state="detached", timeout=15000)
            page.focus(".chart-host")
            page.keyboard.press("End")
            page.keyboard.press("ArrowLeft")
            page.wait_for_selector(".inspector [data-field='high']", timeout=15000)
            high = text(page, ".inspector [data-field='high']")
            ivol = text(page, ".inspector [data-field='volume']")
            late_row = page.locator(".inspector tr[data-obs='7']").inner_text()
            check("inspector high includes the late arrival", high == "104.50", "104.50", high)
            check("inspector volume reallocated after the late arrival", ivol == "15", "15", ivol)
            check("late observation listed and flagged", "late" in late_row, "row #7 tagged late", late_row)
            db_candle = json.loads(cli("candle", "AAPL", "2026-11-09T15:01:00Z", db_path=db))
            check("SQLite recomputation matches the screen",
                  (db_candle["high"], db_candle["volume"]) == (104.5, 15), (104.5, 15),
                  (db_candle["high"], db_candle["volume"]))
            page.screenshot(path=str(out_dir / "02-inspector-late-arrival.png"))

            page.locator(".inspector tr[data-obs='7'] button").first.click()
            page.wait_for_selector("dialog.evidence td[data-field='arrived_late']")
            shown = {k: text(page, f"dialog.evidence td[data-field='{k}']").split(" ")[0]
                     for k in ("obs_id", "arrived_late", "late_by_ms", "classification", "receipt_time_us")}
            row = json.loads(cli("show-obs", "7", db_path=db))
            stored = {k: str(row[k]) for k in shown}
            check("evidence dialog shows the stored SQLite row", shown == stored, stored, shown)
            page.screenshot(path=str(out_dir / "03-sqlite-row-obs7.png"))
            page.keyboard.press("Escape")

            page.get_by_role("button", name="Replay this interval").click()
            page.wait_for_function("document.querySelector('.mode-badge').innerText.includes('REPLAY')")
            page.wait_for_selector(".replay-clock")
            time.sleep(1.5)
            clock = text(page, ".replay-clock")
            check("replay starts with REPLAY label and a replay clock", "arrivals" in clock, "replay clock shown", clock)
            page.screenshot(path=str(out_dir / "04-replay.png"))
            page.get_by_role("button", name="Return to live").click()
            page.wait_for_function("document.querySelector('.mode-badge').innerText.includes('LIVE')")
            check("return to live", True, "LIVE", text(page, ".mode-badge"))
            backend = part42_checks(page, backend, db, port, backend_args, out_dir)
            part43_checks(page, db, out_dir)
            browser.close()
    except Exception as exc:
        check("smoke test ran to completion", False, "no exception", f"{type(exc).__name__}: {exc}")
        traceback.print_exc()
    finally:
        backend.stop()
    failed = [c for c in CHECKS if c["result"] == "FAIL"]
    report = {"ran_at_utc": stamp, "browser": args.browser, "database": "disposable synthetic fixture (deleted with temp dir)",
              "checks": CHECKS, "passed": len(CHECKS) - len(failed), "failed": len(failed)}
    (out_dir / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\n{len(CHECKS) - len(failed)} passed, {len(failed)} failed. Report: {out_dir / 'report.json'}")
    return 1 if failed else 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--browser", default="msedge", choices=["msedge", "chrome", "chromium"])
    utf8_output()
    raise SystemExit(run(ap.parse_args()))
