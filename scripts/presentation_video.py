"""Final presentation (Assignment 4.4) backing video: ~4 minutes of the LIVE workstation with on-screen cue cards.

  <project venv python> scripts/presentation_video.py [--url http://127.0.0.1:5173] [--symbol BTC-USD] [--account 2]

The student narrates over it (docs/presentation/speaker-script.md has the timed script). Cue cards follow the
presentation brief: (1) trace chart + indicators -> AI-assisted decision -> simulated trade or hold -> account outcome;
(2) chatbot, vision, live audio, a backtest result; (3) a design decision, a verification result, and what is mocked,
unavailable or unfinished. Everything on screen is live (Yahoo data, OpenAI calls); the account is SIMULATED; the voice
question is SYNTHESIZED speech played as the microphone (the recording has no sound track; the answer is shown as the
live transcript). Writes docs/evidence/presentation-video-<UTC stamp>/.

Transitions are made in the page while recording (no editor needed): a title curtain covers page loading, cue cards
fade and slide in, section changes dip to dark, a glowing outline marks what to look at, the backtest form is filled
under the curtain, closing slides cross-fade over a steady dim background, and the video ends with a fade to black.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from part42_video import api, srt  # noqa: E402
from services import ROOT, utf8_output  # noqa: E402

WAV = ROOT / "docs" / "evidence" / "voice" / "questions.wav"

# Installed before every document: a dark curtain (with the title) covers the page from its first frame.
CURTAIN_INIT = """(() => {
  const add = () => {
    if (document.getElementById('__curtain')) return;
    const c = document.createElement('div'); c.id = '__curtain';
    c.style.cssText = 'position:fixed;inset:0;z-index:10000;background:#07080c;opacity:1;transition:opacity .45s ease;' +
      'display:flex;align-items:center;justify-content:center;pointer-events:none;font-family:Segoe UI,system-ui,sans-serif';
    c.innerHTML = '<div id="__ctitle" style="text-align:center;color:#f2f4f7;transition:opacity .45s ease">' +
      '<div style="font-size:15px;letter-spacing:.14em;text-transform:uppercase;color:#a99cf7;font-weight:700">IST 402 · Assignment 4</div>' +
      '<div style="font-size:38px;font-weight:700;margin-top:8px">Live Market Workstation</div>' +
      '<div style="font-size:17px;color:#aab;margin-top:8px">AI-assisted trading on live data · simulated account</div></div>';
    (document.body || document.documentElement).appendChild(c);
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', add); else add();
  add();
})()"""

STYLE_JS = """() => {
  if (document.getElementById('__cue_style')) return;
  const s = document.createElement('style'); s.id = '__cue_style';
  s.textContent = `
    #__cue { transition: opacity .35s ease, transform .35s ease; }
    #__cue.hide { opacity: 0; }
    #__cue.card.hide { transform: translateY(14px); }
    #__cue.slide.hide { transform: translate(-50%, calc(-50% + 14px)); }
    #__dim { transition: opacity .45s ease; }
    .__spot { outline: 3px solid #8a7bf0 !important; outline-offset: 4px; border-radius: 6px;
      box-shadow: 0 0 0 9999px rgba(5,6,9,.28), 0 0 26px 6px rgba(138,123,240,.55) !important;
      transition: outline-color .3s ease, box-shadow .3s ease; position: relative; z-index: 5; }
    html { scroll-behavior: smooth; }`;
  document.head.appendChild(s);
}"""

CARD_JS = """async ([kicker, title, bullets, slide]) => {
  const wait = (ms) => new Promise(r => setTimeout(r, ms));
  let el = document.getElementById('__cue');
  if (el) { el.classList.add('hide'); await wait(330) }
  else { el = document.createElement('div'); el.id = '__cue'; el.classList.add('hide'); document.body.appendChild(el) }
  const base = 'position:fixed;z-index:9999;pointer-events:none;color:#f2f4f7;font-family:Segoe UI,system-ui,sans-serif;' +
    'background:rgba(12,14,20,.94);border:1px solid rgba(138,123,240,.75);box-shadow:0 10px 40px rgba(0,0,0,.6);border-radius:12px;';
  el.className = (slide ? 'slide' : 'card') + ' hide';
  el.style.cssText = base + (slide ? 'left:50%;top:50%;transform:translate(-50%,-50%);width:860px;padding:30px 38px;'
                                   : 'right:18px;bottom:18px;width:540px;padding:14px 18px;');
  const size = slide ? [15, 30, 19] : [11, 18, 14];
  el.innerHTML = `<div style="font-size:${size[0]}px;letter-spacing:.12em;text-transform:uppercase;color:#a99cf7;font-weight:700">${kicker}</div>` +
    `<div style="font-size:${size[1]}px;font-weight:700;margin:4px 0 8px">${title}</div>` +
    `<ul style="margin:0;padding-left:20px;font-size:${size[2]}px;line-height:1.45">${bullets.map(b => `<li>${b}</li>`).join('')}</ul>`;
  let dim = document.getElementById('__dim');
  if (slide) {
    if (!dim) { dim = document.createElement('div'); dim.id = '__dim';
      dim.style.cssText = 'position:fixed;inset:0;z-index:9998;background:rgba(5,6,9,.74);pointer-events:none;opacity:0';
      document.body.appendChild(dim); await wait(20) }
    dim.style.opacity = '1';
  } else if (dim) { dim.style.opacity = '0' }
  await wait(30);
  el.classList.remove('hide');
}"""


class Cues:
    def __init__(self):
        self.t0 = time.monotonic()
        self.items: list[dict] = []

    def show(self, page, kicker: str, title: str, bullets: list[str], slide: bool = False) -> None:
        now = time.monotonic() - self.t0
        if self.items:
            self.items[-1]["end"] = now
        self.items.append({"start": now, "end": None, "text": f"{kicker} · {title}: " + " / ".join(bullets),
                           "title": title, "bullets": bullets})
        page.evaluate(CARD_JS, [kicker, title, bullets, slide])

    def finish(self) -> None:
        if self.items:
            self.items[-1]["end"] = time.monotonic() - self.t0


def curtain(page, opacity: float, title: bool = False) -> None:
    page.evaluate("""([o, t]) => { const c = document.getElementById('__curtain'); if (!c) return;
        c.style.opacity = String(o); const tt = document.getElementById('__ctitle'); if (tt) tt.style.opacity = t ? '1' : '0' }""",
                  [opacity, title])
    time.sleep(0.5)


def dip(page, action) -> None:
    """Dip to dark, do the change (scroll / open a view), fade back in."""
    curtain(page, 0.92)
    action()
    time.sleep(0.4)
    curtain(page, 0)


def spot(page, selector: str | None) -> None:
    """Glowing outline on the thing to look at (only one at a time)."""
    page.evaluate("""(s) => { document.querySelectorAll('.__spot').forEach(e => e.classList.remove('__spot'));
        if (s) document.querySelector(s)?.classList.add('__spot') }""", selector)


def scroll_now(page, selector: str) -> None:
    page.evaluate("(s) => document.querySelector(s)?.scrollIntoView({behavior: 'instant', block: 'start'})", selector)


def glide(page, selector: str, block: str = "center") -> None:
    page.evaluate("([s, b]) => document.querySelector(s)?.scrollIntoView({behavior: 'smooth', block: b})", [selector, block])
    time.sleep(1.1)


def run(args) -> int:
    from playwright.sync_api import sync_playwright

    utf8_output()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = ROOT / "docs" / "evidence" / f"presentation-video-{stamp}"
    raw = out / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    cues = Cues()
    notes: dict = {"url": args.url, "symbol": args.symbol, "account_id": args.account}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=args.browser, args=[
            "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
            f"--use-file-for-fake-audio-capture={WAV}", "--autoplay-policy=no-user-gesture-required"])
        ctx = browser.new_context(viewport={"width": 1440, "height": 810}, permissions=["microphone"],
                                  record_video_dir=str(raw), record_video_size={"width": 1440, "height": 810})
        ctx.add_init_script(CURTAIN_INIT)
        page = ctx.new_page()
        page.set_default_timeout(30000)
        page.set_content("<html><body style='margin:0;background:#07080c'></body></html>")
        page.evaluate(CURTAIN_INIT)
        cues.t0 = time.monotonic()
        # set-up happens under the title curtain (no blank or loading frames on camera)
        page.goto(args.url + "/", wait_until="domcontentloaded")
        page.evaluate(STYLE_JS)
        curtain(page, 1, title=True)
        page.wait_for_selector("select[aria-label='Bot account']", timeout=60000)
        api(page, "PUT", f"/api/trade-bots/{args.account}", {"enabled": False, "symbol": args.symbol,
                                                              "buy_quantity": 1, "sell_quantity": 1})
        page.select_option("select[aria-label='Instrument']", args.symbol)
        page.wait_for_function("(a) => [...document.querySelectorAll(\"select[aria-label='Bot account'] option\")]"
                               ".some(o => o.value == String(a))", arg=args.account)
        page.select_option("select[aria-label='Bot account']", str(args.account))
        page.wait_for_selector("[data-ind='SMA 5']", timeout=60000)
        page.evaluate("""() => { const b = [...document.querySelectorAll('button')].find(x => x.textContent.includes('Hide panels'));
            if (b) b.click() }""")
        time.sleep(1.5)

        # ---------------------------------------------------------------- 0. title (dissolve from curtain)
        cues.show(page, "Assignment 4 · Live Market Workstation", "From live market data to a checked AI trade", [
            "Yahoo Finance stream → SQLite (every arrival kept) → 1-minute candles",
            "Python indicators (SMA 5 / SMA 20) → AI decision → Python checks",
            "Simulated paper account · chat · chart vision · live voice",
            "Everything you see is live; the money is simulated"], slide=True)
        curtain(page, 0)
        time.sleep(12)

        # ---------------------------------------------------------------- 1. trace one example
        cues.show(page, "1 · Trace an example", "Chart and indicators", [
            f"LIVE {args.symbol}, 1-minute candles built from recorded Yahoo prices",
            "SMA 5 (orange) and SMA 20 (blue) computed in Python from COMPLETED candles only",
            "A forming candle is never an input · ▲/▼ mark confirmed crossovers"])
        spot(page, ".chart-panel")
        time.sleep(12)
        spot(page, None)
        dip(page, lambda: scroll_now(page, "#sec-bot"))
        spot(page, "[data-action='ask-trade']")
        time.sleep(1.2)
        page.locator("[data-action='ask-trade']").click()
        cues.show(page, "1 · Trace an example", "Ask about chart → AI-assisted decision", [
            "Backend freezes a SNAPSHOT first: candle, SMAs, crossover, cash, position",
            "Chart PNG through that candle + snapshot → ANALYST (OpenAI Decisions API)",
            "A separate REVIEWER gets the same facts + the analyst's answer"])
        page.wait_for_function("!document.querySelector('[data-action=ask-trade]').innerText.includes('Asking')",
                               timeout=90000)
        spot(page, "[data-field='trail'] .steps")
        time.sleep(9)
        glide(page, "[data-field='trail'] .checks")
        spot(page, "[data-field='trail'] .checks")
        cues.show(page, "1 · Trace an example", "Python checks decide, not the model", [
            "Buy needs short SMA above long AND enough cash · sell / close / hold need shares",
            "The model's chart reading must match Python's crossover and be 'sufficient'",
            "A question alone never trades · every request is saved in SQLite"])
        time.sleep(12)

        # automation: one completed candle, live
        spot(page, None)
        dip(page, lambda: scroll_now(page, "#sec-bot"))
        spot(page, ".bot .controls")
        page.locator("[data-action='bot-start']").click()
        cues.show(page, "1 · Trace an example", "Automation: one reviewed decision per completed candle", [
            "SMA crossover sets the regime: no new buy unless SMA 5 > SMA 20",
            "The AI decides whether to act now and when to exit; reviewer + Python can only BLOCK",
            "Rechecked right before the order: still on, age, duplicates, cash, shares"])
        page.wait_for_function("(document.querySelector('[data-field=bot-cycle]')?.innerText || '').includes('→')",
                               timeout=100000)
        notes["bot_cycle"] = page.evaluate("document.querySelector('[data-field=bot-cycle]').innerText")
        page.locator("[data-action='bot-stop']").click()
        glide(page, "[data-field='trail']", "start")
        spot(page, "[data-field='trail']")
        cues.show(page, "1 · Trace an example", f"Result: {notes['bot_cycle']}", [
            "Trail: snapshot → chart the model saw → analyst → reviewer → checks → action",
            "Buy / sell / close become a simulated order that fills at the NEXT observed price",
            "Hold / wait place no order; a blocked decision is skipped with its reason"])
        time.sleep(12)
        spot(page, None)
        dip(page, lambda: scroll_now(page, "#sec-paper"))
        spot(page, ".paper .summary")
        cues.show(page, "1 · Trace an example", "Account outcome", [
            "Cash, position, realized and unrealized P&L, every order and fill",
            "Fill + cash + position + P&L row written in ONE SQLite transaction",
            "Each fill is linked to the AI decision that caused it"])
        time.sleep(12)

        # ---------------------------------------------------------------- 2. chatbot, vision, voice, backtest
        spot(page, None)
        dip(page, lambda: scroll_now(page, "#sec-bot"))
        spot(page, ".chat")
        cues.show(page, "2 · Chatbot", "Grounded in the workstation's own records", [
            "OpenAI Responses (gpt-5.6-terra) with a READ-ONLY tool over SQLite",
            "Answers from the paper account and the bot's recorded decisions, quoting IDs and numbers"])
        page.fill("#chat-input", "What did the AI bot just decide, and what is in the bot's paper account?")
        page.keyboard.press("Enter")
        page.wait_for_function("document.querySelectorAll('.chat .msg.assistant:not(.pending)').length > 0", timeout=60000)
        time.sleep(9)
        glide(page, "[data-field='trail-image']")
        spot(page, ".trail .shot")
        cues.show(page, "2 · Vision", "The model reads the chart image", [
            "Chart PNG through the cutoff candle: SMA lines on, later prices removed",
            "It answers: crossover up / down / none / unreadable, and is the evidence sufficient?",
            "Its visual claim is compared with Python's calculation before anything can trade"])
        time.sleep(11)
        glide(page, "#sec-bot", "start")
        spot(page, ".bot .voice")
        cues.show(page, "2 · Live audio", "Two-way voice about the selected decision", [
            "GPT-Live over WebRTC; the backend gives it the decision record from SQLite (read-only)",
            "Question here is SYNTHESIZED speech played as the microphone; the answer appears as a live transcript"])
        if page.locator("[data-action='voice-start']").is_disabled():  # make sure a decision is selected
            page.locator("tr[data-decision]").first.click()
            page.wait_for_selector("[data-action='voice-start']:not([disabled])", timeout=10000)
        page.locator("[data-action='voice-start']").click(timeout=10000)
        page.wait_for_function("(document.querySelector('.transcript')?.innerText || '').includes('Voice:')", timeout=45000)
        time.sleep(9)
        page.locator("[data-action='voice-end']").click()
        notes["voice_transcript"] = page.evaluate("document.querySelector('.transcript')?.innerText || ''")
        time.sleep(1.5)
        spot(page, None)

        # backtest: the form is filled and run under the curtain, then the results and the card appear together
        curtain(page, 0.96)
        page.locator("button", has_text="Backtest →").first.click()
        page.select_option("select[aria-label='Backtest symbol']", "AAPL")
        page.wait_for_function("(document.querySelector(\"select[aria-label='Recorded period']\")?.value || '').length > 0")
        page.select_option("select[aria-label='Recorded period']", args.backtest_date)
        page.fill("input[aria-label='Backtest short SMA']", "5")
        page.fill("input[aria-label='Backtest long SMA']", "20")
        page.locator("button", has_text="Run backtest").click()
        page.wait_for_selector(".bt .cards", timeout=60000)
        notes["backtest_cards"] = " ".join(page.locator(".bt .cards").inner_text().split())
        spot(page, ".bt .cards")
        cues.show(page, "2 · Backtest", f"SMA 5/20 on recorded AAPL, {args.backtest_date}", [
            "Arrivals replayed in their original order; each candle decided at its END with only data received by then",
            "One round trip: about +$7.60 (+0.08 %) vs buy-and-hold +0.23 %",
            "Shows the rule ran point-in-time on real prices; does NOT show an edge (one day, no fees)"])
        curtain(page, 0)
        time.sleep(9)
        spot(page, None)
        page.mouse.wheel(0, 320)
        time.sleep(7)

        # ---------------------------------------------------------------- 3. design, verification, honesty
        cues.show(page, "3 · Design decision", "Models propose — the application decides", [
            "Snapshot frozen BEFORE any model call; analyst and reviewer see the same facts and image",
            "Deterministic Python rules after both calls; a model reply can never bypass cash / position / signal",
            "One execution engine for manual orders, the bot and the backtest; each step exactly once"], slide=True)
        time.sleep(15)
        cues.show(page, "3 · Verification", "What was checked", [
            "140 backend tests · 38-check browser SmokeTest (screen compared with SQLite) · GitHub Actions on every push",
            "Course example: buy 4 @ 100 → sell 1 @ 110 → close 3 @ 105 = $1,025, $25 realized",
            "Live: approved BUY filled 1 BTC @ $60,062.50; reviewer vetoed buys without enough cash"], slide=True)
        time.sleep(15)
        cues.show(page, "3 · Mocked, unavailable, unfinished", "Being honest about the limits", [
            "MOCKED: tests and CI use a scripted model and synthetic prices (no keys, deterministic)",
            "UNAVAILABLE: Anthropic had no credit → chat moved to OpenAI · demo uses BTC-USD because it trades 24/7",
            "UNFINISHED: no fees/slippage; vision often says 'insufficient'; automation needs the page open"], slide=True)
        time.sleep(14)
        curtain(page, 1)  # fade to black
        time.sleep(1.0)
        cues.finish()
        notes["duration_s"] = round(cues.items[-1]["end"], 1)
        page.evaluate("document.querySelector('.bt .back')?.click()")
        video = page.video.path()
        ctx.close()
        browser.close()
    shutil.move(video, out / "presentation-demo.webm")
    shutil.rmtree(raw, ignore_errors=True)
    (out / "cues.srt").write_text(srt(cues.items), encoding="utf-8")
    notes["cues"] = cues.items
    (out / "video.json").write_text(json.dumps(notes, indent=2, default=str), encoding="utf-8")
    print(f"video: {out / 'presentation-demo.webm'} ({notes['duration_s']} s)")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:5173")
    ap.add_argument("--symbol", default="BTC-USD")
    ap.add_argument("--account", type=int, default=2)
    ap.add_argument("--backtest-date", default="2026-11-19")
    ap.add_argument("--browser", default="msedge")
    sys.exit(run(ap.parse_args()))
