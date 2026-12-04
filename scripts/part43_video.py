"""Part 4.3 demonstration video (30-60 s, real time, captions drawn in the page while recording).

  <project venv python> scripts/part43_video.py [--url http://127.0.0.1:5173] [--symbol BTC-USD] [--account 2]

Needs the workstation running (scripts/dev.py) with live Yahoo data and OPENAI_API_KEY. Everything is LIVE: Yahoo
prices, the OpenAI Decisions API (analyst + reviewer, chart PNG), the OpenAI Responses chat model and a GPT-Live voice
session. The paper account is SIMULATED. The voice question is SYNTHESIZED speech (docs/evidence/voice/questions.wav,
made by scripts/make_voice_questions.py) fed to Edge as its microphone; the recording has no sound track, so the
spoken answer is shown as the live transcript. Writes docs/evidence/part43-video-<UTC stamp>/.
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
from part42_video import CAPTION_JS, Recorder, api, srt  # noqa: E402
from services import ROOT, utf8_output  # noqa: E402

WAV = ROOT / "docs" / "evidence" / "voice" / "questions.wav"


def hide_side(page) -> None:
    """More room: collapse the bottom panels (display only); the chat column stays for the chat segment."""
    page.evaluate("""() => { const b = [...document.querySelectorAll('button')].find(x => x.textContent.includes('Hide panels'));
        if (b) b.click() }""")


def run(args) -> int:
    from playwright.sync_api import sync_playwright

    utf8_output()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = ROOT / "docs" / "evidence" / f"part43-video-{stamp}"
    raw = out / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    rec = Recorder()
    notes = {"url": args.url, "symbol": args.symbol, "account_id": args.account, "segments": []}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=args.browser, args=[
            "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
            f"--use-file-for-fake-audio-capture={WAV}", "--autoplay-policy=no-user-gesture-required"])
        # Playwright records from page creation: wait first so the page loads ~8 s before a minute boundary and
        # the automation's first completed candle arrives on camera (no idle pre-roll in the file).
        while not 44 <= datetime.now(timezone.utc).second <= 47:
            time.sleep(0.2)
        ctx = browser.new_context(viewport={"width": 1280, "height": 720}, permissions=["microphone"],
                                  record_video_dir=str(raw), record_video_size={"width": 1280, "height": 720})
        page = ctx.new_page()
        rec.t0 = time.monotonic()
        page.goto(args.url + "/", wait_until="domcontentloaded")
        page.wait_for_selector("select[aria-label='Bot account']", timeout=60000)
        api(page, "PUT", f"/api/trade-bots/{args.account}", {"enabled": False, "symbol": args.symbol,
                                                              "buy_quantity": 1, "sell_quantity": 1})
        page.select_option("select[aria-label='Instrument']", args.symbol)
        page.wait_for_function("(a) => [...document.querySelectorAll(\"select[aria-label='Bot account'] option\")]"
                               ".some(o => o.value == String(a))", arg=args.account)
        page.select_option("select[aria-label='Bot account']", str(args.account))
        page.wait_for_selector(f"[data-ind='SMA 5']", timeout=60000)
        hide_side(page)
        rec.caption(page, f"Part 4.3 · LIVE {args.symbol} from Yahoo Finance. SMA 5 / SMA 20 come from Python on completed "
                          "1-minute candles. The AI bot trades a SIMULATED paper account only.")
        time.sleep(3)
        page.locator(".bot").scroll_into_view_if_needed()
        page.locator("[data-action='bot-start']").click()
        rec.caption(page, "Start paper automation: each newly completed candle → frozen snapshot + chart PNG → analyst and "
                          "reviewer (OpenAI Decisions API, live) → Python checks → paper order or skip.")
        page.wait_for_function("(document.querySelector('[data-field=bot-cycle]')?.innerText || '').includes('→')",
                               timeout=90000)
        page.locator("[data-field='trail']").scroll_into_view_if_needed()
        d = page.evaluate("document.querySelector('[data-field=bot-cycle]').innerText")
        rec.caption(page, f"Decision trail: snapshot facts, the chart the model saw, its proposal, the reviewer's verdict, every "
                          f"Python check and the action taken or skipped ({d}).")
        time.sleep(6)
        page.locator("[data-action='bot-stop']").click()
        # chat grounded in SQLite (paper account + bot decisions)
        rec.caption(page, "Chat (OpenAI Responses, live) answers from the workstation's own records via a read-only tool.")
        page.fill("#chat-input", "What did the AI bot just decide, and what is in the bot's paper account?")
        page.keyboard.press("Enter")
        page.wait_for_function("document.querySelectorAll('.chat .msg.assistant:not(.pending)').length > 0", timeout=60000)
        time.sleep(6)
        # voice: GPT-Live over WebRTC about the selected decision
        rec.caption(page, "Voice (GPT-Live, live WebRTC) about this decision. The question is SYNTHESIZED speech played as "
                          "the microphone; the spoken answer appears as its live transcript.")
        page.locator("[data-field='trail']").scroll_into_view_if_needed()
        page.locator("[data-action='voice-start']").click()
        page.wait_for_function("(document.querySelector('.transcript')?.innerText || '').includes('Voice:')", timeout=40000)
        time.sleep(7)
        page.locator("[data-action='voice-end']").click()
        time.sleep(2)
        rec.finish()
        notes["duration_s"] = round(rec.cues[-1]["end"], 1)
        notes["bot_cycle"] = d
        notes["transcript"] = page.evaluate("document.querySelector('.transcript')?.innerText || ''")
        notes["chat_reply"] = page.evaluate("[...document.querySelectorAll('.chat .msg.assistant')].at(-1)?.innerText || ''")
        notes["decision"] = api(page, "GET", f"/api/trade-decisions?symbol={args.symbol}&account_id={args.account}&limit=1")[0]
        notes["decision"].pop("request", None)
        video = page.video.path()
        ctx.close()
        browser.close()
    shutil.move(video, out / "part43-demo.webm")
    shutil.rmtree(raw, ignore_errors=True)
    (out / "captions.srt").write_text(srt(rec.cues), encoding="utf-8")
    notes["captions"] = rec.cues
    notes["note"] = ("Real time, no edits. LIVE: Yahoo prices, OpenAI Decisions API (analyst + reviewer with the chart PNG), "
                     "OpenAI Responses chat, GPT-Live voice. SIMULATED: the paper account. SYNTHESIZED: the voice question "
                     "audio (TTS file used as the microphone). The video has no sound track; the spoken answer is shown as "
                     "the live transcript.")
    (out / "video.json").write_text(json.dumps(notes, indent=2, default=str), encoding="utf-8")
    print(f"video: {out / 'part43-demo.webm'} ({notes['duration_s']} s)")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:5173")
    ap.add_argument("--symbol", default="BTC-USD")
    ap.add_argument("--account", type=int, default=2)
    ap.add_argument("--browser", default="msedge")
    sys.exit(run(ap.parse_args()))
