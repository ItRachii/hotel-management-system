"""Bookings: who is due in which room, and when they checked in and out."""

from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

from sqlalchemy import (
    Boolean, Column, DateTime, Engine, Index, Integer, MetaData, String, Table,
    insert, select, text, update,
)
from sqlalchemy.exc import IntegrityError

from app import hotel
from app.events import Event

_metadata = MetaData()

# How a guest can be checked out: at the desk, by the desk confirming a
# departure the cameras saw, or by phone.
_CHECK_OUT_ROUTES = ("desk", "desk_confirm", "phone")

_bookings = Table(
    "bookings", _metadata,
    Column("id", String, primary_key=True),
    Column("room", String, nullable=False),
    Column("party_id", String, nullable=False),
    Column("party_size", Integer, nullable=False),
    Column("status", String, nullable=False),
    Column("expected_arrival", DateTime(timezone=True), nullable=False),
    Column("expected_checkout", DateTime(timezone=True), nullable=False),
    Column("flight_time", DateTime(timezone=True)),
    Column("has_vehicle", Boolean, nullable=False),
)

# The database itself refuses a second checked-in booking, so two requests
# arriving together cannot both take the room.
_CHECKED_IN = text("status = 'checked_in'")
Index("one_checked_in_booking_per_room", _bookings.c.room, unique=True,
      sqlite_where=_CHECKED_IN, postgresql_where=_CHECKED_IN)


class BookingError(Exception):
    """The request does not fit the booking's or the room's current state."""


@dataclass(frozen=True)
class Booking:
    id: str
    room: str
    party_id: str
    party_size: int
    status: Literal["reserved", "checked_in", "checked_out"]
    expected_arrival: datetime
    expected_checkout: datetime
    flight_time: datetime | None
    has_vehicle: bool


class BookingService:
    def __init__(self, engine: Engine, publish: Callable[[Event], None]) -> None:
        self._engine = engine
        self._publish = publish

    def create_tables(self) -> None:
        _metadata.create_all(self._engine)

    def create(
        self,
        room: str,
        party_size: int,
        expected_arrival: datetime,
        expected_checkout: datetime,
        flight_time: datetime | None = None,
        has_vehicle: bool = False,
        *,
        now: datetime | None = None,
    ) -> Booking:
        if room not in hotel.ROOMS:
            raise BookingError(f"unknown room: {room}")
        if party_size < 1:
            raise BookingError("party_size must be at least 1")
        arrival = _utc(expected_arrival, "expected_arrival")
        checkout = _utc(expected_checkout, "expected_checkout")
        if checkout <= arrival:
            raise BookingError("expected_checkout must be after expected_arrival")
        if flight_time is not None:
            flight_time = _utc(flight_time, "flight_time")
        now = datetime.now(UTC) if now is None else _utc(now, "now")

        booking = Booking(
            id=uuid4().hex, room=room, party_id=uuid4().hex, party_size=party_size,
            status="reserved", expected_arrival=arrival, expected_checkout=checkout,
            flight_time=flight_time, has_vehicle=has_vehicle,
        )
        with self._engine.begin() as connection:
            connection.execute(insert(_bookings).values(**asdict(booking)))
        self._emit("booking.created", booking, now, _stay(booking))
        return booking

    def check_in(self, booking_id: str, now: datetime) -> Booking:
        now = _utc(now, "now")
        booking = self._move(booking_id, "reserved", "checked_in")
        self._emit("booking.checked_in", booking, now, _stay(booking))
        return booking

    def check_out(self, booking_id: str, now: datetime, via: str) -> Booking:
        now = _utc(now, "now")
        if via not in _CHECK_OUT_ROUTES:
            raise BookingError(f"unknown check-out route: {via}")
        booking = self._move(booking_id, "checked_in", "checked_out")
        self._emit("booking.checked_out", booking, now, {"via": via})
        return booking

    def get(self, booking_id: str) -> Booking:
        query = select(_bookings).where(_bookings.c.id == booking_id)
        with self._engine.connect() as connection:
            row = connection.execute(query).mappings().one_or_none()
        if row is None:
            raise BookingError(f"unknown booking: {booking_id}")
        return _to_booking(row)

    def current_for_room(self, room: str) -> Booking | None:
        """The checked-in booking, or else the reservation due soonest."""
        query = (
            select(_bookings)
            .where(_bookings.c.room == room, _bookings.c.status != "checked_out")
            # "checked_in" sorts before "reserved".
            .order_by(_bookings.c.status, _bookings.c.expected_arrival)
            .limit(1)
        )
        with self._engine.connect() as connection:
            row = connection.execute(query).mappings().one_or_none()
        return None if row is None else _to_booking(row)

    def _move(self, booking_id: str, from_status: str, to_status: str) -> Booking:
        # One conditional update, so a repeated request cannot succeed twice.
        change = (
            update(_bookings)
            .where(_bookings.c.id == booking_id, _bookings.c.status == from_status)
            .values(status=to_status)
        )
        try:
            with self._engine.begin() as connection:
                changed = connection.execute(change).rowcount
        except IntegrityError:
            room = self.get(booking_id).room
            raise BookingError(f"room {room} already has a checked-in booking") from None
        booking = self.get(booking_id)
        if not changed:
            raise BookingError(f"booking is {booking.status}, not {from_status}")
        return booking

    def _emit(self, event_type: str, booking: Booking, time: datetime,
              payload: dict) -> None:
        self._publish(Event(
            id=uuid4().hex, time=time, source="booking", type=event_type,
            room=booking.room, booking_id=booking.id, party_id=booking.party_id,
            payload=payload,
        ))


def _stay(booking: Booking) -> dict:
    return {"party_size": booking.party_size,
            "expected_checkout": booking.expected_checkout.isoformat()}


def _utc(value: datetime, name: str) -> datetime:
    # SQLite keeps the wall clock and drops the offset, so convert before storing.
    if value.utcoffset() is None:
        raise BookingError(f"{name} must be timezone-aware")
    try:
        return value.astimezone(UTC)
    except OverflowError:
        raise BookingError(f"{name} is out of range in UTC") from None


def _to_booking(row) -> Booking:
    fields = dict(row)
    # SQLite drops the timezone (every stored time was written as UTC);
    # PostgreSQL returns the session's zone.
    for name in ("expected_arrival", "expected_checkout", "flight_time"):
        value = fields[name]
        if value is not None:
            fields[name] = (value.replace(tzinfo=UTC) if value.tzinfo is None
                            else value.astimezone(UTC))
    return Booking(**fields)
