"""Settings read from the environment and backend/.env."""

import secrets
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class HotelUser(BaseModel):
    username: str
    role: Literal["manager", "front_desk"]
    password_scrypt: str  # format documented in .env.example


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[1] / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    DATABASE_URL: str = "sqlite:///./hotel.db"
    # Without a configured secret, tokens stop working when the process restarts.
    JWT_SECRET: str = Field(default_factory=lambda: secrets.token_hex(32))
    ADAPTER_KEY: str = ""  # empty means no adapter key is configured
    HOTEL_USERS: list[HotelUser] = []  # JSON list in the environment
    TURNAROUND_MINUTES: int = 45
    MOVEMENT_RETENTION_DAYS: int = 7
    # How often a running server applies the retention period.
    PURGE_INTERVAL_MINUTES: int = Field(60, gt=0)
    MIN_CAMERA_CONFIDENCE: float = 0.5


settings = Settings()
