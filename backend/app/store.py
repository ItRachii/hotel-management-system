"""Append-only log of events, read back in the order they arrived.

The one exception to append-only is the retention purge of movement data.
"""

from datetime import UTC, datetime, timedelta

from sqlalchemy import (
    JSON, Column, DateTime, Engine, Float, Integer, MetaData, Row, Select, String,
    Table, delete, insert, select, update,
)
from sqlalchemy.exc import IntegrityError

from app import hotel
from app.engine import apply, new_hotel_state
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
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("room_type", String, nullable=False),
    Column("weekday", Integer, nullable=False),  # of checkout, UTC; Monday is 0
    Column("party_size", Integer, nullable=False),
    # Minutes from the expected checkout; negative is early.
    Column("likely_offset_min", Integer),
    Column("departed_offset_min", Integer),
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

    def purge_movement(self, now: datetime, retention_days: int) -> int:
        """Reduce stays checked out before the retention period to a summary row.

        Deletes the party's camera events and returns how many went. Without them
        a replay could not tell that the guest had gone before a cleaning began,
        so the checkout event records how far that cleaning got.
        """
        cutoff = now - timedelta(days=retention_days)
        events = self.all()
        state = new_hotel_state()
        deleted = 0
        for event in events:
            if event.type == "booking.checked_out" and event.time < cutoff:
                cleaning = state.rooms[event.room].cleaning if event.room else None
                deleted += self._purge_stay(event, events, cleaning)
            apply(state, event)
        return deleted

    def departure_summaries(self) -> list[Row]:
        with self._engine.connect() as connection:
            return list(connection.execute(select(_summaries).order_by(_summaries.c.id)))

    def _purge_stay(self, checkout: Event, events: list[Event],
                    cleaning: str | None) -> int:
        if checkout.booking_id is None:
            return 0
        booking = [e for e in events if e.booking_id == checkout.booking_id
                   and e.type in ("booking.created", "booking.checked_in")]
        party_id = next((e.party_id for e in [checkout, *booking] if e.party_id), None)
        if party_id is None:
            return 0
        movements = [e for e in events
                     if e.party_id == party_id and e.type.startswith("camera.")]
        ids = [e.id for e in movements]
        with self._engine.begin() as connection:
            # Nothing deleted means an earlier purge already summarised the stay.
            deleted = connection.execute(
                delete(_events).where(_events.c.id.in_(ids))).rowcount
            summary = _summary(checkout, booking, movements) if deleted else None
            if summary:
                connection.execute(insert(_summaries).values(**summary))
            if deleted and cleaning in ("cleaning", "cleaned"):
                connection.execute(
                    update(_events).where(_events.c.id == checkout.id).values(
                        payload={**checkout.payload, "cleaning_before_checkout": cleaning}))
        return deleted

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


def _summary(checkout: Event, booking: list[Event], movements: list[Event]) -> dict | None:
    """The departure_summary row for a stay; None if its booking events lack detail."""
    details = {}
    for event in booking:
        details.update(event.payload)
    try:
        expected = datetime.fromisoformat(details["expected_checkout"])
        party_size = int(details["party_size"])
        room_type = hotel.room_type(booking[-1].room)

        def offset(times: list[datetime]) -> int | None:
            # Floor division: whole minutes, rounded toward negative infinity.
            return (min(times) - expected) // timedelta(minutes=1) if times else None

        return {
            "room_type": room_type,
            "weekday": checkout.time.weekday(),
            "party_size": party_size,
            "likely_offset_min": offset([
                e.time for e in movements
                if e.type == "camera.left_room" and e.payload.get("with_luggage") is True]),
            "departed_offset_min": offset([
                e.time for e in movements
                if e.type in ("camera.left_building", "camera.vehicle_left")]),
        }
    except (KeyError, TypeError, ValueError):
        # An adapter's event without these must not stop the movements going.
        return None
