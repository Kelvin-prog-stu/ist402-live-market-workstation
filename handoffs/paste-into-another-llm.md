# Context for another assistant: IST 402 Part 4.1 "Live Market Workstation"

Paste this whole file as your first message, then say what you want next. Written 2026-11-16 from a Claude Code session.

## What it is
Student project (Kelvin Asiedu, IST 402 Section 003, Assignment 4, Part 4.1). A local Vue 3 + FastAPI + SQLite app. It records the real Yahoo Finance stream (yfinance WebSocket) into SQLite, builds honest 1-minute candles and volume, pushes them to a dashboard over a FastAPI WebSocket, has a candle inspector (observations behind a candle, SQLite row), and replays recordings on a controlled clock.

## Where things are
- Repo (private): https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation, branch `main`.
- **Submitted commit: `809011adb6ffd52e178ac4f5abcc9626eb6a1062`**; `report.md` is finalized and links to it (HEAD was `2263c9b`). GitHub Actions passed all jobs on both.
- Desktop copy: `C:\Users\Admin\OneDrive\Claude\live_market_workstation`. Python venv: `C:\Users\Admin\.venvs\live-market-workstation`.
- Read first in the repo: `AGENTS.md` (rules and invariants), `README.md`, `handoffs/current.md`, `docs/design-pipeline.md`, `docs/verification.md`, `docs/evidence-log.md` (E1-E19).

## State
- Tests on the submitted code: backend 72 passed, frontend 17 passed, browser SmokeTest 10/10.
- Live evidence: `docs/evidence/live-20261111T181006Z/` (14/14 checks, AAPL, regular session) plus a 55 s captioned `highlight.mp4`. Four earlier runs are kept; each exposed a bug that was fixed (E13-E18). A flaky CI test was fixed in E19.
- `AI-USE.md` is complete (Codex drafted the prompt on 2026-11-10; Claude Code Opus 5.5 built it; reviewed in VS Code).

## Rules that must carry over
- Never upload or submit anything to Canvas. The student uploads only `report.md`.
- No secrets in the repo; none are needed. Never fabricate market data, test results or links.
- Do not commit or push unless the student asks in that session.
- `observations` is append-only; `obs_id` is the identity and cursor. Candles come from one code path (`SymbolBook`). Unknown volume is shown as unknown, never zero. Full list in `AGENTS.md`.

## Machine quirks
- Keep SQLite files outside OneDrive and outside `AppData` (Windows redirects AppData writes for packaged-app processes). Desktop uses `C:\Users\Admin\.local\share\live-market-workstation\`.
- Run the app: `python scripts\dev.py`, then open http://127.0.0.1:5173. Needs Python 3.12 and Node 24.
- Live candles need the NYSE regular session (09:30-16:00 ET). Otherwise use Session "All" or BTC-USD.
- OneDrive "online-only" files break `npm run build` (error 426). On the laptop, clone from GitHub into a normal folder such as `C:\Users\<name>\Projects`. The repo is private: sign in with `gh auth login` as `kelvinasiedu-programmer`, or "repository not found" appears.

## Open items (student's)
1. Add the instructor as a collaborator on the private repo.
2. Upload only `report.md` to Canvas.
3. Optional: upload the video to unlisted YouTube or the university's media site and replace the video link near the top of `report.md`.
4. Laptop setup (in progress): needs Python venv, `npm ci; npm run build`, then `scripts\dev.py`.

## Later work
Course prompts 09a-14 (indicators, paper trading, decisions, agents, speech) build on this repo; they are in `prompts/`.
