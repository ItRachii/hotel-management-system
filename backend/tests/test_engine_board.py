from datetime import timedelta

import pytest
from helpers import (T, booking_out, cam, cam_status, checked_in, desk, ev, hk, lock,
                     play, play_on)

from app.config import settings
from app.engine import color, countdown_target, markers, new_hotel_state


def gone(room="302"):
    """A checked-in pair seen leaving the building with their bags."""
    return [*checked_in(room, 2), cam("left_room", room, people=2, with_luggage=True),
            cam("left_building", room, with_luggage=True)]


def test_green_needs_confirmation_and_photo_in_either_order():
    base = [*gone(), hk("cleaning.started", "302")]
    s, _ = play(*base, hk("photo.passed", "302"))
    assert color(s.rooms["302"]) == "yellow"
    assert "awaiting_confirmation" in markers(s.rooms["302"])
    s, _ = play_on(s, booking_out("302", via="desk_confirm"))
    assert color(s.rooms["302"]) == "green" and s.rooms["302"].booking == "vacant"
    s2, _ = play(*base, booking_out("302", via="desk_confirm"), hk("photo.passed", "302"))
    assert color(s2.rooms["302"]) == "green"


def test_failed_photo_keeps_yellow():
    s, _ = play(*checked_in("302", 2), booking_out("302", via="desk"),
                hk("cleaning.started", "302"), hk("photo.failed", "302"))
    assert color(s.rooms["302"]) == "yellow"


def test_guest_returns_after_cleaning_started():          # Review Focus 4
    s, fx = play(*gone(), hk("cleaning.started", "302"), lock("guest_opened", "302"))
    assert color(s.rooms["302"]) == "blue" and s.rooms["302"].cleaning == "dirty"
    assert fx[-1].kind == "withdraw_cleaning"


def test_still_staying_returns_to_blue():
    s, fx = play(*gone(), desk("still_staying", "302"))
    assert color(s.rooms["302"]) == "blue" and fx[-1].kind == "withdraw_cleaning"


def test_lock_offline_is_grey_and_recovers():
    s, _ = play(*checked_in("302", 2), lock("offline", "302"))
    assert color(s.rooms["302"]) == "grey"
    s, _ = play_on(s, lock("online", "302"))
    assert color(s.rooms["302"]) == "blue"


def test_camera_offline_marks_only_its_floor_and_keeps_colour():
    s, _ = play(*checked_in("302", 2), cam_status("offline", "cam-floor-3"))
    assert "locks_only" in markers(s.rooms["302"]) and color(s.rooms["302"]) == "blue"
    assert "locks_only" not in markers(s.rooms["201"])


def test_away_marker_and_countdown():
    s, _ = play(*checked_in("302", 2), cam("left_room", "302", people=2, with_luggage=False))
    assert markers(s.rooms["302"]) == ["away"] and countdown_target(s.rooms["302"]) is None
    s, _ = play(*checked_in("302", 2), booking_out("302", via="desk", at=T(8)))
    assert countdown_target(s.rooms["302"]) == T(8) + timedelta(minutes=45)


@pytest.mark.parametrize("event_type, cleaning", [
    ("cleaning.started", "cleaning"),
    ("cleaning.finished", "cleaning"),
    ("photo.failed", "cleaning"),
    ("photo.passed", "cleaned"),
])
def test_housekeeping_event_sets_cleaning_on_a_departed_room(event_type, cleaning):
    s, _ = play(*gone(), hk("cleaning.started", "302"))
    s, fx = play_on(s, hk(event_type, "302"))
    assert s.rooms["302"].cleaning == cleaning and fx == []


@pytest.mark.parametrize("event_type", [
    "cleaning.started", "cleaning.finished", "photo.failed", "photo.passed"])
@pytest.mark.parametrize("start", [
    [],
    checked_in("302", 2),
    [*checked_in("302", 2), cam("left_room", "302", people=2, with_luggage=True)],
], ids=["vacant_ready", "guest_inside", "likely_leaving"])
def test_housekeeping_event_ignored_without_a_departure(start, event_type):
    before, _ = play(*start)
    after, _ = play(*start)
    after, fx = play_on(after, hk(event_type, "302"))
    assert after == before and fx == []


def test_photo_from_before_the_guest_returned_does_not_count():
    s, _ = play(*gone(), hk("cleaning.started", "302"), hk("photo.passed", "302"),
                lock("guest_opened", "302"))
    assert s.rooms["302"].cleaning == "dirty"
    s, _ = play_on(s, booking_out("302"))
    assert color(s.rooms["302"]) == "yellow"


@pytest.mark.parametrize("back", [
    desk("still_staying", "302"),
    cam("entered_room", "302", people=1),
], ids=["still_staying", "entered_room"])
def test_other_ways_back_also_dirty_a_cleaned_room(back):
    s, _ = play(*gone(), hk("cleaning.started", "302"), hk("photo.passed", "302"))
    s, fx = play_on(s, back)
    assert s.rooms["302"].cleaning == "dirty"
    assert [f.kind for f in fx] == ["withdraw_cleaning"]


def test_checkout_leaves_cleaning_unchanged():
    s, _ = play(*gone(), hk("cleaning.started", "302"), booking_out("302"))
    assert s.rooms["302"].cleaning == "cleaning" and color(s.rooms["302"]) == "yellow"


def test_green_room_is_cleared_and_the_change_recorded():
    passed = hk("photo.passed", "302")
    s, _ = play(*gone(), booking_out("302"), hk("cleaning.started", "302"), passed)
    room = s.rooms["302"]
    assert (room.cleaning, room.booking, room.departure) == ("ready", "vacant", "none")
    assert (room.booking_id, room.party_id, room.party_size) == (None, None, 0)
    assert (room.departed_at, room.party_location) == (None, None)
    last = s.transitions[-1]
    assert (last.from_color, last.to_color, last.event_id) == ("yellow", "green", passed.id)


def test_grey_transitions_are_recorded():
    off, on = lock("offline", "302"), lock("online", "302")
    s, _ = play(off, on)
    assert [(t.from_color, t.to_color, t.event_id) for t in s.transitions] == [
        ("green", "grey", off.id), ("grey", "green", on.id)]


def test_camera_back_online_clears_the_marker():
    s, fx = play(cam_status("offline", "cam-floor-3"), cam_status("online", "cam-floor-3"))
    assert all(room.cameras_online for room in s.rooms.values()) and fx == []


@pytest.mark.parametrize("payload", [
    {}, {"camera_id": 3}, {"camera_id": ["cam-floor-3"]}, {"camera_id": "cam-lobby"},
    {"camera_id": "no-such-camera"},
], ids=str)
def test_camera_status_without_covered_rooms_changes_nothing(payload):
    before, _ = play()
    after, fx = play(ev("off", source="camera", type="camera.offline", room=None,
                        payload=payload))
    assert after == before and fx == []


def test_markers_come_in_a_fixed_order():
    s, _ = play(*gone(), cam_status("offline", "cam-floor-3"))
    assert markers(s.rooms["302"]) == ["awaiting_confirmation", "locks_only"]
    s, _ = play(*checked_in("302", 2), cam("left_room", "302", people=2, with_luggage=True),
                cam_status("offline", "cam-floor-3"))
    assert markers(s.rooms["302"]) == ["likely_leaving", "locks_only"]
    s, _ = play(*checked_in("302", 2), cam("left_room", "302", people=2, with_luggage=False),
                cam_status("offline", "cam-floor-3"))
    assert markers(s.rooms["302"]) == ["away", "locks_only"]


def test_countdown_uses_the_current_setting_and_only_while_yellow(monkeypatch):
    s, _ = play(*checked_in("302", 2), booking_out("302", at=T(8)))
    monkeypatch.setattr(settings, "TURNAROUND_MINUTES", 30)
    assert countdown_target(s.rooms["302"]) == T(8) + timedelta(minutes=30)
    s, _ = play_on(s, lock("offline", "302"))
    assert countdown_target(s.rooms["302"]) is None


def test_released_room_equals_a_new_one():
    s, _ = play(*gone(), booking_out("302"), hk("cleaning.started", "302"),
                hk("photo.passed", "302"))
    assert s.rooms["302"] == new_hotel_state().rooms["302"]


@pytest.mark.parametrize("event_type", ["cleaning.finished", "photo.failed", "photo.passed"])
def test_cleaning_result_without_a_start_is_ignored(event_type):
    start = gone()
    before, _ = play(*start)
    after, _ = play(*start)
    after, fx = play_on(after, hk(event_type, "302"))
    assert after == before and fx == []


def test_photo_from_an_earlier_cycle_does_not_count():
    s, _ = play(*gone(), hk("cleaning.started", "302"), lock("guest_opened", "302"))
    assert color(s.rooms["302"]) == "blue" and s.rooms["302"].cleaning == "dirty"
    s, _ = play_on(s, cam("left_room", "302", people=2, with_luggage=True),
                   cam("left_building", "302", with_luggage=True), booking_out("302"),
                   hk("photo.passed", "302"))
    assert color(s.rooms["302"]) == "yellow"
    s, _ = play_on(s, hk("cleaning.started", "302"), hk("photo.passed", "302"))
    assert color(s.rooms["302"]) == "green"


@pytest.mark.parametrize("start, checkout", [
    ([], ev("out", source="booking", type="booking.checked_out")),
    ([], booking_out("302")),
    ([*checked_in("302", 2), booking_out("302")], booking_out("302")),
], ids=["vacant_no_booking_id", "vacant", "already_checked_out"])
def test_checkout_of_a_room_not_checked_in_is_ignored(start, checkout):
    before, _ = play(*start)
    after, _ = play(*start)
    after, fx = play_on(after, checkout)
    assert after == before and fx == []
