"""Builds the application.

There is no module-level app, so that importing this creates no database. Run
it from the backend directory with:

    .venv/Scripts/python -m uvicorn app.main:create_app --factory
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from sqlalchemy import Engine, create_engine, make_url
from sqlalchemy.pool import StaticPool

from app import api
from app.booking import BookingService
from app.bus import Bus
from app.config import settings
from app.retention import purge_movement
from app.store import EventStore

_log = logging.getLogger(__name__)


def create_app(database_url: str | None = None) -> FastAPI:
    engine = _engine(database_url or settings.DATABASE_URL)
    store = EventStore(engine)
    store.create_tables()
    bus = Bus(store)
    bookings = BookingService(engine, publish=bus.publish)
    bookings.create_tables()
    bus.replay()
    _apply_retention(store, bus)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        stop = asyncio.Event()
        app.state.purge_task = asyncio.create_task(_purge_periodically(store, bus, stop))
        try:
            yield
        finally:
            # Not cancelled: a purge under way runs in a thread, which would carry
            # on after the database had been closed.
            stop.set()
            await app.state.purge_task
            engine.dispose()

    # No schema or docs pages: they would describe the API to anyone who asks.
    app = FastAPI(title="Hotel room turnover", lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.state.store = store
    app.state.bus = bus
    app.state.bookings = bookings
    app.include_router(api.router)
    app.add_exception_handler(RequestValidationError, api.invalid_request)
    return app


def _apply_retention(store: EventStore, bus: Bus) -> None:
    """Delete movements past the retention period, and bring the state into line.

    Replay holds the bus lock and swaps in the finished state, so no request
    sees it half built, and nothing is published while it reads the log.
    """
    if purge_movement(store, now=datetime.now(UTC),
                      retention_days=settings.MOVEMENT_RETENTION_DAYS):
        bus.replay()


async def _purge_periodically(store: EventStore, bus: Bus, stop: asyncio.Event) -> None:
    """Apply retention at every interval until told to stop."""
    while True:
        with suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), settings.PURGE_INTERVAL_MINUTES * 60)
            return
        try:
            await asyncio.to_thread(_apply_retention, store, bus)
        except Exception:
            _log.exception("movement purge failed")


def _engine(url: str) -> Engine:
    parsed = make_url(url)
    if parsed.get_backend_name() == "sqlite" and parsed.database in (None, "", ":memory:"):
        # Every connection must see the same in-memory database.
        return create_engine(url, poolclass=StaticPool,
                             connect_args={"check_same_thread": False})
    return create_engine(url)
