# Current state (handoff)

Written 2026-11-11 by Claude Code (Claude Opus 5.5). Update this file at the end of every session
(see `create-handoff.md`).

## Status

- Part 4.1 application implemented: Yahoo stream → SQLite → candles → FastAPI WebSocket → Vue dashboard with
  inspector, SQLite evidence and replay; induced-failure tests; docs.
- Tests: backend 71 passed, frontend 9 passed, SmokeTest 10/10 (`docs/verification.md` §4–§5).
- Real-data checks done overnight (no volume overnight); regular-session AAPL evidence: see `docs/verification.md` §7.
- Nothing committed to Git yet (repository initialized, no commits): **student review first** (AGENTS.md).
- Nothing submitted to Canvas.

## Open questions for the student

1. Canvas (read 2026-11-11 after sign-in): upload **only `report.md`**; it must contain the GitHub repository URL,
   the submitted commit, and a 30–60 s video link the instructor can open. AI-USE.md and a curated evidence log are
   part of the expected repository content.
2. GitHub: create the repository (public, or private with the instructor added) and push after review?
   Suggested first commit message: "Part 4.1: live market data dashboard".
3. Video hosting: commit `highlight.mp4` with the evidence and/or upload it to a service the instructor can open.

## Next task

Fill `docs/verification.md` §7 and `report.md` from the live capture; create/push the GitHub repository (student
decision), put the repository URL, commit and video link in `report.md`, and upload only `report.md` to Canvas.
