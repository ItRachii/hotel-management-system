"""Event builders shared by the tests."""

from datetime import UTC, datetime

from app.events import Event


def T(hour: int, day: int = 22) -> datetime:
    """An hour of a day in December 2026, UTC."""
    return datetime(2026, 12, day, hour, tzinfo=UTC)


def ev(event_id: str, hour: int = 8, day: int = 22, **fields) -> Event:
    """A guest opening room 302; keyword arguments replace any Event field."""
    defaults = dict(id=event_id, time=T(hour, day), source="lock",
                    type="lock.guest_opened", room="302")
    return Event(**{**defaults, **fields})
