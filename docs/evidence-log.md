# Evidence log (curated)

Selected entries for Part 4.1. Each connects the question or intended change, the prompt/instruction excerpt,
the resulting files, a test or browser observation, the decision, and what remains uncertain. Times are
2026-11-11. No credentials exist in this project; nothing personal or third-party private is included.
Commits: none yet at the time of writing (student review first); files are referenced by path.

---

### E1 · What do the Yahoo fields actually mean?

- **Prompt:** "Inspect the installed Yahoo client, its documentation and actual payloads. Verify timestamp units,
  price meaning, instrument identifiers and volume semantics rather than assuming field meanings." (master prompt §2)
- **Observation:** 75 s probe at 06:20 UTC, 124 real frames. `time` = epoch ms; price float32; equities overnight
  `market_hours=4` and **no `day_volume`**; crypto `day_volume = vol_24hr = last_size` (rolling 24 h); no event ids;
  **zero futures frames** (ES=F, NQ=F, MNQ=F …) in two probes.
- **Files:** `backend/app/provider/yahoo.py` (documented facts), `backend/app/instruments.py` (volume semantics per
  instrument), `backend/tests/fixtures/yahoo_frames_captured_2026-11-11.json`, `tests/test_yahoo_normalize.py`.
- **Decision:** store ms source times, round price to `price_hint`, treat crypto volume as unusable per minute,
  keep futures out of the watchlist.
- **Uncertainty:** `market_hours=4` = overnight is inferred; regular-session `day_volume` behaviour is checked in
  `docs/verification.md` §7.

### E2 · Revised approach: keep yfinance, but not its listen loop

- **Prompt:** "Use a supported Yahoo streaming connection … Use bounded reconnect backoff." / "original relevant payload".
- **Evidence:** reading `yfinance/live.py` (1.8.0): `listen()` passes only the decoded dict, and after an error
  sleeps 3 s and calls `_connect()`, which does nothing while the old socket object is still set.
- **Files:** `provider/yahoo.py` (`YahooStream` reads frames from the socket yfinance opened),
  `live/collector.py` (backoff 1→2→4… capped at 30 s, ±20 % jitter).
- **Observation:** live induced outage 06:54:09–06:54:51 UTC: receiving → reconnecting (≤ 1 s) → unavailable
  (30.1 s) → reconnected ~1 s after the test ended; `gap_detected` event. Test `test_collector.py`.
- **Decision:** yfinance for connect/subscribe/heartbeat + protobuf schema; our own frame loop and reconnects.
- **Uncertainty:** uses yfinance's private `_ws` attribute; yfinance is pinned to 1.8.0 for that reason.

### E3 · Duplicates vs. same-second updates

- **Prompt:** "Matching price and timestamp alone do not establish duplication." / course prompt 6.
- **Observation:** real stream: 3 byte-identical repeats ~1 s after the original; 14 of 107 symbol-seconds held
  *different* updates. In the browser, NVDA 02:09 ET: **#317 excluded as exact repeat of #315**.
- **Files:** `storage/recorder.py` (`_classify`), `aggregation/book.py` (exclusion).
- **Test:** `test_recorder.py::test_same_observation_twice_is_an_exact_repeat`,
  `::test_changed_value_with_same_source_time_is_kept_as_distinct`.
- **Decision:** a repeat must match every decoded field; same-second differences stay distinct, ordered by arrival.
- **Uncertainty:** without a volume field, two real same-price trades in one second look identical; dropping one
  cannot change OHLC (documented limit).

### E4 · Revised rule: what counts as a running-volume regression

- **First version:** any decrease of the running total inside a minute = regression → volume unknown.
- **Evidence:** real data has several distinct updates per second, and arrival order within a second is not
  guaranteed, so a harmless inversion would have hidden valid volume.
- **Files:** `aggregation/book.py` (`_Bucket._append_summary`: compare with totals at *earlier source times* only).
- **Test:** `test_volume.py::test_same_second_inversion_is_not_a_regression`,
  `::test_running_total_drop_is_unknown_then_rebaselined`.
- **Decision:** inversions within one source second resolve to the larger total; a lower total at a later second is
  a regression (unknown, then re-baseline).

### E5 · Failure seen in the browser: every candle marked "R"

- **Observation:** first desktop screenshot (NVDA, 02:0x ET) showed `R1` under most candles.
- **Evidence:** inspector revision history: the minute's last updates (source :59) arrived 1–3 s after the minute
  ended — transport lag, not corrections.
- **Files:** `aggregation/book.py` (`revision` vs `late_revision`), `frontend/src/lib/chart.js` (`_markers`).
- **Test:** `test_candles.py::test_course_candle_with_middle_observation_delivered_late` (revision 1, late_revision 1).
- **Decision:** count all post-completion changes, but mark only out-of-order arrivals and corrections on the chart.

### E6 · Failure in the SQLite evidence: identical receipt and record times

- **Observation:** evidence dialog for #317 showed `recorded_at_us == receipt_time_us` although they are stamped
  milliseconds apart.
- **Evidence:** 200 000 calls of `time.time_ns()` produced 33 distinct values (~0.5 ms steps) on Windows/Python
  3.12; `GetSystemTimePreciseAsFileTime` produced 61 454 (1 µs) and agreed within 0.4 ms.
- **Files:** `backend/app/timeutil.py` (`now_us`).
- **Decision:** use the precise wall clock (what Python 3.13 itself switched to).
- **Uncertainty:** accuracy still depends on the computer's clock synchronization.

### E7 · Failure in the replay dry run: "Stale" where "Unavailable" was expected  ← featured in report.md

- **Question:** does replay show the feed status the live app showed at that moment?
- **Observation:** dry-run screenshot `overnight-dryrun-20261111T072857Z/06-replay-while-unavailable.png` showed
  *Upstream (recorded) Stale* during an induced outage.
- **Evidence:** `connections` held a row with `closed_at_us IS NULL` from an earlier run whose backend had been
  killed (Windows `terminate()` skips shutdown), so replay saw a "still open" connection with no data → stale.
- **Generated code (decision):**

```python
# backend/app/storage/recorder.py — Store.close_dangling (runs at every startup)
UPDATE connections SET
    closed_at_us = COALESCE((SELECT MAX(o.receipt_time_us) FROM observations o
                             WHERE o.connection_id = connections.connection_id),
                            opened_at_us, started_at_us),
    close_reason = 'not closed by its process (stopped abruptly); close time estimated as last receipt'
WHERE closed_at_us IS NULL
```

```python
# scripts/services.py — Backend.stop: ask uvicorn to shut down so the collector closes its rows
self.proc.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGINT)
```

- **Verification:** graceful stop test: recording ended, connection closed with reason "collector stopped" in
  0.3 s; restart log `reconciled rows left open by a previous process: {'connections_closed': 3, 'recordings_ended': 3}`;
  test `test_recorder.py::test_rows_left_open_by_a_killed_process_are_closed_at_the_last_receipt`.
- **Uncertainty:** the reconciled close time is an estimate (labelled as such in the row and a
  `previous_run_reconciled` event).

### E8 · SmokeTest failure and fix

- **Run 20261111T072311Z:** 8 passed, 2 failed — the CSV 09:31 candle check read 104.00/1,500: arrow keys did not
  move from a pinned CSV candle. **Fix:** `App.vue` `moveSelection` uses the pinned candle in every mode.
- **Runs 20261111T072335Z, 20261111T073414Z:** 10/10. Reports in `docs/evidence/smoke/`.

### E9 · Concurrency bug found by the tests

- **Observation:** `IndexError: pop from an empty deque` in `test_collector.py` — the run loop and the 1 s tick
  flushed pending feed events at the same time (one event written twice).
- **Files:** `live/collector.py` (`_events_lock`). **Decision:** serialize event flushing with an `asyncio.Lock`.
  Five consecutive full test runs stable afterwards.

### E11 · Why did pre-market frames have no session label?

- **Observation:** the overnight recording (02:44–06:21 ET) showed overnight frames (`market_hours=4`) until 04:00 ET,
  then no equity frames until 05:20 ET, then frames with `market_hours` **and** `day_volume` missing.
- **Evidence:** protobuf3 does not serialize fields equal to their default (0). The 05:20 ET resumption matches the
  pre-market window, and code 0 is `PRE_MARKET` in yfinance's proto comments.
- **Files:** `provider/yahoo.py` (absent `market_hours` → `pre`), `NORMALIZER_VERSION = "yahoo-norm-2"`,
  test `test_yahoo_normalize.py::test_absent_market_hours_is_pre_market_because_proto3_omits_zero`.
- **Decision:** label absent `market_hours` as pre-market, but do **not** read an absent `day_volume` as zero:
  "not sent" and "zero" are indistinguishable, so volume stays unknown until a running total arrives.
- **Uncertainty:** whether Yahoo's `day_volume` counts only regular-session shares is checked at the open (§7).

### E10 · Deliverables revised after reading Canvas

- **Instruction:** "upload only report.md … GitHub repository … commit identifying the submitted version … one
  video lasting 30 seconds to 1 minute" (Assignment 4 overview §6); AI-USE.md and a curated evidence log.
- **Change:** `report.md` (root) replaces a draft submission report; `AI-USE.md` replaces `docs/ai-use.md`; this log.
- **Remaining:** repository creation/push and the video link need the student's decisions.
