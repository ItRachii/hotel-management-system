from app import hotel


def test_layout():
    assert len(hotel.ROOMS) == 20
    assert hotel.ROOMS[0] == "101" and hotel.ROOMS[-1] == "504"
    assert hotel.room_type("302") == "standard"
    assert hotel.room_type("303") == "deluxe"
    assert hotel.room_type("304") == "suite"
    assert hotel.floor("504") == 5
    assert hotel.rooms_covered("cam-floor-3") == ["301", "302", "303", "304"]
    assert hotel.rooms_covered("cam-lobby") == []


def test_zones():
    assert hotel.ZONES == [
        "corridor-1", "corridor-2", "corridor-3", "corridor-4", "corridor-5",
        "lift", "lobby", "entrance", "parking",
    ]
