# Final presentation — speaker script (about 4 minutes)

Tuesday, December 8, 2026, 1:35–2:50 PM, Westgate E202. Play `presentation-demo.webm` (no sound) and talk over it,
or run the same steps live on the workstation. The on-screen cue cards follow this script; the times below match the
recorded video (`docs/evidence/presentation-video-20261208T154310Z/presentation-demo.webm`, 4:06, recorded 2026-12-08 15:43 UTC; it opens on a dark title screen — start talking when the title card appears at 0:05). Say the **bold** parts if you are short on time.

---

## 0. Opening (0:05–0:18)

> "This is my Live Market Workstation. **Prices come from the Yahoo Finance stream, every arrival is stored in SQLite,
> and Python builds one-minute candles from them.** On top of that I calculate two moving averages, ask an AI model
> for a trading decision, check it in Python, and apply it to a **simulated** paper account. There's also a chatbot,
> chart vision and live voice. Everything on screen is live — the only thing that's fake is the money."

## 1. Trace one example (0:18–2:11)

**Chart and indicators.**
> "This is Bitcoin on one-minute candles — I'm using it because it trades around the clock. The orange line is the
> 5-minute SMA, the blue one the 20-minute SMA. **Python computes them only from completed candles**, so the candle
> that's still forming can never trigger a signal."

**Ask about chart → AI decision.**
> "When I press *Ask about chart*, the backend first **freezes a snapshot**: the candle, both SMAs, the crossover,
> my cash and position. Then it takes a picture of the chart up to exactly that candle and sends the picture and the
> snapshot to an **analyst** model — the OpenAI Decisions API. A **second, separate reviewer** model gets the same
> facts plus the analyst's answer and says accept or reject."

**Python checks.**
> "Here's the key part: **the model only proposes — Python decides.** A buy needs the short SMA above the long one
> and enough cash; a sell needs shares; and the model's reading of the chart has to match what Python calculated.
> Asking a question never places a trade."

**Automation.**
> "With automation on, this runs once per completed candle. The **SMA crossover sets the regime** — no new buy unless
> the short average is above the long one. The AI decides whether to act on this candle and when to exit, and the
> reviewer and Python can only block it. Right before an order the bot rechecks everything again — that automation
> is still on, the decision isn't stale or a duplicate, and the cash or shares are still there."
> *(In the video: "here the analyst proposed HOLD with probability 0.90 and the reviewer accepted, but the model said the
> chart evidence was insufficient, so Python blocked it and the bot skipped — no order.")*

**Account outcome.**
> "And this is the account: cash, position, realized and unrealized profit and loss, every order and fill. **A fill,
> the new cash, the position and the P&L row are written in one transaction**, and each fill is linked back to the AI
> decision that caused it. Earlier, in a live run, an approved buy filled 1 Bitcoin at $60,062.50 — Bitcoin has since fallen to about $46,500, so the
> position shows an unrealized loss of about $13,500. That's real market data, simulated money."

## 2. Chatbot, vision, live audio, backtest (2:11–3:20)

**Chatbot.**
> "The chatbot runs on OpenAI and has a **read-only tool over the database**, so when I ask what the bot just did,
> it answers from the actual records — decision IDs, prices, cash — instead of guessing."

**Vision.**
> "Vision is the analyst reading the chart image. It tells me whether it sees a crossover and whether the picture is
> good enough to judge. **If its claim disagrees with Python's math, the trade is blocked.** It's conservative — it
> often says the evidence is insufficient, which stops the trade."

**Live audio.**
> "Voice uses GPT-Live over WebRTC. The backend gives it the record of the selected decision, so I can ask 'what did
> the agents decide?' and hear the answer. In this video the question is synthesized speech fed in as the microphone,
> and the answer shows up as the transcript."

**Backtest.**
> "Finally, a backtest of the same SMA 5/20 rule on a day of recorded Apple data. It replays the arrivals in their
> original order and **decides each candle at its end, using only data that had arrived by then**, then fills at the
> next recorded price with the same engine. The result was one round trip, **about +$7.60, while buy-and-hold made
> +0.23 %**. That shows the rule ran correctly point-in-time on real prices — it does **not** show the strategy has an
> edge: it's one day, with no fees."

## 3. Design decision, verification, limits (3:20–4:06)

**Design decision.**
> "The most important design decision: **models propose, the application decides.** The snapshot is frozen before
> any model call, both models see the same facts, and deterministic Python rules come after them — so a model's
> answer can never get around the cash, position or signal rules. And there's one execution engine for manual
> orders, the bot and the backtest."

**Verification.**
> "To verify it: 140 backend tests, a 38-check browser test that compares what's on screen with the database, and
> GitHub Actions on every push. The course's accounting example — buy 4 at 100, sell 1 at 110, close 3 at 105 —
> ends at exactly **$1,025 with $25 realized**. Live, the reviewer correctly vetoed buys when there wasn't enough cash."

**Mocked, unavailable, unfinished.**
> "To be clear about the limits: the automated tests use a **scripted model and synthetic prices** — that's mocked.
> Anthropic had no credit, so I moved the chat to OpenAI, and I demo on Bitcoin because it trades around the clock. Still
> unfinished: there are no fees or slippage, the vision check is very cautious, and automation needs the page open.
> Thank you — happy to take questions."

---

**If something fails live:** say what failed, show the matching row in the decision trail (every failure is saved
with its own status), and switch to the recorded video. **Backup links:** repository
https://github.com/Kelvin-prog-stu/ist402-live-market-workstation · Part 4.3 video in
`docs/evidence/part43-video-20261202T044718Z/`.
