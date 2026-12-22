"""Price runs in the summary view (when the current price began, what it was before, which kind
of drop that is) and the "dropped within" window and "recently dropped" sort built on them."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

pytestmark = pytest.mark.integration

# name -> [(age in days, price, list price)], oldest first
HISTORIES: dict[str, list[tuple[int, int, int | None]]] = {
    "PX1 fell": [(10, 100, None), (2, 70, None)],
    "PX2 repeat": [(20, 70, None), (15, 100, None), (3, 70, None)],
    "PX3 new": [(1, 80, 100)],
    "PX4 plain": [(1, 80, None)],
    "PX5 back": [(30, 80, 100), (10, 80, 100)],
    "PX6 steady": [(age, 50, None) for age in range(102, -1, -6)],
    "PX7 rise": [(9, 70, None), (4, 70, None), (3, 90, None)],
    # Last chance: an absence starts no price run and is never "back on offer".
    "PX8 clearance": [(30, 80, 100), (10, 80, 100)],  # the history of PX5
    "PX9 clearance fell": [(40, 100, 120), (20, 70, 120)],
    "PX10 clearance rise": [(40, 70, 120), (20, 90, 120)],
}
LAST_CHANCE = {"PX8 clearance", "PX9 clearance fell", "PX10 clearance rise"}


@pytest.fixture
def drops(client: TestClient, conn: Engine) -> TestClient:
    """The seeded client plus ten IKEA products with the histories above. Every observation
    carries the seeded IKEA run, so all ten are current."""
    with conn.begin() as c:
        run_id = c.execute(
            text(
                "SELECT id FROM ingestion_run WHERE source_id = 1 ORDER BY observed_at DESC LIMIT 1"
            )
        ).scalar_one()
        for age in sorted({age for history in HISTORIES.values() for age, _, _ in history}):
            c.execute(
                text("SELECT ensure_price_partition(now() - make_interval(days => :age))"),
                {"age": age},
            )
        for n, (name, history) in enumerate(HISTORIES.items(), start=1):
            pid = c.execute(
                text(
                    "INSERT INTO product (source_id, external_id, name, url, labels, "
                    "first_seen_at) VALUES (1, :ext, :name, 'https://ikea.example/' || :ext, "
                    "CAST(:labels AS jsonb), now() - make_interval(days => :age)) RETURNING id"
                ),
                {
                    "ext": f"px-{n}",
                    "name": name,
                    "labels": json.dumps(["last_chance"] if name in LAST_CHANCE else []),
                    "age": history[0][0],
                },
            ).scalar_one()
            c.execute(
                text(
                    "INSERT INTO price_observation (product_id, observed_at, run_id, price, "
                    "list_price, retailer_sale_flag) VALUES (:pid, "
                    "now() - make_interval(days => :age), :run, :price, :list_price, false)"
                ),
                [
                    {"pid": pid, "run": run_id, "age": age, "price": price, "list_price": lp}
                    for age, price, lp in history
                ],
            )
        c.execute(text("REFRESH MATERIALIZED VIEW product_price_summary"))
    return client


def _px(client: TestClient, **params: object) -> list[dict]:
    page = client.get("/v1/deals", params={"source": "ikea", "q": "PX", "limit": 200, **params})
    assert page.status_code == 200
    return page.json()["items"]


def test_price_run_columns(drops: TestClient) -> None:
    by_name = {i["name"]: i for i in _px(drops)}
    assert {name: i["drop_kind"] for name, i in by_name.items()} == {
        "PX1 fell": "fell",
        "PX2 repeat": "fell",
        "PX3 new": "new",
        "PX4 plain": None,
        "PX5 back": "back",
        "PX6 steady": None,
        "PX7 rise": None,
        "PX8 clearance": "new",
        "PX9 clearance fell": "fell",
        "PX10 clearance rise": None,
    }
    fell = by_name["PX1 fell"]
    assert fell["price_before"] == "100.00" and fell["repeat_offer"] is False
    # The run starts at the observation that changed the price (2 days ago), not at the first.
    since = datetime.fromisoformat(fell["price_since"])
    assert abs(datetime.now(UTC) - since - timedelta(days=2)) < timedelta(hours=2)
    assert fell["dropped_at"] == fell["price_since"]
    assert by_name["PX2 repeat"]["repeat_offer"] is True  # 70 was also the price 17 days earlier
    assert by_name["PX3 new"]["price_before"] is None
    plain = by_name["PX4 plain"]  # first seen, but no list price to be below
    assert plain["dropped_at"] is None and plain["price_since"] is not None
    assert by_name["PX5 back"]["price_before"] == "80.00"  # same price after a 20-day absence
    steady = by_name["PX6 steady"]  # one price, checked every 6 days for 102 days
    assert steady["price_since"] is None and steady["price_before"] is None
    rise = by_name["PX7 rise"]
    assert rise["price_before"] == "70.00" and rise["dropped_at"] is None
    assert all(i["repeat_offer"] is False for name, i in by_name.items() if name != "PX2 repeat")


def test_an_absence_starts_no_price_run_for_a_last_chance_product(drops: TestClient) -> None:
    by_name = {i["name"]: i for i in _px(drops)}

    def age(stamp: str) -> timedelta:
        return datetime.now(UTC) - datetime.fromisoformat(stamp)

    # Same history as PX5, which came back 10 days ago: this run began when it was first seen.
    clearance = by_name["PX8 clearance"]
    assert clearance["price_before"] is None
    assert abs(age(clearance["dropped_at"]) - timedelta(days=30)) < timedelta(hours=2)
    # A lower price after the absence is a drop like any other.
    fell = by_name["PX9 clearance fell"]
    assert fell["price_before"] == "100.00"
    assert abs(age(fell["dropped_at"]) - timedelta(days=20)) < timedelta(hours=2)
    # A higher one is a rise, not an offer that came back.
    rise = by_name["PX10 clearance rise"]
    assert rise["price_before"] == "70.00" and rise["dropped_at"] is None
    assert abs(age(rise["price_since"]) - timedelta(days=20)) < timedelta(hours=2)


def test_dropped_within_keeps_only_drops_inside_the_window(drops: TestClient) -> None:
    def names(**params: object) -> set[str]:
        return {i["name"] for i in _px(drops, **params)}

    week = {"PX1 fell", "PX2 repeat", "PX3 new"}
    assert names(dropped_within=7) == week
    assert names(dropped_within=14) == week | {"PX5 back"}  # back on offer 10 days ago
    assert names(dropped_within=45) == week | {"PX5 back", "PX8 clearance", "PX9 clearance fell"}
    assert names() == set(HISTORIES)
    assert drops.get("/v1/deals", params={"dropped_within": 0}).status_code == 422
    assert drops.get("/v1/deals", params={"dropped_within": 91}).status_code == 422


def test_recent_drop_sort_lists_the_newest_drop_first(drops: TestClient) -> None:
    ordered = [i["name"] for i in _px(drops, sort="recent_drop")]
    # Rows without a drop are left out.
    assert ordered == [
        "PX3 new",
        "PX1 fell",
        "PX2 repeat",
        "PX5 back",
        "PX9 clearance fell",
        "PX8 clearance",
    ]


def test_retailer_page_opens_on_the_14_day_window(drops: TestClient) -> None:
    page = drops.get("/", params={"source": "ikea", "q": "PX"}).text
    assert "PX1 fell" in page and "PX6 steady" not in page
    assert "showing 4 of 4 dropped in the last 14 days · 10 in all deals" in page
    everything = drops.get("/", params={"source": "ikea", "q": "PX", "dropped_within": "all"}).text
    assert "PX6 steady" in everything and "showing 10 of 10" in everything
    assert drops.get("/", params={"source": "ikea", "dropped_within": "15"}).status_code == 422


def test_a_row_names_the_price_it_dropped_from(drops: TestClient) -> None:
    page = drops.get("/", params={"source": "ikea", "q": "PX", "dropped_within": "all"}).text

    def dropped(name: str) -> str:
        """The text of the "Dropped" cell in the row of the product called `name`."""
        row = next(r for r in page.split("<tr>") if f">{name}</a>" in r)
        cell = re.search(r'<td data-col="dropped">(.*?)</td>', row, re.DOTALL)
        assert cell is not None
        return re.sub(r"<[^>]+>", "", cell[1])

    assert dropped("PX1 fell").startswith("↓ from $100.00 ")  # the price seen before
    # No earlier price of ours: the retailer's list price, and why the row is a drop.
    assert dropped("PX3 new").startswith("↓ from $100.00 new offer ")
    assert dropped("PX5 back").startswith("↓ from $100.00 back on offer ")  # was 80 before, too
    assert dropped("PX8 clearance").startswith("↓ from $100.00 new offer ")
    assert dropped("PX10 clearance rise").startswith("↑ from $70.00 ")
