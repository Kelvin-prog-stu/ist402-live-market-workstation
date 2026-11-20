"""FastAPI application: wiring only.

Start (from backend/):  python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from . import APP_VERSION
from .agent.store import ConversationStore
from .api.chat import chat_key_configured as _chat_configured, router as chat_router
from .api.routes import router
from .api.part42 import router as part42_router
from .api.watchlist import router as watchlist_router
from .paper.live import LiveTrader, ensure_default_account, on_observation
from .watchlist.coordinator import SessionStore
from .api.ws import ws_endpoint
from .config import PROJECT_DIR, Settings, load_settings
from .instruments import get_instrument
from .live.collector import Collector
from .live.feed_state import FeedState
from .live.hub import LiveHub
from .storage.db import connect, init_db
from .storage.queries import connections_between, load_observations
from .storage.recorder import Store
from .timeutil import now_us

log = logging.getLogger("lmw")


class DashboardFiles(StaticFiles):
    """The built dashboard. Pages are revalidated on every load so a rebuilt dashboard is picked up
    (without a Cache-Control header, browsers may reuse a stale index.html that points at the old
    bundle); the content-hashed files under assets/ stay cacheable."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if response.media_type == "text/html":
            response.headers["Cache-Control"] = "no-cache"
        return response


def create_app(settings: Settings | None = None, *, stream_factory=None, normalizer=None, provider: str = "yahoo",
               client_library: str | None = None, provenance: str = "live_stream",
               decision_provider=None, chat_client_factory=None) -> FastAPI:
    settings = settings or load_settings()
    if decision_provider is None:
        from .decisions.provider import OpenAIDecisions
        decision_provider = OpenAIDecisions()
    if chat_client_factory is None:
        chat_client_factory = _anthropic_client
    instruments = {s: get_instrument(s) for s in settings.symbols}

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        info = init_db(settings.db_path)
        log.info("database ready: %s", info)
        writer = connect(settings.db_path)
        fixed = Store(writer).close_dangling(now_us())
        if fixed["connections_closed"] or fixed["recordings_ended"]:
            log.warning("reconciled rows left open by a previous process: %s", fixed)
        feed = FeedState(settings.symbols, settings.thresholds, live_enabled=settings.live_enabled)
        hub = LiveHub(instruments, feed)
        since_us = now_us() - int(settings.live_memory_days * 86_400 * 1_000_000)
        reader = connect(settings.db_path, readonly=True)
        try:
            for sym in instruments:
                hub.load(load_observations(reader, sym, receipt_from_us=since_us))
            hub.coverage.load(connections_between(reader, since_us, now_us()))
            hub.cursor = max(hub.cursor, reader.execute("SELECT COALESCE(MAX(obs_id), 0) FROM observations")
                             .fetchone()[0])
        finally:
            reader.close()
        app.state.settings = settings
        app.state.decision_provider = decision_provider
        app.state.chat_client_factory = chat_client_factory
        app.state.conversations = ConversationStore()  # BabyBot history: RAM only, cleared on restart
        app.state.monitor_sessions = SessionStore()    # watchlist monitor sessions: RAM only
        app.state.trader = LiveTrader()                 # Part 4.2: valuations + SMA strategy at candle completion
        ensure_default_account(writer)
        app.state.feed = feed
        app.state.hub = hub
        app.state.collector = None
        if settings.live_enabled:
            if stream_factory is None:
                from .provider.yahoo import YahooStream, library_versions, normalize_frame
                factory, norm, lib = YahooStream, normalize_frame, library_versions()
            else:
                factory, norm, lib = stream_factory, normalizer, client_library or "test stream"
            collector = Collector(settings, writer, hub, feed, factory, norm, provider, lib, provenance)
            collector.after_commit = on_observation  # fill pending paper orders at each committed price
            app.state.collector = collector
            await collector.start()

        async def ticker():
            while True:
                await asyncio.sleep(settings.heartbeat_s)
                try:
                    hub.tick()
                    await app.state.trader.tick(app.state)
                    if app.state.collector is not None:
                        await app.state.collector.periodic()
                except Exception:  # keep the heartbeat alive; errors are logged
                    log.exception("tick failed")

        tick_task = asyncio.create_task(ticker(), name="ticker")
        try:
            yield
        finally:
            tick_task.cancel()
            if app.state.collector is not None:
                await app.state.collector.stop()
            writer.close()

    app = FastAPI(title="Live Market Workstation", version=APP_VERSION, lifespan=lifespan)
    app.include_router(router)
    app.include_router(chat_router)
    app.include_router(watchlist_router)
    app.include_router(part42_router)
    app.add_api_websocket_route("/ws", ws_endpoint)
    dist = PROJECT_DIR / "frontend" / "dist"
    if dist.is_dir():
        app.mount("/", DashboardFiles(directory=dist, html=True), name="frontend")
    return app


def _anthropic_client():
    """A Claude client when ANTHROPIC_API_KEY is set; None otherwise (the chat route then says so)."""
    if not _chat_configured():
        return None
    import anthropic  # imported lazily: the rest of the app runs without the package

    return anthropic.Anthropic(max_retries=1)


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
app = create_app()
