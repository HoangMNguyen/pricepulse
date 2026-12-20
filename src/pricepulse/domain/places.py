"""Orders and groups a retailer's stock places for display. Pure: places in, groups out.

A place is any mapping with `place` (`delivery` or a store code) and `name` (the ZIP code or the
store's name, which IKEA ends with the state: "Conshohocken, PA").
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from itertools import groupby
from typing import Any

from pricepulse.domain.models import DELIVERY

Place = Mapping[str, Any]
_STATE = re.compile(r", ([A-Z]{2})$")


def state(name: str) -> str:
    """The US state a store's name ends with ("Conshohocken, PA" -> "PA"); "" when none."""
    found = _STATE.search(name)
    return found.group(1) if found else ""


def city(name: str) -> str:
    """A store's name without its state ("Conshohocken, PA" -> "Conshohocken")."""
    return _STATE.sub("", name)


def by_state(places: Iterable[Place]) -> list[Place]:
    """Places by state, then name, so neighbouring stores stand together; a place whose name
    carries no state comes last."""
    return sorted(places, key=lambda p: (not state(p["name"]), state(p["name"]), p["name"]))


def group_places(places: Iterable[Place]) -> list[tuple[str, list[Place]]]:
    """[(heading, places)] for the "In stock at" picker: delivery under "Delivery", then the
    stores under their state, and stores whose name carries no state under "Other stores"."""
    places = list(places)
    groups = [("Delivery", [p for p in places if p["place"] == DELIVERY])]
    stores = by_state(p for p in places if p["place"] != DELIVERY)
    for heading, group in groupby(stores, key=lambda p: state(p["name"])):
        groups.append((heading or "Other stores", list(group)))
    return [(heading, group) for heading, group in groups if group]
