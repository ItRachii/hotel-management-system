from datetime import datetime, timedelta, timezone

from helpers import T, ev


def test_append_and_read_in_arrival_order(store):
    later = ev("e1", hour=9)
    earlier = ev("e2", hour=8)
    assert store.append(later) and store.append(earlier)
    assert [e.id for e in store.all()] == ["e1", "e2"]  # arrival, not timestamp


def test_duplicate_id_is_ignored(store):
    assert store.append(ev("e1")) is True
    assert store.append(ev("e1")) is False
    assert len(store.all()) == 1


def test_redelivery_keeps_the_first_event_and_later_appends_work(store):
    store.append(ev("e1", room="302"))
    assert store.append(ev("e1", room="101")) is False
    assert store.append(ev("e2")) is True
    assert [(e.id, e.room) for e in store.all()] == [("e1", "302"), ("e2", "302")]


def test_for_room_filters(store):
    store.append(ev("e1", room="302"))
    store.append(ev("e2", room="101"))
    assert [e.id for e in store.for_room("302")] == ["e1"]


def test_for_room_keeps_arrival_order(store):
    store.append(ev("e2", hour=9))
    store.append(ev("e1", hour=8))
    assert [e.id for e in store.for_room("302")] == ["e2", "e1"]


def test_every_field_round_trips(store):
    ist = timezone(timedelta(hours=5, minutes=30))
    event = ev(
        "e1", time=datetime(2026, 12, 22, 13, 30, 0, 123456, tzinfo=ist),
        source="camera", type="camera.zone_seen", room="302", zone="lobby",
        booking_id="b1", party_id="p1", confidence=0.25,
        payload={"count": 2, "ratio": 1.0, "ok": False, "none": None,
                 "nested": {"list": [1, "two", {}]}, "text": "caf\u00e9"},
    )
    store.append(event)
    [read] = store.all()
    assert read == event
    assert read.time.utcoffset() == timedelta(0)
    assert repr(read.payload) == repr(event.payload)  # 1.0 stays a float


def test_optional_fields_round_trip_as_none(store):
    store.append(ev("e1", room=None))
    [read] = store.all()
    assert (read.room, read.zone, read.booking_id, read.party_id) == (None,) * 4
    assert read.payload == {}
    assert read.time == T(8)


def test_create_tables_twice_keeps_events(store):
    store.append(ev("e1"))
    store.create_tables()
    assert [e.id for e in store.all()] == ["e1"]
