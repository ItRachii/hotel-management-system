"""Whole stays built from the event helpers."""

from datetime import datetime, timedelta

from helpers import booking_out, cam, cam_status, checked_in, hk, lock

from app.events import Event
from app.store import EventStore


def early_departure(room: str, checkout_at: datetime, expected: datetime) -> list[Event]:
    """A pair who take their bags and leave shortly before they are checked out."""
    events = checked_in(room, 2, at=checkout_at - timedelta(hours=12))
    for event in events:
        event.payload["expected_checkout"] = expected.isoformat()
    return [
        *events,
        cam("left_room", room, at=checkout_at - timedelta(minutes=30),
            people=2, with_luggage=True),
        cam("zone_seen", room, at=checkout_at - timedelta(minutes=25)),
        cam("left_building", room, at=checkout_at - timedelta(minutes=20),
            with_luggage=True),
        booking_out(room, at=checkout_at),
    ]


def full_day_scenario() -> list[Event]:
    """A day at the hotel, including a redelivered event."""
    redelivered = cam("left_room", "101", people=1, with_luggage=False)
    return [
        *checked_in("101", 2), *checked_in("202", 1),
        *checked_in("302", 2), *checked_in("404", 3),
        # 302 leaves early; the desk confirms and the room is turned over.
        cam("left_room", "302", people=2, with_luggage=True),
        cam("zone_seen", "302"),
        cam("left_building", "302", with_luggage=True),
        hk("cleaning.started", "302"),
        hk("cleaning.finished", "302"),
        booking_out("302", via="desk_confirm"),
        hk("photo.passed", "302"),
        # One of 101 steps out without bags and comes back.
        redelivered,
        redelivered,
        cam("left_building", "101", with_luggage=False),
        cam("returned_building", "101"),
        cam("entered_room", "101", people=1),
        # 404 load the car and come back.
        cam("left_room", "404", people=3, with_luggage=True),
        cam("zone_seen", "404"),
        cam("entered_room", "404", people=3),
        lock("offline", "202"), lock("online", "202"),
        lock("offline", "103"),
        cam_status("offline", "cam-floor-2"), cam_status("online", "cam-floor-2"),
        cam_status("offline", "cam-floor-5"),
    ]


def load(store: EventStore, events: list[Event]) -> None:
    for event in events:
        store.append(event)
