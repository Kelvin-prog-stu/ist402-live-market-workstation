# AI-USE.md — tool and model disclosure

IST 402 · Assignment 4 · Part 4.1 (Market Data and the Dashboard). Disclosure required by the Assignment 4
overview, Section 6. The student supplied the details of the prompt tool and the editor (2026-11-11).

## Tools and models

| Tool | Model | Used for | When |
| --- | --- | --- | --- |
| Claude Code (Claude desktop app, Code tab) | Claude Opus 5.5 (`claude-opus-5-5`) | Reading the course starter prompts; probing the real Yahoo stream; writing the backend, frontend, tests, scripts and documents; running tests, the browser SmokeTest and live evidence capture | 2026-11-11 (one working session) |
| Built-in browser of the Claude desktop app | — (driven by the model above) | Viewing the running dashboard; reading the Canvas Assignment 4 pages after the student signed in | 2026-11-11 |
| Playwright 1.65 + Microsoft Edge | — | Scripted browser checks (SmokeTest) and the recorded evidence video | 2026-11-11 |
| OpenAI Codex | not recorded | Drafting the Part 4.1 master prompt (`prompts/00-part-4-1-master-prompt.md`) | 2026-11-10 |
| Visual Studio Code | — | Reviewing the generated code and diffs before committing | 2026-11-11 |

Where the choice changed and why: the master prompt was drafted in OpenAI Codex (planning); the implementation used
Claude Code because it could build, run and test the application on this computer.

## Part 4.2 and the in-class activities (2026-11-17 to 2026-11-20, laptop)

| Tool | Model | Used for |
| --- | --- | --- |
| Claude Code (Claude desktop app, Code tab) | Claude Opus 5.5 (`claude-opus-5-5`) | Activities 3-5 and Part 4.2: indicators, paper account, backtest, tests, SmokeTest checks, the demo video, these documents |
| OpenAI Decisions API | `gpt-6-luna` | The workstation's Decision API feature (Activity 3), called by the app with the student's key |
| Anthropic Claude API | `claude-sonnet-5-5` | BabyBot and the watchlist agents (Activities 4-5), called by the app with the student's key |
| Playwright 1.65 + Microsoft Edge (+ Playwright ffmpeg v1013) | — | SmokeTest, BabyBot check, the Part 4.2 video recording |

For Part 4.2 the AI wrote the code, ran 131 backend tests, 24 frontend tests and the 27-check SmokeTest, recorded the
video, and documented two of its own bugs that the tests exposed (backtest end-of-period decisions; an out-of-order
indicator response in the browser). It made no trades with real money (all trading is simulated) and did not
submit anything to Canvas.

## What the AI did and did not do

- Did: implemented the application from the student's prompt and the course prompts 01–09; checked field meanings
  against real Yahoo frames before relying on them; wrote and ran 72 backend tests, 17 frontend tests and a
  10-check browser SmokeTest; captured live evidence and cut the captioned video from it; documented failures it
  found and how they were fixed; created the private GitHub repository and pushed at the student's request.
- Did not: submit or upload anything to Canvas; commit or push to Git without the student's approval; use
  credentials, paid services or private account data; present synthetic or expected results as observed ones.

## Decisions the student should be able to explain

1. **yfinance usage.** We use yfinance's `AsyncWebSocket` to connect and subscribe, but read frames ourselves: in
   yfinance 1.8.0, `listen()` keeps only the decoded dict and, after a drop, never re-opens the socket.
2. **Duplicate rule.** Identical decoded payload in every field (not just price and time). Yahoo really sends
   different updates within one second; those are kept.
3. **No Yahoo revisions.** The stream has no event id or correction flag; the revision path is tested with a
   synthetic provider that has event ids.
4. **Minute volume.** Running total at the last update in the minute minus the last total before it; boundary
   shares are flagged; missing baseline/field, rolling crypto volume or a falling total → unknown, never zero.
5. **Completion vs coverage vs revision.** Complete = clock past the end; coverage = data/connection during the
   interval; changes after completion are counted, and out-of-order/corrections are marked separately.
6. **Candles are derived, not stored.** Recomputed from the append-only log by versioned code; `rebuild-check`.
7. **Snapshot + cursor + subscription ids**, and **replay** through the same aggregation code with a read-only
   database and one replay clock.

Full design: `docs/design-pipeline.md`. Curated evidence: `docs/evidence-log.md`.
