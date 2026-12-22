# Plan 1: decisions made during the build, and what was left open

Plan 1 (core and live board) was built task by task, each task reviewed, then
the whole branch reviewed once more. This page records every decision taken
during the build that the plan or the design did not already settle, and every
issue a reviewer raised that was deliberately not fixed. It exists so that
plans 2 to 4 start from the real state of the code.

Final state: 375 backend tests and 55 dashboard tests pass. Tested on Python
3.14 and Node 24 only. The PostgreSQL path has never been run.

## Decisions

Each line says what was decided, why, and what it costs if it was the wrong call.

### Setup

- **Python 3.14 instead of the plan's 3.12.** It is what was installed. The
  PostgreSQL driver is an optional extra so it cannot block an install. Cost
  if wrong: a dependency without 3.14 support.
- **Commit trailers name the model that wrote each commit.** Cosmetic.

### Room rules (the state engine)

- **A sighting of the party leaving the building, for a room already marked
  departed, changes nothing.** The plan's table would have moved the party's
  location backwards. No cost.
- **A camera sighting of guests re-entering their room, while the room is
  likely leaving or departed and not yet confirmed, turns it blue again and
  withdraws the cleaning.** The design's worst outcome is a cleaner sent into
  an occupied room. Cost: one false sighting withdraws a cleaning task, which
  the next real signal restores.
- **"Still staying" withdraws cleaning only if a departure was in progress.**
- **The "left with luggage" flag clears when the whole party is back in the
  room.** Cost: a slightly later heads-up on the next real departure.
- **When a room is released as vacant, the head count, luggage flag and
  confirmation flag are cleared too.** The plan's list left them out. No cost.
- **A confirmed checkout is final.** A guest sighting after it is ignored,
  because their card no longer works. Cost: a guest checked out by mistake
  must be checked in again at the desk. Plan 2 should raise an alert in this
  case; today it is silent.
- **"Cleaning finished" and photo results count only while a cleaning is under
  way.** A stale photo from an earlier clean must not turn a room green. Cost:
  a photo sent without "cleaning started" is ignored.
- **A checkout event for a room that is not checked in, or for a different
  booking than the room's current one, is ignored.**
- **`booking.created` changes no room state; `booking.checked_in` carries the
  party size.** Otherwise a future booking would overwrite the in-house guest.
- **Check-in is refused unless the room is green.**

### Movement data and retention

- **The purge writes one fact onto the kept checkout record: the room's
  cleaning status at checkout (dirty, cleaning, cleaned).** Without it, a
  board rebuilt after a purge showed a cleaned room as yellow. It is not
  movement data. Cost: one sanctioned change to an otherwise append-only log.
- **Purge logic lives in `retention.py`, not the event store.**
- **Departure summaries get a random id and no room, booking or party
  reference.** A summary can still often be matched to a kept checkout record
  by room type, weekday and party size. Accepted for now; see "Privacy gaps".
- **Summary times use only confident camera sightings.** A late sighting for
  an already-summarised stay is deleted without a second summary.
- **Summary times describe the final departure**: the first luggage sighting
  after the party's last return to the room, and the first building exit at or
  after it. The plan took the first exit of the whole stay, so a dinner trip
  the evening before would have been recorded as the departure. Purged rows
  cannot be rebuilt, so this had to be right before any real data. Cost: the
  definition may change once more before plan 3.
- **The purge runs at startup and then every hour while the server runs**
  (`PURGE_INTERVAL_MINUTES`). The plan only ran it at startup, so a server
  left running never deleted anything. Cost: one background task.
- **Retention and timing settings have bounds**, so a typo such as a negative
  retention period fails at startup and cannot delete everything.

### API, logins and live updates

- **Devices may submit only lock, camera, cleaning and photo events.** Booking
  and desk events come only from the logged-in endpoints.
- **An empty device key rejects every device request.**
- **Device events dated more than 24 hours ahead are refused**, and ids must
  be short and printable. Cost: an old database holding an id outside the
  pattern stops the server starting; resetting the database clears it.
- **A booking is saved before its event is published.** If the publish fails
  the request returns an error and the two can disagree. Accepted for a
  demonstration build; no repair mechanism.
- **The front desk does not receive the "Away" and "Likely leaving" labels.**
  They reveal when a party is out of its room, and the design gives party
  location to the manager only. Cost: the front desk loses the "likely
  leaving" heads-up. Restoring it is a one-line change.
- **The live connection sends the login token as its first message, not in
  the address.** The address is written to the server log, and a manager
  token is valid for 12 hours. The server answers "ready" before the
  dashboard fetches the board.
- **The interactive API documentation pages are switched off.**
- **Tests never depend on a developer's local settings file.**

### Simulator and demo

- **The simulator stamps events with the real time it sends them; its speed
  only shortens the waits.** The countdown in the browser runs on the real
  clock. To see "Overdue" in a demo, shorten the cleaning target in the
  settings file and slow the simulator; the README gives the recipe.
- **The simulator reads its login and device key from the server's settings
  file** when they are not given on the command line or in the environment.
- **A departure someone else already confirmed is not a simulator error**, and
  after a server restart the simulator logs in again once.

## Left open

None of these blocks the demo. Reviewers raised each one; it was not fixed.

### Privacy gaps (decide before any real guest data)

- The 7-day deletion does not remove: door-lock records that carry the stay's
  reference; the bookings table; camera sightings of a stay that was never
  checked out, or whose party matches no booking.
- A departure summary can often be matched back to a checkout.
- The front-desk connection still receives a message for every event on a
  room. It shows that something happened and when, not where the party is.
- A live connection stays open after its token expires and keeps its role. A
  removed user keeps access until their token expires.
- Face masking is not built. There is no camera pipeline in this plan.
- Tracking a room's party is still personal data under most privacy laws.

### For plan 2 (housekeeping and dispatch), before any dispatch code

- A party that comes back into the building, but not yet to its room, leaves
  the room released for cleaning.
- "Release cleaning" is raised for a grey (lock offline) room. The design says
  a grey room is never released automatically. Nothing acts on it yet.
- In "locks only" mode a room already likely leaving still becomes departed
  on an entrance-camera sighting. The design says desk only.
- Confirm-checkout and check-in decide on the room's state and then act a
  moment later, outside the lock. A guest card in between is missed.
- `api.py` (467 lines) mixes role views, timeline wording, input checks,
  routes and the live connection. Split it before adding routes.
- No route lists bookings, so the front-desk arrivals and departures view
  from the design is not built.

### For plan 3 (prediction), before any real data

Settle the summary definition in one go:

- Desk-only stays are never marked as summarised, so a very late camera
  sighting creates a first summary row.
- Sightings after the checkout record do not count, so a desk checkout
  followed by leaving gives no "left the building" time.
- "Still staying" is not treated as a return.
- An "entered room" sighting with zero people counts as a return.

### Smaller items

- After a purge, a still-yellow room counts down from the checkout time, and
  open dashboards are not told.
- The room timeline reads the whole event log on every request, and the
  engine's list of past transitions grows without limit.
- The countdown uses the browser's clock against server times.
- An unknown booking id or unknown room in a booking returns "conflict"
  where "not found" or "invalid" would be clearer.
- There is no overall limit on request size, no login rate limit, no HTTPS
  and no origin policy. The design says this build is not hardened.
- A client that disconnects at the instant the server says "ready" leaves a
  traceback in the server log. Nothing leaks.
- The dashboard has no timeout if "ready" never arrives, and a board that
  keeps failing to load shows only "Loading rooms…" and "Reconnecting…".
- Below 1100 px the room panel covers the right-hand cards.
- Simulator: a run stopped during an outage leaves that room grey until the
  database is reset; Ctrl+C prints no summary.
- The in-memory database used by tests shares one connection across threads.
- `.env.example` ships a known device key and dev passwords, labelled
  dev-only. Change them before any shared deployment.
- Dependency versions have lower bounds only; there is no lock file for the
  backend.

### Not checked

- "Still staying" has never been clicked in a live run; it is covered by
  tests only. The same goes for the "no longer needs confirmation" message
  and the overdue style.
- The declared minimum versions (Python 3.12, Node 22) were never run.
- PostgreSQL was never run.
