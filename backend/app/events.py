"""The event every source posts to the backend."""

from datetime import UTC, datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field, field_validator

from app import hotel

EVENT_TYPES: frozenset[str] = frozenset({
    "booking.created", "booking.checked_in", "booking.checked_out",
    "lock.guest_opened", "lock.staff_opened", "lock.door_opened",
    "lock.door_closed", "lock.offline", "lock.online",
    "camera.left_room", "camera.entered_room", "camera.zone_seen",
    "camera.left_building", "camera.returned_building", "camera.vehicle_left",
    "camera.track_lost", "camera.offline", "camera.online",
    "cleaning.started", "cleaning.finished", "photo.passed", "photo.failed",
    "desk.still_staying",
})


class Event(BaseModel):
    id: str = Field(min_length=1)
    time: AwareDatetime
    source: Literal["booking", "lock", "camera", "housekeeping", "desk", "system"]
    type: str
    room: str | None = None
    zone: str | None = None
    booking_id: str | None = None
    party_id: str | None = None
    confidence: float = Field(default=1.0, ge=0, le=1)
    payload: dict = Field(default_factory=dict)

    @field_validator("time")
    @classmethod
    def _to_utc(cls, value: datetime) -> datetime:
        try:
            return value.astimezone(UTC)
        except OverflowError:
            # pydantic turns only ValueError into a ValidationError.
            raise ValueError("time is out of range in UTC") from None

    @field_validator("type")
    @classmethod
    def _known_type(cls, value: str) -> str:
        if value not in EVENT_TYPES:
            raise ValueError(f"unknown event type: {value}")
        return value

    @field_validator("room")
    @classmethod
    def _known_room(cls, value: str | None) -> str | None:
        if value is not None and value not in hotel.ROOMS:
            raise ValueError(f"unknown room: {value}")
        return value

    @field_validator("zone")
    @classmethod
    def _known_zone(cls, value: str | None) -> str | None:
        if value is not None and value not in hotel.ZONES:
            raise ValueError(f"unknown zone: {value}")
        return value
