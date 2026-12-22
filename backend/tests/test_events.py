from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from app.events import EVENT_TYPES, Event

OK = dict(id="e1", time=datetime(2026, 12, 22, 8, tzinfo=UTC), source="lock",
          type="lock.guest_opened", room="302")


def test_event_rejects_unknown_type_room_and_naive_time():
    Event(**OK)
    for bad in ({"type": "lock.exploded"}, {"room": "999"},
                {"time": datetime(2026, 12, 22, 8)}, {"confidence": 1.5},
                {"confidence": -0.1}, {"zone": "roof"}, {"source": "drone"}):
        with pytest.raises(ValidationError):
            Event(**{**OK, **bad})


def test_event_defaults_and_optional_fields():
    event = Event(id="e2", time=OK["time"], source="camera",
                  type="camera.zone_seen", zone="lobby")
    assert (event.room, event.booking_id, event.party_id) == (None, None, None)
    assert event.confidence == 1.0
    assert event.payload == {}


def test_event_time_is_utc_and_serialized_as_iso_8601():
    ist = timezone(timedelta(hours=5, minutes=30))
    event = Event(**{**OK, "time": datetime(2026, 12, 22, 13, 30, tzinfo=ist)})
    assert event.time.utcoffset() == timedelta(0)
    assert event.model_dump(mode="json")["time"] == "2026-12-22T08:00:00Z"


def test_event_types():
    assert EVENT_TYPES == frozenset("""
        booking.created booking.checked_in booking.checked_out
        lock.guest_opened lock.staff_opened lock.door_opened lock.door_closed
        lock.offline lock.online
        camera.left_room camera.entered_room camera.zone_seen camera.left_building
        camera.returned_building camera.vehicle_left camera.track_lost
        camera.offline camera.online
        cleaning.started cleaning.finished photo.passed photo.failed
        desk.still_staying
    """.split())


def test_event_rejects_empty_id():
    with pytest.raises(ValidationError):
        Event(**{**OK, "id": ""})


@pytest.mark.parametrize("time", ["0001-01-01T00:00:00+05:00",
                                  "9999-12-31T23:00:00-05:00"])
def test_event_time_outside_the_utc_range_is_a_validation_error(time):
    with pytest.raises(ValidationError):
        Event(**{**OK, "time": time})
