"""Room state, built in memory from events in the order they arrive.

No I/O: replaying the same events from a new state gives the same state.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal

from app import hotel
from app.config import settings
from app.events import Event

EffectKind = Literal["heads_up", "release_cleaning", "withdraw_cleaning", "prompt_confirm"]

# Checkout payload key that app.retention writes and _checked_out reads.
CLEANING_BEFORE_CHECKOUT = "cleaning_before_checkout"


@dataclass
class RoomState:
    room: str
    booking_id: str | None = None
    party_id: str | None = None
    party_size: int = 0
    booking: Literal["vacant", "checked_in", "checked_out"] = "vacant"
    people_in_room: int = 0
    luggage_out: bool = False
    party_location: Literal["in_room", "in_hotel", "out_of_building", "departed"] | None = None
    departure: Literal["none", "likely", "departed"] = "none"
    departed_at: datetime | None = None
    checkout_confirmed: bool = False
    cleaning: Literal["ready", "dirty", "cleaning", "cleaned"] = "ready"
    lock_online: bool = True
    cameras_online: bool = True


@dataclass
class Transition:
    time: datetime
    room: str
    from_color: str
    to_color: str
    event_id: str


@dataclass
class HotelState:
    rooms: dict[str, RoomState]
    transitions: list[Transition] = field(default_factory=list)


@dataclass
class Effect:
    kind: EffectKind
    room: str
    time: datetime


def new_hotel_state() -> HotelState:
    return HotelState(rooms={room: RoomState(room) for room in hotel.ROOMS})


def apply(state: HotelState, event: Event) -> list[Effect]:
    """Change the state as the event says and return what now needs doing.

    An event that names no room (other than a camera going off or online), has
    no rule here, or lacks what its rule needs changes nothing.
    """
    if event.type in _CAMERA_ONLINE:
        _camera_status(state, event)
        return []
    handler = _HANDLERS.get(event.type)
    if handler is None or event.room is None:
        return []
    room = state.rooms[event.room]
    before = color(room)
    kinds = handler(room, event)
    _release_if_done(room)
    after = color(room)
    if after != before:
        state.transitions.append(Transition(event.time, room.room, before, after, event.id))
    return [Effect(kind, room.room, event.time) for kind in kinds]


def color(room: RoomState) -> str:
    if not room.lock_online:
        return "grey"
    if room.departure == "departed":
        return "yellow"
    if room.booking == "checked_in":
        return "blue"
    return "green" if room.cleaning == "ready" else "yellow"


def markers(room: RoomState) -> list[str]:
    """What a room's card shows besides its colour, always in this order."""
    shown = {
        "away": (color(room) == "blue" and room.people_in_room == 0
                 and room.departure == "none"),
        "likely_leaving": room.departure == "likely",
        "awaiting_confirmation": (room.departure == "departed"
                                  and not room.checkout_confirmed),
        "locks_only": not room.cameras_online,
    }
    return [marker for marker, applies in shown.items() if applies]


def countdown_target(room: RoomState) -> datetime | None:
    """When a yellow room should be ready, counted from the departure."""
    if color(room) != "yellow" or room.departed_at is None:
        return None
    return room.departed_at + timedelta(minutes=settings.TURNAROUND_MINUTES)


_CAMERA_ONLINE = {"camera.offline": False, "camera.online": True}


def _camera_status(state: HotelState, event: Event) -> None:
    camera_id = event.payload.get("camera_id")
    if not isinstance(camera_id, str):
        return
    for room in hotel.rooms_covered(camera_id):
        state.rooms[room].cameras_online = _CAMERA_ONLINE[event.type]


def _release_if_done(room: RoomState) -> None:
    """Make a room ready to sell once checkout is confirmed and the photo passed."""
    if not (room.checkout_confirmed and room.cleaning == "cleaned"):
        return
    room.cleaning = "ready"
    room.booking = "vacant"
    room.booking_id = None
    room.party_id = None
    room.party_size = 0
    room.people_in_room = 0
    room.luggage_out = False
    room.checkout_confirmed = False
    room.departure = "none"
    room.departed_at = None
    room.party_location = None


_Handler = Callable[[RoomState, Event], list[EffectKind]]


def _is_count(value: object, minimum: int) -> bool:
    # type() rather than isinstance(): True is an int, but not a head count.
    return type(value) is int and value >= minimum


def _camera(handler: _Handler) -> _Handler:
    """Ignore sightings that are doubtful or not of the room's current party."""
    def checked(room: RoomState, event: Event) -> list[EffectKind]:
        if (event.confidence < settings.MIN_CAMERA_CONFIDENCE
                or room.booking != "checked_in"
                or event.party_id != room.party_id):
            return []
        return handler(room, event)
    return checked


def _checked_in(room: RoomState, event: Event) -> list[EffectKind]:
    size = event.payload.get("party_size")
    if not _is_count(size, 1):
        return []
    room.booking = "checked_in"
    room.booking_id = event.booking_id
    room.party_id = event.party_id
    room.party_size = size
    room.people_in_room = size
    room.party_location = "in_room"
    room.departure = "none"
    room.departed_at = None
    room.luggage_out = False
    room.checkout_confirmed = False
    room.cleaning = "dirty"
    return []


def _checked_out(room: RoomState, event: Event) -> list[EffectKind]:
    # A late or repeated checkout, or one for a room nobody is checked in to.
    if room.booking != "checked_in" or event.booking_id != room.booking_id:
        return []
    effects: list[EffectKind] = [] if room.departure == "departed" else ["release_cleaning"]
    # Written by app.retention: a cleaning that counted only because of camera
    # events it has since deleted.
    cleaning = event.payload.get(CLEANING_BEFORE_CHECKOUT)
    if cleaning in ("cleaning", "cleaned"):
        room.cleaning = cleaning
    room.booking = "checked_out"
    room.checkout_confirmed = True
    room.departure = "departed"
    room.party_location = "departed"
    if room.departed_at is None:
        room.departed_at = event.time
    return effects


@_camera
def _entered_room(room: RoomState, event: Event) -> list[EffectKind]:
    people = event.payload.get("people")
    # At least one: an empty sighting must not cancel a departure.
    if not _is_count(people, 1) or room.checkout_confirmed:
        return []
    # A guest is back inside, so no cleaner may be sent in.
    effects = [] if room.departure == "none" else _reset_departure(room)
    room.people_in_room = min(room.party_size, room.people_in_room + people)
    if room.people_in_room == room.party_size:
        # Everyone is back, so whatever luggage went out no longer matters.
        room.luggage_out = False
    room.party_location = "in_room"
    return effects


@_camera
def _left_room(room: RoomState, event: Event) -> list[EffectKind]:
    people = event.payload.get("people")
    with_luggage = event.payload.get("with_luggage")
    if not _is_count(people, 0) or not isinstance(with_luggage, bool):
        return []
    room.people_in_room = max(0, room.people_in_room - people)
    room.luggage_out |= with_luggage
    if room.people_in_room > 0:
        return []
    if room.departure != "departed":
        room.party_location = "in_hotel"
    # Only from "none": a repeated sighting must not warn twice, nor turn a
    # departed room back into a likely one.
    if room.luggage_out and room.departure == "none":
        room.departure = "likely"
        return ["heads_up"]
    return []


@_camera
def _zone_seen(room: RoomState, event: Event) -> list[EffectKind]:
    if room.party_location == "out_of_building":
        room.party_location = "in_hotel"
    return []


@_camera
def _left_building(room: RoomState, event: Event) -> list[EffectKind]:
    """Also handles the party's vehicle leaving."""
    if room.departure == "departed":
        return []
    if room.departure == "none":
        room.party_location = "out_of_building"
        return []
    room.departure = "departed"
    room.party_location = "departed"
    room.departed_at = event.time
    return ["release_cleaning", "prompt_confirm"]


@_camera
def _returned_building(room: RoomState, event: Event) -> list[EffectKind]:
    room.party_location = "in_hotel"
    return []


def _reset_departure(room: RoomState) -> list[EffectKind]:
    """Put the guest back in the room; withdraw whatever a departure raised."""
    effects: list[EffectKind] = [] if room.departure == "none" else ["withdraw_cleaning"]
    room.departure = "none"
    room.luggage_out = False
    room.departed_at = None
    room.party_location = "in_room"
    # Any cleaning done or under way no longer counts.
    if room.cleaning in ("cleaning", "cleaned"):
        room.cleaning = "dirty"
    return effects


def _guest_opened(room: RoomState, event: Event) -> list[EffectKind]:
    if room.booking != "checked_in" or room.checkout_confirmed:
        return []
    effects = _reset_departure(room)
    room.people_in_room = max(room.people_in_room, 1)
    return effects


def _still_staying(room: RoomState, event: Event) -> list[EffectKind]:
    if room.booking != "checked_in" or room.checkout_confirmed:
        return []
    return _reset_departure(room)


def _cleaning_started(room: RoomState, event: Event) -> list[EffectKind]:
    # Stay-over cleaning, with the guest not departed, is not handled yet.
    occupied = room.booking == "checked_in" and room.departure != "departed"
    if room.cleaning != "ready" and not occupied:
        room.cleaning = "cleaning"
    return []


def _cleaning_result(status: Literal["cleaning", "cleaned"]) -> _Handler:
    """A finish or photo verdict, which counts only for a cleaning now under way."""
    def handler(room: RoomState, event: Event) -> list[EffectKind]:
        if room.cleaning == "cleaning":
            room.cleaning = status
        return []
    return handler


def _lock_status(online: bool) -> _Handler:
    def handler(room: RoomState, event: Event) -> list[EffectKind]:
        room.lock_online = online
        return []
    return handler


_HANDLERS: dict[str, _Handler] = {
    # booking.created has no handler: a future reservation must not disturb
    # the guest now in the room.
    "booking.checked_in": _checked_in,
    "booking.checked_out": _checked_out,
    "camera.entered_room": _entered_room,
    "camera.left_room": _left_room,
    "camera.zone_seen": _zone_seen,
    "camera.left_building": _left_building,
    "camera.vehicle_left": _left_building,
    "camera.returned_building": _returned_building,
    "lock.guest_opened": _guest_opened,
    "lock.offline": _lock_status(False),
    "lock.online": _lock_status(True),
    "cleaning.started": _cleaning_started,
    "cleaning.finished": _cleaning_result("cleaning"),
    "photo.failed": _cleaning_result("cleaning"),
    "photo.passed": _cleaning_result("cleaned"),
    "desk.still_staying": _still_staying,
}
