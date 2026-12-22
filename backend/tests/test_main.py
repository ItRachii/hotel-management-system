"""The running application: retention is applied while the server stays up."""

import logging
import time
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from scenarios import early_departure

from api_helpers import book_and_check_in, login
from app import main
from app.config import settings


def url(tmp_path):
    return f"sqlite:///{tmp_path / 'hotel.db'}"


def every(monkeypatch, seconds):
    monkeypatch.setattr(settings, "PURGE_INTERVAL_MINUTES", seconds / 60)


def wait_until(condition, seconds=5.0):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.02)


def camera_events(client):
    return [e for e in client.app.state.store.all() if e.type.startswith("camera.")]


def colours_and_markers(client):
    rooms = client.get("/api/board", headers=login("manager")).json()["rooms"]
    return [(r["room"], r["color"], r["markers"], r["booking_status"]) for r in rooms]


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_the_api_does_not_describe_itself(client, path):
    assert client.get(path).status_code == 404


def test_a_stay_that_ages_out_while_running_is_purged_without_a_restart(
        api_settings, monkeypatch, tmp_path):
    every(monkeypatch, 0.05)
    with TestClient(main.create_app(url(tmp_path))) as client:
        book_and_check_in(client, "404", 1)
        # Passes the retention age one second from now.
        checkout = (datetime.now(UTC) + timedelta(seconds=1)
                    - timedelta(days=settings.MOVEMENT_RETENTION_DAYS))
        for event in early_departure("302", checkout, checkout):
            client.app.state.bus.publish(event)
        before = colours_and_markers(client)
        assert len(camera_events(client)) == 3

        wait_until(lambda: not camera_events(client))

        assert colours_and_markers(client) == before
        assert ("302", "yellow", [], "checked_out") in before
        assert len(client.app.state.store.departure_summaries()) == 1


def test_a_failed_purge_is_logged_and_the_next_one_still_runs(
        api_settings, monkeypatch, tmp_path, caplog):
    every(monkeypatch, 0.02)
    runs = []

    def purge(store, now, retention_days):
        runs.append(now)
        if len(runs) == 2:  # the first periodic run; run 1 is the startup one
            raise RuntimeError("disk full")
        return 0

    monkeypatch.setattr(main, "purge_movement", purge)
    with caplog.at_level(logging.ERROR, logger="app.main"):
        with TestClient(main.create_app(url(tmp_path))):
            wait_until(lambda: len(runs) >= 4)
    assert "purge failed" in caplog.text and "disk full" in caplog.text


def test_shutdown_lets_a_running_purge_finish_and_leaves_no_task(
        api_settings, monkeypatch, tmp_path):
    every(monkeypatch, 0.02)
    started, finished = [], []

    def slow_purge(store, now, retention_days):
        started.append(now)
        if len(started) > 1:
            time.sleep(0.3)
            store.all()  # the database must still be open
            finished.append(now)
        return 0

    monkeypatch.setattr(main, "purge_movement", slow_purge)
    app = main.create_app(url(tmp_path))
    with TestClient(app):
        wait_until(lambda: len(started) > 1)
    assert len(finished) == len(started) - 1
    assert app.state.purge_task.done()
    assert app.state.purge_task.exception() is None
