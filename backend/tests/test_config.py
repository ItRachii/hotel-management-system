import hashlib
import json
import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import HotelUser, Settings
from app.config import settings as app_settings
from simulator import run

EXAMPLE = Path(__file__).resolve().parents[1] / ".env.example"


@pytest.fixture(autouse=True)
def no_environment(monkeypatch):
    """What the developer has exported must not decide what these tests see."""
    for name in (*Settings.model_fields, "SIM_USERNAME", "SIM_PASSWORD"):
        monkeypatch.delenv(name, raising=False)


def test_env_example_loads_and_dev_passwords_match_their_hashes():
    settings = Settings(_env_file=EXAMPLE)
    passwords = dict(re.findall(r"^# +dev password for (\S+): (\S+)$",
                                EXAMPLE.read_text(encoding="utf-8"), re.M))

    assert sorted(user.role for user in settings.HOTEL_USERS) == ["front_desk", "manager"]
    for user in settings.HOTEL_USERS:
        scheme, n, r, p, salt, expected = user.password_scrypt.split("$")
        assert scheme == "scrypt"
        digest = hashlib.scrypt(
            passwords[user.username].encode(), salt=bytes.fromhex(salt),
            n=int(n), r=int(r), p=int(p), dklen=len(expected) // 2,
        )
        assert digest.hex() == expected


def test_defaults():
    settings = Settings(_env_file=None)
    assert settings.DATABASE_URL == "sqlite:///./hotel.db"
    assert settings.TURNAROUND_MINUTES == 45
    assert settings.MOVEMENT_RETENTION_DAYS == 7
    assert settings.MIN_CAMERA_CONFIDENCE == 0.5
    assert len(settings.JWT_SECRET) >= 32
    assert settings.ADAPTER_KEY == ""
    assert settings.HOTEL_USERS == []


def test_the_env_file_is_found_from_any_directory():
    assert Settings.model_config["env_file"] == EXAMPLE.with_name(".env")


def test_env_example_gives_the_simulator_the_front_desk_login():
    args = run._parse(["--env-file", str(EXAMPLE)])
    settings = Settings(_env_file=EXAMPLE)  # the extra keys must not upset it
    [desk] = [u for u in settings.HOTEL_USERS if u.role == "front_desk"]
    assert args.username == desk.username
    assert f"dev password for {desk.username}: {args.password}" in EXAMPLE.read_text(
        encoding="utf-8")
    assert args.adapter_key == settings.ADAPTER_KEY


def test_the_purge_interval_is_hourly_and_must_be_positive():
    assert Settings(_env_file=None).PURGE_INTERVAL_MINUTES == 60
    for value in (0, -5):
        with pytest.raises(ValidationError):
            Settings(_env_file=None, PURGE_INTERVAL_MINUTES=value)


@pytest.mark.parametrize("name, allowed, refused", [
    ("MOVEMENT_RETENTION_DAYS", [0, 3650], [-1, 3651]),
    ("TURNAROUND_MINUTES", [1, 1440], [0, -1, 1441]),
    ("MIN_CAMERA_CONFIDENCE", [0, 1], [-0.01, 1.01, float("nan")]),
    ("PURGE_INTERVAL_MINUTES", [1, 10080], [0, 10081]),
])
def test_settings_are_bounded(name, allowed, refused):
    for value in allowed:
        assert getattr(Settings(_env_file=None, **{name: value}), name) == value
    for value in refused:
        with pytest.raises(ValidationError):
            Settings(_env_file=None, **{name: value})


GOOD_SALT, GOOD_HASH = "00" * 16, "ab" * 32


@pytest.mark.parametrize("stored", [
    "plain-text-password",
    f"scrypt$16384$8$1${GOOD_SALT}",
    f"bcrypt$16384$8$1${GOOD_SALT}${GOOD_HASH}",
    f"scrypt$many$8$1${GOOD_SALT}${GOOD_HASH}",
    f"scrypt$1000$8$1${GOOD_SALT}${GOOD_HASH}",      # n is not a power of two
    f"scrypt$1048576$8$1${GOOD_SALT}${GOOD_HASH}",   # more memory than hashlib allows
    f"scrypt$16384$0$1${GOOD_SALT}${GOOD_HASH}",
    f"scrypt$16384$8$1$zz${GOOD_HASH}",
    f"scrypt$16384$8$1${GOOD_SALT}$abc",
    f"scrypt$16384$8$1${GOOD_SALT}${GOOD_HASH[:-2]}",
])
def test_a_malformed_password_hash_stops_startup_without_showing_it(monkeypatch, stored):
    users = [{"username": "u", "role": "manager", "password_scrypt": stored}]
    monkeypatch.setenv("HOTEL_USERS", json.dumps(users))
    with pytest.raises(ValidationError) as refused:
        Settings(_env_file=None)
    message = str(refused.value)
    assert "password_scrypt" in message and "scrypt$<n>$<r>$<p>$<salt_hex>$<hash_hex>" in message
    assert stored not in message
    with pytest.raises(ValidationError) as refused:
        HotelUser(username="u", role="manager", password_scrypt=stored)
    assert stored not in str(refused.value)


def test_the_suite_runs_on_default_settings_whatever_the_env_file_says():
    assert app_settings.TURNAROUND_MINUTES == 45
    assert app_settings.MIN_CAMERA_CONFIDENCE == 0.5
    assert app_settings.MOVEMENT_RETENTION_DAYS == 7
    assert app_settings.PURGE_INTERVAL_MINUTES == 60
    assert app_settings.ADAPTER_KEY == ""
