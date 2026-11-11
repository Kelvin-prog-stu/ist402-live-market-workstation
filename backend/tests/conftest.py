"""Shared test helpers.

All observations built here are SYNTHETIC TEST DATA (provider "fixture") unless
a test says it uses a frame captured from the real Yahoo stream.
"""

from __future__ import annotations

import sys
from decimal import Decimal
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.config import Settings, Thresholds  # noqa: E402
from app.contracts import Arrival, Obs  # noqa: E402
from app.provider.fixture import fixture_frame, normalize_fixture_frame  # noqa: E402
from app.storage.db import connect, init_db  # noqa: E402
from app.storage.recorder import Recorder, Store  # noqa: E402
from app.timeutil import parse_iso_to_ms  # noqa: E402


def ms(iso: str) -> int:
    return parse_iso_to_ms(iso)


def mk_obs(obs_id: int, t: str, price: str, cum: int | None = None, *, recv: str | None = None,
           symbol: str = "AAPL", **kw) -> Obs:
    """An observation as the aggregation layer sees it (no database)."""
    t_ms = ms(t)
    r_ms = ms(recv) if recv else t_ms + 500
    base = dict(obs_id=obs_id, recording_id=1, connection_id=1, provider="fixture", symbol=symbol,
                source_time_ms=t_ms, receipt_time_us=r_ms * 1000, price=Decimal(price), cumulative_volume=cum,
                market_hours="regular", validity="valid", invalid_reason=None, classification="original",
                duplicate_of=None, supersedes=None, revision=0, same_time_distinct=False, arrived_late=False,
                late_by_ms=None)
    base.update(kw)
    return Obs(**base)


class FixtureRecorder:
    """Records synthetic fixture frames through the real Recorder into a temp database."""

    def __init__(self, db_path: Path, symbols=("AAPL",)):
        init_db(db_path)
        self.conn = connect(db_path)
        self.store = Store(self.conn)
        self.recording_id = self.store.start_recording("fixture", "synthetic_test", symbols, "pytest", {"test": True})
        self.recorder = Recorder(self.conn, self.recording_id, normalize_fixture_frame, symbols)

    def send(self, t: str, price: str, cum: int | None = None, *, recv: str, symbol: str = "AAPL", **kw):
        frame = fixture_frame(symbol, ms(t), price, cum, **kw)
        return self.recorder.record(Arrival("fixture", ms(recv) * 1000, None, frame))

    def send_raw(self, frame: str, recv: str):
        return self.recorder.record(Arrival("fixture", ms(recv) * 1000, None, frame))

    def close(self):
        self.conn.close()


@pytest.fixture
def db_path(tmp_path) -> Path:
    return tmp_path / "test.sqlite3"


@pytest.fixture
def fixture_recorder(db_path):
    rec = FixtureRecorder(db_path)
    yield rec
    rec.close()


def make_settings(tmp_path: Path, *, live: bool = False, symbols=("AAPL",), **thresholds) -> Settings:
    th = dict(quiet_after_s=0.3, stale_after_s=0.8, unavailable_after_s=0.4, backoff_initial_s=0.05,
              backoff_max_s=0.1, recording_lag_warn_ms=1000.0)
    th.update(thresholds)
    return Settings(
        db_path=tmp_path / "app.sqlite3", symbols=tuple(symbols), default_symbol=symbols[0], live_enabled=live,
        yahoo_url="wss://fake.test/stream", admin_controls=True, heartbeat_s=0.05,
        csv_path=BACKEND / "data" / "sample-candles.csv", live_memory_days=36500,
        allowed_origins=("http://127.0.0.1:5173",), thresholds=Thresholds(**th),
    )
