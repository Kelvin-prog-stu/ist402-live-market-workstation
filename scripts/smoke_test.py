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
    port = free_port()
    backend = Backend(db, port, live=False, log_path=out_dir / "backend.log").start()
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
