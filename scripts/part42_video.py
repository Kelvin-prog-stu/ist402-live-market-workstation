"""Part 4.2 demonstration video (30-60 s, real time, captions drawn in the page while recording).

  <project venv python> scripts/part42_video.py [--url http://127.0.0.1:5173] [--date 2026-11-19]

Needs the workstation running (scripts/dev.py) on its real database. Records, with Playwright's screen recorder:
  1. Live chart: SMA 5 and SMA 20 from Python on completed candles, crossover markers, legend values (real data).
  2. A named indicator (rolling range) added from the dashboard (removed again at the end).
  3. Paper account: the course 9C/9D buy / sell / close in a DISPOSABLE test backend whose prices are SYNTHETIC
     test data supplied by the localhost-only test feed (the real account is not touched).
  4. Backtest of the SMA 5/20 crossover on the recorded AAPL day (real data).
Writes docs/evidence/part42-video-<UTC stamp>/part42-demo.webm, captions.srt and video.json.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from services import ROOT, Backend, free_port, utf8_output  # noqa: E402
from smoke_test import seed_part42  # noqa: E402

CAPTION_JS = """(t) => { let el = document.getElementById('__demo_caption');
  if (!el) { el = document.createElement('div'); el.id = '__demo_caption';
    el.style.cssText = 'position:fixed;left:16px;right:16px;bottom:14px;z-index:9999;padding:9px 14px;border-radius:8px;' +
      'background:rgba(10,12,16,.88);color:#f2f4f7;font:600 15px/1.4 Segoe UI,system-ui,sans-serif;' +
      'border:1px solid rgba(138,123,240,.7);box-shadow:0 6px 24px rgba(0,0,0,.5);pointer-events:none';
    document.body.appendChild(el) }
  el.textContent = t }"""


class Recorder:
    def __init__(self):
        self.t0 = time.monotonic()
        self.cues = []

    def caption(self, page, text: str) -> None:
        page.evaluate(CAPTION_JS, text)
        now = time.monotonic() - self.t0
        if self.cues:
            self.cues[-1]["end"] = now
        self.cues.append({"start": now, "end": None, "text": text})

    def finish(self) -> None:
        if self.cues:
            self.cues[-1]["end"] = time.monotonic() - self.t0


def srt(cues) -> str:
    def ts(x):
        ms = int(round(x * 1000))
        return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"
    return "\n".join(f"{i}\n{ts(c['start'])} --> {ts(c['end'])}\n{c['text']}\n" for i, c in enumerate(cues, 1))


def roomy(page) -> None:
    """More room for the chart: collapse the bottom panels and close the chat column (display only)."""
    page.evaluate("""() => { const b = [...document.querySelectorAll('button')].find(x => x.textContent.includes('Hide panels'));
        if (b) b.click(); document.querySelector("button[aria-label='Close chart assistant']")?.click() }""")


def api(page, method, path, body=None):
    return page.evaluate("""async ([m, p, b]) => { const r = await fetch(p, {method: m, headers: {'Content-Type':
        'application/json'}, body: b ? JSON.stringify(b) : undefined}); return r.json() }""", [method, path, body])


def run(args) -> int:
    from playwright.sync_api import sync_playwright

    utf8_output()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = ROOT / "docs" / "evidence" / f"part42-video-{stamp}"
    raw = out / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="lmw-video-"))
    test_db = tmp / "demo.sqlite3"
    seed_part42(test_db)
    test = Backend(test_db, free_port(), live=False, symbols="AAPL,MSFT,NVDA,SPY",
                   extra_env={"LMW_TEST_FEED": "1"}).start()
    rec = Recorder()
    notes = {"url": args.url, "date": args.date, "segments": []}
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel=None if args.browser == "chromium" else args.browser)
            ctx = browser.new_context(viewport={"width": 1280, "height": 720}, record_video_dir=str(raw),
                                      record_video_size={"width": 1280, "height": 720})
            page = ctx.new_page()
            rec.t0 = time.monotonic()
            # ---- 1. live chart with SMA lines (real data)
            page.goto(args.url + "/", wait_until="domcontentloaded")
            page.wait_for_selector("[data-ind='SMA 5']", timeout=60000)
            roomy(page)
            rec.caption(page, "Part 4.2 · Live AAPL (Yahoo Finance, recorded in SQLite). SMA 5 and SMA 20 are computed in "
                              "Python from COMPLETED 1-minute candles only; ▲ / ▼ mark confirmed crossovers.")
            box = page.locator(".chart-host").bounding_box()
            for i in range(12):  # sweep the pointer: the legend shows each candle's SMA values (warm-up = none)
                page.mouse.move(box["x"] + box["width"] * (0.35 + i * 0.045), box["y"] + box["height"] * 0.4)
                time.sleep(0.4)
            page.mouse.move(box["x"] + box["width"] * 0.9, box["y"] + 40)
            rec.caption(page, "The forming candle is never an input: its SMA reads 'n/a: forming' and it cannot trigger a "
                              "crossover. Live, replay and backtest use the same calculation (checked batch vs incremental).")
            time.sleep(3)
            # ---- 2. named indicator from the dashboard
            rec.caption(page, "Indicator interface: add a named indicator from Vue (type + window, validated in Python, "
                              "saved in SQLite). Here 'Range 10' = highest high − lowest low of 10 completed candles.")
            page.select_option("select[aria-label='Indicator type']", "range")
            page.fill("input[aria-label='Indicator name']", "Range 10")
            page.fill("input[aria-label='Indicator window']", "10")
            time.sleep(1.2)
            page.locator("form.add button[type=submit]").click()
            page.wait_for_selector(".chip-ind:has-text('Range 10')")
            time.sleep(4)
            # ---- 3. paper account, disposable test backend with synthetic prices
            page.goto(test.base + "/", wait_until="domcontentloaded")
            page.wait_for_selector("select[aria-label='Paper account']")
            aid = api(page, "POST", "/api/paper/accounts", {"name": "Demo $1,000", "starting_cash": "1000"})["account_id"]
            page.reload(wait_until="domcontentloaded")
            page.select_option("select[aria-label='Instrument']", "SPY")
            page.wait_for_function("(a) => [...document.querySelectorAll(\"select[aria-label='Paper account'] option\")]"
                                   ".some(o => o.value == String(a))", arg=aid)
            page.select_option("select[aria-label='Paper account']", str(aid))
            roomy(page)
            page.locator(".paper").scroll_into_view_if_needed()
            rec.caption(page, "Paper account (DISPOSABLE test database · SYNTHETIC prices from the test feed): market "
                              "orders stay pending and fill at the NEXT observed price · zero fees · weighted average cost.")
            time.sleep(1.5)
            for action, qty, price in (("Buy", 4, "100"), ("Sell", 1, "110"), ("Close position", None, "105")):
                if qty is not None:
                    page.fill("input[aria-label='Order quantity']", str(qty))
                page.locator(".paper .order button", has_text=action).first.click()
                time.sleep(1.4)
                api(page, "POST", "/api/admin/test-observation", {"symbol": "SPY", "price": price})
                time.sleep(1.8)
            rec.caption(page, "Course example 9C/9D: buy 4 @ 100 → sell 1 @ 110 → close 3 @ 105. Cash $1,025, realized "
                              "P&L $25. Every fill, cash change and P&L row is one SQLite transaction.")
            page.locator(".paper .pnl").scroll_into_view_if_needed()
            time.sleep(5)
            # ---- 4. backtest on the recorded day (real data)
            page.goto(args.url + "/", wait_until="domcontentloaded")
            page.wait_for_selector("button:has-text('Backtest →')", timeout=60000)
            page.locator("button", has_text="Backtest →").click()
            page.wait_for_function("(d) => (document.querySelector(\"select[aria-label='Recorded period']\")?.value || '')"
                                   ".length > 0", arg=args.date)
            page.select_option("select[aria-label='Recorded period']", args.date)
            page.fill("input[aria-label='Backtest short SMA']", "5")
            page.fill("input[aria-label='Backtest long SMA']", "20")
            rec.caption(page, f"Backtest on recorded AAPL ({args.date}): arrivals replayed in order; each candle decided at its "
                              "end with only data received by then; fills at the next recorded price.")
            time.sleep(1.5)
            page.locator("button", has_text="Run backtest").click()
            page.wait_for_selector(".bt .cards", timeout=60000)
            time.sleep(4)
            rec.caption(page, "Results: trades, fills, equity, drawdown vs buy & hold. One day of 1-minute candles is far too "
                              "little to show an edge — the page states what the run establishes and what stays uncertain.")
            page.mouse.wheel(0, 380)
            time.sleep(4)
            rec.finish()
            notes["duration_s"] = round(rec.cues[-1]["end"], 1)
            video = page.video.path()
            page.evaluate("document.querySelector('.bt .back')?.click()")
            # clean up the demo indicator on the real database
            for c in api(page, "GET", "/api/indicators/configs"):
                if c["name"] == "Range 10":
                    api(page, "DELETE", f"/api/indicators/configs/{c['config_id']}")
            ctx.close()
            browser.close()
        shutil.move(video, out / "part42-demo.webm")
        shutil.rmtree(raw, ignore_errors=True)
    finally:
        test.stop()
        shutil.rmtree(tmp, ignore_errors=True)
    (out / "captions.srt").write_text(srt(rec.cues), encoding="utf-8")
    notes["captions"] = rec.cues
    notes["note"] = ("Real time, no edits. Segments 1, 2 and 4 use the real recorded database; segment 3 uses a "
                     "disposable test database with SYNTHETIC prices (course example 9C/9D). Captions are drawn in the "
                     "page during recording and repeated in captions.srt.")
    (out / "video.json").write_text(json.dumps(notes, indent=2), encoding="utf-8")
    print(f"video: {out / 'part42-demo.webm'} ({notes['duration_s']} s)")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:5173")
    ap.add_argument("--date", default="2026-11-19")
    ap.add_argument("--browser", default="msedge")
    sys.exit(run(ap.parse_args()))
