"""Scripted guest journeys, the cleaner, sensor noise and the plan of a day.

Pure: every step is an offset from the journey's start and the event it causes,
and all chance comes from the random.Random passed in.
"""

import random
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from app import hotel
from app.events import Event

Step = tuple[timedelta, Event]
Journey = Callable[..., list[Step]]

_DROPPED_ZONE_SIGHTINGS = 0.05
_LOST_TRACKS = 0.05
_RESENDS = 0.03
_RESEND_AFTER = timedelta(seconds=2)
_FAILED_PHOTOS = 0.2


def _scripted(name: str, room: str, start: datetime, script: list[tuple],
              **ids: str) -> list[Step]:
    """Steps from (minutes, type, fields) rows; the source follows the type."""
    steps = []
    for number, (minutes, event_type, fields) in enumerate(script):
        offset = timedelta(minutes=minutes)
        prefix = event_type.split(".")[0]
        source = "housekeeping" if prefix in ("cleaning", "photo") else prefix
        steps.append((offset, Event(
            id=f"{name}-{start.isoformat()}-{number}", time=start + offset,
            source=source, type=event_type, room=room, **ids, **fields)))
    return steps


def _guest(room: str, party_id: str, booking_id: str, start: datetime,
           script: list[tuple]) -> list[Step]:
    return _scripted(booking_id, room, start, script,
                     party_id=party_id, booking_id=booking_id)


def _zone(minutes: float, zone: str) -> tuple:
    return minutes, "camera.zone_seen", {"zone": zone}


def _left_room(minutes: float, people: int, with_luggage: bool) -> tuple:
    return minutes, "camera.left_room", {
        "payload": {"people": people, "with_luggage": with_luggage}}


def _left_building(minutes: float, with_luggage: bool) -> tuple:
    return minutes, "camera.left_building", {
        "zone": "entrance", "payload": {"with_luggage": with_luggage}}


def _back_to_the_room(minutes: float, room: str, people: int) -> list[tuple]:
    """Along the corridor, a card at the door, and everyone inside."""
    return [
        _zone(minutes, f"corridor-{hotel.floor(room)}"),
        (minutes + 0.5, "lock.guest_opened", {}),
        (minutes + 1, "camera.entered_room", {"payload": {"people": people}}),
    ]


def breakfast_and_back(room: str, party_id: str, booking_id: str, party_size: int,
                       start: datetime) -> list[Step]:
    return _guest(room, party_id, booking_id, start, [
        _left_room(0, party_size, False),
        _zone(1, "lift"),
        _zone(2, "lobby"),
        _zone(30, "lobby"),
        _zone(32, "lift"),
        *_back_to_the_room(33, room, party_size),
    ])


def day_out(room: str, party_id: str, booking_id: str, party_size: int,
            start: datetime) -> list[Step]:
    return _guest(room, party_id, booking_id, start, [
        _left_room(0, party_size, False),
        _zone(1, "lift"),
        _zone(2, "lobby"),
        _zone(3, "entrance"),
        _left_building(4, False),
        (150, "camera.returned_building", {"zone": "entrance"}),
        _zone(151, "lobby"),
        _zone(152, "lift"),
        *_back_to_the_room(153, room, party_size),
    ])


def early_departure(room: str, party_id: str, booking_id: str, party_size: int,
                    start: datetime, *, has_vehicle: bool = False) -> list[Step]:
    script = [
        _left_room(0, party_size, True),
        _zone(1, "lift"),
        _zone(3, "lobby"),
        _left_building(5, True),
    ]
    if has_vehicle:
        script.append((7, "camera.vehicle_left", {"zone": "parking"}))
    return _guest(room, party_id, booking_id, start, script)


def load_car_and_return(room: str, party_id: str, booking_id: str, party_size: int,
                        start: datetime) -> list[Step]:
    """Looks like a departure for three minutes, less than the desk waits."""
    return _guest(room, party_id, booking_id, start, [
        _left_room(0, party_size, True),
        _zone(1, "lift"),
        _zone(2, "lobby"),
        _zone(3, "entrance"),
        _left_building(4, True),
        (5.5, "camera.returned_building", {"zone": "entrance"}),
        _zone(6, "lift"),
        *_back_to_the_room(6.5, room, party_size),
    ])


def checkout_at_desk(room: str, party_id: str, booking_id: str, party_size: int,
                     start: datetime) -> list[Step]:
    """Ends in the lobby; the runner then checks the party out through the API."""
    return _guest(room, party_id, booking_id, start, [
        _left_room(0, party_size, True),
        _zone(1, "lift"),
        _zone(3, "lobby"),
    ])


def simulated_cleaner(room: str, start: datetime,
                      rng: random.Random | None = None) -> list[Step]:
    """Turn a room over; with an rng, the photo fails one time in five."""
    cleaner = 1 if rng is None else rng.randint(1, 3)
    finished = 20 if rng is None else rng.randint(18, 28)
    script = [
        (0, "lock.staff_opened", {"payload": {"staff_id": f"cleaner-{cleaner}"}}),
        (1, "cleaning.started", {}),
        (finished, "cleaning.finished", {}),
    ]
    if rng is not None and rng.random() < _FAILED_PHOTOS:
        script += [
            (finished + 1, "photo.failed", {}),
            (finished + 2, "cleaning.started", {}),
            (finished + 8, "cleaning.finished", {}),
        ]
        finished += 8
    script.append((finished + 1, "photo.passed", {}))
    return _scripted(f"cleaner-{room}", room, start, script)


def with_noise(steps: list[Step], rng: random.Random) -> list[Step]:
    """What real sensors do: miss sightings, lose tracks and send things twice."""
    noisy: list[Step] = []
    for offset, event in steps:
        seen = [(offset, event)]
        if event.type == "camera.zone_seen":
            if rng.random() < _DROPPED_ZONE_SIGHTINGS:
                continue
            if rng.random() < _LOST_TRACKS:
                lost = event.model_copy(
                    update={"id": f"{event.id}-lost", "type": "camera.track_lost"})
                seen.append((offset, lost))
        for step in seen:
            noisy.append(step)
            if rng.random() < _RESENDS:
                noisy.append((step[0] + _RESEND_AFTER, step[1]))
    # Stable, so that events at the same moment keep their order.
    return sorted(noisy, key=lambda step: step[0])


# --- the day ---

@dataclass(frozen=True)
class Visit:
    """One party's day; both times are offsets from the start of the day."""

    room: str
    party_size: int
    has_vehicle: bool
    journey: Journey
    check_in_at: timedelta
    journey_at: timedelta


@dataclass(frozen=True)
class DayPlan:
    visits: list[Visit]  # in the order they check in
    outages: list[Step]


# How many parties make each journey, and in which minutes they set off.
_MIX: list[tuple[Journey, int, tuple[int, int]]] = [
    (early_departure, 6, (8, 35)),
    (checkout_at_desk, 4, (10, 40)),
    (load_car_and_return, 3, (9, 30)),
    (breakfast_and_back, 4, (6, 30)),
    (day_out, 3, (7, 25)),
]
_CHECK_IN_EVERY = timedelta(seconds=15)
_LOCK_OUTAGE = (6, 16)
_CAMERA_OUTAGE = (10, 38)
_DARK_FLOOR = 4
# Parties on the floor whose camera fails set off once it is back.
_DARK_FLOOR_SETS_OFF = (40, 50)


def day_plan(seed: int, start: datetime, rng: random.Random | None = None) -> DayPlan:
    """A party for every room, and a lock and a floor camera that drop out."""
    rng = random.Random(seed) if rng is None else rng
    journeys = [(journey, window) for journey, count, window in _MIX
                for _ in range(count)]
    visits = []
    for number, (room, (journey, window)) in enumerate(
            zip(rng.sample(hotel.ROOMS, len(hotel.ROOMS)),
                rng.sample(journeys, len(journeys)), strict=True)):
        if hotel.floor(room) == _DARK_FLOOR:
            window = _DARK_FLOOR_SETS_OFF
        visits.append(Visit(
            room=room,
            party_size=rng.choice([1, 2, 2, 3]),
            has_vehicle=journey is load_car_and_return or rng.random() < 0.5,
            journey=journey,
            check_in_at=number * _CHECK_IN_EVERY,
            journey_at=timedelta(seconds=rng.randint(window[0] * 60, window[1] * 60)),
        ))
    # A desk departure sends nothing through its own lock while that is dead.
    locked = next(v.room for v in visits if v.journey is checkout_at_desk)
    return DayPlan(visits, _outages(start, locked))


def _outages(start: datetime, locked_room: str) -> list[Step]:
    camera = {"payload": {"camera_id": f"cam-floor-{_DARK_FLOOR}"}}
    rows = [(minutes, f"lock.{state}", locked_room, {})
            for minutes, state in zip(_LOCK_OUTAGE, ("offline", "online"))]
    rows += [(minutes, f"camera.{state}", None, camera)
             for minutes, state in zip(_CAMERA_OUTAGE, ("offline", "online"))]
    steps = [step for minutes, event_type, room, fields in rows
             for step in _scripted(f"outage-{event_type}", room, start,
                                   [(minutes, event_type, fields)])]
    return sorted(steps, key=lambda step: step[0])
