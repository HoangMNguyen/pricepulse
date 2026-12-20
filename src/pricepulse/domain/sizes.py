"""Groups and orders retailer size names for the "My sizes" picker. Pure: names in, groups out."""

from __future__ import annotations

import re
from collections.abc import Iterable
from itertools import groupby

GROUPS = ("Clothing", "Waist", "Shoes & socks", "Kids", "Baby", "Bras", "One size", "Other")
LETTERS = ("XXS", "XS", "S", "S/M", "M", "M/L", "L", "XL", "XXL", "3XL", "4XL")

# Checked in order after LETTERS; the first match wins.
_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^\d{2}inch$"), "Waist"),  # 28inch
    (re.compile(r"^Age|^\d+M-"), "Baby"),  # Age3-6M(60), 6M-18M
    (re.compile(r"^\d+(-\d+)?Y(\(\d+\))?$|^\d+Y-\d+Y$"), "Kids"),  # 13Y(160), 3-4Y(110), 3Y-8Y
    (re.compile(r"^\d{1,2}\.\d$|^US"), "Shoes & socks"),  # 5.5, US8-US11
    (re.compile(r"^\d{2}/\d{2} "), "Bras"),  # 34/36 B C
)
_IN_PARENS = re.compile(r"\((\d+)\)")
_NUMBER = re.compile(r"\d+(?:\.\d+)?")


def size_group(name: str) -> str:
    """The picker group a size name belongs to."""
    if name in LETTERS:
        return "Clothing"
    for pattern, group in _RULES:
        if pattern.match(name):
            return group
    return "One size" if name.casefold() == "one size" else "Other"


def _first_number(name: str) -> float:
    match = _NUMBER.search(name)
    return float(match.group()) if match else 0.0


def _sort_key(name: str) -> tuple[int, float, str]:
    """Where a size goes in the picker: its group, its number on that group's scale, its name."""
    group = size_group(name)
    if group == "Clothing":
        number = float(LETTERS.index(name))
    elif group in ("Baby", "Kids"):  # the height in parentheses when given, else the first number
        height = _IN_PARENS.search(name)
        number = float(height.group(1)) if height else _first_number(name)
    else:
        number = _first_number(name)
    return GROUPS.index(group), number, name


def group_sizes(
    counts: Iterable[tuple[str, int]], selected: Iterable[str] = ()
) -> list[tuple[str, list[tuple[str, int]]]]:
    """(group, [(size name, count), ...]) in GROUPS order, empty groups left out. A selected
    name missing from `counts` joins its group with count 0, so it can still be unticked."""
    by_name = dict(counts)
    for name in selected:
        by_name.setdefault(name, 0)
    keyed = sorted((_sort_key(name), count) for name, count in by_name.items())
    return [
        (GROUPS[index], [(key[2], count) for key, count in rows])
        for index, rows in groupby(keyed, key=lambda row: row[0][0])
    ]
