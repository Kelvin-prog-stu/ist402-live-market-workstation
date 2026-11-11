# Evidence log (curated)

Selected entries for Part 4.1. Each connects the question or intended change, the prompt/instruction excerpt,
the resulting files, a test or browser observation, the decision, and what remains uncertain. Times are
2026-11-11. No credentials exist in this project; nothing personal or third-party private is included.
Files are referenced by path; the first commit is `97f8f08` and `report.md` names the submitted commit.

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

### E10 · Deliverables revised after reading Canvas

- **Instruction:** "upload only report.md … GitHub repository … commit identifying the submitted version … one
  video lasting 30 seconds to 1 minute" (Assignment 4 overview §6); AI-USE.md and a curated evidence log.
- **Change:** `report.md` (root) replaces a draft submission report; `AI-USE.md` replaces `docs/ai-use.md`; this log.
- **Then:** the student chose a private GitHub repository (created and pushed 2026-11-11, first commit `97f8f08`)
  and will add the instructor as a collaborator; the video is committed with the evidence.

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

### E12 · Which volume is real? Stream total vs Yahoo history

- **Question:** does the stream's running `day_volume` measure the same thing as other volume figures?
- **Observation (12:37–12:41 ET):** the stream total matched Yahoo's quote volume within ~1 % for AAPL, MSFT, NVDA
  and SPY, but Yahoo's own 1-minute *history* summed to 2.2–5.3× more (AAPL 62.0M vs 14.9M). An independent quote
  (CNBC: 14,378,790 shares at 12:39 PM ET) agreed with the stream, not with the history bars.
- **Decision:** keep candle volume derived from the stream's running total; never mix provider history bars into
  it (provider history stays a separate, labelled source if it is ever shown). Report the comparison in
  `docs/verification.md` §2.
- **Uncertainty:** the stream's total differed from the CNBC figure by a few percent (different moment and data
  source); minute volumes are "shares reported by the stream", not audited exchange totals.

### E13 · First live capture passed, but the inspected candle was not on the chart

- **Observation:** capture `live-20261111T173731Z` (12:37–12:42 ET) passed 14/14 checks, yet screenshots
  `02-inspector.png`, `05-…` and `06-…` show the inspector for the 12:38 candle while the chart shows only 12:39 and
  12:40. After the backend restart (`08b-…`) the same candle is visible with its "pinned" marker.
- **Evidence:** the page opened when one bar existed; `setAll` fitted that bar to ~200 px, and Lightweight Charts
  keeps the bar spacing as new bars arrive, so older bars slid off the left edge. Keyboard selection (End, ←, ←)
  never scrolled the chart. Passing checks compared values, not what was visible.
- **Files:** `frontend/src/lib/chart.js` (`maxBarSpacing: 48`; `select` → `_reveal` → `revealShift`),
  `frontend/src/lib/chart.test.js` (4 tests).
- **Verification:** built-in browser at 700 px width, zoomed in so 12:36–12:37 were off screen: Home selected
  12:36 and the chart scrolled to its marker; 1D view shows one bar at normal width. SmokeTest 10/10 (`175053Z`).
  The capture was repeated with the fixed code (§7).
- **Decision:** keep the first capture's screenshots, JSON and logs as evidence of the problem (its screen
  recording stays on this computer); the submitted capture is named in `docs/verification.md` §7.

### E14 · Replay presets read an old list of recordings

- **Observation (built-in browser):** at 12:48:54 ET, "Last 5 min" produced a range ending 12:47:34, the moment the
  page loaded; the recording label still showed the old end time and observation count.
- **Files:** `frontend/src/components/ReplayBar.vue` (presets and *Start replay* reload recordings; the default
  range is applied when the chosen recording changes, keyed on its id so reloads do not overwrite a user's range).
- **Verification:** after the fix, "Last 5 min" at 12:48:54 gave 12:43:53–12:48:53 and the label refreshed.

### E15 · Rebuilt dashboard not loaded by an open browser

- **Observation:** after `npm run build`, reloading the page still ran the previous bundle; `fetch('/')` returned the
  new `index.html`, which the server sent without `Cache-Control`, so the browser had reused its cached copy.
- **Files:** `backend/app/main.py` (`DashboardFiles`: pages get `Cache-Control: no-cache`; content-hashed assets stay
  cacheable), `backend/tests/test_api.py::test_dashboard_page_is_revalidated_but_hashed_assets_stay_cacheable`.

### E16 · Second live capture stopped by a character the console could not write

- **Observation:** run `live-20261111T175118Z` passed step 1, then stopped:
  `UnicodeEncodeError: 'charmap' codec can't encode character '●'` while printing a check whose observed
  text contained the status dot "●". Its output had been redirected to a log file.
- **Evidence:** with output redirected, Python on Windows encodes with the code page (cp1252), which has no "●";
  the first capture's output had been UTF-8. One-line reproduction: `print('● …') > file` → exit 1.
- **Files:** `scripts/services.py` (`utf8_output`), called by `capture_evidence.py` and `smoke_test.py`.
- **Verification:** the same one-liner after `utf8_output()` → exit 0, file contains "●"; SmokeTest `175541Z` 10/10
  with its output piped; capture repeated (§7). The stopped run's JSON, logs and two screenshots are kept.

### E17 · Third live capture passed, but the inspector froze during the fast replay

- **Observation:** capture `live-20261111T175540Z` passed 14/14, but its video (frames saved as
  `10-highlight-replay-midway-inspector-stale.png` and `11-…`) shows, at replay clock 12:57:04 with 79/156 arrivals
  released, the 12:56 candle complete on the chart while the inspector still said "This candle did not exist yet at
  the replay clock". The end-of-replay screenshots were correct, which is why the checks passed.
- **Evidence:** the inspector refresh was *debounced* (each update restarted a 700 ms timer). At 10× speed a
  replay update arrives about every 100 ms, so the timer never expired until the replay stopped; the inspector kept
  the answer it fetched at the start of the range, before the candle existed.
- **Files:** `frontend/src/lib/refresher.js` (throttle: at most one refresh per 700 ms while updates continue, and
  one after the last), `frontend/src/lib/refresher.test.js` (4 tests with fake timers; a 10× stream gives 4 refreshes
  in 3 s where the debounce gave none), `frontend/src/App.vue`.
- **Verification:** SmokeTest `180345Z` 10/10; capture repeated (§7).
- **Decision:** checks that compare final values cannot see a stale view in between; the highlight video is now
  reviewed frame by frame before it is used.

### E18 · Fourth live capture: a check that measured the wrong thing

- **Observation:** capture `live-20261111T180344Z` passed 13/14; "replay did not add observations" expected 156
  AAPL rows and found 157. Its video confirmed the E17 fix (mid-replay inspector at clock 13:04:58 showed the
  candle partly built).
- **Evidence (read-only SQL on the run's database):** all 157 AAPL rows belong to the live recording; row #658 was
  received by the reconnected live connection at 18:07:23.359Z, 0.27 s after step 6b was logged (18:07:23.087Z)
  and 0.04 s before that connection closed ("collector stopped", 18:07:23.398Z). The script counted *before*
  stopping the live backend and counted again right after the restart, *before* either replay ran, so the check
  raced the live feed and never measured replay.
- **Files:** `scripts/capture_evidence.py` (`db_rows`: all observation rows and the highest id, counted after the
  live backend has exited and again after both replays; check renamed "no observations written by the live-off
  backend or the two replays").
- **Verification:** on this run's database the new query gives 658 rows, highest id 658, unchanged since the live
  backend stopped; capture repeated (§7).

### E19 · A CI run failed on a timing-dependent test

- **Observation:** GitHub Actions run 43076725910 on `dfe97c6` (documents only; same code as `f3a91ed`, whose run
  passed) failed in `test_collector.py::test_induced_outage_uses_failing_attempts_and_recovers` with
  `assert 0 >= 1`: no reconnect attempt against the unreachable test endpoint had been recorded.
- **Evidence:** the test ended the induced outage as soon as the feed counted as unavailable, which is time-based
  (0.4 s in tests). Before its first induced retry the collector commits three rows (connection closed, two feed
  events, `synchronous=FULL`) and waits a 0.1 s backoff; on a slow disk that takes longer than 0.4 s, and ending
  the outage during the backoff wakes the collector straight into a normal reconnect. Reproduced locally by adding
  0.35 s to the connection-closed write: the same `assert 0 >= 1`. Slowing writes also broke
  `test_upstream_failure_while_browser_stays_connected`: 12 scripted refusals stood in for "long enough", and its
  0.3–0.4 s states could fall between the test's samples.
- **Files:** `backend/tests/test_collector.py` only (the outage lasts until an induced attempt is recorded; refusals
  continue until UNAVAILABLE was reported and an attempt failed; that test uses 1 s / 2 s state windows). No
  application code changed.
- **Verification:** the collector tests pass under six slowed-write patterns (up to +0.35 s on one write, +0.2 s on
  every write) and in 15 repeated normal runs; the full suite passes (72), also with every write slowed by 0.1 s.
  `source_manifest.py --check` against the live capture's manifest lists only this test file.
- **Uncertainty:** the CI runner's real write latency was not measured; the tests no longer depend on it.
