# IST 402 Part 4.1 — Market Data and Dashboard Prompt

Build a polished, trustworthy foundation for my future Quant Futures Trading System while fully completing Part 4.1.

**Deadline supplied:** Thursday, November 12, 2026, at 11:59 p.m.; verify the Canvas course timezone.

---

You are my senior full-stack engineer and market-data systems engineer. Implement **IST 402, Assignment 4.1, Part 1 — Market Data and the Dashboard**. Deliver a working client-server application with actual Yahoo Finance streaming, updating candlesticks and volume, SQLite persistence, replay, and verifiable working evidence.

Make the interface feel like a serious trading workstation. Its signature interaction should let me click a candle, inspect the observations behind it, and replay what the application knew at that moment.

Complete the implementation, browser verification and documentation. **Do not submit or upload anything to Canvas.**

## 1. Inspect the project and establish scope

Read the course starter, existing code, AGENTS.md, Assignment 4 overview, Understanding Candle Charts activity, Getting Started with Trading Workstation activity, and current Part 4.1 instructions when accessible.

Preserve the required course stack. Earlier materials identified Vue, FastAPI and SQLite; confirm the actual starter before changing architecture. Preserve unrelated work and reuse working components.

My personal quant projects can inform reusable contracts and visual design, but the course application must start independently. Keep this release focused on market data, charting, recording, inspection and replay. Future broker integration, strategies and agents should not become prerequisites.

Use the supplied requirements as acceptance criteria:
- Actual Yahoo streaming and WebSocket communication.
- Updating candlesticks and corresponding volume.
- Visible source, observation age and feed status.
- SQLite retrieval and replay.
- Preserved identities, source/receipt times, revisions and candle completion.
- Explained and tested duplicate, revised and out-of-order handling.
- Live-to-browser-and-database evidence, including feed unavailability.
- README, agent instructions, design notes, schema and safe startup documentation.

CSV loading is ungraded practice. Fixtures and recordings support testing; they do not replace a real streaming demonstration.

Make reasonable reversible decisions and continue implementation. Ask only about genuinely blocking missing information.

## 2. Establish the live pipeline first

Implement:

**Yahoo stream → provider adapter → validation/normalization → SQLite commit → aggregation → backend WebSocket → browser chart and inspector.**

Inspect the installed Yahoo client, its documentation and actual payloads. Verify timestamp units, price meaning, instrument identifiers and volume semantics rather than assuming field meanings.

Use a supported Yahoo streaming connection and a real backend-to-browser WebSocket. Historical polling alone is insufficient. Historical data may seed the chart if its provenance and reconciliation with streaming data are explicit.

Start with one instrument that demonstrably streams price and usable volume. Add a bounded watchlist only after the core path works. Use one collector per subscription set and fan out to clients.

Commit observations before claiming they are persisted. Surface database failures and recording lag. Implement a consistent initial snapshot followed by incremental updates, with an ordered boundary/cursor that prevents gaps during connection or reconnect.

Use bounded reconnect backoff. Keep chart updates incremental, preserve zoom and selection, and discard stale responses after instrument, timeframe or mode changes.

## 3. Preserve identity and history in SQLite

Design a small documented schema covering:
- Recording metadata: provider, instrument, provenance, time range and aggregation/schema versions.
- Observation arrivals: stable local ID, ingestion sequence, provider ID/sequence when present, source time, backend receipt time, original relevant payload and normalized values.
- Classification and relationships: validity, duplicate-of or supersedes references where defensible, revision and reason.
- Feed events: connection changes, unavailable conditions, recovery and detected gaps.
- Candle projections if stored: interval, OHLCV, completion, coverage, revision and a reproducible link/query to contributing observations.

Store timestamps consistently in UTC and document their units. Distinguish local receipt identity from provider event identity. Preserve raw observations while allowing current candle projections to update transactionally.

Apply these rules:
- **Duplicates:** Exclude demonstrably repeated logical observations from aggregation. Retain enough receipt information to explain the decision. Matching price and timestamp alone do not establish duplication.
- **Revisions:** Retain the original and link identifiable corrections. Recompute affected candles and higher timeframes. Different same-timestamp messages are not automatically revisions.
- **Out-of-order arrivals:** Preserve receipt order, aggregate by source time, and recompute affected price and volume values.
- **Ambiguous identity:** Document fallback rules and their limits. Preserve distinct messages when their relationship cannot be established.
- **Invalid values:** Reject or quarantine with an inspectable reason.

Use parameterized SQL, relevant indexes, atomic writes and a clear initialization/migration command. Restarting must preserve recordings. Keep secrets and private runtime databases out of commits.

## 4. Calculate honest candles and volume

Use explicit timezones and half-open intervals: [start, end). Implement the required starter timeframes, beginning with correct one-minute candles and a verified higher-timeframe view.

For eligible observations sorted by source time, compute first open, maximum high, minimum low and last close. Define a stable tie-breaker for equal timestamps.

If the feed provides sampled price updates, describe candles as aggregated from observed updates; do not claim complete exchange tick coverage. Keep provider historical OHLCV distinguishable from locally aggregated bars.

Verify volume semantics:
- Sum volume only when the source field actually represents incremental traded size.
- For cumulative session volume, establish a baseline, derive changes in source-time order, and handle resets and corrections.
- Recalculate affected contributions after late arrivals.
- If a gap crosses candle boundaries, acknowledge uncertain allocation instead of claiming exact per-bar volume.
- Represent missing volume or baseline as unknown/partial, not zero. Do not repeat cumulative session volume as each candle's volume.

Higher timeframes use first open, maximum high, minimum low, last close and eligible volume sum. Propagate coverage and volume-quality limitations.

Preserve whether the candle is complete. Define completion as the interval having ended under the relevant clock, and track data coverage separately. A completed interval may still receive corrections.

Close intervals even without a new price update. Do not fabricate flat candles for gaps without an explicit presentation policy. Respect the supported instruments' session calendars and timezone behavior.

## 5. Build a polished, inspectable interface

Use a chart-led desktop layout with a graphite background, restrained borders, readable typography, tabular numerals and accessible directional colors. Reuse suitable existing design tokens. Keep the chart dominant and use collapsible secondary panels.

**Market header:** instrument, provider, timeframe, timezone, LIVE/REPLAY mode, last price/time, observation age, upstream connection, browser connection and recording status.

Distinguish source-observation age, time since backend receipt and browser heartbeat. A healthy browser socket does not establish a healthy upstream feed. Show provider delay status when known; otherwise state that it is unknown.

**Chart:** use the starter's suitable charting library or TradingView Lightweight Charts. Check the installed API version and include required attribution. Synchronize candles and volume, show crosshair OHLCV, preserve pan/zoom, distinguish forming bars and provide “Jump to latest.”

**Candle inspector:** clicking a candle pins a drawer with its interval, OHLCV, completion, coverage, provenance, aggregation version, contributing observation IDs, source/receipt times and revision history. Provide a route to database evidence and “Replay this interval.”

**Feed status:** distinguish connecting, receiving, quiet/stale, reconnecting, unavailable and recording failed. Define configurable thresholds. Do not infer market closure from silence alone. Retain last-known data with a visible age during outages.

Use accessible labels, keyboard navigation, non-color status cues and a readable selected-value table. Include intentional loading, empty, partial and error states. Every visible control should work.

## 6. Replay the same pipeline under a controlled clock

Support recording/range selection, play, pause, step, speed adjustment, seeking and return to live.

Replay arrivals in recorded receipt/ingestion order while using source time for candle membership. A late event or correction becomes available only when playback reaches its original arrival.

Use one replay clock for charts, freshness, status and interval completion. Clearly label the recording date and REPLAY mode. Keep independent live collection isolated from replay presentation.

Reuse aggregation logic. Preserve the configuration/version needed to reproduce results. Never insert replayed observations as new live arrivals.

For seeking, rebuild from sufficient prior history or a validated checkpoint, including any required cumulative-volume baseline. Keep original recordings unchanged. Show an actionable empty state when the requested range has no data.

## 7. Test correctness and failure behavior

Write focused tests for:
- Known OHLCV results and timeframe boundaries.
- Identified duplicates without double counting.
- Distinct same-timestamp observations.
- Identifiable corrections with original versions retained.
- Late arrivals affecting price and volume.
- Missing volume/baselines, cumulative resets and relevant session boundaries.
- Candle closure when no new message arrives.
- Persistence across restart and consistent rebuilds.
- Upstream failure while the browser remains connected.
- Database write failure and honest recording status.
- Snapshot/reconnect consistency and instrument/timeframe/mode switches.
- Replay parity at the same recorded cutoff.

Use small hand-calculated fixtures and the course examples where available. Label synthetic data clearly. Include a late arrival and correction whose effects I can explain manually.

Separately verify actual Yahoo streaming. Record genuine observations and trace them through the database to the browser. If access fails, continue independent implementation and report the required live check as incomplete. Do not fabricate passing evidence.

## 8. Demonstrate the complete working path

Capture this sequence with actual Yahoo observations:
1. Show a live price/candle and volume update, with source, timestamps and status.
2. Select a candle and identify a contributing observation.
3. Show its SQLite row and relevant source/receipt fields.
4. Intentionally interrupt upstream connectivity while leaving backend and browser running.
5. Show the resulting unavailable/stale state and retained last-known chart. Identify this as an induced failure test.
6. Replay the captured interval while upstream is unavailable.
7. Restart and retrieve the recording to prove persistence.

Record the tested time, symbol, code revision, observation IDs, query and expected/observed results. Provide a concise local video or permitted screenshots plus supporting notes. Do not invent links, commits or test outcomes.

## 9. Document and hand over

Maintain:
- **README.md:** prerequisites, dependency versions, setup/start/stop commands, configuration, database initialization, live capture, replay, tests and troubleshooting.
- **AGENTS.md:** structure, validation commands and identity/aggregation/replay invariants future edits must preserve.
- **Design notes:** data-flow diagram, schema/indexes, WebSocket contracts, timestamp rules, deduplication/revisions, volume semantics and completion/coverage.
- **Verification notes:** actual checks, live evidence, failure/recovery, replay parity and remaining limitations.
- **AI-use record:** assistance and decisions I should be able to explain, according to course requirements.
- **Submission report:** the current Canvas-required format with accurate working-evidence links. Confirm required filenames and packaging.

Use safe environment-variable examples without credentials. Verify initialization and startup from a clean checkout or equivalent fresh environment.

Build in this order: real stream and SQLite → chart and WebSocket → freshness/status → edge-case correctness → replay and unavailable-feed behavior → inspector and polish → evidence and documentation.

Keep modules small: provider, storage, aggregation, replay and presentation. Leave extensible instrument metadata and typed observation contracts for future futures integration without requiring a broker or personal trading database.

The finished demonstration should let me say:

**“This candle came from these Yahoo observations. They were stored at these times. This is how duplicates and corrections were handled. When the feed failed, the dashboard showed it. I can replay what the application knew.”**

Deliver the working application, exact commands, changed revision/files, verification results, demonstration assets and review-ready submission material. Give me a short explanation of the implementation so I can present it. State incomplete checks plainly. **Leave Canvas unsubmitted.**

