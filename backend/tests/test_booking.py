from datetime import UTC, datetime, timedelta, timezone

import pytest

from app.booking import BookingError
from helpers import T


def test_lifecycle_publishes_events(svc, published):
    b = svc.create("302", 2, T(14), T(11, day=24))
    svc.check_in(b.id, T(14)); svc.check_out(b.id, T(8, day=24), via="desk")
    assert [e.type for e in published] == [
        "booking.created", "booking.checked_in", "booking.checked_out"]
    assert published[-1].payload["via"] == "desk"
    assert all(e.room == "302" and e.party_id == b.party_id for e in published)


def test_cannot_check_in_to_occupied_room(svc):
    a = svc.create("302", 2, T(14), T(11, day=24)); svc.check_in(a.id, T(14))
    b = svc.create("302", 1, T(15), T(11, day=24))
    with pytest.raises(BookingError): svc.check_in(b.id, T(15))


def test_cannot_check_out_twice(svc):
    a = svc.create("302", 2, T(14), T(11, day=24)); svc.check_in(a.id, T(14))
    svc.check_out(a.id, T(9, day=24), via="desk")
    with pytest.raises(BookingError): svc.check_out(a.id, T(9, day=24), via="desk")


def test_events_carry_what_the_state_engine_reads(svc, published):
    b = svc.create("302", 2, T(14), T(11, day=24), now=T(9))
    svc.check_in(b.id, T(15)); svc.check_out(b.id, T(8, day=24), via="desk")

    assert [e.time for e in published] == [T(9), T(15), T(8, day=24)]
    assert all(e.source == "booking" and e.booking_id == b.id for e in published)
    assert len({e.id for e in published}) == 3
    for event in published[:2]:
        assert event.payload == {
            "party_size": 2, "expected_checkout": "2026-12-24T11:00:00+00:00"}


def test_create_without_now_stamps_the_current_time(svc, published):
    before = datetime.now(UTC)
    svc.create("302", 2, T(14), T(11, day=24))
    assert before <= published[0].time <= datetime.now(UTC)


def test_stored_times_come_back_as_utc(svc, published):
    india = timezone(timedelta(hours=5, minutes=30))
    b = svc.create("302", 2, T(14).astimezone(india), T(11, day=24).astimezone(india),
                   flight_time=T(15, day=24).astimezone(india), has_vehicle=True)

    stored = svc.get(b.id)
    assert stored == b
    assert (stored.expected_arrival, stored.expected_checkout, stored.flight_time) == (
        T(14), T(11, day=24), T(15, day=24))
    assert stored.expected_arrival.utcoffset() == timedelta(0)
    assert stored.has_vehicle is True
    assert published[0].payload["expected_checkout"] == "2026-12-24T11:00:00+00:00"


def test_current_for_room_prefers_the_guests_in_the_room(svc):
    assert svc.current_for_room("302") is None
    later = svc.create("302", 1, T(14, day=24), T(11, day=26))
    sooner = svc.create("302", 2, T(14), T(11, day=24))
    assert svc.current_for_room("302") == sooner

    checked_in = svc.check_in(later.id, T(10))
    assert checked_in.status == "checked_in"
    assert svc.current_for_room("302") == checked_in

    assert svc.check_out(later.id, T(12), via="desk").status == "checked_out"
    assert svc.current_for_room("302") == sooner


def test_checked_out_booking_cannot_check_in_again(svc, published):
    b = svc.create("302", 2, T(14), T(11, day=24))
    svc.check_in(b.id, T(14)); svc.check_out(b.id, T(9, day=24), via="desk")
    with pytest.raises(BookingError): svc.check_in(b.id, T(10, day=24))
    assert len(published) == 3


def test_unchecked_in_booking_cannot_check_out(svc, published):
    b = svc.create("302", 2, T(14), T(11, day=24))
    with pytest.raises(BookingError): svc.check_out(b.id, T(9, day=24), via="desk")
    assert len(published) == 1


def test_unknown_id_is_rejected(svc):
    for call in (lambda: svc.get("nope"),
                 lambda: svc.check_in("nope", T(14)),
                 lambda: svc.check_out("nope", T(14), via="desk")):
        with pytest.raises(BookingError): call()


def test_invalid_input_is_rejected(svc, published):
    naive = datetime(2026, 12, 22, 14)
    arrive, leave = T(14), T(11, day=24)
    for args, extra in (
        (("302", 0, arrive, leave), {}),
        (("601", 2, arrive, leave), {}),
        (("302", 2, arrive, arrive), {}),
        (("302", 2, leave, arrive), {}),
        (("302", 2, naive, leave), {}),
        (("302", 2, arrive, naive), {}),
        (("302", 2, arrive, leave), {"flight_time": naive}),
        (("302", 2, arrive, leave), {"now": naive}),
    ):
        with pytest.raises(BookingError): svc.create(*args, **extra)
    assert published == []
    assert svc.current_for_room("302") is None

    b = svc.create("302", 2, arrive, leave)
    with pytest.raises(BookingError): svc.check_in(b.id, naive)
    svc.check_in(b.id, arrive)
    with pytest.raises(BookingError): svc.check_out(b.id, naive, via="desk")
    assert svc.get(b.id).status == "checked_in"
    assert len(published) == 2


def test_check_out_refuses_an_unknown_route_out(svc, published):
    b = svc.create("302", 2, T(14), T(11, day=24)); svc.check_in(b.id, T(14))
    for via in ("", "camera", "Desk"):
        with pytest.raises(BookingError): svc.check_out(b.id, T(9, day=24), via=via)
    assert svc.get(b.id).status == "checked_in" and len(published) == 2
    svc.check_out(b.id, T(9, day=24), via="phone")
    assert published[-1].payload == {"via": "phone"}
