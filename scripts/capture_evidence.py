"""Live evidence capture with REAL Yahoo observations (run during the US regular session).

  <project venv python> scripts/capture_evidence.py --symbol AAPL [--db runtime/market.sqlite3]

Sequence (Part 4.1 demonstration):
  1. a live price/candle and volume update, with source, timestamps and status
  2. select a candle and identify a contributing observation
  3. its SQLite row in the dashboard, and the same row read by a separate CLI process
  4. INDUCED FAILURE TEST: interrupt upstream connectivity; backend and browser stay up
  5. the unavailable state with the last-known chart retained
  6. replay the captured interval while upstream is unavailable
  7. restart the backend with the live feed off and retrieve the recording (persistence),
     replaying the same interval twice and comparing with SQLite (course prompt 9)

Writes screenshots, a browser video and evidence.json to docs/evidence/live-<UTC stamp>/.
Every value written is read from the page, the API or SQLite; nothing is typed in.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from services import ROOT, Backend, cli, ensure_frontend_built, free_port, get_json, utf8_output  # noqa: E402

EV: dict = {"steps": [], "checks": []}


def prepare_video_encoder() -> bool:
    """Playwright records video with its own ffmpeg build. If that is not installed, reuse an ffmpeg already on
    this computer (it needs VP8 and MJPEG) through a private PLAYWRIGHT_BROWSERS_PATH next to the venv: a hard
    link, so nothing is downloaded or copied. Returns False when no encoder is available (screenshots only)."""
    import os

    import playwright

    pkg = Path(playwright.__file__).parent / "driver" / "package" / "browsers.json"
    rev = next(b["revision"] for b in json.loads(pkg.read_text())["browsers"] if b["name"] == "ffmpeg")
    exe_name = "ffmpeg-win64.exe" if os.name == "nt" else "ffmpeg-linux"
    default_root = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ms-playwright"
    if (default_root / f"ffmpeg-{rev}" / exe_name).exists() and "PLAYWRIGHT_BROWSERS_PATH" not in os.environ:
        return True
    system = shutil.which("ffmpeg")
    if not system:
        return False
    system = str(Path(system).resolve())
    root = Path(sys.prefix) / "ms-playwright"
    target = root / f"ffmpeg-{rev}" / exe_name
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.link(system, target)
        except OSError:
            shutil.copy2(system, target)
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(root)  # browsers still come from the installed Edge channel
    return True


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


VIDEO_T0: list[float] = []


def mark(label: str) -> None:
    """Video timeline marker (seconds since the recorded page was created) used by make_video.py."""
    if VIDEO_T0:
        EV.setdefault("video_marks", {})[label] = round(time.time() - VIDEO_T0[0], 2)


def step(n, title, **data):
    entry = {"step": n, "title": title, "at_utc": now_iso(), **data}
    EV["steps"].append(entry)
    print(f"[step {n}] {title}: {json.dumps(data, default=str)[:300]}")


def check(name, ok, expected, observed):
    EV["checks"].append({"check": name, "result": "PASS" if ok else "FAIL", "expected": expected, "observed": observed})
    print(f"  {'PASS' if ok else 'FAIL'} {name}: expected {expected!r} observed {observed!r}")


def db_rows(db) -> dict:
    """All observation rows (every symbol) and the highest id, read by the CLI in a separate process."""
    return json.loads(cli("sql", "SELECT COUNT(*) AS n, MAX(obs_id) AS max_obs_id FROM observations", db_path=db))[0]


def wait_until(pred, timeout, every=1.0, what="condition"):
    end = time.time() + timeout
    while time.time() < end:
        try:
            value = pred()
            if value:
                return value
        except Exception:
            pass
        time.sleep(every)
    raise TimeoutError(f"timed out after {timeout} s waiting for {what}")


def chips(page):
    texts = page.locator(".mh-status .chip").all_inner_texts()
    return [" ".join(t.split()) for t in texts]


def latest_row(page):
    out = {}
    for f in ("open", "high", "low", "close", "volume"):
        out[f] = page.locator(f".selected-table td[data-field='{f}']").first.inner_text().strip()
    cells = page.locator(".selected-table tbody td").all_inner_texts()
    out["start"] = cells[0] if cells else None
    out["state"] = cells[7] if len(cells) > 7 else None
    out["volume_quality"] = cells[6] if len(cells) > 6 else None
    return out


def header(page):
    return {"mode": page.inner_text(".mode-badge"), "last_price": page.inner_text(".last-price"),
            "last_time": " ".join(page.inner_text(".last-time").split()), "ages": " ".join(page.inner_text(".ages").split()),
            "status": chips(page)}


def inspector_values(page):
    vals = {f: page.locator(f".inspector [data-field='{f}']").first.inner_text().strip()
            for f in ("open", "high", "low", "close", "volume")}
    vals["members"] = page.eval_on_selector_all(".inspector tr[data-obs]", "els => els.map(e => Number(e.dataset.obs))")
    vals["title"] = " ".join(page.inner_text(".insp-title").split())
    vals["asof"] = " ".join(page.inner_text(".insp-asof").split())
    return vals


def has_complete_candles(base, symbol, policy, require_volume, n=2):
    rows = get_json(f"{base}/api/history?source=recorded&symbol={symbol}&policy={policy}&include_meta=true&limit=20")
    done = [r for r in rows if r["meta"]["complete"] and (not require_volume or r["meta"]["volume_status"] == "derived")]
    return len(done) >= n


def choose(page, symbol, policy):
    page.select_option("select[aria-label='Instrument']", symbol)
    if policy == "all":
        page.locator(".seg-btn", has_text="All").first.click()


def wait_for_start(at_hhmm: str | None) -> None:
    """Sleep until HH:MM America/New_York today (lets the capture be scheduled before the market opens)."""
    if not at_hhmm:
        return
    from zoneinfo import ZoneInfo

    ny = ZoneInfo("America/New_York")
    now = datetime.now(ny)
    hh, mm = (int(x) for x in at_hhmm.split(":"))
    target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    delay = (target - now).total_seconds()
    if delay > 0:
        print(f"waiting {delay / 60:.1f} min until {target.isoformat()}", flush=True)
        time.sleep(delay)


def main(args) -> int:
    wait_for_start(args.start_at)
    video = prepare_video_encoder()
    from playwright.sync_api import sync_playwright

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = Path(args.out) / f"live-{stamp}" if args.out else ROOT / "docs" / "evidence" / f"live-{stamp}"
    out.mkdir(parents=True, exist_ok=True)
    db = Path(args.db) if args.db else ROOT / "runtime" / "market.sqlite3"
    db = db if db.is_absolute() else (ROOT / db)
    ensure_frontend_built()
    rev = subprocess.run([sys.executable, str(HERE / "source_manifest.py"), "--write", str(out / "source-manifest.json")],
                         capture_output=True, text=True, check=True).stdout.strip()
    EV.update({"symbol": args.symbol, "started_at_utc": now_iso(), "db_path": str(db), "code_revision": rev,
               "provider": "Yahoo Finance stream via yfinance AsyncWebSocket (real observations)"})
    port = args.port or free_port()
    backend = Backend(db, port, live=True, symbols=args.symbols, log_path=out / "backend-live.log").start()
    base = backend.base
    backend2 = None
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel=args.browser, headless=not args.headed)
            video_opts = {"record_video_dir": str(out / "video"),
                          "record_video_size": {"width": 1440, "height": 900}} if video else {}
            if not video:
                print("no ffmpeg available: recording screenshots only")
            ctx = browser.new_context(viewport={"width": 1440, "height": 900}, **video_opts)
            page = ctx.new_page()
            VIDEO_T0.append(time.time())
            page.goto(base + "/", wait_until="domcontentloaded")
            page.wait_for_selector(".mode-badge")
            choose(page, args.symbol, args.policy)
            print(f"waiting up to {args.warmup_s} s for two complete {args.symbol} candles ...")
            wait_until(lambda: has_complete_candles(base, args.symbol, args.policy, args.require_volume), args.warmup_s,
                       every=5, what="complete candles")
            page.reload()
            page.wait_for_selector(".mode-badge")
            choose(page, args.symbol, args.policy)
            page.wait_for_selector(".selected-table td[data-field='close']")
            time.sleep(2)

            # 1. live update -------------------------------------------------------
            mark("live_start")
            h1, r1 = header(page), latest_row(page)
            page.screenshot(path=str(out / "01a-live.png"))
            r2 = wait_until(lambda: (lambda r: r if r != r1 else None)(latest_row(page)), 90, every=1,
                            what="a visible candle update")
            h2 = header(page)
            page.screenshot(path=str(out / "01b-live-updated.png"))
            mark("live_updated")
            time.sleep(max(0.0, 8.0 - (time.time() - VIDEO_T0[0] - EV["video_marks"]["live_start"])))
            step(1, "live price/candle and volume update", before={"header": h1, "latest": r1},
                 after={"header": h2, "latest": r2})
            check("upstream receiving while live", "Receiving" in h2["status"][0], "Receiving", h2["status"][0])
            check("candle changed on screen", r1 != r2, "different values", {"before": r1, "after": r2})

            # 2. select a candle -----------------------------------------------------
            mark("select_start")
            page.focus(".chart-host")
            page.keyboard.press("End")
            # Two steps back: the newest complete minute can still receive transport-delayed updates for a few
            # seconds, which would make later comparisons race; a minute that ended >= 60 s ago is settled.
            page.keyboard.press("ArrowLeft")
            page.keyboard.press("ArrowLeft")
            page.wait_for_selector(".inspector [data-field='close']", timeout=20000)
            mark("inspector_open")
            time.sleep(4.0)  # pacing for the video
            iv = inspector_values(page)
            close_obs = int(page.locator(".grid-ohlc div:has(dd[data-field='close']) button").first.inner_text()
                            .replace("obs #", ""))
            page.screenshot(path=str(out / "02-inspector.png"))
            close_source_ms = get_json(f"{base}/api/observations/{close_obs}")["row"]["source_time_ms"]
            start_ms = close_source_ms - close_source_ms % 60_000
            detail = get_json(f"{base}/api/candles/inspect?symbol={args.symbol}&timeframe=1m&policy={args.policy}"
                              f"&start_ms={start_ms}")
            step(2, "selected candle and its contributing observations", inspector=iv, close_obs_id=close_obs,
                 candle_start_utc=detail["interval"]["start_utc"], api_candle=detail["candle"])
            check("close observation is a contributing member", close_obs in iv["members"], "member", iv["members"])

            # 3. SQLite row ---------------------------------------------------------------
            page.locator(f".inspector tr[data-obs='{close_obs}'] button").first.click()
            page.wait_for_selector("dialog.evidence td[data-field='receipt_time_us']")
            mark("dialog_open")
            time.sleep(4.0)  # pacing for the video
            fields = ("obs_id", "symbol", "source_time_ms", "receipt_time_us", "price", "cumulative_volume",
                      "market_hours", "classification", "duplicate_of", "provider_event_id")
            shown = {k: page.inner_text(f"dialog.evidence td[data-field='{k}']").split(" ")[0] for k in fields}
            page.screenshot(path=str(out / "03-sqlite-row.png"))
            page.keyboard.press("Escape")
            mark("dialog_closed")
            row = json.loads(cli("show-obs", str(close_obs), db_path=db))
            (out / f"obs-{close_obs}-cli.json").write_text(json.dumps(row, indent=2), encoding="utf-8")
            readable = cli("sql", f"SELECT * FROM observations_readable WHERE obs_id = {close_obs}", db_path=db)
            (out / f"obs-{close_obs}-readable.json").write_text(readable, encoding="utf-8")
            stored = {k: ("NULL" if row[k] is None else str(row[k])) for k in fields}
            step(3, "SQLite row of the contributing observation", dialog=shown, cli_row=stored,
                 query=f"SELECT * FROM observations WHERE obs_id = {close_obs}", readable=json.loads(readable))
            check("dashboard row equals SQLite row read by a separate process", shown == stored, stored, shown)
            sql_candle = json.loads(cli("candle", args.symbol, detail["interval"]["start_utc"], "--policy", args.policy,
                                        db_path=db))
            check("candle recomputed from SQLite equals inspector",
                  (sql_candle["close"], sql_candle["volume"]) == (detail["candle"]["close"], detail["candle"]["volume"]),
                  (detail["candle"]["close"], detail["candle"]["volume"]), (sql_candle["close"], sql_candle["volume"]))

            # 4-5. induced outage --------------------------------------------------------
            page.get_by_role("tab", name="Diagnostics & tests").click()
            mark("outage_click")
            page.get_by_role("button", name="Induce upstream outage").click()
            t_outage = now_iso()
            wait_until(lambda: "Reconnecting" in chips(page)[0], 20, every=0.5, what="reconnecting")
            page.screenshot(path=str(out / "04-induced-outage-reconnecting.png"))
            mark("reconnecting")
            wait_until(lambda: "Unavailable" in chips(page)[0], 75, every=1, what="unavailable")
            mark("unavailable")
            time.sleep(2)
            h5 = header(page)
            candles_on_screen = len(get_json(f"{base}/api/history?source=recorded&symbol={args.symbol}"
                                             f"&policy={args.policy}&limit=5000"))
            page.screenshot(path=str(out / "05-unavailable-last-known-chart.png"))
            step(4, "INDUCED FAILURE TEST: upstream connection interrupted (backend and browser kept running)",
                 started_at_utc=t_outage, control="Diagnostics & tests > Induce upstream outage")
            step(5, "unavailable state with last-known chart retained", header=h5, candles_available=candles_on_screen)
            check("upstream unavailable", "Unavailable" in h5["status"][0], "Unavailable", h5["status"][0])
            check("browser link still connected", "Connected" in h5["status"][1], "Connected", h5["status"][1])

            # 6. replay while unavailable -----------------------------------------------
            mark("replay_start")
            page.get_by_role("button", name="Replay this interval").click()
            page.wait_for_function("document.querySelector('.mode-badge').innerText.includes('REPLAY')")
            page.select_option("select[aria-label='Replay speed']", "10")
            wait_until(lambda: "end of range" in page.inner_text(".replay-clock"), 120, every=1, what="replay end")
            time.sleep(2)
            mark("replay_end")
            rv = inspector_values(page)
            replay_clock = " ".join(page.inner_text(".replay-clock").split())
            live_note = page.inner_text(".live-note")
            page.screenshot(path=str(out / "06-replay-while-unavailable.png"))
            step(6, "replay of the captured interval while upstream unavailable", replay_clock=replay_clock,
                 replayed_inspector=rv, live_collector=live_note)
            check("replayed candle equals live candle", (rv["close"], rv["volume"]) == (iv["close"], iv["volume"]),
                  (iv["close"], iv["volume"]), (rv["close"], rv["volume"]))
            check("live collector still unavailable during replay", "Unavailable" in live_note, "Unavailable", live_note)
            page.get_by_role("button", name="Return to live").click()
            page.get_by_role("tab", name="Diagnostics & tests").click()
            page.get_by_role("button", name="End induced upstream outage").click()
            wait_until(lambda: "Receiving" in chips(page)[0], 90, every=1, what="recovery")
            mark("recovered")
            time.sleep(2.0)
            page.get_by_role("tab", name="Feed events").click()
            time.sleep(1)
            page.screenshot(path=str(out / "07-recovered-feed-events.png"))
            events = get_json(f"{base}/api/feed/events?limit=40")["events"]
            gap = next((e for e in events if e["kind"] == "gap_detected"), None)
            step("6b", "upstream recovered after the induced test", gap_event=gap)
            check("gap recorded after recovery", gap is not None, "gap_detected event", gap and gap["detail"])

            # 7. restart with the live feed off ----------------------------------------
            mark("backend_stopping")
            backend.stop()  # returns after the process exits: from here on nothing may write observations
            rows_before = db_rows(db)
            wait_until(lambda: "Reconnecting" in chips(page)[1] or "Connecting" in chips(page)[1], 30, every=0.5,
                       what="browser notices the backend stopped")
            page.screenshot(path=str(out / "08a-backend-stopped.png"))
            backend2 = Backend(db, port, live=False, symbols=args.symbols, log_path=out / "backend-restart.log").start()
            wait_until(lambda: "Connected" in chips(page)[1], 60, every=1, what="browser reconnects")
            mark("backend_restarted")
            time.sleep(3)
            page.screenshot(path=str(out / "08b-after-restart-live-off.png"))
            recs = get_json(f"{backend2.base}/api/recordings")
            hist = get_json(f"{backend2.base}/api/history?source=recorded&symbol={args.symbol}&policy={args.policy}"
                            f"&include_meta=true&limit=5000")
            after = next((r for r in hist if r["meta"]["start_ms"] == start_ms), None)
            check("recording retrieved after restart", after is not None and (after["close"], after["volume"]) ==
                  (detail["candle"]["close"], detail["candle"]["volume"]),
                  (detail["candle"]["close"], detail["candle"]["volume"]), after and (after["close"], after["volume"]))
            # The pinned candle survived the restart (the page re-subscribed and re-fetched it).
            page.wait_for_selector(".inspector [data-field='close']", timeout=20000)
            replays = []
            for i in range(2):  # course prompt 9: run the same selection twice
                mark(f"replay{i + 2}_start")
                page.get_by_role("button", name="Replay this interval").click()
                page.wait_for_function("document.querySelector('.mode-badge').innerText.includes('REPLAY')")
                page.select_option("select[aria-label='Replay speed']", "10")
                wait_until(lambda: "end of range" in page.inner_text(".replay-clock"), 120, every=1, what="replay end")
                mark(f"replay{i + 2}_end")
                time.sleep(2)
                replays.append({"inspector": inspector_values(page),
                                "clock": " ".join(page.inner_text(".replay-clock").split())})
                page.screenshot(path=str(out / f"09-replay-after-restart-run{i + 1}.png"))
            page.get_by_role("button", name="Return to live").click()
            time.sleep(2)
            rows_after = db_rows(db)
            step(7, "restart with live feed off; recording retrieved and replayed twice", recordings=recs[:3],
                 history_candle=after, sqlite_candle=sql_candle, replays=replays,
                 observation_rows={"after_live_backend_stopped": rows_before, "after_two_replays": rows_after})
            check("two replays agree", replays[0]["inspector"]["close"] == replays[1]["inspector"]["close"] and
                  replays[0]["inspector"]["volume"] == replays[1]["inspector"]["volume"],
                  "identical", [(r["inspector"]["close"], r["inspector"]["volume"]) for r in replays])
            check("replay equals SQLite recomputation",
                  (replays[0]["inspector"]["close"], replays[0]["inspector"]["volume"]) ==
                  (f"{sql_candle['close']:.2f}", f"{sql_candle['volume']:,}" if sql_candle["volume"] is not None else "unknown"),
                  (sql_candle["close"], sql_candle["volume"]),
                  (replays[0]["inspector"]["close"], replays[0]["inspector"]["volume"]))
            check("no observations written by the live-off backend or the two replays", rows_before == rows_after,
                  rows_before, rows_after)
            mark("end")
            ctx.close()
            browser.close()
    finally:
        backend.stop()
        if backend2:
            backend2.stop()
        EV["finished_at_utc"] = now_iso()
        EV["passed"] = sum(c["result"] == "PASS" for c in EV["checks"])
        EV["failed"] = sum(c["result"] == "FAIL" for c in EV["checks"])
        (out / "evidence.json").write_text(json.dumps(EV, indent=2, default=str), encoding="utf-8")
        videos = list((out / "video").glob("*.webm")) if (out / "video").exists() else []
        if videos and shutil.which("ffmpeg"):
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(videos[0]), "-c:v", "libx264",
                            "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out / "demo.mp4")], check=False)
        print(f"\n{EV['passed']} passed, {EV['failed']} failed. Evidence: {out}")
    return 0 if EV.get("failed") == 0 else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", default="AAPL")
    ap.add_argument("--symbols", default="AAPL,MSFT,NVDA,SPY,BTC-USD")
    ap.add_argument("--db")
    ap.add_argument("--port", type=int)
    ap.add_argument("--browser", default="msedge")
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--warmup-s", type=int, default=420)
    ap.add_argument("--policy", default="regular", choices=["regular", "all"])
    ap.add_argument("--no-require-volume", dest="require_volume", action="store_false",
                    help="dry runs outside the regular session (overnight equities carry no volume)")
    ap.add_argument("--out", help="output folder (default docs/evidence)")
    ap.add_argument("--start-at", help="HH:MM America/New_York: wait until then before starting (e.g. 09:25)")
    utf8_output()
    raise SystemExit(main(ap.parse_args()))
