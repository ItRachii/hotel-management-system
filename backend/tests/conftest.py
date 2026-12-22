import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from api_helpers import ADAPTER_KEY, JWT_SECRET, USERS
from app.booking import BookingService
from app.config import settings
from app.main import create_app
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


@pytest.fixture
def api_settings(monkeypatch):
    """Known users and keys, whatever backend/.env says."""
    monkeypatch.setattr(settings, "HOTEL_USERS", USERS)
    monkeypatch.setattr(settings, "ADAPTER_KEY", ADAPTER_KEY)
    monkeypatch.setattr(settings, "JWT_SECRET", JWT_SECRET)


@pytest.fixture
def client(api_settings):
    # The context manager runs shutdown, which closes the database.
    with TestClient(create_app("sqlite://")) as test_client:
        yield test_client
