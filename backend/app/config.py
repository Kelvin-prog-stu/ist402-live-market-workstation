"""Settings, read once from environment variables (optionally a local .env file).

No credentials are needed: the Yahoo stream is used without a login. Keep any
future secrets in .env (git-ignored) and report only "configured: yes/no".
"""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_DIR = BACKEND_DIR.parent

try:  # optional convenience; python-dotenv ships with uvicorn[standard]
    from dotenv import load_dotenv

    load_dotenv(PROJECT_DIR / ".env", override=False)
except ImportError:  # pragma: no cover
    pass

MAX_SYMBOLS = 8
YAHOO_STREAM_URL = "wss://streamer.finance.yahoo.com/?version=2"


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    return float(raw) if raw not in (None, "") else default


def _symbols(raw: str) -> tuple[str, ...]:
    items = []
    for part in raw.split(","):
        sym = part.strip().upper()
        if sym and sym not in items:
            items.append(sym)
    if not items:
        raise ValueError("LMW_SYMBOLS must name at least one symbol")
    if len(items) > MAX_SYMBOLS:
        raise ValueError(f"LMW_SYMBOLS is limited to {MAX_SYMBOLS} symbols (got {len(items)})")
    return tuple(items)


@dataclass(frozen=True)
class Thresholds:
    """Feed-status thresholds in seconds (all configurable)."""

    quiet_after_s: float = 15.0  # open connection, no update for this symbol -> QUIET
    stale_after_s: float = 60.0  # open connection, no update for this symbol -> STALE
    unavailable_after_s: float = 30.0  # disconnected this long without recovery -> UNAVAILABLE
    backoff_initial_s: float = 1.0
    backoff_max_s: float = 30.0
    recording_lag_warn_ms: float = 1000.0  # commit slower than this -> recording LAGGING
    # Connected but no frame for any symbol this long while a watched market should be updating
    # (crypto, or NYSE regular session) -> close and reconnect. 0 disables the watchdog.
    silent_reconnect_s: float = 90.0


@dataclass(frozen=True)
class Settings:
    db_path: Path
    symbols: tuple[str, ...]
    default_symbol: str
    live_enabled: bool
    yahoo_url: str
    admin_controls: bool
    heartbeat_s: float
    csv_path: Path
    live_memory_days: int
    allowed_origins: tuple[str, ...]
    thresholds: Thresholds = field(default_factory=Thresholds)
    # Decision API (In-class Activity 3). The key itself is never stored in Settings: the OpenAI
    # client reads OPENAI_API_KEY from the environment (.env), and health reports only yes/no.
    decision_model: str = "gpt-6-luna"
    decision_timeout_s: float = 30.0
    # Chat agent (BabyBot) and watchlist agents: OpenAI Responses API via OPENAI_API_KEY since Part 4.3
    # (Activity 4 used Claude; the Anthropic account had no credit). The key is never stored here.
    agent_model: str = "gpt-5.6-terra"
    agent_timeout_s: float = 60.0
    # Part 4.2: synthetic price feed for disposable test databases only (browser checks of the paper account).
    test_feed: bool = False
    # Part 4.3: GPT-Live voice (WebRTC) and the scripted model provider for disposable test backends.
    voice_model: str = "gpt-live-1.1"
    voice_timeout_s: float = 20.0
    fake_model: bool = False

    def public_dict(self) -> dict:
        data = asdict(self)
        data["db_path"] = str(self.db_path)
        data["csv_path"] = str(self.csv_path)
        return data


def _project_path(raw: str) -> Path:
    """Relative paths in settings are relative to the project root, not the current directory."""
    p = Path(raw).expanduser()
    return (p if p.is_absolute() else PROJECT_DIR / p).resolve()


def load_settings() -> Settings:
    db_raw = os.environ.get("LMW_DB_PATH") or str(PROJECT_DIR / "runtime" / "market.sqlite3")
    symbols = _symbols(os.environ.get("LMW_SYMBOLS", "AAPL,MSFT,NVDA,SPY,BTC-USD"))
    default_symbol = os.environ.get("LMW_DEFAULT_SYMBOL", symbols[0]).strip().upper()
    if default_symbol not in symbols:
        raise ValueError(f"LMW_DEFAULT_SYMBOL {default_symbol} is not in LMW_SYMBOLS")
    origins = os.environ.get(
        "LMW_ALLOWED_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173,http://localhost:8000,http://127.0.0.1:8000",
    )
    thresholds = Thresholds(
        quiet_after_s=_float("LMW_QUIET_AFTER_S", 15.0),
        stale_after_s=_float("LMW_STALE_AFTER_S", 60.0),
        unavailable_after_s=_float("LMW_UNAVAILABLE_AFTER_S", 30.0),
        backoff_initial_s=_float("LMW_BACKOFF_INITIAL_S", 1.0),
        backoff_max_s=_float("LMW_BACKOFF_MAX_S", 30.0),
        recording_lag_warn_ms=_float("LMW_RECORDING_LAG_WARN_MS", 1000.0),
        silent_reconnect_s=_float("LMW_SILENT_RECONNECT_S", 90.0),
    )
    if thresholds.silent_reconnect_s < 0:
        raise ValueError("LMW_SILENT_RECONNECT_S must be 0 (off) or a positive number of seconds")
    if not thresholds.quiet_after_s < thresholds.stale_after_s:
        raise ValueError("LMW_QUIET_AFTER_S must be smaller than LMW_STALE_AFTER_S")
    return Settings(
        db_path=_project_path(db_raw),
        symbols=symbols,
        default_symbol=default_symbol,
        live_enabled=_bool("LMW_LIVE", True),
        yahoo_url=os.environ.get("LMW_YAHOO_URL", YAHOO_STREAM_URL),
        admin_controls=_bool("LMW_ADMIN_CONTROLS", True),
        heartbeat_s=_float("LMW_HEARTBEAT_S", 1.0),
        csv_path=_project_path(os.environ.get("LMW_CSV_PATH") or str(BACKEND_DIR / "data" / "sample-candles.csv")),
        live_memory_days=int(os.environ.get("LMW_LIVE_MEMORY_DAYS", "7")),
        allowed_origins=tuple(o.strip() for o in origins.split(",") if o.strip()),
        thresholds=thresholds,
        decision_model=os.environ.get("LMW_DECISION_MODEL", "gpt-6-luna").strip() or "gpt-6-luna",
        decision_timeout_s=_float("LMW_DECISION_TIMEOUT_S", 30.0),
        agent_model=os.environ.get("LMW_AGENT_MODEL", "gpt-5.6-terra").strip() or "gpt-5.6-terra",
        agent_timeout_s=_float("LMW_AGENT_TIMEOUT_S", 60.0),
        test_feed=_bool("LMW_TEST_FEED", False),
        voice_model=os.environ.get("LMW_VOICE_MODEL", "gpt-live-1.1").strip() or "gpt-live-1.1",
        voice_timeout_s=_float("LMW_VOICE_TIMEOUT_S", 20.0),
        fake_model=_bool("LMW_FAKE_MODEL", False),
    )
