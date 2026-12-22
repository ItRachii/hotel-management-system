# Hotel Room Turnover System — Design

Date: 2026-12-22
Status: awaiting owner approval

## 1. Intent and why

Boutique hotels lose hours of sellable room time every day because nobody
knows a guest has left until official checkout. Housekeepers walk the
floors knocking on doors, rooms vacated at 8 am sit dirty until noon, and
arriving guests wait in the lobby until 3 pm.

This system works out, in real time, which rooms have been vacated, sends
cleaners there at once, verifies the room is ready, updates the booking
system, and offers the room to waiting guests. It uses only what hotels
already have: smart door locks and standard security cameras in shared
areas.

Reference hotel for the first build: 5 floors x 4 rooms = 20 rooms.

## 2. Goals, non-goals, anti-goals

**Goals**

1. A live room board: every room is blue (guest still checked in), yellow
   (guest left with luggage, cleaning countdown running), green (cleaned,
   photo-checked, ready), or grey (data source offline, state unknown).
2. Early departures are detected hours before official checkout and
   cleaners get a push notification immediately.
3. Guest parties are followed through the building (room -> corridor ->
   lift -> lobby -> exit / parking) so the system can tell "in room", "in
   the hotel", "out of the building" and "departed" apart.
4. Faces are masked so that no person's identity is exposed (section 7).
5. A cleaner's photo of the finished room is checked by AI against that
   room's item list; missing items are flagged before the room turns green.
6. Waiting guests are offered early check-in on their phone for the room
   predicted to be ready first.
7. The owner sees checkout peaks by hour and a suggested cleaner count per
   shift.
8. The booking record is updated when a room is vacated and when it is
   ready.

**Non-goals (first version)**

- Payments, pricing, channel management, restaurant or spa.
- Multiple properties.
- In-room sensors of any kind.
- Replacing an existing booking system; we keep our own small booking
  module behind an interface so a real one can be connected later.

**Anti-goals (failure even if it technically works)**

- A cleaner is sent into a room where a guest is still present.
- A room shows green when it is not actually ready.
- Any screen, stored image or record lets staff identify or follow a named
  individual by their face.
- A camera inside a guest room.

## 3. Constraints

- Inputs are limited to: booking data, smart door lock events, cameras in
  shared areas (corridors, lifts/stair landings, lobby, entrance, parking
  gate), and the cleaner's phone camera for the room photo.
- No real hardware is available at the start. Everything must run on
  simulated events, and real devices must plug in later without changing
  the rest of the system.
- Decisions that affect a guest's stay (checking them out) are confirmed
  by a person at first.

**Scope of the first build (assistant's call):** a working demonstration
on simulated data, for the owner to evaluate. It has logins and roles but
is not hardened for live hotel operation. No pilot hotel is assumed. Build
steps 9-11 (real locks, real cameras, trained models) are outside the
first implementation plan and get their own plan once a hotel and its
equipment are known.

**Assumption to verify before step 9:** the simulated lock events assume
online locks that report card type, door open/close and a heartbeat in
real time. Many hotel locks report less. If the pilot hotel's locks cannot
report a door closing or a guest leaving, the camera at the door carries
that signal instead and the rules in 6.6 are re-checked.

## 4. Approaches considered

| Approach | First result | Trade-off |
|---|---|---|
| A. Simulated hotel first | Whole product working end to end on scripted lock and camera events; photo check real from day one | Tracking on real video comes later |
| B. Camera AI first | Proof that tracking works on real footage | Nothing usable for weeks; needs real footage up front |
| C. Locks only, cameras later | Fastest working product | Cannot tell "out for breakfast" from "gone" |

**Chosen: A** (assistant's recommendation; owner did not object and then
extended the camera scope). The camera pipeline is built as a separate
service that emits the same events the simulator emits, so it replaces the
simulator source by source.

## 5. How it fits together

```
Booking module ──┐
Door locks ──────┤                         ┌─> Manager dashboard (web)
Camera tracking ─┼─> Event log ─> Room &   ├─> Housekeeping app (phone)
Room photo ──────┘      │         party    ├─> Guest early check-in page
                        │         state    └─> Booking module update
                        └─> history ─> prediction & analytics
```

Every source produces small timestamped events. One engine turns events
into the current state of each room and each guest party. All three
user-facing sides read that state and nothing else.

## 6. The parts

### 6.1 Event log

- One event shape: time, source, type, room or zone, booking id (if
  known), party id (if known), confidence, details.
- Append-only, so any day can be replayed and the history can train the
  prediction models.
- Retention (assistant's call): room-level events (lock, cleaning, photo
  check, state changes) are kept. Party movement events are kept in full
  only until a configurable number of days after checkout (default 7, for
  dispute handling). After that the zone-by-zone trail is deleted and only
  a summary with no booking link remains: room type, weekday, party size,
  and the times of the departure signals relative to official checkout.
  That summary is what the prediction models train on.
- Live updates are pushed to the apps as events arrive.

### 6.2 Simulator

- Plays scripted guest journeys against the 20-room hotel: arrive, check
  in, go to breakfast and return, go out for the day, leave early with
  luggage, leave at official checkout, leave luggage-less and come back.
- Emits exactly the events the real lock and camera adapters will emit,
  including noise: missed detections, a lost track, a lock going offline.
- Can run faster than real time for demos and tests.

### 6.3 Booking module

- Rooms, room types, reservations, party size, expected arrival and
  checkout times, optional flight time, optional vehicle.
- Actions: check in, check out, mark room ready, assign early check-in.
- Sits behind an interface so a commercial booking system can replace it.

### 6.4 Door lock adapter

- Events: opened with guest card, opened with staff card (which staff
  member), door opened / closed, lock offline / online.
- A staff card opening a room with an assigned cleaning task starts that
  task automatically.

### 6.5 Camera tracking service

Purpose: follow each guest party through shared areas without knowing who
anyone is.

Pipeline, per camera:

1. Detect people and luggage in each frame.
2. Mask faces immediately (section 7) before a frame is stored, shown or
   passed on.
3. Follow each person within that camera's view.
4. Build a short-lived appearance signature from clothing and body shape,
   never from the face.
5. Match people between cameras using that signature plus a map of which
   camera leads to which and how long the walk takes (a person leaving the
   floor-3 corridor can only appear next at the lift or stairs within a
   plausible time).

Linking a tracked person to a room:

- When a room's lock opens and a person appears at or disappears through
  that door, that track is attached to the room's party.
- Staff are anchored the same way from staff card events and are excluded
  from guest logic.
- People never linked to a room (visitors, deliveries) are counted
  anonymously and their signatures discarded within minutes.

Events it emits:

- party member left room / entered room, with or without luggage
- party seen in zone (corridor, lift, lobby, restaurant door, entrance,
  parking)
- party left building / returned to building
- vehicle left parking (only if the guest registered a vehicle)
- track lost / camera offline

Only events leave this service. Video does not.

### 6.6 Room and party state engine

Each party has a location state: in room, in hotel, out of building,
departed.

Each room has a board colour derived from booking, party and cleaning
state:

- **Blue** — checked in, not departed. Sub-marker "away" when the whole
  party is out of the room without luggage; stay-over service may be
  offered then.
- **Yellow** — departed, room dirty. Reached in two steps:
  1. *Likely leaving*: whole party left the room with luggage. Cleaners
     get a heads-up; the room is queued but not yet released.
  2. *Departed*: the party then left the building (or the vehicle left,
     or the guest checked out at the desk or on their phone). The
     countdown starts and the cleaning task is released.
  A guest card opening the room again at any point returns it to blue and
  withdraws the task.
- **Green** — cleaned and photo check passed.
- **Grey** — the room's lock is offline; the system says "unknown" rather
  than guessing. A grey room is never released for cleaning or turned
  green automatically; a manager can do either by hand.

**Cameras offline (assistant's call):** the room keeps its colour and
shows a "locks only" marker. In that mode a room becomes departed only
when the guest checks out at the desk or on their phone, or when official
checkout time has passed and the front desk confirms. One dead corridor
camera affects only the rooms it covers.

**Confirmation (assistant's call):** the front desk sees a "Room 302
departed — confirm checkout?" prompt. One tap checks the guest out in the
booking module.

- Cleaning may start on the departed signal, before the tap.
- A room turns green, and may be promised to a waiting guest, only after
  checkout is confirmed.
- An unanswered prompt is escalated to the manager after a configurable
  delay.
- If the answer is "still staying", the room returns to blue, any work
  done counts as stay-over service, and the case is logged against the
  departure score.
- Automatic confirmation is a later option once accuracy is proven.

Every state change records which events caused it, shown as a timeline on
the room.

### 6.7 Prediction

- **Departure score (live):** starts as a points score from the signals
  above plus context (checkout day, flight time, time of day, party size).
  Once a few months of confirmed outcomes exist, it is replaced by a
  trained model on the same inputs.
- **Ready-time estimate:** for each yellow room, time until green =
  queue wait + typical cleaning time for that room type and cleaner,
  learned from history.
- **Checkout forecast:** expected checkouts per hour for coming days from
  history (weekday, stay length, booking type), feeding the staffing view.

### 6.8 Housekeeping dispatch

- Task types: checkout clean, stay-over service, re-check after a failed
  photo, maintenance report.
- Priority: room with a guest waiting or arriving soonest first, then
  early check-in requests, then the rest.
- Assignment: by floor and current workload among cleaners on shift.
- Hard rules: no task is released for a room whose party is in the room;
  stay-over tasks are withdrawn if the party returns.
- Countdown: each yellow room has a target turnaround time; overdue rooms
  alert the manager.

### 6.9 Room photo check

- Each room type has an item list (for example: 2 bath towels, 2 hand
  towels, coffee pot, kettle, 2 cups, remote, made bed).
- The cleaner takes one photo (two if the bathroom is separate) before
  leaving. A vision AI model compares the photo with the list and returns
  what is missing or uncertain.
- Missing items: the cleaner is told within seconds and retakes the photo
  after fixing. Passed: room turns green and the booking module is told
  the room is ready.
- A cleaner or manager can override with a reason, which is logged.

### 6.10 Housekeeping app (phone, installable web app)

- My tasks in priority order, each with room, task type, countdown and
  notes.
- Push notification when a room is released or a heads-up is raised.
- Start / finish, photo capture, result of the photo check, report damage
  or lost property.

### 6.11 Manager dashboard (web)

- Floor board: 5 floors x 4 rooms in the four colours, with the "away"
  marker and countdowns.
- Guest list: who is checked in, who is in their room, in the hotel, out
  of the building. Shown as party labels ("Room 302, 2 guests"), never as
  video or faces.
- Departure confirmations, arrivals and departures for the day.
- Per-room timeline explaining every state change.
- Alerts: overdue cleaning, failed photo check, source offline.
- Weekly analytics: checkouts by hour, turnaround times, hours of room
  time recovered, suggested cleaners per shift.

### 6.11a Front desk view (assistant's call)

A second role in the same web dashboard, without the party location list.

- Today's arrivals and departures; check in, check out.
- "Departed — confirm checkout?" prompts. The prompt names the room only.
- Mark a guest as "arrived early, waiting", which sends the early
  check-in link.

### 6.12 Guest page (early check-in and self-checkout)

- The same link lets a checked-in guest check out from their phone, which
  counts as a confirmed departure.
- A link sent by text message to guests who have arrived early; no app.
- Shows the offer: "Room 204 will be ready at about 11:40 — accept early
  check-in?" based on the ready-time estimate for a room of the booked
  type. Only rooms with a confirmed checkout are offered.
- Accepting reserves that room and raises its cleaning priority; the
  guest is told when it turns green.

## 7. Privacy

- **Face masking:** faces are detected and blurred inside the camera
  service before any frame is saved, displayed or used for matching.
  Unmasked frames are never written anywhere.
- **Matching without faces:** people are matched between cameras by
  clothing and body shape only. No face recognition, ever.
- **No names on tracks:** a track is linked to a room party, not to a
  named person. Screens show party labels.
- **Short life:** appearance signatures are deleted when the party checks
  out; unlinked people's signatures within minutes. The movement trail is
  deleted a few days after checkout (section 6.1).
- **No video in the apps:** the dashboard works from events. Existing CCTV
  viewing stays in the hotel's existing security system.
- **Access:** party location is visible to the manager role only;
  cleaners see only room state and their tasks.
- **Notice:** guests are told at check-in that movement in shared areas is
  tracked anonymously.

Note for the owner: masking faces hides identity from people looking at
the system, but following a room's party through the building is still
personal data under most privacy laws. The deletion, access and notice
rules above are part of the design for that reason and should be reviewed
against the law where the hotel operates.

## 8. Failure handling

- Every lock and camera reports a heartbeat. A silent source lowers
  confidence, and rooms depending on it go grey.
- A lost track does not change a room's colour on its own; the lock and
  the next sighting settle it.
- With cameras down, the system still works on locks and booking data
  alone ("locks only" mode in 6.6), with later (less early) departure
  detection.

## 9. Build order

Each step is usable on simulated data.

1. Event log, simulator, booking module.
2. Room and party state engine.
3. Manager dashboard with the live board.
4. Housekeeping app, dispatch, push notifications, countdown.
5. Room photo check.
6. Departure score, front-desk confirmation, ready-time estimate.
7. Guest early check-in page.
8. Analytics and staffing view.
9. Real lock adapter.
10. Camera tracking service on real footage, replacing simulated camera
    events.
11. Trained prediction models once history exists.

## 10. Technology (assistant's calls, not owner decisions)

- Backend: Python with FastAPI; PostgreSQL for the event log and state;
  live updates over WebSockets.
- Front ends: React; housekeeping app as an installable web app with web
  push; guest page as a plain mobile web page.
- Camera service: Python; open-source person and luggage detection,
  in-camera tracking, body re-identification, and a face detector for
  blurring.
- Room photo check: a Claude vision model through the Claude API.
- Text messages: a standard SMS provider, stubbed in the simulator.

## 11. Left to the builder

- Database schema and exact event type names.
- Thresholds: minutes, score weights, turnaround targets (configurable
  per hotel).
- Camera adjacency map format.
- Visual design of the three front ends, within the colour scheme above.
- Test scenarios for the simulator.
