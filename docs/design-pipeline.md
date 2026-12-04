# Design pipeline

Part 4.1 scope: market data, charting, recording, inspection and replay. Everything below exists and is tested
unless marked *future*.

## 1. Data flow

```
 Yahoo streamer (wss://streamer.finance.yahoo.com/?version=2)
        │  JSON {"type":"pricing","message": base64 protobuf PricingData}
        ▼
 provider/yahoo.py ── YahooStream: yfinance AsyncWebSocket connects + subscribes (+15 s re-subscribe heartbeat);
        │             frames are read directly so the raw message and receipt time are kept
        │  receipt_time_us stamped on arrival (precise UTC wall clock)
        ▼
 normalize_frame()  ── decode protobuf, validate, round price to price_hint, map market_hours
        │  Normalized (or invalid_reason)
        ▼
 live/collector.py ── one connection for the whole watchlist; bounded backoff; induced-failure controls
        │  per-frame upstream status (FeedState) before persistence
        ▼
 storage/recorder.py (single writer thread) ── classify (repeat / revision / original / quarantined)
        │  BEGIN IMMEDIATE … INSERT … COMMIT  (WAL, synchronous=FULL)
        ▼
 SQLite  runtime/market.sqlite3  (append-only observations, connections, feed_events, recordings)
        │  only committed rows continue
        ▼
 live/hub.py  LiveHub.ingest ── aggregation/book.py SymbolBook.add (1-minute candles + volume)
        │                         aggregation/rollup.py (5m/15m/1h/1D on request)
        │  per-client bounded queues; snapshot + cursor; interval-closing tick
        ▼
 api/ws.py  /ws  ────────────────────────────►  frontend (Vue)  App.vue
 api/routes.py  /api/* (history, inspector,         ├─ lib/protocol.js  (sub ids, snapshot/cursor rules)
   observation rows, recordings, feed events)       ├─ lib/chart.js     (Lightweight Charts adapter)
                                                    └─ components/      (header, chart, inspector, replay, panels)
 replay/engine.py ReplaySession ◄── SQLite (query_only) ── same SymbolBook, controlled clock, same /ws protocol
```

## 2. File responsibilities

| File | Responsibility |
| --- | --- |
| `app/config.py` | Settings from `LMW_*` environment variables; thresholds; bounded watchlist (≤ 8) |
| `app/timeutil.py` | UTC integer time helpers; precise wall clock (`GetSystemTimePreciseAsFileTime` on Windows/Python < 3.13) |
| `app/calendars.py` | NYSE regular session, official holidays/early closes 2026–2028, DST via zoneinfo, session windows |
| `app/instruments.py` | Instrument metadata: calendar, session policies, volume semantics; futures fields reserved |
| `app/contracts.py` | `Arrival` (raw frame), `Normalized` (provider-neutral fields), `Obs` (stored row read model) |
| `app/provider/yahoo.py` | Yahoo connection and payload normalization (documented field facts) |
| `app/provider/fixture.py` | Synthetic test provider with event ids/corrections (tests and SmokeTest only) |
| `app/storage/schema.sql`, `db.py` | Schema v1, connections (writer: WAL+FULL; readers: `query_only`), `init_db` |
| `app/storage/recorder.py` | Classification + atomic insert; recordings/connections/feed-event writes |
| `app/storage/queries.py` | Parameterized reads; the reproducible candle query |
| `app/aggregation/book.py` | `SymbolBook`: incremental 1-minute candles, volume walk, revisions; `Candle` JSON |
| `app/aggregation/rollup.py` | Session-aligned larger timeframes, coverage, volume quality |
| `app/aggregation/views.py` | Timeframe queries, connection coverage, candle inspector and revision history |
| `app/live/feed_state.py` | Upstream/recording status machine; bounded backoff |
| `app/live/collector.py` | Upstream lifecycle, persistence, backlog on write failure, induced tests, feed events |
| `app/live/hub.py` | Live books, browser clients, snapshot/increment fan-out, interval-closing tick |
| `app/replay/engine.py` | Replay session (pre-roll, clock, step/seek, replayed feed status) |
| `app/api/routes.py`, `ws.py` | Thin REST and WebSocket handlers |
| `app/cli.py` | `init-db`, `show-obs`, `sql` (read-only), `candle`, `recordings`, `rebuild-check` |
| `app/csv_history.py` | Course CSV (prompt 3) as reported one-minute candles |

## 3. Controller contracts (Input · Work · Output · Failure)

**normalize_frame** (`provider/yahoo.py`)
- Input: raw frame text, receipt time (µs), subscribed symbols.
- Work: parse JSON; base64 → protobuf `PricingData` (yfinance's schema); validate symbol/time/price/volume;
  round float32 price to `price_hint` decimals; hash the canonical decoded payload.
- Output: `Normalized` with `invalid_reason=None`.
- Failure: never raises; returns `Normalized` with a reason (`frame_not_json`, `missing_message_field`,
  `protobuf_decode_failed`, `missing_symbol`, `unsubscribed_symbol`, `missing_source_time`,
  `source_time_in_future` (> 5 min ahead), `source_time_too_old` (> 7 days), `missing_or_non_finite_price`,
  `non_positive_price`, `negative_volume`). Note: protobuf3 omits default values, so a 0.0 price arrives as missing.

**Recorder.record** (`storage/recorder.py`)
- Input: `Arrival` (+ optional precomputed `Normalized`).
- Work: in one `BEGIN IMMEDIATE` transaction, classify (rules in §4) and insert one row.
- Output: committed `Obs` (with `obs_id`).
- Failure: any SQLite/OS error rolls back and propagates; nothing partial is stored.

**SymbolBook.add** (`aggregation/book.py`)
- Input: one committed `Obs`.
- Work: apply supersession/exclusion, insert into its minute bucket, re-walk running volume from the earliest
  touched minute until the state matches, count post-completion changes by the arrival's receipt time.
- Output: set of minute starts whose candle values changed.
- Failure: rows for other symbols or already-applied ids are ignored (idempotent).

**rollup / candle_at** (`aggregation/rollup.py`, `views.py`)
- Input: 1-minute candles, timeframe, calendar, session policy.
- Work: session-aligned buckets, first/max/min/last, volume sum with quality, coverage.
- Output: `Candle` list. Failure: unsupported timeframe → `ValueError` (HTTP 400).

**Collector.run** (`live/collector.py`)
- Input: settings, stream factory, normalizer.
- Work: connect/subscribe; per frame: stamp receipt, update status, persist (writer thread), then `hub.ingest`.
- Output: committed observations, connection rows, feed events, live status.
- Failure: connection errors → reconnect with backoff (initial 1 s, ×2, ±20 % jitter, cap 30 s), status
  RECONNECTING → UNAVAILABLE after 30 s; an open connection with no frame for any symbol for 90 s while a
  watched market should be updating (crypto, or NYSE regular session) is closed with a `silent_connection`
  event and reconnected the same way (the silent interval stays a gap); write errors → bounded backlog (20 000), RECORDING FAILED, flushed in
  order on recovery (overflow counted in a `recording_gap` event).

**LiveHub.subscribe / ingest / tick** (`live/hub.py`)
- Input: client, sub id, symbol, timeframe, policy / committed `Obs` / clock.
- Work: snapshot + register in one synchronous step; per-arrival changed candles to matching subscriptions;
  re-send candles whose interval ended; status heartbeat every second.
- Output: queued messages per client. Failure: invalid request → `error` message; queue overflow → `resync`.

**ReplaySession** (`replay/engine.py`)
- Input: database path, instrument, receipt-time range, speed.
- Work: load rows (pre-roll from the start of the trading day), release them in `obs_id` order as the replay
  clock passes their receipt time, rebuild on backward seek, derive feed status from recorded connections.
- Output: book state, replay state, replayed status. Failure: no rows in range → `EmptyReplay` with suggestions.

## 4. Identity, duplicates, revisions, late and invalid rows

| Case | Rule | Stored as |
| --- | --- | --- |
| Local identity | `obs_id` AUTOINCREMENT in ingestion order; never reused → identity, ingestion sequence and cursor | every row |
| Provider identity | `provider_event_id`, `provider_seq` when a provider sends them. **Yahoo sends neither** (verified in `pricing.proto`). | NULL for Yahoo |
| Exact repeat | Same provider + symbol + identical canonical decoded payload (all fields: time, price, change, change %, running volume, …) as an earlier kept row | `classification='exact_repeat'`, `duplicate_of`, own receipt time; excluded from candles |
| Same time, different content | Not a repeat and not a revision; both kept and both eligible; ordered by arrival (`obs_id`) | `original`, `same_time_distinct=1` + note naming the earlier row |
| Identified correction | Provider reuses an event id with changed content, or sends `corrects_event_id` | `revision`, `supersedes` → latest prior row in the chain, `revision` = n; original stays |
| Late (out-of-order) arrival | Source time earlier than one already recorded for the symbol | `arrived_late=1`, `late_by_ms`; aggregated by source time |
| Invalid | Normalizer reason | `validity='invalid'`, `quarantined`, reason; raw frame kept if undecodable |

Limits of the fallback identity (Yahoo): without a running-volume field (overnight equities), two genuine trades
at the same price in the same second would produce identical payloads and the second would be classified as a
repeat. Excluding it cannot change any OHLC value, only the update count. With a running-volume field, a new
trade changes the running total, so identical payloads really are repeats. Real data showed both behaviours:
byte-identical repeats about 1 s apart (e.g. NVDA, MSFT on 2026-11-11), and 14 of 107 symbol-second groups with
different payloads in one second.

## 5. Time

- Provider source time: Yahoo `time` = epoch **milliseconds** (string in the protobuf JSON mapping; whole-second
  resolution observed). Stored as `source_time_ms`.
- Backend receipt time: stamped when the frame is read, `receipt_time_us`; `recorded_at_us` is stamped inside the
  insert transaction. On Windows with Python 3.12 `time.time_ns()` advanced in ~0.5 ms steps on this machine, so
  `now_us()` uses `GetSystemTimePreciseAsFileTime` (1 µs steps, within 0.4 ms of the system clock).
- All storage is UTC integers; America/New_York appears only in display and calendar logic.
- Ages shown: source age = server now − last source time; received = server now − last receipt; browser link
  heartbeat = browser now − last WebSocket message. The browser corrects for clock offset using server
  timestamps in status messages.

## 6. SQLite schema (v1) and indexes

| Table | Purpose |
| --- | --- |
| `schema_info` | `schema_version`, creation time |
| `recordings` | one per collector start: provider, provenance, symbols, start/end, schema/normalizer/aggregation versions, client library versions, thresholds |
| `connections` | each upstream attempt: start, opened, closed, reason, `induced` flag |
| `observations` | every received frame (append-only): identities, source/receipt/record times, raw base64 payload, decoded JSON, normalized price/volume/market hours, validity, classification, `duplicate_of`, `supersedes`, `revision`, flags |
| `feed_events` | connecting, connected, silent_connection, disconnected, connect_failed, reconnect_scheduled, unavailable, gap_detected, recovered, recording_failed, recording_recovered, recording_gap, induced_* (with `induced` flag) |
| view `observations_readable` | ISO times and receipt lag for evidence queries |

Indexes: `(symbol, source_time_ms, obs_id)` for candle queries; `(provider, symbol, payload_key)` for repeat
detection; partial `(provider, symbol, provider_event_id)` for corrections; `(receipt_time_us)` for replay;
`(recording_id, obs_id)`; `feed_events(at_us)`. Initialization/migration: `python -m app.cli init-db` (also run at
startup) creates missing objects and refuses a newer schema; it never drops data.

Candles are **not stored**. They are recomputed from the log by versioned code (`AGGREGATION_VERSION`), so a stored
projection can never disagree with its observations. The reproducible query behind every candle is
`SELECT * FROM observations WHERE symbol=:symbol AND source_time_ms>=:start_ms AND source_time_ms<:end_ms AND
obs_id<=:cursor ORDER BY source_time_ms, obs_id`, followed by the eligibility rules in §4.

## 7. Candles and volume

- Interval `[start, start + 60 s)` by source time; order `(source_time_ms, obs_id)`; O first, H max, L min, C last.
- Candles are "aggregated from observed updates" (sampled), not complete exchange ticks.
- **Volume semantics (verified per instrument):** US equities/ETFs send `day_volume`, a running total for the
  trading day (absent overnight and pre-market: protobuf3 omits zero values, and an absent field is treated as
  unknown, not zero). Crypto sends one rolling 24-hour dollar figure in `day_volume`, `vol_24hr` and
  `last_size` alike → not splittable → candle volume unknown. `last_size` is never summed.
- Minute volume = highest running total among updates in the minute − highest running total before the minute
  in the same trading day. Worked example (course prompt 7): 1011 − 1000 = 11.
- Uncertainty is reported, not hidden: `straddle_shares` (shares reported by the first update of the minute, which
  covers the boundary gap), `gap_allocated` (no update in the previous minute, its shares land here).
- Unknown, never zero: no earlier total in the day (lower bound kept), no running-volume field, a total lower than
  one at an earlier source time (`counter_regression`, then re-baseline), rolling crypto volume. Same-second
  inversions are treated as arrival-order ambiguity (the larger total wins).
- Larger timeframes: session-aligned (09:30 ET; last hour 15:30–16:00; early closes at 13:00), first/max/min/last,
  sum of minute volumes with quality `derived` / `reported` / `partial` (lower bound) / `unknown`.
- **Completion** = clock ≥ interval end (live clock or replay clock), computed at read time, never stored.
  Intervals close on the 1-second tick even without a new message. **Coverage** is separate:
  minutes with data / minutes expected, plus the fraction of the interval the upstream connection was open
  (receipt-time connection intervals; approximate at edges because of 1–3 s receipt lag).
- **Revisions:** `revision` counts value changes after the interval ended (judged by the causing row's receipt
  time); `late_revision` counts those caused by out-of-order rows or corrections and drives the chart's `R` marker.
  Changes from in-order updates that were merely delayed in transit are listed in the inspector, not marked.

## 8. Feed and recording status

Per symbol: `connecting`, `receiving` (< 15 s since its last update), `quiet` (15–60 s), `stale` (≥ 60 s),
`reconnecting`, `unavailable` (≥ 30 s disconnected), `off` (replay-only backend). Silence is never interpreted as a
market close; the session calendar is shown separately. Recording: `ok`, `lagging` (commit > 1 s after receipt),
`failed` (with error and backlog), `off`. The last-known chart and its ages stay visible during outages.

## 9. WebSocket contract (`/ws`)

Client → server: `subscribe {sub, symbol, timeframe, policy}`, `replay.start {sub, …, from_us, to_us, speed,
autoplay}`, `replay.control {sub, action: play|pause|step|seek|speed, to_us?, speed?}`, `replay.stop`, `ping`.

Server → client: `hello`; `snapshot {sub, mode, cursor, candles[], instrument, last_obs, feed|replay, session}`;
`candles {sub, mode, cursor, reason: observation|interval_closed|replay, candles[], removed[]}`;
`observation {sub, cursor, obs}`; `status {feed, sessions, cursor, server_time_us}` (1 s heartbeat);
`feed_event`; `replay.state`; `replay.empty {message, suggestions}`; `resync`; `error`.

Candle payload = the course's six fields (`timestamp, open, high, low, close, volume`) + `meta` (start/end,
complete, volume_status, counts, coverage, revision, flags, provenance, aggregation version).

Consistency: the snapshot is built and the subscription registered in one synchronous step at cursor N; every
later message has cursor > N; FIFO per connection; overflow → `resync` → fresh snapshot. The browser drops any
message whose `sub` is not current (symbol/timeframe/mode switch) and aborts stale REST requests. Reconnect →
re-subscribe → fresh snapshot (zoom kept for the same view).

## 10. REST (`/api`)

`GET /health`, `/instruments`, `/status`, `/history?symbol&timeframe&source=csv|recorded&policy&include_meta`
(six-field array by default), `/candles/inspect?symbol&start_ms&timeframe&policy&cursor&clock_us&mode`,
`/observations/{id}`, `/observations?symbol&limit`, `/feed/events`, `/recordings`;
`POST /admin/outage {enabled}`, `/admin/recording-failure {enabled}` (localhost only, `LMW_ADMIN_CONTROLS=1`).

## 11. Dashboard (presentation)

Chart-led desktop layout on graphite surfaces: header (instrument, timeframe, session policy, time zone, LIVE /
REPLAY / SYNTHETIC mode, last price with source time, source age, receipt age, provider delay, upstream / browser
link / recording chips), a live watchlist strip (last price, feed state and source age per symbol; click to switch),
the chart (Lightweight Charts 5.2.1: candles + volume pane, crosshair OHLCV legend, forming bars translucent with a
"forming" marker, `R` marker for out-of-order/corrected candles, "gap" marker where data paused within a day,
"Jump to latest"), a selected-value table, the candle inspector drawer, the replay bar and collapsible detail
panels (feed events, observations, diagnostics with induced-failure controls). Up/down colours follow the course
convention (close vs. own open, volume bar takes the candle's colour) using the colour-blind-safe teal/clay pair;
every status also has a glyph and text. Keyboard: chart ←/→/Home/End/L, tabs ←/→, Esc closes the drawer, Space
plays/pauses replay; a selected candle is scrolled into view (only when it is off screen), and bars are at most
48 px wide so a view that opens on a few bars keeps older candles visible as new ones arrive. Replay presets
re-read the recordings, so "Last 5 min" ends at the latest arrival. While updates stream in (live or a 10×
replay) the inspector refreshes at most every 0.7 s and once after the last change. Unknown volume is drawn as no bar, never a
zero bar. FastAPI serves the built page with `Cache-Control: no-cache` so a rebuilt dashboard is picked up.

## 12. Safety

Binds to 127.0.0.1; WebSocket rejects foreign `Origin`s; test controls accept local clients only and are labelled
in events; no credentials exist; runtime databases, `.env` and logs are git-ignored (evidence logs excepted).

## 12a. Part 4.2: indicators, paper account, backtest

```
completed candles (SymbolBook, end <= clock) -> indicators/core.py -> values / gaps / crossovers -> /api/indicators/values -> Vue lines + markers
Vue order -> /api/paper/.../orders -> engine.submit_order (pending | rejected) -> next committed observation
          -> Collector.after_commit -> engine.fill_pending (one transaction: fill + cash + position + P&L row)
app tick (1 s) -> LiveTrader: new completed 1m candle -> valuation row; SMA strategy signal -> submit_order
backtest: recorded arrivals in obs_id order -> decide candles at their end (only earlier arrivals) -> engine on :memory:
```

Tables (schema v4): `indicator_configs` (name, kind, settings_json), `chart_settings` (`sma_cross`),
`paper_accounts` (cash as exact decimal text, strategy_json), `paper_positions` (shares, avg_cost, realized),
`paper_orders` (request_id unique per account, submitted_cursor = last obs_id known at submission, status,
reject_reason), `paper_fills` (order_id unique, price, obs_id, executed_at_us), `paper_pnl` (event_key unique per
account: `fill:<id>` or `value:<symbol>:<candle start>`; realized, unrealized or NULL = unavailable, total),
`backtest_runs` (params, summary, trades, P&L, decisions, code versions).

## 12b. Part 4.3: AI-assisted trading, vision, chat, voice

```
completed candle -> POST /api/trade-snapshots (snapshot frozen + saved, no model)
                 -> Vue captureAt(cutoff) PNG -> POST /api/trade-decisions {snapshot_id, image, purpose}
                 -> analyst  POST /v1/decisions (snapshot JSON + PNG; action, crossover, evidence)
                 -> reviewer POST /v1/decisions (same snapshot + PNG + analyst answers + backend facts; verdict)
                 -> checks.evaluate (Python rules) -> trade_decisions row (explanation, status, eligible)
purpose=automation -> bot.execute (writer thread): rechecks -> engine.submit_order + trade_executions row (one tx)
next observation -> engine._fill_one: fill + cash + position + P&L row + trade_executions.fill_id (one tx)
chat: /api/chat -> run_turn (OpenAI Responses adapter) -> tools: rules | assess_chart | read_workstation_activity
voice: browser SDP offer + decision_id -> /api/voice/sessions -> client.live.create (record as developer input)
```

Tables (schema v5, added in place): `trade_snapshots` (snapshot JSON, complete/missing, data label recorded | replay
| test), `trade_decisions` (status, proposal, verdict, eligible, checks, explanation, analyst/reviewer/chart answers,
redacted requests, PNG + sha256), `trade_bots` (automation on/off, symbol, sizes, max decision age),
`trade_executions` (one per decision; outcome order_submitted | no_order | skipped with the reason; order and fill
IDs; account state after; unique per account + strategy + symbol + interval + candle for acted-on rows).

## 13. Known limits

- Yahoo stream: sampled updates, unknown provider delay, no event ids or corrections, no futures frames observed,
  overnight equities without volume, crypto volume unusable per minute.
- Coverage compares receipt-time connection intervals with source-time candle intervals (approximate at edges).
- Calendar verified for 2026–2028 only; other years are flagged.
- *Future:* futures contracts (`FuturesSpec` reserved), provider historical bars as a separate labelled series.
