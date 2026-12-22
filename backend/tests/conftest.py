import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from app.booking import BookingService
from app.store import EventStore


@pytest.fixture
def engine():
    # StaticPool: every connection sees the same in-memory database.
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})
    yield engine
    engine.dispose()


@pytest.fixture
def store(engine):
    event_store = EventStore(engine)
    event_store.create_tables()
    return event_store


@pytest.fixture
def published():
    """Events the booking service has published, in order."""
    return []


@pytest.fixture
def svc(engine, published):
    service = BookingService(engine, published.append)
    service.create_tables()
    return service
