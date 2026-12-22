"""Calls on the HTTP API shared by the tests.

The `client` fixture in conftest.py configures USERS and ADAPTER_KEY.
"""

import hashlib
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from itertools import count

from app import auth
from app.config import HotelUser
from app.events import Event

ADAPTER_KEY = "test-adapter-key"
JWT_SECRET = "test-jwt-secret-0123456789abcdef0123456789"
_USERNAMES = {"manager": "test-manager", "front_desk": "test-desk"}
PASSWORDS = {"manager": "manager-test-password", "front_desk": "desk-test-password"}


def _scrypt(password: str) -> str:
    salt = b"0123456789abcdef"
    digest = hashlib.scrypt(password.encode(), salt=salt, n=1024, r=8, p=1, dklen=32)
    return f"scrypt$1024$8$1${salt.hex()}${digest.hex()}"


USERS = [HotelUser(username=_USERNAMES[role], role=role,
                   password_scrypt=_scrypt(PASSWORDS[role]))
         for role in _USERNAMES]


def username(role: str) -> str:
    return _USERNAMES[role]


def token(role: str) -> str:
    return auth.issue_token(username(role), role)


def login(role: str) -> dict:
    """Authorization headers for the role."""
    return {"Authorization": f"Bearer {token(role)}"}


@contextmanager
def live_socket(client, role: str):
    """A WebSocket logged in as the role and listening."""
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "auth", "token": token(role)})
        assert ws.receive_json() == {"type": "ready"}
        yield ws


_sequence = count(1)


def raw(**fields) -> dict:
    """An event body as an adapter would send it; the source follows the type."""
    prefix = fields.get("type", "lock.guest_opened").split(".")[0]
    source = "housekeeping" if prefix in ("cleaning", "photo") else prefix
    return {"id": f"raw-{next(_sequence)}", "time": "2026-12-22T08:00:00+00:00",
            "source": source, "type": "lock.guest_opened", "room": "302", **fields}


def valid_event() -> dict:
    return raw()


def post_event(client, event: Event | dict):
    body = event.model_dump(mode="json") if isinstance(event, Event) else event
    return client.post("/api/events", json=body,
                       headers={"X-Adapter-Key": ADAPTER_KEY})


def booking_body(room: str, size: int) -> dict:
    now = datetime.now(UTC)
    return {"room": room, "party_size": size, "expected_arrival": now.isoformat(),
            "expected_checkout": (now + timedelta(days=1)).isoformat()}


def create_booking(client, room: str, size: int) -> dict:
    response = client.post("/api/bookings", json=booking_body(room, size),
                           headers=login("front_desk"))
    assert response.status_code == 200, response.text
    return response.json()


def book_and_check_in(client, room: str, size: int) -> dict:
    booking = create_booking(client, room, size)
    response = client.post(f"/api/bookings/{booking['id']}/check-in",
                           headers=login("front_desk"))
    assert response.status_code == 200, response.text
    return response.json()


def current_booking(client, room_number: str) -> str:
    """The id of the room's current booking; the API has no route that lists it."""
    return client.app.state.bookings.current_for_room(room_number).id


def room(client, room_number: str) -> dict:
    """The manager's view of one room on the board."""
    rooms = client.get("/api/board", headers=login("manager")).json()["rooms"]
    return next(r for r in rooms if r["room"] == room_number)
