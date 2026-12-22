import pytest
from helpers import booking_out, cam, checked_in, ev, lock, play, play_on

from app.engine import color


def kinds(effects):
    return [f.kind for f in effects]


def test_early_departure_two_steps():
    s, fx = play(*checked_in("302", 2),
                 cam("left_room", "302", people=2, with_luggage=True))
    assert s.rooms["302"].departure == "likely" and color(s.rooms["302"]) == "blue"
    assert kinds(fx) == ["heads_up"]
    s, fx = play_on(s, cam("left_building", "302", with_luggage=True))
    assert color(s.rooms["302"]) == "yellow"
    assert kinds(fx) == ["release_cleaning", "prompt_confirm"]
    assert s.rooms["302"].checkout_confirmed is False
    assert s.transitions[-1].from_color == "blue" and s.transitions[-1].to_color == "yellow"


def test_out_without_luggage_stays_blue():
    s, fx = play(*checked_in("302", 2), cam("left_room", "302", people=2, with_luggage=False),
                 cam("left_building", "302", with_luggage=False))
    assert color(s.rooms["302"]) == "blue" and s.rooms["302"].departure == "none"
    assert s.rooms["302"].party_location == "out_of_building" and fx == []


def test_partial_party_leaving_with_luggage_is_not_likely():
    s, _ = play(*checked_in("302", 2), cam("left_room", "302", people=1, with_luggage=True))
    assert s.rooms["302"].departure == "none" and s.rooms["302"].people_in_room == 1


def test_guest_card_restores_blue_and_withdraws():
    s, _ = play(*checked_in("302", 2), cam("left_room", "302", people=2, with_luggage=True),
                cam("left_building", "302", with_luggage=True))
    s, fx = play_on(s, lock("guest_opened", "302"))
    assert color(s.rooms["302"]) == "blue" and kinds(fx) == ["withdraw_cleaning"]
    assert s.rooms["302"].people_in_room >= 1


def test_count_never_negative_and_card_recovers():
    s, _ = play(*checked_in("302", 2), cam("left_room", "302", people=2, with_luggage=False),
                cam("left_room", "302", people=1, with_luggage=False))
    assert s.rooms["302"].people_in_room == 0
    s, _ = play_on(s, lock("guest_opened", "302"))
    assert s.rooms["302"].party_location == "in_room"


def test_camera_event_ignored_when_low_confidence_wrong_party_or_no_booking():
    s, fx = play(*checked_in("302", 2),
                 cam("left_room", "302", people=2, with_luggage=True, confidence=0.4),
                 cam("left_room", "302", people=2, with_luggage=True, party_id="someone-else"),
                 cam("left_room", "101", people=1, with_luggage=True))
    assert s.rooms["302"].people_in_room == 2 and fx == []
    assert color(s.rooms["101"]) == "green"


def test_desk_checkout_goes_yellow_confirmed():
    s, fx = play(*checked_in("302", 2), booking_out("302", via="desk"))
    assert color(s.rooms["302"]) == "yellow" and s.rooms["302"].checkout_confirmed
    assert kinds(fx) == ["release_cleaning"]


@pytest.mark.parametrize("bad", [
    cam("left_room", "302", with_luggage=True),
    cam("left_room", "302", people="two", with_luggage=True),
    cam("left_room", "302", people=True, with_luggage=True),
    cam("left_room", "302", people=-1, with_luggage=True),
    cam("left_room", "302", people=2),
    cam("left_room", "302", people=2, with_luggage="yes"),
    cam("entered_room", "302"),
    ev("bad-checkin", source="booking", type="booking.checked_in", payload={}),
    ev("bad-type", source="system", type="cleaning.started"),
    ev("no-room", source="desk", type="desk.still_staying", room=None),
], ids=lambda e: f"{e.type}-{e.payload}")
def test_malformed_or_unhandled_event_changes_nothing(bad):
    # One person out with a bag, so that a wrongly applied event would show.
    start = [*checked_in("302", 2), cam("left_room", "302", people=1, with_luggage=True)]
    before, _ = play(*start)
    after, _ = play(*start)
    after, fx = play_on(after, bad)
    assert after == before and fx == []


def test_luggage_from_an_earlier_exit_counts_when_the_room_empties():
    s, fx = play(*checked_in("302", 2), cam("left_room", "302", people=1, with_luggage=True),
                 cam("left_room", "302", people=1, with_luggage=False))
    assert s.rooms["302"].departure == "likely" and kinds(fx) == ["heads_up"]


def test_entering_is_capped_and_sighting_brings_party_back_into_hotel():
    s, _ = play(*checked_in("302", 2), cam("left_room", "302", people=1, with_luggage=False),
                cam("entered_room", "302", people=5))
    assert s.rooms["302"].people_in_room == 2
    s, _ = play_on(s, cam("vehicle_left", "302"))
    assert s.rooms["302"].party_location == "out_of_building"
    s, _ = play_on(s, cam("zone_seen", "302"))
    assert s.rooms["302"].party_location == "in_hotel"
    s, _ = play_on(s, cam("vehicle_left", "302"), cam("returned_building", "302"))
    assert s.rooms["302"].party_location == "in_hotel"


def test_still_staying_resets_without_inventing_people():
    s, _ = play(*checked_in("302", 2), cam("left_room", "302", people=2, with_luggage=True),
                cam("left_building", "302", with_luggage=True))
    s, fx = play_on(s, ev("stay", source="desk", type="desk.still_staying"))
    room = s.rooms["302"]
    assert (room.departure, room.departed_at, room.luggage_out) == ("none", None, False)
    assert room.people_in_room == 0 and kinds(fx) == ["withdraw_cleaning"]


def test_checkout_after_camera_departure_releases_only_once():
    s, fx = play(*checked_in("302", 2), cam("left_room", "302", people=2, with_luggage=True),
                 cam("left_building", "302"))
    departed_at = s.rooms["302"].departed_at
    assert departed_at == fx[-1].time
    s, fx = play_on(s, booking_out("302", via="self"))
    assert fx == [] and s.rooms["302"].departed_at == departed_at
    s, fx = play_on(s, lock("guest_opened", "302"))
    assert fx == [] and color(s.rooms["302"]) == "yellow"


def test_transition_records_the_triggering_event():
    out = booking_out("302", via="desk")
    s, fx = play(*checked_in("302", 2), out)
    last = s.transitions[-1]
    assert (last.time, last.room, last.event_id) == (out.time, "302", out.id)
    assert fx[0].time == out.time and fx[0].room == "302"


def test_reservation_does_not_disturb_the_current_guest():
    s, _ = play(*checked_in("302", 2))
    created, _checked = checked_in("302", 4)
    s2, fx = play_on(s, created)
    assert s2.rooms["302"].party_size == 2 and fx == []


def test_later_sighting_does_not_turn_a_departed_room_back_to_likely():
    s, _ = play(*checked_in("302", 2), cam("left_room", "302", people=2, with_luggage=True),
                cam("left_building", "302"))
    s, fx = play_on(s, cam("left_room", "302", people=1, with_luggage=False))
    assert s.rooms["302"].departure == "departed" and color(s.rooms["302"]) == "yellow"
    assert fx == []


def test_next_guest_does_not_inherit_the_previous_departure_time():
    s, _ = play(*checked_in("302", 2), booking_out("302"))
    s, _ = play_on(s, *checked_in("302", 1))
    assert s.rooms["302"].departed_at is None and color(s.rooms["302"]) == "blue"


def test_vehicle_leaving_after_departure_changes_nothing():
    s, _ = play(*checked_in("302", 2), cam("left_room", "302", people=2, with_luggage=True),
                cam("left_building", "302"))
    departed_at = s.rooms["302"].departed_at
    s, fx = play_on(s, cam("vehicle_left", "302"), cam("left_building", "302"))
    assert s.rooms["302"].party_location == "departed" and fx == []
    assert s.rooms["302"].departed_at == departed_at


@pytest.mark.parametrize("gone", [False, True], ids=["likely", "departed"])
def test_guest_seen_re_entering_cancels_an_unconfirmed_departure(gone):
    s, _ = play(*checked_in("302", 2), cam("left_room", "302", people=2, with_luggage=True))
    if gone:
        s, _ = play_on(s, cam("left_building", "302"))
    s, fx = play_on(s, cam("entered_room", "302", people=1))
    room = s.rooms["302"]
    assert (room.departure, room.departed_at, room.luggage_out) == ("none", None, False)
    assert (room.party_location, room.people_in_room) == ("in_room", 1)
    assert color(room) == "blue" and kinds(fx) == ["withdraw_cleaning"]
    # The other guest leaving the building must not release the room again.
    s, fx = play_on(s, cam("left_building", "302"))
    assert color(s.rooms["302"]) == "blue" and fx == []


def test_entry_after_a_confirmed_checkout_is_ignored():
    s, _ = play(*checked_in("302", 2), booking_out("302"))
    s, fx = play_on(s, cam("entered_room", "302", people=1))
    assert s.rooms["302"].departure == "departed" and s.rooms["302"].people_in_room == 2
    assert fx == []


def test_still_staying_withdraws_only_what_a_departure_raised():
    s, fx = play(*checked_in("302", 2),
                 ev("stay-1", source="desk", type="desk.still_staying"))
    assert fx == []
    s, fx = play_on(s, cam("left_room", "302", people=2, with_luggage=True),
                    ev("stay-2", source="desk", type="desk.still_staying"))
    assert kinds(fx) == ["heads_up", "withdraw_cleaning"]
    s, _ = play_on(s, booking_out("302"))
    s, fx = play_on(s, ev("stay-3", source="desk", type="desk.still_staying"))
    assert s.rooms["302"].departure == "departed" and fx == []


def test_sighting_on_a_departed_room_does_not_move_the_party_back():
    s, _ = play(*checked_in("302", 2), cam("left_room", "302", people=2, with_luggage=True),
                cam("left_building", "302"))
    s, _ = play_on(s, cam("left_room", "302", people=1, with_luggage=False))
    assert s.rooms["302"].party_location == "departed"


def test_checkout_for_another_booking_is_ignored():
    start = checked_in("302", 2)
    before, _ = play(*start)
    after, _ = play(*start)
    after, fx = play_on(after, booking_out("302").model_copy(update={"booking_id": "old"}))
    assert after == before and fx == []


def test_whole_party_back_in_the_room_forgets_the_luggage():
    # One guest carries a bag to the car and comes back; later both just go out.
    s, fx = play(*checked_in("302", 2), cam("left_room", "302", people=1, with_luggage=True),
                 cam("entered_room", "302", people=1),
                 cam("left_room", "302", people=2, with_luggage=False))
    assert s.rooms["302"].departure == "none" and fx == []


def test_luggage_is_remembered_while_someone_is_still_out():
    s, fx = play(*checked_in("302", 3), cam("left_room", "302", people=2, with_luggage=True),
                 cam("entered_room", "302", people=1),
                 cam("left_room", "302", people=2, with_luggage=False))
    assert s.rooms["302"].departure == "likely" and kinds(fx) == ["heads_up"]


def test_camera_event_at_the_confidence_threshold_is_applied():
    s, _ = play(*checked_in("302", 2),
                cam("left_room", "302", people=2, with_luggage=False, confidence=0.5))
    assert s.rooms["302"].people_in_room == 0


def test_guest_card_on_a_vacant_room_changes_nothing():
    before, _ = play()
    after, fx = play(lock("guest_opened", "302"))
    assert after == before and fx == []
