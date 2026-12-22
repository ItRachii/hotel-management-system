import logging
from concurrent.futures import ThreadPoolExecutor

import pytest
from helpers import cam, checked_in
from scenarios import full_day_scenario

from app.bus import Bus
from app.engine import color, new_hotel_state


@pytest.fixture
def bus(store):
    return Bus(store)


def test_publish_applies_and_notifies(bus):
    seen = []
    bus.subscribe(lambda e, fx: seen.append((e.type, [f.kind for f in fx])))
    for e in checked_in("302", 2):
        bus.publish(e)
    effects = bus.publish(cam("left_room", "302", people=2, with_luggage=True))
    assert seen[-1] == ("camera.left_room", ["heads_up"])
    assert [f.kind for f in effects] == ["heads_up"]


def test_duplicate_publish_changes_nothing(bus):                 # Review Focus 1
    for e in checked_in("302", 2):
        bus.publish(e)
    e = cam("left_room", "302", people=1, with_luggage=False)
    bus.publish(e)
    seen = []
    bus.subscribe(lambda *a: seen.append(a))
    assert bus.publish(e) == [] and seen == []
    assert bus.state.rooms["302"].people_in_room == 1


def test_replay_equals_live_state(store):                        # Review Focus 5
    live = Bus(store)
    for e in full_day_scenario():
        live.publish(e)
    fresh = Bus(store)
    fresh.replay()
    assert fresh.state.rooms == live.state.rooms
    assert [color(fresh.state.rooms[r]) for r in ("101", "103", "302", "404")] == [
        "blue", "grey", "green", "blue"]


def test_replay_starts_afresh_and_notifies_nobody(bus):
    for e in full_day_scenario():
        bus.publish(e)
    seen = []
    bus.subscribe(lambda *a: seen.append(a))
    bus.replay()
    once = bus.state
    bus.replay()
    assert bus.state == once and seen == []


def test_replay_of_an_empty_log_is_a_new_hotel(bus):
    bus.replay()
    assert bus.state == new_hotel_state()


def test_raising_subscriber_neither_stops_others_nor_undoes_the_event(bus, store, caplog):
    def broken(event, effects):
        raise RuntimeError("socket closed")

    seen = []
    bus.subscribe(broken)
    bus.subscribe(lambda e, fx: seen.append(e.id))
    events = checked_in("302", 2)
    with caplog.at_level(logging.ERROR, logger="app.bus"):
        for e in events:
            bus.publish(e)
    assert seen == [e.id for e in events]
    assert [e.id for e in store.all()] == [e.id for e in events]
    assert bus.state.rooms["302"].booking == "checked_in"
    assert len(caplog.records) == 2 and caplog.records[0].exc_info


def test_unsubscribe_removes_only_that_subscription(bus):
    seen = []
    record = lambda e, fx: seen.append(e.id)
    stop = bus.subscribe(record)
    bus.subscribe(record)
    stop()
    stop()
    bus.publish(checked_in("302", 2)[0])
    assert len(seen) == 1


def test_concurrent_publishes_apply_in_stored_order(bus, store):
    applied = []
    bus.subscribe(lambda e, fx: applied.append(e.id))
    events = [cam("zone_seen", "302") for _ in range(200)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(bus.publish, events))
    assert applied == [e.id for e in store.all()] and len(applied) == 200
