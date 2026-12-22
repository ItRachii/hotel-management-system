import hashlib
import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.config import settings as app_settings
from simulator import run

EXAMPLE = Path(__file__).resolve().parents[1] / ".env.example"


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


def test_defaults(monkeypatch):
    for name in Settings.model_fields:
        monkeypatch.delenv(name, raising=False)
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


def test_env_example_gives_the_simulator_the_front_desk_login(monkeypatch):
    for name in ("SIM_USERNAME", "SIM_PASSWORD", "ADAPTER_KEY"):
        monkeypatch.delenv(name, raising=False)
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


def test_the_suite_runs_on_default_settings_whatever_the_env_file_says():
    assert app_settings.TURNAROUND_MINUTES == 45
    assert app_settings.MIN_CAMERA_CONFIDENCE == 0.5
    assert app_settings.MOVEMENT_RETENTION_DAYS == 7
    assert app_settings.PURGE_INTERVAL_MINUTES == 60
    assert app_settings.ADAPTER_KEY == ""
