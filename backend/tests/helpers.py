"""Event builders shared by the tests."""

from datetime import UTC, datetime, timedelta
from itertools import count

from app.engine import Effect, HotelState, apply, new_hotel_state
from app.events import Event


def T(hour: int, day: int = 22) -> datetime:
    """An hour of a day in December 2026, UTC."""
    return datetime(2026, 12, day, hour, tzinfo=UTC)


def ev(event_id: str, hour: int = 8, day: int = 22, **fields) -> Event:
    """A guest opening room 302; keyword arguments replace any Event field."""
    defaults = dict(id=event_id, time=T(hour, day), source="lock",
                    type="lock.guest_opened", room="302")
    return Event(**{**defaults, **fields})


# Every built event gets the next number: a unique id and a later time.
_sequence = count(1)


def _built(event_type: str, source: str, room: str | None, at: datetime | None = None,
           **fields) -> Event:
    number = next(_sequence)
    time = T(8) + timedelta(seconds=number) if at is None else at
    return Event(id=f"built-{number}", time=time, source=source, type=event_type,
                 room=room, **fields)


def _ids(room: str) -> dict:
    return {"booking_id": f"booking-{room}", "party_id": f"party-{room}"}


def checked_in(room: str, size: int, at: datetime | None = None) -> list[Event]:
    """The two events booking.py publishes for a reservation and its check-in."""
    stay = {"party_size": size, "expected_checkout": T(12, day=23).isoformat()}
    return [_built(f"booking.{kind}", "booking", room, at, payload=dict(stay), **_ids(room))
            for kind in ("created", "checked_in")]


def booking_out(room: str, via: str = "desk", at: datetime | None = None) -> Event:
    return _built("booking.checked_out", "booking", room, at,
                  payload={"via": via}, **_ids(room))


def cam(kind: str, room: str, *, at: datetime | None = None, confidence: float = 1.0,
        party_id: str | None = None, **payload) -> Event:
    """A camera sighting of the room's default party; extra keywords are the payload."""
    return _built(f"camera.{kind}", "camera", room, at, confidence=confidence,
                  party_id=party_id or _ids(room)["party_id"], payload=payload)


def lock(kind: str, room: str, at: datetime | None = None) -> Event:
    return _built(f"lock.{kind}", "lock", room, at)


def hk(type: str, room: str) -> Event:
    """A housekeeping event of the full type, such as "cleaning.started"."""
    return _built(type, "housekeeping", room)


def desk(kind: str, room: str) -> Event:
    return _built(f"desk.{kind}", "desk", room)


def cam_status(kind: str, camera_id: str) -> Event:
    """A camera going offline or online; it names no room."""
    return _built(f"camera.{kind}", "camera", None, payload={"camera_id": camera_id})


def play(*events: Event) -> tuple[HotelState, list[Effect]]:
    """Apply the events to a new hotel."""
    return play_on(new_hotel_state(), *events)


def play_on(state: HotelState, *events: Event) -> tuple[HotelState, list[Effect]]:
    """Apply the events to the state; the effects are those of these events only."""
    return state, [effect for event in events for effect in apply(state, event)]
