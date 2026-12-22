"""Builds the application.

There is no module-level app, so that importing this creates no database. Run
it from the backend directory with:

    .venv/Scripts/python -m uvicorn app.main:create_app --factory
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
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


def create_app(database_url: str | None = None) -> FastAPI:
    engine = _engine(database_url or settings.DATABASE_URL)
    store = EventStore(engine)
    store.create_tables()
    bus = Bus(store)
    bookings = BookingService(engine, publish=bus.publish)
    bookings.create_tables()
    bus.replay()
    if purge_movement(store, now=datetime.now(UTC),
                      retention_days=settings.MOVEMENT_RETENTION_DAYS):
        bus.replay()  # so that the state matches what is now in the log

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        yield
        engine.dispose()

    app = FastAPI(title="Hotel room turnover", lifespan=lifespan)
    app.state.store = store
    app.state.bus = bus
    app.state.bookings = bookings
    app.include_router(api.router)
    app.add_exception_handler(RequestValidationError, api.invalid_request)
    return app


def _engine(url: str) -> Engine:
    parsed = make_url(url)
    if parsed.get_backend_name() == "sqlite" and parsed.database in (None, "", ":memory:"):
        # Every connection must see the same in-memory database.
        return create_engine(url, poolclass=StaticPool,
                             connect_args={"check_same_thread": False})
    return create_engine(url)
