"""Fixed layout of the hotel: floors 1-5, four rooms per floor."""

FLOORS = range(1, 6)

_TYPE_BY_NUMBER = {1: "standard", 2: "standard", 3: "deluxe", 4: "suite"}

ROOMS: list[str] = [f"{f}{n:02d}" for f in FLOORS for n in _TYPE_BY_NUMBER]

ZONES: list[str] = [f"corridor-{f}" for f in FLOORS] + ["lift", "lobby", "entrance", "parking"]

CAMERAS: list[str] = [f"cam-floor-{f}" for f in FLOORS] + [
    "cam-lift", "cam-lobby", "cam-entrance", "cam-parking"]

# Only the floor cameras can see room doors.
_ROOMS_BY_CAMERA = {
    f"cam-floor-{f}": [room for room in ROOMS if room[0] == str(f)] for f in FLOORS
}


def room_type(room: str) -> str:
    return _TYPE_BY_NUMBER[int(room[1:])]


def floor(room: str) -> int:
    return int(room[0])


def rooms_covered(camera_id: str) -> list[str]:
    """Rooms whose doors the camera sees; empty for cameras in shared areas."""
    return list(_ROOMS_BY_CAMERA.get(camera_id, []))
