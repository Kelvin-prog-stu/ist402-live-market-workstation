# IST 402 · Assignment 4 · Part 4.2 — Indicators, Simulated Trading, and Backtesting

**Student:** Kelvin Asiedu · **Course:** IST 402 Section 003, Fall 2026
**GitHub repository:** https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation · **Submitted version (commit):** `83273c2a7ce6936b7611a70f98225bfb868215b2`
**Video (49 s):** https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation/blob/83273c2a7ce6936b7611a70f98225bfb868215b2/docs/evidence/part42-video-20261120T011438Z/part42-demo.webm

The workstation from Part 4.1 (Yahoo Finance stream → SQLite → candles → FastAPI WebSocket → Vue dashboard) now
derives a simple-moving-average (SMA) crossover signal, applies it in a simulated account, and backtests it on the
recorded data using only what was known at each decision time.

## 1. What was completed

**Indicators.** Two SMAs of user-chosen lengths (whole numbers, short < long; saved in SQLite) are computed in
Python from the closes of **completed** candles and drawn as two lines over the candles, with ▲/▼ markers on
confirmed crossovers and the values at the candle under the pointer in the legend. A small indicator interface
(completed candles + validated settings → one value or a warm-up gap per candle, with a unit) serves the SMA and a
second type, the **rolling price range** (highest high − lowest low of N candles), which users add as named
instances from the dashboard. Each named instance keeps its own settings in SQLite. Live, replay and backtest use
the same calculation.

**Simulated trading and accounting.** A long-only paper account in SQLite with cash, positions, **orders**
(pending / filled / rejected, with the reason), **fills** (price, the market observation that supplied it,
execution time), **realized, unrealized and total P&L**, and a **P&L history** (a row after each fill and at each
completed 1-minute close while a position is open). Buy, Sell, Close position, Hold and Wait are on the dashboard.
*Auto-trade the SMA crossover* applies the strategy to the live account: on an upward crossover while flat it buys
the chosen number of shares, on a downward crossover it closes the position. The assumptions are listed on the
page (*How the simulation works*) and in §3.

**Backtesting.** A backtest view replays a recorded day's observations in their original order, decides each
1-minute candle **at its end with only the arrivals received by then**, fills orders at the next recorded price
with the same execution engine (on an in-memory copy of the paper tables), and shows the trades, fills, the
crossover decisions, equity, drawdown, exposure and buy-and-hold over the same span, with a statement of what the
run establishes and what it leaves uncertain (§5).

**Tests and CI.** 131 backend tests, 24 frontend tests and a 27-check browser SmokeTest (10 from Part 4.1, 17 new)
that runs on every push in GitHub Actions together with the backend and frontend tests.

## 2. Key design decisions

1. **Only completed candles are indicator inputs.** Python receives the candles but uses only those whose interval
   has ended by the clock in use: the wall clock live, the replay clock in replay, the candle's end in the
   backtest. A forming candle has no SMA value ("n/a: forming" in the legend) and **cannot trigger a crossover**;
   its crossover, if any, appears once it has ended. Values are exact decimals; comparisons use full precision and
   rounding happens only on screen.
2. **Crossover rule (course prompt 9A).** The first comparable unequal pair sets a side, a tie keeps the last side,
   and only a change of side is a signal.
3. **One execution engine** (`backend/app/paper/engine.py`) for manual orders, the live strategy and the backtest,
   so the accounting tested against the course examples is the accounting the backtest uses.
4. **Fill at the next observed price, never at the signal's close.** An order remembers the last observation id
   known when it was submitted and fills at the first later eligible observation. In the backtest the decision is
   made at the candle's end and filled at the next recorded arrival, which removes the most common look-ahead
   error.
5. **Safe retries and atomic updates.** Every request has a request ID (a retry returns the same order), and each
   fill writes the fill, cash, position and its P&L row in one SQLite transaction on the single writer thread.
6. **Point-in-time backtest.** Arrivals are applied in ingestion order; a late or corrected row cannot change a
   decision already made, and each decision recomputes the SMAs from the candles as known at that moment. The
   recording is read-only; nothing is written to it.

## 3. Simulation assumptions

Long-only; whole shares; market orders; **zero fees, no spread, no slippage, no partial fills, unlimited
liquidity**. An accepted order fills completely at the next eligible observed price for its symbol after submission
(valid, not an exact repeat); its execution time is that observation's receipt time. Cash (buy) and shares (sell)
are checked at submission and again at the fill. Hold and Wait create no order. P&L uses the **weighted average
purchase cost**: a sale realizes shares × (fill price − average cost); remaining shares keep the average cost;
unrealized = open shares × (valuation price − average cost); with no usable price the valuation is shown as
unavailable. Prices are Yahoo's sampled quotes, not every exchange trade.

## 4. Verification results

| Check | Result | Evidence |
| --- | --- | --- |
| SMA and crossover vs the course hand calculation (closes 13, 10, 7, 13, 19, 7, 1; windows 2/3) | 8.5/10, tie 10, **up** 16/13, tie 13, **down** 4/9 — exact | [verification §15](https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation/blob/83273c2a7ce6936b7611a70f98225bfb868215b2/docs/verification.md) · `test_indicators.py` |
| SMA and crossover vs a trusted reference (pandas `rolling().mean()`, 500 closes, two window pairs) | every value within 1e-9; identical crossovers | same |
| Batch vs incremental (streaming SMA; replay revealing one candle at a time from SQLite) | identical, including warm-up gaps; completed values never change later | same |
| Unfinished candle | excluded while forming; its crossover appears only after it ends | same |
| Range indicator (prompt 9B) | Range 2 = 5, Range 3 = 6 at the third candle; window 0 explained; settings survive a restart | same + browser |
| Paper account vs the course examples (prompts 9C, 9D) | $1,000 → buy 4 @ 100 → $600; sell 1 @ 110 → $710; close @ 105 → **$1,025**; P&L rows **identical** to the course table (realized 25, unrealized −15 at $95, …); retry creates no second order; empty sell rejected; three fills after a restart | same + browser |
| Backtest correctness | decision at candle end, fill at the next price; a different future or a late row does not change earlier decisions | `test_backtest.py` |
| Browser SmokeTest (real Edge; screen compared with SQLite read by a separate process; includes a backend restart) | **27/27** in four consecutive runs after the race fix (and one before it); two earlier runs failed and are kept (§6) | [smoke report](https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation/blob/83273c2a7ce6936b7611a70f98225bfb868215b2/docs/evidence/smoke/20261120T011349Z/report.json) · [screenshots](https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation/tree/83273c2a7ce6936b7611a70f98225bfb868215b2/docs/evidence/smoke/20261120T011349Z) |
| Real data: live paper order | buy 2 AAPL after hours stayed pending, then filled at the first later AAPL quote ($350.82, observation #101371) | verification §15 |
| GitHub Actions on the submitted commit (backend tests, frontend tests and build, SmokeTest in Chromium) | **passed**: backend, frontend (tests + build) and SmokeTest jobs all green | [Actions run 44672337534](https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation/actions/runs/44672337534) |

## 5. Backtest result on recorded data, and what it means

AAPL on 19 Nov 2026, 19:06–00:31 UTC (3,313 recorded Yahoo updates; 43 regular-session 1-minute candles decided),
SMA 5/20, 10 shares per trade, $10,000: one round trip — bought 10 at $349.20 after the 19:20 upward crossover and
sold 10 at $349.96 after the 19:42 downward crossover — **+$7.60 (+0.08 %)**, maximum drawdown 0.07 %, in the market
49 % of the time; buy and hold over the same span: **+0.23 %**.

**What it establishes:** what this exact rule would have done on these recorded prices, with decisions using only
data that had arrived by each candle's end, filled under the stated assumptions; the accounting is the tested
engine. **What it leaves uncertain:** one round trip on 43 candles says nothing about whether the rule has an edge;
it underperformed buy and hold here, and another day, symbol or window could reverse the sign. Zero fees, spread
and market impact flatter the result; Yahoo's sampled quotes are not every trade; choosing windows after seeing the
data would overfit. A credible evaluation would need many days, costs and an out-of-sample period.

## 6. Failures found and fixed

- **Out-of-order indicator responses (browser).** One SmokeTest run timed out waiting for "SMA 3": a response
  requested before *Apply* could arrive after the newer one and redraw the old windows. Fixed with a request
  sequence number; the four runs after the fix all passed 27/27.
- **Backtest, end of period.** A candle that ended at the end of the period with no later arrival was never decided;
  it is now decided at the period end (its order stays pending: no later price exists). Found by the no-look-ahead
  test.
- **Backtest, revisions.** Decisions first reused SMA values frozen at earlier candles, so a late revision would not
  have reached later decisions; each decision now recomputes from the candles as known at that moment.

## 7. Remaining limitations

- Simplified execution (no fees, spread, slippage, partial fills or short selling) and sampled quotes.
- Backtests cover the days this workstation recorded (gaps while it was not running stay gaps; at most 7 days per
  run); one-minute bars only for decisions.
- The live strategy acts only while the backend runs and only on candles completed after it was switched on.
- P&L history values open positions at completed regular-session closes; after-hours quotes value the position on
  screen but do not add history rows.

## 8. Documents

[README](https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation/blob/83273c2a7ce6936b7611a70f98225bfb868215b2/README.md) (setup, usage, assumptions) ·
[AGENTS.md](https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation/blob/83273c2a7ce6936b7611a70f98225bfb868215b2/AGENTS.md) ·
[Design notes](https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation/blob/83273c2a7ce6936b7611a70f98225bfb868215b2/docs/design-pipeline.md) (§12a: indicators, paper account, backtest) ·
[SQLite schema](https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation/blob/83273c2a7ce6936b7611a70f98225bfb868215b2/backend/app/storage/schema.sql) ·
[Verification record](https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation/blob/83273c2a7ce6936b7611a70f98225bfb868215b2/docs/verification.md) (§15) ·
[Course prompts 9A–9D](https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation/tree/83273c2a7ce6936b7611a70f98225bfb868215b2/prompts) ·
[AI-USE.md](https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation/blob/83273c2a7ce6936b7611a70f98225bfb868215b2/AI-USE.md) ·
[Video + captions](https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation/tree/83273c2a7ce6936b7611a70f98225bfb868215b2/docs/evidence/part42-video-20261120T011438Z) ·
[Part 4.1 report](https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation/blob/83273c2a7ce6936b7611a70f98225bfb868215b2/docs/report-part-4-1.md)
