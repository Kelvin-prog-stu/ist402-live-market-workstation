"""SQLite connections and schema initialization.

* One writer connection (the recorder thread) uses WAL + synchronous=FULL, so a
  row reported as recorded has been committed and synced.
* Readers (API, replay) open separate connections with ``PRAGMA query_only=ON``;
  replay therefore cannot write to the recording even by mistake.
* ``init_db`` is idempotent (CREATE ... IF NOT EXISTS). It never drops data.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from .. import SCHEMA_VERSION
from ..timeutil import now_us

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


class SchemaError(RuntimeError):
    pass


def connect(path: Path | str, *, readonly: bool = False) -> sqlite3.Connection:
    path = Path(path)
    if readonly:
        if not path.exists():
            raise FileNotFoundError(f"database not found: {path}")
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
    # isolation_level=None: no implicit transactions; the recorder issues
    # BEGIN IMMEDIATE / COMMIT explicitly so each write is one atomic unit.
    conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    if readonly:
        conn.execute("PRAGMA query_only = ON")
    else:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = FULL")
    return conn


def init_db(path: Path | str) -> dict:
    """Create the schema if needed and verify its version. Safe to run repeatedly."""
    conn = connect(path)
    try:
        existing = _read_version(conn)
        if existing is not None and existing > SCHEMA_VERSION:
            raise SchemaError(f"database schema v{existing} is newer than this code (v{SCHEMA_VERSION})")
        conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        if existing is None:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("INSERT OR REPLACE INTO schema_info(key, value) VALUES ('schema_version', ?)",
                         (str(SCHEMA_VERSION),))
            conn.execute("INSERT OR REPLACE INTO schema_info(key, value) VALUES ('created_at_us', ?)",
                         (str(now_us()),))
            conn.execute("COMMIT")
        elif existing < SCHEMA_VERSION:
            # Each version since v1 only adds tables (v2 decisions, v3 watchlist_captures, v4 Part 4.2 tables,
            # v5 Part 4.3 trade_* tables),
            # which the script above has just created.
            # Existing tables and rows are untouched.
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("UPDATE schema_info SET value = ? WHERE key = 'schema_version'", (str(SCHEMA_VERSION),))
            conn.execute("INSERT OR REPLACE INTO schema_info(key, value) VALUES (?, ?)",
                         (f"upgraded_to_v{SCHEMA_VERSION}_at_us", str(now_us())))
            conn.execute("COMMIT")
        counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                  for t in ("recordings", "connections", "observations", "feed_events")}
        return {"path": str(Path(path).resolve()), "schema_version": SCHEMA_VERSION,
                "created": existing is None, "counts": counts}
    finally:
        conn.close()


def _read_version(conn: sqlite3.Connection) -> int | None:
    row = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='schema_info'").fetchone()
    if row is None:
        return None
    row = conn.execute("SELECT value FROM schema_info WHERE key='schema_version'").fetchone()
    return int(row[0]) if row else None


def check_schema(conn: sqlite3.Connection) -> int:
    version = _read_version(conn)
    if version is None:
        raise SchemaError("database is not initialized; run: python -m app.cli init-db")
    if version != SCHEMA_VERSION:
        raise SchemaError(f"database schema v{version} does not match code v{SCHEMA_VERSION}")
    return version
