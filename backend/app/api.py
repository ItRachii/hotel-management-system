"""HTTP and WebSocket routes.

Routes that touch the bus or the database are plain functions, so that they run
in the thread pool and not on the event loop.
"""

import asyncio
import hmac
import json
import logging
import re
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from functools import partial
from uuid import uuid4

import anyio
from fastapi import (
    APIRouter, Depends, Header, HTTPException, Request, WebSocket, WebSocketDisconnect,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime, BaseModel, Field

from app import auth, hotel
from app.booking import Booking, BookingError, BookingService
from app.bus import Bus
from app.config import settings
from app.engine import (
    CLEANING_BEFORE_CHECKOUT, Effect, RoomState, color, countdown_target, markers,
)
from app.events import ID_PATTERN, Event, Id
from app.store import EventStore

_log = logging.getLogger(__name__)

router = APIRouter()

# Messages a socket may fall behind by before it is dropped.
QUEUE_LIMIT = 100
# The most an adapter's payload may hold, in containers and in bytes of JSON.
_PAYLOAD_DEPTH = 5
_PAYLOAD_BYTES = 4096
# How long a new socket has to send its token.
AUTH_TIMEOUT_SECONDS = 5
# Markers that say where a party is: like the party itself, for managers only.
_PARTY_MARKERS = ("away", "likely_leaving")


# --- what goes out ---

def room_view(room: RoomState, role: str) -> dict:
    """A room as the board and the WebSocket show it to the role."""
    shown = markers(room)
    if role != "manager":
        shown = [marker for marker in shown if marker not in _PARTY_MARKERS]
    view = {
        "room": room.room,
        "floor": hotel.floor(room.room),
        "room_type": hotel.room_type(room.room),
        "color": color(room),
        "markers": shown,
        "booking_status": room.booking,
        "departed_at": _iso(room.departed_at),
        "countdown_target_at": _iso(countdown_target(room)),
    }
    # "checked_in" includes a departure the desk has not yet confirmed.
    if role == "manager" and room.booking == "checked_in":
        view["party"] = {"size": room.party_size, "location": room.party_location}
    return view


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()


def _booking_view(booking: Booking) -> dict:
    return {name: value.isoformat() if isinstance(value, datetime) else value
            for name, value in asdict(booking).items()}


_SUMMARIES = {
    "booking.created": "Booking was made",
    "booking.checked_in": "Guests checked in",
    "booking.checked_out": "Guests checked out",
    "lock.guest_opened": "Guest card opened the door",
    "lock.staff_opened": "Staff card opened the door",
    "lock.door_opened": "Door was opened",
    "lock.door_closed": "Door was closed",
    "lock.offline": "Door lock went offline",
    "lock.online": "Door lock came back online",
    "camera.left_room": "Guests left the room",
    "camera.entered_room": "Guests went into the room",
    "camera.zone_seen": "Guests were seen in the hotel",
    "camera.left_building": "Guests left the building",
    "camera.returned_building": "Guests came back to the building",
    "camera.vehicle_left": "The guests' vehicle left the parking area",
    "camera.track_lost": "Camera lost sight of the guests",
    "camera.offline": "Camera on this floor went offline",
    "camera.online": "Camera on this floor came back online",
    "cleaning.started": "Cleaning started",
    "cleaning.finished": "Cleaning finished",
    "photo.passed": "Room photo passed the check",
    "photo.failed": "Room photo did not pass the check",
    "desk.still_staying": "Front desk recorded that the guests are still staying",
}
_CHECKED_OUT_VIA = {
    "desk": "Guests checked out at the front desk",
    "desk_confirm": "Front desk confirmed that the guests have left",
    "phone": "Guests checked out by phone",
}
_PLACES = {"corridor": "in the corridor", "lift": "in the lift", "lobby": "in the lobby",
           "entrance": "at the entrance", "parking": "in the parking area"}


def _summary(event: Event, party_size: int | None) -> str:
    """One plain sentence for the event; party_size is that of the stay, if known."""
    payload = event.payload
    if event.type == "booking.checked_out":
        return _CHECKED_OUT_VIA.get(str(payload.get("via")), _SUMMARIES[event.type])
    if event.type == "camera.zone_seen" and event.zone:
        return f"Guests were seen {_PLACES[event.zone.split('-')[0]]}"
    sentence = _SUMMARIES[event.type]
    if event.type == "camera.left_room":
        people = payload.get("people")
        if party_size and type(people) is int and people >= party_size:
            sentence = "Whole party left the room"
    if (event.type in ("camera.left_room", "camera.left_building")
            and payload.get("with_luggage") is True):
        sentence += " with luggage"
    return sentence


# --- what comes in ---

_CAMERA_STATUS = ("camera.offline", "camera.online")
# How far ahead of this server a source's clock may put an event.
_MAX_AHEAD = timedelta(hours=24)
_ADAPTER_SOURCES = {"lock": "lock", "camera": "camera",
                    "cleaning": "housekeeping", "photo": "housekeeping"}


def _is_count(value: object) -> bool:
    # type() rather than isinstance(): True is an int, but not a head count.
    return type(value) is int and value >= 0


def _is_flag(value: object) -> bool:
    return isinstance(value, bool)


def _is_id(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(ID_PATTERN, value) is not None


def _is_camera(value: object) -> bool:
    return isinstance(value, str) and value in hotel.CAMERAS


# The payload keys each event type must carry, and what each must be.
_REQUIRED_PAYLOAD = {
    "camera.left_room": {"people": _is_count, "with_luggage": _is_flag},
    "camera.entered_room": {"people": _is_count},
    "camera.left_building": {"with_luggage": _is_flag},
    "camera.offline": {"camera_id": _is_camera},
    "camera.online": {"camera_id": _is_camera},
    "lock.staff_opened": {"staff_id": _is_id},
}


def _nests_within(value: object, levels: int) -> bool:
    """Whether the value is at most that many containers deep."""
    if not isinstance(value, (dict, list)):
        return True
    items = value.values() if isinstance(value, dict) else value
    return levels > 0 and all(_nests_within(item, levels - 1) for item in items)


def _check_payload(payload: dict) -> None:
    """Refuse a payload that is too big to keep or cannot be written as JSON."""
    # Depth first: it bounds the recursion of what follows.
    if not _nests_within(payload, _PAYLOAD_DEPTH):
        raise HTTPException(422, f"payload is nested more than {_PAYLOAD_DEPTH} deep")
    try:
        # ASCII, as it is stored, so the length is in bytes.
        written = json.dumps(payload, allow_nan=False, separators=(",", ":"))
    except ValueError:
        raise HTTPException(422, "payload holds a number that is not finite") from None
    if len(written) > _PAYLOAD_BYTES:
        raise HTTPException(422, f"payload is over {_PAYLOAD_BYTES} bytes")


def _check_adapter_event(event: Event) -> None:
    """Refuse what an adapter may not send, or what the engine could not use."""
    if _ADAPTER_SOURCES.get(event.type.split(".")[0]) != event.source:
        raise HTTPException(422, f"adapters may not send {event.type} from {event.source}")
    # A time near year 9999 would overflow the countdown on every board request.
    if event.time > datetime.now(UTC) + _MAX_AHEAD:
        raise HTTPException(422, "event time is more than 24 hours ahead")
    if CLEANING_BEFORE_CHECKOUT in event.payload:
        raise HTTPException(422, f"payload key {CLEANING_BEFORE_CHECKOUT} is reserved")
    _check_payload(event.payload)
    for key, valid in _REQUIRED_PAYLOAD.get(event.type, {}).items():
        if key not in event.payload or not valid(event.payload[key]):
            raise HTTPException(422, f"{event.type} needs a valid payload key: {key}")


def _require_adapter(x_adapter_key: str | None = Header(default=None)) -> None:
    # Headers arrive decoded as latin-1; encoding gives the bytes that were sent.
    sent = (x_adapter_key or "").encode("latin-1")
    expected = settings.ADAPTER_KEY.encode()
    if not expected or not hmac.compare_digest(sent, expected):
        raise HTTPException(401, "bad adapter key")


async def invalid_request(request: Request, error: RequestValidationError) -> JSONResponse:
    """422 without repeating the input, which may hold a password or a NaN."""
    detail = [{"loc": list(e["loc"]), "msg": e["msg"]} for e in error.errors()]
    return JSONResponse({"detail": detail}, status_code=422)


class LoginRequest(BaseModel):
    username: str
    password: str


class BookingRequest(BaseModel):
    room: Id
    party_size: int = Field(le=1000)  # far above any room; keeps the database safe
    expected_arrival: AwareDatetime
    expected_checkout: AwareDatetime
    flight_time: AwareDatetime | None = None
    has_vehicle: bool = False


# --- routes ---

def _bus(request: Request) -> Bus:
    return request.app.state.bus


def _bookings(request: Request) -> BookingService:
    return request.app.state.bookings


def _store(request: Request) -> EventStore:
    return request.app.state.store


@router.post("/api/login")
def log_in(body: LoginRequest) -> dict:
    role = auth.authenticate(body.username, body.password)
    if role is None:
        raise HTTPException(401, "wrong username or password")
    return {"token": auth.issue_token(body.username, role), "role": role}


@router.post("/api/events", dependencies=[Depends(_require_adapter)])
def post_event(event: Event, bus: Bus = Depends(_bus)) -> dict:
    _check_adapter_event(event)
    return {"stored": bus.ingest(event)}


@router.get("/api/board")
def board(role: str = Depends(auth.require_login), bus: Bus = Depends(_bus)) -> dict:
    with bus.reading() as state:
        return {"rooms": [room_view(room, role) for room in state.rooms.values()]}


@router.get("/api/rooms/{room}/timeline", dependencies=[Depends(auth.require_manager)])
def timeline(room: str, bus: Bus = Depends(_bus),
             store: EventStore = Depends(_store)) -> list[dict]:
    _known_room(room)
    # The whole log, not for_room: camera status events name no room.
    events = [e for e in store.all() if room in _affected(e)]
    with bus.reading() as state:
        changes = {t.event_id: t for t in state.transitions if t.room == room}
    entries, party_size = [], None
    for event in events:
        if event.type == "booking.checked_in":
            party_size = event.payload.get("party_size")
        change = changes.get(event.id)
        entries.append({
            "time": event.time.isoformat(),
            "type": event.type,
            "summary": _summary(event, party_size),
            "from_color": change.from_color if change else None,
            "to_color": change.to_color if change else None,
        })
    return entries[::-1]  # newest first, in the order they arrived


@router.post("/api/bookings", dependencies=[Depends(auth.require_login)])
def create_booking(body: BookingRequest,
                   bookings: BookingService = Depends(_bookings)) -> dict:
    with _booking_errors():
        return _booking_view(bookings.create(**body.model_dump()))


@router.post("/api/bookings/{booking_id}/check-in",
             dependencies=[Depends(auth.require_login)])
def check_in(booking_id: str, bus: Bus = Depends(_bus),
             bookings: BookingService = Depends(_bookings)) -> dict:
    with _booking_errors():
        room = bookings.get(booking_id).room
        with bus.reading() as state:
            shown = color(state.rooms[room])
        if shown != "green":
            raise BookingError(f"room {room} is not ready")
        return _booking_view(bookings.check_in(booking_id, datetime.now(UTC)))


@router.post("/api/bookings/{booking_id}/check-out",
             dependencies=[Depends(auth.require_login)])
def check_out(booking_id: str, bookings: BookingService = Depends(_bookings)) -> dict:
    with _booking_errors():
        return _booking_view(bookings.check_out(booking_id, datetime.now(UTC), via="desk"))


@router.post("/api/rooms/{room}/confirm-checkout",
             dependencies=[Depends(auth.require_login)])
def confirm_checkout(room: str, bus: Bus = Depends(_bus),
                     bookings: BookingService = Depends(_bookings)) -> dict:
    _require_awaiting_confirmation(bus, room)
    with _booking_errors():
        booking = bookings.current_for_room(room)
        if booking is None:
            raise BookingError(f"room {room} has no booking")
        return _booking_view(
            bookings.check_out(booking.id, datetime.now(UTC), via="desk_confirm"))


@router.post("/api/rooms/{room}/still-staying",
             dependencies=[Depends(auth.require_login)])
def still_staying(room: str, bus: Bus = Depends(_bus)) -> dict:
    booking_id, party_id = _require_awaiting_confirmation(bus, room)
    stored = bus.ingest(Event(
        id=uuid4().hex, time=datetime.now(UTC), source="desk", type="desk.still_staying",
        room=room, booking_id=booking_id, party_id=party_id))
    return {"stored": stored}


def _known_room(room: str) -> None:
    if room not in hotel.ROOMS:
        raise HTTPException(404, "unknown room")


def _require_awaiting_confirmation(bus: Bus, room: str) -> tuple[str | None, str | None]:
    """The waiting stay's booking and party ids, copied while the state is held."""
    _known_room(room)
    with bus.reading() as state:
        if "awaiting_confirmation" not in markers(state.rooms[room]):
            raise HTTPException(409, f"room {room} is not awaiting confirmation")
        return state.rooms[room].booking_id, state.rooms[room].party_id


@contextmanager
def _booking_errors() -> Iterator[None]:
    try:
        yield
    except BookingError as error:
        raise HTTPException(409, str(error)) from None
    except Exception:
        # The booking row may be saved without its event: accepted for the demo.
        _log.exception("booking request failed")
        raise HTTPException(500, "the booking could not be completed") from None


# --- live updates ---

def _affected(event: Event) -> list[str]:
    """The rooms an event is about."""
    if event.type in _CAMERA_STATUS:
        camera_id = event.payload.get("camera_id")
        return hotel.rooms_covered(camera_id) if isinstance(camera_id, str) else []
    return [event.room] if event.room else []


@router.websocket("/ws")
async def live(websocket: WebSocket) -> None:
    """Room updates, once the client has sent {"type": "auth", "token": ...}.

    The token is not taken from the address, which servers write to their logs.
    """
    # Accepted first: a browser sees the close code only on an open socket.
    await websocket.accept()
    try:
        role = await _authenticated_role(websocket)
        if role is None:
            await websocket.close(code=4401)
            return
    except WebSocketDisconnect:
        return

    bus: Bus = websocket.app.state.bus
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[dict] = asyncio.Queue(maxsize=QUEUE_LIMIT)
    overflowed = asyncio.Event()

    def enqueue(messages: list[dict]) -> None:
        for message in messages:
            if queue.full():
                overflowed.set()
                return
            queue.put_nowait(message)

    def notify(event: Event, effects: list[Effect]) -> None:
        # Runs on the publishing thread, inside the bus lock: build and hand over.
        messages = [{"type": "room", "room": room_view(bus.state.rooms[room], role)}
                    for room in _affected(event)]
        if messages:
            loop.call_soon_threadsafe(enqueue, messages)

    unsubscribe = bus.subscribe(notify)
    try:
        # After subscribing: a board fetched on seeing this misses nothing. Sent
        # ahead of the queue's sender, so it comes before any room.
        with suppress(WebSocketDisconnect):
            await websocket.send_json({"type": "ready"})
        # An anyio task group, so that cancelling the handler ends cleanly.
        async with anyio.create_task_group() as group:
            async def until_first_end(step: Callable[[], Awaitable]) -> None:
                # A client that has already gone is an ordinary end.
                with suppress(WebSocketDisconnect):
                    await step()
                group.cancel_scope.cancel()

            group.start_soon(until_first_end, partial(_send, websocket, queue))
            group.start_soon(until_first_end, partial(_until_closed, websocket))
            group.start_soon(until_first_end, overflowed.wait)
        if overflowed.is_set():
            unsubscribe()
            await websocket.close(code=1013)  # try again later
    finally:
        unsubscribe()


async def _authenticated_role(websocket: WebSocket) -> str | None:
    """The role in the first message's token; None if it is late or no good."""
    try:
        with anyio.fail_after(AUTH_TIMEOUT_SECONDS):
            message = await websocket.receive()
    except TimeoutError:
        return None
    if message["type"] == "websocket.disconnect":
        raise WebSocketDisconnect(message.get("code", 1000))
    try:
        body = json.loads(message.get("text") or "")
    except (ValueError, RecursionError):
        return None
    if not isinstance(body, dict) or body.get("type") != "auth":
        return None
    token = body.get("token")
    return auth.role_of(token) if isinstance(token, str) else None


async def _send(websocket: WebSocket, queue: asyncio.Queue) -> None:
    while True:
        await websocket.send_json(await queue.get())


async def _until_closed(websocket: WebSocket) -> None:
    """Read and discard whatever the client sends until it disconnects."""
    while (await websocket.receive())["type"] != "websocket.disconnect":
        pass
