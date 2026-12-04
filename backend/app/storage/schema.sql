-- Live Market Workstation schema, version 4 (v2 adds decisions, v3 watchlist_captures, v4 the Part 4.2 indicator,
-- paper-account and backtest tables; older databases are upgraded in place by adding the new tables).
--
-- Time units (all UTC integers):
--   *_ms  milliseconds since 1970-01-01T00:00:00Z  (provider source time)
--   *_us  microseconds since 1970-01-01T00:00:00Z  (backend receipt / record time)
--
-- observations is append-only: rows are never updated or deleted. A duplicate
-- points at the row it repeats (duplicate_of); a correction points at the row it
-- replaces (supersedes). Candles are not stored; they are recomputed from these
-- rows by the versioned aggregation code, so they cannot drift from the log.

CREATE TABLE IF NOT EXISTS schema_info (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS recordings (
    recording_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    provider            TEXT    NOT NULL,              -- yahoo | fixture
    provenance          TEXT    NOT NULL,              -- live_stream | synthetic_test
    symbols_json        TEXT    NOT NULL,              -- JSON array of subscribed symbols
    started_at_us       INTEGER NOT NULL,              -- backend clock when the collector started
    ended_at_us         INTEGER,                       -- NULL while running (or after a crash)
    schema_version      INTEGER NOT NULL,
    normalizer_version  TEXT    NOT NULL,
    aggregation_version TEXT    NOT NULL,
    client_library      TEXT    NOT NULL,              -- e.g. "yfinance 1.8.0; websockets 17.4"
    config_json         TEXT    NOT NULL,              -- thresholds and options at start
    note                TEXT
);

CREATE TABLE IF NOT EXISTS connections (
    connection_id  INTEGER PRIMARY KEY AUTOINCREMENT,
    recording_id   INTEGER NOT NULL REFERENCES recordings(recording_id),
    attempt        INTEGER NOT NULL,                   -- attempt number since the last success
    url            TEXT    NOT NULL,
    induced        INTEGER NOT NULL DEFAULT 0,         -- 1 = induced-outage test attempt
    started_at_us  INTEGER NOT NULL,
    opened_at_us   INTEGER,                            -- NULL when the attempt failed
    closed_at_us   INTEGER,
    close_reason   TEXT
);
CREATE INDEX IF NOT EXISTS idx_connections_recording ON connections(recording_id, connection_id);

CREATE TABLE IF NOT EXISTS observations (
    obs_id              INTEGER PRIMARY KEY AUTOINCREMENT, -- local identity = ingestion sequence (never reused)
    recording_id        INTEGER NOT NULL REFERENCES recordings(recording_id),
    connection_id       INTEGER REFERENCES connections(connection_id),
    provider            TEXT    NOT NULL,
    symbol              TEXT,                              -- NULL only when the frame could not be decoded
    provider_event_id   TEXT,                              -- NULL for Yahoo (no event id in PricingData)
    provider_seq        INTEGER,                           -- NULL for Yahoo (no sequence number)
    corrects_event_id   TEXT,                              -- provider correction reference (fixtures)
    source_time_ms      INTEGER,                           -- provider "time" field
    receipt_time_us     INTEGER NOT NULL,                  -- backend wall clock when the frame arrived
    recorded_at_us      INTEGER NOT NULL,                  -- backend clock inside the insert transaction
    price               TEXT,                              -- decimal text rounded to the provider precision
    price_raw           REAL,                              -- value as decoded (protobuf float32)
    cumulative_volume   INTEGER,                           -- provider day_volume (running session total)
    market_hours        TEXT,                              -- provider session label
    validity            TEXT    NOT NULL CHECK (validity IN ('valid', 'invalid')),
    invalid_reason      TEXT,
    classification      TEXT    NOT NULL CHECK (classification IN ('original', 'exact_repeat', 'revision', 'quarantined')),
    duplicate_of        INTEGER REFERENCES observations(obs_id),
    supersedes          INTEGER REFERENCES observations(obs_id),
    revision            INTEGER NOT NULL DEFAULT 0,
    classification_note TEXT,
    same_time_distinct  INTEGER NOT NULL DEFAULT 0,        -- an earlier, different payload shares symbol + source time
    arrived_late        INTEGER NOT NULL DEFAULT 0,        -- source time earlier than one already recorded
    late_by_ms          INTEGER,
    payload_key         TEXT,                              -- sha256 of the canonical decoded payload
    payload_b64         TEXT,                              -- original protobuf message (base64) as received
    payload_json        TEXT,                              -- decoded fields (protobuf JSON mapping)
    raw_frame           TEXT                               -- full frame text when it could not be decoded
);
CREATE INDEX IF NOT EXISTS idx_obs_symbol_source ON observations(symbol, source_time_ms, obs_id);
CREATE INDEX IF NOT EXISTS idx_obs_payload_key   ON observations(provider, symbol, payload_key);
CREATE INDEX IF NOT EXISTS idx_obs_event         ON observations(provider, symbol, provider_event_id)
    WHERE provider_event_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_obs_receipt       ON observations(receipt_time_us);
CREATE INDEX IF NOT EXISTS idx_obs_recording     ON observations(recording_id, obs_id);

CREATE TABLE IF NOT EXISTS feed_events (
    event_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    recording_id   INTEGER REFERENCES recordings(recording_id),
    connection_id  INTEGER REFERENCES connections(connection_id),
    at_us          INTEGER NOT NULL,
    kind           TEXT    NOT NULL,
    symbol         TEXT,
    detail_json    TEXT    NOT NULL DEFAULT '{}',
    induced        INTEGER NOT NULL DEFAULT 0              -- 1 = caused by an induced failure test
);
CREATE INDEX IF NOT EXISTS idx_feed_events_at ON feed_events(at_us);
CREATE INDEX IF NOT EXISTS idx_feed_events_recording ON feed_events(recording_id, event_id);

-- Decision API requests (In-class Activity 3). One row per button press, whatever the outcome.
-- The model only interprets the captured chart image; a decision never places a trade and never
-- touches observations. Rows are written once and not updated.
CREATE TABLE IF NOT EXISTS decisions (
    decision_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at_us        INTEGER NOT NULL,              -- backend clock when the request finished
    symbol               TEXT    NOT NULL,
    timeframe            TEXT    NOT NULL,
    policy               TEXT,
    view_mode            TEXT    NOT NULL,              -- live | replay | sample (what the chart showed)
    cutoff_start_ms      INTEGER,                       -- last completed candle in the capture (marker position)
    status               TEXT    NOT NULL,              -- answered | refusal | invalid_answer | timeout |
                                                        -- provider_error | not_configured | invalid_input
    choice               TEXT,                          -- returned value; NULL unless status = answered
    choice_probability   REAL,                          -- probability whose value matches choice; NULL = unavailable
    probabilities_json   TEXT,                          -- probabilities[] exactly as returned
    confidence           REAL,                          -- separate API field; not the choice probability
    provider             TEXT    NOT NULL,              -- openai | test-double
    model                TEXT    NOT NULL,
    question_json        TEXT    NOT NULL,              -- the question object sent (instructions + choices)
    context_json         TEXT    NOT NULL,              -- the input_json data sent with the image
    limitations_text     TEXT    NOT NULL,              -- the input_text chart limitations sent
    response_json        TEXT,                          -- answers + usage as returned (no credentials)
    error                TEXT,                          -- short reason for any non-answered status
    latency_ms           INTEGER,
    image_png            BLOB,                          -- the exact PNG sent to the model
    image_sha256         TEXT,
    image_width          INTEGER,
    image_height         INTEGER
);
CREATE INDEX IF NOT EXISTS idx_decisions_symbol ON decisions(symbol, timeframe, decision_id);

-- Frozen watchlist evidence (In-class Activity 5): one row per ticker per replay cutoff, written once and never
-- changed, so advancing the replay or re-preparing the same cutoff cannot alter a saved capture. Bars are the two
-- one-minute candles completed immediately before the cutoff, computed from observations received by then.
CREATE TABLE IF NOT EXISTS watchlist_captures (
    capture_id       TEXT    PRIMARY KEY,               -- e.g. AAPL-20261119T1842Z (ticker + cutoff minute, UTC)
    symbol           TEXT    NOT NULL,
    cutoff_ms        INTEGER NOT NULL,                  -- replay cutoff (whole minute, UTC)
    policy           TEXT    NOT NULL,
    status           TEXT    NOT NULL,                  -- ready | stale | missing
    status_note      TEXT    NOT NULL,
    bars_json        TEXT    NOT NULL,                  -- [{start_ms, end_ms, open, high, low, close}] (0-2 bars)
    last_bar_end_ms  INTEGER,
    data_label       TEXT    NOT NULL,                  -- recorded | synthetic test
    created_at_us    INTEGER NOT NULL,
    image_png        BLOB,                              -- chart as rendered by the dashboard at the cutoff
    image_sha256     TEXT,
    image_width      INTEGER,
    image_height     INTEGER
);
CREATE INDEX IF NOT EXISTS idx_watchlist_captures_cutoff ON watchlist_captures(cutoff_ms, symbol);

-- ---------------------------------------------------------------- Part 4.2: indicators (prompts 9A, 9B)
-- Named indicator instances; each keeps its own validated settings so a chart configuration can be reopened.
CREATE TABLE IF NOT EXISTS indicator_configs (
    config_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    name           TEXT    NOT NULL UNIQUE,
    kind           TEXT    NOT NULL,                     -- sma | range
    settings_json  TEXT    NOT NULL,                     -- {"window": N}
    created_at_us  INTEGER NOT NULL
);
-- Small key/value store for chart settings, e.g. key 'sma_cross' -> {"short": 5, "long": 20}.
CREATE TABLE IF NOT EXISTS chart_settings (
    key            TEXT    PRIMARY KEY,
    value_json     TEXT    NOT NULL,
    updated_at_us  INTEGER NOT NULL
);

-- ---------------------------------------------------------------- Part 4.2: paper account (prompts 9C, 9D)
-- Long-only simulated accounts. Money is stored as exact decimal TEXT. Fills, cash, position and the P&L row for a
-- fill are written in one transaction. An order's request_id makes a retried request return the same order.
CREATE TABLE IF NOT EXISTS paper_accounts (
    account_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    name           TEXT    NOT NULL UNIQUE,
    kind           TEXT    NOT NULL,                     -- live | test
    starting_cash  TEXT    NOT NULL,
    cash           TEXT    NOT NULL,
    created_at_us  INTEGER NOT NULL,
    strategy_json  TEXT                                  -- SMA crossover auto-trading settings, NULL = off
);
CREATE TABLE IF NOT EXISTS paper_positions (
    account_id     INTEGER NOT NULL REFERENCES paper_accounts(account_id),
    symbol         TEXT    NOT NULL,
    shares         INTEGER NOT NULL,
    avg_cost       TEXT    NOT NULL,                     -- weighted average purchase cost per share
    realized       TEXT    NOT NULL,                     -- cumulative realized P&L for this symbol
    PRIMARY KEY (account_id, symbol)
);
CREATE TABLE IF NOT EXISTS paper_orders (
    order_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id       INTEGER NOT NULL REFERENCES paper_accounts(account_id),
    request_id       TEXT    NOT NULL,
    symbol           TEXT    NOT NULL,
    side             TEXT    NOT NULL,                   -- buy | sell
    quantity         INTEGER,                            -- NULL for close (all shares at fill time)
    close_all        INTEGER NOT NULL DEFAULT 0,
    source           TEXT    NOT NULL,                   -- manual | strategy | backtest
    note             TEXT,                               -- e.g. the crossover that triggered a strategy order
    submitted_at_us  INTEGER NOT NULL,
    submitted_cursor INTEGER NOT NULL,                   -- last obs_id known at submission; fills need a later one
    status           TEXT    NOT NULL,                   -- pending | filled | rejected
    reject_reason    TEXT,
    UNIQUE (account_id, request_id)
);
CREATE TABLE IF NOT EXISTS paper_fills (
    fill_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id         INTEGER NOT NULL UNIQUE REFERENCES paper_orders(order_id),
    account_id       INTEGER NOT NULL,
    symbol           TEXT    NOT NULL,
    side             TEXT    NOT NULL,
    quantity         INTEGER NOT NULL,
    price            TEXT    NOT NULL,
    obs_id           INTEGER,                            -- the market observation that supplied the price
    source_time_ms   INTEGER,
    executed_at_us   INTEGER NOT NULL,                   -- receipt time of that observation
    cash_after       TEXT    NOT NULL,
    shares_after     INTEGER NOT NULL
);
-- P&L history: a row after each fill and when a completed candle gives a new valuation price for an open position.
CREATE TABLE IF NOT EXISTS paper_pnl (
    row_id           INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id       INTEGER NOT NULL,
    symbol           TEXT    NOT NULL,
    event_key        TEXT    NOT NULL,                   -- fill:<fill_id> | value:<symbol>:<candle start ms>
    event            TEXT    NOT NULL,                   -- fill | valuation
    description      TEXT    NOT NULL,
    at_us            INTEGER NOT NULL,
    price            TEXT,
    price_source     TEXT    NOT NULL,                   -- e.g. "fill obs #12" or "1m close 14:31 UTC"
    price_time_ms    INTEGER,
    cash             TEXT    NOT NULL,
    shares           INTEGER NOT NULL,
    avg_cost         TEXT    NOT NULL,
    realized         TEXT    NOT NULL,                   -- cumulative realized P&L
    unrealized       TEXT,                               -- NULL = valuation unavailable
    total            TEXT,
    UNIQUE (account_id, event_key)
);

-- ---------------------------------------------------------------- Part 4.2: backtests
CREATE TABLE IF NOT EXISTS backtest_runs (
    run_id           INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at_us    INTEGER NOT NULL,
    symbol           TEXT    NOT NULL,
    params_json      TEXT    NOT NULL,
    summary_json     TEXT    NOT NULL,
    trades_json      TEXT    NOT NULL,
    pnl_json         TEXT    NOT NULL,
    signals_json     TEXT    NOT NULL,
    versions_json    TEXT    NOT NULL
);

-- Part 4.3 (schema v5): AI-assisted trading. A frozen snapshot is created before any model call; a decision row
-- holds the analyst's proposal, the reviewer's verdict and the Python checks; an execution row records what the bot
-- did with it (order submitted, no order for hold/wait, or skipped with the reason).
CREATE TABLE IF NOT EXISTS trade_snapshots (
    snapshot_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at_us    INTEGER NOT NULL,
    account_id       INTEGER NOT NULL,
    symbol           TEXT    NOT NULL,
    timeframe        TEXT    NOT NULL,
    candle_start_ms  INTEGER,                            -- the completed candle the decision is about
    decision_time_ms INTEGER NOT NULL,                   -- clock used: wall clock live, replay clock in replay
    data_label       TEXT    NOT NULL,                   -- recorded | replay | test (synthetic)
    complete         INTEGER NOT NULL,                   -- 0: ineligible for a paper order (see missing)
    missing          TEXT,
    snapshot_json    TEXT    NOT NULL
);
CREATE TABLE IF NOT EXISTS trade_decisions (
    decision_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at_us    INTEGER NOT NULL,
    snapshot_id      INTEGER NOT NULL REFERENCES trade_snapshots(snapshot_id),
    account_id       INTEGER NOT NULL,
    symbol           TEXT    NOT NULL,
    timeframe        TEXT    NOT NULL,
    candle_start_ms  INTEGER,
    purpose          TEXT    NOT NULL,                   -- question (manual) | automation
    status           TEXT    NOT NULL,                   -- answered | timeout | invalid_answer | refusal |
                                                         -- provider_error | not_configured | missing_input | invalid_image
    proposal         TEXT,                               -- analyst choice: buy | sell | hold | wait | close
    proposal_probability REAL,
    verdict          TEXT,                               -- reviewer choice
    eligible         INTEGER NOT NULL,                   -- 1 only if every check passed
    checks_json      TEXT    NOT NULL,
    explanation      TEXT    NOT NULL,
    analyst_json     TEXT,
    reviewer_json    TEXT,
    chart_json       TEXT,                               -- crossover / evidence answers vs the Python crossover
    provider         TEXT,
    analyst_model    TEXT,
    reviewer_model   TEXT,
    request_json     TEXT,                               -- what was sent (image replaced by its sha256)
    error            TEXT,
    latency_ms       INTEGER,
    image_png        BLOB,
    image_sha256     TEXT,
    image_width      INTEGER,
    image_height     INTEGER
);
CREATE INDEX IF NOT EXISTS trade_decisions_by_symbol ON trade_decisions(symbol, decision_id);
CREATE TABLE IF NOT EXISTS trade_bots (
    account_id       INTEGER PRIMARY KEY,
    enabled          INTEGER NOT NULL,
    symbol           TEXT    NOT NULL,
    timeframe        TEXT    NOT NULL,
    buy_quantity     INTEGER NOT NULL,
    sell_quantity    INTEGER NOT NULL,
    max_age_s        INTEGER NOT NULL,
    started_at_us    INTEGER,
    updated_at_us    INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS trade_executions (
    execution_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    decision_id      INTEGER NOT NULL UNIQUE,
    account_id       INTEGER NOT NULL,
    strategy         TEXT    NOT NULL,
    symbol           TEXT    NOT NULL,
    timeframe        TEXT    NOT NULL,
    candle_start_ms  INTEGER NOT NULL,
    at_us            INTEGER NOT NULL,
    outcome          TEXT    NOT NULL,                   -- order_submitted | no_order | skipped
    reason           TEXT    NOT NULL,
    order_id         INTEGER,
    fill_id          INTEGER,                            -- set in the fill transaction
    account_json     TEXT                                -- cash and position right after this step
);
-- One acted-on decision per account, strategy, symbol, interval and candle (skips are logged but do not count).
CREATE UNIQUE INDEX IF NOT EXISTS trade_executions_once
    ON trade_executions(account_id, strategy, symbol, timeframe, candle_start_ms) WHERE outcome != 'skipped';
CREATE INDEX IF NOT EXISTS trade_executions_by_order ON trade_executions(order_id);

-- Human-readable view used in evidence queries.
CREATE VIEW IF NOT EXISTS observations_readable AS
SELECT obs_id,
       symbol,
       price,
       cumulative_volume,
       market_hours,
       classification,
       duplicate_of,
       supersedes,
       revision,
       strftime('%Y-%m-%dT%H:%M:%fZ', source_time_ms / 1000.0, 'unixepoch')   AS source_time_utc,
       strftime('%Y-%m-%dT%H:%M:%fZ', receipt_time_us / 1000000.0, 'unixepoch') AS receipt_time_utc,
       receipt_time_us / 1000 - source_time_ms                                 AS receipt_lag_ms,
       validity,
       invalid_reason,
       recording_id,
       connection_id
FROM observations;
