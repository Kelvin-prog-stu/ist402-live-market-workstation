# In-class Activity 5 · Coordinating trading agents (Scanner Agent + Decision Agent)

Course activity (Module VII, Assignment 4, In-class Activity 5), given to the coding agent on 2026-11-19. The course
uses the OpenAI Agents SDK; this workstation keeps the student's Activity 4 choice of **Claude** for agent models
(`anthropic==2.10.0`, no new dependency). The Decision API stays OpenAI `POST /v1/decisions`.

## 1. Prepare the evidence (bracketed field filled in)

~~~text
Inspect my Activity 4 chart assistant and its chart assessment tool.
Prepare a repeatable scan of [the five recorded watchlist tickers AAPL, MSFT,
NVDA, SPY and BTC-USD] at one recorded cutoff.
For each ticker, save the chart image and the two one-minute bars immediately
before that cutoff. Give each capture an ID. Show the bar times and
flag stale or missing evidence. Verify that advancing the replay does not
change a saved capture. Label any synthetic test data.
(... CHECK / TAKE ACTION / VERIFY for dependencies ...)
~~~

## 2. Create the two agents (bracketed fields filled in)

~~~text
Give a Scanner Agent a tool that reads the saved watchlist observations.
Select charts when [the evidence is ready and the second completed close
exceeds the first by more than the minimum rise chosen on screen (any rise
when 0)]. Rank ties by [size of the rise, largest first; equal rises by ticker
A-Z]. Return up to [the candidate limit chosen on screen, default 2]
candidates, with ticker, capture ID, and a short observation. Allow an empty list.

Have the backend check each selection and supply its original snapshot to a
Decision Agent. Reuse the rule reader, chart assessment tool, and decision
rules from my chart assistant. My Decision Agent should use its tools in [this
order: read_decision_rules, then assess_chart, each once]. The chart panel
should display [the returned label with its probability, the two bar times
with up/down, the saved chart image, capture ID, data label, the scanner's
observation, the decision ID, candle time, chart time, model, and the separate
confidence field]. Display each completed tool result beside its own chart,
including its chart time, returned choice, and probability when available.
Test a selected chart that receives WAIT and a scan with no candidates.
~~~

## 3. Add the run controls (bracketed fields filled in)

~~~text
Add Run once, Start, and Stop. Use [a 5-second interval], [3 maximum cycles],
and [a session call limit of 30]. Include calls to the Decision API in the limit.
Run one cycle at a time. Stop starting work when a limit is reached or the
user presses Stop. Record late, failed, and duplicate results separately.
Keep one completed assessment per candidate per cycle. Test a slow response
and repeated delivery. Show the scanner evidence and corresponding tool
result in a read-only activity log.
~~~

Results: `docs/verification.md` §14. The paper-trading extension (HOLD/EXIT with positions) is not built here;
it belongs with course prompts 9C/9D/12.
