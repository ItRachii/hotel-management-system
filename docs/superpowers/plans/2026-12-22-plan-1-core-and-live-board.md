# Plan 1 — Core and Live Room Board Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A simulated 20-room hotel whose rooms change colour live on a manager dashboard as guests check in, step out, depart early and rooms are cleaned.

**Architecture:** Every source posts events to one backend. Events are appended to a database log and fed, in arrival order, to a pure in-memory state engine that owns room and party state; the state is rebuilt by replaying the log on startup. The dashboard reads a board snapshot and receives changes over a WebSocket.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy 2, pydantic 2, PyJWT, pytest, httpx; React 18 + TypeScript + Vite, Vitest.

**Spec:** `docs/superpowers/specs/2026-12-22-hotel-room-turnover-design.md` (sections 6.1–6.4, 6.6, 6.11, 6.11a, 7, 8; build-order steps 1–3).

**This is plan 1 of 4.** It covers build-order steps 1–3 plus the front-desk confirmation the state engine depends on. Later plans, each written when the one before is done:

- Plan 2: housekeeping app, dispatch, push notifications, room photo check, manager alerts including escalation of an unanswered checkout confirmation (steps 4–5).
- Plan 3: departure score (including logging "still staying" answers against it), ready-time estimate, guest early check-in and self-checkout page (steps 6–7).
- Plan 4: analytics and staffing view (step 8).

In plan 1 the cleaner is simulated: the simulator emits the cleaning and photo events that plan 2's app will emit for real.

## Global Constraints

- Hotel: floors 1–5, rooms `101`–`104` … `501`–`504` (20 rooms). Room types: `x01`, `x02` = `standard`; `x03` = `deluxe`; `x04` = `suite`.
- Cameras: `cam-floor-1` … `cam-floor-5` (each covers the 4 rooms on its floor), `cam-lift`, `cam-lobby`, `cam-entrance`, `cam-parking`. Zones: `corridor-1` … `corridor-5`, `lift`, `lobby`, `entrance`, `parking`.
- Board colours are exactly `blue`, `yellow`, `green`, `grey`. Markers are exactly `away`, `likely_leaving`, `locks_only`, `awaiting_confirmation`.
- All times are timezone-aware UTC, serialized as ISO 8601.
- Roles are exactly `manager` and `front_desk`. Party location and room timelines are returned to `manager` only.
- No video, images or names of people anywhere in events, state or API responses. A party is identified by `party_id` and shown as "Room 302, 2 guests".
- Movement trail retention: 7 days after checkout (`MOVEMENT_RETENTION_DAYS`, configurable).
- Turnaround target: 45 minutes (`TURNAROUND_MINUTES`, configurable).
- Camera events with `confidence < 0.5` are stored but do not change state.
- The database is chosen by `DATABASE_URL`; default `sqlite:///./hotel.db` for the demo, PostgreSQL supported. (Deviation from spec section 10, which names PostgreSQL only: SQLite removes an install step for the demonstration.)
- Windows is the development machine: commands are written for PowerShell and use `python -m`.

## Review Focus

1. The same event delivered twice (adapter retry) — the second delivery is acknowledged and changes nothing.
2. Camera people-count drifting (a missed "left room" or "entered room") — the count never goes below zero, and a guest card opening the door always restores blue.
3. An event for a room that does not exist, or a camera event for a room with no checked-in booking — rejected or ignored with a clear response, never a crash.
4. A guest returning after cleaning has started — room returns to blue and a `withdraw_cleaning` effect is raised.
5. Backend restart mid-day — the board after replay equals the board before the restart.

Each has a test in the task that owns the code (Tasks 2, 4, 7, 5, 6).

## File Structure

```
backend/
  pyproject.toml            dependencies, pytest config
  .env.example              dev settings and seed users
  app/
    config.py               Settings from environment
    hotel.py                room list, room types, camera -> rooms map
    events.py               Event model and the event type list
    store.py                EventStore: append / read / retention
    booking.py              Booking table and BookingService
    engine.py               RoomState, HotelState, apply(), color(), markers()
    bus.py                  publish(): store -> engine -> subscribers; replay
    auth.py                 login, tokens, role dependency
    api.py                  HTTP and WebSocket routes
    main.py                 app factory and startup
  simulator/
    journeys.py             scripted guest journeys -> timed events
    run.py                  CLI that plays journeys against the API
  tests/                    one test file per app module
frontend/
  src/api.ts                typed fetch + WebSocket client
  src/useBoard.ts           board state hook
  src/Login.tsx
  src/Board.tsx             5 x 4 grid
  src/RoomCard.tsx          colour, markers, countdown
  src/RoomPanel.tsx         timeline, confirm / still-staying buttons
  src/PartyList.tsx         manager-only guest list
  src/App.tsx
README.md                   how to run the demo
```

---

### Task 1: Project scaffold, hotel layout, event model

**Files:**
- Create: `backend/pyproject.toml`, `backend/app/__init__.py`, `backend/app/config.py`, `backend/app/hotel.py`, `backend/app/events.py`, `backend/.env.example`, `.gitignore`
- Test: `backend/tests/test_hotel.py`, `backend/tests/test_events.py`

**Interfaces:**
- Produces:
  - `hotel.ROOMS: list[str]`, `hotel.room_type(room: str) -> str`, `hotel.floor(room: str) -> int`, `hotel.rooms_covered(camera_id: str) -> list[str]`, `hotel.ZONES: list[str]`
  - `events.Event` (pydantic model): `id: str`, `time: datetime`, `source: Literal["booking","lock","camera","housekeeping","desk","system"]`, `type: str`, `room: str | None = None`, `zone: str | None = None`, `booking_id: str | None = None`, `party_id: str | None = None`, `confidence: float = 1.0`, `payload: dict = {}`
  - `events.EVENT_TYPES: frozenset[str]` containing exactly:
    `booking.created`, `booking.checked_in`, `booking.checked_out`,
    `lock.guest_opened`, `lock.staff_opened`, `lock.door_opened`, `lock.door_closed`, `lock.offline`, `lock.online`,
    `camera.left_room`, `camera.entered_room`, `camera.zone_seen`, `camera.left_building`, `camera.returned_building`, `camera.vehicle_left`, `camera.track_lost`, `camera.offline`, `camera.online`,
    `cleaning.started`, `cleaning.finished`, `photo.passed`, `photo.failed`,
    `desk.still_staying`
  - Payload keys: `camera.left_room` / `camera.entered_room`: `people: int`, `with_luggage: bool`. `camera.left_building`: `with_luggage: bool`. `camera.offline` / `camera.online`: `camera_id: str`. `booking.created` and `booking.checked_in`: `party_size: int`, `expected_checkout: str`. `booking.checked_out`: `via: "desk" | "desk_confirm" | "phone"`. `lock.staff_opened`: `staff_id: str`.
  - `config.settings` with `DATABASE_URL`, `JWT_SECRET`, `ADAPTER_KEY`, `HOTEL_USERS` (JSON list of `{username, role, password_scrypt}`), `TURNAROUND_MINUTES = 45`, `MOVEMENT_RETENTION_DAYS = 7`, `MIN_CAMERA_CONFIDENCE = 0.5`

- [ ] **Step 1: Initialise the repository and Python project**

```powershell
git init
```
```powershell
python -m venv backend/.venv; backend/.venv/Scripts/python -m pip install -e "backend[dev]"
```

`pyproject.toml` dependencies: `fastapi`, `uvicorn[standard]`, `sqlalchemy>=2`, `pydantic>=2`, `pydantic-settings`, `pyjwt`, `psycopg[binary]`; dev extras: `pytest`, `httpx`. `.gitignore`: `.venv/`, `*.db`, `.env`, `node_modules/`, `dist/`, `__pycache__/`.

- [ ] **Step 2: Write the failing tests**

```python
# tests/test_hotel.py
def test_layout():
    assert len(hotel.ROOMS) == 20
    assert hotel.ROOMS[0] == "101" and hotel.ROOMS[-1] == "504"
    assert hotel.room_type("302") == "standard"
    assert hotel.room_type("303") == "deluxe"
    assert hotel.room_type("304") == "suite"
    assert hotel.floor("504") == 5
    assert hotel.rooms_covered("cam-floor-3") == ["301", "302", "303", "304"]
    assert hotel.rooms_covered("cam-lobby") == []

# tests/test_events.py
def test_event_rejects_unknown_type_room_and_naive_time():
    ok = dict(id="e1", time=datetime(2026, 12, 22, 8, tzinfo=UTC), source="lock",
              type="lock.guest_opened", room="302")
    Event(**ok)
    for bad in ({"type": "lock.exploded"}, {"room": "999"},
                {"time": datetime(2026, 12, 22, 8)}, {"confidence": 1.5}):
        with pytest.raises(ValidationError):
            Event(**{**ok, **bad})
```

- [ ] **Step 3: Run to verify failure** — `backend/.venv/Scripts/python -m pytest backend/tests -q` → FAIL (modules missing).

- [ ] **Step 4: Implement `config.py`, `hotel.py`, `events.py`** to the interfaces above. `Event` validates `type in EVENT_TYPES`, `room in hotel.ROOMS` when set, `zone in hotel.ZONES` when set, aware datetime, `0 <= confidence <= 1`. `.env.example` carries two dev users (one per role) with scrypt hashes and a comment giving the dev passwords.

- [ ] **Step 5: Run tests** → PASS.

- [ ] **Step 6: Commit** — `git add -A; git commit -m "scaffold backend, hotel layout and event model"`

---

### Task 2: Event store

**Files:**
- Create: `backend/app/store.py`
- Test: `backend/tests/test_store.py`

**Interfaces:**
- Consumes: `events.Event`, `config.settings.DATABASE_URL`
- Produces:
  - `EventStore(engine: sqlalchemy.Engine)`; `store.create_tables()`
  - `append(event: Event) -> bool` — `True` if stored, `False` if an event with that `id` already exists
  - `all() -> list[Event]` — in arrival order (auto-increment `seq`)
  - `for_room(room: str) -> list[Event]` — arrival order
  - Table `events(seq PK autoincrement, id unique, time, source, type, room, zone, booking_id, party_id, confidence, payload JSON)`

- [ ] **Step 1: Write the failing tests** (in-memory SQLite fixture `store`)

```python
def test_append_and_read_in_arrival_order(store):
    later = ev("e1", hour=9); earlier = ev("e2", hour=8)
    assert store.append(later) and store.append(earlier)
    assert [e.id for e in store.all()] == ["e1", "e2"]   # arrival, not timestamp

def test_duplicate_id_is_ignored(store):
    assert store.append(ev("e1")) is True
    assert store.append(ev("e1")) is False
    assert len(store.all()) == 1

def test_for_room_filters(store):
    store.append(ev("e1", room="302")); store.append(ev("e2", room="101"))
    assert [e.id for e in store.for_room("302")] == ["e1"]
```

- [ ] **Step 2: Run to verify failure** — `python -m pytest backend/tests/test_store.py -q` → FAIL.
- [ ] **Step 3: Implement `EventStore`** with SQLAlchemy Core; duplicate detection by catching `IntegrityError` on the unique `id`.
- [ ] **Step 4: Run tests** → PASS.
- [ ] **Step 5: Commit** — `git commit -am "add event store"` (after `git add`).

---

### Task 3: Booking module

**Files:**
- Create: `backend/app/booking.py`
- Test: `backend/tests/test_booking.py`

**Interfaces:**
- Consumes: `EventStore` engine, `events.Event`
- Produces:
  - `Booking` row: `id: str`, `room: str`, `party_id: str`, `party_size: int`, `status: "reserved" | "checked_in" | "checked_out"`, `expected_arrival: datetime`, `expected_checkout: datetime`, `flight_time: datetime | None`, `has_vehicle: bool`
  - `BookingService(engine, publish: Callable[[Event], None])`
  - `create(room, party_size, expected_arrival, expected_checkout, flight_time=None, has_vehicle=False) -> Booking` — publishes `booking.created`
  - `check_in(booking_id, now) -> Booking` — publishes `booking.checked_in`
  - `check_out(booking_id, now, via) -> Booking` — publishes `booking.checked_out` with `payload["via"]`
  - `current_for_room(room) -> Booking | None` — the reserved or checked-in booking
  - `BookingError` raised for: room already has a checked-in booking on `check_in`; `check_out` of a booking that is not checked in; unknown id
  - Every published event carries `room`, `booking_id`, `party_id`.

- [ ] **Step 1: Write the failing tests**

```python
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
```

- [ ] **Step 2: Run to verify failure.**
- [ ] **Step 3: Implement `booking.py`.** `party_id` is a random `uuid4().hex`; it is not derived from the booking id.
- [ ] **Step 4: Run tests** → PASS.
- [ ] **Step 5: Commit** — "add booking module".

---

### Task 4: State engine — presence and departure

**Files:**
- Create: `backend/app/engine.py`
- Test: `backend/tests/test_engine_presence.py`

**Interfaces:**
- Consumes: `events.Event`, `hotel`, `config.settings`
- Produces:
  - `RoomState` dataclass: `room`, `booking_id: str | None`, `party_id: str | None`, `party_size: int`, `booking: "vacant" | "checked_in" | "checked_out"` (initial `"vacant"`), `people_in_room: int`, `luggage_out: bool`, `party_location: "in_room" | "in_hotel" | "out_of_building" | "departed" | None`, `departure: "none" | "likely" | "departed"`, `departed_at: datetime | None`, `checkout_confirmed: bool`, `cleaning: "ready" | "dirty" | "cleaning" | "cleaned"` (initial `"ready"`), `lock_online: bool = True`, `cameras_online: bool = True`
  - `HotelState`: `rooms: dict[str, RoomState]`, `transitions: list[Transition]`
  - `Transition`: `time`, `room`, `from_color`, `to_color`, `event_id`
  - `Effect`: `kind: "heads_up" | "release_cleaning" | "withdraw_cleaning" | "prompt_confirm"`, `room: str`, `time: datetime`
  - `new_hotel_state() -> HotelState`
  - `apply(state: HotelState, event: Event) -> list[Effect]` — mutates `state`; appends a `Transition` whenever the room's colour changes
  - `color(room: RoomState) -> str`, `markers(room: RoomState) -> list[str]` (completed in Task 5; in this task `color` returns `blue` / `yellow` / `green` only)

Rules for this task (spec 6.6):

| Event | Effect on room |
|---|---|
| `booking.created` | no change to room state (a future reservation must not disturb the guest currently in the room) |
| `booking.checked_in` | `booking="checked_in"`, ids from the event, `party_size=payload["party_size"]`, `people_in_room=party_size`, `party_location="in_room"`, `departure="none"`, `luggage_out=False`, `checkout_confirmed=False`, `cleaning="dirty"` |
| `camera.entered_room` | `people_in_room += people` capped at `party_size`; `party_location="in_room"` |
| `camera.left_room` | `people_in_room = max(0, people_in_room - people)`; `luggage_out \|= with_luggage`; when it reaches 0: `party_location="in_hotel"`, and if `luggage_out` → `departure="likely"`, effect `heads_up` |
| `camera.zone_seen` | `party_location="in_hotel"` if currently `out_of_building` |
| `camera.left_building`, `camera.vehicle_left` | `party_location="out_of_building"`; if `departure=="likely"` → `departure="departed"`, `party_location="departed"`, `departed_at=event.time`, effects `release_cleaning` and `prompt_confirm` |
| `camera.returned_building` | `party_location="in_hotel"` |
| `lock.guest_opened` | if `not checkout_confirmed`: `departure="none"`, `luggage_out=False`, `departed_at=None`, `people_in_room=max(people_in_room, 1)`, `party_location="in_room"`; effect `withdraw_cleaning` if departure was `likely` or `departed` |
| `desk.still_staying` | same reset as `lock.guest_opened` but `people_in_room` unchanged; effect `withdraw_cleaning` |
| `booking.checked_out` | `booking="checked_out"`, `checkout_confirmed=True`, `departure="departed"`, `party_location="departed"`, `departed_at` set if unset; effect `release_cleaning` if departure was not already `departed` |

Camera events are ignored (no state change, no effect) when `confidence < MIN_CAMERA_CONFIDENCE`, when the room's `booking != "checked_in"`, or when `event.party_id` differs from the room's `party_id`. Colour in this task: `yellow` if `departure=="departed"`; else `blue` if `booking=="checked_in"`; else `green` if `cleaning=="ready"`; else `yellow`.

- [ ] **Step 1: Write the failing tests** (helper `play(*events)` returns `(state, effects)`; helper `checked_in("302", size=2)` yields the two booking events)

```python
def test_early_departure_two_steps():
    s, fx = play(*checked_in("302", 2),
                 cam("left_room", "302", people=2, with_luggage=True))
    assert s.rooms["302"].departure == "likely" and color(s.rooms["302"]) == "blue"
    assert [f.kind for f in fx] == ["heads_up"]
    s, fx = play_on(s, cam("left_building", "302", with_luggage=True))
    assert color(s.rooms["302"]) == "yellow"
    assert [f.kind for f in fx] == ["release_cleaning", "prompt_confirm"]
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
    assert color(s.rooms["302"]) == "blue" and [f.kind for f in fx] == ["withdraw_cleaning"]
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
    assert [f.kind for f in fx] == ["release_cleaning"]
```

- [ ] **Step 2: Run to verify failure** — `python -m pytest backend/tests/test_engine_presence.py -q`.
- [ ] **Step 3: Implement `engine.py`** as one handler function per event type dispatched from `apply`; `apply` computes `color` before and after and records the `Transition`.
- [ ] **Step 4: Run tests** → PASS.
- [ ] **Step 5: Commit** — "add state engine presence and departure rules".

---

### Task 5: State engine — cleaning, confirmation, offline sources, markers

**Files:**
- Modify: `backend/app/engine.py`
- Test: `backend/tests/test_engine_board.py`

**Interfaces:**
- Consumes: Task 4's `apply`, `RoomState`
- Produces: final `color()` and `markers()`; `countdown_target(room: RoomState) -> datetime | None` = `departed_at + TURNAROUND_MINUTES` while yellow, else `None`

Additional rules (spec 6.6, 8):

| Event | Effect on room |
|---|---|
| `cleaning.started` | `cleaning="cleaning"` |
| `cleaning.finished`, `photo.failed` | `cleaning="cleaning"` (awaiting a passing photo) |
| `photo.passed` | `cleaning="cleaned"` |
| `lock.offline` / `lock.online` | `lock_online=False/True` |
| `camera.offline` / `camera.online` | for each room in `hotel.rooms_covered(payload["camera_id"])`: `cameras_online=False/True` |
| `lock.guest_opened`, `desk.still_staying` (extends Task 4) | if `cleaning` was `cleaning` or `cleaned`, it becomes `dirty` |
| `booking.checked_out` (extends Task 4) | leaves `cleaning` unchanged |

When a room has `checkout_confirmed` and `cleaning=="cleaned"`, the engine sets `cleaning="ready"`, `booking="vacant"`, clears `booking_id`, `party_id`, `party_size`, `departure="none"`, `departed_at=None`, `party_location=None`. This check runs after every event for that room, so either order of confirmation and photo works.

Final colour, first match wins: `grey` if `not lock_online`; `yellow` if `departure=="departed"`; `blue` if `booking=="checked_in"`; `green` if `cleaning=="ready"`; else `yellow`.

Markers: `away` — blue, `people_in_room==0`, `departure=="none"`. `likely_leaving` — `departure=="likely"`. `locks_only` — `not cameras_online`. `awaiting_confirmation` — `departure=="departed"` and `not checkout_confirmed`.

- [ ] **Step 1: Write the failing tests**

```python
def test_green_needs_confirmation_and_photo_in_either_order():
    base = [*checked_in("302", 2), cam("left_room", "302", people=2, with_luggage=True),
            cam("left_building", "302", with_luggage=True), hk("cleaning.started", "302")]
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
    s, fx = play(*checked_in("302", 2), cam("left_room", "302", people=2, with_luggage=True),
                 cam("left_building", "302", with_luggage=True), hk("cleaning.started", "302"),
                 lock("guest_opened", "302"))
    assert color(s.rooms["302"]) == "blue" and s.rooms["302"].cleaning == "dirty"
    assert fx[-1].kind == "withdraw_cleaning"

def test_still_staying_returns_to_blue():
    s, fx = play(*checked_in("302", 2), cam("left_room", "302", people=2, with_luggage=True),
                 cam("left_building", "302", with_luggage=True), desk("still_staying", "302"))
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
```

- [ ] **Step 2: Run to verify failure.**
- [ ] **Step 3: Extend `engine.py`** with the rules, final `color`, `markers`, `countdown_target`.
- [ ] **Step 4: Run all engine tests** — `python -m pytest backend/tests -q -k engine` → PASS (Task 4 tests still pass).
- [ ] **Step 5: Commit** — "add cleaning, confirmation, offline handling and markers to engine".

---

### Task 6: Bus, replay and movement retention

**Files:**
- Create: `backend/app/bus.py`
- Modify: `backend/app/store.py`
- Test: `backend/tests/test_bus.py`, `backend/tests/test_retention.py`

**Interfaces:**
- Consumes: `EventStore`, `engine.apply`, `engine.new_hotel_state`
- Produces:
  - `Bus(store: EventStore)`; `bus.state: HotelState`
  - `bus.publish(event: Event) -> list[Effect]` — appends to the store; if stored, applies to `bus.state` and calls each subscriber with `(event, effects)`; a duplicate returns `[]` and notifies nobody
  - `bus.subscribe(fn: Callable[[Event, list[Effect]], None]) -> Callable[[], None]` (returns an unsubscribe function)
  - `bus.replay() -> None` — rebuilds `bus.state` from `store.all()`; effects are discarded and subscribers are not called
  - `store.purge_movement(now: datetime, retention_days: int) -> int` — for each booking with a `booking.checked_out` event older than `retention_days`: writes one `departure_summary` row, then deletes that booking's `camera.*` events that carry its `party_id`; returns events deleted
  - Table `departure_summary(id PK, room_type, weekday int 0-6, party_size, likely_offset_min int | null, departed_offset_min int | null)` — offsets are minutes from `expected_checkout` (negative = early) of the first `camera.left_room` with luggage and of the first `camera.left_building` / `camera.vehicle_left`. No booking id, party id or room number.

- [ ] **Step 1: Write the failing tests**

```python
def test_publish_applies_and_notifies(bus):
    seen = []; bus.subscribe(lambda e, fx: seen.append((e.type, [f.kind for f in fx])))
    for e in checked_in("302", 2): bus.publish(e)
    bus.publish(cam("left_room", "302", people=2, with_luggage=True))
    assert seen[-1] == ("camera.left_room", ["heads_up"])

def test_duplicate_publish_changes_nothing(bus):                 # Review Focus 1
    for e in checked_in("302", 2): bus.publish(e)
    e = cam("left_room", "302", people=1, with_luggage=False)
    bus.publish(e); seen = []; bus.subscribe(lambda *a: seen.append(a))
    assert bus.publish(e) == [] and seen == []
    assert bus.state.rooms["302"].people_in_room == 1

def test_replay_equals_live_state(store):                        # Review Focus 5
    live = Bus(store)
    for e in full_day_scenario(): live.publish(e)
    fresh = Bus(store); fresh.replay()
    assert fresh.state.rooms == live.state.rooms

# tests/test_retention.py
def test_purge_keeps_summary_and_room_events_only(store):
    load(store, early_departure("302", checkout_at=T(8, day=10), expected=T(11, day=10)))
    assert store.purge_movement(now=T(9, day=18), retention_days=7) > 0
    types = {e.type for e in store.for_room("302")}
    assert not any(t.startswith("camera.") for t in types) and "booking.checked_out" in types
    row = store.departure_summaries()[0]
    assert row.room_type == "standard" and row.departed_offset_min < 0
    assert not hasattr(row, "booking_id")

def test_purge_leaves_recent_stays_alone(store):
    load(store, early_departure("302", checkout_at=T(8, day=10), expected=T(11, day=10)))
    assert store.purge_movement(now=T(9, day=12), retention_days=7) == 0
```

`full_day_scenario()` and `early_departure()` are test helpers in `backend/tests/scenarios.py` built from the event helpers; Task 8's simulator reuses the same shapes.

- [ ] **Step 2: Run to verify failure.**
- [ ] **Step 3: Implement `bus.py` and `store.purge_movement` / `store.departure_summaries`.** Replay after a purge must still produce correct colours: a checked-out booking's room state depends only on booking, lock, cleaning and photo events.
- [ ] **Step 4: Run tests** → PASS.
- [ ] **Step 5: Commit** — "add bus, replay and movement retention".

---

### Task 7: API, logins and roles, live updates

**Files:**
- Create: `backend/app/auth.py`, `backend/app/api.py`, `backend/app/main.py`
- Test: `backend/tests/test_api.py`

**Interfaces:**
- Consumes: `Bus`, `BookingService`, `engine.color/markers/countdown_target`, `config.settings`
- Produces (all JSON):
  - `POST /api/login` `{username, password}` → `{token, role}`; 401 on bad credentials. Token: JWT (HS256, 12 h) with `sub` and `role`. Passwords verified with `hashlib.scrypt` against `HOTEL_USERS`.
  - `POST /api/events` — header `X-Adapter-Key`; body is an `Event`. → `{stored: bool}`. 401 without the key; 422 for an invalid event (unknown type or room).
  - `GET /api/board` (either role) → `{rooms: [{room, floor, room_type, color, markers, booking_status, departed_at, countdown_target_at, party}]}` where `party` is `{size, location}` for `manager` and absent for `front_desk`.
  - `GET /api/rooms/{room}/timeline` (`manager` only; 403 for `front_desk`) → `[{time, type, summary, from_color, to_color}]`, newest first, from `store.for_room` joined with `state.transitions` on event id. `summary` is a plain sentence, e.g. "Whole party left the room with luggage".
  - `POST /api/bookings` (either role) `{room, party_size, expected_arrival, expected_checkout, flight_time?, has_vehicle?}` → booking; `POST /api/bookings/{id}/check-in`; `POST /api/bookings/{id}/check-out` (publishes with `via="desk"`). `BookingError` → 409. Check-in also returns 409 unless the room's colour is `green`, so a guest is never checked in to a room that is occupied, dirty or unknown.
  - `POST /api/rooms/{room}/confirm-checkout` (either role) — checks out the room's current booking with `via="desk_confirm"`; 409 unless the room has marker `awaiting_confirmation`.
  - `POST /api/rooms/{room}/still-staying` (either role) — publishes `desk.still_staying`; same 409 rule.
  - `WS /ws?token=…` — after each stored event sends `{type: "room", room: {...same shape as board...}}` for the affected room(s), with `party` included only for `manager`; closes with code 4401 for a bad token.
  - `main.create_app(database_url: str | None = None) -> FastAPI` — creates tables, builds `Bus`, calls `bus.replay()`, runs `store.purge_movement` once at startup.

- [ ] **Step 1: Write the failing tests** (`client` fixture = `TestClient(create_app("sqlite://"))`; helpers `login(role)` → auth headers, `post_event(e)`)

```python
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

def test_websocket_pushes_room_updates_by_role(client):
    with client.websocket_connect(f"/ws?token={token('front_desk')}") as ws:
        book_and_check_in(client, "302", 2)
        msg = ws.receive_json()
        assert msg["type"] == "room" and msg["room"]["room"] == "302" and "party" not in msg["room"]

def test_no_requests_without_login(client):
    assert client.get("/api/board").status_code == 401
```

- [ ] **Step 2: Run to verify failure.**
- [ ] **Step 3: Implement `auth.py`, `api.py`, `main.py`.** One module-level serializer `room_view(room: RoomState, role: str) -> dict` is used by the board, the WebSocket and nothing else builds that shape.
- [ ] **Step 4: Run the whole backend suite** — `python -m pytest backend/tests -q` → PASS.
- [ ] **Step 5: Commit** — "add API, roles and live updates".

---

### Task 8: Simulator

**Files:**
- Create: `backend/simulator/__init__.py`, `backend/simulator/journeys.py`, `backend/simulator/run.py`
- Test: `backend/tests/test_simulator.py`

**Interfaces:**
- Consumes: `events.Event`, the HTTP API from Task 7
- Produces:
  - `Step = tuple[timedelta, Event]` (offset from journey start)
  - Journey builders, each `(room: str, party_id: str, booking_id: str, party_size: int, start: datetime) -> list[Step]`, emitting lock and camera events only (bookings are made through the API by the runner):
    - `breakfast_and_back` — leaves without luggage, seen in `lift`, `lobby`, returns, card opens door
    - `day_out` — leaves without luggage, leaves building, returns hours later
    - `early_departure` — leaves with luggage, `lift`, `lobby`, leaves building; `vehicle_left` when `has_vehicle`
    - `load_car_and_return` — leaves with luggage, leaves building, returns, card opens door
    - `checkout_at_desk` — leaves with luggage, `lobby`; the runner then calls the check-out API
  - `simulated_cleaner(room, start) -> list[Step]` — `lock.staff_opened`, `cleaning.started`, `cleaning.finished`, `photo.failed` (one time in five, seeded), `photo.passed`
  - `with_noise(steps, rng: random.Random) -> list[Step]` — drops ~5 % of `camera.zone_seen`, inserts an occasional `camera.track_lost`, re-sends ~3 % of events with the same id
  - `day_plan(seed: int, start: datetime) -> list[Step]`-like schedule for 20 rooms mixing the journeys, plus one `lock.offline`/`lock.online` pair and one `camera.offline`/`camera.online` pair for `cam-floor-4`
  - CLI: `python -m simulator.run --url http://localhost:8000 --speed 60 --seed 1` — logs in as front desk to create and check in bookings, posts events with `X-Adapter-Key`, sleeps `offset / speed`; reacts to `release_cleaning` by reading the board and starting `simulated_cleaner` for yellow rooms; calls `confirm-checkout` for rooms marked `awaiting_confirmation` after a simulated 5-minute delay.

- [ ] **Step 1: Write the failing tests**

```python
def test_each_journey_ends_in_the_expected_colour():
    expected = {breakfast_and_back: "blue", day_out: "blue", load_car_and_return: "blue",
                early_departure: "yellow", checkout_at_desk: "blue"}
    for journey, colour in expected.items():
        s, _ = play(*checked_in("302", 2), *events_of(journey("302", PID, BID, 2, T(7))))
        assert color(s.rooms["302"]) == colour, journey.__name__

def test_noise_is_seeded_and_never_breaks_the_engine():
    a = with_noise(early_departure("302", PID, BID, 2, T(7)), random.Random(1))
    b = with_noise(early_departure("302", PID, BID, 2, T(7)), random.Random(1))
    assert a == b
    for seed in range(50):
        steps = with_noise(early_departure("302", PID, BID, 2, T(7)), random.Random(seed))
        s, _ = play(*checked_in("302", 2), *events_of(steps))
        assert s.rooms["302"].people_in_room >= 0

def test_full_simulated_day_returns_departed_rooms_to_green(client):
    run_day(client, seed=1, speed=float("inf"))       # runner with sleeping disabled
    rooms = client.get("/api/board", headers=login("manager")).json()["rooms"]
    assert {r["color"] for r in rooms} <= {"blue", "green"}
    assert sum(r["color"] == "green" for r in rooms) >= 5
```

`run_day(client, seed, speed)` is the runner's core loop taking any object with `.post` / `.get`, so the test drives it with `TestClient` and the CLI with `httpx.Client`.

- [ ] **Step 2: Run to verify failure.**
- [ ] **Step 3: Implement the journeys, noise, cleaner, `run_day` and the CLI wrapper.**
- [ ] **Step 4: Run tests** → PASS.
- [ ] **Step 5: Commit** — "add simulator".

---

### Task 9: Dashboard

**Files:**
- Create: `frontend/` (Vite React-TS template), `frontend/src/api.ts`, `useBoard.ts`, `Login.tsx`, `Board.tsx`, `RoomCard.tsx`, `RoomPanel.tsx`, `PartyList.tsx`, `App.tsx`, `frontend/src/*.test.tsx`
- Modify: `frontend/vite.config.ts` (proxy `/api` and `/ws` to `http://localhost:8000`)

**Interfaces:**
- Consumes: Task 7's HTTP and WebSocket contract
- Produces:
  - `type RoomView = { room: string; floor: number; room_type: string; color: "blue"|"yellow"|"green"|"grey"; markers: string[]; booking_status: string; departed_at: string|null; countdown_target_at: string|null; party?: { size: number; location: string } }`
  - `api.login(username, password): Promise<{token, role}>`, `api.board()`, `api.timeline(room)`, `api.confirmCheckout(room)`, `api.stillStaying(room)`, `api.connect(onRoom: (r: RoomView) => void): () => void` (reconnects with backoff 1 s → 10 s and refetches the board on reconnect)
  - `useBoard(): { rooms: RoomView[]; connected: boolean }`

Screen rules:

- Board: 5 rows (floor 5 at top) × 4 columns. Each card shows the room number, room type, a colour block, the colour in words (so colour is never the only signal), and markers as small labels: "Away", "Likely leaving", "Locks only", "Confirm checkout?".
- Yellow cards show a countdown to `countdown_target_at` (mm:ss, updated each second) and "Overdue by …" in a warning style once past it.
- A header shows counts per colour and a "Reconnecting…" notice when `connected` is false.
- Clicking a card opens `RoomPanel`: Confirm checkout / Still staying buttons when the marker `awaiting_confirmation` is present; the timeline for `manager`; a 409 from either button shows "This room no longer needs confirmation" and refreshes.
- `PartyList` (manager only): one row per checked-in room — "Room 302 · 2 guests · Out of the building" — grouped by location.
- The token is kept in `sessionStorage`; a 401 returns to the login screen.

- [ ] **Step 1: Scaffold**

```powershell
npm create vite@latest frontend -- --template react-ts
```
```powershell
npm --prefix frontend install; npm --prefix frontend install -D vitest @testing-library/react @testing-library/user-event jsdom
```

- [ ] **Step 2: Write the failing tests**

```tsx
test("room card shows colour in words, markers and countdown", () => {
  vi.setSystemTime("2026-12-22T08:10:00Z");
  render(<RoomCard room={view({ room: "302", color: "yellow",
    markers: ["awaiting_confirmation"], countdown_target_at: "2026-12-22T08:45:00Z" })} />);
  expect(screen.getByText("302")).toBeVisible();
  expect(screen.getByText(/left — cleaning/i)).toBeVisible();
  expect(screen.getByText("Confirm checkout?")).toBeVisible();
  expect(screen.getByText("35:00")).toBeVisible();
});

test("overdue countdown says so", () => {
  vi.setSystemTime("2026-12-22T09:00:00Z");
  render(<RoomCard room={view({ color: "yellow", countdown_target_at: "2026-12-22T08:45:00Z" })} />);
  expect(screen.getByText(/overdue by 15:00/i)).toBeVisible();
});

test("board lays out 20 rooms with floor 5 first", () => {
  render(<Board rooms={twentyRooms()} onSelect={() => {}} />);
  const cards = screen.getAllByRole("button");
  expect(cards).toHaveLength(20);
  expect(cards[0]).toHaveTextContent("501");
});

test("useBoard merges a pushed room update", async () => {
  const { result, push } = renderBoardHook(twentyRooms());
  push(view({ room: "302", color: "yellow" }));
  await waitFor(() => expect(result.current.rooms.find(r => r.room === "302")!.color).toBe("yellow"));
});

test("front desk gets no party list or timeline", () => {
  render(<App initialSession={{ role: "front_desk", token: "t" }} />);
  expect(screen.queryByText(/guests in house/i)).toBeNull();
});
```

Colour wording: blue "Guest staying", yellow "Left — cleaning", green "Ready", grey "Unknown — lock offline".

- [ ] **Step 3: Run to verify failure** — `npm --prefix frontend test -- --run`.
- [ ] **Step 4: Implement the components** to the screen rules. Plain CSS, no component library; colour contrast at least 4.5:1 for text on each colour block.
- [ ] **Step 5: Run tests** → PASS; `npm --prefix frontend run build` → succeeds.
- [ ] **Step 6: Commit** — "add live room board dashboard".

---

### Task 10: End-to-end demo run and README

**Files:**
- Create: `README.md`

- [ ] **Step 1: Write `README.md`** with: what the demo shows; setup (copy `backend/.env.example` to `backend/.env`); the three commands below; the colour and marker legend; where the dev logins are (in `.env.example`, not repeated in the README).

```powershell
backend/.venv/Scripts/python -m uvicorn app.main:app --app-dir backend --port 8000
```
```powershell
npm --prefix frontend run dev
```
```powershell
backend/.venv/Scripts/python -m simulator.run --url http://localhost:8000 --speed 60 --seed 1
```

- [ ] **Step 2: Run all three and verify in the browser as manager:**
  - all 20 rooms start green, then turn blue as bookings check in;
  - an early-departure room shows "Likely leaving", then turns yellow with a running countdown and "Confirm checkout?";
  - it turns green only after both confirmation and the photo pass;
  - a `load_car_and_return` room goes yellow and back to blue;
  - floor 4 shows "Locks only" during the camera outage, and one room goes grey during the lock outage;
  - the room timeline lists the events behind each colour change.
- [ ] **Step 3: Stop and restart the backend mid-run**; the board after restart matches the board before.
- [ ] **Step 4: Log in as front desk**; no guest list, no timeline, confirmation buttons work.
- [ ] **Step 5: Run every test** — `python -m pytest backend/tests -q` and `npm --prefix frontend test -- --run` → all PASS.
- [ ] **Step 6: Commit** — "add README and verify demo".
