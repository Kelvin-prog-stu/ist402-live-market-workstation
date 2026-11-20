"""Write through the single SQLite writer: the collector's writer thread when live collection runs, otherwise a
short-lived connection (replay-only backend: no recorder is writing)."""

from __future__ import annotations

from fastapi.concurrency import run_in_threadpool

from .db import connect


def _own(db_path, fn, args, kwargs):
    conn = connect(db_path)
    try:
        return fn(conn, *args, **kwargs)
    finally:
        conn.close()


async def write(st, fn, *args, **kwargs):
    """Run ``fn(conn, *args, **kwargs)`` with a write connection."""
    if getattr(st, "collector", None) is not None:
        return await st.collector.write(fn, *args, **kwargs)
    return await run_in_threadpool(_own, st.settings.db_path, fn, args, kwargs)
