# Part 4.2 · Indicators, Simulated Trading, and Backtesting (assignment text)

Given to the coding agent on 2026-11-19 with the instruction "complete this". The detailed course prompts are
09a (SMA crossover), 09b (indicator interface, rolling range), 09c (paper orders and fills) and 09d (P&L history).

~~~text
Outcome: a workstation that derives signals and measures simulated trading outcomes.

* Indicators. Display two simple moving averages of different lengths and their crossover. EMA, MACD, RSI, and
  other indicator types are optional.
* Simulated trading and accounting. Apply the SMA crossover strategy in a simulated account. Track orders and
  fills, cash, positions, and realized and unrealized profit or loss. Make the account state and trade history
  understandable, and document the assumptions used to simulate execution and calculate results.
* Backtesting. Evaluate the strategy on historical data using only information available at each decision time.
  Show the resulting trades and account performance, and explain what the results establish and what they leave
  uncertain.

Verify the moving averages and crossover against a trusted reference, compare batch and incremental calculations,
and explain how unfinished candles are handled. Check simulated accounting against known examples. Keep browser
tests and run automated checks on pushes using GitHub Actions.

Submission: upload only report.md to Canvas for Assignment 4, Part 2 (report with links to supporting documents
and evidence, the repository URL and the submitted commit, and an accessible 30-60 s video).
~~~

Results: `docs/verification.md` §15; report: `report.md`.
