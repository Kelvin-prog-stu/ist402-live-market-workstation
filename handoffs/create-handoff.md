# Handoff instructions

## Record the current state (end of a session)

Update `handoffs/current.md` with: date/time and agent; what changed (files); checks run with their observed
results (or "not run"); the code revision digest from `python scripts/source_manifest.py`; whether the
backend/frontend are running and on which ports; open questions for the student; the next task. Keep credentials
and private account details out of the handoff.

## Verify the state when work resumes

Read `AGENTS.md`, `README.md`, `docs/design-pipeline.md` and `handoffs/current.md`. Run
`python scripts/source_manifest.py --check docs/evidence/<latest>/source-manifest.json` to see which files changed
since the last evidence, then run the backend tests (`cd backend && python -m pytest`), the frontend tests
(`cd frontend && npm test`) and the SmokeTest (`python scripts/smoke_test.py`). Report any difference from the
handoff before continuing.
