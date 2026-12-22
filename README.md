# Hotel room turnover: live room board demo

This system works out from door locks and cameras in shared areas which hotel
rooms have been vacated, and shows it on a live board of 20 rooms. In the demo,
a simulator plays a day: parties check in, pop out, load the car and come back,
or leave early, and a simulated cleaner turns the empty rooms around.

**This build is simulated.** There are no real cameras, locks or cleaners, no
video is processed and no face masking runs yet.

The privacy position it is designed towards: no cameras in guest rooms; faces
masked before anything is stored; people tracked as a room's party ("Room 302,
2 guests"), not by name; party locations shown to the manager only. The movement
trail of a stay checked out more than 7 days ago is deleted when the server
starts and then every hour (by default) while it runs.

That deletion does not remove everything. These are kept:

- door-lock records, which carry the stay's reference;
- the bookings table;
- camera sightings of a stay that was never checked out;
- an anonymous departure summary per stay, which can often be matched back to a
  checkout by room type, weekday and party size.

## Prerequisites

Tested with Python 3.14 and Node.js 24. The declared minimums are lower, and
untested: Python 3.12; Node.js 22.22.2 in the 22 line, 24.15.0 in the 24 line,
or 26.

All commands are for PowerShell and are run from the repository root.

## First-time setup

```powershell
python -m venv backend/.venv
backend/.venv/Scripts/python -m pip install -e "backend[dev]"
npm --prefix frontend install
Copy-Item backend/.env.example backend/.env
```

## Run the demo

Use three terminals, in this order.

Terminal 1, the server:

```powershell
backend/.venv/Scripts/python -m uvicorn app.main:create_app --factory --app-dir backend --port 8000
```

Terminal 2, the dashboard. Open http://localhost:5173 and sign in.

```powershell
npm --prefix frontend run dev
```

Terminal 3, the simulator. Start it once you are signed in.

```powershell
backend/.venv/Scripts/python -m simulator.run --url http://localhost:8000 --speed 60 --seed 1
```

At `--speed 60`, one simulated minute passes each second, and the day takes
about three and a half minutes. The simulator takes its login and adapter key
from `backend/.env`.

## Logging in

The dev logins are `manager` and `frontdesk`; their passwords are in the comments
of `backend/.env.example`. The manager also sees the "Guests in house" list and
each room's timeline. The front desk sees only the board and the confirmation
buttons.

## What the board shows

| Colour | Words on the card | Meaning |
| --- | --- | --- |
| Blue | Guest staying | Checked in and not departed. |
| Yellow | Left — cleaning | The guest has left and the room is not ready. |
| Green | Ready | Vacant and ready: checkout confirmed and the room photo passed. |
| Grey | Unknown — lock offline | The door lock is offline, so the system does not guess. |

| Marker | Meaning |
| --- | --- |
| Away | Everyone is out of the room, without luggage. Manager only. |
| Likely leaving | Everyone has left the room with luggage. Manager only. |
| Confirm checkout? | The party appears to have departed. Open the room and choose "Confirm checkout" or "Still staying". |
| Locks only | The camera covering this room is offline. |

A yellow card counts down ("Ready due in") to 45 minutes after departure, then
shows "Overdue by".

## What to watch for

At `--speed 60`, times are counted from the moment the simulator starts.

1. Before it starts, all 20 rooms are green. In the first five seconds they turn
   blue as parties check in.
2. From about 6 to 16 seconds one lock is offline: that room is grey.
3. From about 10 to 38 seconds the floor 4 camera is offline: rooms 401 to 404
   show "Locks only".
4. Early departures show "Likely leaving", then turn yellow with a countdown and
   "Confirm checkout?". The simulated front desk confirms after about five
   seconds. The room turns green only once checkout is confirmed and the photo
   check has passed.
5. A party that loads the car and comes back goes yellow, then blue again.
6. As manager, click a room to see the events behind each colour change.

To press "Confirm checkout" or "Still staying" yourself, run the simulator with
a lower speed such as `--speed 6`, which leaves about 50 seconds.

### Seeing "Overdue"

The countdown runs on the real clock, so at 45 minutes it never runs out during
a demo. To see it:

1. In `backend/.env`, set `TURNAROUND_MINUTES=1`.
2. Stop the server, reset the database (below) and start the server again.
3. Run the simulator with `--speed 20`. Cleaning then takes more than a minute,
   and the day about ten minutes. (At `--speed 60` rooms are ready before they
   are due.)

## Run the tests

```powershell
backend/.venv/Scripts/python -m pytest backend/tests -q -W error
npm --prefix frontend test -- --run
npm --prefix frontend run build
```

## Reset

The database is `hotel.db` in the folder the server was started from (here, the
repository root). Stop the server, then:

```powershell
Remove-Item hotel.db
```

Reset before each new simulator run, or it skips the rooms still occupied.

## Known limits

- Simulated data only. The PostgreSQL path is untested.
- Restarting the server signs everyone out unless `JWT_SECRET` is set in
  `backend/.env`.
- The simulator stops if it cannot reach the server. Reset and start it again.
- A run stopped during an outage leaves a room grey, or floor 4 on "Locks only",
  until reset.
- The front desk arrivals list, housekeeping app, predictions and guest page are
  later plans.
