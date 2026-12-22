"""The simulator: scripted journeys, noise, the day plan and the runner."""

import random
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from api_helpers import (
    ADAPTER_KEY, PASSWORDS, book_and_check_in, login, room, username,
)
from app import hotel
from app.engine import color
from app.main import create_app
from helpers import T, booking_out, checked_in, play, play_on
from simulator import run
from simulator.journeys import (
    breakfast_and_back, checkout_at_desk, day_out, day_plan, early_departure,
    load_car_and_return, simulated_cleaner, with_noise,
)
from simulator.run import run_day

# The ids helpers.checked_in gives room 302.
PID, BID = "party-302", "booking-302"

JOURNEYS = [breakfast_and_back, day_out, early_departure, load_car_and_return,
            checkout_at_desk]


def events_of(steps):
    return [event for _, event in steps]


def test_each_journey_ends_in_the_expected_colour():
    expected = {breakfast_and_back: "blue", day_out: "blue", load_car_and_return: "blue",
                early_departure: "yellow", checkout_at_desk: "blue"}
    for journey, colour in expected.items():
        s, _ = play(*checked_in("302", 2),
                    *events_of(journey("302", PID, BID, 2, T(7))))
        assert color(s.rooms["302"]) == colour, journey.__name__


@pytest.mark.parametrize("journey", JOURNEYS)
def test_journeys_emit_timed_lock_and_camera_events_only(journey):
    steps = journey("302", PID, BID, 2, T(7))
    offsets = [offset for offset, _ in steps]
    assert offsets == sorted(offsets)
    assert offsets[0] == timedelta(0)
    assert all(event.time == T(7) + offset for offset, event in steps)
    assert {event.source for event in events_of(steps)} <= {"lock", "camera"}
    assert len({event.id for event in events_of(steps)}) == len(steps)


def test_an_early_departure_with_a_vehicle_reports_it_leaving():
    plain = early_departure("302", PID, BID, 2, T(7))
    driving = early_departure("302", PID, BID, 2, T(7), has_vehicle=True)
    assert "camera.vehicle_left" not in [e.type for e in events_of(plain)]
    assert events_of(driving)[-1].type == "camera.vehicle_left"


def test_loading_the_car_releases_the_room_and_then_takes_it_back():
    steps = load_car_and_return("302", PID, BID, 2, T(7))
    _, effects = play(*checked_in("302", 2), *events_of(steps))
    kinds = [effect.kind for effect in effects]
    assert kinds == ["heads_up", "release_cleaning", "prompt_confirm",
                     "withdraw_cleaning"]
    # Back before the desk would have confirmed the departure.
    left = next(o for o, e in steps if e.type == "camera.left_building")
    back = next(o for o, e in steps if e.type == "lock.guest_opened")
    assert back - left < timedelta(minutes=5)


class Always:
    """An rng whose draws take the failing branch, or never do."""

    def __init__(self, draw):
        self.draw = draw

    def random(self):
        return self.draw

    def randint(self, low, high):
        return low


@pytest.mark.parametrize("draw, failed", [(0.0, 1), (0.99, 0)])
def test_the_cleaner_brings_a_departed_room_to_green(draw, failed):
    s, _ = play(*checked_in("302", 2),
                *events_of(early_departure("302", PID, BID, 2, T(7))),
                booking_out("302", via="desk_confirm"))
    steps = simulated_cleaner("302", T(8), Always(draw))
    types = [event.type for event in events_of(steps)]
    assert types[:2] == ["lock.staff_opened", "cleaning.started"]
    assert types[-1] == "photo.passed"
    assert types.count("photo.failed") == failed
    assert events_of(steps)[0].payload == {"staff_id": "cleaner-1"}
    play_on(s, *events_of(steps))
    assert color(s.rooms["302"]) == "green"


def test_the_cleaner_fails_the_photo_about_one_time_in_five():
    rng = random.Random(1)
    failures = sum(
        "photo.failed" in [e.type for e in events_of(simulated_cleaner("302", T(8), rng))]
        for _ in range(1000))
    assert 150 < failures < 250


def test_noise_is_seeded_and_never_breaks_the_engine():
    a = with_noise(early_departure("302", PID, BID, 2, T(7)), random.Random(1))
    b = with_noise(early_departure("302", PID, BID, 2, T(7)), random.Random(1))
    assert a == b
    for seed in range(50):
        steps = with_noise(early_departure("302", PID, BID, 2, T(7)), random.Random(seed))
        s, _ = play(*checked_in("302", 2), *events_of(steps))
        assert s.rooms["302"].people_in_room >= 0


def test_noise_drops_only_zone_sightings_loses_tracks_and_resends():
    clean = day_out("302", PID, BID, 2, T(7))
    rng = random.Random(1)
    dropped = lost = resent = 0
    for _ in range(300):
        noisy = with_noise(clean, rng)
        assert [o for o, _ in noisy] == sorted(o for o, _ in noisy)
        ids = Counter(event.id for event in events_of(noisy))
        resent += sum(n - 1 for n in ids.values())
        lost += sum(e.type == "camera.track_lost" for e in events_of(noisy))
        missing = [e for e in events_of(clean) if e.id not in ids]
        assert all(e.type == "camera.zone_seen" for e in missing)
        dropped += len(missing)
    zones = 300 * sum(e.type == "camera.zone_seen" for e in events_of(clean))
    assert 0.03 < dropped / zones < 0.07
    assert 0.02 < resent / (300 * len(clean)) < 0.05
    assert lost > 0


def test_the_day_plan_is_seeded():
    assert day_plan(1, T(8)) == day_plan(1, T(8))
    assert day_plan(1, T(8)) != day_plan(2, T(8))


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_the_day_plan_covers_the_hotel_with_every_journey(seed):
    plan = day_plan(seed, T(8))
    assert sorted(v.room for v in plan.visits) == hotel.ROOMS
    kinds = Counter(v.journey for v in plan.visits)
    assert kinds[early_departure] >= 2
    assert all(kinds[journey] >= 1 for journey in JOURNEYS)
    # Check-ins are spread over the first minutes, and everyone starts later.
    check_ins = {v.check_in_at for v in plan.visits}
    assert len(check_ins) == 20
    assert max(check_ins) <= timedelta(minutes=5)
    assert all(v.journey_at > v.check_in_at for v in plan.visits)
    # Much happens within the first simulated hour.
    early = [v for v in plan.visits
             if v.journey is early_departure and v.journey_at < timedelta(minutes=55)]
    assert len(early) >= 2


def test_the_day_plan_has_a_lock_outage_and_a_floor_camera_outage():
    plan = day_plan(1, T(8))
    outages = {event.type: (offset, event) for offset, event in plan.outages}
    assert set(outages) == {"lock.offline", "lock.online",
                            "camera.offline", "camera.online"}
    for kind in ("lock", "camera"):
        assert outages[f"{kind}.offline"][0] < outages[f"{kind}.online"][0]
    assert outages["lock.offline"][1].room == outages["lock.online"][1].room
    for name in ("camera.offline", "camera.online"):
        assert outages[name][1].payload == {"camera_id": "cam-floor-4"}
    # The dead camera reports no sightings of the rooms it covers.
    back = outages["camera.online"][0]
    assert all(v.journey_at > back for v in plan.visits if v.room.startswith("4"))


# --- the runner ---

def drive(client, *, seed=1, speed=float("inf"), **changes):
    lines = []
    arguments = dict(username=username("front_desk"), password=PASSWORDS["front_desk"],
                     adapter_key=ADAPTER_KEY, log=lines.append, **changes)
    counts = run_day(client, seed, speed, **arguments)
    return counts, lines


def rooms_of(*journeys, seed=1):
    return [v.room for v in day_plan(seed, T(8)).visits if v.journey in journeys]


class Recorder:
    """A client that keeps the adapter events it sends."""

    def __init__(self, client):
        self.client = client
        self.events = []

    def get(self, url, **kwargs):
        return self.client.get(url, **kwargs)

    def post(self, url, **kwargs):
        if url == "/api/events":
            self.events.append(kwargs["json"])
        return self.client.post(url, **kwargs)


def test_full_simulated_day_returns_departed_rooms_to_green(client):
    counts, lines = drive(client)
    rooms = client.get("/api/board", headers=login("manager")).json()["rooms"]
    assert {r["color"] for r in rooms} <= {"blue", "green"}
    assert sum(r["color"] == "green" for r in rooms) >= 5
    departed = set(rooms_of(early_departure, checkout_at_desk))
    assert {r["room"] for r in rooms if r["color"] == "green"} == departed
    assert not any(r["markers"] for r in rooms)
    assert counts["unexpected failures"] == 0
    assert counts["check-ins"] == 20
    assert counts["desk check-outs"] == len(rooms_of(checkout_at_desk))
    # Only an early departure ever waits for the desk to confirm it.
    assert counts["confirmed departures"] == len(rooms_of(early_departure))
    assert counts["rooms made ready"] == len(departed)
    assert lines[-1].startswith("summary:")


def test_each_departed_room_gets_one_cleaner(client):
    _, lines = drive(client)
    arrivals = Counter(line.split()[1] for line in lines if "cleaner arrived" in line)
    for number in rooms_of(early_departure, checkout_at_desk):
        assert arrivals[number] == 1, number


def test_a_returning_guest_calls_the_cleaner_off(client):
    _, lines = drive(client)
    for number in rooms_of(load_car_and_return):
        own = [line for line in lines if line.split()[1] == number]
        assert any("cleaner called off" in line for line in own), number
        assert not any("photo check passed" in line for line in own), number
        assert room(client, number)["color"] == "blue"


def test_the_same_seed_plays_the_same_day(api_settings):
    days = []
    for _ in range(2):
        with TestClient(create_app("sqlite://")) as client:
            days.append(drive(client))
    assert days[0] == days[1]
    assert any(line.startswith("08:") and line.endswith("left with luggage")
               for line in days[0][1])


def test_events_are_stamped_when_sent_and_resends_are_identical(client):
    recorder = Recorder(client)
    before = datetime.now(UTC)
    counts, _ = drive(recorder)
    after = datetime.now(UTC)
    bodies = {}
    for body in recorder.events:
        assert before <= datetime.fromisoformat(body["time"]) <= after
        assert bodies.setdefault(body["id"], body) == body
    resends = len(recorder.events) - len(bodies)
    assert resends > 0
    assert counts["duplicates ignored"] == resends


def test_a_second_run_against_the_same_hotel_is_not_mistaken_for_resends(client):
    drive(client)
    recorder = Recorder(client)
    counts, _ = drive(recorder)
    assert counts["unexpected failures"] == 0
    # Occupied rooms from the first day are skipped; the ready ones are used again.
    assert counts["check-ins"] == len(rooms_of(early_departure, checkout_at_desk))
    assert counts["guests skipped"] == 20 - counts["check-ins"]


def test_a_room_that_is_not_ready_is_skipped(client):
    number = day_plan(1, T(8)).visits[0].room
    book_and_check_in(client, number, 1)
    counts, lines = drive(client)
    assert counts["guests skipped"] == 1
    assert counts["check-ins"] == 19
    assert counts["unexpected failures"] == 0
    assert any(f"{number} not ready, guest skipped" in line for line in lines)


def test_unexpected_responses_are_logged_and_the_run_continues(client):
    lines = []
    counts = run_day(client, 1, float("inf"), username=username("front_desk"),
                     password=PASSWORDS["front_desk"], adapter_key="wrong",
                     log=lines.append)
    assert counts["unexpected failures"] > 1
    assert counts["check-ins"] == 20
    assert any("401" in line and "bad adapter key" in line for line in lines)


def test_a_failed_login_ends_the_run(client):
    lines = []
    counts = run_day(client, 1, float("inf"), username=username("front_desk"),
                     password="wrong", adapter_key=ADAPTER_KEY, log=lines.append)
    assert counts["unexpected failures"] == 1
    assert counts["check-ins"] == 0
    assert any("log in" in line and "401" in line for line in lines)


def test_speed_divides_the_waits(client):
    slept = []
    drive(client, speed=60, sleep=slept.append)
    # The last day-out guests come back about three simulated hours in.
    assert 150 < sum(slept) < 260
    assert all(pause > 0 for pause in slept)


def test_an_unlimited_speed_never_sleeps(client):
    def sleep(seconds):
        raise AssertionError("slept")

    drive(client, sleep=sleep)


# --- what can go wrong mid-run ---

class Meddling:
    """A client on which something happens just before a chosen request."""

    def __init__(self, client, matches, action):
        self.client = client
        self.matches = matches
        self.action = action
        self.logins = 0

    def get(self, url, **kwargs):
        return self._do("get", url, kwargs)

    def post(self, url, **kwargs):
        self.logins += url == "/api/login"
        return self._do("post", url, kwargs)

    def _do(self, method, url, kwargs):
        if self.matches(url):
            replacement = self.action(method, url, kwargs)
            if replacement is not None:
                return replacement
        return getattr(self.client, method)(url, **kwargs)


def once():
    seen = []

    def first(url):
        if "confirm-checkout" not in url or seen:
            return False
        seen.append(url)
        return True

    return first


def test_a_departure_somebody_else_confirmed_is_not_a_failure(client):
    def someone_else_first(method, url, kwargs):
        client.post(url, **kwargs)  # then ours is answered 409

    counts, lines = drive(Meddling(client, once(), someone_else_first))
    assert counts["unexpected failures"] == 0
    assert any("departure already handled" in line for line in lines)
    assert counts["confirmed departures"] >= len(rooms_of(early_departure)) - 1


@pytest.mark.parametrize("request_url", ["confirm-checkout", "/api/board",
                                         "/check-in"])
def test_a_refused_token_gets_one_fresh_login_and_retry(client, request_url):
    calls = []

    def stale_once(method, url, kwargs):
        calls.append(url)
        # The third time, so that the run is well under way.
        if len(calls) == 3:
            return httpx.Response(401, json={"detail": "not logged in"})

    meddling = Meddling(client, lambda url: request_url in url, stale_once)
    counts, _ = drive(meddling)
    assert meddling.logins == 2
    assert counts["unexpected failures"] == 0
    assert counts["check-ins"] == 20


def test_the_run_stops_if_logging_in_again_is_refused(client):
    refused = []

    def refuse(method, url, kwargs):
        if url == "/api/login" and not refused:
            refused.append(False)  # let the first login through
            return None
        refused.append(True)
        return httpx.Response(401, json={"detail": "not logged in"})

    meddling = Meddling(client, lambda url: url in ("/api/login", "/api/board"), refuse)
    counts, lines = drive(meddling)
    assert meddling.logins == 2
    assert counts["unexpected failures"] == 1
    assert counts["check-ins"] == 0
    assert "stopped: could not log in again" in lines[-2]
    assert lines[-1].startswith("summary:")


def test_a_wrong_adapter_key_does_not_trigger_a_new_login(client):
    meddling = Meddling(client, lambda url: False, None)
    run_day(meddling, 1, float("inf"), username=username("front_desk"),
            password=PASSWORDS["front_desk"], adapter_key="wrong", log=lambda line: None)
    assert meddling.logins == 1


def test_a_connection_lost_mid_run_is_reported_with_the_summary(
        client, monkeypatch, capsys):
    def drop(method, url, kwargs):
        raise httpx.ConnectError("refused")

    calls = []
    meddling = Meddling(client, lambda url: url == "/api/events"
                        and len(calls.append(url) or calls) == 5, drop)

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return meddling

        def __exit__(self, *error):
            return False

    monkeypatch.setattr(run.httpx, "Client", FakeClient)
    status = run.main(["--url", "http://localhost:9", "--speed", "inf",
                       "--username", username("front_desk"),
                       "--password", PASSWORDS["front_desk"],
                       "--adapter-key", ADAPTER_KEY])
    output = capsys.readouterr()
    assert status == 1
    assert "lost connection to http://localhost:9" in output.err
    assert "cannot reach" not in output.err
    assert "summary:" in output.out and "check-ins" in output.out


# --- the command line ---

@pytest.fixture
def no_credentials(monkeypatch, tmp_path):
    """Nothing in the environment, and no env file, whatever the developer has."""
    for name in ("SIM_USERNAME", "SIM_PASSWORD", "ADAPTER_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(run, "ENV_FILE", tmp_path / "absent.env")


def test_the_cli_needs_credentials(no_credentials, capsys):
    with pytest.raises(SystemExit) as stopped:
        run.main([])
    assert stopped.value.code == 2
    assert "SIM_PASSWORD" in capsys.readouterr().err


@pytest.mark.parametrize("speed", ["0", "-1", "nan"])
def test_the_cli_refuses_a_speed_that_is_not_positive(no_credentials, speed, capsys):
    with pytest.raises(SystemExit):
        run.main(["--speed", speed, "--username", "u", "--password", "p",
                  "--adapter-key", "k"])
    assert "speed" in capsys.readouterr().err


@pytest.mark.parametrize("failures, status", [(0, 0), (2, 1)])
def test_the_cli_reads_the_environment_and_reports_failures(
        monkeypatch, failures, status):
    seen = {}

    def fake_run_day(client, seed, speed, **arguments):
        arguments.pop("log")
        seen.update(url=str(client.base_url), seed=seed, speed=speed, **arguments)
        return Counter({"unexpected failures": failures})

    monkeypatch.setattr(run, "run_day", fake_run_day)
    monkeypatch.setenv("SIM_USERNAME", "desk")
    monkeypatch.setenv("SIM_PASSWORD", "from-environment")
    monkeypatch.setenv("ADAPTER_KEY", "key")
    assert run.main(["--url", "http://localhost:9", "--seed", "7"]) == status
    assert seen == {"url": "http://localhost:9", "seed": 7, "speed": 60.0,
                    "username": "desk", "password": "from-environment",
                    "adapter_key": "key"}


def test_the_cli_reports_a_server_it_cannot_reach(monkeypatch, capsys):
    def unreachable(*args, **kwargs):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(run, "run_day", unreachable)
    status = run.main(["--username", "u", "--password", "p", "--adapter-key", "k"])
    assert status == 1
    assert "refused" in capsys.readouterr().err


# --- credentials from an env file ---

ENV_FILE_TEXT = """# a comment
SIM_USERNAME=file-user
SIM_PASSWORD="file-secret"
ADAPTER_KEY=file-key
HOTEL_USERS='[]'
"""


def parsed_credentials(argv):
    args = run._parse(argv)
    return args.username, args.password, args.adapter_key


def test_the_default_env_file_is_in_the_backend_directory():
    assert run.ENV_FILE == Path(__file__).resolve().parents[1] / ".env"


def test_the_cli_falls_back_to_the_env_file(no_credentials, monkeypatch, tmp_path):
    env_file = tmp_path / "found.env"
    env_file.write_text(ENV_FILE_TEXT, encoding="utf-8")
    monkeypatch.setattr(run, "ENV_FILE", env_file)
    monkeypatch.chdir(tmp_path)
    assert parsed_credentials([]) == ("file-user", "file-secret", "file-key")


def test_a_flag_beats_the_environment_which_beats_the_env_file(
        no_credentials, monkeypatch, tmp_path):
    env_file = tmp_path / "given.env"
    env_file.write_text(ENV_FILE_TEXT, encoding="utf-8")
    monkeypatch.setenv("SIM_USERNAME", "environment-user")
    monkeypatch.setenv("SIM_PASSWORD", "environment-secret")
    assert parsed_credentials(
        ["--env-file", str(env_file), "--username", "flag-user"]
    ) == ("flag-user", "environment-secret", "file-key")


def test_what_is_still_missing_is_named_on_one_line_without_any_secret(
        no_credentials, tmp_path, capsys):
    env_file = tmp_path / "partial.env"
    env_file.write_text("SIM_PASSWORD=file-secret\nSIM_USERNAME=\n", encoding="utf-8")
    with pytest.raises(SystemExit) as stopped:
        run.main(["--env-file", str(env_file), "--adapter-key", "flag-secret"])
    assert stopped.value.code == 2
    output = capsys.readouterr()
    [line] = output.err.splitlines()
    assert "SIM_USERNAME" in line and "--username" in line and str(env_file) in line
    assert "SIM_PASSWORD" not in line and "ADAPTER_KEY" not in line
    assert "secret" not in output.out + output.err
