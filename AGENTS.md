# AGENTS.md — standing instructions for coding agents

Project: **Live Market Workstation** (IST 402, Assignment 4, Part 4.1 — Market Data and the Dashboard).
Read this file, `README.md` and `docs/design-pipeline.md` before editing. The user's current request and
higher-priority session instructions take precedence over this file.

## Working rules

- Work only inside this project root. Inspect the files you will touch (and their callers) before editing.
- Keep changes within the requested scope and list every file you changed.
- **Show changes for student review before any commit.** Do not commit, push, tag or rewrite history unless the
  student asks in this session.
- Save each major prompt under `prompts/` (keep the existing numbering) and record its observed results in
  `docs/verification.md`: command, expected result, observed result, date/time.
- Keep credentials out of source code, prompts, logs, evidence and Git. This project needs none (the Yahoo stream
  is used without a login). Anything secret belongs in a git-ignored `.env`; health output may say only
  "configured: yes/no".
- Never fabricate market data or test results. Label constructed inputs as synthetic test data. A check that did
  not run is reported as pending, not passed.

## Tools and packages: CHECK -> TAKE ACTION -> VERIFY

- **CHECK**: inspect the OS, the active Python interpreter (`C:\Users\Admin\.venvs\live-market-workstation`),
  Node.js/npm, dependency files and lockfiles; confirm what is already installed. Reuse the existing environment;
  do not create or recreate a virtual environment by default.
- **TAKE ACTION**: for each missing dependency, state its purpose, compatible version, exact command,
  installation target and the files that will change. Obtain student approval before installing software or
  editing a dependency manifest or lockfile (`backend/requirements*.txt`, `frontend/package*.json`).
- **VERIFY**: run the smallest relevant version/import/build check in the intended environment and record
  command, expected and observed results in `docs/verification.md`. Name any check that still needs to run.

## Structure

```
backend/app/provider/     Yahoo adapter (frame -> Normalized) + synthetic fixture provider for tests
backend/app/storage/      schema.sql, connections, single-writer Recorder (classification), read queries
backend/app/aggregation/  SymbolBook (1-minute candles + volume), rollup (5m/15m/1h/1d), views (inspector)
backend/app/live/         FeedState (status machine), Collector (one upstream connection), LiveHub (fan-out)
backend/app/replay/       ReplaySession (controlled clock over recorded arrivals)
backend/app/api/          FastAPI REST routes and the /ws WebSocket protocol (thin)
backend/app/decisions/    Decision API (Activity 3): question.py (what is asked), provider.py (OpenAI), service.py,
                          flow.py (one capture -> one saved decision; used by the button and BabyBot)
backend/app/agent/        BabyBot (Activity 4, Part 4.3): babybot.py (instructions, 3 tools, tool loop), store.py
                          (RAM history), openai_chat.py (OpenAI Responses behind the tool-loop interface)
backend/app/indicators/   Part 4.2: core.py (indicator interface, SMA, range, crossover), service.py (values)
backend/app/paper/        Part 4.2: engine.py (orders, fills, P&L), live.py (fills, valuations, strategy),
                          backtest.py (point-in-time SMA crossover backtest)
backend/app/trading/      Part 4.3: snapshot.py (frozen decision snapshot), questions.py (analyst/reviewer
                          questions), service.py (two model calls + checks), checks.py (Python rules, explanation),
                          bot.py (automation, execution rechecks), voice.py (GPT-Live), fake.py (scripted provider)
backend/app/watchlist/    Activity 5: evidence.py (frozen captures), agents.py (Scanner/Decision prompts + tools),
                          coordinator.py (cycle, validation, monitor sessions, limits, activity log)
backend/app/calendars.py  NYSE regular session, holidays/early closes (official 2026-2028 list), DST
frontend/src/             Vue 3 + Lightweight Charts 5.2.1 dashboard (App.vue orchestrates; lib/ is pure logic)
scripts/                  dev.py, smoke_test.py, capture_evidence.py, make_video.py, finalize_report.py,
                          source_manifest.py, services.py
.github/workflows/        tests.yml (pytest, vitest, build, SmokeTest on every push)
docs/                     design-pipeline.md, verification.md, evidence-log.md, evidence/
report.md, AI-USE.md      Canvas report for the current part (the only file uploaded) and the disclosure;
                          docs/report-part-4-1.md and docs/report-part-4-2.md are the submitted earlier reports
```

## Validation commands (run from the project root unless noted)

| Check | Command |
| --- | --- |
| Backend tests (140) | `cd backend && <venv>\Scripts\python.exe -m pytest` |
| Frontend tests | `cd frontend && npm test` |
| Frontend build | `cd frontend && npm run build` |
| SmokeTest | `<venv>\Scripts\python.exe scripts\smoke_test.py` |
| Rebuild consistency | `cd backend && <venv>\Scripts\python.exe -m app.cli rebuild-check AAPL` |
| Code revision digest | `<venv>\Scripts\python.exe scripts\source_manifest.py` |

`<venv>` is `C:\Users\Admin\.venvs\live-market-workstation` on the student's machine.

## SmokeTest (repeatable, no source edits)

One command: `python scripts/smoke_test.py` (with the project venv's Python). It builds the frontend if needed,
seeds a **disposable** database with the labelled synthetic fixture recording, starts FastAPI with the live feed
off, opens a real browser (Edge by default), performs user operations (pin the 09:31 CSV candle, inspect a candle
that received a late row, open a SQLite row, replay, return to live), compares what the page shows with expected
values **and with SQLite read by a separate CLI process**, then stops only the backend it started. It writes
`docs/evidence/smoke/<UTC stamp>/report.json` plus screenshots and exits non-zero on any failure. Record failures
as well as passes in `docs/verification.md`.

## AutoLoop

When asked for **AutoLoop**: state the acceptance check, run the smallest relevant check, and if it fails for an
in-scope reason make the smallest correction and rerun. Stop on success, after **five** correction cycles, or when
the next step needs permission (a dependency, a destructive action, broader scope). Report every cycle and
anything left unverified.

## Invariants future edits must preserve

Identity and storage
- `observations` is **append-only**. Never UPDATE or DELETE rows; corrections are new rows with `supersedes`.
- `obs_id` (SQLite AUTOINCREMENT) is the local identity **and** the ingestion sequence/cursor. Never reuse or
  renumber it. Yahoo rows have `provider_event_id`/`provider_seq` NULL (the feed has none).
- Every arrival is stored, including invalid frames (`validity='invalid'`, `classification='quarantined'`, reason).
- Exact repeat = identical decoded payload (every field) for the same provider+symbol. Price+time alone is never
  enough. Same-time messages that differ are kept as distinct observations, not revisions.
- A revision needs provider identity (`provider_event_id` reused, or `corrects_event_id`). Keep the original row.
- Times are stored as UTC integers: `*_ms` provider source time, `*_us` backend receipt/record time. Convert to
  America/New_York only for display. `now_us()` must stay the precise wall clock (see `timeutil.py`).
- Commit before claiming persistence: only committed rows reach `LiveHub.ingest`.

Aggregation
- Candles use half-open source-time intervals `[start, end)`. Order inside a minute: `(source_time_ms, obs_id)`.
- Eligible = valid, not an exact repeat, not superseded. O = first, H = max, L = min, C = last.
- Volume from a running total = highest total in the minute minus highest total before it, within one counter
  session (New York trading date). Missing baseline, missing field, rolling crypto volume or a total that falls
  -> volume **unknown**, never zero. Same-second inversions are arrival-order ambiguity, not regressions.
- Completion is clock-relative (`clock >= end`), computed at read time; it is never stored.
- Live, replay, history and the inspector all use `SymbolBook`; do not add a second aggregation path.
- Bump `AGGREGATION_VERSION` (app/__init__.py) when candle or volume rules change; bump `NORMALIZER_VERSION` when
  the Yahoo mapping changes.

Streaming and replay
- Snapshot then increments: `LiveHub.subscribe` builds the snapshot and registers the subscription in one
  synchronous step; every message carries `sub`; the browser drops other subs. Overflow -> `resync`, never a gap.
- Replay releases rows in `obs_id` order when the replay clock reaches their recorded receipt time; source time
  decides candle membership. Replay reads through `query_only` connections and never writes.
- Induced-failure controls stay localhost-only, labelled "induced" in feed events, and never alter stored rows.

Decision API (In-class Activity 3)
- The model receives the chart PNG, the context object and the limitations text; never arrays of candle values.
- Every button press is one `decisions` row (written once), including failures. With live collection on, the row
  is written through `Collector.write` (the single SQLite writer thread), never a second write connection. Decisions never touch
  `observations` and never place or simulate a trade.
- Label = returned `choice` + the probability whose `value` matches it, or "unavailable"; never the `confidence`
  field. Refusal, invalid answer, timeout, provider error, not configured and invalid input are never shown as WAIT.
- `OPENAI_API_KEY` lives only in `.env`; health and stored errors report "configured: yes/no" and redact key text.
- Change the question only in `app/decisions/question.py`, keeping instructions and choice descriptions consistent.

BabyBot chat agent (In-class Activity 4; grounded and moved to OpenAI Responses in Part 4.3)
- Three tools only: `read_decision_rules` (reads question.py), `assess_chart` (calls `decisions.flow.assess_capture`
  for the capture sent with that message) and `read_workstation_activity` (read-only paper account and recent AI
  decisions from SQLite). No duplicate decision logic; no trading actions.
- A rule question must not run an assessment; `assess_chart` runs at most one Decision API request per message.
- BabyBot gets chart details and tool results, never the PNG. `OPENAI_API_KEY` stays in `.env` (the chat agent
  and watchlist agents use `agent/openai_chat.py`; `ANTHROPIC_API_KEY` is no longer used).
- History lives in backend RAM per conversation ID (cleared on restart); a failed turn leaves it unchanged.
- The dashboard applies a chat assessment to the chart only if the chart context is unchanged.

Part 4.2: indicators, paper account, backtest
- Indicators take COMPLETED candles only (end <= clock) and return one value or a gap per candle; compare at
  full precision (Decimal), round only for display. Live, replay, backtest use the same functions.
- Crossover: first comparable unequal pair sets the side, ties keep it, only a change of side is a signal.
- One execution engine (`paper/engine.py`) for manual orders, the live strategy and the backtest. Orders fill
  at the next eligible observation after submission (higher obs_id), never at the signal candle's close.
  Fill + cash + position + P&L row in one transaction; request_id makes retries idempotent.
- Backtests read the recording read-only and write only to an in-memory copy of the paper tables; a decision
  uses only arrivals received before the candle's end.
- The synthetic test feed (LMW_TEST_FEED=1) is for disposable test databases with the live feed off only.

Part 4.3: AI-assisted paper trading, vision, chat, voice
- A trade snapshot is frozen and saved BEFORE any model call; analyst and reviewer get the same snapshot (and the
  same PNG). Completed candles only; replay snapshots use only arrivals released by the replay cursor.
- `/api/trade-decisions` never touches the paper account. Every request is one `trade_decisions` row, failures
  included, each with its own status (timeout, invalid_answer, refusal, provider_error, not_configured,
  missing_input, invalid_image, review_*). A failure is never shown as hold or wait.
- Python checks run even when the reviewer accepts: buy needs short SMA above long and cash for the configured
  size; sell/close/hold need shares; wait needs a flat position; a chart answer must be readable, sufficient and
  equal the Python crossover. Only eligible decisions may become orders.
- Only `trading/bot.py` turns a decision into an order, through `engine.submit_order` (same engine), with the
  execution row and decision ID in the order's transaction; rechecks automation on, eligibility, test vs live
  account, decision age, duplicates (decision and candle, also after restart), cash and shares. Stop disables
  execution of replies that arrive later. A manual chart question never creates an order.
- Voice sessions are read-only: the backend reads the decision record from SQLite and exchanges the SDP offer at
  POST /v1/live/sessions with the backend key; no tools; localhost only.
- The scripted provider (`LMW_FAKE_MODEL=1`) exists only with the synthetic test feed and the live feed off; its
  replies are MOCKED and must be labelled so in evidence.

Watchlist agents (In-class Activity 5)
- Captures are written once per ticker per cutoff (`watchlist_captures`); bars come from observations received
  by the cutoff and candles ended by it (same `SymbolBook`). Never update a capture.
- The application orders the work: scan, validate the shortlist, then one Decision Agent run per accepted
  candidate, bound to that capture ID. The Decision Agent cannot pick another chart or time.
- Every agent model request and every Decision API call counts toward the session limit. Stop starts no new
  work; a result in flight is labelled late and is not a completed assessment. One completed assessment per
  candidate per cycle; duplicates, rejections and failures are logged separately.
