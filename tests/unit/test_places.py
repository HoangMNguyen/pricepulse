from pricepulse.domain.places import by_state, city, group_places, state

PLACES = [
    {"place": "215", "name": "South Philadelphia, PA"},
    {"place": "77", "name": "Pop-up, Mall of America"},
    {"place": "delivery", "name": "19145"},
    {"place": "409", "name": "Paramus, NJ"},
    {"place": "211", "name": "Conshohocken, PA"},
]


def test_store_names_end_with_their_state() -> None:
    assert (state("University Park, TX"), city("University Park, TX")) == ("TX", "University Park")
    # no state: the whole name stays, whatever else a comma separates in it
    assert (state("Pop-up, Mall of America"), city("Pop-up, Mall of America")) == (
        "",
        "Pop-up, Mall of America",
    )
    assert state("19145") == ""


def test_places_group_under_delivery_then_their_state() -> None:
    grouped = [(heading, [p["place"] for p in places]) for heading, places in group_places(PLACES)]
    assert grouped == [
        ("Delivery", ["delivery"]),
        ("NJ", ["409"]),
        ("PA", ["211", "215"]),  # by name within a state
        ("Other stores", ["77"]),
    ]
    assert group_places([]) == []
    stores = [p for p in PLACES if p["place"] != "delivery"]
    assert [p["place"] for p in by_state(stores)] == ["409", "211", "215", "77"]
