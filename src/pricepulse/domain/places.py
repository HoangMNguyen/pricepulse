"""Orders and groups a retailer's stock places for display. Pure: places in, groups out.

A place is any mapping with `place` (a store code) and `name` (the store's name, which IKEA ends
with the state: "Conshohocken, PA").
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from itertools import groupby
from typing import Any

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
    """[(heading, places)] for the "In stock at" picker: the stores under their state, and
    stores whose name carries no state under "Other stores"."""
    return [
        (heading or "Other stores", list(group))
        for heading, group in groupby(by_state(places), key=lambda p: state(p["name"]))
    ]
