"""Append-only log of events, read back in the order they arrived.

Retention is the exception to append-only: see remove_movements.
"""

from datetime import UTC
from uuid import uuid4

from sqlalchemy import (
    JSON, Column, DateTime, Engine, Float, Integer, MetaData, Row, Select, String,
    Table, delete, insert, select, update,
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


# What is left of a stay's movements. No booking, party or room number.
_summaries = Table(
    "departure_summary", _metadata,
    # Random, and clustered on it in SQLite, so rows do not show their order.
    Column("id", String, primary_key=True, default=lambda: uuid4().hex),
    Column("room_type", String, nullable=False),
    Column("weekday", Integer, nullable=False),  # of checkout, UTC; Monday is 0
    Column("party_size", Integer, nullable=False),
    # Minutes from the expected checkout; negative is early.
    Column("likely_offset_min", Integer),
    Column("departed_offset_min", Integer),
    sqlite_with_rowid=False,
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

    def remove_movements(self, event_ids: list[str], *, summary: dict | None = None,
                         marked: Event | None = None) -> int:
        """Delete events for retention, in one transaction; return how many went.

        The summary row is added, and the stored payload of `marked` replaced,
        only if something was deleted. That replacement is the one sanctioned
        change to a stored event: the log is otherwise append-only, apart from
        this deletion.
        """
        with self._engine.begin() as connection:
            deleted = connection.execute(
                delete(_events).where(_events.c.id.in_(event_ids))).rowcount
            if deleted and summary is not None:
                connection.execute(insert(_summaries).values(**summary))
            if deleted and marked is not None:
                connection.execute(
                    update(_events).where(_events.c.id == marked.id)
                    .values(payload=marked.payload))
        return deleted

    def departure_summaries(self) -> list[Row]:
        """The summary rows, in no particular order."""
        with self._engine.connect() as connection:
            return list(connection.execute(select(_summaries)))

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
