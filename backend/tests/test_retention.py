from datetime import timedelta

import pytest
from helpers import T, booking_out, cam, cam_status, checked_in, desk, hk, lock
from scenarios import early_departure, load
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError

from app.bus import Bus
from app.engine import color
from app.retention import purge_movement

# Every stay below that checks out on the 10th is due for purging by now.
NOW = T(9, day=18)


def stay(room="302"):
    return early_departure(room, checkout_at=T(8, day=10), expected=T(11, day=10))


def colors(store):
    bus = Bus(store)
    bus.replay()
    return {room: color(state) for room, state in bus.state.rooms.items()}


def camera_types(store):
    return [e.type for e in store.all() if e.type.startswith("camera.")]


def test_purge_keeps_summary_and_room_events_only(store):
    load(store, stay())
    assert purge_movement(store, now=NOW, retention_days=7) == 3
    types = {e.type for e in store.for_room("302")}
    assert not any(t.startswith("camera.") for t in types) and "booking.checked_out" in types
    row = store.departure_summaries()[0]
    assert row.room_type == "standard" and row.departed_offset_min < 0
    for name in ("booking_id", "party_id", "room"):
        assert not hasattr(row, name)


def test_summary_values(store):
    load(store, stay("303"))
    purge_movement(store, now=NOW, retention_days=7)
    [row] = store.departure_summaries()
    values = row._asdict()
    del values["id"]
    assert values == {
        "room_type": "deluxe", "weekday": T(8, day=10).weekday(),
        "party_size": 2, "likely_offset_min": -210, "departed_offset_min": -200}


def test_offsets_round_down_and_vehicle_counts_as_leaving(store):
    late = T(12, day=10) + timedelta(seconds=30)
    early = T(12, day=10) - timedelta(seconds=30)
    events = checked_in("302", 2, at=T(8, day=9))
    for e in events:
        e.payload["expected_checkout"] = T(12, day=10).isoformat()
    load(store, [*events,
                 cam("left_room", "302", at=early, people=2, with_luggage=True),
                 cam("vehicle_left", "302", at=late),
                 booking_out("302", at=late)])
    purge_movement(store, now=NOW, retention_days=7)
    [row] = store.departure_summaries()
    assert (row.likely_offset_min, row.departed_offset_min) == (-1, 0)


def test_offsets_are_null_without_luggage_or_a_departure(store):
    load(store, [*checked_in("302", 2, at=T(8, day=9)),
                 cam("left_room", "302", at=T(9, day=9), people=2, with_luggage=False),
                 booking_out("302", at=T(8, day=10))])
    assert purge_movement(store, now=NOW, retention_days=7) == 1
    [row] = store.departure_summaries()
    assert (row.likely_offset_min, row.departed_offset_min) == (None, None)


def test_purge_leaves_recent_stays_alone(store):
    load(store, stay())
    assert purge_movement(store, now=T(9, day=12), retention_days=7) == 0
    assert store.departure_summaries() == [] and len(camera_types(store)) == 3


def test_a_stay_is_summarised_once(store):
    load(store, stay())
    purge_movement(store, now=NOW, retention_days=7)
    assert purge_movement(store, now=NOW, retention_days=7) == 0
    assert len(store.departure_summaries()) == 1


def test_desk_only_checkout_gets_no_summary(store):
    load(store, [*checked_in("302", 2), booking_out("302", at=T(8, day=10))])
    assert purge_movement(store, now=NOW, retention_days=7) == 0
    assert store.departure_summaries() == []


def test_only_the_departed_partys_camera_events_go(store):
    load(store, [*stay(), *checked_in("404", 1), cam("zone_seen", "404"),
                 cam_status("offline", "cam-floor-3")])
    purge_movement(store, now=NOW, retention_days=7)
    assert camera_types(store) == ["camera.zone_seen", "camera.offline"]


def test_movement_is_deleted_even_if_the_stay_cannot_be_summarised(store):
    load(store, [cam("zone_seen", "302"), booking_out("302", at=T(8, day=10))])
    assert purge_movement(store, now=NOW, retention_days=7) == 1
    assert store.departure_summaries() == []


def test_summary_deletion_and_marker_happen_together(store, engine):
    load(store, stay())
    with engine.begin() as connection:
        connection.execute(text(
            "CREATE TRIGGER keep BEFORE UPDATE ON events "
            "BEGIN SELECT RAISE(ABORT, 'no'); END"))
    with pytest.raises(IntegrityError):
        purge_movement(store, now=NOW, retention_days=7)
    assert store.departure_summaries() == [] and len(camera_types(store)) == 3
    assert store.all()[-1].payload == {"via": "desk"}


def two_day_stay(*sightings):
    """A pair due out at 11:00 on the 10th and checked out at the desk at 09:00."""
    events = checked_in("302", 2, at=T(8, day=9))
    for e in events:
        e.payload["expected_checkout"] = T(11, day=10).isoformat()
    return [*events, *sightings, booking_out("302", at=T(9, day=10))]


def trip(hour, day, *, luggage):
    """Out of the room and then out of the building."""
    at = T(hour, day=day)
    return [cam("left_room", "302", at=at, people=2, with_luggage=luggage),
            cam("left_building", "302", at=at, with_luggage=luggage)]


def offsets(store, events):
    load(store, events)
    purge_movement(store, now=NOW, retention_days=7)
    [row] = store.departure_summaries()
    return row.likely_offset_min, row.departed_offset_min


@pytest.mark.parametrize("back", [
    lock("guest_opened", "302"), cam("entered_room", "302", people=2),
], ids=["card", "camera"])
@pytest.mark.parametrize("luggage", [False, True], ids=["dinner", "loaded_the_car"])
def test_offsets_describe_the_final_departure(store, back, luggage):
    events = two_day_stay(*trip(19, 9, luggage=luggage), back, *trip(7, 10, luggage=True))
    assert offsets(store, events) == (-240, -240)


def test_a_doubtful_sighting_is_not_a_return(store):
    events = two_day_stay(
        *trip(7, 10, luggage=True),
        cam("entered_room", "302", at=T(8, day=10), confidence=0.4, people=2))
    assert offsets(store, events) == (-240, -240)


def test_no_departure_offsets_without_luggage(store):
    events = two_day_stay(*trip(19, 9, luggage=False), *trip(7, 10, luggage=False))
    assert offsets(store, events) == (None, None)


def test_a_departure_before_the_guest_came_back_is_not_kept(store):
    events = two_day_stay(*trip(19, 9, luggage=True), lock("guest_opened", "302"),
                          *trip(7, 10, luggage=False))
    assert offsets(store, events) == (None, None)


def before_checkout(room, *between, after=()):
    """An early departure with events between the sighting and the checkout."""
    *seen, out = stay(room)
    return [*seen, *between, out, *after]


def test_replay_after_a_purge_gives_the_same_colours(store):
    load(store, [
        # Cleaned and passed before the checkout was confirmed.
        *before_checkout("101", hk("cleaning.started", "101"), hk("photo.passed", "101")),
        # Cleaning still under way at checkout, passed afterwards.
        *before_checkout("102", hk("cleaning.started", "102"),
                         after=[hk("photo.passed", "102")]),
        # Cleaned, then the guest was seen coming back.
        *before_checkout("103", hk("cleaning.started", "103"), hk("photo.passed", "103"),
                         cam("entered_room", "103", people=2)),
        # Never cleaned.
        *before_checkout("104"),
        *before_checkout("201", hk("cleaning.started", "201"),
                         desk("still_staying", "201")),
        *checked_in("302", 2), *checked_in("404", 1), lock("offline", "501"),
    ])
    before = colors(store)
    assert [before[r] for r in ("101", "102", "103", "104", "201", "302", "501")] == [
        "green", "green", "yellow", "yellow", "yellow", "blue", "grey"]
    purge_movement(store, now=NOW, retention_days=7)
    assert camera_types(store) == []
    assert colors(store) == before
    purge_movement(store, now=NOW, retention_days=7)
    assert colors(store) == before


def test_low_confidence_sightings_are_deleted_but_not_counted(store):
    events = stay()
    doubts = [
        cam("left_room", "302", at=T(1, day=10), confidence=0.4, people=2,
            with_luggage=True),
        cam("left_building", "302", at=T(2, day=10), confidence=0.4, with_luggage=True)]
    load(store, [*events[:2], *doubts, *events[2:]])
    assert purge_movement(store, now=NOW, retention_days=7) == 5
    [row] = store.departure_summaries()
    assert (row.likely_offset_min, row.departed_offset_min) == (-210, -200)
    assert camera_types(store) == []


def test_late_camera_events_go_without_a_second_row(store):
    load(store, before_checkout("101", hk("cleaning.started", "101"),
                                hk("photo.passed", "101")))
    purge_movement(store, now=NOW, retention_days=7)
    before = store.departure_summaries()
    load(store, [cam("left_building", "101", at=T(9, day=10), with_luggage=True)])
    assert purge_movement(store, now=NOW, retention_days=7) == 1
    assert store.departure_summaries() == before and len(before) == 1
    assert camera_types(store) == [] and colors(store)["101"] == "green"


def test_a_repeated_checkout_event_adds_no_row(store):
    load(store, [*stay(), booking_out("302", at=T(8, day=10))])
    purge_movement(store, now=NOW, retention_days=7)
    assert len(store.departure_summaries()) == 1


def test_summary_ids_do_not_reveal_the_order_of_stays(store, engine):
    load(store, [*stay("101"), *stay("102")])
    purge_movement(store, now=NOW, retention_days=7)
    ids = {row.id for row in store.departure_summaries()}
    assert len(ids) == 2 and all(len(i) == 32 and int(i, 16) >= 0 for i in ids)
    # SQLite's hidden rowid would number the rows in insertion order.
    with engine.connect() as connection, pytest.raises(OperationalError):
        connection.execute(text("SELECT rowid FROM departure_summary"))
