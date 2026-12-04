# Live Market Workstation

IST 402 · Assignment 4 · **Part 4.1 — Market Data and the Dashboard**

A local client-server application that records **real Yahoo Finance stream updates** into SQLite, forms honest
one-minute candles and volume from them, pushes updates to a Vue dashboard over a FastAPI WebSocket, and replays
what the application knew at any moment.

The signature interaction: **click a candle** → an inspector shows the exact observations behind it (with their
source and receipt times, duplicates and corrections that were excluded, and the volume arithmetic) → open any
observation's **SQLite row** → **replay that interval**.

- **Users:** the student (and graders) reviewing live market data handling; later, the student's futures workstation.
- **What it does today:** live capture, candles/volume (1m, 5m, 15m, 1h, 1D), feed/recording status, candle
  inspection, SQLite evidence, replay under a controlled clock, induced-failure tests.
- **Out of scope for Part 4.1:** indicators, paper trading, decisions/agents (later course parts), broker access.

> Data notice: candles are aggregated locally from *sampled* stream updates. They are not exchange tick data,
> and Yahoo does not report its delay in the stream (the dashboard shows the measured receipt lag instead).

## Stack and verified versions

| Layer | Technology | Version verified 2026-11-11 |
| --- | --- | --- |
| Backend | Python, FastAPI, uvicorn[standard] | 3.12.10, 0.162.4, 0.54.0 |
| Market data | yfinance `AsyncWebSocket` (wss://streamer.finance.yahoo.com/?version=2), websockets, protobuf | 1.8.0, 17.4, 7.36.2 |
| Storage | SQLite via Python `sqlite3` (WAL, `synchronous=FULL`) | bundled with Python |
| Frontend | Vue 3 + Vite, TradingView Lightweight Charts™ | 3.5.44, 8.3.7, 5.2.1 |
| Tests | pytest, httpx, vitest, Playwright (drives installed Edge) | 9.2.0, 0.28.1, 5.0.5, 1.65.0 |

Exact backend pins: `backend/requirements.txt` (runtime), `backend/requirements-dev.txt` (tests),
`backend/requirements.lock.txt` (every transitive package). Frontend pins: `frontend/package.json` +
`package-lock.json`. Prerequisites found on the development computer: Windows 11 Home, Python 3.12.10,
Node.js 24.19.0, npm 11.17.0, Git 2.55, Microsoft Edge 157, ffmpeg 9.0.2 (optional, for the evidence video).

## Folder map

```
live_market_workstation/
├─ README.md · AGENTS.md · CLAUDE.md · .env.example · .gitignore
├─ report.md          Canvas report for Part 4.3 (earlier parts: docs/report-part-4-1.md, docs/report-part-4-2.md)
├─ AI-USE.md          tool and model disclosure
├─ backend/
│  ├─ app/            FastAPI app (provider, storage, aggregation, live, replay, api, cli)
│  ├─ data/           sample-candles.csv (course synthetic sample)
│  ├─ tests/          pytest suite + fixtures (synthetic, plus 3 labelled captured Yahoo frames)
│  └─ requirements*.txt · pytest.ini
├─ frontend/          Vue dashboard (src/components, src/lib, src/styles)
├─ docs/
│  ├─ design-pipeline.md   data flow, schema, contracts, rules
│  ├─ verification.md      checks with expected and observed results
│  ├─ evidence-log.md      curated evidence log (changes, prompts, files, observations, decisions)
│  ├─ presentation-notes.md  two-minute walk-through and expected questions
│  └─ evidence/            smoke-test runs, live capture (screenshots, video, evidence.json)
├─ prompts/           course prompts 01–14, the Part 4.1 master prompt (00), activity-3-decision-api.md
├─ handoffs/          create-handoff.md, current.md
├─ scripts/           dev.py, smoke_test.py, capture_evidence.py, source_manifest.py, services.py
└─ runtime/           market.sqlite3 (created on first start; git-ignored)
```

## Setup (first time)

Run from the project folder. Commands are shown for Windows PowerShell; on macOS/Linux use
`.venv/bin/python` and `source .venv/bin/activate`.

```powershell
# 1. Python environment (any Python 3.12; this machine uses a venv outside OneDrive)
python -m venv C:\Users\Admin\.venvs\live-market-workstation      # or: uv venv ...
C:\Users\Admin\.venvs\live-market-workstation\Scripts\python.exe -m pip install -r backend\requirements-dev.txt

# 2. Frontend packages (exact versions from package-lock.json)
cd frontend; npm ci; cd ..

# 3. Database (idempotent; creates runtime\market.sqlite3 and never deletes data)
cd backend; C:\Users\Admin\.venvs\live-market-workstation\Scripts\python.exe -m app.cli init-db; cd ..
```

Below, `PY` means the venv's Python (`C:\Users\Admin\.venvs\live-market-workstation\Scripts\python.exe`).

macOS / Linux (clean clone):

```bash
python3 -m venv .venv && .venv/bin/python -m pip install -r backend/requirements-dev.txt
(cd frontend && npm ci) && (cd backend && ../.venv/bin/python -m app.cli init-db)
.venv/bin/python scripts/dev.py                         # then open http://127.0.0.1:5173
.venv/bin/python scripts/smoke_test.py --browser chrome # or: .venv/bin/python -m playwright install chromium
                                                        #     and use --browser chromium
```

## Start and stop

**One command (both services):**

```powershell
PY scripts\dev.py            # FastAPI on http://127.0.0.1:8000, Vite on http://127.0.0.1:5173 — Ctrl+C stops both
```

Then open **http://127.0.0.1:5173**.

**Or each service in its own terminal:**

```powershell
cd backend;  PY -m uvicorn app.main:app --host 127.0.0.1 --port 8000     # stop with Ctrl+C
cd frontend; npm run dev                                                   # stop with Ctrl+C
```

The Vite dev server forwards `/api` and `/ws` to FastAPI (course prompt 2). After `npm run build`, FastAPI also
serves the built dashboard itself at http://127.0.0.1:8000/. Both bind to 127.0.0.1 only.

Replay-only backend (no Yahoo connection, for reviewing recordings): set `LMW_LIVE=0` before starting uvicorn.

## Configuration

Copy `.env.example` to `.env` only to change defaults. The live dashboard needs **no credentials**; only the
optional Decision API needs `OPENAI_API_KEY` (kept in the git-ignored `.env`, never in code or the frontend).

| Variable | Default | Meaning |
| --- | --- | --- |
| `LMW_DB_PATH` | `runtime/market.sqlite3` | SQLite file (relative paths are relative to the project folder) |
| `LMW_SYMBOLS` | `AAPL,MSFT,NVDA,SPY,BTC-USD` | bounded watchlist (max 8; supported: AAPL MSFT NVDA TSLA SPY QQQ BTC-USD ETH-USD) |
| `LMW_LIVE` | `1` | `0` = replay-only backend |
| `LMW_QUIET_AFTER_S` / `LMW_STALE_AFTER_S` | `15` / `60` | per-symbol quiet/stale thresholds while connected |
| `LMW_UNAVAILABLE_AFTER_S` | `30` | disconnected this long → unavailable |
| `LMW_BACKOFF_INITIAL_S` / `LMW_BACKOFF_MAX_S` | `1` / `30` | reconnect backoff (doubling, ±20% jitter, capped) |
| `LMW_SILENT_RECONNECT_S` | `90` | connected but no frame for any symbol this long while a watched market is open (crypto, or NYSE regular session) → `silent_connection` event and reconnect; `0` = off |
| `LMW_ADMIN_CONTROLS` | `1` | induced-failure test buttons (accepted from this computer only) |
| `LMW_ALLOWED_ORIGINS` | localhost:5173/8000 | pages allowed to open the WebSocket |
| `OPENAI_API_KEY` | not set | Decision API key (In-class Activity 3); `/api/health` shows only `configured: yes/no` |
| `ANTHROPIC_API_KEY` | not set | BabyBot chat model key (In-class Activity 4); `/api/health` shows only `configured: yes/no` |
| `LMW_AGENT_MODEL` / `LMW_AGENT_TIMEOUT_S` | `claude-sonnet-5-5` / `60` | BabyBot's Claude model and per-call timeout |
| `LMW_TEST_FEED` | `0` | `1` enables a localhost-only SYNTHETIC price feed for disposable test databases with the live feed off (SmokeTest, video) |
| `LMW_DECISION_MODEL` / `LMW_DECISION_TIMEOUT_S` | `gpt-6-luna` / `30` | model for `POST /v1/decisions` (the only one it supports) and the request timeout |

## Using the dashboard

1. **Live:** pick an instrument and timeframe. *Regular* shows the NYSE regular session (09:30–16:00 ET, official
   holidays/early closes). *All* includes pre-market, after-hours and overnight updates. Outside the regular
   session, choose *All* to see live candles (overnight equity updates carry **no volume**, shown as unknown).
2. **Header:** last price and its source time, **source age** (now − provider timestamp), **received** (now − backend
   receipt), provider delay (unknown), and three separate statuses: *Upstream* (Yahoo), *Browser link*
   (this page ↔ FastAPI heartbeat) and *Recording* (SQLite commits).
3. **Inspect:** click a candle (or focus the chart and use ←/→, Home/End; `L` jumps to latest). The drawer shows
   values with the observation that set each of O/H/L/C, completion, coverage, provenance, aggregation version,
   contributing and excluded observations, revision history and the SQL that reproduces the candle.
   Click any `#obs` to see its stored SQLite row. *SAMPLE · synthetic CSV* shows the course CSV via `/api/history`.
4. **Replay:** choose a recording and range in the replay bar (or *Replay this interval* in the inspector). Play,
   pause, step to the next arrival, change speed, seek, *Return to live*. Arrivals are applied in recorded order at
   their original receipt times; live collection continues independently.
5. **Induced failure tests:** *Details → Diagnostics & tests* → *Induce upstream outage* (closes the real Yahoo
   socket; reconnects hit an unreachable local port) or *Induce recording failure* (makes SQLite writes fail).
   Both are labelled "induced test" in the feed events.
6. **Decision API (In-class Activity 3):** below the chart, *Ask about this chart* captures the visible chart as a
   PNG and sends it through `POST /api/decisions` to OpenAI `POST /v1/decisions`. The model receives the image,
   a small context object (ticker, interval, last completed candle, `is_stale`, volume status) and the chart
   limitations; **no candle prices or volumes**. The panel shows the choice (`LONG`/`SHORT`/`WAIT`) with the
   probability whose value matches it (or "unavailable"), all option probabilities, the exact question sent and
   the PNG. Answered decisions are marked on their captured candle. Refusals, timeouts and errors keep their own
   status and are never shown as WAIT. Every press is saved in the SQLite `decisions` table. **No trade is placed.**
   To change what is asked, edit `backend/app/decisions/question.py` (A: shared instructions, B: choices and
   their descriptions, C: added choices such as hold/exit). *How a decision request flows* shows the path.
7. **Chart assistant · BabyBot (In-class Activity 4):** the panel on the right is a chat agent (Claude,
   `claude-sonnet-5-5`) with two tools: `read_decision_rules` (the LONG/SHORT/WAIT rules from
   `backend/app/decisions/question.py`) and `assess_chart` (one Decision API request for the chart on screen,
   the same flow and row as *Ask about this chart*). The chart is captured when a message is sent; it goes to
   the Decision API only if BabyBot calls `assess_chart`, and BabyBot itself never sees the image. Each reply has
   an expandable *Tool calls* record with the returned results. An assessment updates the Decision API panel and
   the chart marker from the same decision row, unless the chart changed while waiting. Unclear requests such as
   "Should I wait?" get a clarifying question instead of a tool call. **History** is kept in backend RAM per
   conversation ID: the next message retrieves it (earlier messages, tool results and assessments of the same
   ticker and data mode), *New chat* or a page reload starts a new conversation, and a backend restart clears
   all conversations. Decision rows stay in SQLite. Analysis only; no orders.
8. **Watchlist agents (In-class Activity 5):** *Watchlist agents →* below the chart. Pick a replay cutoff (a
   recorded UTC minute), a minimum close rise and a candidate limit. *Run once* freezes the watchlist at that
   cutoff (for each ticker the two one-minute bars completed before it, from observations received by then,
   plus the chart image rendered by the dashboard; status ready / stale / missing; capture ID such as
   `AAPL-20261119T1938Z`; stored once in `watchlist_captures` and never changed), then a **Scanner Agent**
   (`read_watchlist`, `submit_shortlist`) selects charts whose second close exceeds the first by more than the
   minimum rise. The backend validates the shortlist (ticker, capture ID, ready, condition, duplicates, limit)
   and runs a **Decision Agent** (`read_decision_rules`, then `assess_chart` on that capture's saved image) for
   each accepted candidate. *Start* repeats at successive minutes with the interval, maximum cycles and session
   call limit from *Monitor settings* (agent model requests and Decision API calls both count); *Stop* starts
   no new work and labels a result still in flight as late. The table, chart panel and activity log show the
   evidence, each tool result beside its own chart, and rejected, failed, duplicate and late results.
   Sessions are kept in backend RAM; captures and decision rows are in SQLite. Analysis only; no positions.

## Part 4.2 — indicators, simulated trading, backtesting

**SMA crossover (prompt 9A).** The bar above the chart sets the short and long windows (whole numbers, short <
long; saved in SQLite). Python averages the closes of the last N **completed** candles (exact decimals) and returns a
value or a warm-up gap per candle; Vue draws the two lines and ▲/▼ markers for confirmed crossovers. The first
comparable unequal pair sets a side, a tie keeps the last side, and only a change of side is a signal. A forming
candle is never an input: it has no SMA value ("n/a: forming" in the legend) and cannot trigger a crossover. Live
uses the live candles at the wall clock; replay uses only observations released by the replay cursor at the replay
clock; the backtest decides each candle at its end.

**Indicators (prompt 9B).** `backend/app/indicators/core.py` defines the interface: a type takes completed candles
and validated settings (`window` = N completed candles) and returns one value or a gap per candle, with a unit.
SMA and the rolling price range (highest high − lowest low of N candles, drawn in its own pane) both use it. Add a
named indicator from the *Indicators* row; settings are stored in `indicator_configs`, and a window of 0 is refused
with an explanation while the existing indicators stay.

**Paper account (prompts 9C, 9D).** Below the chart: cash, positions, realized / unrealized / total P&L, Buy / Sell
/ Close position / Hold / Wait, the orders, fills and the P&L history. *Auto-trade the SMA crossover* applies the
strategy to the live account: on a confirmed upward crossover while flat it buys the chosen number of shares; on a
downward crossover it closes the position. Simulation assumptions (also on the page under *How the simulation
works*):

- Long-only, whole shares, market orders, zero fees, no spread, slippage or partial fills.
- An accepted order is **pending** until the next eligible observed price for its symbol that arrives after
  submission (a later `obs_id`, valid, not an exact repeat); it fills completely at that price, at that
  observation's receipt time. Hold and Wait create no order.
- Cash and shares are checked at submission and rechecked at the fill; a failed check rejects with a reason.
- A unique `request_id` per request: a retry returns the same order. One SQLite transaction per fill writes the
  fill, cash, position and the fill's P&L row.
- P&L uses the weighted average purchase cost: a sale realizes shares × (fill price − average cost); remaining
  shares keep the average; unrealized = open shares × (valuation price − average cost). History rows are added
  after each fill (valued at the fill price) and at each completed 1-minute close while a position is open; with no
  usable price the valuation is "unavailable".

**Backtest.** *Backtest →* below the chart. Choose a recorded day (or exact UTC times), the SMA windows, shares per
trade and starting cash. Recorded observations are applied in ingestion order; before each arrival, every candle
that has ended is decided **at its end** with only the arrivals received by then (later or corrected rows cannot
change an earlier decision), and the order fills at the next recorded price. The same execution engine runs on an
in-memory copy of the paper tables (nothing is written to the recording); the run is saved in `backtest_runs`. The
page shows trades, fills, the crossover decisions, equity, drawdown, exposure and buy-and-hold over the same span,
and states what the result establishes and what stays uncertain.

**Video.** `PY scripts\part42_video.py` records a 30-60 s real-time demo (Playwright + its ffmpeg) into
`docs/evidence/part42-video-<stamp>/` with captions in the page and in `captions.srt`.

## Part 4.3 — AI-assisted trading bot, vision, chat and voice

**AI trading bot panel** (below the paper account; 1-minute candles).

- *Ask about chart* freezes a **snapshot** of the newest completed candle (`POST /api/trade-snapshots`: candle,
  SMA pair and crossover from Python, recent candles, cash, position, configured order sizes; saved before any
  model call), captures the chart **through that candle** as a PNG (SMA lines on, later candles out of the image, a
  "cutoff" marker), and sends both to `POST /api/trade-decisions` (the course's "POST /api/decisions"; that path
  already belongs to Activity 3).
- Python makes **two OpenAI Decisions API calls** (`gpt-6-luna`, one per role, each with the timeout): the
  **analyst** answers `action` (buy / sell / hold / wait / close) and, with an image, `crossover` (up / down / none /
  unreadable) and `evidence`; the **reviewer** receives the same snapshot and image plus the analyst's actual
  answers and backend facts and answers `verdict` (accept or a reason to reject).
- **Python checks** then decide eligibility (see `backend/app/trading/checks.py`): snapshot complete, valid answer,
  reviewer accept, short SMA above long for a buy and cash for the configured size, shares for sell / close / hold,
  flat for wait, and with an image a readable chart whose crossover claim equals Python's. A short factual
  explanation separates the backend's facts from the model's proposal. The button never places an order.
- **Start paper automation** runs the same flow once per newly completed candle with a fresh capture; the bot
  (`trading/bot.py`) acts only on eligible, approved decisions and rechecks immediately before the order (automation
  still on, test data only for test accounts, decision age, duplicates per decision and per candle, cash, shares).
  Buy and sell use the configured sizes, close exits all shares, hold and wait record no order. Orders fill at the
  next observed price like every paper order. **Stop** disables new executions, including replies still in flight.
- **How the SMA crossover and the AI work together:** the crossover regime gates entries (no new buy unless the
  short SMA is above the long SMA), the model proposes whether to act on this candle and when to exit, the
  reviewer and Python can only block. The decision trail shows snapshot -> analyst -> reviewer -> checks -> order /
  skip -> fill and the account state after it.

**Chat (BabyBot)** now runs on the OpenAI Responses API (`gpt-5.6-terra`, same key) and has a third, read-only tool,
`read_workstation_activity`: paper account, recent fills and the bot's recent decisions from SQLite. **Vision**: the
chart PNG goes to `gpt-6-luna` with the snapshot, and its crossover reading is compared with Python's. **Voice**:
select a decision and press *Start voice*: the browser opens a WebRTC connection (microphone + `oai-events` data
channel), FastAPI exchanges the offer at `POST /v1/live/sessions` (`gpt-live-1.1`) with the decision record from
SQLite as read-only context, and the answer is spoken back; *End voice* sends `session.close` and releases the
microphone (also on denial or failure).

**Test switches** (disposable databases only): `LMW_TEST_FEED=1` (synthetic prices) and `LMW_FAKE_MODEL=1` (scripted,
MOCKED model replies, `POST /api/admin/fake-model`). The SmokeTest and CI use them; live-provider checks are recorded
separately in `docs/verification.md` §16.

## Tests and verification

```powershell
cd backend;  PY -m pytest            # 140 tests: candles, volume, rollups/calendar, recorder, Yahoo decoding,
                                      # feed status, hub snapshots, collector failures, replay parity, API/WS, restart,
                                      # Decision API (answer labels, failures, PNG round trip, schema upgrade),
                                      # BabyBot (tool routing, CTX/history, New chat, failures; scripted model),
                                      # watchlist agents (evidence, validation, stop, limits, duplicates),
                                      # Part 4.2 (SMA hand example, pandas reference, batch vs incremental,
                                      # unfinished candles, range, 9C/9D accounting, backtest no look-ahead)
cd frontend; npm test                 # 24 tests: stale-subscription handling, snapshot/cursor rules, time formatting,
                                      # keeping a selected candle on screen, inspector refresh during fast replay,
                                      # decision labels (probability by value, zero, unavailable, failures)
PY scripts\smoke_test.py              # SmokeTest (27 checks): real browser + disposable synthetic DB, compares
                                      # screen with SQLite; includes the Part 4.2 9A/9B/9C/9D and backtest checks
PY scripts\capture_evidence.py --symbol AAPL   # live evidence (US regular session), see docs/verification.md
PY scripts\make_video.py docs\evidence\live-<stamp>   # 30-60 s captioned highlight + .srt from that capture
PY scripts\finalize_report.py --repo https://github.com/<owner>/<repo> --commit <sha> --video <url>
```

GitHub Actions (`.github/workflows/tests.yml`) runs the backend tests, the frontend tests and build, and the
SmokeTest in Chromium on every push.

Independent SQLite checks (from `backend/`): `PY -m app.cli show-obs 123`, `PY -m app.cli candle AAPL
2026-11-11T15:31:00Z`, `PY -m app.cli sql "SELECT * FROM observations_readable ORDER BY obs_id DESC LIMIT 5"`,
`PY -m app.cli recordings`, `PY -m app.cli rebuild-check AAPL`.

## Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| Chart says "No regular-session candles" | Market closed (overnight/weekend/holiday). Switch Session to *All*, pick BTC-USD, or replay a recording. |
| Volume shows *unknown* | Expected when Yahoo sends no running volume (overnight equities, crypto's rolling 24h figure) or the first minute of a day has no earlier total. |
| Upstream *Quiet*/*Stale* | No update for that symbol for 15/60 s while connected. This is not treated as "market closed". |
| Upstream *Unavailable* | Yahoo unreachable for 30 s; the app keeps retrying (backoff ≤ 30 s) and keeps the last chart. |
| Browser link *Reconnecting* | FastAPI is not running or restarted; the page reconnects and re-subscribes by itself. |
| `address already in use` | Another process holds port 8000/5173; stop it or choose another `--port`. |
| Futures (ES=F, NQ=F, MNQ=F) | Yahoo's stream sent no futures frames in our probes; they are not in the watchlist. |
| SQLite on OneDrive | The default database is `runtime/` inside the project. On the development machine the project sits in OneDrive, so recordings use a non-synced folder instead: `LMW_DB_PATH=C:/Users/Admin/.local/share/live-market-workstation/market.sqlite3` in `.env` (the live evidence used separate files in the same folder). Avoid `AppData` when the backend is started from a packaged (MSIX) app such as the Claude desktop app: Windows redirects those writes to the app's private storage. |
| Evidence video missing | Playwright needs an ffmpeg; `capture_evidence.py` reuses an installed ffmpeg, otherwise it saves screenshots only. |

## Attribution and data use

Charts by [TradingView Lightweight Charts™](https://tradingview.github.io/lightweight-charts/docs) 5.2.1
(Apache-2.0, © TradingView, Inc.; logo link to https://www.tradingview.com/ is kept on the chart).
Market data from the Yahoo Finance stream via [yfinance](https://ranaroussi.github.io/yfinance/) for personal,
educational use. Recordings stay on this computer.
