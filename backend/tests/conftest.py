import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from app.store import EventStore


@pytest.fixture
def store():
    # StaticPool: every connection sees the same in-memory database.
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})
    event_store = EventStore(engine)
    event_store.create_tables()
    yield event_store
    engine.dispose()
