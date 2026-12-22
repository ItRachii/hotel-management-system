"""Settings read from the environment and backend/.env."""

import hashlib
import re
import secrets
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


_HASH_FORMAT = "scrypt$<n>$<r>$<p>$<salt_hex>$<hash_hex>"
_HASH = re.compile(
    r"scrypt\$(\d+)\$(\d+)\$(\d+)\$((?:[0-9a-fA-F]{2})+)\$[0-9a-fA-F]{64}")


class HotelUser(BaseModel):
    # A startup error must not print a hash, or a password put where one goes.
    model_config = ConfigDict(hide_input_in_errors=True)

    username: str
    role: Literal["manager", "front_desk"]
    password_scrypt: str  # format documented in .env.example

    @field_validator("password_scrypt")
    @classmethod
    def _usable_hash(cls, value: str) -> str:
        """Refuse at startup what would otherwise fail at login."""
        try:
            match = _HASH.fullmatch(value)
            if match is None:
                raise ValueError
            n, r, p = map(int, match.group(1, 2, 3))
            # A trial run, since hashlib sets the limits on n, r and p.
            hashlib.scrypt(b"", salt=bytes.fromhex(match[4]), n=n, r=r, p=p, dklen=32)
        except (ValueError, OverflowError, MemoryError):
            raise ValueError(f"must be {_HASH_FORMAT} with a 32-byte hash, "
                             "as described in .env.example") from None
        return value


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[1] / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    DATABASE_URL: str = "sqlite:///./hotel.db"
    # Without a configured secret, tokens stop working when the process restarts.
    JWT_SECRET: str = Field(default_factory=lambda: secrets.token_hex(32))
    ADAPTER_KEY: str = ""  # empty means no adapter key is configured
    HOTEL_USERS: list[HotelUser] = []  # JSON list in the environment
    TURNAROUND_MINUTES: int = Field(45, gt=0, le=1440)
    MOVEMENT_RETENTION_DAYS: int = Field(7, ge=0, le=3650)
    # How often a running server applies the retention period.
    PURGE_INTERVAL_MINUTES: int = Field(60, gt=0, le=10080)
    MIN_CAMERA_CONFIDENCE: float = Field(0.5, ge=0, le=1)


settings = Settings()
