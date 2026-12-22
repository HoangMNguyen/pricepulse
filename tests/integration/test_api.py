"""API contract tests against a seeded Postgres."""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from pricepulse.api import queries
from pricepulse.api.app import create_app
from pricepulse.config import Settings

pytestmark = pytest.mark.integration

NO_INLINE_SCRIPT = re.compile(r"<script(?![^>]*\bsrc=)")


def tag(html: str, elem: str, /, **attrs: str | None) -> re.Match[str] | None:
    """First `<name ...>` carrying every given attribute (value `None` = present, any value),
    whatever the attribute order. Keys use `_` for `-` and a trailing `_` for `class`."""
    wanted = {k.rstrip("_").replace("_", "-"): v for k, v in attrs.items()}
    for m in re.finditer(rf"<{elem}\b([^>]*)>", html):
        got = dict(re.findall(r'([\w:-]+)(?:="([^"]*)")?', m.group(1)))
        if all(k in got and (v is None or got[k] == v) for k, v in wanted.items()):
            return m
    return None


def test_health(client: TestClient) -> None:
    body = client.get("/health").json()
    assert body["status"] == "ok" and body["db"] == "ok"


def test_deals_ordered_and_keyset_paginated(client: TestClient) -> None:
    page1 = client.get("/v1/deals", params={"limit": 5}).json()
    assert len(page1["items"]) == 5 and page1["next_cursor"]
    pcts = [Decimal(i["discount_pct"]) for i in page1["items"]]
    assert pcts == sorted(pcts, reverse=True)
    assert pcts[0] == Decimal("24.0")  # product 12: 76 vs 100
    page2 = client.get("/v1/deals", params={"limit": 5, "cursor": page1["next_cursor"]}).json()
    ids1 = {i["product_id"] for i in page1["items"]}
    ids2 = {i["product_id"] for i in page2["items"]}
    assert ids1.isdisjoint(ids2)
    assert Decimal(page2["items"][0]["discount_pct"]) <= pcts[-1]
    # walk to the end
    seen, cursor = set(), None
    while True:
        page = client.get("/v1/deals", params={"limit": 4, "cursor": cursor}).json()
        seen.update(i["product_id"] for i in page["items"])
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert len(seen) == 14


def test_deals_filters(client: TestClient) -> None:
    body = client.get("/v1/deals", params={"min_discount": 20}).json()
    assert {i["name"] for i in body["items"]} == {f"KALLAX shelf {i}" for i in (10, 11, 12)}
    uniqlo = client.get("/v1/deals", params={"source": "uniqlo"}).json()["items"]
    assert len(uniqlo) == 1
    assert uniqlo[0]["discount_pct"] == "0.0" and uniqlo[0]["is_on_sale"] is True
    assert client.get("/v1/deals", params={"q": "AIRism"}).json()["items"][0]["source"] == "uniqlo"
    nope = client.get("/v1/deals", params={"source": "nope"})  # unknown code matches nothing
    assert nope.status_code == 200 and nope.json()["total"] == 0
    assert client.get("/v1/deals", params={"cursor": "!!!"}).status_code == 400


def _walk(client: TestClient, **params: object) -> tuple[list[dict], list[int]]:
    items, totals, cursor = [], [], None
    while True:
        page = client.get("/v1/deals", params={**params, "limit": 4, "cursor": cursor}).json()
        items.extend(page["items"])
        totals.append(page["total"])
        cursor = page["next_cursor"]
        if not cursor:
            return items, totals


def _sort_key(sort: str, item: dict) -> object:
    col = queries.SORTS[sort][0].removeprefix("s.")
    value = item[col]
    if sort in ("discount", "savings", "price_asc", "price_desc"):
        return Decimal(value)
    if sort in ("newest", "recent_drop"):
        return datetime.fromisoformat(value)
    if sort == "ending_soon":
        return date.fromisoformat(value)
    return value


@pytest.mark.parametrize("sort", list(queries.SORTS))
def test_every_sort_walks_all_pages_in_order(client: TestClient, sort: str) -> None:
    items, totals = _walk(client, sort=sort)
    ids = [i["product_id"] for i in items]
    assert len(ids) == len(set(ids)), "pages overlap"
    expected = {
        i["product_id"]
        for i in client.get("/v1/deals", params={"limit": 200}).json()["items"]
        if (sort != "ending_soon" or i["valid_to"] is not None)
        and (sort != "recent_drop" or i["dropped_at"] is not None)
    }
    assert set(ids) == expected
    assert set(totals) == {len(ids)}, "total must equal the walked count on every page"
    if sort == "ending_soon":
        assert len(ids) == 1
    desc = queries.SORTS[sort][1] == "DESC"
    for a, b in zip(items, items[1:], strict=False):
        ka, kb = _sort_key(sort, a), _sort_key(sort, b)
        if ka == kb:
            assert a["product_id"] < b["product_id"]
        else:
            assert (ka > kb) if desc else (ka < kb)


def test_cursor_is_bound_to_its_sort(client: TestClient) -> None:
    cursor = client.get("/v1/deals", params={"sort": "discount", "limit": 4}).json()["next_cursor"]
    r = client.get("/v1/deals", params={"sort": "savings", "limit": 4, "cursor": cursor})
    assert r.status_code == 400 and r.json()["detail"] == "cursor does not match sort"
    assert client.get("/v1/deals", params={"sort": "sideways"}).status_code == 422


def test_deals_filters_by_category_price_and_sale_state(client: TestClient) -> None:
    storage = client.get("/v1/deals", params={"category": "Storage & organization"}).json()
    assert storage["total"] == 7 and all(
        i["category"] == "Storage & organization" for i in storage["items"]
    )
    assert client.get("/v1/deals", params={"min_price": 90}).json()["total"] == 5
    cheap = client.get("/v1/deals", params={"max_price": 80}).json()
    assert {i["name"] for i in cheap["items"]} == {
        "KALLAX shelf 10",
        "KALLAX shelf 11",
        "KALLAX shelf 12",
        "BILLY bookcase",
        "AIRism tee",
    }
    everything = client.get("/v1/deals").json()
    on_sale = client.get("/v1/deals", params={"on_sale_only": "true"}).json()
    assert everything["total"] == 14 and on_sale["total"] == 13
    assert all(i["is_on_sale"] for i in on_sale["items"])
    assert client.get("/v1/deals", params={"flagged_only": "true"}).json()["total"] == 13


def test_categories_per_source(client: TestClient) -> None:
    cats = client.get("/v1/categories").json()
    assert cats == [
        {"source": "ikea", "category": "Baby & kids", "products": 6},
        {"source": "ikea", "category": "Storage & organization", "products": 7},
        {"source": "uniqlo", "category": "MEN", "products": 1},
    ]


def test_badges_on_seeded_rows(client: TestClient) -> None:
    by_name = {i["name"]: i for i in client.get("/v1/deals", params={"limit": 200}).json()["items"]}
    twelve, eleven, one = (
        by_name["KALLAX shelf 12"],
        by_name["KALLAX shelf 11"],
        by_name["KALLAX shelf 1"],
    )
    assert twelve["is_new"] is True and twelve["days_left"] == 2 and twelve["savings"] == "24.00"
    assert twelve["drop_vs_previous_pct"] == "0.0" and twelve["previous_price"] is None
    assert eleven["previous_price"] == "90.00" and eleven["drop_vs_previous_pct"] == "13.3"
    assert eleven["discount_pct"] == "22.0"
    assert client.get(f"/v1/products/{eleven['product_id']}").json()["observations_90d"] == 2
    assert one["is_new"] is False and one["days_left"] is None and one["savings"] == "2.00"
    assert by_name["BILLY bookcase"]["is_on_sale"] is False


def test_product_and_history(client: TestClient) -> None:
    pid = client.get("/v1/deals", params={"limit": 1}).json()["items"][0]["product_id"]
    product = client.get(f"/v1/products/{pid}").json()
    assert product["list_price"] == "100.00" and product["observations_90d"] == 1
    history = client.get(f"/v1/products/{pid}/history", params={"days": 30}).json()
    assert len(history) == 1 and history[0]["price"] == "76.00"
    assert client.get("/v1/products/999999").status_code == 404
    assert client.get("/v1/products/999999/history").status_code == 404


def test_runs_and_stats(client: TestClient) -> None:
    runs = client.get("/v1/runs").json()
    assert [r["source"] for r in runs] == ["uniqlo", "ikea"]  # newest first
    assert all(r["status"] == "succeeded" for r in runs)
    stats = {s["source"]: s for s in client.get("/v1/stats").json()}
    assert stats["ikea"]["products"] == 13 and stats["ikea"]["on_sale"] == 12
    assert stats["uniqlo"]["on_sale"] == 1


def test_watch_routes_are_gone(client: TestClient) -> None:
    assert client.post("/v1/watches", json={}).status_code == 404
    assert client.get("/watches/confirm/x").status_code == 404
    assert "/v1/watches" not in client.get("/openapi.json").json()["paths"]


def test_landing_has_search_recent_drops_and_retailer_cards(client: TestClient) -> None:
    home = client.get("/")
    assert home.status_code == 200 and "<h1>PricePulse</h1>" in home.text
    assert tag(home.text, "form", id="site-search")
    # each retailer's biggest recent drops; the seeded UNIQLO product has none
    assert tag(home.text, "section", id="recent-ikea") and "KALLAX shelf 12" in home.text
    assert home.text.count('class="deal-card"') == 6 and "BILLY bookcase" not in home.text
    assert "Nothing dropped in the last 14 days." in home.text
    for code in ("ikea", "uniqlo"):
        assert tag(home.text, "a", class_="retailer-card", href=f"/?source={code}")
    assert 'role="tablist"' not in home.text
    assert '<link rel="canonical" href="http://localhost:8000/">' in home.text
    assert client.get("/partials/deals", params={"sort": "name"}).status_code == 422


def test_search_spans_retailers(client: TestClient) -> None:
    found = client.get("/", params={"q": "AIRism"})
    assert found.status_code == 200 and "AIRism tee" in found.text
    assert tag(found.text, "section", id="deals-uniqlo") and "No matches." in found.text  # IKEA
    # no window on the search page: the tee has no recent drop, and its link leads to all deals
    assert (
        'href="/?source=uniqlo&amp;q=AIRism&amp;sort=discount&amp;dropped_within=all"' in found.text
    )
    assert '<meta name="robots" content="noindex">' in found.text
    both = client.get("/", params={"q": "shelf 1"}).text  # KALLAX shelf 1, 10, 11, 12
    assert "IKEA US · 4 matches" in both and "UNIQLO US · 0 matches" in both


def test_dashboard_renders(client: TestClient) -> None:
    home = client.get("/", params={"source": "ikea"})
    assert home.status_code == 200 and "Current deals" in home.text
    assert 'role="tablist"' in home.text and 'id="deals-ikea"' in home.text
    assert re.search(r'aria-selected="true"[^>]*>(<i[^>]*></i>)?IKEA US', home.text)
    assert tag(home.text, "input", type="hidden", name="source", value="ikea")
    # a retailer page opens on what dropped in the last 14 days (BILLY bookcase did not)
    assert "showing 12 of 12 dropped in the last 14 days" in home.text
    assert "13 in all deals" in home.text and "Biggest % off" in home.text
    assert ">Until<" in home.text and "90-day low" not in home.text
    # column headers are links (no JS needed) that toggle the price direction
    assert tag(home.text, "a", class_="sort", href="/?source=ikea&amp;sort=price_asc")
    assert tag(home.text, "th", aria_sort="descending")
    assert tag(home.text, "a", class_="sort active", href="/?source=ikea&amp;sort=discount")
    asc = client.get("/", params={"source": "ikea", "sort": "price_asc"})
    assert tag(asc.text, "th", aria_sort="ascending")
    assert tag(asc.text, "a", class_="sort active", href="/?source=ikea&amp;sort=price_desc")
    assert tag(asc.text, "section", id="deals-ikea", data_sort="price_asc")
    partial = client.get("/partials/deals", params={"source": "ikea", "min_discount": 20})
    assert partial.status_code == 200 and partial.text.count("<tr>") == 3
    assert "<table" not in partial.text
    pid = client.get("/v1/deals", params={"limit": 1}).json()["items"][0]["product_id"]
    page = client.get(f"/products/{pid}")
    assert page.status_code == 200 and "KALLAX shelf 12" in page.text
    assert '<meta property="og:title" content="KALLAX shelf 12">' in page.text
    assert '<link rel="canonical" href="http://localhost:8000/products/' in page.text
    assert client.get("/products/999999").status_code == 404


def test_dashboard_tabs(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    uniqlo = client.get("/", params={"source": "uniqlo", "category": "MEN", "q": "x"})
    assert uniqlo.status_code == 200 and 'id="deals-uniqlo"' in uniqlo.text
    assert "90-day low" in uniqlo.text and ">Until<" not in uniqlo.text
    assert '<link rel="canonical" href="http://localhost:8000/?source=uniqlo">' in uniqlo.text
    options = re.findall(r'<option value="([^"]+)"[^>]*>[^<]*\(\d+\)</option>', uniqlo.text)
    assert options == ["MEN"]
    # switching retailer drops the category (it belongs to the other retailer) but keeps the rest
    assert tag(
        uniqlo.text,
        "a",
        aria_selected="false",
        class_="pill",
        href="/?source=ikea&amp;q=x&amp;sort=discount",
    )
    filtered = client.get("/", params={"source": "uniqlo", "min_discount": 5})
    assert tag(filtered.text, "input", type="hidden", name="source", value="uniqlo")
    # ...and the sizes: they are the other retailer's too
    sized = client.get("/", params={"source": "uniqlo", "size": "M", "dropped_within": "all"})
    ikea_tab = tag(sized.text, "a", role="tab", data_retailer="ikea")
    assert ikea_tab and "size=" not in ikea_tab.group(0)
    for code in ("nope", "acme"):
        missing = client.get("/", params={"source": code}, headers={"accept": "text/html"})
        assert missing.status_code == 404 and "404 · Not found" in missing.text
        assert "<table" not in missing.text and "/static/app.css?v=" in missing.text
    # an adapter that exists but has never run has no stats row: also 404, never a KeyError
    with monkeypatch.context() as m:
        m.setattr(
            queries,
            "stats",
            lambda conn: [
                {
                    "source": "ikea",
                    "products": 0,
                    "on_sale": 0,
                    "last_run_at": None,
                    "last_run_status": None,
                }
            ],
        )
        assert client.get("/", params={"source": "uniqlo"}).status_code == 404
        assert client.get("/", params={"source": "ikea"}).status_code == 200
    rows = client.get("/partials/deals", params={"source": "ikea", "sort": "name"})
    assert rows.status_code == 200 and "<tr" in rows.text and "<table" not in rows.text
    product = client.get("/v1/deals", params={"source": "uniqlo"}).json()["items"][0]
    assert "min_price_90d" in client.get(f"/v1/products/{product['product_id']}").json()


def test_variants_and_labels_on_api_and_pages(client: TestClient, seeded_variants: dict) -> None:
    variants, labels = seeded_variants["variants"], seeded_variants["labels"]
    items = client.get("/v1/deals", params={"limit": 200}).json()["items"]
    tee = next(i for i in items if i["name"] == "AIRism tee")
    assert tee["variants"] == variants
    assert tee["labels"] == labels
    shelf = next(i for i in items if i["name"] == "KALLAX shelf 1")
    assert shelf["variants"] is None and shelf["labels"] == []
    detail = client.get(f"/v1/products/{tee['product_id']}").json()
    assert detail["variants"] == variants and detail["labels"] == labels
    # ?label= filters on membership; unknown labels are rejected
    page = client.get("/v1/deals", params={"label": "last_chance"}).json()
    assert page["total"] == 1 and [i["name"] for i in page["items"]] == ["AIRism tee"]
    assert client.get("/v1/deals", params={"label": "in_store_only"}).json()["total"] == 0
    assert client.get("/v1/deals", params={"label": "bogus"}).status_code == 422
    everything = {"source": "uniqlo", "dropped_within": "all"}  # the tee has no recent drop
    assert client.get("/", params={**everything, "label": "bogus"}).status_code == 422
    # dashboard rows: colours and in-stock sizes, label pills, and the toolbar keeps the state
    rows = client.get("/", params={**everything, "label": "last_chance"}).text
    assert '<small class="variants">Black, Blue · S, M</small>' in rows  # L is sold out
    assert '<span class="badge label last_chance">last chance</span>' in rows
    assert '<span class="badge label select_variants">select colours/sizes</span>' in rows
    assert '<option value="last_chance" selected>last chance</option>' in rows
    none = client.get("/", params={**everything, "label": "coming_soon"}).text
    assert "AIRism tee" not in none
    # ?size= is jsonb containment on in-stock sizes; the toolbar offers the in-stock sizes
    assert client.get("/v1/deals", params={"size": "M"}).json()["total"] == 1
    assert client.get("/v1/deals", params={"size": "L"}).json()["total"] == 0  # sold out
    assert client.get("/v1/deals", params={"size": "XXXL"}).json()["total"] == 0
    assert client.get("/v1/deals", params={"size": "x" * 21}).status_code == 422
    # several sizes match products with any of them in stock (L alone is sold out)
    assert client.get("/v1/deals", params=[("size", "L"), ("size", "M")]).json()["total"] == 1
    sized = client.get("/", params={**everything, "size": "M"}).text
    assert tag(sized, "input", type="checkbox", name="size", value="M", checked=None)
    unticked = tag(sized, "input", type="checkbox", name="size", value="S")
    assert unticked and "checked" not in unticked.group(0)
    assert not tag(sized, "input", name="size", value="L") and "AIRism tee" in sized
    assert "AIRism tee" not in client.get("/", params={**everything, "size": "L"}).text
    assert 'id="size-picker"' not in client.get("/", params={"source": "ikea"}).text
    # product page: swatch buttons carry the colour's image and in-stock sizes; every size is a
    # chip, sold-out ones dimmed; the retailer link is kept and JS points "Buy this colour"
    page_html = client.get(f"/products/{tee['product_id']}").text
    blue = tag(page_html, "button", class_="swatch", data_colour="64", title="BLUE")
    assert blue and "data-sizes='[\"M\"]'" in blue.group(0)
    assert tag(page_html, "img", src="https://img.example/64_chip.jpg", alt="BLUE")
    assert re.search(r'title="BLACK"[^>]*>BLACK</button>', page_html)  # no chip: name fallback
    assert "2 of 5 colours in stock" in page_html  # both listed colours have a size
    assert len(re.findall(r'<li class="chip"', page_html)) == 2
    sold_out = tag(page_html, "li", class_="chip out", data_size="L", aria_disabled="true")
    assert sold_out and sold_out.group(0).endswith('title="Sold out">')
    assert tag(page_html, "time", datetime="2026-09-04T13:10:00+00:00")
    assert re.search(r'href="https://uniqlo.example/E1"[^>]*>View at retailer', page_html)
    assert tag(page_html, "a", id="buy-colour", href="https://uniqlo.example/E1")
    assert 'class="badge label last_chance">last chance</span>' in page_html


def test_sold_out_products_hidden_from_deals_by_default(client: TestClient, conn: Engine) -> None:
    """Known per-SKU stock with no in-stock size hides the item from the list (JSON and HTML)
    unless include_sold_out=true; unknown stock (no sizes) is not 'sold out'; the product page
    stays reachable."""
    variants = {
        "colours": [{"code": "09", "name": "BLACK", "image": None, "chip": None, "sizes": []}],
        "sizes": [{"code": "003", "name": "S", "in_stock": False}],
        "colour_total": 1,
        "stock_at": "2026-09-04T13:10:00+00:00",
    }
    with conn.begin() as c:
        run_id = c.execute(
            text(
                "SELECT id FROM ingestion_run WHERE source_id = 2 ORDER BY observed_at DESC LIMIT 1"
            )
        ).scalar_one()
        for ext, name, v in (("E2-000", "Gone hoodie", variants), ("E3-000", "Tote bag", None)):
            pid = c.execute(
                text(
                    "INSERT INTO product (source_id, external_id, name, category, url, variants) "
                    "VALUES (2, :ext, :name, 'MEN', 'https://uniqlo.example/' || :ext, "
                    "CAST(:v AS jsonb)) RETURNING id"
                ),
                {"ext": ext, "name": name, "v": json.dumps(v) if v else None},
            ).scalar_one()
            c.execute(
                text(
                    "INSERT INTO price_observation (product_id, observed_at, run_id, price, "
                    "retailer_sale_flag) VALUES (:pid, now(), :run, 29.9, true)"
                ),
                {"pid": pid, "run": run_id},
            )
        c.execute(text("REFRESH MATERIALIZED VIEW product_price_summary"))

    def names(**p: str) -> set[str]:
        params = {"source": "uniqlo", "limit": 200, **p}
        return {i["name"] for i in client.get("/v1/deals", params=params).json()["items"]}

    assert "Gone hoodie" not in names() and {"AIRism tee", "Tote bag"} <= names()
    assert "Gone hoodie" in names(include_sold_out="true")
    everything = {"source": "uniqlo", "dropped_within": "all"}  # none of these dropped recently
    html = client.get("/", params=everything).text
    assert "Gone hoodie" not in html and tag(html, "input", name="include_sold_out")
    html = client.get("/", params={**everything, "include_sold_out": "true"}).text
    assert "Gone hoodie" in html and tag(html, "input", name="include_sold_out", checked=None)
    gone = client.get("/v1/deals", params={"q": "Gone", "include_sold_out": "true"}).json()
    assert client.get(f"/products/{gone['items'][0]['product_id']}").status_code == 200


CONSHOHOCKEN, PARAMUS, SOUTH_PHILLY = "Conshohocken, PA", "Paramus, NJ", "South Philadelphia, PA"
LOW = f"Running low in {CONSHOHOCKEN}"
NOT_SOLD = f"Not sold at {PARAMUS}"
SOLD_ONLINE = (
    '<span class="at in_stock" title="Sold online. Delivery depends on your address.">'
    'Delivery<span class="sr-only">: sold online</span></span>'
)


def seed_stock(conn: Engine) -> None:
    """Shelf 12: running low in Conshohocken, in stock in South Philadelphia, not sold in
    Paramus. Shelf 11: not sold online, in stock in Paramus (no sentence given). Shelf 10: a
    row an earlier payload left behind, older than the product's last check, so unknown.
    `stock_place` holds the counts ingestion would have made of them."""
    rows = [
        ("KALLAX shelf 12", "211", CONSHOHOCKEN, "low", LOW, "0 seconds"),
        ("KALLAX shelf 12", "215", SOUTH_PHILLY, "in_stock", None, "0 seconds"),
        ("KALLAX shelf 12", "409", PARAMUS, "not_sold", NOT_SOLD, "0 seconds"),
        ("KALLAX shelf 11", "409", PARAMUS, "in_stock", None, "0 seconds"),
        ("KALLAX shelf 10", "211", CONSHOHOCKEN, "in_stock", None, "2 days"),
    ]
    keys = ("product", "place", "place_name", "status", "note", "age")
    places = {"211": CONSHOHOCKEN, "215": SOUTH_PHILLY, "409": PARAMUS}
    with conn.begin() as c:
        c.execute(
            text(
                """UPDATE product SET labels = '["in_store_only"]' WHERE name = 'KALLAX shelf 11'"""
            )
        )
        c.execute(
            text(
                "INSERT INTO product_stock (product_id, place, place_name, status, note, "
                "checked_at) SELECT id, :place, :place_name, :status, :note, "
                "now() - CAST(:age AS interval) FROM product WHERE name = :product"
            ),
            [dict(zip(keys, row, strict=True)) for row in rows],
        )
        c.execute(
            text(
                "INSERT INTO stock_place (source_id, place, name, in_stock) "
                "SELECT id, :place, :name, 1 FROM source WHERE code = 'ikea'"
            ),
            [{"place": place, "name": name} for place, name in places.items()],
        )


def test_stock_per_store_on_the_api(client: TestClient, conn: Engine) -> None:
    """A listed deal carries the stock at the stores asked for and how many stores have it; a
    product carries every store. `?stock=` keeps the deals in stock at any of the given
    stores."""
    seed_stock(conn)

    def listed(*places: str) -> dict[str, dict]:
        params = [("source", "ikea"), *(("stock", p) for p in places)]
        return {i["name"]: i for i in client.get("/v1/deals", params=params).json()["items"]}

    items = listed()
    shelf = items["KALLAX shelf 12"]
    assert shelf["stock"] == []  # no store asked for
    assert (shelf["stores_checked"], shelf["stores_in_stock"]) == (3, 2)  # not sold: not in stock
    for name in ("KALLAX shelf 10", "KALLAX shelf 1"):  # a row left behind; no row at all
        assert (items[name]["stock"], items[name]["stores_checked"]) == ([], 0)
    asked = listed("409", "211")
    assert asked["KALLAX shelf 12"]["stock"] == [  # those stores, by name
        {"place": "211", "name": CONSHOHOCKEN, "status": "low", "note": LOW},
        {"place": "409", "name": PARAMUS, "status": "not_sold", "note": NOT_SOLD},
    ]
    detail = client.get(f"/v1/products/{shelf['product_id']}").json()
    assert [(k["place"], k["status"]) for k in detail["stock"]] == [
        ("211", "low"),
        ("409", "not_sold"),
        ("215", "in_stock"),
    ]
    assert (detail["stores_checked"], detail["stores_in_stock"]) == (3, 2)

    def in_stock_at(*places: str) -> list[str]:
        return sorted(listed(*places))

    assert in_stock_at("211") == ["KALLAX shelf 12"]  # running low counts; shelf 10's row is old
    assert in_stock_at("409") == ["KALLAX shelf 11"]  # not sold there does not count
    assert in_stock_at("409", "211") == ["KALLAX shelf 11", "KALLAX shelf 12"]  # any of them
    assert in_stock_at("999") == []  # a store nobody checked
    assert in_stock_at("delivery") == []  # not a place: delivery is not stock anywhere
    every_place = [("stock", str(n)) for n in range(queries.MAX_PLACES)]
    assert client.get("/v1/deals", params=every_place).status_code == 200
    assert client.get("/v1/deals", params=[*every_place, ("stock", "x")]).status_code == 422


def test_stock_per_store_on_the_pages(client: TestClient, conn: Engine) -> None:
    """The retailer page offers the checked stores under their state with their in-stock
    counts. A row shows the stores ticked and how many stores have the product; the choice is
    URL state like every other filter. The product page lists the stores that have it and
    folds the others away, each with the retailer's sentence."""
    seed_stock(conn)
    everything = {"source": "ikea", "dropped_within": "all"}
    page = client.get("/", params=everything).text
    offered = re.findall(r'name="stock" value="([^"]+)"[^>]*>([^<]+) <small>(\d+)</small>', page)
    assert offered == [
        ("409", "Paramus", "1"),
        ("211", "Conshohocken", "1"),
        ("215", "South Philadelphia", "1"),
    ]
    assert re.findall(r"<legend>([^<]+)</legend>", page) == ["NJ", "PA"]
    assert ">in stock at 2 of 3 stores</a>" in page and ">in stock at 1 of 1 store</a>" in page
    assert "Conshohocken<span" not in page  # a store is named on a row once it is ticked
    both = client.get("/", params=[*everything.items(), ("stock", "211"), ("stock", "409")]).text
    assert "showing 2 of 2" in both
    assert (
        '<span class="at low" title="Running low in Conshohocken, PA">Conshohocken'
        '<span class="sr-only">: running low</span></span>' in both
    )
    assert f'<span class="at not_sold" title="{NOT_SOLD}">Paramus<span' in both
    assert '<span class="at in_stock" title="available">Paramus<span' in both  # no sentence given
    picked = client.get("/", params={**everything, "stock": "409"}).text
    assert "showing 1 of 1" in picked and "KALLAX shelf 11" in picked
    assert tag(picked, "input", type="checkbox", name="stock", value="409", checked=None)
    without = "/?source=ikea&amp;sort=discount&amp;dropped_within=all"
    assert tag(picked, "a", class_="chip remove", data_pick_remove="stock", href=without)
    assert "In stock: Paramus, NJ ×" in picked
    other_tab = tag(picked, "a", role="tab", data_retailer="uniqlo")
    assert other_tab and "stock=" not in other_tab.group(0)  # the places are IKEA's
    more = client.get("/partials/deals", params={"source": "ikea", "stock": "409"}).text
    assert more.count("<tr>") == 1 and "KALLAX shelf 11" in more
    assert 'id="stock-picker"' not in client.get("/", params={"source": "uniqlo"}).text

    pids = {i["name"]: i["product_id"] for i in client.get("/v1/deals").json()["items"]}
    html = client.get(f"/products/{pids['KALLAX shelf 12']}").text
    assert "In stock at 2 of 3 stores" in html
    have, rest = html.split('<details class="stock-rest">')
    assert re.findall(r'<li class="at (\w+)" data-place="(\d+)" data-name="([^"]+)"', have) == [
        ("low", "211", CONSHOHOCKEN),
        ("in_stock", "215", SOUTH_PHILLY),
    ]
    assert f">{CONSHOHOCKEN} <small>running low</small></li>" in have
    assert "<summary>1 other store</summary>" in rest
    assert f'<li class="at not_sold" data-place="409" data-name="{PARAMUS}">{NOT_SOLD}</li>' in rest
    assert "A store that is not listed was not checked." in html
    html = client.get(f"/products/{pids['KALLAX shelf 11']}").text
    assert "In stock at 1 of 1 store<" in html and "stock-rest" not in html
    assert f'data-name="{PARAMUS}" title="available">{PARAMUS}</li>' in html  # no sentence given
    assert 'id="stock"' not in client.get(f"/products/{pids['KALLAX shelf 10']}").text


def test_delivery_says_whether_the_retailer_sells_the_product_online(
    client: TestClient, conn: Engine
) -> None:
    """IKEA says which products it does not sell online, so its rows and product pages say
    "Delivery" of every other, with no ZIP code and no stock status. UNIQLO does not say."""
    seed_stock(conn)  # shelf 11 is not sold online
    page = client.get("/", params={"source": "ikea", "dropped_within": "all"}).text
    rows = {
        re.search(r'<a href="/products/\d+">([^<]+)</a>', row)[1]: row
        for row in page.split("<tr>")[2:]
    }
    assert len(rows) == 13
    without = [name for name, row in rows.items() if SOLD_ONLINE not in row]
    assert without == ["KALLAX shelf 11"]
    assert "Delivery" not in rows["KALLAX shelf 11"] and "in-store only" in rows["KALLAX shelf 11"]
    assert "ZIP" not in page and 'value="delivery"' not in page  # nothing to tick for delivery

    def delivery(name: str) -> str:
        """The text of the "Delivery" fact on the page of the product called `name`."""
        pid = client.get("/v1/deals", params={"q": name, "limit": 1}).json()["items"][0]
        html = client.get(f"/products/{pid['product_id']}").text
        fact = re.search(r'<dt>Delivery</dt><dd id="delivery">(.*?)</dd>', html, re.DOTALL)
        return " ".join(re.sub(r"<[^>]+>", " ", fact[1]).split()) if fact else ""

    assert delivery("KALLAX shelf 12") == (
        "Available IKEA sells this online. Whether it reaches your address is for IKEA to say."
    )
    assert delivery("KALLAX shelf 11") == "Not available IKEA sells this in stores only."
    assert delivery("BILLY bookcase").startswith("Available ")  # no stock rows needed
    assert delivery("AIRism tee") == ""
    uniqlo = client.get("/", params={"source": "uniqlo", "dropped_within": "all"}).text
    assert "AIRism tee" in uniqlo and "Delivery" not in uniqlo


def test_dashboard_sort_and_filters_are_url_state(client: TestClient) -> None:
    everything = {"source": "ikea", "dropped_within": "all"}
    page = client.get("/", params={**everything, "sort": "price_asc"})
    assert page.status_code == 200
    assert '<option value="price_asc" selected>' in page.text
    now_cell = r'<td class="num" data-col="now">\$([\d.]+)</td>'
    prices = re.findall(now_cell, page.text)
    assert len(prices) == 13 and Decimal(prices[0]) <= Decimal(prices[1])
    assert "showing 13 of 13 · Price: low to high" in page.text
    baby = client.get("/", params={**everything, "category": "Baby & kids"})
    assert "showing 6 of 6" in baby.text and baby.text.count("KALLAX shelf") == 6
    assert 'value="Baby &amp; kids" selected' in baby.text
    assert client.get("/", params={"sort": "sideways"}).status_code == 422
    # blank number inputs (what a browser submits for an empty <input type=number>) mean "unset"
    blank = client.get(
        "/", params={**everything, "min_price": "", "max_price": "", "min_discount": ""}
    )
    assert blank.status_code == 200 and "showing 13 of 13" in blank.text
    assert client.get("/", params={"min_price": "abc"}).status_code == 422
    assert client.get("/", params={"min_discount": "101"}).status_code == 422


def test_dashboard_load_more_uses_cursor(client: TestClient) -> None:
    first = client.get("/v1/deals", params={"sort": "name", "limit": 4, "source": "ikea"}).json()
    partial = client.get(
        "/partials/deals",
        params={"sort": "name", "source": "ikea", "cursor": first["next_cursor"]},
    )
    assert partial.status_code == 200 and "<table" not in partial.text
    names = re.findall(r'<a href="/products/\d+">([^<]+)</a>', partial.text)
    assert names and first["items"][-1]["name"] < names[0]
    assert "KALLAX shelf 1</a>" not in partial.text


def test_static_assets_and_no_inline_code(client: TestClient) -> None:
    js = client.get("/static/app.js")
    assert js.status_code == 200 and js.headers["cache-control"].startswith("public")
    pid = client.get("/v1/deals", params={"limit": 1}).json()["items"][0]["product_id"]
    for path in ("/", "/?source=ikea", f"/products/{pid}"):
        html = client.get(path).text
        assert "<style" not in html and "onclick=" not in html and "onsubmit=" not in html
        assert not NO_INLINE_SCRIPT.search(html), path
        assert "/static/app.js?v=" in html and "/static/app.css?v=" in html


def test_robots_and_sitemap(client: TestClient) -> None:
    robots = client.get("/robots.txt")
    assert robots.status_code == 200 and "Sitemap: http://localhost:8000/sitemap.xml" in robots.text
    assert robots.headers["cache-control"].startswith("public")
    sitemap = client.get("/sitemap.xml")
    assert sitemap.status_code == 200 and sitemap.headers["content-type"].startswith(
        "application/xml"
    )
    assert sitemap.headers["cache-control"].startswith("public")
    ids = [i["product_id"] for i in client.get("/v1/deals", params={"limit": 200}).json()["items"]]
    assert len(ids) == 14
    for pid in ids:
        assert sitemap.text.count(f"<loc>http://localhost:8000/products/{pid}</loc>") == 1
    assert sitemap.text.count("<loc>") == len(ids) + 3  # "/", "/?source=ikea", "/?source=uniqlo"
    assert "<loc>http://localhost:8000/?source=ikea</loc>" in sitemap.text
    assert "<loc>http://localhost:8000/?source=uniqlo</loc>" in sitemap.text


def test_delisted_product_hidden_from_deals_but_page_works(
    client: TestClient, conn: Engine
) -> None:
    """A newer IKEA run without ikea-1 makes it non-current: gone from deals, stats, sitemap;
    its product page and JSON stay reachable."""
    before = {s["source"]: s for s in client.get("/v1/stats").json()}["ikea"]["products"]
    with conn.begin() as c:
        run_id = c.execute(
            text(
                "INSERT INTO ingestion_run (source_id, raw_object_key, status, observed_at, "
                "finished_at) VALUES (1, 'raw/seed-2', 'succeeded', now() + INTERVAL '1 minute', "
                "now()) RETURNING id"
            )
        ).scalar()
        c.execute(
            text(
                "INSERT INTO price_observation (product_id, observed_at, run_id, price, "
                "list_price, retailer_sale_flag) "
                "SELECT p.id, now() + INTERVAL '1 minute', :run, o.price, o.list_price, true "
                "FROM product p JOIN price_observation o ON o.product_id = p.id "
                "WHERE p.source_id = 1 AND p.external_id <> 'ikea-1' AND o.run_id <> :run "
                "  AND o.observed_at = (SELECT max(observed_at) FROM price_observation "
                "                       WHERE product_id = p.id)"
            ),
            {"run": run_id},
        )
        c.execute(text("REFRESH MATERIALIZED VIEW product_price_summary"))
        gone = c.execute(text("SELECT id FROM product WHERE external_id = 'ikea-1'")).scalar_one()
    names = {
        i["name"]
        for i in client.get("/v1/deals", params={"limit": 200, "sort": "name"}).json()["items"]
    }
    assert "KALLAX shelf 1" not in names and "KALLAX shelf 2" in names
    after = {s["source"]: s for s in client.get("/v1/stats").json()}["ikea"]["products"]
    assert after == before - 1
    product = client.get(f"/v1/products/{gone}")
    assert product.status_code == 200 and product.json()["is_current"] is False
    page = client.get(f"/products/{gone}")
    assert page.status_code == 200 and "no longer listed" in page.text
    assert f"/products/{gone}</loc>" not in client.get("/sitemap.xml").text


def test_cache_headers(client: TestClient) -> None:
    assert client.get("/v1/deals").headers["cache-control"] == "public, max-age=300, s-maxage=86400"
    assert client.get("/").headers["cache-control"] == "public, max-age=300, s-maxage=86400"
    pid = client.get("/v1/deals", params={"limit": 1}).json()["items"][0]["product_id"]
    assert client.get(f"/products/{pid}").headers["cache-control"].startswith("public")
    head = client.head("/v1/deals")
    assert head.status_code == 200 and head.headers["cache-control"].startswith("public")
    assert head.content == b""
    assert client.get("/health").headers["cache-control"] == "no-store"
    assert client.get("/v1/products/999999").headers["cache-control"] == "no-store"


def test_html_error_pages(client: TestClient) -> None:
    html = {"Accept": "text/html,application/xhtml+xml"}
    missing = client.get("/products/999999", headers=html)
    assert missing.status_code == 404 and "<h2>404 · Not found</h2>" in missing.text
    assert client.get("/v1/products/999999", headers=html).json() == {"detail": "product not found"}
    assert client.get("/products/999999").json() == {"detail": "product not found"}


def test_unhandled_error_is_branded_500(
    conn: Engine, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(_conn: object) -> list:
        raise RuntimeError("boom")

    monkeypatch.setattr("pricepulse.api.queries.stats", boom)
    monkeypatch.setattr("pricepulse.api.deps.get_engine", lambda: conn)
    monkeypatch.setattr("pricepulse.api.deps.get_settings", lambda: settings)
    with TestClient(create_app(), raise_server_exceptions=False) as client:
        home = client.get("/", headers={"Accept": "text/html"})
        assert home.status_code == 500 and "Something went wrong" in home.text
        assert home.headers["cache-control"] == "no-store"
        api = client.get("/v1/stats")
        assert api.status_code == 500 and api.json() == {"detail": "internal server error"}
        # the catch-all must not swallow HTTPException
        assert client.get("/products/999999", headers={"Accept": "text/html"}).status_code == 404


def test_database_unavailable_is_503_with_retry_after(
    conn: Engine, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.exc import OperationalError

    def broken() -> Engine:
        raise OperationalError("connect", {}, ConnectionRefusedError("down"))

    monkeypatch.setattr("pricepulse.api.deps.get_engine", broken)
    monkeypatch.setattr("pricepulse.api.deps.get_settings", lambda: settings)
    with TestClient(create_app()) as client:
        health = client.get("/health")
        assert health.status_code == 503 and health.headers["retry-after"] == "5"
        assert health.json() == {"detail": "database unavailable, retry shortly"}
        assert health.headers["cache-control"] == "no-store"
        home = client.get("/", headers={"Accept": "text/html"})
        assert home.status_code == 503 and "Database unavailable" in home.text
        assert home.headers["retry-after"] == "5"
