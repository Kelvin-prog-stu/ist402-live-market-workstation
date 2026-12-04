# IST 402 · Assignment 4 · Part 4.3 — AI-Assisted Automated Trading and Interaction

**Student:** Kelvin Asiedu · **Course:** IST 402 Section 003, Fall 2026
**GitHub repository:** https://github.com/Kelvin-prog-stu/ist402-live-market-workstation · **Submitted version (commit):** `85bf783837df45fa8efd1886bd731e0624c20710`
**Video (57 s, demonstration and process screencast):** https://github.com/Kelvin-prog-stu/ist402-live-market-workstation/blob/85bf783837df45fa8efd1886bd731e0624c20710/docs/evidence/part43-video-20261202T044718Z/part43-demo.webm

The workstation (Yahoo Finance stream → SQLite → candles → SMA crossover → simulated paper account) now asks AI models
for checked trading decisions and can act on them automatically in the **simulated** account. It also has a chatbot
grounded in the workstation's records, a vision model that reads the chart image, and two-way voice. **All trading is
simulated; no real money or broker is involved.**

## 1. What was completed

**Decision API** (course prompts 10, 10A, 11). For a symbol, the backend freezes a **snapshot** of the newest
completed candle before any model call: interval, candle and close, the SMA pair and their crossover (calculated in
Python on completed candles only), recent completed candles, simulated cash, position and the configured order sizes
(`POST /api/trade-snapshots`). `POST /api/trade-decisions` then makes **two separate OpenAI Decisions API calls**
(`gpt-6-luna`), each with a timeout:

| Role | Receives | Returns (named choice questions) |
| --- | --- | --- |
| Analyst | task text, the snapshot as JSON, and (when asked about the chart) the chart **PNG** rendered through exactly that candle | `action`: buy / sell / hold / wait / close; `crossover`: up / down / none / unreadable; `evidence`: sufficient / insufficient |
| Reviewer | the same snapshot and image, the analyst's **actual** answers, and facts the backend computed (cost of the configured buy at the close, cash, shares, SMA side, crossover) | `verdict`: accept, or reject for insufficient cash / no position / unsupported signal / unclear evidence |

**Checks before any simulated action** (`backend/app/trading/checks.py`, run even when the reviewer accepts): the
snapshot is complete; the analyst's answer is one of the allowed actions; the reviewer accepted; a **buy** needs the
short SMA above the long SMA and cash for the configured size at the close; **sell** needs at least the sell size in
shares, **close** and **hold** need an open position, **wait** needs a flat account; with an image, the model must have
read the chart ("unreadable" fails), judged the evidence sufficient, and its visual crossover must equal Python's.
Timeouts, malformed or refused answers, provider errors, a missing key, an incomplete snapshot and an unusable image
each get their own status and are never shown as hold or wait. Every request is one SQLite row with the snapshot,
both models' outputs, the checks and a short explanation that separates **backend facts** from the **model's
proposal**. The endpoint itself never changes the paper account.

**Automated trading bot** (prompt 12). *Start paper automation* runs the same flow once per newly completed 1-minute
candle with a fresh chart capture. Only eligible, reviewer-approved decisions reach the existing paper engine:
buy and sell use the configured sizes, close exits all shares, hold and wait record "no order". Immediately before
the order the bot rechecks that automation is still on (Stop also disables replies still in flight), that test data
only goes to a test account, the decision's age, duplicates (per decision and per account + strategy + symbol +
interval + candle, also after a restart), cash and shares. The order, its execution record and the decision ID are
written in one transaction; the later fill transaction links the fill to the same decision. The **decision trail** in
Vue follows one decision ID: snapshot facts → the chart the model saw → analyst → reviewer → each check → action
taken or skipped → fill → account state.

**How the SMA crossover and the AI work together.** The crossover sets the regime: no new position unless the short
SMA is above the long SMA. Within that, the analyst decides whether to act on this candle and when to reduce or exit;
the reviewer and Python can only **block** an action, never create one. So the model can make the strategy more
cautious than the plain crossover rule, but never less disciplined.

**AI-assisted interaction.**

| Capability | Model (live) | Context it receives | How it helps the user |
| --- | --- | --- | --- |
| Chatbot (BabyBot) | OpenAI Responses `gpt-5.6-terra` | chart details for the message, and three tools: decision rules, a new chart assessment, and a **read-only** view of the paper account, recent fills and the bot's recent decisions from SQLite | answers "what did the bot do and why, what is in my account" from the workstation's own records, quoting IDs and numbers |
| Vision | OpenAI Decisions `gpt-6-luna` | the chart PNG through the cutoff candle (SMA lines on, later candles and the live price removed) plus the snapshot | reads the crossover and judges whether the picture is sufficient; its claim is compared with Python's calculation |
| Voice | OpenAI GPT-Live `gpt-live-1.1` over WebRTC | a read-only text record of the selected decision built from SQLite (snapshot, both agents, checks, order, fill) | lets the student ask about a decision out loud and hear an answer; it says what evidence is missing when a question goes beyond the record |

The chat model moved from Claude (Activity 4) to OpenAI because the Anthropic account had no credit; one OpenAI key
now serves decisions, chat and voice. Keys live only in the git-ignored `.env`; `/api/health` reports
"configured: yes/no".

## 2. Key design decisions

1. **Snapshot first, model second.** The snapshot is saved before any request, and both roles and the chart image
   use exactly it, so a decision can always be traced to the facts it was based on.
2. **Models propose, the application decides.** Two roles with separate instructions, at most one call each, and
   deterministic Python rules after them; a model's reply can never bypass the cash, position or signal rules.
3. **One execution engine.** The bot uses the same simulator as manual orders and the backtest (fill at the next
   observed price, zero fees, whole shares, long-only), so the accounting verified in Part 4.2 applies unchanged.
4. **Exactly once.** A unique execution row per decision and per candle, plus the order's request ID, make retries,
   duplicate events and restarts safe.
5. **Honest image.** The chart is captured through the cutoff candle only; while testing live I found the live
   last-price label leaking a later price into the image and removed it.
6. **Mocked vs live kept apart.** A scripted provider (`LMW_FAKE_MODEL=1`, only with the synthetic test feed) makes the
   SmokeTest and CI deterministic and keyless; every live call is recorded separately with the time and the model.

## 3. Verification results

| Check | Result | Evidence |
| --- | --- | --- |
| Backend tests (MOCKED models, SYNTHETIC prices): snapshot, three review cases, invalid/refused/malformed answers, timeouts, provider errors, missing input, image checks, automation, veto, duplicates, Stop, restart, decision age, voice failures, chat grounding | **140 passed** | [verification §16](https://github.com/Kelvin-prog-stu/ist402-live-market-workstation/blob/85bf783837df45fa8efd1886bd731e0624c20710/docs/verification.md) · [`test_trading.py`](https://github.com/Kelvin-prog-stu/ist402-live-market-workstation/blob/85bf783837df45fa8efd1886bd731e0624c20710/backend/tests/test_trading.py) |
| Browser SmokeTest (real Edge, disposable database, MOCKED models): course prompt 14 — chart PNG checked at the model boundary, buy 4 @ 100 → sell 1 @ 110 → veto → close 3 @ 105 = **$1,025 cash, 0 shares, $25 realized, $0 unrealized**, duplicate and Stop add nothing | **38/38** in three runs (the last on the final code); one earlier run failed on my own wrong test expectation (documented) | [smoke report](https://github.com/Kelvin-prog-stu/ist402-live-market-workstation/blob/85bf783837df45fa8efd1886bd731e0624c20710/docs/evidence/smoke/20261202T045048Z/report.json) · [screenshots](https://github.com/Kelvin-prog-stu/ist402-live-market-workstation/tree/85bf783837df45fa8efd1886bd731e0624c20710/docs/evidence/smoke/20261202T045048Z) |
| LIVE chat on real records | quoted cash 9,298.36 and 2 AAPL @ 350.82 exactly as in SQLite | §16 |
| LIVE decision with the chart image | analyst BUY (0.53), reviewer accept, model judged the evidence insufficient → **not eligible**, no order | §16 |
| LIVE automation on BTC-USD (real Yahoo data, simulated account) | BUY approved → **filled 1 @ 60,062.50** at the next observed price; HOLDs → no order; two further BUYs **vetoed by the reviewer for insufficient cash** and refused by Python; HOLDs with insufficient chart evidence skipped | §16 |
| LIVE voice | WebRTC session connected; answered "What did the agents decide for this symbol?" with the recorded decision; denied microphone and an invalid connection offer reported cleanly | §16 |
| Clean copy of the project (no `.env`): `pytest`, `npm ci`, `npm test`, `npm run build` | passed | §16 |
| GitHub Actions on the submitted commit (backend tests, frontend tests + build, SmokeTest in Chromium) | **passed** | [run 47265151872](https://github.com/Kelvin-prog-stu/ist402-live-market-workstation/actions/runs/47265151872) |
| Fresh `git clone` of the submitted commit: `pytest`, `npm ci`, `npm test`, `npm run build` | **passed** | §16 |

## 4. Process account (what was built, in order, and what went wrong)

1. Read the course prompts 10–14 and the provider documentation (Decisions API, GPT-Live WebRTC), and confirmed the
   installed OpenAI SDK already supports both (no new package). Checked the keys: OpenAI worked; Anthropic had no
   credit, so the student chose OpenAI for chat.
2. Built the snapshot, the two-role decision service, the Python checks, the bot and the voice route; added 9 backend
   tests with a scripted provider. All 140 tests passed.
3. Built the Vue panel (chart capture through the cutoff, decision trail, Start/Stop, voice) and checked it in a
   disposable test backend: the course sequence reached $1,025 through the browser.
4. Extended the SmokeTest (prompt 14). The first run failed: my script expected a "no crossover" reading where the
   prices had produced a down-cross, and the app correctly blocked the trade. After fixing the script, two runs passed
   38/38.
5. Ran the live checks on the real workstation (BTC-USD trades around the clock). Two real problems were found and
   fixed: the live price label leaked into the captured image, and automation stalled while the page was hidden.
6. Recorded the video, updated README, AGENTS.md, the design notes, AI-USE.md and the verification record.

## 5. Remaining limitations

- **Simplified execution:** zero fees, no spread or slippage, whole shares, long-only, and fills at Yahoo's sampled quotes.
- **One decision per candle:** automation decides once per 1-minute candle and runs while the dashboard page is open. If several candles complete during one analysis, only the newest is analysed.
- **Cautious vision check:** at small window sizes the vision model often judges the chart "insufficient", which blocks the decision. This is safe, but it makes the bot trade rarely.
- **Model output is a proposal:** it is nondeterministic, and the probabilities are model scores, not chances of profit. A handful of live minutes shows the integration works, not that the strategy has an edge.
- **Voice demo:** the demo video's question was synthesized speech fed in as the microphone. The video has no sound track, so the spoken answer is shown as the live transcript.

## 6. Documents

[README](https://github.com/Kelvin-prog-stu/ist402-live-market-workstation/blob/85bf783837df45fa8efd1886bd731e0624c20710/README.md) (Part 4.3 section) ·
[AGENTS.md](https://github.com/Kelvin-prog-stu/ist402-live-market-workstation/blob/85bf783837df45fa8efd1886bd731e0624c20710/AGENTS.md) ·
[Design notes §12b](https://github.com/Kelvin-prog-stu/ist402-live-market-workstation/blob/85bf783837df45fa8efd1886bd731e0624c20710/docs/design-pipeline.md) ·
[SQLite schema v5](https://github.com/Kelvin-prog-stu/ist402-live-market-workstation/blob/85bf783837df45fa8efd1886bd731e0624c20710/backend/app/storage/schema.sql) ·
[Questions sent to the models](https://github.com/Kelvin-prog-stu/ist402-live-market-workstation/blob/85bf783837df45fa8efd1886bd731e0624c20710/backend/app/trading/questions.py) ·
[Application checks](https://github.com/Kelvin-prog-stu/ist402-live-market-workstation/blob/85bf783837df45fa8efd1886bd731e0624c20710/backend/app/trading/checks.py) ·
[Verification record §16](https://github.com/Kelvin-prog-stu/ist402-live-market-workstation/blob/85bf783837df45fa8efd1886bd731e0624c20710/docs/verification.md) ·
[Course prompts 10–14 and the master prompt](https://github.com/Kelvin-prog-stu/ist402-live-market-workstation/tree/85bf783837df45fa8efd1886bd731e0624c20710/prompts) ·
[AI-USE.md](https://github.com/Kelvin-prog-stu/ist402-live-market-workstation/blob/85bf783837df45fa8efd1886bd731e0624c20710/AI-USE.md) ·
[Video + captions](https://github.com/Kelvin-prog-stu/ist402-live-market-workstation/tree/85bf783837df45fa8efd1886bd731e0624c20710/docs/evidence/part43-video-20261202T044718Z) ·
[Part 4.2 report](https://github.com/Kelvin-prog-stu/ist402-live-market-workstation/blob/85bf783837df45fa8efd1886bd731e0624c20710/docs/report-part-4-2.md) · [Part 4.1 report](https://github.com/Kelvin-prog-stu/ist402-live-market-workstation/blob/85bf783837df45fa8efd1886bd731e0624c20710/docs/report-part-4-1.md)
