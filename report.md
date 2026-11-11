# IST 402 · Assignment 4 · Part 4.1 — Market Data and the Dashboard

**Student:** Kelvin Asiedu · **Course:** IST 402 Section 003, Fall 2026
**GitHub repository:** https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation · **Submitted version (commit):** `809011adb6ffd52e178ac4f5abcc9626eb6a1062`
**Video (30–60 s):** https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation/blob/809011adb6ffd52e178ac4f5abcc9626eb6a1062/docs/evidence/live-20261111T181006Z/highlight.mp4

## 1. What was completed

**Live visualization.** FastAPI connects to the **Yahoo Finance stream** with yfinance's `AsyncWebSocket` and pushes
candle updates to a Vue dashboard over a **FastAPI WebSocket**. TradingView Lightweight Charts draws updating
**candlesticks with volume** (1m, 5m, 15m, 1h, 1D). The header shows the **data source**, last price with its
source time, **source age**, **time since receipt**, provider delay ("unknown — not reported"), and three separate
statuses: **upstream feed** (connecting / receiving / quiet / stale / reconnecting / unavailable), **browser link**
(heartbeat) and **recording** (ok / lagging / failed).

**Persistence and replay.** Every received message is stored in **SQLite** (append-only) with a local identity that
is also the ingestion sequence, provider identity fields (empty for Yahoo, which sends none), **source time and
receipt time**, the original payload, classification (**exact repeat** → `duplicate_of`; **identified correction** →
`supersedes` + revision number; quarantined invalid frames with a reason), and late-arrival flags. Candles are
recomputed from these rows by versioned code; each carries **complete/forming** state, coverage, volume quality
and post-completion revision counts. **Replay** re-applies the stored arrivals in their original order at their
original receipt times through the same aggregation code, with one replay clock, read-only database access, and
play / pause / step / speed / seek / return to live.

**Working evidence.** Clicking a candle opens an **inspector** listing the observations behind it (which one set
the open, high, low and close), excluded repeats/corrections, the volume arithmetic, revision history and the SQL
that reproduces it; any observation opens its **stored SQLite row**. Induced-failure controls cut the upstream
connection or make SQLite writes fail, and the dashboard shows the resulting state while keeping the last chart.
README, AGENTS.md, design notes (data flow + schema), verification record and safe startup instructions (no
credentials needed or stored) are in the repository.

## 2. Key design decisions

1. **Use yfinance to connect, but own the frame loop.** yfinance 1.8.0's `listen()` keeps only decoded data and never
   re-opens a dropped socket, so frames are read directly (raw message kept) and reconnects use bounded backoff
   (1 s doubling to 30 s, jitter).
2. **Identity.** Duplicate = identical decoded payload in every field (price + time alone is not enough: Yahoo sends
   different updates within one second). Yahoo has no event ids, so no Yahoo message is called a revision; the
   correction path is tested with a synthetic provider that has ids. Rows are never updated.
3. **Honest volume.** Yahoo's `day_volume` is a running total, so minute volume = last total in the minute − last
   total before it (course example: 1011 − 1000 = 11). Shares reported across a boundary are flagged. No baseline,
   no field (overnight/pre-market), crypto's rolling 24 h figure, or a falling total → **unknown, never zero**.
   Checked live: the stream's total matched Yahoo's quote volume and an independent quote (CNBC, AAPL 14.38M at
   12:39 ET), while Yahoo's 1-minute history summed 2–5× higher — so provider history is never mixed into these candles.
4. **Completion ≠ coverage ≠ revision.** Complete = the (live or replay) clock passed the interval end, even with no
   new message. Coverage = minutes with data and connection uptime. Out-of-order rows and corrections are counted
   separately from ordinary transport delay.
5. **Snapshot + cursor + subscription ids.** No gap between the snapshot and the first update; stale messages after
   a symbol/timeframe/mode switch are dropped; slow clients get a fresh snapshot instead of a silent gap.
6. **Calendars and time.** UTC integers in storage (ms source, µs receipt); NYSE regular session with the official
   2026–2028 holidays and early closes; DST via zoneinfo; precise Windows clock for receipt times.

## 3. Verification results

| Check | Result | Evidence |
| --- | --- | --- |
| Backend tests | **72 passed** | [verification §4](https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation/blob/809011adb6ffd52e178ac4f5abcc9626eb6a1062/docs/verification.md#4-automated-tests) |
| Frontend tests | **17 passed** | same |
| Browser SmokeTest (one command; screen compared with SQLite read by a separate process) | **10/10** on the submitted code; one earlier run failed 8/10 and was fixed (kept) | [docs/evidence/smoke](https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation/tree/809011adb6ffd52e178ac4f5abcc9626eb6a1062/docs/evidence/smoke) |
| Clean environment (new venv, pinned install, `npm ci`, init, start, tests, SmokeTest) | passed | [verification §8](https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation/blob/809011adb6ffd52e178ac4f5abcc9626eb6a1062/docs/verification.md#8-fresh-environment) |
| GitHub Actions on the submitted commit (clean Ubuntu runner: backend tests, frontend tests and build, SmokeTest in Chromium) | **success** (3/3 jobs); one earlier run failed on a timing-dependent test, fixed in this commit | [run 43080119305](https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation/actions/runs/43080119305) |
| Course examples (prompts 3, 4, 6, 7, 7A; Activity 1) | all match | [verification §3](https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation/blob/809011adb6ffd52e178ac4f5abcc9626eb6a1062/docs/verification.md#3-course-prompts-0109) |
| Real Yahoo payloads (units, repeats, same-second updates, overnight/crypto volume, no futures) | documented | [verification §2](https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation/blob/809011adb6ffd52e178ac4f5abcc9626eb6a1062/docs/verification.md#2-yahoo-payload-inspection-course-prompt-5) |
| Live path with feed unavailability, replay, restart (overnight NVDA) | 14/14 checks | [overnight dry run](https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation/tree/809011adb6ffd52e178ac4f5abcc9626eb6a1062/docs/evidence/overnight-dryrun-20261111T072857Z) |
| Live path during the regular session (AAPL, with volume): live update → candle → SQLite row → induced outage → unavailable → replay → restart | **14/14 checks** (fifth run; the four earlier runs and what each revealed are kept) | [run folder](https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation/tree/809011adb6ffd52e178ac4f5abcc9626eb6a1062/docs/evidence/live-20261111T181006Z) · [verification §7](https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation/blob/809011adb6ffd52e178ac4f5abcc9626eb6a1062/docs/verification.md#7-live-evidence--us-regular-session-aapl) |

## 4. One failure and what changed

During the recorded dry run, replay showed the upstream as **"Stale"** during an induced outage instead of
**"Unavailable"**. The `connections` table held a row that was never closed, left by an earlier backend that had
been killed (Windows `terminate()` skips shutdown), so replay believed the connection was still open. Decision:
stop the backend gracefully (CTRL+BREAK) and, at every startup, close rows a previous process left open, using the
last receipt as an explicitly *estimated* close time:

```sql
UPDATE connections SET closed_at_us = COALESCE((SELECT MAX(o.receipt_time_us) FROM observations o
         WHERE o.connection_id = connections.connection_id), opened_at_us, started_at_us),
       close_reason = 'not closed by its process (stopped abruptly); close time estimated as last receipt'
WHERE closed_at_us IS NULL
```

Verified by a test and by a restart that reconciled three such rows. The regular-session capture itself took five
runs: each earlier run exposed a problem (a selected candle off screen, a script output crash, an inspector frozen
during fast replay, a check that raced the live feed) that was fixed before the next. One GitHub Actions run also
failed on a test that assumed fast disk writes; two tests were rewritten to wait for events instead, with no
application change. All runs are kept, and the details are in the
[evidence log](https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation/blob/809011adb6ffd52e178ac4f5abcc9626eb6a1062/docs/evidence-log.md) (E13–E19).

## 5. Remaining limitations

- Candles are built from **sampled** stream updates, not every exchange trade; Yahoo does not report its delay.
- Yahoo sends no event ids or corrections, so live corrections cannot be identified (tested synthetically).
- No futures frames were observed from Yahoo; overnight equities and crypto have no usable per-minute volume.
- Coverage compares connection times (receipt clock) with candle times (source clock): approximate at the edges.
- Holiday calendar verified for 2026–2028 only (other years are flagged).

## 6. Documents

[README](https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation/blob/809011adb6ffd52e178ac4f5abcc9626eb6a1062/README.md) · [AGENTS.md](https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation/blob/809011adb6ffd52e178ac4f5abcc9626eb6a1062/AGENTS.md) ·
[Design notes: data flow, schema, contracts](https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation/blob/809011adb6ffd52e178ac4f5abcc9626eb6a1062/docs/design-pipeline.md) ·
[SQLite schema](https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation/blob/809011adb6ffd52e178ac4f5abcc9626eb6a1062/backend/app/storage/schema.sql) ·
[Verification record](https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation/blob/809011adb6ffd52e178ac4f5abcc9626eb6a1062/docs/verification.md) ·
[Evidence log](https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation/blob/809011adb6ffd52e178ac4f5abcc9626eb6a1062/docs/evidence-log.md) · [AI-USE.md](https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation/blob/809011adb6ffd52e178ac4f5abcc9626eb6a1062/AI-USE.md) ·
[Evidence files](https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation/tree/809011adb6ffd52e178ac4f5abcc9626eb6a1062/docs/evidence)
