"""Movement retention: reduce old stays to an anonymous summary row.

A stay is summarised once. Its checkout event then carries MARKER, which says so
and records how far cleaning had got at checkout: without the camera events a
replay could not tell that the guest had gone before the cleaning began.
"""

from datetime import datetime, timedelta

from app import hotel
from app.config import settings
from app.engine import apply, new_hotel_state
from app.events import Event
from app.store import EventStore

MARKER = "cleaning_before_checkout"


def purge_movement(store: EventStore, now: datetime, retention_days: int) -> int:
    """Delete the camera events of stays checked out before the retention period.

    Writes one departure summary for each such stay, the first time, and returns
    how many events were deleted.
    """
    cutoff = now - timedelta(days=retention_days)
    events = store.all()
    summarised = {e.booking_id for e in events
                  if e.type == "booking.checked_out" and MARKER in e.payload}
    state = new_hotel_state()
    deleted = 0
    for event in events:
        if (event.type == "booking.checked_out" and event.time < cutoff
                and event.booking_id is not None):
            cleaning = state.rooms[event.room].cleaning if event.room else None
            deleted += _purge_stay(store, event, events, cleaning,
                                   event.booking_id in summarised)
            summarised.add(event.booking_id)
        apply(state, event)
    return deleted


def _purge_stay(store: EventStore, checkout: Event, events: list[Event],
                cleaning: str | None, summarised: bool) -> int:
    booking = [e for e in events if e.booking_id == checkout.booking_id
               and e.type in ("booking.created", "booking.checked_in")]
    party_id = next((e.party_id for e in [checkout, *booking] if e.party_id), None)
    if party_id is None:
        return 0
    movements = [e for e in events
                 if e.party_id == party_id and e.type.startswith("camera.")]
    if not movements:
        return 0
    ids = [e.id for e in movements]
    if summarised:
        # These arrived after the stay was summarised.
        return store.remove_movements(ids)
    marked = checkout.model_copy(
        update={"payload": {**checkout.payload, MARKER: cleaning}})
    return store.remove_movements(
        ids, summary=_summary(checkout, booking, movements), marked=marked)


def _summary(checkout: Event, booking: list[Event],
             movements: list[Event]) -> dict | None:
    """The departure_summary row for a stay; None if its booking events lack detail."""
    details = {}
    for event in booking:
        details.update(event.payload)
    # Only what the engine acted on; doubtful sightings are not departures.
    seen = [e for e in movements if e.confidence >= settings.MIN_CAMERA_CONFIDENCE]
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
                e.time for e in seen
                if e.type == "camera.left_room" and e.payload.get("with_luggage") is True]),
            "departed_offset_min": offset([
                e.time for e in seen
                if e.type in ("camera.left_building", "camera.vehicle_left")]),
        }
    except (KeyError, TypeError, ValueError):
        # An adapter's event without these must not stop the movements going.
        return None
