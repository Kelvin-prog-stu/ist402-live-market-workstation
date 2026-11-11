# Current state (handoff)

Written 2026-11-11 by Claude Code (Claude Opus 5.5). Update this file at the end of every session
(see `create-handoff.md`).

## Status

- Part 4.1 application implemented: Yahoo stream → SQLite → candles → FastAPI WebSocket → Vue dashboard with
  inspector, SQLite evidence and replay; induced-failure tests; docs.
- Tests on the submitted code: backend 72 passed, frontend 17 passed, SmokeTest 10/10 (`docs/verification.md`
  §4–§5).
- Live regular-session evidence (AAPL): `docs/evidence/live-20261111T181006Z/` with `highlight.mp4` (55 s,
  captioned) and `evidence.json`; four earlier runs kept with what each revealed (`docs/verification.md` §7,
  evidence log E13–E18).
- GitHub: private repository https://github.com/kelvinasiedu-programmer/ist402-live-market-workstation (first
  commit `97f8f08`). **Submitted commit: `809011adb6ffd52e178ac4f5abcc9626eb6a1062`** (code, evidence, video,
  completed AI-USE.md, test-timing fix); `report.md` links everything at that commit and was committed after it.
  The live evidence was produced by the code at `f3a91ed`; the application code is identical (only
  `backend/tests/test_collector.py` changed since, E19).
- Nothing submitted to Canvas.

## Open items for the student

1. Add the instructor as a collaborator on the private repository, so the report's links and the video open.
2. Optional: upload `highlight.mp4` to a video service the instructor can open (for example unlisted YouTube or
   the university's media site) and replace the **Video** link near the top of `report.md` by hand
   (`scripts/finalize_report.py` already filled the placeholders and refuses to run twice).
3. Upload only `report.md` to Canvas.

## Next task

Later course parts (prompts 09a–14: indicators, paper trading, decisions, agents, speech) build on this
repository; read `AGENTS.md` first.
