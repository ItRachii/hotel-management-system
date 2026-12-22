"""Movement retention: reduce old stays to an anonymous summary row.

A stay is summarised once. Its checkout event then carries
CLEANING_BEFORE_CHECKOUT, which says so and records how far cleaning had got at
checkout: without the camera events a replay could not tell that the guest had
gone before the cleaning began.
"""

from collections import defaultdict
from datetime import datetime, timedelta

from app import hotel
from app.config import settings
from app.engine import CLEANING_BEFORE_CHECKOUT, HotelState, apply, new_hotel_state
from app.events import Event
from app.store import EventStore


def purge_movement(store: EventStore, now: datetime, retention_days: int) -> int:
    """Delete the camera events of stays checked out before the retention period.

    Writes one departure summary for each such stay, the first time, and returns
    how many events were deleted.
    """
    cutoff = now - timedelta(days=retention_days)
    events = store.all()
    booking_events: defaultdict[str, list[Event]] = defaultdict(list)
    camera_events: defaultdict[str, list[Event]] = defaultdict(list)
    summarised = set()
    for event in events:
        if event.type in ("booking.created", "booking.checked_in"):
            booking_events[event.booking_id].append(event)
        elif event.type.startswith("camera.") and event.party_id:
            camera_events[event.party_id].append(event)
        elif CLEANING_BEFORE_CHECKOUT in event.payload:
            summarised.add(event.booking_id)

    state = new_hotel_state()
    # Per party, the sightings since the guest was last known to be back.
    since_return: defaultdict[str, list[Event]] = defaultdict(list)
    deleted = 0
    for event in events:
        if (event.type == "booking.checked_out" and event.time < cutoff
                and event.booking_id is not None):
            booking = booking_events.get(event.booking_id, [])
            party_id = next((e.party_id for e in [event, *booking] if e.party_id), None)
            movements = camera_events.get(party_id, [])
            if movements:
                ids = [e.id for e in movements]
                if event.booking_id in summarised:
                    # These arrived after the stay was summarised.
                    deleted += store.remove_movements(ids)
                else:
                    cleaning = state.rooms[event.room].cleaning if event.room else None
                    marked = event.model_copy(update={"payload": {
                        **event.payload, CLEANING_BEFORE_CHECKOUT: cleaning}})
                    deleted += store.remove_movements(
                        ids, summary=_summary(event, booking, since_return[party_id]),
                        marked=marked)
                    summarised.add(event.booking_id)
        _track_return(since_return, state, event)
        apply(state, event)
    return deleted


def _track_return(since_return: defaultdict[str, list[Event]], state: HotelState,
                  event: Event) -> None:
    """Keep each party's confident sightings, dropping them when the guest is back."""
    if event.type == "lock.guest_opened" and event.room:
        since_return.pop(state.rooms[event.room].party_id, None)
    elif event.type == "booking.checked_in":
        since_return.pop(event.party_id, None)
    # Only what the engine acts on; a doubtful sighting is neither out nor back.
    elif (event.type.startswith("camera.") and event.party_id
          and event.confidence >= settings.MIN_CAMERA_CONFIDENCE):
        if event.type == "camera.entered_room":
            since_return.pop(event.party_id, None)
        else:
            since_return[event.party_id].append(event)


def _summary(checkout: Event, booking: list[Event],
             sightings: list[Event]) -> dict | None:
    """The departure_summary row for a stay; None if its booking events lack detail.

    The offsets are of the final departure: the first time out with luggage that
    the guest did not come back from, and the leaving that followed it.
    """
    details = {}
    for event in booking:
        details.update(event.payload)
    out = next((i for i, e in enumerate(sightings)
                if e.type == "camera.left_room"
                and e.payload.get("with_luggage") is True), None)
    with_luggage = None if out is None else sightings[out]
    gone = None if out is None else next(
        (e for e in sightings[out:]
         if e.type in ("camera.left_building", "camera.vehicle_left")), None)
    try:
        expected = datetime.fromisoformat(details["expected_checkout"])
        party_size = int(details["party_size"])
        room_type = hotel.room_type(booking[-1].room)

        def offset(event: Event | None) -> int | None:
            # Floor division: whole minutes, rounded toward negative infinity.
            return None if event is None else (event.time - expected) // timedelta(minutes=1)

        return {
            "room_type": room_type,
            "weekday": checkout.time.weekday(),
            "party_size": party_size,
            "likely_offset_min": offset(with_luggage),
            "departed_offset_min": offset(gone),
        }
    except (KeyError, TypeError, ValueError):
        # An adapter's event without these must not stop the movements going.
        return None
