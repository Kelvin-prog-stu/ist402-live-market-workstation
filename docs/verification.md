# Verification record

Every entry gives the command or action, the expected result and the **observed** result. Times are
2026-11-11 unless noted (ET = America/New_York, EST, UTC−5). "PENDING" means the check has not run yet;
nothing here is copied from expectations.

`PY` = `C:\Users\Admin\.venvs\live-market-workstation\Scripts\python.exe`.

## 1. Environment — CHECK → TAKE ACTION → VERIFY

**CHECK (01:15 ET).** Windows 11 Home 10.0.26200 (time zone Eastern Standard Time). System Python 3.12.10
(`%LOCALAPPDATA%\Programs\Python\Python312`) had none of the needed packages (only `requests`). Node.js v24.19.0,
npm 11.17.0, Git 2.55.0, uv 0.12.22, Microsoft Edge (Playwright reports 157.0.4341.42), Google Chrome, ffmpeg 9.0.2
(WinGet). No course starter code existed; the starter (`Downloads/live_market_workstation.zip`) contained prompts
01–14 and `sample-candles.csv`, now in `prompts/`.

**TAKE ACTION.** Approval basis: the student's Part 4.1 prompt (`prompts/00-…`) asked for a complete working
application and reversible decisions without stopping to ask. Everything was installed into project-only
locations; nothing global.

| Purpose | Command | Target / files changed |
| --- | --- | --- |
| Python env outside OneDrive (same pattern as the student's other projects) | `uv venv C:\Users\Admin\.venvs\live-market-workstation --python 3.12` | new venv |
| Backend runtime + tests | `uv pip install yfinance fastapi "uvicorn[standard]" pytest httpx` | venv; pins written to `backend/requirements*.txt` |
| Browser SmokeTest/evidence | `uv pip install playwright` (drives installed Edge; no browser download) | venv; `backend/requirements-dev.txt` |
| Frontend | `npm install` with exact versions in `frontend/package.json` | `frontend/node_modules`, `package-lock.json` |
| Evidence video | hard link of the existing ffmpeg 9.0.2 into `<venv>\ms-playwright\ffmpeg-1013` (no download) | venv folder |

**VERIFY (01:35–02:00 ET).** `PY -c "import yfinance, fastapi, uvicorn, websockets, google.protobuf"` → yfinance
1.8.0, fastapi 0.162.4, uvicorn 0.54.0, websockets 17.4, protobuf 7.36.2 ✔. `node -e` version print → vue 3.5.44,
vite 8.3.7, lightweight-charts 5.2.1, vitest 5.0.5, @vitejs/plugin-vue 6.0.10 ✔. Version choice: lightweight-charts
5.3.0 was released 2026-11-10, so the established 5.2.1 was pinned; Vite 8.3.7 includes the 2026-11-09 patch line.

## 2. Yahoo payload inspection (course prompt 5)

| When (UTC) | Action | Observed |
| --- | --- | --- |
| 06:20:50–06:22:05 | Bounded 75 s subscription via `yf.AsyncWebSocket`, 13 symbols | 124 frames: NVDA 46, EURUSD=X 41, BTC-USD 16, ETH-USD 14, MSFT 5, AAPL 2; **0** for ES=F, NQ=F, MNQ=F, MES=F, CL=F, GC=F. Connection opened in 0.10 s |
| 06:23 | 90 s, futures + indices + ETFs | QQQ 10, SPY 1; **0** for ES=F, NQ=F, MNQ=F, MES=F, YM=F, RTY=F, CL=F, GC=F, ZN=F, 6E=F, ^GSPC, ^NDX, ^VIX |
| 09:05–09:08 (04:05 ET) | 180 s probe: AAPL, MSFT, NVDA, SPY, QQQ, TSLA, ES=F, NQ=F, MNQ=F | connection opened, **0 frames** |
| 07:44–11:21 (02:44–06:21 ET) | Continuous recording by the development backend (5 symbols) | overnight equity frames (`market_hours=4`) until 04:00 ET; **no equity frames 04:00–05:20 ET** (BTC-USD every ~5 s throughout); from 05:20 ET equities resumed with `market_hours` **and** `day_volume` absent |
| 17:37 (12:37 ET) | Regular session rows in the workstation database | `market_hours=regular`; `day_volume` present and rising (AAPL 14,869,775 → 14,871,739 within 5 s); receipt lag 0.6–2.0 s; same-second updates with different totals (#52, #55) |
| 17:41 (12:41 ET) | **What does `day_volume` count?** Stream running total before 17:37Z vs Yahoo quote `fast_info.lastVolume` vs Yahoo 1-minute history summed over the session | stream ≈ quote: AAPL 14,869,398 vs 14,901,901 (quote read a few minutes later), MSFT 14,100,886 vs 14,141,936, NVDA 169,597,352 vs 170,203,101, SPY 13,871,385 vs 13,997,656. Yahoo 1-minute history sums were 2.2–5.3× larger (AAPL 62,027,831). Independent check: CNBC quote page showed AAPL volume **14,378,790 as of 12:39 PM ET** (10-day average 56.26M) |
| ≥ 14:30 (09:30 ET) | Regular session | see §7 |

Findings (frames in `backend/tests/fixtures/yahoo_frames_captured_2026-11-11.json`):
- Frame = `{"type":"pricing","message":<base64 PricingData>}`; yfinance decodes with `MessageToDict`.
- `time` = epoch **milliseconds** as a string (e.g. `1794378088000` = 06:21:28Z); whole seconds observed.
- Receipt − source lag: equities 1.2–3.4 s; crypto 2.2–117 s (first frame after subscribe is an old snapshot).
- `price` is float32; shown via shortest repr (347.33) and rounded to `price_hint` (2) on storage.
- Equities at 01:21 ET: `market_hours = 4` (not in yfinance's documented 0–3), **no `day_volume`** → labelled
  `overnight` (inferred); candle volume unknown overnight.
- Crypto: `day_volume = vol_24hr = last_size = 29453152256` (rolling 24 h dollar volume) → not usable per minute.
  It also *decreased* within three minutes (29 453 152 256 → 29 434 959 872), which a running daily total cannot do.
- protobuf3 does not transmit zero values. Pre-market frames therefore omit `market_hours` (code 0 = pre-market)
  and `day_volume`. Since normalizer `yahoo-norm-2`, an absent `market_hours` is labelled `pre`; an absent
  `day_volume` stays *unknown* (it cannot be told apart from zero), so the first regular-session minute of a day
  has unknown volume with a lower bound, and later minutes are derived.
- No event id, sequence or correction field exists in `pricing.proto` → no Yahoo revision can be identified.
- Real repeats: 3 byte-identical frames (NVDA ×2, MSFT) about 1.0 s after the original. 14 of 107 symbol-second
  groups contained different payloads in the same second. 0 out-of-order arrivals in the sample.

## 3. Course prompts 01–09

| Prompt | Check | Expected | Observed |
| --- | --- | --- | --- |
| 01 Structure | Folder tree, README, AGENTS (SmokeTest/AutoLoop/CHECK→ACTION→VERIFY), design-pipeline, verification, prompts, handoffs | present | present ✔ |
| 02 Vue↔FastAPI | 07:33:32Z `GET :8000/api/health` vs `GET :5173/api/health` (Vite proxy) | same JSON | both 200, same body (`status ok, app 0.1.0, schema 1, mode live`) ✔ |
| 02 | Stop FastAPI, repeat proxy request (07:33:35Z) | fails | **502** ✔ |
| 02 | Restart FastAPI, repeat (07:33:38Z) | recovers | 200 ✔ |
| 03 CSV history | `GET /api/history` row 2026-11-09T14:31:00Z | 102, 104, 100, 101, 850 | `{"open":102,"high":104,"low":100,"close":101,"volume":850}` ✔ (`test_api.py`) |
| 04 Chart | Browser: SAMPLE, pin 09:31 ET (14:31 UTC) candle | close 101, volume 850 | `101.00`, `850` ✔ (SmokeTest, screenshot `01-csv-sample-0931.png`) |
| 05 Yahoo update | Bounded subscription; ticker, price, source time, receipt time, volume field | received | see §2 ✔ (equity volume semantics in regular session: §7) |
| 06 SQLite recorder | Disposable DB: same observation twice; changed value with same source time; restart | repeat flagged, both kept; reopen identical | `exact_repeat` + `duplicate_of`; changed value kept as `original` + `same_time_distinct`; reader count excluding repeats = 1; rows identical after reopen ✔ (`test_recorder.py`) |
| 07 Candles | Course observations 14:59:59/15:00:05/15:00:20/15:00:50 | 15:00 → O100 H103 L100 C101 V11; forming before 15:01, complete after; same with middle row late | O100 H103 L100 C101 V11; forming at 15:00:59.999, complete at 15:01:00; late delivery: H101→103 after arrival, V11, revision 1 ✔ (`test_candles.py`) |
| 07 | Missing baseline / reset | unknown | unknown (+ lower bound); `counter_regression` then re-baseline ✔ (`test_volume.py`) |
| 07A Timeframes | CSV 5m @14:30 | O100 H105 L99 C104 V3550, partial | exact values; coverage 3/5; daily 3/390 ✔ |
| 07A | +14:35 minute; +next session minute | 2nd 5m candle, same day; new daily candle | ✔ (`test_rollup.py`) |
| 08 Live updates | Follow an actual Yahoo update from SQLite row to the candle on screen | values match | NVDA overnight: inspector close obs #3 (172.25) = SQLite row read by CLI ✔ (dry run §6); regular-session AAPL: §7 |
| 08 | Disconnect upstream with page open | status changes while browser link stays connected | Unavailable + "Browser link Connected" ✔ (§6) |
| 09 Replay | Restart with live feed off; replay; compare with SQLite; run twice | equal, count unchanged | ✔ overnight dry run (§6); regular session §7 |

## 4. Automated tests

| Suite | Command | Observed (latest run) |
| --- | --- | --- |
| Backend | `cd backend; PY -m pytest` | **72 passed** in 3.5 s (13:40 ET, final code digest `02e96773…`); also 72 passed with every collector write slowed by 0.1 s (slow-disk check, §9); 72 passed at 13:11 ET on `6f4ca423…` (the live capture's code) and 71 at 06:28 ET on `9e2538f9…` |
| Frontend | `cd frontend; npm test` | **17 passed** (13:40 ET, final digest; protocol.test.js 7, format.test.js 2, chart.test.js 4, refresher.test.js 4) |
| Build | `cd frontend; npm run build` | success, JS 304 kB (103 kB gzip) |

Backend coverage by file: `test_candles.py` (course example, ordering, repeats, invalid/out-of-session, insertion
order), `test_volume.py` (late arrival moves volume 9→15 and 10→4, provider correction, missing baseline, missing
field + gap allocation, regression, same-second inversion, new trading day, crypto rolling volume, partial
5-minute volume, incremental = batch), `test_rollup.py` (CSV row, 7A cases, 09:30 alignment, early close 2026-11-27,
holiday, DST, unverified year), `test_recorder.py` (prompt 6, corrections chain, late flag, quarantine reasons,
append-only + restart, killed-process reconciliation), `test_yahoo_normalize.py` (captured frames, float32 price,
payload keys, rejection reasons), `test_feed_state.py`, `test_hub.py` (snapshot/increment cursor, interval closes
without a message, sub-id switch, coverage meta, resync on overflow, independent clients), `test_collector.py`
(commit before chart, upstream failure with browser connected, induced outage, database write failure with ordered
backlog flush), `test_replay.py` (parity at every cursor, late row visible only at its arrival, correction timing,
step/seek, pre-roll baseline, read-only, empty range, replayed status), `test_api.py` (HTTP, inspector at a past
cursor, WebSocket snapshot/replay/stale subs, origin check, restart + `rebuild-check`, dashboard page served with
`Cache-Control: no-cache`). Frontend: `protocol.test.js` (stale subscription ids, snapshot/cursor rules, clock
offset), `format.test.js` (New York time across the DST change, age formatting), `chart.test.js` (scrolling a
selected candle into view), `refresher.test.js` (inspector refresh keeps up with a fast replay).

## 5. SmokeTest (one command, real browser, disposable synthetic database)

`PY scripts\smoke_test.py` → `docs/evidence/smoke/<stamp>/report.json` + screenshots.

| Run (UTC) | Result | Notes |
| --- | --- | --- |
| 20261111T072311Z | **8 passed, 2 failed** | CSV 09:31 check showed 104.00/1,500: ←/→ did not move from a pinned CSV candle (selection tracked only for inspector candles). Fixed in `App.vue` `moveSelection` |
| 20261111T072335Z | 10 passed | after the fix |
| 20261111T073414Z | 10 passed | after graceful-stop, reconciliation and inspector changes |
| 20261111T112803Z | 10 passed | frozen code used for the first live capture (digest `9e2538f9…`, watchlist, gap markers, normalizer `yahoo-norm-2`) |
| 20261111T175053Z | 10 passed | after the chart bar-width cap, scroll-selection-into-view and replay-preset fixes (digest `67e65207…`) |
| 20261111T175541Z | 10 passed | digest `d02376e0…` (adds UTF-8 script output; code of the third live capture) |
| 20261111T180345Z | 10 passed | digest `f882d374…` (adds the throttled inspector refresh; code of the fourth live capture) |
| 20261111T181007Z | 10 passed | digest `6f4ca423…` (corrected "no rows added" check in the capture script); the code of the submitted live capture (§7) |
| 20261111T184022Z | 10 passed | final code (digest `02e96773…`; differs from the live capture's code only in `backend/tests/test_collector.py`, §9) |
| 20261117T184054Z | 10 passed | laptop clone of `f297876` (same digest `02e96773…`), venv Python 3.12.10, Node v26.13.1; same day: backend 72 passed, frontend 17 passed |

Checks: header upstream state; CSV close 101/volume 850; inspector high 104.50 and volume 15 after the late row;
late row #7 listed and tagged; SQLite recomputation (separate process) = screen; evidence dialog = `show-obs 7`;
replay label and clock; return to live.

## 6. Checks on real Yahoo data (overnight session, development database)

| When | Action | Observed |
| --- | --- | --- |
| 06:52 UTC | Backend live (5 symbols); `/api/health`, `/api/status`, `/api/history?source=recorded&symbol=NVDA&policy=all` | upstream open; AAPL/NVDA/BTC receiving; 06:52 NVDA candle: 10 updates, volume `unknown` (no field), `connected_ratio 0.4022` (socket opened at :33 into the minute), flag `same_time_distinct` |
| 06:53 UTC | WebSocket probe: subscribe, 12 s of increments, replay start/step/seek/play | snapshot cursor 46; all 14 increments had cursor > 46; no messages for the old sub after replay start; replayed status `receiving` at clock 06:53:21 |
| 06:54:09–06:54:51 UTC | Induced outage via `POST /api/admin/outage` | receiving → reconnecting within 1 s → unavailable at 30.1 s (5 refused attempts, backoff 1→2→3.7→6.5→14.9 s, `ConnectionRefusedError [WinError 1225]`) → open ~1 s after ending; `gap_detected` 06:54:09.94→06:54:51.07 and `recovered` events |
| 06:55:40–06:55:56 UTC | Induced recording failure | upstream receiving; recording failed `OperationalError: attempt to write a readonly database`; backlog 5→19; DB rows constant at 141 → after ending: 19 flushed, 164 rows, receipt order monotonic, `recording_failed`/`recording_recovered` events |
| 07:05 UTC | Built-in browser, NVDA 02:09 ET candle | inspector: 29 eligible updates; **#317 excluded as exact repeat of #315** (real Yahoo repeat 2.0 s later); post-close update #337 (source 02:09:59, received 02:10:01.1) |
| 07:44–11:21 UTC | Sustained run of the development backend (5 symbols, 3.6 h, overnight + pre-market) | 7 898 commits, recording `ok`, worst commit 50.6 ms after receipt, backlog 0; process working set 59.8 MB, 74.6 s CPU |
| 07:28:57–07:31 UTC | `scripts/capture_evidence.py --symbol NVDA --policy all --no-require-volume` (dry run, fresh DB) | **14 passed, 0 failed**: live update; inspector → obs #3 SQLite row = CLI row; induced outage → Unavailable with browser link Connected; replay while unavailable equals live candle; recovery gap 58.6 s; restart with live off → recording retrieved; two replays identical and equal to SQLite; observation count 11 → 11. Evidence: `docs/evidence/overnight-dryrun-20261111T072857Z/` (screenshots, `demo.mp4`, `evidence.json`, source manifest) |

## 7. Live evidence — US regular session (AAPL)

Commands (project root, during the regular session; a new database file per run, so each run starts a fresh
recording):

```
PY scripts\capture_evidence.py --symbol AAPL --warmup-s 900 --db C:/Users/Admin/.local/share/live-market-workstation/evidence-2026-11-11e.sqlite3
PY scripts\make_video.py docs\evidence\live-20261111T181006Z
```

The script starts its own FastAPI backend (real Yahoo stream; AAPL, MSFT, NVDA, SPY, BTC-USD) on a free port and a
recorded Edge window (1440×900), waits until two AAPL minutes are complete, then runs the sequence below. Every
SQLite comparison runs the backend CLI in a separate process (`python -m app.cli --db <file> …`). Each run folder
holds `evidence.json` (every check with expected and observed values), screenshots, backend logs and
`source-manifest.json` (per-file digest of the code that ran).

| Run (2026-11-11) | Code digest | Result | Outcome |
| --- | --- | --- | --- |
| `live-20261111T173731Z`, 12:37–12:42 ET | `9e2538f9…` (= commit `97f8f08`) | 14 passed, 0 failed | inspected candle not on the chart in steps 2–6 (§9, E13) → fixed |
| `live-20261111T175118Z`, 12:51–12:54 ET | `67e65207…` | stopped after step 1 (1 passed) | the script's own output could not be encoded (§9, E16) → fixed |
| `live-20261111T175540Z`, 12:55–13:00 ET | `d02376e0…` | 14 passed, 0 failed | inspector frozen during the 10× replay, seen only in the video (§9, E17) → fixed |
| `live-20261111T180344Z`, 13:03–13:08 ET | `f882d374…` | 13 passed, 1 failed | the "no rows added" check raced the live feed and ran before the replays (§9, E18) → fixed; its video confirmed the E17 fix |
| **`live-20261111T181006Z`**, 13:10–13:15 ET | **`6f4ca423…`** (submitted code) | **14 passed, 0 failed** | submitted run (below) |

Superseded runs keep their screenshots, `evidence.json`, logs and manifest in Git; their screen recordings stay on
the development computer (git-ignored `video/` folders).

**Submitted run `live-20261111T181006Z`** (18:10:06–18:15:23 UTC; database
`C:\Users\Admin\.local\share\live-market-workstation\evidence-2026-11-11e.sqlite3`, not committed; recording #1,
yfinance 1.8.0, websockets 17.4, normalizer `yahoo-norm-2`, aggregation `agg-1`).

| Step | Action | Expected | Observed |
| --- | --- | --- | --- |
| 1 Live update | Watch the forming AAPL minute | values change on screen; upstream Receiving | 13:13 candle volume 4,970 → 5,003 (derived); last price 354.76 (source 13:13:03 ET, obs #735); *Upstream Receiving*, *Browser link Connected*, *Recording* commit 3 ms ✔ (`01a`, `01b`) |
| 2 Select a candle | Chart focused: End, ←, ← | inspector lists the observations behind the candle; its close row is one of them | 13:11–13:12 ET candle, complete: O 354.81 (#217) H 354.87 (#296) L 354.76 (#273) C 354.84 (#462), V **27,557** derived = 16,034,797 (#462, 13:11:58) − 16,007,240 (#215, 13:10:55); 58 eligible, 0 excluded, 350 shares reported across the boundary flagged; coverage connected 100 %; pinned marker on the chart ✔ (`02`) |
| 3 SQLite row | Open #462 in the evidence dialog; `app.cli show-obs 462` in a separate process; `app.cli candle AAPL 2026-11-11T18:11:00.000Z --policy regular` | dialog = stored row; recomputation = inspector | dialog = CLI row: source 1794420718000 ms (18:11:58Z), receipt 1794420719421589 µs (lag 1,421 ms), price 354.84, `cumulative_volume` 16034797, `regular`, `original`, `same_time_distinct` 1 ✔; recomputed (354.84, 27557) ✔ (`03`, `obs-462-*.json`) |
| 4 Induced outage | *Diagnostics & tests → Induce upstream outage* at 18:13:22.834Z | Reconnecting, then Unavailable after 30 s | *Upstream Reconnecting INDUCED TEST* (`04`) |
| 5 Unavailable | wait | Unavailable; browser link stays connected; last chart kept | *Upstream Unavailable INDUCED TEST*, *Browser link Connected* (heartbeat 0.8 s), recording ok; last price 354.78 (13:13:21 ET, obs #804), 4 candles still drawn ✔ (`05`) |
| 6 Replay while unavailable | *Replay this interval*, 10× | replayed candle = live candle; live collector still unavailable | clock 13:13:30.000 ET, 186/186 arrivals, cursor 804; (354.84, 27,557) = live ✔; *Live collector (independent): Unavailable* ✔; mid-replay frames show the candle forming in the inspector (`06`, video) |
| 6b Recovery | *End induced upstream outage* | gap recorded | `gap_detected` 18:13:22.853Z → 18:14:20.909Z, 58.1 s (connection 8) ✔ (`07`) |
| 7 Restart | live backend stopped (CTRL+BREAK); restarted on the same file with `LMW_LIVE=0`; `/api/history?source=recorded`; two replays; `app.cli sql "SELECT COUNT(*) AS n, MAX(obs_id) AS max_obs_id FROM observations"` before and after | recording listed; history = SQLite; replays identical and equal to SQLite; no rows written | recording #1 18:10:07.650Z–18:14:25.039Z; history (354.84, 27557) ✔; replays (354.84, 27,557) twice ✔; rows 822 / max id 822 before and after ✔ (`08a`, `08b`, `09-…run1/2`) |

Highlight: `PY scripts\make_video.py docs\evidence\live-20261111T181006Z` → `highlight.mp4` (54.7 s, 1280×800,
H.264, 9 captioned parts, waits sped up and labelled) + `highlight.srt` + `highlight-transcript.txt`; `demo.mp4` is
the unedited 5-minute recording it was cut from. Reviewed frame by frame (one frame per caption, plus the end of the
outage part showing *Unavailable*) before use.

Code check: `PY scripts\source_manifest.py --check docs\evidence\live-20261111T181006Z\source-manifest.json` reports
that the submitted commit differs from the code that produced this run only in `backend/tests/test_collector.py`
(test timing, §9 / E19; no application code).

## 8. Fresh environment

02:36–02:38 ET (07:36–07:38 UTC). The project was copied without `node_modules`, `dist`, `runtime`, `.git`,
caches and evidence to a temporary folder, then set up only with the README commands:

| Step | Command | Observed |
| --- | --- | --- |
| New environment | `python -m venv .venv` (plain Python 3.12.10) | ok, 7.4 s |
| Pinned install | `.venv\Scripts\python -m pip install -r backend/requirements-dev.txt` | ok, 55.3 s |
| Frontend | `npm ci` → `npm run build` | 57 packages, 3.6 s; build ok |
| Database | `python -m app.cli init-db` | created schema v1 |
| Tests | `python -m pytest -q` / `npm test` | all passed (69 at that time) / 9 passed |
| Start | `uvicorn app.main:app --port 8123` (live) | `/api/health` status ok, mode live, 0 observations; after 5 s upstream `open`; built UI served at `/` |
| SmokeTest | `python scripts/smoke_test.py` | **10 passed, 0 failed** (report 20261111T073722Z in the copy) |

GitHub Actions (clean Ubuntu runner, Python 3.12, Node 24, Chromium): workflow `tests` on commit `97f8f08`
(run 43013385512, 2026-11-11 ~06:37 ET) — **backend success, frontend success, smoke success**. On the submitted
commit `f3a91ed` (run 43076353387, 13:17–13:19 ET) — **backend success, frontend success, smoke success**. Run
43076725910 on `dfe97c6` (documents only) — **backend failure** (timing-dependent test, §9 / E19), frontend success,
smoke skipped. Run 43077679900 on `4dc9464` (AI-USE.md completed) — success. The result for the commit with the
test fix is recorded in `report.md`.

## 9. Problems found by verification and fixed

| Found by | Problem | Fix |
| --- | --- | --- |
| Reading yfinance 1.8.0 source | `listen()` drops raw frames and never re-opens a dropped socket | own frame loop + reconnects (`provider/yahoo.py`, `live/collector.py`) |
| Real frames | Same-second inversions would have looked like volume resets | regression = lower total at a *later* source time only |
| Browser | Every candle marked "R" because Yahoo's 1–3 s lag delivers final updates after the minute | `late_revision` (out-of-order/corrections) drives the marker; transport-delayed updates listed in the inspector |
| Browser | Page wider than the viewport (grid min-content) | `grid-template-columns: minmax(0, 1fr)` |
| Browser | Header ages blank after a backend restart | ages fall back to the last stored observation |
| SQLite row | `recorded_at_us` equal to `receipt_time_us` (coarse Windows clock in Python 3.12) | precise wall clock in `timeutil.now_us()` |
| Tests | Feed state treated time 0 as missing; quiet timer after reconnect used pre-outage update | explicit None checks; age from max(last update, connection open) |
| Tests | Feed events could be written twice (run loop and tick flushing together) | `asyncio.Lock` around event flushing |
| Tests | Live inspector reported the loaded rows' max id, not the hub cursor | inspector uses the hub cursor at request time |
| SmokeTest | Keyboard selection on the CSV sample | see §5 |
| Dry run | Killed process left a connection "open", so replay showed `stale` instead of `unavailable` | graceful CTRL+BREAK stop in scripts; startup `close_dangling` reconciliation (estimated close = last receipt), event `previous_run_reconciled` |
| First live capture (§7) | Inspected candle (12:38) not on the chart in steps 2–6: the page opened on one bar, the chart zoomed to ~200 px per bar and kept that spacing as bars arrived, so older candles slid off screen; keyboard selection never scrolled | `maxBarSpacing: 48` in `chart.js`; selecting a candle scrolls just enough to show it (`revealShift`, 4 tests); checked in the built-in browser: zoomed in, Home selected 12:36 and the chart scrolled to its marker |
| Built-in browser | Replay presets used the recordings list from page load, so "Last 5 min" ended at load time (12:47:34 at 12:48:54) | `ReplayBar.vue`: presets and *Start replay* re-read recordings (an end handle at the right edge extends to the latest arrival); default range keyed on the recording id. After the fix: 12:43:53–12:48:53 at 12:48:54 |
| Built-in browser | After `npm run build` the open page kept the old bundle: `index.html` had no `Cache-Control`, so the browser reused it | `DashboardFiles` in `main.py` sends `Cache-Control: no-cache` for pages; hashed assets stay cacheable (test in `test_api.py`) |
| GitHub Actions (§8) | Run 43076725910 on `dfe97c6` (docs-only commit) failed `test_induced_outage_uses_failing_attempts_and_recovers` (`assert 0 >= 1`): the test ended the outage when "unavailable" (0.4 s) was reached, before a slow disk let the collector make its first induced retry; reproduced by slowing one write by 0.35 s | tests in `test_collector.py` wait for the event they need instead of fixed counts or 0.3–0.4 s windows; pass under six slowed-write patterns and 15 repeats (E19); no application code changed |
| Fourth live capture (§7) | Check "replay did not add observations" failed (156 → 157 AAPL rows): it counted before the live backend stopped, and again before the replays ran; row #658 came from the live connection 0.04 s before it closed | `capture_evidence.py` counts all rows and the highest id after the live backend exits and after both replays (E18) |
| Third live capture (§7), video review | Mid-replay the inspector said "This candle did not exist yet" for a candle already complete on the chart: the 700 ms refresh was a debounce, restarted by every replay update (~100 ms apart at 10×) | throttle in `lib/refresher.js` (4 tests); frames kept as `10-…`/`11-highlight-…-inspector-stale.png`; capture repeated |
| Second live capture (§7) | Run `live-20261111T175118Z` stopped after step 1 with `UnicodeEncodeError: 'charmap' codec can't encode character '●'`: output redirected to a file used the Windows code page, which has no "●" (the first run happened to have UTF-8 output) | `services.utf8_output()` called by `capture_evidence.py` and `smoke_test.py`; reproduced (exit 1) and fixed (exit 0) with a one-line print to a file; capture repeated |

## 10. Remaining limitations

- Candles come from sampled updates; volume per minute is attributed by running-total differences (boundary
  shares flagged); provider delay is not reported by Yahoo.
- Yahoo provided no futures frames in two probes; the futures path is reserved but not demonstrated.
- Coverage uses receipt-time connection intervals against source-time candles (approximate at edges).
- The bar-width cap (48 px) also limits how far a user can zoom in on a candle.

## 11. Decision API (In-class Activity 3) — 2026-11-17, laptop

Provider: OpenAI Decisions API, `POST /v1/decisions`, model `gpt-6-luna`, SDK `openai==3.53.0` (installed with the
student's approval; added `httpx2 2.16.2`, `httpcore2 2.16.2`, `jiter 0.19.0`, `sniffio 1.3.1`, `truststore
0.10.5`). Request format read from the OpenAI guide and reference linked in prompts 10/10A on 2026-11-17.
Schema v2 adds the `decisions` table; a v1 database is upgraded in place on start (rows untouched).

| Check | Command | Expected | Observed (2026-11-17, ~14:35 ET) |
| --- | --- | --- | --- |
| SDK import | `PY -c "import openai; print(openai.__version__)"` | 3.53.0 with `client.decisions.create` | `3.53.0`, `True` ✔ |
| Backend tests | `cd backend; PY -m pytest` | all pass | **86 passed** (72 earlier + 14 in `test_decisions.py`, provider = test double); 87 after the lock fix below ✔ |
| Frontend tests | `cd frontend; npm test` | all pass | **23 passed** (6 in `decision.test.js`); 24 after the display fix below ✔ |
| Build | `cd frontend; npm run build` | success | JS 316 kB (107 kB gzip) ✔ |
| SmokeTest | `PY scripts\smoke_test.py` | 10/10 | **10 passed** (report `20261117T193458Z`; again `20261117T215724Z` after the lock fix) ✔ |
| Browser, no key | Built-in browser, live AAPL 1m, *Ask about this chart* with `OPENAI_API_KEY` absent | stored row, status not WAIT, no network call | `not_configured`, label "Not configured: OPENAI_API_KEY is missing from .env", PNG 957×585 stored and served ✔ |
| Key detected | `GET /api/health` after adding `OPENAI_API_KEY` to `.env` and restarting | `decisions.configured = "yes"`, key not shown | `{"provider":"openai","model":"gpt-6-luna","configured":"yes"}` ✔ |
| Live request (14:46 ET) | *Ask about this chart*, live AAPL 1m, captured candle 14:45 ET | answer, or a labelled failure that is not WAIT | OpenAI answered **HTTP 429 "You have no credits remaining"** after 4,253 ms (key accepted, no 401). Decision #2 stored as `provider_error`, choice NULL, PNG 41,267 bytes 957×585; panel shows "Provider error: no answer" with the same message ✔ (failure path) |
| Retry after credit (16:5x ET) | *Ask about this chart* | answer saved | **HTTP 500, no row**: `sqlite3.OperationalError: database is locked` at `save_decision`. A probe of 40 `BEGIN IMMEDIATE` attempts on a second connection while the live recorder ran: 3 waited > 5 s and failed. Fix: decision rows are written on the collector's single SQLite writer thread (`Collector.write`); the provider call runs off the event loop. Regression test added (backend **87 passed**) ✔ |
| Live model answer (16:56 ET) | *Ask about this chart*, live AAPL 1m, regular session | answered choice + matching probability, same values in SQLite and on the chart | Decision #3 `answered`: **WAIT (probability: 0.46)**; long 0.38, short 0.16; `confidence` 0.19 shown separately; 5,310 ms; 1,058 input tokens. SQLite (`app.cli sql`, separate process) has the same choice, probabilities and confidence; marker "WAIT 0.46" on the 14:50 ET candle; PNG on screen has the stored SHA-256 `6813572a…`; the PNG contains no decision/pinned markers ✔ (model call **live**; market data **recorded** Yahoo data) |

Observed with decision #3, recorded as found, not changed here:
- The regular-session AAPL chart ended at 14:50 ET because the Yahoo connection stayed open but delivered
  almost nothing from 14:50 to 16:52 ET (MSFT one update, BTC-USD sparse); the collector reconnected only when
  the socket dropped at 16:52 ET (`disconnected` → `gap_detected` → `recovered`). The feed status for AAPL was
  "receiving" at 16:56 ET (post-market updates on the new connection), so the context said `is_stale: false`
  while the last completed regular-session candle was about 2 h old. Both the capture time and that candle's
  time were sent in `input_json`.
- With 120 one-minute candles and a two-day price range in view, the candle bodies in the PNG are only a few
  pixels tall; the model chose WAIT with probability 0.46 (an unclear-evidence case). Zooming in before asking
  gives the model larger candles.
| Display fix | `npm test` after hiding the probability table when none were returned (the 429 row listed long/short/wait as "unavailable") | no rows for a failed request | **24 passed**; browser: decision #2 shows no probability table ✔ |

Test-double checks (constructed responses, not model output): probability matched by value when the array order
changes; 0.0 kept, missing probability shown as "unavailable"; refusal, unsupported choice, missing answer,
timeout, HTTP error, missing key and an unexpected exception each get their own status; a key-shaped string in an
error is redacted; the PNG served by `/api/decisions/{id}/image` is byte-identical to the one sent; an unreadable
image or no completed candle returns 422 and is recorded without calling the provider; observations unchanged.

## 12. Silent-connection watchdog — 2026-11-17, laptop

Problem (found with decision #3, §11): from 19:50:27 to 21:52:07 UTC the Yahoo socket stayed open (websocket
pings answered) but **no frame was received for any symbol**: per-minute receipt counts drop from ~60 per equity
and ~10 for BTC-USD at 19:49 to zero until 21:52. The collector waited for the socket to drop, so about two hours
of regular-session candles are missing. Change: `Collector._consume` closes a connection that has had no frame
for any symbol for `LMW_SILENT_RECONNECT_S` (default 90 s) while a watched market should be updating (a crypto
symbol, or NYSE in its regular session), writes a `silent_connection` feed event (last frame time, detection time,
silence, threshold) and reconnects through the normal backoff path. No rows are written for the silent interval.

| Check | Command | Expected | Observed (2026-11-17, ~17:00 ET) |
| --- | --- | --- | --- |
| Silent stream reconnects | `test_open_but_silent_connection_is_closed_and_reconnected` (scripted stream that stops yielding without closing, threshold 0.4 s) | `silent_connection` → `disconnected` → `reconnect_scheduled` → `connected`; data flows on the new connection; close reason says silent; 2 rows only | passed ✔ |
| Quiet but no market open | `test_quiet_connection_is_kept_when_no_watched_market_is_open` (1.2 s silence, threshold 0.3 s) | connection kept, no event | passed ✔ |
| Steady frames | `test_steady_frames_keep_the_connection` (frame every 0.15 s, threshold 0.5 s) | one connection, no event | passed ✔ |
| Session rule | `test_session_check_uses_crypto_and_the_nyse_regular_session` | Tue 14:50 ET equity → yes; Sunday equity → no; Sunday with BTC-USD → yes | passed ✔ |
| Backend suite | `cd backend; PY -m pytest` | all pass | **91 passed** ✔ |
| Frontend + build | `npm test`; `npm run build` | pass | 24 passed; built ✔ |
| SmokeTest | `PY scripts\smoke_test.py` | 10/10 | **10 passed** (`20261117T220151Z`) ✔ |
| Real feed, no false trigger | live backend (BTC-USD watched, so the watchdog is active), polled `/api/status` and `/api/feed/events` every 15 s from 22:01:30 to 22:04:54 UTC | same connection, frames rising, no `silent_connection` | connection 31 throughout, frames 46 → 204, 0 events ✔ |
| Real silent socket | needs Yahoo to go silent again | `silent_connection` within ~90 s, then reconnect | **not reproduced** (cannot be induced on the real stream); covered by the scripted test |

## 13. BabyBot chart assistant (In-class Activity 4) — 2026-11-19, laptop

Chat model: **Claude** (`claude-sonnet-5-5`, SDK `anthropic==2.10.0` + `docstring_parser==0.18.0`), chosen by the
student instead of the course's OpenAI Agents SDK. `assess_chart` uses the Activity 3 OpenAI Decision API flow
(`decisions/flow.py`, shared with *Ask about this chart*). History: backend RAM per conversation ID.

| Check | Command | Expected | Observed (2026-11-19, ~14:30 ET) |
| --- | --- | --- | --- |
| CHECK: course pins | `pip install openai-agents==0.24.0 openai==3.52.0 --dry-run`; wheel metadata | compatible | **conflict**: openai-agents 0.24.0 requires `websockets<17` → would downgrade 17.4 → 16.1.1 and openai 3.53.0 → 3.52.0 (0.25.0 allows `<18`). Not installed; student chose Claude |
| Install | `pip install anthropic==2.10.0` (approved) | 2 packages, no downgrades | anthropic 2.10.0, docstring_parser 0.18.0; websockets 17.4, openai 3.53.0 unchanged ✔ |
| VERIFY | `PY -c "from anthropic import Anthropic, beta_tool"`; `pip check` | import works, no conflicts | 2.10.0, `tool_runner` present; "No broken requirements found." (before and after) ✔ |
| Backend tests | `cd backend; PY -m pytest` | all pass | **101 passed** (10 in `test_agent.py`, scripted fake model + fake Decision API) ✔ |
| Frontend tests + build | `npm test`; `npm run build` | pass | 24 passed; built ✔ |
| No chat key | running app, message sent before `ANTHROPIC_API_KEY` was set | clear error, nothing saved | panel "ANTHROPIC_API_KEY not set"; message → "503: ANTHROPIC_API_KEY is not set in the project .env file" ✔ |
| Live check, run 1 | `PY scripts\babybot_check.py` (`babybot/20261119T192408Z`) | 3 questions + New chat + ambiguity + failure | **failed before any question**: the Decision API and chat panels made the chart column overflow its grid row and cover the replay bar ("Last hour" not clickable). Fixed: `.chart-col` scrolls inside its row, `.workspace` clips, chat panel fills its column |
| Live check, run 2 | same (`babybot/20261119T192514Z`) | same | **failed**: Anthropic HTTP 400 "Your credit balance is too low to access the Anthropic API" on Q1 and Q2 (key accepted; app showed the 502 message and kept the history unchanged ✔). Second replay seek timed out: the newest recording was 3 min long; the script now uses the AAPL recording with the most data and reports HTTP errors as one failure |
| Live check with model calls | same, after Anthropic API credit is added | all checks pass; screenshots saved | **pending** (no Anthropic API credit) |

Test-double checks (constructed model turns, not model output): both tools registered with descriptions and empty
input schemas (the capture is bound by the backend); a rule question runs only `read_decision_rules` and no
Decision API request; an assessment returns the same row the chart uses; two `assess_chart` calls in one message
run one decision; the second message's CTX lists the earlier assessment (chart time, choice, probability) and the
history; a New chat conversation and a different data mode see none; a Decision API timeout comes back as a
failure, not WAIT; no capture → tool error; a model failure returns 502 with key text redacted and leaves the
history unchanged; missing key 503, busy conversation 409, bad ID 400, bad timeframe 400.

## 14. Watchlist agents (In-class Activity 5) — 2026-11-19, laptop

Agents: **Claude** (`claude-sonnet-5-5`) for the Scanner Agent and the Decision Agent (no new dependency; the course
uses the OpenAI Agents SDK). `assess_chart` is the Activity 3 Decision API flow. Schema v3 adds
`watchlist_captures` (local database upgraded in place on start; existing rows untouched).

| Check | Command | Expected | Observed (2026-11-19, ~14:45 ET) |
| --- | --- | --- | --- |
| Backend suite | `cd backend; PY -m pytest` | all pass | **114 passed** (13 in `test_watchlist.py`; synthetic five-ticker recording; agents and Decision API are test doubles) ✔ |
| Frontend + build | `npm test`; `npm run build` | pass | 24 passed; built ✔ |
| SmokeTest | `PY scripts\smoke_test.py` | 10/10 | **10 passed** (`20261119T194437Z`) ✔ |
| Evidence in the app | built-in browser, *Watchlist agents →*, cutoff 19:37 then 19:38 UTC, *Run once* | 5 recorded tickers frozen with bars, IDs and images | AAPL, BTC-USD, MSFT, NVDA, SPY all `ready` (real recorded data, labelled "Recorded"); `AAPL-20261119T1938Z` image 1434×877 shows 1-minute candles to 19:37 UTC with closes 350.32 → 350.18 as in the table ✔ |
| Agent run in the app | same | scanner + decision results | **not run**: Anthropic HTTP 400 "credit balance is too low" at the first model call. Logged as "Cycle failed: BadRequestError …", 1 model call counted, status "Failed", rows "Ready", panel "The scan did not complete" ✔ (failure path). Display fix made here: rows no longer read "Skipped" after a failed scan |
| Live agent run with model calls | *Run once* with "Any rise" and with a higher threshold; *Start*/*Stop* | WAIT/LONG/SHORT for a selected chart; empty scan with no Decision API call | **pending** (no Anthropic API credit) |

Activity verification table, covered with labelled synthetic data and test doubles (`test_watchlist.py`):

| Case | Observed in the tests |
| --- | --- |
| No candidate | min rise 0.50: empty shortlist, cycle completed, no Decision API call, log ends "No candidates met the scan condition. No Decision API call." |
| Scanner selects AAPL, Decision API returns WAIT | AAPL +0.35 (354.65 → 355.00) selected; `WAIT (probability: 0.46)`, chart time 15:05, candle 15:04; 5 calls counted (2 scanner, 2 decision agent, 1 Decision API); the saved image is what was sent; the same capture ID on retrieval, tool calls and the recorded result |
| Wrong ticker or snapshot | MSFT with AAPL's capture ID and an unknown capture ID rejected and logged; also a flat close (not more than 0) and a stale row |
| Same capture ID twice | rejected as a duplicate before any assessment (one Decision API call) |
| Evidence or tool unavailable | stale SPY ("last available bar ended at 15:02 UTC") and missing TSLA logged; Decision API HTTP 500 logged as an error with no assessment; no captures for a cutoff → 409; scanner that skips `read_watchlist` → failed |
| Replay cutoff advances | cycles at 15:05 and 15:06 each report their own chart time and last candle; an observation that arrived after the cutoff is excluded; a saved capture is unchanged by re-preparing or later data |
| Stop during a run | slow Decision API (1 s) + Stop: result labelled late, no completed assessment, session stopped, next cycle 409 |
| Session limit reached | limit 3: scanner (2) + decision agent (1) use it; the Decision API call is refused; state `limit_reached`; next cycle 409 |
| Repeated delivery | two `assess_chart` calls in one turn: one Decision API call, one duplicate logged, one assessment |

## 15. Part 4.2 — indicators, paper trading, backtesting (2026-11-19/20, laptop)

Code: `backend/app/indicators/` (SMA, rolling range, crossover; batch and incremental), `backend/app/paper/`
(execution engine, live trader, backtest), `backend/app/api/part42.py`; Vue `IndicatorBar`, `PaperPanel`,
`BacktestView`. Schema v4 adds `indicator_configs`, `chart_settings`, `paper_*` and `backtest_runs` (the local
database was upgraded in place; existing rows untouched). No new application dependency; pandas (already installed
with yfinance) is used only as the test reference. Playwright's ffmpeg (v1013, approved download, outside the
project) records the video.

### Indicators (prompts 9A, 9B)

| Check | Command / place | Expected | Observed |
| --- | --- | --- | --- |
| Course hand calculation | `test_course_hand_calculation` | closes 13, 10, 7, 13, 19, 7, 1, windows 2/3: 3rd 8.5 / 10; 4th tie 10; 5th up 16 / 13; 6th tie 13; 7th down 4 / 9 | exactly these values and signals ✔ |
| Trusted reference | `test_sma_and_crossovers_match_pandas_reference` (500 synthetic closes; windows 5/20 and 3/8) | pandas `rolling().mean()`; side = sign(short − long), ties carried forward | every value within 1e-9 (ours is exact `Decimal`); identical crossover lists ✔ |
| Batch vs incremental | `test_incremental_equals_batch_including_warmup_gaps` (300 closes, 3 window pairs) | streaming SMA/crossover = batch, incl. warm-up gaps | identical ✔ |
| Batch vs replay, one candle at a time | `test_replay_one_candle_at_a_time_matches_batch` | values from observations up to each replay cursor = final batch; a completed value never changes later | identical; crossovers at each step = prefix of the final list ✔ |
| Unfinished candle | `test_unfinished_candle_never_produces_a_confirmed_crossover` | forming 8th minute (price 40) excluded at 15:07:40; used once it ends | only 15:04 up / 15:06 down while forming; 15:07 up (20.5 > 16) only after 15:08:00 ✔ |
| Range example (9B) | `test_course_range_example_and_validation` | (12,9), (15,10), (13,11): Range 2 = 5 and Range 3 = 6 at the third candle | 5 and 6 ✔; windows 0, −1, 2.5, "x", 501 and short ≥ long rejected with messages ✔ |
| Configs in SQLite (9B) | `test_range_indicators_through_the_api_and_after_restart` | two configs survive a new backend; window 0 → 400; duplicate name → 400 | ✔ |
| Browser (SmokeTest) | NVDA hand-example fixture, MSFT range fixture | legend SMA 2 = 4.000, SMA 3 = 9.000; crossovers up 10:04 ET, down 10:06 ET; Range 2 = 5.000, Range 3 = 6.000; window 0 explained, both indicators kept; configs back after reload | all ✔ (`smoke/20261120T010427Z`, screenshots 05, 06) |
| Real data (built-in browser) | live AAPL 1m, SMA 5/20 | lines and ▲/▼ markers drawn from Python values | 263 completed candles, 9 crossovers; legend SMA 5 349.752 / SMA 20 349.957 at 14:48 ET ✔ |

How unfinished candles are handled: Python receives every candle but uses only those whose interval has ended by
the clock in use (wall clock live, replay clock in replay, the candle's end in the backtest). A forming candle has no
SMA value ("n/a: forming" in the legend), is not drawn on the SMA lines and cannot produce a crossover; its
crossover, if any, appears once the candle has ended.

### Paper account (prompts 9C, 9D)

| Check | Command / place | Expected | Observed |
| --- | --- | --- | --- |
| 9C sequence | `test_course_9c_buy_sell_close_retry_and_empty_sell` | $1,000: buy 4 @ 100 → $600 / 4; sell 1 @ 110 → $710 / 3; close @ 105 → $1,025 / 0; retry → same order; empty sell rejected; exactly 3 fills after reopening | ✔ |
| 9D P&L rows | `test_course_9d_profit_and_loss_rows` | course table 600/4/0/0/0 · 600/4/0/40/40 · 710/3/10/30/40 · 710/3/10/−15/−5 · 1025/0/25/0/25 | identical ✔; reprocessing a valuation event keeps one row ✔ |
| Average cost, unavailable valuation | `test_average_cost_partial_sale_and_unavailable_valuation` | 2 @ 100 + 2 @ 110 → avg 105; sell 1 @ 120 → realized 15, remaining avg 105; no price → "unavailable" | ✔ |
| Fill rules | `test_fill_rules_pending_next_price_repeats_and_cash_recheck` | no fill from a price known before submission, an exact repeat or an invalid frame; one fill even if reprocessed; cash rechecked at fill | ✔ |
| API + restart | `test_paper_api_with_the_synthetic_test_feed` | same sequence over HTTP; hold/wait create no order; reused request_id with a different order → 409; test feed refused when off | ✔ |
| Browser (SmokeTest) | SPY, synthetic test feed | UI cash/shares after each step; rejection message; retry; SQLite (separate process) fills and fill P&L rows; UI P&L rows = SQLite rows; after a backend restart cash $1,025 and 3 fills | all ✔ (`smoke/20261120T010427Z`, screenshot 07) |
| Real data | live paper account, buy 2 AAPL after hours (00:54 UTC on 20 Nov) | pending until the next observed AAPL price | filled 2 @ 350.82 by observation #101371 (the first AAPL arrival after submission); cash 10,000 → 9,298.36 ✔ |

### Backtest

| Check | Command / place | Expected | Observed |
| --- | --- | --- | --- |
| Decision time and fill | `test_decisions_at_candle_end_and_fills_at_the_next_price` | up-cross on 15:04 decided at 15:05:00, filled at 15:05:05 at 7.5 (next price, not the 19 close); round trip −$50 | ✔; P&L rows fill / valuation 7 / valuation 1 / fill ✔ |
| Batch on final candles | `test_signals_match_batch_on_the_final_candles` | recorded decisions = batch SMA/crossovers | ✔ |
| No look-ahead | `test_no_look_ahead_future_data_does_not_change_earlier_decisions` | a different future leaves earlier decisions and fills unchanged | ✔ |
| Late arrival | `test_late_arrival_after_a_decision_does_not_change_it` | a 15:04 row arriving at 15:05:40 does not change the 15:04 decision | ✔ (close 19, signal up) |
| API | `test_backtest_api_saves_and_reloads_a_run` | saved and reloadable; invalid windows/period → 400 | ✔ |
| Browser (SmokeTest) | NVDA fixture, SMA 2/3 | page = saved run; buy fills at 7 (next price); the close decided at 10:07 stays pending (no later price) | ✔ (screenshot 08) |
| Real data | AAPL 2026-11-19 19:06–00:31 UTC, SMA 5/20, 10 shares, $10,000 (3,313 recorded arrivals, 0.6 s) | trades and metrics | 43 candles decided, 2 crossovers: buy 10 @ 349.20 (19:21:01), sell 10 @ 349.96 (19:43:00); realized +$7.60 (+0.08 %), max drawdown 0.07 %, exposure 48.8 %; buy & hold +0.23 % |

Two backtest bugs were found by these tests and fixed before the results above: a candle that ended at the end of
the period with no later arrival was never decided (now decided at the period end), and decisions first reused SMA
values frozen at earlier candles, so a late revision would not have reached later decisions (now each decision
recomputes from the candles as known at that moment).

### Suites, browser tests, CI, video

| Check | Command | Expected | Observed |
| --- | --- | --- | --- |
| Backend suite | `cd backend; PY -m pytest` | all pass | **131 passed** ✔ |
| Frontend | `npm test`; `npm run build` | pass | 24 passed; built ✔ |
| SmokeTest | `PY scripts\smoke_test.py` | 27/27 | `20261120T005913Z`: 25/27 — two script errors (expected a round trip the 7-candle fixture cannot complete; a click intercepted). `20261120T010055Z`: failed waiting for SMA 3 — a real race: an older indicator response (from before *Apply*) could overwrite a newer one; fixed with a request sequence number in `App.vue`. Then `010141Z`, `010251Z`, `010338Z`, `010427Z`, `011349Z`: **27 passed** ✔ |
| GitHub Actions | push | backend, frontend, SmokeTest (Chromium) | **passed** on `83273c2` (run [44672337534](https://github.com/Kelvin-prog-stu/ist402-live-market-workstation/actions/runs/44672337534), 2026-11-20 04:08 UTC): backend 49 s, frontend 11 s, smoke 1 m 2 s ✔ |
| Video | `PY scripts\part42_video.py` | 30–60 s | `part42-video-20261120T011438Z/part42-demo.webm`, **48.8 s**, 1280×720 VP9; captions drawn in the page and in `captions.srt` ✔ |

## 16. Part 4.3 — AI-assisted trading bot, vision, chat and voice (2026-12-01/02, laptop)

Code: `backend/app/trading/` (snapshot, questions, service, checks, bot, voice, fake), `backend/app/api/trading.py`,
`backend/app/agent/openai_chat.py`, BabyBot's third tool; Vue `TradingBotPanel`, `lib/voice.js`, `ChartAdapter.captureAt (lib/chart.js)`.
Schema v5 adds `trade_snapshots`, `trade_decisions`, `trade_bots`, `trade_executions` (the local database was upgraded
in place on 2026-12-02 04:11 UTC; a copy of the v4 file was kept outside the project first). No new dependency: the
installed `openai==3.53.0` already has `client.decisions`, `client.responses` and `client.live`. The chat agent and
watchlist agents moved from Claude to OpenAI Responses (`gpt-5.6-terra`) at the student's choice (the Anthropic
account had no credit: `400 credit balance is too low`, 2026-12-02 04:03 UTC). `anthropic` stays installed only for
the `@beta_tool` decorator that describes the tools.

**Labels used below.** MOCKED = scripted provider (`ScriptedDecisions`, `FakeLive` or a local chat double); LIVE =
real OpenAI request. SYNTHETIC = test-feed prices; RECORDED = real Yahoo Finance data captured by this workstation.

### Mocked checks (pytest, `backend/tests/test_trading.py`, SYNTHETIC prices)

| Check | Expected | Observed |
| --- | --- | --- |
| Snapshot (prompt 10) at the course 9A candle | close 19, SMA 2 = 16, SMA 3 = 13, crossover up, cash 1000, 0 shares, buy 4 x 19 = 76; earlier candle incomplete ("SMA 3 needs 3") | ✔ |
| Three review cases (prompt 11) | agreed buy eligible; reviewer rejection not eligible; buy of 100 x 19 = 1900 with cash 1000 accepted by both roles but refused by Python (`cash_covers_buy`); reviewer received the analyst's actual choice and backend facts; no order | ✔ |
| Invalid answers / unavailable service | malformed (no answers) and unsupported choice -> `invalid_answer`; refusal -> `refusal`; `timeout`; `provider_error`; reviewer timeout -> `review_timeout`; reviewer missing answer -> `review_invalid_answer`; incomplete snapshot -> `missing_input` with no model call; a valid WAIT is a decision; none eligible; no orders | ✔ |
| Chart question (prompt 10A) | the provider double received a decodable PNG whose sha256 equals the saved capture (analyst and reviewer); crossover mismatch, "unreadable", "insufficient" and a missing crossover answer are ineligible; corrupt image -> 422 "Recapture" with an `invalid_image` row; no order | ✔ |
| Automation (prompts 12, 14) | $1,000, buy 4 @ 100 -> $600; same candle again -> "already handled"; re-applying the decision -> duplicate; sell 1 @ 110 -> $710; vetoed close skipped; close 3 @ 105 -> $1,025, 0 shares, realized 25, unrealized 0, 3 fills, P&L row names the AI decision; wait -> no order; after Stop an eligible buy is skipped "automation is stopped"; after a backend restart the first decision is still a duplicate | ✔ |
| Rechecks | automation without an image -> failed analysis, skipped; a 600 s old decision -> skipped "decision is 600 s old" | ✔ |
| Voice (prompt 13, `FakeLive`) | session created with the stored record as developer input and instructions to name missing evidence; unknown decision 404; empty SDP 422; provider failure 502 with the reason; not configured 503; no orders | ✔ |
| Chat grounding | the Responses adapter maps messages, tools and function calls both ways; the chat agent's `read_workstation_activity` returns the account (cash 1000) and the latest decision (buy, no bot outcome) | ✔ |

### Suites and SmokeTest (MOCKED model, SYNTHETIC prices, real Edge, SQLite read by a separate process)

| Check | Command | Expected | Observed |
| --- | --- | --- | --- |
| Backend suite | `cd backend; PY -m pytest` | all pass | **140 passed** (131 + 9 new) ✔ |
| Frontend | `npm test`; `npm run build` | pass | 24 passed; built ✔ |
| SmokeTest (prompt 14) | `PY scripts\smoke_test.py` | 38/38 (27 earlier + 11 Part 4.3) | `20261202T040701Z`: 34/36 — **my test expectation was wrong**: the fill at 107 made the 10:13 candle a down-cross, the script's scripted chart reading said "none", so the app correctly blocked the close (`chart_matches_python`) and the script then timed out. Script fixed (scripted reading "down"). That run's evidence folder was deleted by mistake (by me, while tidying); this description comes from its console output. `20261202T040910Z` and `20261202T041811Z`: **38 passed** ✔ (two consecutive runs, each with a fresh disposable test account); `20261202T045048Z` after the capture fixes found live: **38 passed** ✔ |
| Clean copy | tracked + new files copied to an empty folder (no `.env`, no evidence); `pytest`, `npm ci`, `npm test`, `npm run build` | pass | all passed; `.env` not present in the copy ✔ (a clone of the pushed commit is checked after the push, below) |

The Part 4.3 SmokeTest steps: *Ask about chart* on NVDA -> at the model boundary the PNG is decodable and identical
to the saved capture, the snapshot is NVDA 2026-11-09 15:09 UTC; BUY / accept / eligible / "crossover none vs Python
none" on screen = SQLite; fill count unchanged; a provider failure shows `provider_error`, not eligible. Then *Start
paper automation* (buy 4, sell 1, $1,000): buy 4 @ 100, a duplicate market event and re-applying the decision add no
fill, sell 1 @ 110, a vetoed close is skipped with no fill, close 3 @ 105 -> $1,025 on screen and in SQLite, $25
realized, $0 unrealized, 3 fills each linked to its decision ID; *Stop* -> a new completed candle places no order.
Screenshots 09-11 in each run folder.

### Live provider observations (RECORDED Yahoo data, LIVE OpenAI calls, SIMULATED paper account)

All on 2026-12-02 UTC with the real workstation (`scripts/dev.py`, live Yahoo feed). BTC-USD was used because it
trades around the clock (the US stock market was closed). Because one BTC costs about $60,000, a separate simulated
account "AI bot account" ($100,000, kind live) was created for the bot; the student's original paper account was not
used.

| Time (UTC) | What | Observed |
| --- | --- | --- |
| 04:04 | Chat, `POST /api/chat` "What is in my paper account right now…" (LIVE `gpt-5.6-terra`) | called `read_workstation_activity`; replied cash 9298.36, 2 AAPL at average 350.82, fill 2 @ 350.82 on 2026-11-20 00:55:53 UTC, "No AI bot decisions are recorded" — **matches SQLite** ✔ (2,043 input / 122 output tokens) |
| 04:12 | Decision #1, *Ask about chart* BTC-USD 04:11 | `missing_input`: "SMA 20 needs 20 completed candles (have 1)" (the live view keeps 7 days; BTC recording had just restarted). **No model call**, not eligible ✔ |
| 04:13 | Voice with the browser pane (microphone blocked) | "Microphone unavailable: permission denied"; microphone indicator off; Start offered again ✔ |
| 04:14 | Voice connection test (LIVE `gpt-live-1.1`), browser WebRTC offer with a silent generated track | `POST /api/voice/sessions` 201, session `live_u2_…`; peer connection `connected`; remote audio track received; `session.started` then `session.closed` after `session.close` ✔ |
| 04:14 | Failed connection (LIVE): invalid SDP | HTTP 502 `{"status": "provider_error", "message": "Voice session failed: HTTP 400: Failed to parse offer…"}` ✔ |
| 04:32 | Decision #2, *Ask about chart* BTC-USD 04:31, PNG 957x585 (LIVE `gpt-6-luna` x2, 1.6 s) | analyst **BUY** (0.53), crossover **none** (Python none), evidence **insufficient**; reviewer **accept**; Python: not eligible (`chart_evidence_sufficient`); no order. Inspecting the PNG showed the model was right that the long SMA line was barely drawn (only ~20 candles) — and showed a leak: the live last-price label (a price **after** the cutoff) was in the image. **Fixed**: the capture now hides the last-price label and line |
| 04:33–04:41 | Paper automation, BTC-USD, buy 1 / sell 1 (LIVE, 0.7–1.1 s per decision) | #3 04:33 **BUY** 0.84, accept, eligible -> order -> **filled 1 @ 60,062.50** (observation #113704; cash 100,000 -> 39,937.50) ✔; #4 04:34 HOLD accept -> no order ✔; #5 04:35 and #6 04:36 BUY -> reviewer **reject_insufficient_cash**, Python `cash_covers_buy` failed (39,937.50 < 1 x ~60,100) -> skipped ✔; #7 04:40 HOLD -> no order; #8 04:41 HOLD, evidence insufficient -> skipped |
| 04:37–04:39 | Automation stall (**bug found**) | no decisions for three candles: the page was not visible and the browser paused `requestAnimationFrame`, so the chart capture never finished. **Fixed** with a timer fallback in `captureAt`; afterwards #7-#11 ran on time |
| 04:42–04:48 | Video runs (below) | #9 04:42 HOLD 0.72 accept, evidence insufficient -> skipped; #10 04:44 HOLD 0.68 accept, eligible -> no order; #11 04:47 HOLD 0.91 accept, evidence insufficient -> skipped. Chat (LIVE) in each run quoted the latest decision, its outcome and the account (cash 39,937.50, 1 BTC-USD at 60,062.50) ✔ |
| 04:48 | Voice (LIVE `gpt-live-1.1`) in the video, question = **SYNTHESIZED** speech (`docs/evidence/voice/questions.wav`, OpenAI TTS) used as Edge's microphone | heard (transcript): "What did the agents decide for this symbol?" -> "For BTC-USD, the analyst proposed a hold with probability 0.91, and the reviewer accepted that." — matches decision #11 in SQLite ✔. An earlier test run (decision #1) answered "Nothing was executed — no order, no fill. The decision wasn't eligible because snapshot_complete, analyst_answer, and reviewer_accepted all failed." ✔ |

Account after the live runs: "AI bot account" cash 39,937.50, 1 BTC-USD at 60,062.50 (open, simulated), 1 fill;
automation stopped. The student's live-microphone check (prompt 13 with a person speaking) is recorded below when done.

**Student live-microphone check (prompt 13):** pending — to be done by the student on localhost with a real microphone
and speaker.

### Video

`PY scripts\part43_video.py` -> `part43-video-20261202T044718Z/part43-demo.webm`, **57 s**, 1280x720, real time, no
edits, captions in the page and in `captions.srt`. LIVE: Yahoo prices, analyst + reviewer with the chart PNG, chat,
GPT-Live voice. SIMULATED: the paper account. SYNTHESIZED: the voice question audio. The recording has no sound
track; the spoken answer is shown as the live transcript. An earlier recording ran 77 s (Playwright counts the page
set-up before the first caption) and was deleted; the script now opens the recorded page only when the demo starts.

### GitHub Actions and clean clone

| Check | Command | Expected | Observed |
| --- | --- | --- | --- |
| GitHub Actions | push of `85bf783` (2026-12-03) | backend, frontend, SmokeTest (Chromium, MOCKED models) | **passed**: run [47265151872](https://github.com/Kelvin-prog-stu/ist402-live-market-workstation/actions/runs/47265151872) — frontend 14 s, backend 51 s, smoke 1 m 28 s ✔ |
| Fresh clone | `git clone` of the pushed repository into an empty folder (no `.env`); `PY -m pytest`; `npm ci`; `npm test`; `npm run build` | all pass | at `85bf783`: no `.env`; backend tests passed; 24 frontend tests passed; built ✔ |

### Layout update after submission (2026-12-04 UTC)

The student found the dashboard cramped at a large zoom level (the page was locked to the window height, so the chart
shrank and the AI bot panel was hidden in a small scroll area). The page now scrolls, the chart has a fixed height
(62 % of the window, 380-760 px), a sticky section bar jumps to Chart / AI trading bot / Paper account / Chart question
(Activity 3) / Replay & logs, the AI bot panel sits directly under the chart with the bot account and voice controls
always visible (latest decision preselected), and the chat column stays in view. SmokeTest after the change:
`20261204T042314Z` **38 passed** ✔; frontend 24 tests and build ✔. Not part of the submitted commit `85bf783`.
