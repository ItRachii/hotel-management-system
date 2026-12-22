import json
import time
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from api_helpers import (
    ADAPTER_KEY, JWT_SECRET, PASSWORDS, book_and_check_in, booking_body,
    create_booking, current_booking, live_socket, login, post_event, raw, room, token,
    username, valid_event,
)
from app import api, auth
from app.config import HotelUser, settings
from app.engine import CLEANING_BEFORE_CHECKOUT
from app.events import EVENT_TYPES, Event
from app.main import create_app
from app.store import EventStore
from helpers import cam, cam_status, hk
from scenarios import early_departure, load


def timeline(client, room_number):
    response = client.get(f"/api/rooms/{room_number}/timeline", headers=login("manager"))
    assert response.status_code == 200
    return response.json()


def depart(client, booking):
    """The booked pair walk out of 302 with their bags and leave the building."""
    post_event(client, cam("left_room", "302", people=2, with_luggage=True,
                           party_id=booking["party_id"]))
    post_event(client, cam("left_building", "302", with_luggage=True,
                           party_id=booking["party_id"]))


# --- the tests from the task brief ---

def test_board_starts_all_green(client):
    rooms = client.get("/api/board", headers=login("manager")).json()["rooms"]
    assert len(rooms) == 20 and {r["color"] for r in rooms} == {"green"}


def test_early_departure_flow_over_http(client):
    b = book_and_check_in(client, "302", 2)
    post_event(client, cam("left_room", "302", people=2, with_luggage=True, party_id=b["party_id"]))
    post_event(client, cam("left_building", "302", with_luggage=True, party_id=b["party_id"]))
    r = room(client, "302")
    assert r["color"] == "yellow" and "awaiting_confirmation" in r["markers"]
    assert r["countdown_target_at"] is not None
    assert client.post("/api/rooms/302/confirm-checkout", headers=login("front_desk")).status_code == 200
    post_event(client, hk("cleaning.started", "302")); post_event(client, hk("photo.passed", "302"))
    assert room(client, "302")["color"] == "green"


def test_front_desk_sees_no_party_location_or_timeline(client):
    book_and_check_in(client, "302", 2)
    fd = client.get("/api/board", headers=login("front_desk")).json()["rooms"]
    mg = client.get("/api/board", headers=login("manager")).json()["rooms"]
    assert all("party" not in r for r in fd)
    assert next(r for r in mg if r["room"] == "302")["party"] == {"size": 2, "location": "in_room"}
    assert client.get("/api/rooms/302/timeline", headers=login("front_desk")).status_code == 403


def test_bad_events_are_rejected_not_crashed(client):              # Review Focus 3
    assert post_event(client, raw(type="lock.guest_opened", room="999")).status_code == 422
    assert post_event(client, raw(type="lock.exploded", room="302")).status_code == 422
    assert client.post("/api/events", json=valid_event()).status_code == 401
    assert post_event(client, cam("left_room", "101", people=1, with_luggage=True)).json() == {"stored": True}
    assert room(client, "101")["color"] == "green"


def test_confirm_requires_awaiting_confirmation(client):
    book_and_check_in(client, "302", 2)
    assert client.post("/api/rooms/302/confirm-checkout", headers=login("manager")).status_code == 409


def test_cannot_check_in_to_a_room_that_is_not_green(client):
    book_and_check_in(client, "302", 2)
    client.post(f"/api/bookings/{current_booking(client, '302')}/check-out", headers=login("front_desk"))
    nxt = create_booking(client, "302", 1)
    assert client.post(f"/api/bookings/{nxt['id']}/check-in", headers=login("front_desk")).status_code == 409


def test_future_reservation_does_not_disturb_current_guest(client):
    book_and_check_in(client, "302", 2); create_booking(client, "302", 1)
    r = next(x for x in client.get("/api/board", headers=login("manager")).json()["rooms"] if x["room"] == "302")
    assert r["color"] == "blue" and r["party"]["size"] == 2


def test_timeline_explains_changes(client):
    b = book_and_check_in(client, "302", 2)
    post_event(client, cam("left_room", "302", people=2, with_luggage=True, party_id=b["party_id"]))
    post_event(client, cam("left_building", "302", with_luggage=True, party_id=b["party_id"]))
    top = client.get("/api/rooms/302/timeline", headers=login("manager")).json()[0]
    assert top["from_color"] == "blue" and top["to_color"] == "yellow" and top["summary"]


@pytest.mark.parametrize("role", ["manager", "front_desk"])
def test_websocket_pushes_a_room_update_to_either_role(client, role):
    with live_socket(client, role) as ws:
        book_and_check_in(client, "302", 2)
        msg = ws.receive_json()
    assert msg["type"] == "room" and msg["room"]["room"] == "302"


def test_no_requests_without_login(client):
    assert client.get("/api/board").status_code == 401


# --- logins and tokens ---

@pytest.mark.parametrize("role", ["manager", "front_desk"])
def test_login_returns_a_twelve_hour_token_for_the_role(client, role):
    response = client.post("/api/login", json={
        "username": username(role), "password": PASSWORDS[role]})
    assert response.status_code == 200 and response.json()["role"] == role
    claims = jwt.decode(response.json()["token"], JWT_SECRET, algorithms=["HS256"])
    assert claims["sub"] == username(role) and claims["role"] == role
    assert abs(claims["exp"] - time.time() - 12 * 3600) < 60
    headers = {"Authorization": f"Bearer {response.json()['token']}"}
    assert client.get("/api/board", headers=headers).status_code == 200


def test_unknown_user_and_wrong_password_look_the_same(client):
    wrong = client.post("/api/login", json={
        "username": username("manager"), "password": "nope"})
    unknown = client.post("/api/login", json={
        "username": "nobody", "password": PASSWORDS["manager"]})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


def test_forged_expired_and_incomplete_tokens_are_refused(client):
    later = datetime.now(UTC) + timedelta(hours=1)
    claims = {"sub": "x", "role": "manager", "exp": later}
    for bad in (
        jwt.encode(claims, "another-secret-0123456789abcdef0123456789", "HS256"),
        jwt.encode({**claims, "exp": datetime.now(UTC) - timedelta(seconds=1)}, JWT_SECRET, "HS256"),
        jwt.encode({"sub": "x", "role": "manager"}, JWT_SECRET, "HS256"),
        jwt.encode({**claims, "role": "admin"}, JWT_SECRET, "HS256"),
        "rubbish",
    ):
        response = client.get("/api/board", headers={"Authorization": f"Bearer {bad}"})
        assert response.status_code == 401


def test_an_empty_jwt_secret_does_not_sign_tokens(client, monkeypatch):
    monkeypatch.setattr(settings, "JWT_SECRET", "")
    issued = auth.issue_token("x", "manager")
    with pytest.raises(jwt.InvalidTokenError):
        jwt.decode(issued, options={"verify_signature": True}, key=JWT_SECRET, algorithms=["HS256"])
    assert auth.role_of(issued) == "manager"


@pytest.mark.parametrize("method, path", [
    ("get", "/api/board"), ("get", "/api/rooms/302/timeline"),
    ("post", "/api/bookings"), ("post", "/api/bookings/x/check-in"),
    ("post", "/api/bookings/x/check-out"), ("post", "/api/rooms/302/confirm-checkout"),
    ("post", "/api/rooms/302/still-staying"),
])
def test_every_route_needs_a_login(client, method, path):
    assert getattr(client, method)(path).status_code == 401


# --- event ingress ---

def test_an_empty_adapter_key_never_authenticates(client, monkeypatch):
    monkeypatch.setattr(settings, "ADAPTER_KEY", "")
    for headers in ({}, {"X-Adapter-Key": ""}, {"X-Adapter-Key": ADAPTER_KEY}):
        assert client.post("/api/events", json=valid_event(), headers=headers).status_code == 401


def test_wrong_adapter_key_is_refused_even_for_a_bad_body(client):
    for key in ("wrong", "cl\xe9".encode("latin-1")):
        response = client.post("/api/events", json={}, headers={"X-Adapter-Key": key})
        assert response.status_code == 401


def test_a_redelivered_event_is_not_stored_again(client):         # Review Focus 1
    event = valid_event()
    assert post_event(client, event).json() == {"stored": True}
    assert post_event(client, event).json() == {"stored": False}
    assert len(timeline(client, "302")) == 1


@pytest.mark.parametrize("fields", [
    {"type": "booking.checked_in", "source": "booking", "payload": {"party_size": 2}},
    {"type": "booking.checked_out", "source": "lock"},
    {"type": "desk.still_staying", "source": "desk"},
    {"type": "desk.still_staying", "source": "housekeeping"},
    {"type": "lock.guest_opened", "source": "system"},
    {"type": "lock.guest_opened", "source": "camera"},
    {"type": "cleaning.started", "source": "lock"},
    {"type": "camera.zone_seen", "source": "housekeeping"},
])
def test_adapters_cannot_speak_for_others(client, fields):
    assert post_event(client, raw(**fields)).status_code == 422
    assert client.app.state.store.all() == []


def test_an_event_far_in_the_future_is_rejected(client):
    now = datetime.now(UTC)
    for time_sent in (now + timedelta(hours=25), datetime(9999, 12, 31, 23, 59, tzinfo=UTC)):
        response = post_event(client, raw(time=time_sent.isoformat()))
        assert response.status_code == 422
    assert client.app.state.store.all() == []
    # A source whose clock runs ahead by less than a day is still heard.
    soon = raw(time=(now + timedelta(hours=23)).isoformat())
    assert post_event(client, soon).json() == {"stored": True}


def test_the_purge_marker_cannot_be_submitted(client):
    event = raw(type="cleaning.started", payload={CLEANING_BEFORE_CHECKOUT: "cleaned"})
    assert post_event(client, event).status_code == 422
    assert client.app.state.store.all() == []


@pytest.mark.parametrize("event_type, payload", [
    ("camera.left_room", {"with_luggage": True}),
    ("camera.left_room", {"people": 1}),
    ("camera.left_room", {"people": -1, "with_luggage": True}),
    ("camera.left_room", {"people": True, "with_luggage": True}),
    ("camera.left_room", {"people": "1", "with_luggage": True}),
    ("camera.left_room", {"people": 1, "with_luggage": 1}),
    ("camera.entered_room", {}),
    ("camera.entered_room", {"people": 1.5}),
    ("camera.left_building", {}),
    ("camera.left_building", {"with_luggage": "no"}),
    ("camera.offline", {}),
    ("camera.offline", {"camera_id": "cam-floor-6"}),
    ("camera.online", {"camera_id": 1}),
    ("camera.online", {"camera_id": ["cam-lift"]}),
    ("lock.staff_opened", {}),
    ("lock.staff_opened", {"staff_id": 7}),
])
def test_bad_payloads_are_rejected(client, event_type, payload):
    response = post_event(client, raw(type=event_type, payload=payload))
    assert response.status_code == 422
    assert client.app.state.store.all() == []


@pytest.mark.parametrize("event_type, payload", [
    ("camera.left_room", {"people": 0, "with_luggage": False}),
    ("camera.entered_room", {"people": 0}),
    ("camera.left_building", {"with_luggage": False}),
    *[("camera.online", {"camera_id": camera_id}) for camera_id in (
        "cam-floor-1", "cam-floor-2", "cam-floor-3", "cam-floor-4", "cam-floor-5",
        "cam-lift", "cam-lobby", "cam-entrance", "cam-parking")],
    ("lock.staff_opened", {"staff_id": "s-1"}),
    ("photo.failed", {}),
])
def test_good_payloads_are_stored(client, event_type, payload):
    response = post_event(client, raw(type=event_type, payload=payload))
    assert response.json() == {"stored": True}


def test_validation_errors_do_not_echo_what_was_sent(client):
    response = client.post("/api/login", json={"password": "do-not-repeat-me"})
    assert response.status_code == 422 and "do-not-repeat-me" not in response.text
    # NaN cannot be written back as JSON.
    body = '{"id": "n", "confidence": NaN}'
    response = client.post("/api/events", content=body, headers={
        "X-Adapter-Key": ADAPTER_KEY, "Content-Type": "application/json"})
    assert response.status_code == 422


# --- who is told where a party is ---

PARTY_MARKERS = {"away", "likely_leaving"}


def step_out(client, booking, number, *, with_luggage):
    """The whole booked pair leave the room."""
    post_event(client, cam("left_room", number, people=2, with_luggage=with_luggage,
                           party_id=booking["party_id"]))


def test_front_desk_board_never_says_where_a_party_is(client):
    step_out(client, book_and_check_in(client, "302", 2), "302", with_luggage=False)
    step_out(client, book_and_check_in(client, "303", 2), "303", with_luggage=True)
    post_event(client, cam_status("offline", "cam-floor-3"))

    def markers_by_room(role):
        rooms = client.get("/api/board", headers=login(role)).json()["rooms"]
        return {r["room"]: r["markers"] for r in rooms if r["room"] in ("302", "303")}

    assert markers_by_room("manager") == {
        "302": ["away", "locks_only"], "303": ["likely_leaving", "locks_only"]}
    assert markers_by_room("front_desk") == {
        "302": ["locks_only"], "303": ["locks_only"]}


# --- input that must never reach the database ---

def send(client, path, body, headers):
    """Post the body with every non-ASCII character escaped, lone surrogates too."""
    return client.post(path, content=json.dumps(body),
                       headers={**headers, "Content-Type": "application/json"})


def assert_refused(client, response):
    assert response.status_code == 422, response.text
    assert client.app.state.store.all() == []


ADAPTER = {"X-Adapter-Key": ADAPTER_KEY}
BAD_TEXT = ["\ud800", "a b", "a\n", "", "x" * 129]


@pytest.mark.parametrize("field", ["id", "room", "zone", "booking_id", "party_id", "type"])
@pytest.mark.parametrize("value", BAD_TEXT, ids=["surrogate", "space", "newline", "empty", "long"])
def test_bad_event_ids_are_refused(client, field, value):
    body = raw(**{field: value})
    assert_refused(client, send(client, "/api/events", body, ADAPTER))


@pytest.mark.parametrize("value", BAD_TEXT, ids=["surrogate", "space", "newline", "empty", "long"])
def test_a_bad_staff_id_is_refused(client, value):
    body = raw(type="lock.staff_opened", payload={"staff_id": value})
    assert_refused(client, send(client, "/api/events", body, ADAPTER))


@pytest.mark.parametrize("value", BAD_TEXT, ids=["surrogate", "space", "newline", "empty", "long"])
def test_a_bad_room_on_a_booking_is_refused(client, value):
    body = {**booking_body("302", 2), "room": value}
    assert_refused(client, send(client, "/api/bookings", body, login("manager")))


def test_the_ids_the_sources_use_are_accepted(client):
    for event_id in ("0123456789abcdef0123456789abcdef", "550e8400-e29b-41d4-a716-446655440000",
                     "a1b2c3d4-" + "f" * 32 + "-2026-12-22T08:00:00+00:00-12-lost",
                     "cam-floor-4", "a1b2c3d4-outage-lock.offline-2026-12-22T08:00:00+00:00-0"):
        response = post_event(client, raw(id=event_id, party_id=event_id, booking_id=event_id))
        assert response.json() == {"stored": True}, response.text


@pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity", "1e400"])
def test_a_payload_number_that_is_not_finite_is_refused(client, number):
    body = json.dumps(raw(payload={"readings": [{"value": 0}]})).replace(
        '"value": 0', f'"value": {number}')
    response = client.post("/api/events", content=body, headers={
        **ADAPTER, "Content-Type": "application/json"})
    assert_refused(client, response)


def nested(levels):
    """A payload of this many containers, one inside another."""
    value = 1
    for level in range(levels - 1):
        value = [value] if level % 2 else {"k": value}
    return {"k": value}


def test_a_payload_may_nest_five_deep_and_no_deeper(client):
    assert_refused(client, post_event(client, raw(payload=nested(6))))
    assert post_event(client, raw(payload=nested(5))).json() == {"stored": True}


def test_a_payload_may_be_four_kilobytes_and_no_more(client):
    # '{"k":"..."}' is eight bytes besides the text.
    assert_refused(client, post_event(client, raw(payload={"k": "x" * 4089})))
    assert post_event(client, raw(payload={"k": "x" * 4088})).json() == {"stored": True}


def test_refusals_do_not_repeat_the_value_that_was_refused(client):
    for fields in ({"type": "lock.sent-value"}, {"room": "sent-value"}, {"zone": "sent-value"}):
        response = post_event(client, raw(**fields))
        assert response.status_code == 422 and "sent-value" not in response.text
    for action in ("check-in", "check-out"):
        response = client.post(f"/api/bookings/sent-value/{action}", headers=login("manager"))
        assert response.status_code == 409 and "sent-value" not in response.text
    body = {**booking_body("302", 2), "room": "sent-value"}
    response = client.post("/api/bookings", json=body, headers=login("manager"))
    assert response.status_code == 409 and "sent-value" not in response.text


def test_a_stored_hash_that_cannot_be_decoded_is_a_failed_login(client, monkeypatch):
    for stored in ("rubbish", "scrypt$3$8$1$00$00", "scrypt$1024$8$1$zz$00",
                   f"scrypt${2**62}$8$1$00$" + "00" * 32):
        broken = HotelUser.model_construct(
            username="broken", role="manager", password_scrypt=stored)
        monkeypatch.setattr(settings, "HOTEL_USERS", [broken])
        response = client.post("/api/login", json={"username": "broken", "password": "p"})
        assert response.status_code == 401, stored


# --- bookings and the desk ---

def test_booking_round_trip(client):
    b = book_and_check_in(client, "302", 2)
    assert set(b) == {"id", "room", "party_id", "party_size", "status", "expected_arrival",
                      "expected_checkout", "flight_time", "has_vehicle"}
    assert b["status"] == "checked_in" and b["flight_time"] is None
    assert datetime.fromisoformat(b["expected_arrival"]).utcoffset() == timedelta(0)
    out = client.post(f"/api/bookings/{b['id']}/check-out", headers=login("manager"))
    assert out.status_code == 200 and out.json()["status"] == "checked_out"
    assert client.app.state.store.all()[-1].payload == {"via": "desk"}
    assert room(client, "302")["color"] == "yellow"
    assert "party" not in room(client, "302")


@pytest.mark.parametrize("change", [
    {"expected_arrival": "2026-12-22T14:00:00"},
    {"expected_checkout": "2026-12-24T11:00:00"},
    {"flight_time": "2026-12-24T11:00:00"},
    {"party_size": "two"},
    {"party_size": 10**30},
    {"room": None},
])
def test_malformed_bookings_are_422(client, change):
    body = {**booking_body("302", 2), **change}
    assert client.post("/api/bookings", json=body, headers=login("manager")).status_code == 422


@pytest.mark.parametrize("change", [{"party_size": 0}, {"room": "999"}])
def test_refused_bookings_are_409_with_a_message(client, change):
    body = {**booking_body("302", 2), **change}
    response = client.post("/api/bookings", json=body, headers=login("manager"))
    assert response.status_code == 409 and isinstance(response.json()["detail"], str)


def test_unknown_booking_is_409(client):
    for action in ("check-in", "check-out"):
        response = client.post(f"/api/bookings/nope/{action}", headers=login("manager"))
        assert response.status_code == 409


def test_a_failed_publish_is_500_and_logged(client, monkeypatch, caplog):
    def broken(event):
        raise RuntimeError("database gone")

    monkeypatch.setattr(client.app.state.bookings, "_publish", broken)
    response = client.post("/api/bookings", json=booking_body("302", 2), headers=login("manager"))
    assert response.status_code == 500
    assert "database gone" not in response.text and "database gone" in caplog.text


def test_confirm_checkout_records_how_it_was_confirmed(client):
    depart(client, book_and_check_in(client, "302", 2))
    response = client.post("/api/rooms/302/confirm-checkout", headers=login("manager"))
    assert response.status_code == 200 and response.json()["status"] == "checked_out"
    assert client.app.state.store.all()[-1].payload == {"via": "desk_confirm"}
    again = client.post("/api/rooms/302/confirm-checkout", headers=login("manager"))
    assert again.status_code == 409


def test_still_staying_puts_the_guests_back(client):
    depart(client, book_and_check_in(client, "302", 2))
    response = client.post("/api/rooms/302/still-staying", headers=login("front_desk"))
    assert response.status_code == 200
    assert response.json() == {"stored": True}
    r = room(client, "302")
    assert r["color"] == "blue" and r["departed_at"] is None
    # Not departed, but nobody has been seen going back in.
    assert r["markers"] == ["away"]
    again = client.post("/api/rooms/302/still-staying", headers=login("front_desk"))
    assert again.status_code == 409


def test_unknown_room_in_a_path_is_404(client):
    assert client.get("/api/rooms/999/timeline", headers=login("manager")).status_code == 404
    for action in ("confirm-checkout", "still-staying"):
        response = client.post(f"/api/rooms/999/{action}", headers=login("manager"))
        assert response.status_code == 404


# --- board and timeline ---

def test_board_shape(client):
    depart(client, book_and_check_in(client, "302", 2))
    r = room(client, "302")
    assert set(r) == {"room", "floor", "room_type", "color", "markers", "booking_status",
                      "departed_at", "countdown_target_at", "party"}
    assert (r["floor"], r["room_type"], r["booking_status"]) == (3, "standard", "checked_in")
    assert r["party"] == {"size": 2, "location": "departed"}
    departed = datetime.fromisoformat(r["departed_at"])
    assert departed.utcoffset() == timedelta(0)
    assert datetime.fromisoformat(r["countdown_target_at"]) - departed == timedelta(minutes=45)
    assert "party" not in room(client, "101")


def test_timeline_shape_and_sentences(client):
    depart(client, book_and_check_in(client, "302", 2))
    entries = timeline(client, "302")
    assert all(set(e) == {"time", "type", "summary", "from_color", "to_color"} for e in entries)
    assert [e["summary"] for e in entries] == [
        "Guests left the building with luggage",
        "Whole party left the room with luggage",
        "Guests checked in",
        "Booking was made",
    ]
    assert entries[1]["from_color"] is None and entries[1]["to_color"] is None


def test_every_event_type_has_a_sentence(client):
    state = client.app.state
    for index, event_type in enumerate(sorted(EVENT_TYPES)):
        status = event_type in ("camera.offline", "camera.online")
        state.bus.publish(Event(
            id=f"each-{index}", time=datetime.now(UTC), source="system", type=event_type,
            room=None if status else "101",
            payload={"camera_id": "cam-floor-1"} if status else {}))
    entries = timeline(client, "101")
    assert {e["type"] for e in entries} == EVENT_TYPES
    for entry in entries:
        sentence = entry["summary"]
        assert sentence[0].isupper() and "_" not in sentence
        assert not any(character.isdigit() for character in sentence), sentence


def test_camera_status_shows_in_the_timelines_it_covers(client):
    post_event(client, cam_status("offline", "cam-floor-3"))
    post_event(client, cam_status("offline", "cam-lobby"))
    post_event(client, cam_status("online", "cam-floor-3"))
    for number in ("301", "302", "303", "304"):
        assert [e["summary"] for e in timeline(client, number)] == [
            "Camera on this floor came back online", "Camera on this floor went offline"]
    assert timeline(client, "201") == []


# --- websocket ---

def closed_with(ws):
    """The close code, when the next thing the socket is sent is the close."""
    with pytest.raises(WebSocketDisconnect) as closed:
        ws.receive_json()
    return closed.value.code


def signed(**claims):
    claims = {"sub": "x", "role": "manager",
              "exp": datetime.now(UTC) + timedelta(hours=1), **claims}
    return jwt.encode(claims, JWT_SECRET, "HS256")


@pytest.mark.parametrize("first", [
    '{"type": "auth", "token": "rubbish"}',
    '{"type": "auth", "token": ""}',
    '{"type": "auth", "token": 7}',
    '{"type": "auth", "token": "\\ud800"}',
    '{"type": "auth"}',
    '{"type": "hello", "token": "GOOD"}',
    '{"token": "GOOD"}',
    '["auth", "GOOD"]',
    '"GOOD"',
    'GOOD',
    '[' * 3000,
])
def test_websocket_closes_with_4401_on_a_bad_first_message(client, first):
    with client.websocket_connect("/ws") as ws:
        ws.send_text(first.replace("GOOD", token("manager")))
        assert closed_with(ws) == 4401
    assert client.app.state.bus._subscribers == {}


def test_websocket_closes_with_4401_on_an_expired_token_or_a_binary_message(client):
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "auth",
                      "token": signed(exp=datetime.now(UTC) - timedelta(seconds=1))})
        assert closed_with(ws) == 4401
    with client.websocket_connect("/ws") as ws:
        ws.send_bytes(b"{}")
        assert closed_with(ws) == 4401


def test_websocket_allows_five_seconds_to_authenticate():
    assert api.AUTH_TIMEOUT_SECONDS == 5


@pytest.mark.parametrize("query", ["", "?token=GOOD"])
def test_websocket_that_sends_no_auth_is_closed_and_sent_nothing(client, monkeypatch, query):
    # A token in the address no longer counts.
    monkeypatch.setattr(api, "AUTH_TIMEOUT_SECONDS", 0.5)
    with client.websocket_connect(f"/ws{query.replace('GOOD', token('manager'))}") as ws:
        post_event(client, cam_status("offline", "cam-floor-4"))
        assert client.app.state.bus._subscribers == {}
        assert closed_with(ws) == 4401


def test_websocket_sends_nothing_that_happened_before_authentication(client):
    with client.websocket_connect("/ws") as ws:
        post_event(client, cam_status("offline", "cam-floor-4"))
        ws.send_json({"type": "auth", "token": token("manager")})
        assert ws.receive_json() == {"type": "ready"}
        post_event(client, cam_status("offline", "cam-floor-1"))
        assert ws.receive_json()["room"]["room"] == "101"


def test_websocket_that_leaves_before_authenticating_is_not_an_error(client, caplog):
    with client.websocket_connect("/ws"):
        pass
    assert client.app.state.bus._subscribers == {}
    assert not [r for r in caplog.records if r.levelname == "ERROR"]


def messages_for_a_departure(client, role):
    """What a socket of the role is sent as an occupied room's guests leave."""
    booking = book_and_check_in(client, "302", 2)
    with live_socket(client, role) as ws:
        depart(client, booking)
        messages = [ws.receive_json(), ws.receive_json()]
    assert [m["room"]["room"] for m in messages] == ["302", "302"]
    assert all(m["room"]["booking_status"] == "checked_in" for m in messages)
    return messages


def test_websocket_never_sends_the_front_desk_a_party(client):
    messages = messages_for_a_departure(client, "front_desk")
    assert all("party" not in m["room"] for m in messages)


def test_websocket_sends_managers_the_party_of_an_occupied_room(client):
    messages = messages_for_a_departure(client, "manager")
    assert [m["room"]["party"] for m in messages] == [
        {"size": 2, "location": "in_hotel"}, {"size": 2, "location": "departed"}]


@pytest.mark.parametrize("role, shown", [
    ("manager", [["away"], ["likely_leaving"]]),
    ("front_desk", [[], []]),
])
def test_websocket_says_where_a_party_is_to_managers_only(client, role, shown):
    first = book_and_check_in(client, "302", 2)
    second = book_and_check_in(client, "303", 2)
    with live_socket(client, role) as ws:
        step_out(client, first, "302", with_luggage=False)
        step_out(client, second, "303", with_luggage=True)
        rooms = [ws.receive_json()["room"] for _ in range(2)]
    assert [r["booking_status"] for r in rooms] == ["checked_in", "checked_in"]
    assert [r["markers"] for r in rooms] == shown


def test_websocket_sends_managers_the_board_shape(client):
    b = book_and_check_in(client, "302", 2)
    with live_socket(client, "manager") as ws:
        depart(client, b)
        ws.receive_json()
        message = ws.receive_json()
    assert message == {"type": "room", "room": room(client, "302")}
    assert message["room"]["party"] == {"size": 2, "location": "departed"}


def test_websocket_sends_every_room_a_camera_covers(client):
    with live_socket(client, "front_desk") as ws:
        post_event(client, cam_status("offline", "cam-lobby"))
        post_event(client, cam_status("offline", "cam-floor-4"))
        rooms = [ws.receive_json()["room"] for _ in range(4)]
    assert [r["room"] for r in rooms] == ["401", "402", "403", "404"]
    assert all(r["markers"] == ["locks_only"] for r in rooms)


def test_websocket_unsubscribes_when_closed(client):
    bus = client.app.state.bus
    with live_socket(client, "manager"):
        assert len(bus._subscribers) == 1
    assert bus._subscribers == {}


def test_websocket_that_cannot_keep_up_is_dropped(client, monkeypatch):
    # A camera covers four rooms: more than the queue holds.
    monkeypatch.setattr("app.api.QUEUE_LIMIT", 2)
    with live_socket(client, "manager") as ws:
        post_event(client, cam_status("offline", "cam-floor-4"))
        with pytest.raises(WebSocketDisconnect) as closed:
            for _ in range(5):
                ws.receive_json()
    assert closed.value.code == 1013
    assert client.app.state.bus._subscribers == {}


# --- startup ---

def test_restart_shows_the_same_board(api_settings, tmp_path):     # Review Focus 5
    url = f"sqlite:///{tmp_path / 'hotel.db'}"
    with TestClient(create_app(url)) as first:
        depart(first, book_and_check_in(first, "302", 2))
        before = first.get("/api/board", headers=login("manager")).json()
    with TestClient(create_app(url)) as second:
        assert second.get("/api/board", headers=login("manager")).json() == before


def test_startup_purges_old_movements(api_settings, tmp_path):
    url = f"sqlite:///{tmp_path / 'hotel.db'}"
    long_ago = datetime.now(UTC) - timedelta(days=30)
    with TestClient(create_app(url)) as first:
        load(first.app.state.store, early_departure("302", long_ago, long_ago))
    with TestClient(create_app(url)) as second:
        types = [e.type for e in second.app.state.store.all()]
        assert types == ["booking.created", "booking.checked_in", "booking.checked_out"]
        assert room(second, "302")["color"] == "yellow"
