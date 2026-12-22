"""Append-only log of events, read back in the order they arrived."""

from datetime import UTC

from sqlalchemy import (
    JSON, Column, DateTime, Engine, Float, Integer, MetaData, Select, String, Table,
    insert, select,
)
from sqlalchemy.exc import IntegrityError

from app.events import Event

_metadata = MetaData()

_events = Table(
    "events", _metadata,
    Column("seq", Integer, primary_key=True, autoincrement=True),
    Column("id", String, nullable=False, unique=True),
    Column("time", DateTime(timezone=True), nullable=False),
    Column("source", String, nullable=False),
    Column("type", String, nullable=False),
    Column("room", String),
    Column("zone", String),
    Column("booking_id", String),
    Column("party_id", String),
    Column("confidence", Float, nullable=False),
    Column("payload", JSON, nullable=False),
)


class EventStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def create_tables(self) -> None:
        _metadata.create_all(self._engine)

    def append(self, event: Event) -> bool:
        """Store the event; False if one with the same id is already stored."""
        try:
            with self._engine.begin() as connection:
                connection.execute(insert(_events).values(**event.model_dump()))
        except IntegrityError:
            # The model guarantees every required column, so only the id can clash.
            return False
        return True

    def all(self) -> list[Event]:
        return self._read(select(_events))

    def for_room(self, room: str) -> list[Event]:
        return self._read(select(_events).where(_events.c.room == room))

    def _read(self, query: Select) -> list[Event]:
        with self._engine.connect() as connection:
            rows = connection.execute(query.order_by(_events.c.seq)).mappings().all()
        return [_to_event(row) for row in rows]


def _to_event(row) -> Event:
    fields = dict(row)
    del fields["seq"]
    # SQLite drops the timezone; every stored time was written as UTC.
    if fields["time"].tzinfo is None:
        fields["time"] = fields["time"].replace(tzinfo=UTC)
    return Event(**fields)
