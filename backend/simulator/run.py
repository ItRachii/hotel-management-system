"""Plays a day of the hotel against the API, so that the board has something to show.

With the server running, from the backend directory:

    .venv/Scripts/python -m simulator.run --url http://localhost:8000 --speed 60 --seed 1

The front desk login and the adapter key come from --username, --password and
--adapter-key, else from SIM_USERNAME, SIM_PASSWORD and ADAPTER_KEY in the
environment, else from the same names in an env file (backend/.env).

One thread runs one queue ordered by simulated time: only the waiting depends on
--speed. Events carry the real time at which they are sent, because the API
refuses far-future times and the board's countdown uses the browser's clock.
"""

import argparse
import heapq
import math
import os
import random
import sys
import time
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import partial
from itertools import count
from pathlib import Path
from uuid import uuid4

import httpx
from dotenv import dotenv_values

from app.events import Event
from simulator.journeys import (
    Visit, checkout_at_desk, day_plan, early_departure, simulated_cleaner, with_noise,
)

_CLEANER_ARRIVES_MINUTES = (2, 8)
_CONFIRM_AFTER = timedelta(minutes=5)
_DESK_AFTER = timedelta(minutes=2)
_FAILED = "unexpected failures"
# Beside the backend's own settings, wherever the command is run from.
ENV_FILE = Path(__file__).resolve().parents[1] / ".env"
_CREDENTIALS = (("username", "SIM_USERNAME"),
                ("password", "SIM_PASSWORD"),
                ("adapter_key", "ADAPTER_KEY"))


class LostConnection(Exception):
    """The server stopped answering after the day had started."""


class _LoginRefused(Exception):
    """The token was refused and so was logging in again."""


class _Day:
    """The queue of things still to happen, and what is needed to do them."""

    def __init__(self, client, rng: random.Random, speed: float, adapter_key: str,
                 log: Callable[[str], None], sleep: Callable[[float], None]) -> None:
        self.client = client
        self.rng = rng
        self.speed = speed
        self.log = log
        self.sleep = sleep
        self.counts: Counter = Counter()
        self.adapter = {"X-Adapter-Key": adapter_key}
        self.desk: dict = {}
        self._login: dict = {}
        self.start = datetime.now(UTC).replace(hour=8, minute=0, second=0, microsecond=0)
        self.now = timedelta(0)  # simulated time since the start
        # Keeps this run's ids apart from those of earlier runs on the same log.
        self.run_id = uuid4().hex[:8]
        self._queue: list[tuple] = []
        self._order = count()
        self._stamps: dict[str, datetime] = {}
        # Room -> the token of the work now scheduled for it; a step whose token
        # is no longer the room's has been called off.
        self._cleaners: dict[str, object] = {}
        self._confirms: dict[str, object] = {}

    # --- the queue ---

    def at(self, offset: timedelta, action: Callable[[], None]) -> None:
        heapq.heappush(self._queue, (offset, next(self._order), action))

    def play(self) -> None:
        while self._queue:
            offset, _, action = heapq.heappop(self._queue)
            pause = (offset - self.now).total_seconds() / self.speed
            if pause > 0:
                self.sleep(pause)
            self.now = offset
            action()

    # --- talking to the API ---

    def say(self, message: str) -> None:
        self.log(f"{self.start + self.now:%H:%M} {message}")

    def fail(self, what: str, response) -> None:
        self.counts[_FAILED] += 1
        self.say(f"ERROR {what}: {response.status_code} {response.text}")

    def answer(self, what: str, response):
        """The response body, or None after logging the failure."""
        if response.status_code != 200:
            self.fail(what, response)
            return None
        return response.json()

    def as_desk(self, method: str, url: str, **kwargs):
        """A front desk request, logging in afresh once if the token is refused."""
        send = getattr(self.client, method)
        response = send(url, headers=self.desk, **kwargs)
        if response.status_code == 401:  # a restarted server forgets its tokens
            if not self.log_in(**self._login):
                raise _LoginRefused
            response = send(url, headers=self.desk, **kwargs)
        return response

    def log_in(self, username: str, password: str) -> bool:
        self._login = {"username": username, "password": password}
        answer = self.answer("log in", self.client.post(
            "/api/login", json=self._login, headers={}))
        if answer is None:
            return False
        self.desk = {"Authorization": f"Bearer {answer['token']}"}
        return True

    def send(self, event: Event) -> None:
        """Post a device event as happening now; a resend repeats the original."""
        event_id = f"{self.run_id}-{event.id}"
        resend = event_id in self._stamps
        stamp = self._stamps.setdefault(event_id, datetime.now(UTC))
        body = event.model_copy(update={"id": event_id, "time": stamp})
        answer = self.answer(
            f"{event.type} for {event.room or 'the hotel'}",
            self.client.post("/api/events", json=body.model_dump(mode="json"),
                             headers=self.adapter))
        if answer is None:
            return
        if answer["stored"]:
            self.counts["events sent"] += 1
            if line := _describe(event):
                self.say(line)
        else:
            self.counts["duplicates ignored"] += 1
            if not resend:
                self.counts[_FAILED] += 1
                self.say(f"ERROR {event.type}: a new event was taken for a duplicate")
        self.react()

    # --- the front desk ---

    def check_in(self, visit: Visit) -> None:
        arrival = datetime.now(UTC)
        booking = self.answer(f"booking for {visit.room}", self.as_desk(
            "post", "/api/bookings", json={
                "room": visit.room,
                "party_size": visit.party_size,
                "expected_arrival": arrival.isoformat(),
                "expected_checkout": (arrival + timedelta(days=1)).isoformat(),
                "has_vehicle": visit.has_vehicle,
            }))
        if booking is None:
            return
        response = self.as_desk("post", f"/api/bookings/{booking['id']}/check-in")
        if response.status_code == 409:
            self.counts["guests skipped"] += 1
            self.say(f"{visit.room} not ready, guest skipped")
            return
        if response.status_code != 200:
            self.fail(f"check-in for {visit.room}", response)
            return
        self.counts["check-ins"] += 1
        self.say(f"{visit.room} checked in, party of {visit.party_size}")
        self._set_off(visit, booking)
        self.react()

    def _set_off(self, visit: Visit, booking: dict) -> None:
        extra = ({"has_vehicle": visit.has_vehicle}
                 if visit.journey is early_departure else {})
        steps = with_noise(visit.journey(
            visit.room, booking["party_id"], booking["id"], visit.party_size,
            self.start + visit.journey_at, **extra), self.rng)
        for offset, event in steps:
            self.at(visit.journey_at + offset, partial(self.send, event))
        if visit.journey is checkout_at_desk:
            self.at(visit.journey_at + steps[-1][0] + _DESK_AFTER,
                    partial(self.check_out, visit.room, booking["id"]))

    def check_out(self, room: str, booking_id: str) -> None:
        response = self.as_desk("post", f"/api/bookings/{booking_id}/check-out")
        if self.answer(f"check-out for {room}", response) is None:
            return
        self.counts["desk check-outs"] += 1
        self.say(f"{room} checked out at the desk")
        self.react()

    def confirm(self, room: str, token: object) -> None:
        if self._confirms.get(room) is not token:
            return
        response = self.as_desk("post", f"/api/rooms/{room}/confirm-checkout")
        if response.status_code == 409:  # someone at the board got there first
            self.say(f"{room} departure already handled")
        elif self.answer(f"confirm-checkout for {room}", response) is None:
            return
        else:
            self.counts["confirmed departures"] += 1
            self.say(f"{room} departure confirmed by the desk")
        self.react()

    # --- what the board asks for ---

    def react(self) -> None:
        """Schedule or call off work according to what the board now shows."""
        response = self.as_desk("get", "/api/board")
        if response.status_code != 200:
            self.fail("board", response)
            return
        for shown in response.json()["rooms"]:
            room, colour = shown["room"], shown["color"]
            # Grey says nothing about the room, so leaves its cleaner alone.
            if colour == "yellow" and room not in self._cleaners:
                self._send_cleaner(room)
            elif colour in ("blue", "green") and self._cleaners.pop(room, None):
                if colour == "green":
                    self.counts["rooms made ready"] += 1
                    self.say(f"{room} ready")
                else:
                    self.counts["cleaners called off"] += 1
                    self.say(f"{room} guest is back, cleaner called off")
            if "awaiting_confirmation" not in shown["markers"]:
                self._confirms.pop(room, None)
            elif room not in self._confirms:
                token = self._confirms[room] = object()
                self.at(self.now + _CONFIRM_AFTER, partial(self.confirm, room, token))

    def _send_cleaner(self, room: str) -> None:
        token = self._cleaners[room] = object()
        arrives = self.now + timedelta(
            minutes=self.rng.randint(*_CLEANER_ARRIVES_MINUTES))
        for offset, event in simulated_cleaner(room, self.start + arrives, self.rng):
            self.at(arrives + offset, partial(self._clean, room, token, event))

    def _clean(self, room: str, token: object, event: Event) -> None:
        if self._cleaners.get(room) is token:
            self.send(event)


def _describe(event: Event) -> str | None:
    """The line for an event worth telling, without any ids."""
    bags = " with luggage" if event.payload.get("with_luggage") else ""
    if event.type in ("camera.offline", "camera.online"):
        return f"{event.payload['camera_id']} {event.type.split('.')[1]}"
    words = {
        "camera.left_room": f"left {'with luggage' if bags else 'the room'}",
        "camera.entered_room": "back in the room",
        "camera.left_building": f"left the building{bags}",
        "camera.returned_building": "came back to the building",
        "camera.vehicle_left": "vehicle left",
        "lock.offline": "lock offline",
        "lock.online": "lock online",
        "lock.staff_opened": "cleaner arrived",
        "cleaning.started": "cleaning started",
        "photo.failed": "photo check failed, cleaning again",
        "photo.passed": "photo check passed",
    }.get(event.type)
    return None if words is None else f"{event.room} {words}"


def run_day(client, seed: int, speed: float, *, username: str, password: str,
            adapter_key: str, log: Callable[[str], None] = print,
            sleep: Callable[[float], None] = time.sleep) -> Counter:
    """Play the day that the seed describes and return counts by outcome.

    client needs .get and .post as httpx.Client and FastAPI's TestClient have
    them. speed is simulated seconds per real second; inf never waits.
    """
    rng = random.Random(seed)
    day = _Day(client, rng, speed, adapter_key, log, sleep)
    if day.log_in(username, password):
        try:
            _play_day(day, seed, rng)
        except _LoginRefused:
            day.say("stopped: could not log in again")
        except httpx.HTTPError as error:
            log(_totals(day.counts))
            raise LostConnection(str(error)) from error
    log(_totals(day.counts))
    return day.counts


def _play_day(day: _Day, seed: int, rng: random.Random) -> None:
    plan = day_plan(seed, day.start, rng)
    for visit in plan.visits:
        day.at(visit.check_in_at, partial(day.check_in, visit))
    for offset, event in plan.outages:
        day.at(offset, partial(day.send, event))
    day.react()
    day.play()


def _totals(counts: Counter) -> str:
    return "summary: " + ", ".join(f"{name} {number}"
                                   for name, number in sorted(counts.items()))


def _speed(text: str) -> float:
    value = float(text)
    if math.isnan(value) or value <= 0:
        raise argparse.ArgumentTypeError("speed must be greater than 0")
    return value


def _parse(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m simulator.run", description="Play a simulated day of the hotel.")
    parser.add_argument("--url", default="http://localhost:8000")
    parser.add_argument("--speed", type=_speed, default=60.0,
                        help="simulated seconds per real second (default 60)")
    parser.add_argument("--seed", type=int, default=1)
    for name, variable in _CREDENTIALS:
        parser.add_argument(f"--{name.replace('_', '-')}",
                            help=f"default: {variable} from the environment "
                                 "or the env file")
    parser.add_argument("--env-file", type=Path, default=ENV_FILE,
                        help="read when a flag and its variable are not set "
                             "(default: backend/.env)")
    args = parser.parse_args(argv)
    _fill_in_credentials(parser, args)
    return args


def _fill_in_credentials(parser: argparse.ArgumentParser,
                         args: argparse.Namespace) -> None:
    """Flag, then environment, then env file; exit naming what none of them has."""
    from_file = dotenv_values(args.env_file)  # empty if there is no such file
    missing = []
    for name, variable in _CREDENTIALS:
        value = (getattr(args, name) or os.environ.get(variable)
                 or from_file.get(variable))
        if value:
            setattr(args, name, value)
        else:
            missing.append(f"{variable} (--{name.replace('_', '-')})")
    if missing:
        parser.exit(2, f"missing {', '.join(missing)}: give the flag, set the "
                       f"environment variable, or add it to {args.env_file}\n")


def main(argv: list[str] | None = None) -> int:
    args = _parse(argv)
    try:
        with httpx.Client(base_url=args.url, timeout=30) as client:
            counts = run_day(
                client, args.seed, args.speed, username=args.username,
                password=args.password, adapter_key=args.adapter_key,
                # Flushed, so that the lines appear as they happen when piped.
                log=partial(print, flush=True))
    except LostConnection as error:
        print(f"lost connection to {args.url}: {error}", file=sys.stderr)
        return 1
    except httpx.HTTPError as error:
        print(f"cannot reach {args.url}: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 1 if counts[_FAILED] else 0


if __name__ == "__main__":
    sys.exit(main())
